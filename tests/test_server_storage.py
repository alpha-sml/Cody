import json
import threading
import time
import urllib.request

from src.server.app import create_server
from src.server.storage import RunStore


def test_run_store_persists_runs_and_events(tmp_path):
    store = RunStore(str(tmp_path / "runs.db"))
    store.save_run("r1", "/repo", "Fix bug", "running")
    store.append_event("r1", {"event_type": "run_started", "phase": "INITIALIZE", "iteration": 0, "payload": {}})
    store.save_run("r1", "/repo", "Fix bug", "success", evaluation_report={"total_tokens": 123})

    listed = store.list_runs()
    assert len(listed) == 1
    assert listed[0]["run_id"] == "r1"
    assert listed[0]["status"] == "success"
    assert listed[0]["evaluation_report"]["total_tokens"] == 123

    full = store.get_run("r1")
    assert full is not None
    assert len(full["events"]) == 1
    assert full["events"][0]["event_type"] == "run_started"


def test_server_persists_and_lists_runs(tmp_path):
    (tmp_path / "README.md").write_text("demo")
    (tmp_path / "Makefile").write_text("test:\n\t@true\n")
    db_file = str(tmp_path / "ui.db")

    server = create_server("127.0.0.1", 0, auth_token="tok", db_path=db_file)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/runs",
            data=json.dumps({"repo_path": str(tmp_path), "task": "Verify system status", "mock_mode": True}).encode(),
            headers={"Content-Type": "application/json", "X-Cody-Token": "tok"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            run_id = json.loads(resp.read().decode())["run_id"]

        for _ in range(40):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/runs/{run_id}", timeout=5) as resp:
                snap = json.loads(resp.read().decode())
            if snap["status"] != "running":
                break
            time.sleep(0.1)

        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/runs", timeout=5) as resp:
            listed = json.loads(resp.read().decode())["runs"]
        assert any(r["run_id"] == run_id for r in listed)
    finally:
        server.shutdown()
        server.server_close()

    # Persists across server restarts
    store = RunStore(db_file)
    assert store.get_run(run_id) is not None
