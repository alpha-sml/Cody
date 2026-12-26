from src.harness.context.context_manager import ContextManager, ConversationHistory
from src.harness.context.instructions import load_project_instructions


def test_conversation_history_static_prefix_and_masking():
    hist = ConversationHistory()
    hist.set_static_prefix("SYSTEM_PROMPT", "REPO_TREE")

    for i in range(6):
        hist.append_turn("assistant", f"calling tool {i}")
        hist.append_turn("tool", ("x" * 500) + f"_{i}", tool_name=f"file_read_{i}")

    msgs = hist.build_messages(keep_recent_observations=2, mask_threshold_chars=400)
    # Prefix remains intact and at the front
    assert msgs[0] == {"role": "system", "content": "SYSTEM_PROMPT"}
    assert msgs[1] == {"role": "user", "content": "REPO_TREE"}

    tool_msgs = [m for m in msgs if m["role"] == "tool"]
    assert len(tool_msgs) == 6
    # First 4 tool observations are masked deterministically
    for i in range(4):
        assert tool_msgs[i]["content"].startswith(f"[masked: file_read_{i} (")
    # Last 2 remain verbatim
    assert tool_msgs[4]["content"].endswith("_4")
    assert tool_msgs[5]["content"].endswith("_5")


def test_conversation_history_clear_resets_prefix_and_turns():
    cm = ContextManager()
    cm.history.set_static_prefix("sys", "repo")
    cm.history.append_turn("user", "hi")
    cm.clear()
    assert cm.history.build_messages() == []


def test_load_project_instructions_prefers_agents_md(tmp_path):
    (tmp_path / "AGENTS.md").write_text("Run pytest before finishing.")
    (tmp_path / "CODY.md").write_text("Fallback rules.")
    text = load_project_instructions(str(tmp_path))
    assert "AGENTS.md" in text
    assert "Run pytest before finishing." in text


def test_load_project_instructions_falls_back_to_cody_md(tmp_path):
    (tmp_path / "CODY.md").write_text("Use snake_case.")
    text = load_project_instructions(str(tmp_path))
    assert "CODY.md" in text
    assert "Use snake_case." in text


def test_load_project_instructions_missing_and_truncation(tmp_path):
    assert load_project_instructions(str(tmp_path)) == ""
    (tmp_path / "AGENTS.md").write_text("a" * 200)
    text = load_project_instructions(str(tmp_path), max_chars=50)
    assert "[TRUNCATED]" in text
