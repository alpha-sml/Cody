import argparse
from datetime import datetime, timezone
import json
import os
import sys
import tempfile
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, Field

from benchmarks.tasks import BenchmarkTask, get_tasks, materialize_task
from src.harness.context.context_manager import ContextManager
from src.harness.context.instructions import load_project_instructions
from src.harness.agents.coordinator import DecisionCoordinator
from src.harness.decision.system1 import build_decision_engine
from src.harness.events import EventBus, JsonlTrajectorySink
from src.harness.model.base import BaseModelClient
from src.harness.model.client import get_client
from src.harness.model.providers.mock import MockClient
from src.harness.model.providers.openai_compat import OpenAICompatClient
from src.harness.model.router import ModelRouter
from src.harness.orchestrator import Orchestrator
from src.harness.planner import Planner
from src.harness.recovery.recovery import RecoveryManager
from src.harness.state import State, TaskSpec
from src.harness.tools.code_tools import FindReferencesTool, FindSymbolTool, InspectProjectTool, RunTestTool
from src.harness.tools.file_tools import (
    ApplyPatchTool,
    FileEditTool,
    FileReadTool,
    FileSearchTool,
    FileWriteTool,
    RepoTreeTool,
)
from src.harness.tools.git import GitDiffTool, GitLogTool, GitStatusTool
from src.harness.tools.registry import ToolRegistry
from src.harness.tools.shell import ShellTool
from src.harness.verification.test_runner import TestRunner
from src.harness.verification.verifier import Verifier

# Approximate USD per 1M tokens (input, cached_input, output)
MODEL_PRICING_PER_1M: Dict[str, tuple[float, float, float]] = {
    "deepseek-flash": (0.14, 0.014, 0.28),
    "deepseek-chat": (0.27, 0.07, 1.10),
    "qwen-plus": (0.40, 0.10, 1.20),
    "qwen-max": (1.60, 0.40, 6.40),
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "gpt-4o": (2.50, 1.25, 10.00),
}


def estimate_cost_usd(
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
    model_name: str = "",
) -> float:
    m = (model_name or "").lower()
    if not m or "ollama" in m or "mock" in m or ":" in m:
        return 0.0
    in_price, cached_price, out_price = MODEL_PRICING_PER_1M.get(m, (0.50, 0.125, 1.50))
    uncached_prompt = max(0, prompt_tokens - cached_tokens)
    cost = (
        (uncached_prompt * in_price)
        + (cached_tokens * cached_price)
        + (completion_tokens * out_price)
    ) / 1_000_000.0
    return round(cost, 6)


class TaskRunMetrics(BaseModel):
    task_id: str
    category: str
    passed: bool
    completion_status: str = ""
    localized: bool = False
    edit_attempts: int = 0
    edit_failures: int = 0
    edit_apply_rate: float = 1.0
    tool_calls: int = 0
    model_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    tokens_by_role: Dict[str, Any] = Field(default_factory=dict)
    estimated_cost_usd: float = 0.0
    wall_clock_ms: float = 0.0
    trace_file: str = ""


class BenchmarkReport(BaseModel):
    run_name: str
    provider: str
    model: str
    local_model: str = ""
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    summary: Dict[str, Any] = Field(default_factory=dict)
    results: List[TaskRunMetrics] = Field(default_factory=list)


def _build_registry(repo_path: str, test_command: str, timeout: int = 60) -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(FileReadTool(repo_path))
    registry.register(FileWriteTool(repo_path))
    registry.register(FileEditTool(repo_path))
    registry.register(ApplyPatchTool(repo_path))
    registry.register(FileSearchTool(repo_path))
    registry.register(RepoTreeTool(repo_path))
    registry.register(ShellTool(repo_path, timeout=timeout))
    registry.register(GitStatusTool(repo_path))
    registry.register(GitDiffTool(repo_path))
    registry.register(GitLogTool(repo_path))
    registry.register(RunTestTool(repo_path, default_command=test_command))
    registry.register(InspectProjectTool(repo_path))
    registry.register(FindSymbolTool(repo_path))
    registry.register(FindReferencesTool(repo_path))
    return registry


