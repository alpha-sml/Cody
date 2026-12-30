# Cody v2

**A modular, BYOK autonomous coding agent harness with Laya-style System 1 decision routing, Devin-style multi-agent coordination, specialized domain modes, A/B benchmarking, and lightweight local/Rust UIs.**

<div align="center">

[![Python Version](https://img.shields.io/badge/python-3.11%2B-3776AB?style=flat-square&logo=python&logoColor=white)](requirements.txt)
[![Tests](https://img.shields.io/badge/tests-301%20passing-success?style=flat-square&logo=pytest&logoColor=white)](tests/)
[![Providers](https://img.shields.io/badge/BYOK-OpenAI%20%7C%20Anthropic%20%7C%20Gemini%20%7C%20DeepSeek%20%7C%20Qwen%20%7C%20Ollama-6366F1?style=flat-square)](src/harness/model/client.py)
[![Decision Layer](https://img.shields.io/badge/decision-System%201%20(Laya)%20%2B%20Multi--Agent-0EA5E9?style=flat-square)](src/harness/decision/system1.py)
[![Credential Isolation](https://img.shields.io/badge/credentials-subprocess%20isolated-8B5CF6?style=flat-square)](src/harness/tools/env.py)

[Overview](#overview) • [Architecture](#architecture) • [Specialized Modes](#specialized-modes) • [Quick Start](#quick-start) • [CLI Reference](#cli-reference) • [Benchmarks](#benchmarking--ab-comparison) • [UI Options](#ui-options)

</div>

> **Successor to Legacy Cody:** This repository builds upon the archived legacy harness (`Cody-Legacy-Version`) with universal BYOK providers, local small-model routing, prompt-cache-friendly multi-turn history, surgical edits, multi-agent coordination, specialized modes, benchmarking, and UIs.

---

## Overview

Cody v2 combines a hardened single core harness with pluggable specialization profiles, hybrid System 1 / System 2 decision routing, and strict security boundaries:

| Capability | Description |
|:---|:---|
| **Universal BYOK + Local OSS** | DeepSeek, Qwen, OpenAI, OpenRouter, generic OpenAI-compatible APIs, native **Anthropic** (ephemeral prompt caching), native **Gemini**, and key-less local **Ollama / llama.cpp / MLX / vLLM**. |
| **Role-Based `ModelRouter`** | Routes `planner`, `coder`, `recovery`, `fast_router`, `summarizer`, and `reviewer` independently, falling back cleanly to the primary model when a role is unset. |
| **Laya-Style System 1 Engine** | Fast non-autoregressive `choose()`, `score()`, and `verify_bool()` decisions with calibrated confidence and abstention (`abstained=True` → escalates to System 2). Supports the `laya` SDK / `LAYA_ENDPOINT` or zero-dependency `CalibratedLocalBackend` (<50 MB RAM). |
| **Devin-Style Multi-Agent Loop** | `DecisionCoordinator` runs isolated read-only `ExplorerAgent` → `CoderAgent` (`Orchestrator`) → read-only `ReviewerAgent` with bounded review/fix rounds. |
| **Specialized Domain Modes** | Declarative `ModeSpec` profiles (`builder`, `planner`, `tester`, `security`, `quant`, plus `auto` routed by System 1) with scoped tool registries and approval defaults. |
| **Token & Cache Efficiency** | Live multi-turn `ConversationHistory` with immutable static prefix (`system` + `AGENTS.md`/`CODY.md` + multi-language Repo Map), deterministic observation masking, surgical `file_edit` + post-edit AST diagnostics, and parallel read-only tool calls. |
| **Safety & Reversibility** | Subprocess credential isolation, symlink-safe workspace containment, HITL `ApprovalGate` (`auto`, `deny_shell`, `prompt`), non-destructive git `CheckpointManager` (cleans only Cody-created untracked files on rollback), and multi-evidence adversarial verification. |
| **Observability & Persistence** | Typed `EventBus`, `JsonlTrajectorySink` (`--trace-dir`), `StdoutJsonlSink` (`--events-stdout`), per-role token/cached-token/cost/latency telemetry, and SQLite run history for the Web UI. |

---

## Architecture

```mermaid
flowchart TD
    Entry["CLI / Local Web UI / Rust TUI / Benchmark Runner"] --> Modes["Mode Registry (builder, planner, tester, security, quant, auto)"]
    Modes --> Sys1["Laya-Style System 1 Engine (choose / score / verify_bool / abstain)"]
    Modes --> Coord["DecisionCoordinator (Explorer -> Coder -> Reviewer)"]
    Coord --> Orch["Orchestrator (Multi-Turn History + Observation Masking)"]
    Sys1 --> Router["ModelRouter (Role-Based Dispatch)"]
    Orch --> Router
    Router --> Cloud["Cloud BYOK (Anthropic / OpenAI / Gemini / DeepSeek / Qwen / OpenRouter)"]
    Router --> Local["Local OSS Model (Ollama qwen2.5-coder:1.5b)"]
    Orch --> Tools["Scoped ToolRegistry (file_edit, parallel reads, diagnostics, shell, git, tests)"]
    Orch --> Verify["Multi-Evidence Verifier & Adversarial Completion Gate"]
    Orch --> Bus["EventBus (JSONL Traces / Stdout JSONL / SSE / SQLite)"]
```

---

## Specialized Modes

Every mode shares the same core verification, isolation, and checkpointing infrastructure while scoping tools, prompts, and approval policies:

| Mode | Execution Style | Tool Scope | Default Approval | Purpose |
|:---|:---|:---|:---|:---|
| `builder` | `multi_agent` | Full | `auto` | End-to-end feature implementation and bug fixes (`Explorer → Coder → Reviewer`). |
| `planner` | `single` | Read-only | `deny_shell` | Architecture analysis and step-by-step implementation planning (cannot edit files). |
| `tester` | `multi_agent` | Full | `auto` | Reproduction tests, edge cases, and regression verification. |
| `security` | `single` | Read-only | `deny_shell` | OWASP, auth, injection, secret leak, and path-traversal audits (cannot edit files). |
| `quant` | `multi_agent` | Full | `auto` | Quantitative finance checks: lookahead bias, numerical stability, and seeded backtests. |
| `auto` | Dynamic | Mode-matched | Mode-matched | Uses Laya-style System 1 `choose()` to pick the best specialization automatically. |

---

## Quick Start

```bash
# 1. Install dependencies into ./venv
make setup

# 2. Run the offline test suite (301 passing tests)
make test

# 3. Run Cody v2 in offline mock mode
echo "Verify system status" | AI_API_KEY=demo MOCK_MODEL=true make run

# 4. Run with a BYOK cloud API (DeepSeek, OpenAI, Anthropic, Gemini, OpenRouter, Qwen)
export AI_API_KEY="your-key"
make run ARGS="--repo /path/to/repo --task 'Fix bug in app.py' --provider anthropic --mode builder"

# 5. Optional lightweight local model (8 GB RAM-safe default: qwen2.5-coder:1.5b, ~1 GB RAM)
brew install ollama && ollama pull qwen2.5-coder:1.5b
make run ARGS="--repo /path/to/repo --task 'Fix bug in app.py' --provider deepseek --local-model qwen2.5-coder:1.5b --mode auto"

# 6. Optional live Laya System 1 decision endpoint
export LAYA_ENDPOINT="http://localhost:8000"
make run ARGS="--repo /path/to/repo --task 'Audit auth.py' --mode auto --decision-engine laya"
```

---

## CLI Reference

| Flag | Default | Description |
|:---|:---|:---|
| `--repo` | `.` | Path to target repository. |
| `--task` | `""` | Coding task description (also accepted via `stdin` or `CODY_TASK`). |
| `--provider` | `deepseek` | Provider: `deepseek`, `qwen`, `openai`, `anthropic`, `gemini`, `openrouter`, `ollama`, `openai_compat`, `mock`. |
| `--model` | provider default | Model ID override (defaults: `deepseek-flash`, `qwen-plus`, `gpt-4o-mini`, `claude-sonnet-4-20250514`, `gemini-2.5-flash`, `qwen2.5-coder:1.5b`). |
| `--base-url` | provider default | Override API base URL for OpenAI-compatible, Anthropic, Gemini, or local servers. |
| `--local-model` | `""` | Attach a local Ollama model to `fast_router` and `summarizer` roles. |
| `--mode` | `single` | `single`, `multi_agent`, `auto`, `builder`, `planner`, `tester`, `security`, or `quant`. |
| `--decision-engine` | `local` | System 1 engine backend: `local` (`CalibratedLocalBackend`) or `laya` (`LayaDecisionBackend`). |
| `--trace-dir` | `""` | Directory to write `<run_id>.jsonl` trajectory files. |
| `--events-stdout` | `false` | Stream flushed `HarnessEvent` JSONL lines to stdout (used by subprocess UIs like `ui-rs/`). |

---

## Benchmarking & A/B Comparison

Cody v2 ships a curated 10-task benchmark suite (`bug_fix`, `feature`, `multi_file`, `refactor`, `recovery`), an A/B comparator, and a SWE-bench Lite adapter:

```bash
# Quick offline smoke benchmark
make benchmark

# Run two configs and compare Pass@1, localization, edit-apply rate, tokens, cost, and latency
PYTHONPATH=. ./venv/bin/python -m benchmarks.runner --provider deepseek --mode single --run-name single --output-dir /tmp/bench/single
PYTHONPATH=. ./venv/bin/python -m benchmarks.runner --provider deepseek --local-model qwen2.5-coder:1.5b --mode multi_agent --run-name hybrid --output-dir /tmp/bench/hybrid
PYTHONPATH=. ./venv/bin/python -m benchmarks.compare /tmp/bench/single/report.json /tmp/bench/hybrid/report.json --markdown-out /tmp/bench/ab_report.md
```

- **SWE-bench Lite adapter**: [benchmarks/swebench_adapter.py](benchmarks/swebench_adapter.py) loads JSON/JSONL instances, generates isolated `--network none` Docker commands, and exports official `predictions.jsonl` output.

---

## UI Options

### 1. Lightweight Local Web UI (Zero Extra Dependencies)
Built on Python stdlib `ThreadingHTTPServer`, live `threading.Condition` SSE streaming, session-scoped BYOK keys, per-server `X-Cody-Token` auth + localhost `Origin` checks, interactive Approve/Deny buttons, one-click checkpoint rollback, and SQLite run history (`.cody/ui_runs.db`):

```bash
make ui
# Open http://127.0.0.1:8765
```

Endpoints: `GET /api/health`, `GET /api/providers`, `GET /api/modes`, `GET /api/runs`, `POST /api/runs`, `GET /api/runs/<id>`, `GET /api/runs/<id>/events` (SSE), `POST /api/runs/<id>/approve`, `POST /api/runs/<id>/rollback`.

### 2. Native Rust TUI (`ui-rs/`)
A 3-pane `ratatui` + `crossterm` terminal client that spawns Cody v2 with `--events-stdout` (automatically resolving `CODY_PYTHON` → `./venv/bin/python` → `python3`):

```bash
cargo run --manifest-path ui-rs/Cargo.toml -- --repo /path/to/repo --task "Fix bug in app.py" --mode auto
```

*(Requires Rust installed via `https://rustup.rs`.)*

---

## Repository Structure

```text
src/
├── harness/
│   ├── agents/          # DecisionCoordinator, ExplorerAgent, ReviewerAgent, scoped registries
│   ├── context/         # ContextManager, ConversationHistory (observation masking), Repo Map, AGENTS.md loader
│   ├── decision/        # System1DecisionEngine (Laya-style), ContextTriager, LogCompactor, hybrid classifier
│   ├── model/           # BaseModelClient, UsageMetrics, ModelRouter, BYOK providers (OpenAI-compat, Anthropic, Gemini, DeepSeek, Qwen)
│   ├── modes/           # ModeSpec registry (builder, planner, tester, security, quant, auto)
│   ├── recovery/        # Failure classification & anti-loop targeted recovery
│   ├── tools/           # FileRead/Write/Edit/Patch, diagnostics, search, git, shell, symbol/ref nav, test runner
│   ├── verification/    # Multi-evidence verifier, git baseline diffing, acceptance criteria
│   ├── approvals.py     # HITL ApprovalGate (auto, deny_shell, prompt)
│   ├── checkpoints.py   # Non-destructive git checkpoints + Cody-only untracked cleanup
│   ├── events.py        # HarnessEvent, EventBus, JsonlTrajectorySink, StdoutJsonlSink
│   ├── main.py          # CLI entrypoint
│   └── orchestrator.py  # Core state machine with native multi-turn & parallel read-only tools
└── server/              # Zero-dependency BYOK HTTP/SSE UI server + SQLite RunStore
benchmarks/              # 10-task suite, runner, A/B comparator, SWE-bench Lite adapter
ui-rs/                   # Native Rust ratatui TUI client
tests/                   # 301 passing offline unit, integration, and adversarial tests
```
