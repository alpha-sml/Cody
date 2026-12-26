import re
from typing import List, Optional

from ..model.router import ModelRouter

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")
_IMPORTANT_LINE_RE = re.compile(
    r"(FAILED|ERROR|Traceback|File \"|AssertionError|SyntaxError|ImportError|ModuleNotFoundError|TypeError|ValueError|E\s{2,}|===\s*(?:FAILURES|ERRORS|short test summary)|\d+\s+failed)",
    re.IGNORECASE,
)


def deterministic_compact_log(raw_log: str, max_chars: int = 1200) -> str:
    """Strip ANSI codes and noisy PASSED lines, keeping failing traces and summaries."""
    if not raw_log:
        return ""
    cleaned = _ANSI_RE.sub("", raw_log)
    lines = cleaned.splitlines()

    kept: List[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if " PASSED" in line and "FAILED" not in line and "ERROR" not in line:
            continue
        if stripped.startswith("collecting ") or stripped.startswith("platform "):
            continue
        kept.append(line)

    if not kept:
        kept = [ln for ln in lines if ln.strip()]

    # Prioritize important lines if still over max_chars
    joined = "\n".join(kept)
    if len(joined) > max_chars:
        important = [ln for ln in kept if _IMPORTANT_LINE_RE.search(ln)]
        if important:
            joined = "\n".join(important)

    if len(joined) > max_chars:
        head = max_chars // 2
        tail = max_chars - head - 20
        joined = joined[:head] + "\n...[COMPACTED]...\n" + joined[-max(tail, 0):]
    return joined


class LogCompactor:
    """Compacts verbose build/test logs deterministically, using summarizer role only when still large."""

    def __init__(self, router: Optional[ModelRouter] = None, max_chars: int = 1200):
        self.router = router
        self.max_chars = max_chars

    def compact(self, raw_log: str, context_hint: str = "") -> str:
        if not raw_log:
            return ""
        # Check deterministic compaction with a higher cap before invoking an LLM
        pre_compacted = deterministic_compact_log(raw_log, max_chars=max(self.max_chars * 4, 4000))
        if len(pre_compacted) <= self.max_chars:
            return pre_compacted

        summarizer = (
            self.router.role_clients.get("summarizer")
            if self.router is not None
            else None
        )
        if summarizer is None:
            return deterministic_compact_log(pre_compacted, max_chars=self.max_chars)

        prompt = (
            f"Context: {context_hint or 'test/build failure'}\n"
            f"Log output:\n{pre_compacted}\n\n"
            f"Summarize the root cause, failing test names, and exact error line(s) in under {self.max_chars} chars. "
            'Respond with JSON: {"action": "finish", "result": "<concise summary>"}'
        )
        try:
            resp = summarizer.generate(
                prompt,
                system_prompt="You are a concise build/test log compactor. Preserve exact file paths, line numbers, and error messages.",
            )
            if self.router is not None:
                self.router.record_usage("summarizer", getattr(summarizer, "last_usage", None))
            if isinstance(resp, dict) and resp.get("action") == "finish":
                summary = str(resp.get("result", "")).strip()
                if summary:
                    return summary[: self.max_chars]
        except Exception:
            pass

        return deterministic_compact_log(pre_compacted, max_chars=self.max_chars)
