import os
from typing import Tuple

from ..tools.file_tools import safe_path

_CANDIDATE_FILES: Tuple[str, ...] = ("AGENTS.md", "CODY.md")


def load_project_instructions(repo_path: str, max_chars: int = 8000) -> str:
    """Safely load AGENTS.md or CODY.md from the target repository root.

    Returns an empty string if neither file exists or cannot be read.
    """
    for filename in _CANDIDATE_FILES:
        try:
            candidate = safe_path(repo_path, filename)
        except ValueError:
            continue
        if os.path.isfile(candidate):
            try:
                with open(candidate, "r", encoding="utf-8", errors="replace") as f:
                    text = f.read().strip()
                if not text:
                    continue
                if len(text) > max_chars:
                    text = text[:max_chars] + "\n...[TRUNCATED]"
                return f"Project instructions ({filename}):\n{text}"
            except OSError:
                continue
    return ""
