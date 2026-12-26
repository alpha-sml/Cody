from src.harness.context.context_manager import ContextManager
from src.harness.model.base import BaseModelClient, UsageMetrics
from src.harness.orchestrator import Orchestrator
from src.harness.planner import Planner
from src.harness.recovery.recovery import RecoveryManager
from src.harness.state import State
from src.harness.tools.file_tools import FileReadTool, RepoTreeTool
from src.harness.tools.registry import ToolRegistry


class _MultiTurnClient(BaseModelClient):
    def __init__(self, actions):
        self.actions = list(actions)
        self.message_calls = []
        self.parallel_flags = []
        self.last_usage = UsageMetrics(prompt_tokens=50, completion_tokens=10, cached_tokens=30, total_tokens=60, latency_ms=1.0)

    def generate(self, prompt, system_prompt=None, tools=None):
        # Used by planner
        return {"action": "finish", "result": "1. Read repository files"}

    def generate_messages(self, messages, tools=None, parallel_tool_calls=False):
        self.message_calls.append(messages)
        self.parallel_flags.append(parallel_tool_calls)
        return self.actions.pop(0)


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


def test_orchestrator_uses_native_messages_stable_prefix_and_masking(tmp_path):
    for i in range(6):
        (tmp_path / f"f{i}.txt").write_text(("payload_" * 120) + str(i))

    actions = [
        {"action": "tool_call", "tool": "file_read", "arguments": {"path": f"f{i}.txt"}}
        for i in range(6)
    ] + [{"action": "finish", "result": "done"}]

    client = _MultiTurnClient(actions)
    registry = ToolRegistry()
    registry.register(RepoTreeTool(str(tmp_path)))
    registry.register(FileReadTool(str(tmp_path)))

    orch = Orchestrator(
        model_client=client,
        tool_registry=registry,
        verifier=_PassVerifier(),
        recovery_manager=RecoveryManager(client),
        context_manager=ContextManager(),
        planner=Planner(client),
        max_iterations=15,
    )
    final = orch.run(State(task="Summarize files", repo_path=str(tmp_path)))

    assert final.status == "success"
    assert len(client.message_calls) == 7
    assert all(client.parallel_flags)

    # Static prefix (system + repo context) stays byte-for-byte identical across all turns
    first_prefix = (client.message_calls[0][0], client.message_calls[0][1])
    for call in client.message_calls[1:]:
        assert (call[0], call[1]) == first_prefix

    # By the final turn, older large tool observations are deterministically masked
    last_tool_msgs = [m for m in client.message_calls[-1] if m["role"] == "tool"]
    assert len(last_tool_msgs) == 6
    assert last_tool_msgs[0]["content"].startswith("[masked: file_read (")
    assert last_tool_msgs[-1]["content"].startswith('{"status": "success"')
