import ast
import os
from typing import Optional


def check_file_diagnostics(file_path: str) -> Optional[str]:
    """Fast post-edit syntax diagnostics (Python AST check). Returns error string or None."""
    if not file_path or not os.path.isfile(file_path):
        return None
    ext = os.path.splitext(file_path)[1].lower()
    if ext == ".py":
        try:
            with open(file_path, "r", encoding="utf-8", errors="replace") as f:
                source = f.read()
            ast.parse(source, filename=os.path.basename(file_path))
            return None
        except SyntaxError as exc:
            line = exc.lineno or 0
            return f"SyntaxError at line {line}: {exc.msg}"
    return None
