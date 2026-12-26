from typing import Dict, List, Optional, Set

from pydantic import BaseModel, Field

from ..agents.base import READ_ONLY_TOOL_NAMES
from ..decision.system1 import System1DecisionEngine

ALL_STANDARD_TOOLS: Set[str] = READ_ONLY_TOOL_NAMES | {
    "file_write",
    "file_edit",
    "apply_patch",
    "shell",
    "run_tests",
}


class ModeSpec(BaseModel):
    """Declarative specialization profile layered on top of the shared Cody v2 core harness."""

    name: str
    display_name: str
    description: str
    execution_style: str = "single"  # single | multi_agent
    allowed_tools: List[str] = Field(default_factory=lambda: sorted(ALL_STANDARD_TOOLS))
    default_approval_mode: str = "auto"  # auto | deny_shell | prompt
    system_prompt_addon: str = ""
    require_code_change: bool = True


MODE_SPECS: Dict[str, ModeSpec] = {
    "builder": ModeSpec(
        name="builder",
        display_name="Builder",
        description="End-to-end feature implementation and bug fixing (Explorer -> Coder -> Reviewer).",
        execution_style="multi_agent",
        allowed_tools=sorted(ALL_STANDARD_TOOLS),
        default_approval_mode="auto",
        system_prompt_addon="Mode: BUILDER. Implement minimal, clean, well-tested changes that satisfy the task.",
        require_code_change=True,
    ),
    "planner": ModeSpec(
        name="planner",
        display_name="Planner",
        description="Read-only architecture analysis and step-by-step implementation planning.",
        execution_style="single",
        allowed_tools=sorted(READ_ONLY_TOOL_NAMES),
        default_approval_mode="deny_shell",
        system_prompt_addon=(
            "Mode: PLANNER (read-only). Do NOT modify files or run commands. "
            "Inspect the codebase and produce a crisp, file-anchored implementation plan with risks and verification steps."
        ),
        require_code_change=False,
    ),
    "tester": ModeSpec(
        name="tester",
        display_name="Tester",
        description="Reproduction, unit/integration testing, edge-case coverage, and regression verification.",
        execution_style="multi_agent",
        allowed_tools=sorted(ALL_STANDARD_TOOLS),
        default_approval_mode="auto",
        system_prompt_addon=(
            "Mode: TESTER. Focus on writing failing reproduction tests first, edge cases, boundary inputs, "
            "and verifying deterministic pass/fail outcomes."
        ),
        require_code_change=True,
    ),
    "security": ModeSpec(
        name="security",
        display_name="Security Auditor",
        description="Read-only security audit covering OWASP, auth, injection, secrets, and path traversal.",
        execution_style="single",
        allowed_tools=sorted(READ_ONLY_TOOL_NAMES),
        default_approval_mode="deny_shell",
        system_prompt_addon=(
            "Mode: SECURITY AUDITOR (read-only). Audit auth boundaries, input validation, SQL/command injection, "
            "SSRF, path traversal, deserialization, and credential leaks. Report severity, exact file/line, and remediation."
        ),
        require_code_change=False,
    ),
    "quant": ModeSpec(
        name="quant",
        display_name="Quant Finance",
        description="Quantitative finance engineering with lookahead-bias checks, numerical stability, and risk verification.",
        execution_style="multi_agent",
        allowed_tools=sorted(ALL_STANDARD_TOOLS),
        default_approval_mode="auto",
        system_prompt_addon=(
            "Mode: QUANT FINANCE. Check for lookahead bias, survivorship bias, division-by-zero/NaN handling, "
            "floating-point precision, transaction costs, and reproducible seeded backtests."
        ),
        require_code_change=True,
    ),
}


def get_mode(name: str) -> ModeSpec:
    key = (name or "builder").lower().strip()
    if key in MODE_SPECS:
        return MODE_SPECS[key]
    raise ValueError(f"Unknown mode '{name}'. Available modes: {', '.join(sorted(MODE_SPECS))}")


def list_modes() -> List[ModeSpec]:
    return [MODE_SPECS[k] for k in ("builder", "planner", "tester", "security", "quant")]


def select_mode(
    mode_name: str,
    task: str,
    system1: Optional[System1DecisionEngine] = None,
) -> ModeSpec:
    """Resolve an explicit mode, or route 'auto' via Laya-style System 1 decision engine."""
    key = (mode_name or "builder").lower().strip()
    if key == "auto":
        engine = system1 or System1DecisionEngine()
        hints = (
            "Choose specialization: "
            "security (audit vulnerability owasp injection auth secret), "
            "quant (finance backtest sharpe portfolio risk pricing alpha), "
            "tester (test coverage pytest regression edge case reproduce), "
            "planner (plan design architecture roadmap spec), "
            "builder (fix bug implement feature refactor add)."
        )
        decision = engine.choose(task, hints, list(MODE_SPECS.keys()))
        if not decision.abstained and decision.choice in MODE_SPECS:
            return MODE_SPECS[decision.choice]
        # Safe keyword tie-break before defaulting to builder
        t_low = (task or "").lower()
        if any(w in t_low for w in ("security", "vulnerab", "owasp", "injection", "xss", "secret", "audit")):
            return MODE_SPECS["security"]
        if any(w in t_low for w in ("quant", "backtest", "sharpe", "portfolio", "option", "volatility", "alpha")):
            return MODE_SPECS["quant"]
        if any(w in t_low for w in ("write test", "unit test", "pytest", "regression", "coverage")):
            return MODE_SPECS["tester"]
        if any(w in t_low for w in ("architecture", "roadmap", "design plan", "plan how")):
            return MODE_SPECS["planner"]
        return MODE_SPECS["builder"]
    return get_mode(key)
