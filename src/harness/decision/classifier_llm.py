import json
from typing import Any, Dict, Optional

from ..model.router import ModelRouter
from ..recovery.classifier import classify_failure

KNOWN_CATEGORIES = frozenset({
    "syntax_error",
    "import_error",
    "type_error",
    "file_error",
    "test_failure",
    "timeout",
    "patch_failure",
    "dependency_error",
    "environment_error",
    "tool_error",
    "shell_error",
    "unknown",
})


def classify_failure_hybrid(
    evidence: Dict[str, Any],
    router: Optional[ModelRouter] = None,
) -> Dict[str, Any]:
    """Run deterministic failure classification, consulting fast_router only on ambiguous cases."""
    classified = classify_failure(evidence)
    if classified.get("category") not in {"unknown", "shell_error"}:
        return classified

    fast_client = (
        router.role_clients.get("fast_router")
        if router is not None
        else None
    )
    if fast_client is None:
        return classified

    prompt = (
        f"Command: {classified.get('command', '')}\n"
        f"Exit code: {classified.get('exit_code', -1)}\n"
        f"Error snippet: {str(classified.get('message', ''))[:600]}\n\n"
        f"Choose the single best category from: {sorted(KNOWN_CATEGORIES)}.\n"
        'Respond with JSON: {"action": "finish", "result": "<category>"}'
    )
    try:
        resp = fast_client.generate(
            prompt,
            system_prompt="You are a fast failure classifier. Return exactly one category name from the allowed list.",
        )
        if router is not None:
            router.record_usage("fast_router", getattr(fast_client, "last_usage", None))
        if isinstance(resp, dict) and resp.get("action") == "finish":
            raw = str(resp.get("result", "")).strip().lower()
            candidate = raw
            if raw.startswith("{"):
                try:
                    data = json.loads(raw)
                    candidate = str(data.get("category", "")).strip().lower()
                except json.JSONDecodeError:
                    candidate = ""
            if candidate in KNOWN_CATEGORIES:
                classified["category"] = candidate
                classified["classified_by"] = "fast_router"
    except Exception:
        pass

    return classified