def _compute_localization(task: BenchmarkTask, state: State) -> bool:
    if not task.expected_files:
        return True
    expected_bases = {os.path.basename(p) for p in task.expected_files}
    touched = set(state.changed_files)
    for entry in state.tool_history:
        args = entry.get("args") or {}
        if isinstance(args, dict) and isinstance(args.get("path"), str):
            touched.add(args["path"])
    touched_bases = {os.path.basename(p) for p in touched}
    return bool(expected_bases & touched_bases)


def _compute_edit_stats(state: State) -> tuple[int, int, float]:
    edit_tools = {"file_edit", "apply_patch", "file_write"}
    attempts = 0
    failures = 0
    for entry in state.tool_history:
        if entry.get("tool") in edit_tools:
            attempts += 1
            res = entry.get("result") or {}
            if res.get("status") != "success":
                failures += 1
    rate = round((attempts - failures) / attempts, 4) if attempts > 0 else 1.0
    return attempts, failures, rate


def _summarize_results(results: List[TaskRunMetrics]) -> Dict[str, Any]:
    n = len(results)
    if n == 0:
        return {
            "total_tasks": 0,
            "passed_tasks": 0,
            "pass_at_1": 0.0,
            "localization_rate": 0.0,
            "avg_edit_apply_rate": 0.0,
            "total_tokens": 0,
            "cached_tokens": 0,
            "total_cost_usd": 0.0,
            "avg_latency_ms": 0.0,
        }
    passed = sum(1 for r in results if r.passed)
    localized = sum(1 for r in results if r.localized)
    return {
        "total_tasks": n,
        "passed_tasks": passed,
        "pass_at_1": round(passed / n, 4),
        "localization_rate": round(localized / n, 4),
        "avg_edit_apply_rate": round(sum(r.edit_apply_rate for r in results) / n, 4),
        "total_tokens": sum(r.total_tokens for r in results),
        "cached_tokens": sum(r.cached_tokens for r in results),
        "total_cost_usd": round(sum(r.estimated_cost_usd for r in results), 6),
        "avg_latency_ms": round(sum(r.wall_clock_ms for r in results) / n, 2),
    }


