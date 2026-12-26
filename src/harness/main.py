import argparse
import json
import os
import select
import sys
from .config import load_config
from .state import State, TaskSpec
from .model.client import get_client, get_router, _infer_provider_from_model
from .model.providers.openai_compat import OpenAICompatClient
from .tools.registry import ToolRegistry
from .tools.file_tools import FileReadTool, FileWriteTool, FileEditTool, FileSearchTool, RepoTreeTool, ApplyPatchTool
from .tools.shell import ShellTool
from .tools.git import GitStatusTool, GitDiffTool, GitLogTool
from .tools.code_tools import RunTestTool, InspectProjectTool, FindSymbolTool, FindReferencesTool
from .verification.verifier import Verifier
from .verification.test_runner import TestRunner
from .recovery.recovery import RecoveryManager
from .context.context_manager import ContextManager
from .context.instructions import load_project_instructions
from .events import EventBus, JsonlTrajectorySink, StdoutJsonlSink
from .approvals import ApprovalGate
from .agents.base import build_scoped_registry
from .agents.coordinator import DecisionCoordinator
from .decision.system1 import build_decision_engine
from .modes.registry import MODE_SPECS, select_mode
from .planner import Planner
from .orchestrator import Orchestrator

_STDIN_TIMEOUT = 300  # seconds to wait for evaluator input


def _read_task_from_stdin(timeout: int = _STDIN_TIMEOUT) -> str:
    """Read task from stdin with timeout. Non-blocking on TTY."""
    if sys.stdin.isatty():
        print("Cody is ready. Enter task description (end with Ctrl-D or empty line):")
    else:
        # Piped input — read immediately
        pass

    lines = []
    try:
        # For piped input, just read all
        if not sys.stdin.isatty():
            task = sys.stdin.read().strip()
            return task

        # Interactive — read lines until empty line or EOF
        while True:
            ready, _, _ = select.select([sys.stdin], [], [], timeout)
            if not ready:
                break
            line = sys.stdin.readline()
            if not line:  # EOF
                break
            if line.strip() == "":
                break
            lines.append(line)
    except (EOFError, KeyboardInterrupt):
        pass

    return "".join(lines).strip()


def _resolve_task(args) -> TaskSpec:
    """Resolve task from CLI args, env var, or stdin. Returns TaskSpec."""
    task_text = ""
    source = "cli"

    if args.task:
        task_text = args.task
        source = "cli"
    elif os.environ.get("CODY_TASK", "").strip():
        task_text = os.environ["CODY_TASK"].strip()
        source = "env"
    else:
        task_text = _read_task_from_stdin()
        source = "stdin"

    if not task_text:
        print("Error: No task provided. Supply via --task, CODY_TASK env var, or stdin.")
        sys.exit(1)

    return TaskSpec.from_text(task_text, source=source)


