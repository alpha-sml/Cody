import os
import time
from typing import Any, Dict, List, Optional

import requests

from ..base import BaseModelClient, UsageMetrics
from ..boundary import extract_json, validate_action

_ANTHROPIC_DEFAULT_BASE_URL = "https://api.anthropic.com"


class AnthropicClient(BaseModelClient):
    """Native Anthropic Messages API client with ephemeral prompt caching on system blocks."""

    def __init__(
        self,
        api_key: str,
        model_name: str,
        base_url: Optional[str] = None,
        timeout: int = 60,
        max_tokens: int = 4096,
    ):
        self.api_key = api_key
        self.model_name = model_name
        self.base_url = (base_url or os.environ.get("ANTHROPIC_BASE_URL") or _ANTHROPIC_DEFAULT_BASE_URL).rstrip("/")
        self.timeout = int(os.environ.get("ANTHROPIC_TIMEOUT", str(timeout)))
        self.max_tokens = max_tokens
        self.last_usage: Optional[UsageMetrics] = None

    def _format_tools(self, tools: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
        if not tools:
            return None
        return [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "input_schema": t.get("parameters", {"type": "object", "properties": {}}),
            }
            for t in tools
        ]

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
        url = f"{self.base_url}/v1/messages"
        headers = {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }

        system_parts: List[str] = []
        chat_messages: List[Dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role", "user")
            content = str(msg.get("content", ""))
            if role == "system":
                system_parts.append(content)
            elif role == "assistant":
                chat_messages.append({"role": "assistant", "content": content})
            else:
                if role == "tool":
                    label = msg.get("name") or "tool"
                    content = f"[tool_result:{label}]\n{content}"
                chat_messages.append({"role": "user", "content": content})

        payload: Dict[str, Any] = {
            "model": self.model_name,
            "max_tokens": self.max_tokens,
            "messages": chat_messages or [{"role": "user", "content": ""}],
        }
        if system_parts:
            payload["system"] = [
                {
                    "type": "text",
                    "text": "\n\n".join(system_parts),
                    "cache_control": {"type": "ephemeral"},
                }
            ]
        formatted_tools = self._format_tools(tools)
        if formatted_tools:
            payload["tools"] = formatted_tools

        start = time.perf_counter()
        try:
            response = requests.post(url, json=payload, headers=headers, timeout=self.timeout)
            latency_ms = (time.perf_counter() - start) * 1000.0
            if response.status_code != 200:
                return {
                    "action": "error",
                    "error_type": "model_api_error",
                    "message": f"anthropic API error {response.status_code}: {response.text}",
                }
            data = response.json()
            raw_usage = data.get("usage") or {}
            in_tok = int(raw_usage.get("input_tokens") or 0)
            out_tok = int(raw_usage.get("output_tokens") or 0)
            cached_tok = int(raw_usage.get("cache_read_input_tokens") or 0)
            self.last_usage = UsageMetrics(
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                cached_tokens=cached_tok,
                total_tokens=in_tok + out_tok,
                latency_ms=round(latency_ms, 2),
                provider="anthropic",
                model=self.model_name,
            )

            content_blocks = data.get("content") or []
            tool_uses = [b for b in content_blocks if isinstance(b, dict) and b.get("type") == "tool_use"]
            if tool_uses:
                parsed: List[Dict[str, Any]] = []
                for tu in tool_uses:
                    action = {
                        "action": "tool_call",
                        "tool": tu.get("name"),
                        "arguments": tu.get("input") or {},
                    }
                    validated = validate_action(action, tools=tools)
                    if validated.get("action") == "error":
                        return validated
                    parsed.append(validated)
                if parallel_tool_calls and len(parsed) > 1:
                    return {"action": "tool_calls", "calls": parsed}
                return parsed[0]

            text_parts = [str(b.get("text", "")) for b in content_blocks if isinstance(b, dict) and b.get("type") == "text"]
            full_text = "\n".join(text_parts).strip()
            if not full_text:
                return {"action": "error", "error_type": "empty_response", "message": "Empty response from Anthropic"}
            action = extract_json(full_text)
            if action.get("action") == "error":
                return action
            return validate_action(action, tools=tools)
        except requests.exceptions.Timeout:
            return {"action": "error", "error_type": "model_api_timeout", "message": f"anthropic API timed out after {self.timeout}s"}
        except requests.exceptions.RequestException as exc:
            return {"action": "error", "error_type": "model_api_error", "message": f"anthropic API request failed: {exc}"}
