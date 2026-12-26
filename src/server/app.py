import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import time
from typing import Any, Dict, List, Optional
import uuid

from src.harness.approvals import ApprovalGate
from src.harness.checkpoints import CheckpointManager
from src.harness.context.context_manager import ContextManager
from src.harness.context.instructions import load_project_instructions
from src.harness.events import EventBus, HarnessEvent
from src.harness.model.client import DEFAULT_PROVIDER_MODELS, SUPPORTED_PROVIDERS, get_client
from src.harness.model.providers.deepseek import DeepSeekClient
from src.harness.model.providers.mock import MockClient
from src.harness.model.providers.openai_compat import DEFAULT_BASE_URLS, OpenAICompatClient
from src.harness.model.providers.qwen import QwenClient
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

_STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")


class RunRecord:
    def __init__(self, run_id: str, repo_path: str, task: str, checkpoint_manager: CheckpointManager):
        self.run_id = run_id
        self.repo_path = repo_path
        self.task = task
        self.status = "running"
        self.events: List[Dict[str, Any]] = []
        self.evaluation_report: Dict[str, Any] = {}
        self.error: str = ""
        self.checkpoint_manager = checkpoint_manager
        self._lock = threading.Lock()

    def add_event(self, event: HarnessEvent) -> None:
        with self._lock:
            self.events.append(event.model_dump())

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "run_id": self.run_id,
                "repo_path": self.repo_path,
                "task": self.task,
                "status": self.status,
                "error": self.error,
                "events": list(self.events),
                "checkpoints": self.checkpoint_manager.list_checkpoints(),
                "evaluation_report": dict(self.evaluation_report),
            }


def _build_byok_client(provider: str, model: str, api_key: str, base_url: str, mock_mode: bool):
    if mock_mode or provider == "mock":
        return MockClient()
    p = (provider or "deepseek").lower().strip()
    m = (model or DEFAULT_PROVIDER_MODELS.get(p, "")).strip()
    if p == "deepseek":
        return DeepSeekClient(api_key, m)
    if p == "qwen":
        return QwenClient(api_key, m)
    if p in {"openai", "openrouter", "ollama", "openai_compat"}:
        return OpenAICompatClient(
            api_key=api_key,
            model_name=m,
            base_url=base_url or DEFAULT_BASE_URLS.get(p),
            provider_name=p,
        )
    return get_client(m, p, base_url=base_url or None)


def _build_registry(repo_path: str, test_command: str = "make test") -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(FileReadTool(repo_path))
    registry.register(FileWriteTool(repo_path))
    registry.register(FileEditTool(repo_path))
    registry.register(ApplyPatchTool(repo_path))
    registry.register(FileSearchTool(repo_path))
    registry.register(RepoTreeTool(repo_path))
    registry.register(ShellTool(repo_path, timeout=60))
    registry.register(GitStatusTool(repo_path))
    registry.register(GitDiffTool(repo_path))
    registry.register(GitLogTool(repo_path))
    registry.register(RunTestTool(repo_path, default_command=test_command))
    registry.register(InspectProjectTool(repo_path))
    registry.register(FindSymbolTool(repo_path))
    registry.register(FindReferencesTool(repo_path))
    return registry


