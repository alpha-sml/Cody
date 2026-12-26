from datetime import datetime, timezone
import subprocess
from typing import Any, Dict, List, Optional


class CheckpointManager:
    """Non-destructive git checkpoints allowing one-click rollback of tracked files."""

    def __init__(self, repo_path: str):
        self.repo_path = repo_path
        self._checkpoints: List[Dict[str, Any]] = []

    def create_checkpoint(self, label: str = "") -> Optional[str]:
        """Snapshot current tracked working tree without altering git history or index."""
        try:
            stash = subprocess.run(
                ["git", "stash", "create"],
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                check=False,
            )
            ref = stash.stdout.strip()
            if not ref:
                head = subprocess.run(
                    ["git", "rev-parse", "HEAD"],
                    cwd=self.repo_path,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                ref = head.stdout.strip()
            if not ref:
                return None
        except OSError:
            return None

        cp_id = f"cp-{len(self._checkpoints) + 1}"
        self._checkpoints.append({
            "checkpoint_id": cp_id,
            "ref": ref,
            "label": label,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        return cp_id

    def list_checkpoints(self) -> List[Dict[str, Any]]:
        return [dict(c) for c in self._checkpoints]

    def restore(self, checkpoint_id: str) -> bool:
        target = next((c for c in self._checkpoints if c["checkpoint_id"] == checkpoint_id), None)
        if target is None:
            return False
        try:
            res = subprocess.run(
                ["git", "checkout", target["ref"], "--", "."],
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                check=False,
            )
            return res.returncode == 0
        except OSError:
            return False
