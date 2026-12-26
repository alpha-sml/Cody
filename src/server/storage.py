from datetime import datetime, timezone
import json
import os
import sqlite3
import threading
from typing import Any, Dict, List, Optional


class RunStore:
    """Thread-safe SQLite store for persisting UI run history and event trajectories."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        self._lock = threading.Lock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    repo_path TEXT NOT NULL,
                    task TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error TEXT DEFAULT '',
                    evaluation_report TEXT DEFAULT '{}',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    event_json TEXT NOT NULL,
                    FOREIGN KEY (run_id) REFERENCES runs(run_id)
                )
                """
            )
            conn.commit()

    def save_run(
        self,
        run_id: str,
        repo_path: str,
        task: str,
        status: str,
        error: str = "",
        evaluation_report: Optional[Dict[str, Any]] = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        report_json = json.dumps(evaluation_report or {})
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO runs (run_id, repo_path, task, status, error, evaluation_report, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) DO UPDATE SET
                    status = excluded.status,
                    error = excluded.error,
                    evaluation_report = excluded.evaluation_report
                """,
                (run_id, repo_path, task, status, error, report_json, now),
            )
            conn.commit()

    def append_event(self, run_id: str, event_dict: Dict[str, Any]) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                "INSERT INTO events (run_id, event_json) VALUES (?, ?)",
                (run_id, json.dumps(event_dict)),
            )
            conn.commit()

    def list_runs(self, limit: int = 25) -> List[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT run_id, repo_path, task, status, error, evaluation_report, created_at "
                "FROM runs ORDER BY rowid DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "run_id": r[0],
                "repo_path": r[1],
                "task": r[2],
                "status": r[3],
                "error": r[4],
                "evaluation_report": json.loads(r[5] or "{}"),
                "created_at": r[6],
            }
            for r in rows
        ]

    def get_run(self, run_id: str) -> Optional[Dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT run_id, repo_path, task, status, error, evaluation_report, created_at "
                "FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if not row:
                return None
            ev_rows = conn.execute(
                "SELECT event_json FROM events WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()
        return {
            "run_id": row[0],
            "repo_path": row[1],
            "task": row[2],
            "status": row[3],
            "error": row[4],
            "evaluation_report": json.loads(row[5] or "{}"),
            "created_at": row[6],
            "events": [json.loads(er[0]) for er in ev_rows],
            "checkpoints": [],
            "pending_approvals": [],
        }