class _ServerState:
    def __init__(self) -> None:
        self.runs: Dict[str, RunRecord] = {}
        self.lock = threading.Lock()

    def start_run(self, payload: Dict[str, Any]) -> str:
        run_id = uuid.uuid4().hex[:10]
        repo_path = str(payload.get("repo_path") or ".").strip()
        task = str(payload.get("task") or "").strip()
        provider = str(payload.get("provider") or "deepseek").strip()
        model = str(payload.get("model") or "").strip()
        api_key = str(payload.get("api_key") or "").strip()  # Session-scoped only; never persisted
        base_url = str(payload.get("base_url") or "").strip()
        local_model = str(payload.get("local_model") or "").strip()
        approval_mode = str(payload.get("approval_mode") or "auto").strip()
        mock_mode = bool(payload.get("mock_mode", False))
        test_command = str(payload.get("test_command") or "make test").strip()

        cp_mgr = CheckpointManager(repo_path)
        record = RunRecord(run_id, repo_path, task, cp_mgr)
        with self.lock:
            self.runs[run_id] = record

        def _worker() -> None:
            try:
                client = _build_byok_client(provider, model, api_key, base_url, mock_mode)
                role_clients = {}
                if local_model:
                    local_client = OpenAICompatClient(
                        api_key="",
                        model_name=local_model,
                        provider_name="ollama",
                    )
                    role_clients["fast_router"] = local_client
                    role_clients["summarizer"] = local_client
                router = ModelRouter(primary=client, role_clients=role_clients)
                bus = EventBus(run_id=run_id)
                bus.subscribe(record.add_event)

                orch = Orchestrator(
                    model_client=client,
                    tool_registry=_build_registry(repo_path, test_command),
                    verifier=Verifier(TestRunner(repo_path, test_command=test_command), repo_path),
                    recovery_manager=RecoveryManager(client, model_router=router),
                    context_manager=ContextManager(),
                    planner=Planner(client),
                    model_router=router,
                    event_bus=bus,
                    repo_instructions=load_project_instructions(repo_path),
                    approval_gate=ApprovalGate(mode=approval_mode),
                    checkpoint_manager=cp_mgr,
                )
                spec = TaskSpec.from_text(task, source="ui")
                state = State(
                    task=task,
                    task_spec=spec,
                    repo_path=repo_path,
                    evaluation_report={
                        "model_provider": "mock" if mock_mode else provider,
                        "model_name": getattr(client, "model_name", None) or model,
                    },
                )
                final_state = orch.run(state)
                record.evaluation_report = dict(final_state.evaluation_report)
                record.status = final_state.status
            except Exception as exc:
                record.error = str(exc)
                record.status = "failed"

        threading.Thread(target=_worker, daemon=True).start()
        return run_id


def create_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    state = _ServerState()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, data: Dict[str, Any]) -> None:
            body = json.dumps(data).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/" or path == "/index.html":
                index_file = os.path.join(_STATIC_DIR, "index.html")
                with open(index_file, "rb") as f:
                    content = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return

            if path == "/api/health":
                self._send_json(200, {"status": "ok", "version": "2.0"})
                return

            if path == "/api/providers":
                self._send_json(200, {
                    "providers": sorted(SUPPORTED_PROVIDERS),
                    "defaults": DEFAULT_PROVIDER_MODELS,
                    "local_default_url": DEFAULT_BASE_URLS["ollama"],
                })
                return

            if path.startswith("/api/runs/") and path.endswith("/events"):
                run_id = path[len("/api/runs/") : -len("/events")].strip("/")
                record = state.runs.get(run_id)
                if not record:
                    self._send_json(404, {"error": "Run not found"})
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                sent = 0
                while True:
                    snap = record.snapshot()
                    while sent < len(snap["events"]):
                        ev = json.dumps(snap["events"][sent])
                        self.wfile.write(f"data: {ev}\n\n".encode("utf-8"))
                        self.wfile.flush()
                        sent += 1
                    if snap["status"] != "running" and sent >= len(snap["events"]):
                        break
                    time.sleep(0.15)
                return

            if path.startswith("/api/runs/"):
                run_id = path[len("/api/runs/") :].strip("/")
                record = state.runs.get(run_id)
                if not record:
                    self._send_json(404, {"error": "Run not found"})
                    return
                self._send_json(200, record.snapshot())
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/api/runs":
                try:
                    payload = self._read_json()
                except json.JSONDecodeError:
                    self._send_json(400, {"error": "Invalid JSON body"})
                    return
                if not str(payload.get("task") or "").strip():
                    self._send_json(400, {"error": "task is required"})
                    return
                run_id = state.start_run(payload)
                self._send_json(201, {"run_id": run_id})
                return

            if path.startswith("/api/runs/") and path.endswith("/rollback"):
                run_id = path[len("/api/runs/") : -len("/rollback")].strip("/")
                record = state.runs.get(run_id)
                if not record:
                    self._send_json(404, {"error": "Run not found"})
                    return
                body = self._read_json()
                cp_id = str(body.get("checkpoint_id") or "")
                ok = record.checkpoint_manager.restore(cp_id)
                self._send_json(200 if ok else 400, {"restored": ok, "checkpoint_id": cp_id})
                return

            self._send_json(404, {"error": "Not found"})

    return ThreadingHTTPServer((host, port), Handler)


def main() -> None:
    parser = argparse.ArgumentParser(description="Cody v2 lightweight local UI server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()

    server = create_server(args.host, args.port)
    print(f"Cody v2 UI running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()
