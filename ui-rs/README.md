# Cody v2 — Native Rust TUI (`cody-tui`)

Ultra-lightweight terminal UI built with `ratatui` and `crossterm` that spawns Cody v2 with `--events-stdout` and renders the live JSONL event stream in 3 panes:

- **Plan & Triage**: Active plan steps and local small-model triaged files
- **Live Event Stream**: Scrollable tool calls, checkpoints, verifications, and errors
- **Telemetry**: Run status, event count, and final evaluation JSON

## Build & Run

Requires Rust (`https://rustup.rs`):

```bash
cargo run --manifest-path ui-rs/Cargo.toml -- --repo /path/to/repo --task "Fix bug in app.py" --local-model qwen2.5-coder:1.5b
```

## Controls

- `↑` / `↓` — Scroll event stream
- `q` — Quit
