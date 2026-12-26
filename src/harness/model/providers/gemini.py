import os
import time
from typing import Any, Dict, List, Optional

import requests

from ..base import BaseModelClient, UsageMetrics
from ..boundary import extract_json, validate_action

_GEMINI_DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"


class GeminiClient(BaseModelClient):
    """Native Google Gemini generateContent API client with function calling and usage telemetry."""

    def __init__(
        self,
        api_key: str,
        model_name: str,
        base_url: Optional[str] = None,
        timeout: int = 60,
    ):
        self.api_key = api_key
        self.model_name = model_name
        self.base_url = (base_url or os.environ.get("GEMINI_BASE_URL") or _GEMINI_DEFAULT_BASE_URL).rstrip("/")
        self.timeout = int(os.environ.get("GEMINI_TIMEOUT", str(timeout)))
        self.last_usage: Optional[UsageMetrics] = None

    def _format_tools(self, tools: Optional[List[Dict[str, Any]]]) -> Optional[List[Dict[str, Any]]]:
        if not tools:
            return None
        declarations = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "parameters": t.get("parameters", {"type": "object", "properties": {}}),
            }
            for t in tools
        ]
        return [{"functionDeclarations": declarations}]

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
        url = f"{self.base_url}/models/{self.model_name}:generateContent"
        headers = {
            "x-goog-api-key": self.api_key,
            "Content-Type": "application/json",
        }

        system_parts: List[str] = []
        contents: List[Dict[str, Any]] = []
        for msg in messages:
            role = msg.get("role", "user")
            content = str(msg.get("content", ""))
            if role == "system":
                system_parts.append(content)
            elif role == "assistant":
                contents.append({"role": "model", "parts": [{"text": content}]})
            else:
                if role == "tool":
                    label = msg.get("name") or "tool"
                    content = f"[tool_result:{label}]\n{content}"
                contents.append({"role": "user", "parts": [{"text": content}]})

        payload: Dict[str, Any] = {"contents": contents or [{"role": "user", "parts": [{"text": ""}]}]}
        if system_parts:
            payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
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
                    "message": f"gemini API error {response.status_code}: {response.text}",
                }
            data = response.json()
            meta = data.get("usageMetadata") or {}
            in_tok = int(meta.get("promptTokenCount") or 0)
            out_tok = int(meta.get("candidatesTokenCount") or 0)
            cached_tok = int(meta.get("cachedContentTokenCount") or 0)
            total_tok = int(meta.get("totalTokenCount") or (in_tok + out_tok))
            self.last_usage = UsageMetrics(
                prompt_tokens=in_tok,
                completion_tokens=out_tok,
                cached_tokens=cached_tok,
                total_tokens=total_tok,
                latency_ms=round(latency_ms, 2),
                provider="gemini",
                model=self.model_name,
            )

            candidates = data.get("candidates") or []
            if not candidates:
                return {"action": "error", "error_type": "model_api_error", "message": "No candidates in Gemini response"}
            parts = ((candidates[0].get("content") or {}).get("parts")) or []
            fn_calls = [p["functionCall"] for p in parts if isinstance(p, dict) and "functionCall" in p]
            if fn_calls:
                parsed: List[Dict[str, Any]] = []
                for fc in fn_calls:
                    action = {
                        "action": "tool_call",
                        "tool": fc.get("name"),
                        "arguments": fc.get("args") or {},
                    }
                    validated = validate_action(action, tools=tools)
                    if validated.get("action") == "error":
                        return validated
                    parsed.append(validated)
                if parallel_tool_calls and len(parsed) > 1:
                    return {"action": "tool_calls", "calls": parsed}
                return parsed[0]

            text_parts = [str(p.get("text", "")) for p in parts if isinstance(p, dict) and "text" in p]
            full_text = "\n".join(text_parts).strip()
            if not full_text:
                return {"action": "error", "error_type": "empty_response", "message": "Empty response from Gemini"}
            action = extract_json(full_text)
            if action.get("action") == "error":
                return action
            return validate_action(action, tools=tools)
        except requests.exceptions.Timeout:
            return {"action": "error", "error_type": "model_api_timeout", "message": f"gemini API timed out after {self.timeout}s"}
        except requests.exceptions.RequestException as exc:
            return {"action": "error", "error_type": "model_api_error", "message": f"gemini API request failed: {exc}"}
