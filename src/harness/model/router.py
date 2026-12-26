from typing import Any, Dict, Optional

from .base import BaseModelClient, UsageMetrics

STANDARD_ROLES = ("planner", "coder", "recovery", "fast_router", "summarizer")


class ModelRouter:
    """Routes model calls by role to specialized clients with fallback to primary."""

    def __init__(
        self,
        primary: BaseModelClient,
        role_clients: Optional[Dict[str, BaseModelClient]] = None,
    ):
        self.primary = primary
        self.role_clients: Dict[str, BaseModelClient] = dict(role_clients or {})
        self._usage_by_role: Dict[str, Dict[str, float]] = {}

    def for_role(self, role: str) -> BaseModelClient:
        return self.role_clients.get(role) or self.primary

    def record_usage(self, role: str, usage: Optional[UsageMetrics]) -> None:
        if usage is None:
            return
        bucket = self._usage_by_role.setdefault(
            role,
            {
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "cached_tokens": 0,
                "total_tokens": 0,
                "latency_ms": 0.0,
            },
        )
        bucket["calls"] += 1
        bucket["prompt_tokens"] += int(usage.prompt_tokens)
        bucket["completion_tokens"] += int(usage.completion_tokens)
        bucket["cached_tokens"] += int(usage.cached_tokens)
        bucket["total_tokens"] += int(usage.total_tokens)
        bucket["latency_ms"] = round(bucket["latency_ms"] + float(usage.latency_ms), 2)

    def usage_summary(self) -> Dict[str, Any]:
        prompt_tokens = 0
        completion_tokens = 0
        cached_tokens = 0
        total_tokens = 0
        total_latency_ms = 0.0
        for bucket in self._usage_by_role.values():
            prompt_tokens += int(bucket["prompt_tokens"])
            completion_tokens += int(bucket["completion_tokens"])
            cached_tokens += int(bucket["cached_tokens"])
            total_tokens += int(bucket["total_tokens"])
            total_latency_ms += float(bucket["latency_ms"])
        return {
            "tokens_by_role": {k: dict(v) for k, v in self._usage_by_role.items()},
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "cached_tokens": cached_tokens,
            "total_tokens": total_tokens,
            "total_latency_ms": round(total_latency_ms, 2),
        }
