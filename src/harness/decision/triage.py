import json
import os
import re
from typing import List, Optional

from ..model.router import ModelRouter


def heuristic_rank_files(task: str, candidate_files: List[str], top_k: int = 5) -> List[str]:
    """Deterministically rank repository files by relevance to the task description."""
    if not candidate_files or top_k <= 0:
        return []
    task_lower = (task or "").lower()
    task_tokens = {
        tok for tok in re.findall(r"[a-zA-Z0-9_]{3,}", task_lower)
        if tok not in {"the", "and", "for", "with", "this", "that", "from", "fix", "run", "test", "tests", "file", "files", "code", "update", "verify"}
    }

    scored = []
    for idx, path in enumerate(candidate_files):
        base = os.path.basename(path).lower()
        stem = os.path.splitext(base)[0]
        path_lower = path.lower()
        score = 0
        if base and base in task_lower:
            score += 100
        elif stem and len(stem) >= 3 and stem in task_lower:
            score += 60
        for tok in task_tokens:
            if tok in base:
                score += 25
            elif tok in path_lower:
                score += 10
        if base.startswith("test_") or base.endswith("_test.py"):
            score += 5
        # Prefer shallower paths on ties
        depth = path.count("/")
        scored.append((-score, depth, idx, path))

    scored.sort()
    return [item[3] for item in scored[:top_k]]


def _extract_ranked_list(raw_result: str) -> List[str]:
    text = (raw_result or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\}|\[.*\])", text, re.DOTALL)
        if not match:
            return []
        try:
            parsed = json.loads(match.group(1))
        except json.JSONDecodeError:
            return []

    if isinstance(parsed, list):
        return [str(x).strip() for x in parsed if isinstance(x, str)]
    if isinstance(parsed, dict):
        files = parsed.get("files") or parsed.get("ranked_files") or []
        if isinstance(files, list):
            return [str(x).strip() for x in files if isinstance(x, str)]
    return []


class ContextTriager:
    """Uses a local small model (fast_router) to rank candidate files with deterministic fallback."""

    def __init__(self, router: Optional[ModelRouter] = None):
        self.router = router

    def rank_files(self, task: str, candidate_files: List[str], top_k: int = 5) -> List[str]:
        unique_candidates = list(dict.fromkeys(p for p in candidate_files if p))
        if not unique_candidates or top_k <= 0:
            return []
        if len(unique_candidates) <= top_k:
            return heuristic_rank_files(task, unique_candidates, top_k=top_k)

        fast_client = (
            self.router.role_clients.get("fast_router")
            if self.router is not None
            else None
        )
        if fast_client is None:
            return heuristic_rank_files(task, unique_candidates, top_k=top_k)

        sample = unique_candidates[:80]
        prompt = (
            f"Task: {task}\n"
            f"Candidate files:\n" + "\n".join(f"- {p}" for p in sample) + "\n\n"
            f"Select up to {top_k} most relevant file paths from the list above. "
            f'Respond with JSON: {{"action": "finish", "result": "{{\\"files\\": [\\"...\\"]}}"}}'
        )
        try:
            resp = fast_client.generate(
                prompt,
                system_prompt="You are a fast code-navigation triager. Return only valid JSON listing exact paths from the candidate list.",
            )
            if self.router is not None:
                self.router.record_usage("fast_router", getattr(fast_client, "last_usage", None))

            if isinstance(resp, dict) and resp.get("action") == "finish":
                picked = _extract_ranked_list(str(resp.get("result", "")))
                valid_set = set(unique_candidates)
                filtered = [p for p in picked if p in valid_set]
                if filtered:
                    # Preserve order, dedupe, and pad with heuristic picks if under top_k
                    result = list(dict.fromkeys(filtered))[:top_k]
                    if len(result) < top_k:
                        for fallback in heuristic_rank_files(task, unique_candidates, top_k=len(unique_candidates)):
                            if fallback not in result:
                                result.append(fallback)
                            if len(result) >= top_k:
                                break
                    return result
        except Exception:
            pass

        return heuristic_rank_files(task, unique_candidates, top_k=top_k)
