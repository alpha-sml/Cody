from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
from pydantic import BaseModel


class UsageMetrics(BaseModel):
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    latency_ms: float = 0.0
    provider: str = ""
    model: str = ""


class BaseModelClient(ABC):
    api_key: Optional[str] = None
    model_name: Optional[str] = None
    last_usage: Optional[UsageMetrics] = None

    @abstractmethod
    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Generate structured action.
        Returns a dict representing the action to take.
        """
        pass

    def generate_messages(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        parallel_tool_calls: bool = False,
    ) -> Dict[str, Any]:
        """
        Multi-turn interface compatible with provider prompt caching.
        Falls back to single-turn generate() for legacy/mock clients.
        """
        system_parts: List[str] = []
        conversation_parts: List[str] = []
        for msg in messages:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            if role == "system":
                system_parts.append(str(content))
            else:
                conversation_parts.append(f"[{role}]\n{content}")
        system_prompt = "\n\n".join(system_parts) if system_parts else None
        prompt = "\n\n".join(conversation_parts)
        return self.generate(prompt, system_prompt=system_prompt, tools=tools)
