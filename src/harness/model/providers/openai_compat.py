import json
import os
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import requests

from ..base import BaseModelClient, UsageMetrics
from ..boundary import extract_json, validate_action

DEFAULT_BASE_URLS: Dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "ollama": "http://localhost:11434/v1",
    "deepseek": "https://api.deepseek.com",
    "qwen": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1",
}


def _is_local_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except Exception:
        return False
    return host in {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def _extract_usage(data: Dict[str, Any], latency_ms: float, provider: str, model: str) -> UsageMetrics:
    raw = data.get("usage") or {}
    if not isinstance(raw, dict):
        raw = {}
    prompt_tokens = int(raw.get("prompt_tokens") or 0)
    completion_tokens = int(raw.get("completion_tokens") or 0)
    total_tokens = int(raw.get("total_tokens") or (prompt_tokens + completion_tokens))
    details = raw.get("prompt_tokens_details") or {}
    cached_tokens = 0
    if isinstance(details, dict) and details.get("cached_tokens") is not None:
        cached_tokens = int(details.get("cached_tokens") or 0)
    elif raw.get("prompt_cache_hit_tokens") is not None:
        cached_tokens = int(raw.get("prompt_cache_hit_tokens") or 0)
    return UsageMetrics(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        cached_tokens=cached_tokens,
        total_tokens=total_tokens,
        latency_ms=round(latency_ms, 2),
        provider=provider,
        model=model,
    )


class OpenAICompatClient(BaseModelClient):
    """Unified OpenAI-compatible /chat/completions client for cloud BYOK and local OSS servers."""

    def __init__(
        self,
        api_key: Optional[str],
        model_name: str,
        base_url: Optional[str] = None,
        provider_name: str = "openai_compat",
        timeout: int = 60,
        extra_headers: Optional[Dict[str, str]] = None,
    ):
        self.api_key = api_key or ""
        self.model_name = model_name
        self.provider_name = provider_name
        self.base_url = (base_url or DEFAULT_BASE_URLS.get(provider_name, "https://api.openai.com/v1")).rstrip("/")
        self.timeout = int(os.environ.get("CODY_MODEL_TIMEOUT", str(timeout)))
        self.extra_headers = dict(extra_headers or {})
        self.last_usage: Optional[UsageMetrics] = None

    def _headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        elif self.provider_name == "ollama" or _is_local_url(self.base_url):
            # Local servers ignore auth; omit Authorization header when key-less
            pass
        headers.update(self.extra_headers)
        return headers

    def _format_tools(self, tools: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
        if not tools:
            return None
        openai_tools = []
        for t in tools:
            openai_tools.append({
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t.get("description", ""),
                    "parameters": t.get("parameters", {"type": "object", "properties": {}}),
                },
            })
        return openai_tools

    def _parse_tool_calls(self, tool_calls: List[Dict[str, Any]], tools: Optional[List[Dict[str, Any]]], parallel: bool) -> Dict[str, Any]:
        parsed_calls: List[Dict[str, Any]] = []
        for tc in tool_calls:
            func = tc.get("function") or {}
            name = func.get("name")
            args_str = func.get("arguments", "{}")
            try:
                args = json.loads(args_str) if isinstance(args_str, str) else args_str
            except json.JSONDecodeError:
                return {
                    "action": "error",
                    "error_type": "invalid_model_response",
                    "message": f"Invalid JSON arguments for tool '{name}'",
                }
            action = {"action": "tool_call", "tool": name, "arguments": args}
            validated = validate_action(action, tools=tools)
            if validated.get("action") == "error":
                return validated
            parsed_calls.append(validated)

        if len(parsed_calls) == 1:
            return parsed_calls[0]
        if parallel and len(parsed_calls) > 1:
            return {"action": "tool_calls", "calls": parsed_calls}
        return parsed_calls[0]

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        messages: List[Dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        return self.generate_messages(messages, tools=tools, parallel_tool_calls=False)

    def generate_messages(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        parallel_tool_calls: bool = False,
    ) -> Dict[str, Any]:
        url = f"{self.base_url}/chat/completions"
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
        }
        formatted_tools = self._format_tools(tools)
        if formatted_tools:
            payload["tools"] = formatted_tools
            payload["parallel_tool_calls"] = bool(parallel_tool_calls)

        start = time.perf_counter()
        try:
            response = requests.post(url, json=payload, headers=self._headers(), timeout=self.timeout)
            latency_ms = (time.perf_counter() - start) * 1000.0
            if response.status_code != 200:
                return {
                    "action": "error",
                    "error_type": "model_api_error",
                    "message": f"{self.provider_name} API error {response.status_code}: {response.text}",
                }
            data = response.json()
            self.last_usage = _extract_usage(data, latency_ms, self.provider_name, self.model_name)

            choices = data.get("choices", [])
            if not choices:
                return {
                    "action": "error",
                    "error_type": "model_api_error",
                    "message": "No choices in API response",
                }
            message = choices[0].get("message") or {}
            tool_calls = message.get("tool_calls") or []
            if tool_calls:
                return self._parse_tool_calls(tool_calls, tools=tools, parallel=parallel_tool_calls)

            content = message.get("content", "")
            if not content:
                return {
                    "action": "error",
                    "error_type": "empty_response",
                    "message": "Empty response content from model",
                }
            action = extract_json(content)
            if action.get("action") == "error":
                return action
            return validate_action(action, tools=tools)
        except requests.exceptions.Timeout:
            self.last_usage = UsageMetrics(
                latency_ms=round((time.perf_counter() - start) * 1000.0, 2),
                provider=self.provider_name,
                model=self.model_name,
            )
            return {
                "action": "error",
                "error_type": "model_api_timeout",
                "message": f"{self.provider_name} API request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as exc:
            return {
                "action": "error",
                "error_type": "model_api_error",
                "message": f"{self.provider_name} API request failed: {exc}",
            }
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            return {
                "action": "error",
                "error_type": "model_api_error",
                "message": f"Malformed API response: {exc}",
            }
