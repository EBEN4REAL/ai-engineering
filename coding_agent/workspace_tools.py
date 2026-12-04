"""Constrained file operations for a *trusted, disposable* teaching workspace.

This is NOT a security sandbox against hostile local code. Do not run
untrusted projects; use an OS/container sandbox for that.
"""

from __future__ import annotations

import difflib # builds the diff you approve.
import subprocess # runs the tests.
import sys # gives the path of the current Python interpreter.
from pathlib import Path # handles file paths.

MAX_FILE_BYTES = 32_000 #  largest file it will read or write, about 32 KB
MAX_FILES = 50 # most files list_files returns.
MAX_OUTPUT = 6000 # maximum output length for test results


class Workspace:
    def __init__(self, root: Path):
        self.root = root.resolve(strict=True) # strict=True raises FileNotFoundError if the file doesn't exist
        if not self.root.is_dir():
            raise ValueError("workspace must be a directory")

    def path(self, name: str) -> Path:
        relative = Path(name)
        if relative.is_absolute() or not relative.parts or relative.suffix != ".py":
            raise ValueError("Only relative .py paths are permitted")
        if any(part.startswith(".") for part in relative.parts):
            raise ValueError("Hidden and parent paths are forbidden")
        resolved = (self.root / relative).resolve(strict=True)
        if not resolved.is_relative_to(self.root) or not resolved.is_file():
            raise ValueError("File outside workspace or not found")
        if resolved.is_symlink(): # A symbolic link (symlink) is a file whose only content is the location of another file or folder
            raise ValueError("Symbolic links are forbidden")
        return resolved

    def list_files(self) -> list[str]:
        paths = []
        for p in self.root.rglob("*.py"):
            if p.is_symlink() or any(
                part.startswith(".") for part in p.relative_to(self.root).parts
            ):
                continue
            resolved = p.resolve()
            if resolved.is_relative_to(self.root) and resolved.is_file():
                paths.append(str(p.relative_to(self.root)))
        return sorted(paths)[:MAX_FILES]

    def read_file(self, name: str) -> str:
        path = self.path(name)
        if path.stat().st_size > MAX_FILE_BYTES: # Checks the size on disk before reading, so a huge file is never loaded into memory or sent to the model.
            raise ValueError("File exceeds read limit")
        return path.read_text(encoding="utf-8")

    def preview_edit(self, name: str, new_content: str) -> str:
        if len(new_content.encode("utf-8")) > MAX_FILE_BYTES:
            raise ValueError("Proposed file exceeds size limit")
        old = self.read_file(name)
        if old == new_content:
            raise ValueError("No changes proposed")
        return "".join(
            difflib.unified_diff(
                old.splitlines(keepends=True),
                new_content.splitlines(keepends=True),
                fromfile=f"a/{name}",
                tofile=f"b/{name}",
            )
        )

    def apply_edit(self, name: str, expected_original: str, new_content: str) -> None:
        # Defensive check against stale edits, not a defense against concurrent
        # malicious filesystem mutation or symlink races.
        path = self.path(name)
        if self.read_file(name) != expected_original:
            raise ValueError("File changed since proposal; edit rejected")
        path.write_text(new_content, encoding="utf-8")


    '''
    This runs the workspace's unit tests in a separate Python process and 
    returns the result as a dict that gets sent back to the model. 
    It only runs after you type yes in coding_agent.py.
    '''
    def run_tests(self) -> dict:
        # WARNING: unittest discovery imports and executes workspace Python code.
        # Run only in a trusted/disposable environment; this is NOT sandboxed.
        # cwd stands for "current working directory". It is the folder where the command is run. Here it is workspace/, so tests means workspace/tests.
        try:
            result = subprocess.run(
                [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
                cwd=self.root, # Runs from inside workspace/, so tests means workspace/tests.
                capture_output=True,  # Collects what the process prints, rather than showing it in your terminal, so the code can pass it on to the model.
                text=True, # Gives you strings instead of raw bytes.
                timeout=12, #  If the tests run longer than 12 seconds (an infinite loop, say), Python kills the process and raises TimeoutExpired
                env={"PYTHONPATH": str(self.root), "PATH": "/usr/bin:/bin"},
                check=False, # With check=True that would raise an exception, but a test failure is a normal, expected result here, so the code reads the exit code instead.
            )
            '''
            stdout: normal output, such as print() calls inside the tests.
            stderr: error and diagnostic output. unittest writes its report here: the dots, tracebacks, Ran 2 tests and FAILED
            '''
            output = (result.stdout + result.stderr)[-MAX_OUTPUT:]
            return {
                "passed": result.returncode == 0,
                "exit_code": result.returncode,
                "output": output,
            }
        except subprocess.TimeoutExpired:
            return {"passed": False, "error": "test_timeout"}
