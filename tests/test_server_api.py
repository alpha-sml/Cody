import json
import threading
import time
import urllib.error
import urllib.request

import pytest

from src.server.app import create_server


def _get_json(url: str):
    with urllib.request.urlopen(url, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def _post_json(url: str, payload: dict, token: str = ""):
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Cody-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


def test_server_auth_providers_and_mock_run(tmp_path):
    (tmp_path / "README.md").write_text("demo")
    (tmp_path / "Makefile").write_text("test:\n\t@true\n")

    server = create_server("127.0.0.1", 0, auth_token="test-secret-token")
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        code, health = _get_json(f"http://127.0.0.1:{port}/api/health")
        assert code == 200 and health["status"] == "ok"

        code, providers = _get_json(f"http://127.0.0.1:{port}/api/providers")
        assert code == 200
        assert "ollama" in providers["providers"]
        assert "openai" in providers["providers"]

        # Unauthenticated POST must be rejected
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            _post_json(
                f"http://127.0.0.1:{port}/api/runs",
                {"repo_path": str(tmp_path), "task": "Verify system status", "mock_mode": True},
            )
        assert exc_info.value.code == 403

        # Authenticated POST succeeds
        code, created = _post_json(
            f"http://127.0.0.1:{port}/api/runs",
            {"repo_path": str(tmp_path), "task": "Verify system status", "mock_mode": True},
            token="test-secret-token",
        )
        assert code == 201
        run_id = created["run_id"]

        snap = {}
        for _ in range(40):
            _, snap = _get_json(f"http://127.0.0.1:{port}/api/runs/{run_id}")
            if snap["status"] != "running":
                break
            time.sleep(0.1)

        assert snap["status"] in {"success", "failed"}
        assert any(ev["event_type"] == "run_started" for ev in snap["events"])
    finally:
        server.shutdown()
        server.server_close()
