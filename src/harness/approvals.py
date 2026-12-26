from typing import Any, Callable, Dict, Optional, Tuple

READ_ONLY_CATEGORIES = frozenset({"READ_ONLY"})


class ApprovalGate:
    """Human-in-the-loop approval policy for tool execution.

    Modes:
      - "auto": Allow all tools without prompting (default for CLI/benchmarks).
      - "deny_shell": Allow reads and file edits, deny shell commands.
      - "prompt": Allow read-only tools; consult callback for mutating/shell tools.
    """

    def __init__(
        self,
        mode: str = "auto",
        callback: Optional[Callable[[str, Dict[str, Any]], bool]] = None,
    ):
        self.mode = (mode or "auto").lower().strip()
        self.callback = callback

    def check(
        self,
        tool_name: str,
        category: str,
        arguments: Dict[str, Any],
    ) -> Tuple[bool, str]:
        if category in READ_ONLY_CATEGORIES:
            return True, ""
        if self.mode == "auto":
            return True, ""
        if self.mode == "deny_shell":
            if tool_name == "shell":
                return False, "Shell execution denied by approval policy (deny_shell)."
            return True, ""
        if self.mode == "prompt":
            if self.callback is None:
                return False, f"Tool '{tool_name}' requires approval, but no callback is configured."
            try:
                allowed = bool(self.callback(tool_name, arguments))
            except Exception as exc:
                return False, f"Approval check failed for '{tool_name}': {exc}"
            if allowed:
                return True, ""
            return False, f"User denied execution of tool '{tool_name}'."
        return True, ""
