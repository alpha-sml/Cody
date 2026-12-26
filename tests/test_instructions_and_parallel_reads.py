from src.harness.context.context_manager import ContextManager
from src.harness.events import EventBus
from src.harness.model.base import UsageMetrics
from src.harness.model.router import ModelRouter
from src.harness.orchestrator import Orchestrator
from src.harness.planner import Planner
from src.harness.recovery.recovery import RecoveryManager
from src.harness.state import State
from src.harness.tools.file_tools import FileReadTool
from src.harness.tools.registry import ToolRegistry


class _SequenceClient:
    def __init__(self, actions):
        self.actions = list(actions)
        self.last_usage = UsageMetrics(prompt_tokens=10, completion_tokens=5, cached_tokens=4, total_tokens=15, latency_ms=2.5)
        self.seen_system_prompts = []

    def generate(self, prompt, system_prompt=None, tools=None):
        self.seen_system_prompts.append(system_prompt or "")
        return self.actions.pop(0)


class _DummyVerifier:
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


def test_parallel_read_only_tools_and_repo_instructions_and_telemetry(tmp_path):
    (tmp_path / "a.txt").write_text("alpha")
    (tmp_path / "b.txt").write_text("beta")

    client = _SequenceClient([
        # Planner response
        {"action": "finish", "result": "1. Read files"},
        # Execution step: parallel read-only tool_calls
        {
            "action": "tool_calls",
            "calls": [
                {"action": "tool_call", "tool": "file_read", "arguments": {"path": "a.txt"}},
                {"action": "tool_call", "tool": "file_read", "arguments": {"path": "b.txt"}},
            ],
        },
        # Finish
        {"action": "finish", "result": "done"},
    ])
    registry = ToolRegistry()
    registry.register(FileReadTool(str(tmp_path)))
    cm = ContextManager()
    bus = EventBus(run_id="par-test")
    events = []
    bus.subscribe(lambda ev: events.append(ev))
    router = ModelRouter(primary=client)

    orch = Orchestrator(
        model_client=client,
        tool_registry=registry,
        verifier=_DummyVerifier(),
        recovery_manager=RecoveryManager(client),
        context_manager=cm,
        planner=Planner(client),
        model_router=router,
        event_bus=bus,
        repo_instructions="Project instructions (AGENTS.md):\nAlways verify.",
    )
    state = State(task="Inspect files", repo_path=str(tmp_path))
    final = orch.run(state)

    assert final.status == "success"
    assert "a.txt" in cm.file_contents
    assert "b.txt" in cm.file_contents
    assert any("AGENTS.md" in sp for sp in client.seen_system_prompts)
    assert final.evaluation_report["tool_calls"] == 2
    assert final.evaluation_report["total_tokens"] > 0
    assert final.evaluation_report["cached_tokens"] > 0
    assert final.evaluation_report["wall_clock_ms"] >= 0
    event_types = [e.event_type for e in events]
    assert "run_started" in event_types
    assert "plan_created" in event_types
    assert "tool_call" in event_types
    assert "verification" in event_types
    assert "run_finished" in event_types