def main():
    parser = argparse.ArgumentParser(description="Cody AI Coding Harness")
    parser.add_argument("--repo", type=str, default=".", help="Path to target repository")
    parser.add_argument("--task", type=str, default="", help="Coding task description")
    parser.add_argument("--provider", type=str, default="", help="Override model provider (e.g. deepseek, qwen, openai, openrouter, ollama)")
    parser.add_argument("--model", type=str, default="", help="Override model ID")
    parser.add_argument("--base-url", type=str, default="", help="Override OpenAI-compatible API base URL")
    parser.add_argument("--trace-dir", type=str, default="", help="Write JSONL trajectory events to this directory")
    parser.add_argument("--events-stdout", action="store_true", help="Stream HarnessEvents as JSONL lines to stdout")
    parser.add_argument("--local-model", type=str, default="", help="Attach a local Ollama model for fast_router/summarizer roles")
    parser.add_argument(
        "--mode",
        type=str,
        default="single",
        choices=["single", "multi_agent", "auto"] + sorted(MODE_SPECS.keys()),
        help="Execution mode or specialization profile (default: single)",
    )
    parser.add_argument(
        "--decision-engine",
        type=str,
        default="local",
        choices=["local", "laya"],
        help="System 1 decision engine backend (default: local)",
    )
    args = parser.parse_args()

    task_spec = _resolve_task(args)

    config = load_config()

    locked_model = os.environ.get("CODY_LOCKED_MODEL", "").strip()

    # Precedence: CLI option > Environment variable > Locked model > Model inference > Config file
    if args.provider:
        provider = args.provider.lower().strip()
    elif os.environ.get("CODY_PROVIDER", "").strip():
        provider = os.environ["CODY_PROVIDER"].lower().strip()
    elif locked_model and _infer_provider_from_model(locked_model):
        provider = _infer_provider_from_model(locked_model)
    elif os.environ.get("CODY_MODEL", "").strip() and _infer_provider_from_model(os.environ["CODY_MODEL"].strip()):
        provider = _infer_provider_from_model(os.environ["CODY_MODEL"].strip())
    else:
        provider = config.model.provider.lower().strip()

    if locked_model:
        if args.model and args.model.strip() != locked_model:
            print(f"Error: Attempted arbitrary model override '{args.model}' rejected: evaluation model is locked to '{locked_model}'.")
            sys.exit(1)
        model_name = locked_model
    elif args.model:
        model_name = args.model.strip()
    elif os.environ.get("CODY_MODEL", "").strip():
        model_name = os.environ["CODY_MODEL"].strip()
    elif provider == config.model.provider.lower().strip():
        model_name = config.model.name.strip()
    else:
        from .model.client import DEFAULT_PROVIDER_MODELS
        model_name = DEFAULT_PROVIDER_MODELS.get(provider, "")

    # Synchronize resolved CLI overrides to environment so all components see consistent settings
    if args.provider:
        os.environ["CODY_PROVIDER"] = provider
    if args.model:
        os.environ["CODY_MODEL"] = model_name

    try:
        if args.base_url:
            model_client = get_client(model_name, provider, base_url=args.base_url)
        else:
            model_client = get_client(model_name, provider)
    except ValueError as e:
        print(f"Error: {e}")
        sys.exit(1)

    model_router = get_router(config, model_client)
    if args.local_model:
        local_client = OpenAICompatClient(
            api_key="",
            model_name=args.local_model.strip(),
            provider_name="ollama",
        )
        model_router.role_clients["fast_router"] = local_client
        model_router.role_clients["summarizer"] = local_client

    event_bus = None
    if args.trace_dir or args.events_stdout:
        event_bus = EventBus()
        if args.trace_dir:
            event_bus.subscribe(JsonlTrajectorySink(args.trace_dir))
        if args.events_stdout:
            event_bus.subscribe(StdoutJsonlSink())

    repo_instructions = load_project_instructions(args.repo)

    registry = ToolRegistry()
    registry.register(FileReadTool(args.repo))
    registry.register(FileWriteTool(args.repo))
    registry.register(FileEditTool(args.repo))
    registry.register(ApplyPatchTool(args.repo))
    registry.register(FileSearchTool(args.repo))
    registry.register(RepoTreeTool(args.repo))
    registry.register(ShellTool(args.repo, timeout=config.agent.timeout_seconds))
    registry.register(GitStatusTool(args.repo))
    registry.register(GitDiffTool(args.repo))
    registry.register(GitLogTool(args.repo))
    registry.register(RunTestTool(args.repo, default_command=config.agent.test_command))
    registry.register(InspectProjectTool(args.repo))
    registry.register(FindSymbolTool(args.repo))
    registry.register(FindReferencesTool(args.repo))

    test_runner = TestRunner(args.repo, test_command=config.agent.test_command)
    verifier = Verifier(test_runner, args.repo)
    max_iters = int(os.environ.get("CODY_MAX_ITERATIONS", config.agent.max_iterations))
    system1 = build_decision_engine(args.decision_engine)

    mode_spec = None
    use_multi_agent = args.mode == "multi_agent"
    if args.mode not in {"single", "multi_agent"}:
        mode_spec = select_mode(args.mode, task_spec.description, system1=system1)
        registry = build_scoped_registry(registry, set(mode_spec.allowed_tools))
        use_multi_agent = mode_spec.execution_style == "multi_agent"
        if mode_spec.system_prompt_addon:
            repo_instructions = f"{repo_instructions}\n\n{mode_spec.system_prompt_addon}".strip()

    approval_gate = ApprovalGate(mode=mode_spec.default_approval_mode) if mode_spec else None

    state = State(
        task=task_spec.description,
        task_spec=task_spec,
        repo_path=args.repo,
        evaluation_report={
            "model_provider": provider,
            "model_name": getattr(model_client, "model_name", None) or model_name,
            "mode": mode_spec.name if mode_spec else args.mode,
        },
    )

    print(f"Starting harness for task: {task_spec.summary}")
    if use_multi_agent:
        coordinator = DecisionCoordinator(
            model_router=model_router,
            tool_registry=registry,
            verifier=verifier,
            repo_path=args.repo,
            system1=system1,
            event_bus=event_bus,
            repo_instructions=repo_instructions,
            approval_gate=approval_gate,
            max_iterations=max_iters,
            max_recovery_attempts=config.agent.max_recovery_attempts,
        )
        final_state = coordinator.run(state)
    else:
        recovery_manager = RecoveryManager(model_client, model_router=model_router)
        context_manager = ContextManager()
        planner = Planner(model_client)
        orchestrator = Orchestrator(
            model_client=model_client,
            tool_registry=registry,
            verifier=verifier,
            recovery_manager=recovery_manager,
            context_manager=context_manager,
            planner=planner,
            max_iterations=max_iters,
            max_recovery_attempts=config.agent.max_recovery_attempts,
            model_router=model_router,
            event_bus=event_bus,
            repo_instructions=repo_instructions,
            approval_gate=approval_gate,
        )
        final_state = orchestrator.run(state)
    print(f"Finished with status: {final_state.status}")
    print(f"Final Result: {final_state.final_result}")
    print(f"Evaluation: {json.dumps(final_state.evaluation_report, sort_keys=True)}")
    if final_state.status == "failed":
        sys.exit(1)

if __name__ == "__main__":
    main()
