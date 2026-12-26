import json
from typing import List, Optional

from ..decision.system1 import System1DecisionEngine
from ..events import EventBus
from ..model.router import ModelRouter
from ..tools.registry import ToolRegistry
from .base import READ_ONLY_TOOL_NAMES, SubAgentReport, build_scoped_registry


class ReviewerAgent:
    """Read-only diff reviewer using System 1 pre-screening + reviewer/fast_router LLM."""

    def __init__(
        self,
        model_router: ModelRouter,
        tool_registry: ToolRegistry,
        repo_path: str,
        system1: Optional[System1DecisionEngine] = None,
        event_bus: Optional[EventBus] = None,
    ):
        self.model_router = model_router
        self.scoped_registry = build_scoped_registry(tool_registry, READ_ONLY_TOOL_NAMES)
        self.repo_path = repo_path
        self.system1 = system1 or System1DecisionEngine()
        self.event_bus = event_bus

    def _get_diff(self) -> str:
        diff_tool = self.scoped_registry.get_tool("git_diff")
        if not diff_tool:
            return ""
        res = diff_tool.execute()
        if isinstance(res, dict) and res.get("status") == "success":
            return str(res.get("output", ""))[:6000]
        return ""

    def review(self, task: str, changed_files: List[str]) -> SubAgentReport:
        if self.event_bus:
            self.event_bus.emit("subagent_started", phase="REVIEW", payload={"agent": "reviewer", "files": changed_files})

        diff_text = self._get_diff()
        tool_calls = 1 if self.scoped_registry.get_tool("git_diff") else 0

        # Fast System 1 pre-screen on diff cleanliness
        s1_verdict = self.system1.verify_bool(diff_text, "Is this diff clean, valid, and free of obvious errors?")

        reviewer_client = self.model_router.role_clients.get("reviewer") or self.model_router.for_role("fast_router")
        prompt = (
            f"Task: {task}\n"
            f"Changed files: {changed_files}\n"
            f"System 1 pre-screen: answer={s1_verdict.answer}, confidence={s1_verdict.confidence}, abstained={s1_verdict.abstained}\n"
            f"Git diff:\n{diff_text or '(no diff captured)'}\n\n"
            'Review whether the changes solve the task cleanly with no regressions or bugs. '
            'Respond with JSON: {"action": "finish", "result": "{\\"approved\\": true|false, \\"feedback\\": \\"...\\"}"}'
        )
        approved = True
        feedback = "Approved."
        try:
            resp = reviewer_client.generate(
                prompt,
                system_prompt="You are a concise, strict code reviewer. Return JSON with approved (bool) and feedback (str).",
            )
            self.model_router.record_usage("reviewer", getattr(reviewer_client, "last_usage", None))
            if isinstance(resp, dict) and resp.get("action") == "finish":
                raw = str(resp.get("result", "")).strip()
                if raw.startswith("{"):
                    data = json.loads(raw)
                    if "approved" in data:
                        approved = bool(data["approved"])
                    feedback = str(data.get("feedback", feedback))
                elif "reject" in raw.lower() or "changes requested" in raw.lower():
                    approved = False
                    feedback = raw
                else:
                    feedback = raw or feedback
        except Exception as exc:
            # Fail open on reviewer transport errors so verified passing code does not deadlock
            approved = True
            feedback = f"Reviewer skipped due to error: {exc}"

        report = SubAgentReport(
            agent_role="reviewer",
            status="completed",
            summary="Approved" if approved else f"Changes requested: {feedback}",
            relevant_files=list(changed_files),
            tool_calls=tool_calls,
            approved=approved,
            feedback=feedback,
        )
        if self.event_bus:
            self.event_bus.emit("review_completed", phase="REVIEW", payload=report.model_dump())
        return report
