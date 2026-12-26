use std::io::{self, BufRead, BufReader};
use std::process::{Command, Stdio};
use std::sync::mpsc;
use std::thread;
use std::time::Duration;

use crossterm::event::{self, Event, KeyCode};
use crossterm::execute;
use crossterm::terminal::{
    disable_raw_mode, enable_raw_mode, EnterAlternateScreen, LeaveAlternateScreen,
};
use ratatui::backend::CrosstermBackend;
use ratatui::layout::{Constraint, Direction, Layout};
use ratatui::style::{Color, Modifier, Style};
use ratatui::text::{Line, Span};
use ratatui::widgets::{Block, Borders, List, ListItem, Paragraph, Wrap};
use ratatui::Terminal;
use serde::Deserialize;

#[derive(Debug, Deserialize)]
struct HarnessEvent {
    event_type: String,
    #[serde(default)]
    iteration: u64,
    #[serde(default)]
    phase: String,
    #[serde(default)]
    payload: serde_json::Value,
}

struct AppState {
    status: String,
    plan: Vec<String>,
    triage_files: Vec<String>,
    events: Vec<String>,
    scroll: u16,
    last_eval: String,
}

impl Default for AppState {
    fn default() -> Self {
        Self {
            status: "starting".to_string(),
            plan: Vec::new(),
            triage_files: Vec::new(),
            events: Vec::new(),
            scroll: 0,
            last_eval: String::new(),
        }
    }
}

fn resolve_python() -> String {
    if let Ok(py) = std::env::var("CODY_PYTHON") {
        if !py.trim().is_empty() {
            return py;
        }
    }
    if std::path::Path::new("./venv/bin/python").exists() {
        return "./venv/bin/python".to_string();
    }
    "python3".to_string()
}

fn spawn_cody(args: Vec<String>, tx: mpsc::Sender<String>) {
    thread::spawn(move || {
        let mut cmd = Command::new(resolve_python());
        cmd.arg("-m")
            .arg("src.harness.main")
            .arg("--events-stdout")
            .args(args)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        let Ok(mut child) = cmd.spawn() else {
            let _ = tx.send("ERROR: failed to spawn Cody subprocess".to_string());
            return;
        };

        if let Some(stdout) = child.stdout.take() {
            let reader = BufReader::new(stdout);
            for line in reader.lines().map_while(Result::ok) {
                if tx.send(line).is_err() {
                    break;
                }
            }
        }
        let _ = child.wait();
    });
}

fn handle_line(state: &mut AppState, line: &str) {
    if let Ok(ev) = serde_json::from_str::<HarnessEvent>(line) {
        match ev.event_type.as_str() {
            "run_started" => state.status = "running".to_string(),
            "triage_completed" => {
                if let Some(arr) = ev.payload.get("ranked_files").and_then(|v| v.as_array()) {
                    state.triage_files = arr
                        .iter()
                        .filter_map(|x| x.as_str().map(str::to_string))
                        .collect();
                }
            }
            "plan_created" => {
                if let Some(arr) = ev.payload.get("plan").and_then(|v| v.as_array()) {
                    state.plan = arr
                        .iter()
                        .filter_map(|x| x.as_str().map(str::to_string))
                        .collect();
                }
            }
            "run_finished" => {
                if let Some(s) = ev.payload.get("status").and_then(|v| v.as_str()) {
                    state.status = s.to_string();
                }
            }
            _ => {}
        }
        state.events.push(format!(
            "[{} #{}] {}: {}",
            ev.phase, ev.iteration, ev.event_type, ev.payload
        ));
    } else if line.starts_with("Evaluation:") {
        state.last_eval = line.trim_start_matches("Evaluation:").trim().to_string();
    } else if !line.trim().is_empty() {
        state.events.push(line.to_string());
    }
}

fn main() -> io::Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let (tx, rx) = mpsc::channel::<String>();
    spawn_cody(args, tx);

    enable_raw_mode()?;
    let mut stdout = io::stdout();
    execute!(stdout, EnterAlternateScreen)?;
    let backend = CrosstermBackend::new(stdout);
    let mut terminal = Terminal::new(backend)?;

    let mut state = AppState::default();

    loop {
        while let Ok(line) = rx.try_recv() {
            handle_line(&mut state, &line);
        }

        terminal.draw(|f| {
            let root = Layout::default()
                .direction(Direction::Vertical)
                .constraints([Constraint::Min(8), Constraint::Length(4)])
                .split(f.area());

            let upper = Layout::default()
                .direction(Direction::Horizontal)
                .constraints([Constraint::Percentage(32), Constraint::Percentage(68)])
                .split(root[0]);

            let mut plan_items: Vec<ListItem> = state
                .plan
                .iter()
                .map(|p| ListItem::new(Line::from(p.as_str())))
                .collect();
            if !state.triage_files.is_empty() {
                plan_items.push(ListItem::new(Line::from("")));
                plan_items.push(ListItem::new(Line::from(Span::styled(
                    "Triaged Files:",
                    Style::default()
                        .fg(Color::Cyan)
                        .add_modifier(Modifier::BOLD),
                ))));
                for tf in &state.triage_files {
                    plan_items.push(ListItem::new(Line::from(format!("  - {}", tf))));
                }
            }

            let left = List::new(plan_items)
                .block(Block::default().title("Plan & Triage").borders(Borders::ALL));
            f.render_widget(left, upper[0]);

            let feed_text = state.events.join("\n");
            let right = Paragraph::new(feed_text)
                .scroll((state.scroll, 0))
                .wrap(Wrap { trim: false })
                .block(
                    Block::default()
                        .title("Live Event Stream (↑/↓ scroll, q quit)")
                        .borders(Borders::ALL),
                );
            f.render_widget(right, upper[1]);

            let status_color = match state.status.as_str() {
                "success" => Color::Green,
                "failed" => Color::Red,
                _ => Color::Yellow,
            };
            let footer_text = vec![
                Line::from(vec![
                    Span::raw("Status: "),
                    Span::styled(
                        &state.status,
                        Style::default()
                            .fg(status_color)
                            .add_modifier(Modifier::BOLD),
                    ),
                    Span::raw(format!("   Events: {}", state.events.len())),
                ]),
                Line::from(state.last_eval.as_str()),
            ];
            let footer = Paragraph::new(footer_text)
                .block(Block::default().title("Telemetry").borders(Borders::ALL));
            f.render_widget(footer, root[1]);
        })?;

        if event::poll(Duration::from_millis(80))? {
            if let Event::Key(key) = event::read()? {
                match key.code {
                    KeyCode::Char('q') => break,
                    KeyCode::Down => state.scroll = state.scroll.saturating_add(1),
                    KeyCode::Up => state.scroll = state.scroll.saturating_sub(1),
                    _ => {}
                }
            }
        }
    }

    disable_raw_mode()?;
    execute!(terminal.backend_mut(), LeaveAlternateScreen)?;
    terminal.show_cursor()?;
    Ok(())
}
