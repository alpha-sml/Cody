from datetime import datetime, timezone
import json
import os
import sys
from typing import Any, Callable, Dict, List
import uuid

from pydantic import BaseModel, Field


class HarnessEvent(BaseModel):
    """Language-agnostic event schema suitable for CLI, Web UI, or Rust TUI/Tauri consumers."""

    run_id: str
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    event_type: str
    iteration: int = 0
    phase: str = ""
    payload: Dict[str, Any] = Field(default_factory=dict)


class EventBus:
    """Synchronous pub/sub bus that isolates subscriber errors from harness execution."""

    def __init__(self, run_id: str = ""):
        self.run_id = run_id or uuid.uuid4().hex[:12]
        self._subscribers: List[Callable[[HarnessEvent], None]] = []

    def subscribe(self, callback: Callable[[HarnessEvent], None]) -> None:
        self._subscribers.append(callback)

    def emit(
        self,
        event_type: str,
        iteration: int = 0,
        phase: str = "",
        payload: Dict[str, Any] | None = None,
    ) -> HarnessEvent:
        event = HarnessEvent(
            run_id=self.run_id,
            event_type=event_type,
            iteration=iteration,
            phase=phase,
            payload=dict(payload or {}),
        )
        for cb in list(self._subscribers):
            try:
                cb(event)
            except Exception:
                # Observers must never crash the running harness
                continue
        return event


class JsonlTrajectorySink:
    """Appends HarnessEvents as JSONL lines to <trace_dir>/<run_id>.jsonl."""

    def __init__(self, trace_dir: str):
        self.trace_dir = trace_dir
        os.makedirs(self.trace_dir, exist_ok=True)

    def __call__(self, event: HarnessEvent) -> None:
        path = os.path.join(self.trace_dir, f"{event.run_id}.jsonl")
        with open(path, "a", encoding="utf-8") as f:
            f.write(event.model_dump_json() + "\n")


class StdoutJsonlSink:
    """Streams HarnessEvents as flushed JSONL lines to stdout for subprocess UI clients (e.g. Rust TUI)."""

    def __call__(self, event: HarnessEvent) -> None:
        sys.stdout.write(event.model_dump_json() + "\n")
        sys.stdout.flush()
