import json

from src.harness.context.context_manager import ContextManager
from src.harness.events import EventBus
from src.harness.model.base import UsageMetrics
from src.harness.model.router import ModelRouter
from src.harness.orchestrator import Orchestrator
from src.harness.planner import Planner
from src.harness.recovery.recovery import RecoveryManager
from src.harness.state import State
from src.harness.tools.file_tools import FileReadTool, RepoTreeTool
from src.harness.tools.registry import ToolRegistry


class _PrimaryClient:
    def __init__(self, actions):
        self.actions = list(actions)
        self.last_usage = UsageMetrics(prompt_tokens=20, completion_tokens=10, total_tokens=30, latency_ms=1.0)

    def generate(self, prompt, system_prompt=None, tools=None):
        return self.actions.pop(0)


class _LocalSmallClient:
    def __init__(self, ranked):
        self.ranked = ranked
        self.last_usage = UsageMetrics(prompt_tokens=15, completion_tokens=5, total_tokens=20, latency_ms=0.5)

    def generate(self, prompt, system_prompt=None, tools=None):
        return {"action": "finish", "result": json.dumps({"files": self.ranked})}


class _PassVerifier:
    def capture_baseline(self):
        return {"modified": [], "untracked": []}

    def verify(self, task_spec=None):
        return {
            "status": "success",
            "tests_passed": True,
            "exit_code": 0,
            "changed_files": [],
            "acceptance_criteria": {"all_passed": True, "has_failures": False, "has_unresolved": False},
        }


def test_orchestrator_runs_local_triage_and_records_events(tmp_path):
    for name in ["a.py", "b.py", "c.py", "d.py", "e.py", "target.py"]:
        (tmp_path / name).write_text("# file\n")

    primary = _PrimaryClient([
        {"action": "finish", "result": "1. Summarize repository status"},
        {"action": "tool_call", "tool": "file_read", "arguments": {"path": "target.py"}},
        {"action": "finish", "result": "done"},
    ])
    local = _LocalSmallClient(["target.py", "a.py"])
    router = ModelRouter(primary=primary, role_clients={"fast_router": local, "summarizer": local})

    registry = ToolRegistry()
    registry.register(RepoTreeTool(str(tmp_path)))
    registry.register(FileReadTool(str(tmp_path)))
    cm = ContextManager()
    bus = EventBus(run_id="dec-test")
    events = []
    bus.subscribe(lambda ev: events.append(ev))

    orch = Orchestrator(
        model_client=primary,
        tool_registry=registry,
        verifier=_PassVerifier(),
        recovery_manager=RecoveryManager(primary, model_router=router),
        context_manager=cm,
        planner=Planner(primary),
        model_router=router,
        event_bus=bus,
    )
    state = State(task="Summarize repository status", repo_path=str(tmp_path))
    final = orch.run(state)

    assert final.status == "success"
    triage_events = [e for e in events if e.event_type == "triage_completed"]
    assert len(triage_events) == 1
    assert "target.py" in triage_events[0].payload["ranked_files"]
    assert "target.py" in cm.relevant_files
    assert final.evaluation_report["tokens_by_role"]["fast_router"]["total_tokens"] == 20
