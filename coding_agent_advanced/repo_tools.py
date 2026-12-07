"""Read-only repository intelligence for trusted, disposable Python projects.

Not an OS security boundary: avoid untrusted repos and secrets. No code execution.
"""

from __future__ import annotations

import ast  # Abstract Syntax Tree. ast parses Python source into a tree without running it.
import os  # os.walk for walking through folders
from pathlib import Path  # is used for building and checking file paths.

ALLOWED_SUFFIXES = {".py", ".md"}

ALLOWED_FILENAMES = {"pyproject.toml"}

IGNORED_DIRS = {
    ".git",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "node_modules",
    "dist",
    "build",
    ".tox",
}
MAX_FILES = 200  # list at most 200 files
MAX_BYTES = 40_000  # skip any file over about 40 KB
MAX_TOTAL_TEXT = 160_000  # a search reads at most about 160 KB in total
MAX_MATCHES = 25  # a search returns at most 25 hits
MAX_READ_LINES = 100  # a file read returns at most 100 lines


class RepoInspector:
    def __init__(self, root: Path):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("Repository root must be a directory")

    def _eligible(self, rel: Path) -> bool:
        return (
            not rel.is_absolute()
            and rel.parts
            and all(p not in ("", ".", "..") and not p.startswith(".") for p in rel.parts)
            and (rel.suffix == ".py" or rel.name in ("README.md", "pyproject.toml"))
            and not any(p in IGNORED_DIRS for p in rel.parts)
        )

    def _file(self, name: str) -> Path:
        rel = Path(name)
        if not self._eligible(rel):
            raise ValueError("Path is not an allowlisted relative source path")
        # Reject symlinks at every component before resolution.
        current = self.root
        for component in rel.parts:
            current = current / component
            if current.is_symlink():
                raise ValueError("Symbolic links are not permitted")
        path = current.resolve(strict=True)
        if not path.is_relative_to(self.root) or not path.is_file():
            raise ValueError("File is outside the repository or does not exist")
        if path.stat().st_size > MAX_BYTES:
            raise ValueError("File exceeds the read-size limit")
        return path

    def list_files(self) -> list[str]:
        found = []
        # dirs[:] = assignment is the important bit. It changes the list in place,
        # and os.walk reads that same list to decide where to go next
        for base, dirs, files in os.walk(self.root, followlinks=False):
            #  uses slice assignment. It clears the existing list and refills it in place,
            # so os.walk sees the filtered list
            dirs[:] = sorted(
                d
                for d in dirs
                if not d.startswith(".")
                and d not in IGNORED_DIRS
                and not (Path(base) / d).is_symlink()
            )
            for filename in sorted(files):
                path = Path(base) / filename
                rel = path.relative_to(self.root)
                if not self._eligible(rel) or path.is_symlink() or not path.is_file():
                    continue
                try:
                    if path.stat().st_size <= MAX_BYTES:
                        found.append(rel.as_posix())
                except OSError:
                    continue
                if len(found) >= MAX_FILES:
                    return sorted(found)
        return sorted(found)

    def read_file(self, name: str, start_line: int = 1, max_lines: int = 80) -> dict:
        if not isinstance(start_line, int) or isinstance(start_line, bool) or start_line < 1:
            raise ValueError("start_line must be positive")
        if (
            not isinstance(max_lines, int)
            or isinstance(max_lines, bool)
            or not 1 <= max_lines <= MAX_READ_LINES
        ):
            raise ValueError("max_lines must be 1..100")
        lines = self._file(name).read_text(encoding="utf-8").splitlines()
        start = start_line - 1
        selection = lines[start : start + max_lines]
        return {
            "path": name,
            "total_lines": len(lines),
            "start_line": start_line,
            "lines": [{"line": start + i + 1, "text": line} for i, line in enumerate(selection)],
        }

    def search_code(self, query: str) -> dict:
        if not isinstance(query, str) or not 2 <= len(query) <= 100:
            raise ValueError("query must contain 2..100 characters")
        results = []
        scanned_bytes = 0
        for name in self.list_files():
            path = self._file(name)
            scanned_bytes += path.stat().st_size
            if scanned_bytes > MAX_TOTAL_TEXT:
                break
            for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
                # .casefold() makes text all lowercase
                if query.casefold() in line.casefold():
                    results.append({"path": name, "line": number, "text": line[:240]})
                    if len(results) >= MAX_MATCHES:
                        return {"matches": results, "truncated": True}
        return {"matches": results, "truncated": False}

    def dependencies(self, name: str) -> dict:
        if not name.endswith(".py"):
            raise ValueError("Dependencies are available for Python files only")
        content = self._file(name).read_text(encoding="utf-8")
        try:
            tree = ast.parse(content, filename=name)
        except SyntaxError as err:
            return {
                "path": name,
                "parse_error": f"line {err.lineno}: {err.msg}",
                "imports": [],
                "symbols": [],
            }
        modules = {p[:-3].replace("/", ".") for p in self.list_files() if p.endswith(".py")}
        pkg = name[:-3].replace("/", ".")
        # The enclosing package: drop the module name (or "__init__", which stands for the package).
        package_parts = pkg.split(".")[:-1]
        imports = []
        symbols = []
        print("AST TREE => ", ast.walk(tree))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    target = alias.name
                    imports.append(
                        {
                            "line": node.lineno,
                            "module": target,
                            "local": target in modules
                            or any(m.startswith(target + ".") for m in modules),
                        }
                    )
            elif isinstance(node, ast.ImportFrom):
                if node.level:
                    prefix = (
                        package_parts[: len(package_parts) - node.level + 1]
                        if node.level <= len(package_parts) + 1
                        else []
                    )
                    target = ".".join(prefix + ([node.module] if node.module else []))
                else:
                    target = node.module or ""
                candidates = [target] + [target + "." + a.name for a in node.names]
                local = any(
                    c in modules or any(m.startswith(c + ".") for m in modules)
                    for c in candidates
                    if c
                )
                imports.append(
                    {
                        "line": node.lineno,
                        "module": "." * node.level + (node.module or ""),
                        "resolved_module": target,
                        "local": local,
                    }
                )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                symbols.append(
                    {
                        "line": node.lineno,
                        "name": node.name,
                        "kind": "class" if isinstance(node, ast.ClassDef) else "function",
                    }
                )
        return {
            "path": name,
            "imports": sorted(imports, key=lambda x: x["line"]),
            "symbols": sorted(symbols, key=lambda x: x["line"]),
            "note": (
                "Static syntax analysis only; "
                "dynamic imports and runtime dependencies may be missing."
            ),
        }
