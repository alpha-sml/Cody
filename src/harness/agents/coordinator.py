from typing import Any, Dict, List, Optional

from ..approvals import ApprovalGate
from ..checkpoints import CheckpointManager
from ..context.context_manager import ContextManager
from ..decision.system1 import System1DecisionEngine
from ..events import EventBus
from ..model.router import ModelRouter
from ..orchestrator import Orchestrator
from ..planner import Planner
from ..recovery.recovery import RecoveryManager
from ..state import State
from ..tools.registry import ToolRegistry
from .explorer import ExplorerAgent
from .reviewer import ReviewerAgent


class DecisionCoordinator:
    """Devin-style planner + sub-agent decision loop: Explorer -> Coder -> Reviewer."""

    def __init__(
        self,
        model_router: ModelRouter,
        tool_registry: ToolRegistry,
        verifier: Any,
        repo_path: str,
        system1: Optional[System1DecisionEngine] = None,
        event_bus: Optional[EventBus] = None,
        repo_instructions: str = "",
        approval_gate: Optional[ApprovalGate] = None,
        checkpoint_manager: Optional[CheckpointManager] = None,
        max_iterations: int = 15,
        max_recovery_attempts: int = 3,
        max_review_rounds: int = 2,
    ):
        self.model_router = model_router
        self.tool_registry = tool_registry
        self.verifier = verifier
        self.repo_path = repo_path
        self.system1 = system1 or System1DecisionEngine()
        self.event_bus = event_bus
        self.repo_instructions = repo_instructions
        self.approval_gate = approval_gate
        self.checkpoint_manager = checkpoint_manager
        self.max_iterations = max_iterations
        self.max_recovery_attempts = max_recovery_attempts
        self.max_review_rounds = max_review_rounds

    def run(self, state: State) -> State:
        subagent_reports: List[Dict[str, Any]] = []

        # 1. Explore in an isolated read-only context
        explorer = ExplorerAgent(
            model_router=self.model_router,
            tool_registry=self.tool_registry,
            repo_path=self.repo_path,
            system1=self.system1,
            event_bus=self.event_bus,
        )
        explore_report = explorer.explore(state.task)
        subagent_reports.append(explore_report.model_dump())

        # 2. Seed CoderAgent with distilled explorer context (no raw search noise)
        coder_client = self.model_router.for_role("coder")
        planner_client = self.model_router.for_role("planner")
        cm = ContextManager()
        for idx, rf in enumerate(explore_report.relevant_files):
            cm.add_relevant_file(rf, priority=max(50, 90 - idx * 5))

        extra_instructions = self.repo_instructions
        if explore_report.summary:
            addon = f"Explorer findings:\n{explore_report.summary}"
            extra_instructions = f"{extra_instructions}\n\n{addon}".strip() if extra_instructions else addon

        reviewer = ReviewerAgent(
            model_router=self.model_router,
            tool_registry=self.tool_registry,
            repo_path=self.repo_path,
            system1=self.system1,
            event_bus=self.event_bus,
        )

        final_state = state
        delegation_rounds = 0
        for round_idx in range(self.max_review_rounds):
            delegation_rounds = round_idx + 1
            orch = Orchestrator(
                model_client=coder_client,
                tool_registry=self.tool_registry,
                verifier=self.verifier,
                recovery_manager=RecoveryManager(self.model_router.for_role("recovery"), model_router=self.model_router),
                context_manager=cm,
                planner=Planner(planner_client),
                max_iterations=self.max_iterations,
                max_recovery_attempts=self.max_recovery_attempts,
                model_router=self.model_router,
                event_bus=self.event_bus,
                repo_instructions=extra_instructions,
                approval_gate=self.approval_gate,
                checkpoint_manager=self.checkpoint_manager,
            )
            final_state = orch.run(final_state)
            if final_state.status != "success" or not final_state.changed_files:
                break

            # 3. Independent read-only diff review
            review_report = reviewer.review(final_state.task, final_state.changed_files)
            subagent_reports.append(review_report.model_dump())
            if review_report.approved is not False:
                break

            # Feed reviewer feedback into a targeted fix pass
            extra_instructions = (
                f"{extra_instructions}\n\nReviewer feedback (round {delegation_rounds}): {review_report.feedback}"
            ).strip()
            final_state.status = "running"

        # 4. Attach delegation & System 1 telemetry
        usage_summary = self.model_router.usage_summary()
        report = final_state.evaluation_report
        report["subagent_reports"] = subagent_reports
        report["delegation_rounds"] = delegation_rounds
        report["system1_stats"] = self.system1.stats()
        report["tokens_by_role"] = usage_summary["tokens_by_role"]
        report["total_tokens"] = usage_summary["total_tokens"]
        report["cached_tokens"] = usage_summary["cached_tokens"]

        if self.event_bus:
            self.event_bus.emit(
                "coordinator_finished",
                phase="DONE",
                payload={
                    "status": final_state.status,
                    "delegation_rounds": delegation_rounds,
                    "system1_stats": report["system1_stats"],
                },
            )
        return final_state
