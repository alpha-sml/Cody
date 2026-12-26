import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import threading
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
import uuid

from src.harness.approvals import ApprovalGate
from src.harness.agents.base import build_scoped_registry
from src.harness.agents.coordinator import DecisionCoordinator
from src.harness.checkpoints import CheckpointManager
from src.harness.decision.system1 import build_decision_engine
from src.harness.modes.registry import list_modes, select_mode
from src.harness.context.context_manager import ContextManager
from src.harness.context.instructions import load_project_instructions
from src.harness.events import EventBus, HarnessEvent
from src.harness.model.client import DEFAULT_PROVIDER_MODELS, SUPPORTED_PROVIDERS, get_client
from src.harness.model.providers.anthropic import AnthropicClient
from src.harness.model.providers.deepseek import DeepSeekClient
from src.harness.model.providers.gemini import GeminiClient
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
from src.server.storage import RunStore

_STATIC_DIR = os.path.join(os.path.dirname(__file__), "static")
MAX_RUNS = 50
_ALLOWED_ORIGIN_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _is_valid_origin(origin: str) -> bool:
    if not origin:
        return True
    try:
        host = (urlparse(origin).hostname or "").lower()
    except Exception:
        return False
    return host in _ALLOWED_ORIGIN_HOSTS


class _PendingApproval:
    def __init__(self, approval_id: str, tool_name: str, arguments: Dict[str, Any]):
        self.approval_id = approval_id
        self.tool_name = tool_name
        self.arguments = arguments
        self.event = threading.Event()
        self.approved: bool = False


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
        self._cond = threading.Condition()
        self._pending_approvals: Dict[str, _PendingApproval] = {}

    def add_event(self, event: HarnessEvent) -> None:
        with self._cond:
            self.events.append(event.model_dump())
            self._cond.notify_all()

    def set_finished(self, status: str, report: Optional[Dict[str, Any]] = None, error: str = "") -> None:
        with self._cond:
            if report is not None:
                self.evaluation_report = dict(report)
            if error:
                self.error = error
            self.status = status
            self._cond.notify_all()

    def wait_for_events(self, sent_count: int, timeout: float = 5.0) -> tuple[List[Dict[str, Any]], str]:
        with self._cond:
            if sent_count >= len(self.events) and self.status == "running":
                self._cond.wait(timeout=timeout)
            return list(self.events[sent_count:]), self.status

    def request_approval(self, bus: EventBus, tool_name: str, arguments: Dict[str, Any], timeout: float = 120.0) -> bool:
        approval_id = uuid.uuid4().hex[:8]
        pending = _PendingApproval(approval_id, tool_name, arguments)
        with self._cond:
            self._pending_approvals[approval_id] = pending
        bus.emit(
            "approval_requested",
            payload={"approval_id": approval_id, "tool": tool_name, "arguments": arguments},
        )
        pending.event.wait(timeout=timeout)
        with self._cond:
            self._pending_approvals.pop(approval_id, None)
        return pending.approved

    def resolve_approval(self, approval_id: str, approved: bool) -> bool:
        with self._cond:
            pending = self._pending_approvals.get(approval_id)
            if pending is None:
                return False
            pending.approved = bool(approved)
            pending.event.set()
            return True

    def snapshot(self) -> Dict[str, Any]:
        with self._cond:
            return {
                "run_id": self.run_id,
                "repo_path": self.repo_path,
                "task": self.task,
                "status": self.status,
                "error": self.error,
                "events": list(self.events),
                "checkpoints": self.checkpoint_manager.list_checkpoints(),
                "pending_approvals": [
                    {"approval_id": p.approval_id, "tool": p.tool_name, "arguments": p.arguments}
                    for p in self._pending_approvals.values()
                ],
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
    if p == "anthropic":
        return AnthropicClient(api_key, m, base_url=base_url or None)
    if p == "gemini":
        return GeminiClient(api_key, m, base_url=base_url or None)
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
    def __init__(self, auth_token: str, store: Optional[RunStore] = None) -> None:
        self.auth_token = auth_token
        self.store = store
        self.runs: Dict[str, RunRecord] = {}
        self.run_order: List[str] = []
        self.lock = threading.Lock()

    def _evict_if_needed(self) -> None:
        while len(self.run_order) >= MAX_RUNS:
            evict_idx = None
            for i, rid in enumerate(self.run_order):
                rec = self.runs.get(rid)
                if rec and rec.status != "running":
                    evict_idx = i
                    break
            if evict_idx is None:
                break
            rid = self.run_order.pop(evict_idx)
            self.runs.pop(rid, None)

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
        mode_name = str(payload.get("mode") or "single").strip()
        decision_engine = str(payload.get("decision_engine") or "local").strip()
        mock_mode = bool(payload.get("mock_mode", False))
        test_command = str(payload.get("test_command") or "make test").strip()

        cp_mgr = CheckpointManager(repo_path)
        record = RunRecord(run_id, repo_path, task, cp_mgr)
        with self.lock:
            self._evict_if_needed()
            self.runs[run_id] = record
            self.run_order.append(run_id)
        if self.store is not None:
            self.store.save_run(run_id, repo_path, task, "running")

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
                if self.store is not None:
                    bus.subscribe(lambda ev: self.store.append_event(run_id, ev.model_dump()))

                system1 = build_decision_engine(decision_engine)
                registry = _build_registry(repo_path, test_command)
                repo_instructions = load_project_instructions(repo_path)
                mode_spec = None
                use_multi_agent = mode_name == "multi_agent"
                if mode_name not in {"single", "multi_agent"}:
                    mode_spec = select_mode(mode_name, task, system1=system1)
                    registry = build_scoped_registry(registry, set(mode_spec.allowed_tools))
                    use_multi_agent = mode_spec.execution_style == "multi_agent"
                    if mode_spec.system_prompt_addon:
                        repo_instructions = f"{repo_instructions}\n\n{mode_spec.system_prompt_addon}".strip()

                effective_approval = approval_mode or (mode_spec.default_approval_mode if mode_spec else "auto")
                cb = (
                    (lambda t_name, t_args: record.request_approval(bus, t_name, t_args))
                    if effective_approval == "prompt"
                    else None
                )
                verifier = Verifier(TestRunner(repo_path, test_command=test_command), repo_path)
                spec = TaskSpec.from_text(task, source="ui")
                state = State(
                    task=task,
                    task_spec=spec,
                    repo_path=repo_path,
                    evaluation_report={
                        "model_provider": "mock" if mock_mode else provider,
                        "model_name": getattr(client, "model_name", None) or model,
                        "mode": mode_spec.name if mode_spec else mode_name,
                    },
                )
                if use_multi_agent:
                    coord = DecisionCoordinator(
                        model_router=router,
                        tool_registry=registry,
                        verifier=verifier,
                        repo_path=repo_path,
                        system1=system1,
                        event_bus=bus,
                        repo_instructions=repo_instructions,
                        approval_gate=ApprovalGate(mode=effective_approval, callback=cb),
                        checkpoint_manager=cp_mgr,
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
                        model_router=router,
                        event_bus=bus,
                        repo_instructions=repo_instructions,
                        approval_gate=ApprovalGate(mode=effective_approval, callback=cb),
                        checkpoint_manager=cp_mgr,
                    )
                    final_state = orch.run(state)
                record.set_finished(final_state.status, report=final_state.evaluation_report)
                if self.store is not None:
                    self.store.save_run(run_id, repo_path, task, final_state.status, evaluation_report=final_state.evaluation_report)
            except Exception as exc:
                record.set_finished("failed", error=str(exc))
                if self.store is not None:
                    self.store.save_run(run_id, repo_path, task, "failed", error=str(exc))

        threading.Thread(target=_worker, daemon=True).start()
        return run_id


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    auth_token: Optional[str] = None,
    db_path: Optional[str] = None,
) -> ThreadingHTTPServer:
    token = auth_token or secrets.token_urlsafe(24)
    store = RunStore(db_path) if db_path else None
    state = _ServerState(auth_token=token, store=store)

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

        def _check_post_auth(self) -> bool:
            origin = self.headers.get("Origin", "")
            if not _is_valid_origin(origin):
                self._send_json(403, {"error": "Forbidden origin"})
                return False
            provided = self.headers.get("X-Cody-Token", "")
            if not secrets.compare_digest(provided, state.auth_token):
                self._send_json(403, {"error": "Missing or invalid X-Cody-Token"})
                return False
            return True

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/" or path == "/index.html":
                index_file = os.path.join(_STATIC_DIR, "index.html")
                with open(index_file, "r", encoding="utf-8") as f:
                    html = f.read().replace("__CODY_TOKEN__", state.auth_token)
                content = html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return

            if path == "/api/health":
                self._send_json(200, {"status": "ok", "version": "2.0"})
                return

            if path == "/api/modes":
                self._send_json(200, {"modes": [m.model_dump() for m in list_modes()]})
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
                try:
                    while True:
                        new_events, status = record.wait_for_events(sent, timeout=5.0)
                        for ev_dict in new_events:
                            self.wfile.write(f"data: {json.dumps(ev_dict)}\n\n".encode("utf-8"))
                            self.wfile.flush()
                            sent += 1
                        if status != "running" and not new_events:
                            break
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return

            if path == "/api/runs":
                if state.store is not None:
                    runs = state.store.list_runs(limit=25)
                else:
                    with state.lock:
                        runs = [state.runs[rid].snapshot() for rid in reversed(state.run_order[-25:]) if rid in state.runs]
                self._send_json(200, {"runs": runs})
                return

            if path.startswith("/api/runs/"):
                run_id = path[len("/api/runs/") :].strip("/")
                record = state.runs.get(run_id)
                if record:
                    self._send_json(200, record.snapshot())
                    return
                if state.store is not None:
                    stored = state.store.get_run(run_id)
                    if stored:
                        self._send_json(200, stored)
                        return
                self._send_json(404, {"error": "Run not found"})
                return

            self._send_json(404, {"error": "Not found"})

        def do_POST(self) -> None:
            if not self._check_post_auth():
                return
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

            if path.startswith("/api/runs/") and path.endswith("/approve"):
                run_id = path[len("/api/runs/") : -len("/approve")].strip("/")
                record = state.runs.get(run_id)
                if not record:
                    self._send_json(404, {"error": "Run not found"})
                    return
                body = self._read_json()
                approval_id = str(body.get("approval_id") or "")
                approved = bool(body.get("approved", False))
                ok = record.resolve_approval(approval_id, approved)
                self._send_json(200 if ok else 404, {"resolved": ok, "approval_id": approval_id})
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

    server = ThreadingHTTPServer((host, port), Handler)
    server.auth_token = token  # type: ignore[attr-defined]
    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Cody v2 lightweight local UI server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--db-path", default=".cody/ui_runs.db")
    args = parser.parse_args()

    server = create_server(args.host, args.port, db_path=args.db_path)
    print(f"Cody v2 UI running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()
