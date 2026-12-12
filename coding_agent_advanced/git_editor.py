"""Conservative Git worktree editor for a trusted, disposable Python repository.

No arbitrary shell, no Git reset --hard, no automatic approval, no test execution.
Not a hostile-repository sandbox. Use disposable repos only.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

MAX_PATCH = 100_000
MAX_FILE = 40_000
MAX_FILES = 8


class ConflictError(RuntimeError):
    """The repository differs from the proposal snapshot."""


def git(cwd: Path, *args: str, input_text: str | None = None) -> str:
    result = subprocess.run(
        ["git", "-c", "core.safecrlf=false", *args],
        cwd=cwd,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
        env=None,
    )
    if result.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()[:500]}")
    return result.stdout


def digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True)
class Change:
    path: str
    old_text: str
    new_text: str


@dataclass(frozen=True)
class Proposal:
    patch: str
    patch_id: str
    base_commit: str
    before_hashes: dict[str, str]
    after_hashes: dict[str, str]
    paths: tuple[str, ...]


class GitEditor:
    """Edit only tracked regular .py files in a newly created worktree."""

    def __init__(self, source_repo: Path):
        self.source = Path(source_repo).resolve(strict=True)
        if git(self.source, "rev-parse", "--show-toplevel").strip() != str(self.source):
            raise ValueError("Provide the Git repository root")
        if git(self.source, "status", "--porcelain", "--untracked-files=all").strip():
            raise ValueError("Source repository must be clean; commit your demo files first")
        # Worktree path is outside the source repository, in a unique temp directory.
        # resolve(): on macOS the temp dir is /var/... but /var is a symlink to /private/var,
        # so without this, resolved file paths never look like they're inside self.root.
        self.container = Path(tempfile.mkdtemp(prefix="lesson22b-worktree-")).resolve()
        self.root = self.container / "checkout"
        self.branch = f"lesson22b/{uuid4().hex[:12]}"
        self.base_commit = git(self.source, "rev-parse", "HEAD").strip()
        try:
            git(self.source, "worktree", "add", "-b", self.branch, str(self.root), self.base_commit)
        except Exception:
            self.container.rmdir()
            raise
        self.proposal: Proposal | None = None
        self.applied = False
        self.closed = False

    def _path(self, name: str) -> Path:
        relative = Path(name)
        if (
            relative.is_absolute()
            or not relative.parts
            or not re.fullmatch(r"[A-Za-z0-9_./-]+", name)
            or any(part in (".", "..") or part.startswith(".") for part in relative.parts)
            or relative.suffix != ".py"
        ):
            raise ValueError("Only normal tracked relative .py paths are allowed")
        current = self.root
        for part in relative.parts:
            current = current / part
            if current.is_symlink():
                raise ValueError("Symlinks are not allowed")
        path = current.resolve(strict=True)
        if not path.is_relative_to(self.root) or not path.is_file():
            raise ValueError("Path is not a regular file in this worktree")
        if git(self.root, "ls-files", "--error-unmatch", "--", name).strip() != name:
            raise ValueError("Only tracked files can be modified")
        if path.stat().st_size > MAX_FILE:
            raise ValueError("File too large")
        return path

    def _assert_clean(self) -> None:
        # --porcelain requests a stable, machine-readable Git status format:
        if git(self.root, "status", "--porcelain", "--untracked-files=all").strip():
            raise ConflictError("Worktree has unexpected changes; refusing action")
        if git(self.root, "rev-parse", "HEAD").strip() != self.base_commit:
            raise ConflictError("HEAD moved since the proposal")

    def propose(self, changes: list[Change]) -> Proposal:
        if self.applied:
            raise ConflictError("Rollback applied proposal before preparing another")
        self._assert_clean()
        if not 1 <= len(changes) <= MAX_FILES:
            raise ValueError("Provide 1..8 file changes")
        if len({c.path for c in changes}) != len(changes):
            raise ValueError("Each file may appear only once")
        patches, before, after = [], {}, {}
        for change in sorted(changes, key=lambda c: c.path):
            path = self._path(change.path)
            original = path.read_bytes()
            try:
                text = original.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError("Only UTF-8 source files") from exc
            if (
                not change.old_text
                or change.old_text == change.new_text
                or text.count(change.old_text) != 1
            ):
                raise ConflictError("Old snippet must occur exactly once and change")
            updated = text.replace(change.old_text, change.new_text, 1) # -1 means replace all occurences
            if len(updated.encode("utf-8")) > MAX_FILE:
                raise ValueError("Updated file too large")
            before[change.path] = digest(original)
            after[change.path] = digest(updated.encode("utf-8"))
            diff = "".join(
                difflib.unified_diff(
                    text.splitlines(keepends=True),
                    updated.splitlines(keepends=True),
                    fromfile=f"a/{change.path}",
                    tofile=f"b/{change.path}",
                    n=3,
                )
            )
            if not diff:
                raise ValueError("No patch produced")
            patches.append(diff)
        patch = "".join(patches)
        if len(patch.encode("utf-8")) > MAX_PATCH:
            raise ValueError("Patch exceeds limit")
        git(self.root, "apply", "--check", "-", input_text=patch)
        proposal = Proposal(
            patch=patch,
            patch_id=digest(patch.encode()),
            base_commit=self.base_commit,
            before_hashes=before,
            after_hashes=after,
            paths=tuple(sorted(before)),
        )
        self.proposal = proposal
        return proposal

    def apply(self, approval_id: str) -> None:
        proposal = self.proposal
        if proposal is None or self.applied:
            raise ValueError("No pending proposal")
        if approval_id != proposal.patch_id:
            raise PermissionError("The exact patch was not approved")
        self._assert_clean()
        for name, expected in proposal.before_hashes.items():
            if digest(self._path(name).read_bytes()) != expected:
                raise ConflictError(f"File changed since preview: {name}")
        git(self.root, "apply", "--check", "-", input_text=proposal.patch)
        git(self.root, "apply", "-", input_text=proposal.patch)
        self.applied = True
        for name, expected in proposal.after_hashes.items():
            if digest(self._path(name).read_bytes()) != expected:
                raise ConflictError(f"Unexpected result when patching {name}")

    def rollback(self) -> None:
        proposal = self.proposal
        if proposal is None or not self.applied:
            raise ValueError("No applied proposal to reverse")
        # Refuse to overwrite ANY extra working-tree changes, including untracked files.
        status = git(self.root, "status", "--porcelain", "--untracked-files=all")
        expected = {f" M {name}" for name in proposal.paths}
        if set(status.splitlines()) != expected:
            raise ConflictError("Worktree differs from applied patch; manual review required")
        for name, expected_hash in proposal.after_hashes.items():
            if digest(self._path(name).read_bytes()) != expected_hash:
                raise ConflictError(f"Modified since apply: {name}")
        # Check whether the reverse patch is possible
        git(self.root, "apply", "--reverse", "--check", "-", input_text=proposal.patch)
        git(self.root, "apply", "--reverse", "-", input_text=proposal.patch)
        for name, expected_hash in proposal.before_hashes.items():
            if digest(self._path(name).read_bytes()) != expected_hash:
                raise ConflictError(f"Unexpected rollback result: {name}")
        self.applied = False
        self.proposal = None
        self._assert_clean()

    def diff(self) -> str:
        return git(self.root, "diff", "--", "*.py")

    def close(self) -> None:
        if self.closed:
            return
        # Do not delete a dirty worktree: preserve for review.
        self._assert_clean()
        git(self.source, "worktree", "remove", str(self.root))
        git(self.source, "branch", "-d", self.branch)
        self.container.rmdir()
        self.closed = True
