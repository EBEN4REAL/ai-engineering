"""Fail-closed Docker-based test runner for a disposable, trusted practice repository.

Docker isolation is a defense-in-depth boundary, not a guarantee against hostile code.
Never mount private host directories, socket, secrets, or arbitrary volumes.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import shutil
import subprocess

IMAGE = "python:3.12-slim"  # Pre-pull this image explicitly before running.
MAX_OUTPUT = 12_000


@dataclass(frozen=True)
class TestResult:
    status: str  # passed, failed, timeout, unavailable, error
    exit_code: int | None
    output: str


TestResult.__test__ = False  # Prevent pytest from treating this dataclass as a test class.


class DockerTestRunner:
    def __init__(self, *, timeout: int = 30):
        if not 1 <= timeout <= 120:
            raise ValueError("Test timeout must be between 1 and 120 seconds")
        self.timeout = timeout

    def build_command(self, worktree: Path) -> list[str]:
        root = Path(worktree).resolve(strict=True)
        if not root.is_dir() or not (root / '.git').exists():
            raise ValueError("Expected a Git worktree")
        # Bind the entire worktree read-only; refuse symlinked root path.
        if Path(worktree).is_symlink():
            raise ValueError("Symlinked worktree not allowed")
        return [
            "docker", "run", "--rm", "--pull=never",
            "--network=none", "--read-only", "--cap-drop=ALL",
            "--security-opt=no-new-privileges=true", "--pids-limit=64",
            "--memory=256m", "--cpus=1", "--user=65534:65534",
            "--tmpfs=/tmp:rw,noexec,nosuid,size=32m",
            "--mount", f"type=bind,src={root},dst=/workspace,readonly",
            "--workdir=/workspace",
            "--env=PYTHONDONTWRITEBYTECODE=1", "--env=PYTHONPATH=/workspace",
            IMAGE,
            "python", "-B", "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py", "-v",
        ]

    def run(self, worktree: Path) -> TestResult:
        if shutil.which("docker") is None:
            return TestResult("unavailable", None, "Docker CLI is not installed; tests not executed")
        cmd = self.build_command(worktree)
        try:
            finished = subprocess.run(
                cmd, capture_output=True, text=True, timeout=self.timeout,
                check=False, shell=False,
            )
        except subprocess.TimeoutExpired:
            return TestResult("timeout", None, "Container test execution timed out")
        except OSError:
            return TestResult("unavailable", None, "Unable to launch Docker")
        output = ((finished.stdout or "") + "\n" + (finished.stderr or ""))[-MAX_OUTPUT:]
        if (finished.returncode == 0 and re.search(r"Ran [1-9][0-9]* tests?", output)
                and re.search(r"\bOK\b", output)):
            return TestResult("passed", 0, output)
        # Do not mislabel infrastructure errors as test failures.
        if finished.returncode in (125, 126, 127):
            return TestResult("unavailable", finished.returncode, output)
        if finished.returncode != 0:
            return TestResult("failed", finished.returncode, output)
        return TestResult("error", finished.returncode, output)
