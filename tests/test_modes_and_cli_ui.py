import json
import threading
import time
import urllib.request

from benchmarks.runner import run_benchmark
from benchmarks.tasks import get_tasks
from src.harness.decision.system1 import System1DecisionEngine
from src.harness.modes.registry import get_mode, list_modes, select_mode
from src.server.app import create_server


def test_modes_registry_and_scoping():
    names = [m.name for m in list_modes()]
    assert names == ["builder", "planner", "tester", "security", "quant"]

    sec = get_mode("security")
    assert "file_write" not in sec.allowed_tools
    assert "shell" not in sec.allowed_tools
    assert sec.default_approval_mode == "deny_shell"

    planner = get_mode("planner")
    assert "file_edit" not in planner.allowed_tools

    engine = System1DecisionEngine()
    assert select_mode("auto", "Audit auth.py for SQL injection vulnerability", system1=engine).name == "security"
    assert select_mode("auto", "Backtest portfolio sharpe ratio with risk limits", system1=engine).name == "quant"


def test_benchmark_runner_multi_agent_mode():
    tasks = get_tasks(["bug_calc_add"])
    report = run_benchmark(tasks=tasks, run_name="ma-mock", mock_mode=True, max_iterations=2, mode="multi_agent")
    assert report.summary["total_tasks"] == 1


def test_server_modes_endpoint_and_multi_agent_run(tmp_path):
    (tmp_path / "README.md").write_text("demo")
    (tmp_path / "Makefile").write_text("test:\n\t@true\n")

    server = create_server("127.0.0.1", 0, auth_token="tok")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/modes", timeout=5) as resp:
            modes = json.loads(resp.read().decode())["modes"]
        assert {m["name"] for m in modes} == {"builder", "planner", "tester", "security", "quant"}

        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/runs",
            data=json.dumps({
                "repo_path": str(tmp_path),
                "task": "Audit repository security",
                "mode": "security",
                "mock_mode": True,
            }).encode(),
            headers={"Content-Type": "application/json", "X-Cody-Token": "tok"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            run_id = json.loads(resp.read().decode())["run_id"]

        snap = {}
        for _ in range(40):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/runs/{run_id}", timeout=5) as resp:
                snap = json.loads(resp.read().decode())
            if snap["status"] != "running":
                break
            time.sleep(0.1)
        assert snap["status"] in {"success", "failed"}
    finally:
        server.shutdown()
        server.server_close()
