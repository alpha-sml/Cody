from src.harness.context.repo_map import build_repo_map, extract_symbols
from src.harness.tools.diagnostics import check_file_diagnostics
from src.harness.tools.file_tools import FileEditTool


def test_extract_symbols_python_and_rust(tmp_path):
    py = tmp_path / "calc.py"
    py.write_text("class Calculator:\n    def add(self, a, b):\n        return a + b\n\ndef helper():\n    pass\n")
    rs = tmp_path / "lib.rs"
    rs.write_text("pub struct Engine {}\npub fn run_task() {}\n")

    assert "Calculator" in extract_symbols(str(py))
    assert "Calculator.add" in extract_symbols(str(py))
    assert "helper" in extract_symbols(str(py))
    assert "Engine" in extract_symbols(str(rs))
    assert "run_task" in extract_symbols(str(rs))


def test_build_repo_map_ranks_referenced_files(tmp_path):
    (tmp_path / "core.py").write_text("def compute_tax(x):\n    return x * 0.1\n")
    (tmp_path / "app.py").write_text("from core import compute_tax\n\ndef main():\n    return compute_tax(100)\n")
    (tmp_path / "unused.py").write_text("def lonely():\n    pass\n")

    repo_map = build_repo_map(str(tmp_path))
    assert "core.py:" in repo_map
    assert "compute_tax" in repo_map
    assert repo_map.index("core.py:") < repo_map.index("unused.py:")


def test_file_edit_returns_python_syntax_diagnostics(tmp_path):
    target = tmp_path / "bad.py"
    target.write_text("def foo():\n    return 1\n")

    tool = FileEditTool(str(tmp_path))
    res = tool.execute(path="bad.py", old_str="def foo():", new_str="def foo(")
    assert res["status"] == "success"
    assert "SyntaxError" in res["diagnostics"]
    assert check_file_diagnostics(str(target)) is not None
