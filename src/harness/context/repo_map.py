import ast
import os
import re
from typing import Dict, List, Set

_IGNORED_DIRS: Set[str] = {
    ".git", "venv", ".venv", "node_modules", "__pycache__",
    "target", ".pytest_cache", "dist", "build", ".mypy_cache",
}
_SUPPORTED_EXTS: Set[str] = {".py", ".ts", ".tsx", ".js", ".jsx", ".rs", ".go"}

_REGEX_PATTERNS = {
    ".ts": re.compile(r"\b(?:export\s+)?(?:class|interface|type|function|const)\s+([A-Za-z_][A-Za-z0-9_]*)\b"),
    ".tsx": re.compile(r"\b(?:export\s+)?(?:class|interface|type|function|const)\s+([A-Za-z_][A-Za-z0-9_]*)\b"),
    ".js": re.compile(r"\b(?:export\s+)?(?:class|function|const)\s+([A-Za-z_][A-Za-z0-9_]*)\b"),
    ".jsx": re.compile(r"\b(?:export\s+)?(?:class|function|const)\s+([A-Za-z_][A-Za-z0-9_]*)\b"),
    ".rs": re.compile(r"\b(?:pub\s+)?(?:fn|struct|enum|trait)\s+([A-Za-z_][A-Za-z0-9_]*)\b"),
    ".go": re.compile(r"\b(?:func|type)\s+(?:\([^)]+\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\b"),
}


def extract_symbols(file_path: str) -> List[str]:
    """Extract top-level class/function/type symbols using AST for Python and regex for other languages."""
    ext = os.path.splitext(file_path)[1].lower()
    if ext not in _SUPPORTED_EXTS:
        return []
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            source = f.read()
    except OSError:
        return []

    if ext == ".py":
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []
        symbols: List[str] = []
        for node in tree.body:
            if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append(node.name)
                if isinstance(node, ast.ClassDef):
                    for child in node.body:
                        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) and not child.name.startswith("__"):
                            symbols.append(f"{node.name}.{child.name}")
        return symbols[:30]

    pattern = _REGEX_PATTERNS.get(ext)
    if not pattern:
        return []
    found = pattern.findall(source)
    return list(dict.fromkeys(found))[:30]


def build_repo_map(repo_path: str, max_chars: int = 4000, max_files: int = 40) -> str:
    """Build a compact cross-file-ranked repository symbol map suitable for prompt-cached prefixes."""
    if not repo_path or not os.path.isdir(repo_path):
        return ""

    file_symbols: Dict[str, List[str]] = {}
    file_texts: Dict[str, str] = {}
    symbol_to_files: Dict[str, Set[str]] = {}

    for root, dirs, files in os.walk(repo_path):
        dirs[:] = [d for d in sorted(dirs) if d not in _IGNORED_DIRS]
        for fname in sorted(files):
            ext = os.path.splitext(fname)[1].lower()
            if ext not in _SUPPORTED_EXTS:
                continue
            full_p = os.path.join(root, fname)
            rel_p = os.path.relpath(full_p, repo_path)
            syms = extract_symbols(full_p)
            if not syms:
                continue
            file_symbols[rel_p] = syms
            try:
                with open(full_p, "r", encoding="utf-8", errors="replace") as f:
                    file_texts[rel_p] = f.read(20000)
            except OSError:
                file_texts[rel_p] = ""
            for s in syms:
                base_sym = s.split(".")[-1]
                symbol_to_files.setdefault(base_sym, set()).add(rel_p)

    if not file_symbols:
        return ""

    # Rank files by how often their symbols are referenced in other files
    scores: List[tuple[int, int, str]] = []
    for rel_p, syms in file_symbols.items():
        ref_count = 0
        for s in syms:
            base_sym = s.split(".")[-1]
            if len(base_sym) < 3:
                continue
            for other_p, other_txt in file_texts.items():
                if other_p != rel_p and base_sym in other_txt:
                    ref_count += 1
        scores.append((-ref_count, -len(syms), rel_p))

    scores.sort()
    lines: List[str] = []
    total_len = 0
    for _, _, rel_p in scores[:max_files]:
        entry = f"{rel_p}:\n  " + ", ".join(file_symbols[rel_p][:15])
        if total_len + len(entry) + 1 > max_chars:
            break
        lines.append(entry)
        total_len += len(entry) + 1

    return "\n".join(lines)