def run_benchmark(
    tasks: List[BenchmarkTask],
    run_name: str = "baseline",
    provider: str = "deepseek",
    model: str = "",
    local_model: str = "",
    base_url: str = "",
    output_dir: str = "",
    mock_mode: bool = False,
    max_iterations: int = 15,
    mode: str = "single",
    client_factory: Optional[Callable[[BenchmarkTask], BaseModelClient]] = None,
) -> BenchmarkReport:
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
    trace_dir = os.path.join(output_dir, "traces") if output_dir else ""

    results: List[TaskRunMetrics] = []
    for task in tasks:
        with tempfile.TemporaryDirectory(prefix=f"cody_bench_{task.task_id}_") as tmp_dir:
            repo_path = materialize_task(task, os.path.join(tmp_dir, task.task_id))

            if client_factory is not None:
                client = client_factory(task)
            elif mock_mode:
                client = MockClient()
            else:
                client = get_client(model, provider, base_url=base_url or None)

            role_clients: Dict[str, BaseModelClient] = {}
            if local_model:
                local_client = OpenAICompatClient(
                    api_key="",
                    model_name=local_model,
                    provider_name="ollama",
                )
                role_clients["fast_router"] = local_client
                role_clients["summarizer"] = local_client

            router = ModelRouter(primary=client, role_clients=role_clients)
            event_bus = EventBus(run_id=f"{run_name}_{task.task_id}")
            trace_file = ""
            if trace_dir:
                event_bus.subscribe(JsonlTrajectorySink(trace_dir))
                trace_file = os.path.join(trace_dir, f"{event_bus.run_id}.jsonl")

            test_cmd = task.test_command
            if test_cmd == "pytest -q":
                test_cmd = f"{sys.executable} -m pytest -q"
            registry = _build_registry(repo_path, test_cmd)
            verifier = Verifier(TestRunner(repo_path, test_command=test_cmd), repo_path)
            task_spec = TaskSpec.from_text(task.prompt, source="benchmark")
            state = State(
                task=task.prompt,
                task_spec=task_spec,
                repo_path=repo_path,
                evaluation_report={
                    "model_provider": "mock" if mock_mode else provider,
                    "model_name": getattr(client, "model_name", None) or model,
                    "mode": mode,
                },
            )
            if mode == "multi_agent":
                coord = DecisionCoordinator(
                    model_router=router,
                    tool_registry=registry,
                    verifier=verifier,
                    repo_path=repo_path,
                    system1=build_decision_engine("local"),
                    event_bus=event_bus,
                    repo_instructions=load_project_instructions(repo_path),
                    max_iterations=max_iterations,
                )
                final_state = coord.run(state)
            else:
                orch = Orchestrator(
                    model_client=client,
                    tool_registry=registry,
                    verifier=verifier,
                    recovery_manager=RecoveryManager(client, model_router=router),
                    context_manager=ContextManager(),
                    planner=Planner(client),
                    max_iterations=max_iterations,
                    model_router=router,
                    event_bus=event_bus,
                    repo_instructions=load_project_instructions(repo_path),
                )
                final_state = orch.run(state)
            report = final_state.evaluation_report
            usage_summary = router.usage_summary()
            edit_attempts, edit_failures, edit_apply_rate = _compute_edit_stats(final_state)
            prompt_tokens = int(usage_summary["prompt_tokens"])
            completion_tokens = int(usage_summary["completion_tokens"])
            cached_tokens = int(usage_summary["cached_tokens"])
            total_tokens = int(usage_summary["total_tokens"])
            effective_model = getattr(client, "model_name", None) or model or ("mock" if mock_mode else provider)

            results.append(
                TaskRunMetrics(
                    task_id=task.task_id,
                    category=task.category,
                    passed=final_state.status == "success",
                    completion_status=str(report.get("completion_status") or ""),
                    localized=_compute_localization(task, final_state),
                    edit_attempts=edit_attempts,
                    edit_failures=edit_failures,
                    edit_apply_rate=edit_apply_rate,
                    tool_calls=int(report.get("tool_calls") or 0),
                    model_calls=int(report.get("model_call_count") or 0),
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cached_tokens=cached_tokens,
                    total_tokens=total_tokens,
                    tokens_by_role=usage_summary["tokens_by_role"],
                    estimated_cost_usd=estimate_cost_usd(
                        prompt_tokens, completion_tokens, cached_tokens, effective_model
                    ),
                    wall_clock_ms=float(report.get("wall_clock_ms") or 0.0),
                    trace_file=trace_file,
                )
            )

    bench_report = BenchmarkReport(
        run_name=run_name,
        provider="mock" if mock_mode else provider,
        model=model or ("mock" if mock_mode else ""),
        local_model=local_model,
        summary=_summarize_results(results),
        results=results,
    )
    if output_dir:
        out_path = os.path.join(output_dir, "report.json")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(bench_report.model_dump_json(indent=2))
    return bench_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Cody v2 benchmark suite")
    parser.add_argument("--run-name", default="baseline")
    parser.add_argument("--provider", default="deepseek")
    parser.add_argument("--model", default="")
    parser.add_argument("--local-model", default="")
    parser.add_argument("--base-url", default="")
    parser.add_argument("--tasks", nargs="*", default=None)
    parser.add_argument("--output-dir", default="")
    parser.add_argument("--max-iterations", type=int, default=15)
    parser.add_argument("--mode", default="single", choices=["single", "multi_agent"])
    parser.add_argument("--mock", action="store_true")
    args = parser.parse_args()

    selected = get_tasks(args.tasks)
    report = run_benchmark(
        tasks=selected,
        run_name=args.run_name,
        provider=args.provider,
        model=args.model,
        local_model=args.local_model,
        base_url=args.base_url,
        output_dir=args.output_dir,
        mock_mode=args.mock,
        max_iterations=args.max_iterations,
        mode=args.mode,
    )
    print(json.dumps(report.summary, indent=2))


if __name__ == "__main__":
    main()
