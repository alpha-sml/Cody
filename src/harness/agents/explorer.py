import os
from typing import List, Optional

from ..decision.system1 import System1DecisionEngine
from ..events import EventBus
from ..model.router import ModelRouter
from ..tools.registry import ToolRegistry
from .base import READ_ONLY_TOOL_NAMES, SubAgentReport, build_scoped_registry


class ExplorerAgent:
    """Read-only localization sub-agent using System 1 scoring + fast_router LLM."""

    def __init__(
        self,
        model_router: ModelRouter,
        tool_registry: ToolRegistry,
        repo_path: str,
        system1: Optional[System1DecisionEngine] = None,
        event_bus: Optional[EventBus] = None,
        max_steps: int = 4,
    ):
        self.model_router = model_router
        self.scoped_registry = build_scoped_registry(tool_registry, READ_ONLY_TOOL_NAMES)
        self.repo_path = repo_path
        self.system1 = system1 or System1DecisionEngine()
        self.event_bus = event_bus
        self.max_steps = max_steps

    def explore(self, task: str) -> SubAgentReport:
        if self.event_bus:
            self.event_bus.emit("subagent_started", phase="EXPLORE", payload={"agent": "explorer", "task": task[:200]})

        tool_calls = 0
        candidates: List[str] = []
        tree_tool = self.scoped_registry.get_tool("repo_tree")
        if tree_tool:
            res = tree_tool.execute(directory=".")
            tool_calls += 1
            if isinstance(res, dict) and res.get("status") == "success":
                repo_abs = os.path.realpath(self.repo_path) if self.repo_path else ""
                for line in str(res.get("tree", "")).splitlines():
                    p = line.strip()
                    if not p:
                        continue
                    if repo_abs and p.startswith(repo_abs):
                        p = os.path.relpath(p, repo_abs)
                    if p in {".", "./"} or p.startswith(".git"):
                        continue
                    if os.path.isfile(os.path.join(self.repo_path or ".", p)):
                        candidates.append(p)

        scored = self.system1.score(task, "Which files are most relevant?", candidates, top_k=5)
        ranked_files = [s.item for s in scored if s.score > 0] or candidates[:5]
        findings: List[str] = []

        fast_client = self.model_router.for_role("fast_router")
        read_schemas = self.scoped_registry.get_all_schemas()
        for _ in range(self.max_steps):
            prompt = (
                f"Task: {task}\n"
                f"Top candidate files (System 1 ranked): {ranked_files}\n"
                f"Findings so far: {findings}\n"
                "You are a READ-ONLY explorer. Call a read-only tool to inspect code or call finish with a concise summary."
            )
            action = fast_client.generate(
                prompt,
                system_prompt="You are a read-only codebase explorer. Never attempt to edit files or run shell commands.",
                tools=read_schemas,
            )
            self.model_router.record_usage("explorer", getattr(fast_client, "last_usage", None))
            if not isinstance(action, dict):
                break
            act_type = action.get("action")
            if act_type == "finish":
                summary = str(action.get("result", "")).strip()
                report = SubAgentReport(
                    agent_role="explorer",
                    status="completed",
                    summary=summary or f"Localized files: {ranked_files}",
                    relevant_files=ranked_files,
                    findings=findings,
                    tool_calls=tool_calls,
                )
                if self.event_bus:
                    self.event_bus.emit("subagent_finished", phase="EXPLORE", payload=report.model_dump())
                return report
            if act_type == "tool_call":
                t_name = str(action.get("tool", ""))
                t_args = action.get("arguments") or {}
                tool = self.scoped_registry.get_tool(t_name)
                if tool is None:
                    # Strictly enforce read-only isolation
                    findings.append(f"Blocked non-read-only tool call: {t_name}")
                    continue
                t_res = tool.execute(**t_args)
                tool_calls += 1
                if isinstance(t_res, dict) and t_res.get("status") == "success":
                    path = t_args.get("path")
                    if isinstance(path, str) and path not in ranked_files:
                        ranked_files.insert(0, path)
                    findings.append(f"{t_name}({t_args}) succeeded")
                else:
                    findings.append(f"{t_name}({t_args}) failed")
            else:
                break

        report = SubAgentReport(
            agent_role="explorer",
            status="completed",
            summary=f"Localized files: {ranked_files}",
            relevant_files=ranked_files,
            findings=findings,
            tool_calls=tool_calls,
        )
        if self.event_bus:
            self.event_bus.emit("subagent_finished", phase="EXPLORE", payload=report.model_dump())
        return report
