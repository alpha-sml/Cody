from datetime import datetime, timezone
import os
import subprocess
from typing import Any, Dict, List, Optional, Set


class CheckpointManager:
    """Non-destructive git checkpoints allowing one-click rollback of tracked and new untracked files."""

    def __init__(self, repo_path: str):
        self.repo_path = repo_path
        self._checkpoints: List[Dict[str, Any]] = []

    def _list_untracked(self) -> Set[str]:
        try:
            res = subprocess.run(
                ["git", "ls-files", "--others", "--exclude-standard"],
                cwd=self.repo_path,
                capture_output=True,
                text=True,
                check=False,
            )
            if res.returncode != 0:
                return set()
            return {line.strip() for line in res.stdout.splitlines() if line.strip()}
        except OSError:
            return set()

    def create_checkpoint(self, label: str = "") -> Optional[str]:
        """Snapshot current tracked working tree and untracked-file set without altering git history."""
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
            "untracked_files": sorted(self._list_untracked()),
            "timestamp": datetime.now(timezone.utc).isoformat(),
        })
        return cp_id

    def list_checkpoints(self) -> List[Dict[str, Any]]:
        return [
            {
                "checkpoint_id": c["checkpoint_id"],
                "ref": c["ref"],
                "label": c["label"],
                "timestamp": c["timestamp"],
            }
            for c in self._checkpoints
        ]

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
            if res.returncode != 0:
                return False

            baseline_untracked = set(target.get("untracked_files", []))
            current_untracked = self._list_untracked()
            for rel_path in current_untracked - baseline_untracked:
                abs_path = os.path.realpath(os.path.join(self.repo_path, rel_path))
                repo_real = os.path.realpath(self.repo_path)
                if os.path.commonpath([repo_real, abs_path]) == repo_real and os.path.isfile(abs_path):
                    try:
                        os.remove(abs_path)
                    except OSError:
                        pass
            return True
        except OSError:
            return False
