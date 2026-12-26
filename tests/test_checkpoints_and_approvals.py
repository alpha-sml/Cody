import subprocess

from src.harness.approvals import ApprovalGate
from src.harness.checkpoints import CheckpointManager


def test_approval_gate_modes():
    auto = ApprovalGate(mode="auto")
    assert auto.check("shell", "MUTATING", {"command": "ls"}) == (True, "")

    deny_shell = ApprovalGate(mode="deny_shell")
    assert deny_shell.check("file_read", "READ_ONLY", {"path": "a.py"})[0] is True
    assert deny_shell.check("file_edit", "MUTATING", {"path": "a.py"})[0] is True
    assert deny_shell.check("shell", "MUTATING", {"command": "rm -rf /"})[0] is False

    prompt_no_cb = ApprovalGate(mode="prompt")
    assert prompt_no_cb.check("file_read", "READ_ONLY", {})[0] is True
    assert prompt_no_cb.check("file_write", "MUTATING", {})[0] is False

    prompt_allow = ApprovalGate(mode="prompt", callback=lambda name, _args: name == "file_edit")
    assert prompt_allow.check("file_edit", "MUTATING", {})[0] is True
    assert prompt_allow.check("shell", "MUTATING", {})[0] is False


def test_checkpoint_manager_create_list_restore(tmp_path):
    target = tmp_path / "app.py"
    target.write_text("VALUE = 1\n")
    subprocess.run(["git", "init", "-q"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "add", "."], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=str(tmp_path), check=True)

    mgr = CheckpointManager(str(tmp_path))
    cp1 = mgr.create_checkpoint("initial")
    assert cp1 == "cp-1"

    target.write_text("VALUE = 2\n")
    cp2 = mgr.create_checkpoint("after_edit_1")
    assert cp2 == "cp-2"

    target.write_text("VALUE = 3\n")
    assert len(mgr.list_checkpoints()) == 2

    assert mgr.restore(cp2) is True
    assert target.read_text() == "VALUE = 2\n"

    assert mgr.restore(cp1) is True
    assert target.read_text() == "VALUE = 1\n"

    assert mgr.restore("nonexistent") is False


def test_checkpoint_restore_cleans_new_untracked_only(tmp_path):
    tracked = tmp_path / "app.py"
    tracked.write_text("VALUE = 1\n")
    user_untracked = tmp_path / "notes.txt"
    user_untracked.write_text("keep me\n")
    subprocess.run(["git", "init", "-q"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.email", "t@t.com"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "add", "app.py"], cwd=str(tmp_path), check=True)
    subprocess.run(["git", "commit", "-qm", "init"], cwd=str(tmp_path), check=True)

    mgr = CheckpointManager(str(tmp_path))
    cp = mgr.create_checkpoint("before_cody")

    cody_created = tmp_path / "generated.py"
    cody_created.write_text("x = 42\n")
    tracked.write_text("VALUE = 99\n")

    assert mgr.restore(cp) is True
    assert tracked.read_text() == "VALUE = 1\n"
    assert user_untracked.exists()
    assert not cody_created.exists()
