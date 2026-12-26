import json
import subprocess

from src.harness.agents.coordinator import DecisionCoordinator
from src.harness.agents.explorer import ExplorerAgent
from src.harness.agents.reviewer import ReviewerAgent
from src.harness.decision.system1 import System1DecisionEngine
from src.harness.events import EventBus
from src.harness.model.base import UsageMetrics
from src.harness.model.router import ModelRouter
from src.harness.state import State
from src.harness.tools.file_tools import FileEditTool, FileReadTool, RepoTreeTool
from src.harness.tools.git import GitDiffTool
from src.harness.tools.registry import ToolRegistry


class _SeqClient:
    def __init__(self, actions):
        self.actions = list(actions)
        self.last_usage = UsageMetrics(prompt_tokens=20, completion_tokens=10, total_tokens=30, latency_ms=1.0)

    def generate(self, prompt, system_prompt=None, tools=None):
        return self.actions.pop(0)


class _PassVerifier:
    def capture_baseline(self):
        return {"changed_files": [], "file_signatures": {}}

    def verify(self, task_spec=None):
        return {
            "status": "success",
            "tests_passed": True,
            "exit_code": 0,
            "changed_files": ["calc.py"],
            "file_signatures": {"calc.py": "sig-after"},
            "acceptance_criteria": {"all_passed": True, "has_failures": False, "has_unresolved": False},
        }


def _init_git(tmp_path):
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    subprocess.run(["git", "init", "-q"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=str(tmp_path), check=True)


def test_explorer_blocks_mutating_tools(tmp_path):
    _init_git(tmp_path)
    reg = ToolRegistry()
    reg.register(RepoTreeTool(str(tmp_path)))
    reg.register(FileEditTool(str(tmp_path)))

    local = _SeqClient([
        {"action": "tool_call", "tool": "file_edit", "arguments": {"path": "calc.py", "old_str": "-", "new_str": "+"}},
        {"action": "finish", "result": "Found calc.py"},
    ])
    router = ModelRouter(primary=local, role_clients={"fast_router": local})
    report = ExplorerAgent(router, reg, str(tmp_path)).explore("Fix add in calc.py")

    assert any("Blocked non-read-only tool call: file_edit" in f for f in report.findings)
    assert "return a - b" in (tmp_path / "calc.py").read_text()


def test_reviewer_approve_and_reject(tmp_path):
    _init_git(tmp_path)
    reg = ToolRegistry()
    reg.register(GitDiffTool(str(tmp_path)))

    rej_client = _SeqClient([{"action": "finish", "result": json.dumps({"approved": False, "feedback": "Missing edge case"})}])
    r_rej = ReviewerAgent(ModelRouter(primary=rej_client), reg, str(tmp_path)).review("Fix calc", ["calc.py"])
    assert r_rej.approved is False
    assert "Missing edge case" in r_rej.feedback

    ok_client = _SeqClient([{"action": "finish", "result": json.dumps({"approved": True, "feedback": "Looks good"})}])
    r_ok = ReviewerAgent(ModelRouter(primary=ok_client), reg, str(tmp_path)).review("Fix calc", ["calc.py"])
    assert r_ok.approved is True


def test_decision_coordinator_explore_code_review_loop(tmp_path):
    _init_git(tmp_path)
    reg = ToolRegistry()
    reg.register(RepoTreeTool(str(tmp_path)))
    reg.register(FileReadTool(str(tmp_path)))
    reg.register(FileEditTool(str(tmp_path)))
    reg.register(GitDiffTool(str(tmp_path)))

    coder = _SeqClient([
        # Round 1: plan + edit
        {"action": "finish", "result": "1. Fix calc.py"},
        {"action": "tool_call", "tool": "file_edit", "arguments": {"path": "calc.py", "old_str": "a - b", "new_str": "a + b"}},
        # Round 2 after reviewer request-changes: plan + finish/no-op edit
        {"action": "finish", "result": "1. Add docstring"},
        {"action": "tool_call", "tool": "file_edit", "arguments": {"path": "calc.py", "old_str": "def add(a, b):", "new_str": "def add(a, b):  # sum"}},
    ])
    fast = _SeqClient([
        {"action": "finish", "result": "Located calc.py"},
        {"action": "finish", "result": json.dumps({"approved": False, "feedback": "Add inline comment"})},
        {"action": "finish", "result": json.dumps({"approved": True, "feedback": "Clean fix"})},
    ])
    router = ModelRouter(primary=coder, role_clients={"fast_router": fast, "reviewer": fast})
    bus = EventBus(run_id="coord-test")
    events = []
    bus.subscribe(lambda e: events.append(e.event_type))

    coord = DecisionCoordinator(
        model_router=router,
        tool_registry=reg,
        verifier=_PassVerifier(),
        repo_path=str(tmp_path),
        system1=System1DecisionEngine(),
        event_bus=bus,
        max_review_rounds=2,
    )
    final = coord.run(State(task="Fix add in calc.py", repo_path=str(tmp_path)))

    assert final.status == "success"
    assert final.evaluation_report["delegation_rounds"] == 2
    assert len(final.evaluation_report["subagent_reports"]) == 3
    assert final.evaluation_report["system1_stats"]["decisions"] >= 1
    assert "coordinator_finished" in events
