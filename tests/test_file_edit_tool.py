from src.harness.tools.file_tools import FileEditTool


def test_file_edit_exact_replacement_and_diff(tmp_path):
    target = tmp_path / "calc.py"
    target.write_text("def add(a, b):\n    return a - b\n")

    tool = FileEditTool(str(tmp_path))
    res = tool.execute(path="calc.py", old_str="return a - b", new_str="return a + b")

    assert res["status"] == "success"
    assert res["replacements"] == 1
    assert "-    return a - b" in res["diff"]
    assert "+    return a + b" in res["diff"]
    assert target.read_text() == "def add(a, b):\n    return a + b\n"


def test_file_edit_rejects_ambiguous_match(tmp_path):
    target = tmp_path / "dup.py"
    target.write_text("x = 1\ny = 1\n")

    tool = FileEditTool(str(tmp_path))
    res = tool.execute(path="dup.py", old_str="1", new_str="2")

    assert res["status"] == "error"
    assert "matched 2 times" in res["error"]
    assert target.read_text() == "x = 1\ny = 1\n"


def test_file_edit_replace_all(tmp_path):
    target = tmp_path / "dup.py"
    target.write_text("x = 1\ny = 1\n")

    tool = FileEditTool(str(tmp_path))
    res = tool.execute(path="dup.py", old_str="1", new_str="2", replace_all=True)

    assert res["status"] == "success"
    assert res["replacements"] == 2
    assert target.read_text() == "x = 2\ny = 2\n"


def test_file_edit_rejects_empty_missing_and_escape(tmp_path):
    target = tmp_path / "a.py"
    target.write_text("hello\n")
    tool = FileEditTool(str(tmp_path))

    assert tool.execute(path="a.py", old_str="", new_str="world")["status"] == "error"
    assert tool.execute(path="a.py", old_str="nope", new_str="world")["status"] == "error"
    assert tool.execute(path="../escape.py", old_str="a", new_str="b")["status"] == "error"
    assert tool.execute(path="missing.py", old_str="a", new_str="b")["status"] == "error"
