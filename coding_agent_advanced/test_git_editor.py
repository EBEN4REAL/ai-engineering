from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

from git_editor import Change, ConflictError, GitEditor, git


def initialize_repo():
    temporary = tempfile.TemporaryDirectory(prefix="lesson22b-tests-")
    repo = Path(temporary.name)
    (repo / "app").mkdir()
    (repo / "tests").mkdir()
    (repo / "app" / "validation.py").write_text(
        "def valid(value):\n    return value.startswith('TXN-')\n"
    )
    (repo / "tests" / "test_validation.py").write_text("def test_1():\n    assert True\n")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "baseline",
        ],
        cwd=repo,
        check=True,
    )
    return temporary, repo


class GitEditorTests(unittest.TestCase):
    def setUp(self):
        self.temp, self.repo = initialize_repo()
        self.editor = GitEditor(self.repo)
        self.original = (self.repo / "app" / "validation.py").read_text()

    def tearDown(self):
        if not self.editor.closed:
            try:
                if self.editor.applied:
                    self.editor.rollback()
                self.editor.close()
            except (ConflictError, RuntimeError):
                pass
        self.temp.cleanup()

    def proposal(self):
        return self.editor.propose(
            [Change("app/validation.py", "value.startswith('TXN-')", "value.isdigit()")]
        )

    def test_proposal_is_read_only_and_pinned_to_base(self):
        p = self.proposal()
        self.assertIn("-    return value.startswith", p.patch)
        self.assertIn("+    return value.isdigit()", p.patch)
        self.assertEqual(p.base_commit, git(self.repo, "rev-parse", "HEAD").strip())
        self.assertEqual(self.original, (self.editor.root / "app/validation.py").read_text())
        self.assertEqual(self.original, (self.repo / "app/validation.py").read_text())

    def test_apply_and_rollback(self):
        p = self.proposal()
        self.editor.apply(p.patch_id)
        self.assertIn("value.isdigit()", (self.editor.root / "app/validation.py").read_text())
        self.assertEqual(self.original, (self.repo / "app/validation.py").read_text())
        self.editor.rollback()
        self.assertEqual(self.original, (self.editor.root / "app/validation.py").read_text())
        self.editor.close()

    def test_wrong_approval_is_rejected(self):
        self.proposal()
        with self.assertRaises(PermissionError):
            self.editor.apply("approved")

    def test_stale_edit_cannot_be_applied(self):
        p = self.proposal()
        target = self.editor.root / "app/validation.py"
        target.write_text(target.read_text() + "\n# concurrent edit\n")
        with self.assertRaises(ConflictError):
            self.editor.apply(p.patch_id)
        target.write_text(self.original)

    def test_external_edit_blocks_rollback(self):
        p = self.proposal()
        self.editor.apply(p.patch_id)
        target = self.editor.root / "app/validation.py"
        target.write_text(target.read_text() + "\n# external edit\n")
        with self.assertRaises(ConflictError):
            self.editor.rollback()
        target.write_text(target.read_text().replace("\n# external edit\n", ""))

    def test_multiple_files_one_preview(self):
        p = self.editor.propose(
            [
                Change("app/validation.py", "value.startswith('TXN-')", "value.isdigit()"),
                Change("tests/test_validation.py", "assert True", "assert 1 == 1"),
            ]
        )
        self.assertEqual(len(p.paths), 2)
        self.editor.apply(p.patch_id)
        self.assertIn("assert 1 == 1", (self.editor.root / "tests/test_validation.py").read_text())
        self.editor.rollback()

    def test_missing_snippet_rejected(self):
        with self.assertRaises(ConflictError):
            self.editor.propose([Change("app/validation.py", "not_here", "replacement")])

    def test_duplicate_paths_rejected(self):
        with self.assertRaises(ValueError):
            self.editor.propose(
                [
                    Change("app/validation.py", "a", "b"),
                    Change("app/validation.py", "c", "d"),
                ]
            )

    def test_path_traversal_rejected(self):
        with self.assertRaises(ValueError):
            self.editor.propose([Change("../outside.py", "a", "b")])

    def test_non_python_file_rejected(self):
        with self.assertRaises(ValueError):
            self.editor.propose([Change(".git/config", "a", "b")])

    def test_symlink_rejected(self):
        (self.editor.root / "app" / "link.py").symlink_to(self.repo / "app" / "validation.py")
        with self.assertRaises(ConflictError):
            self.editor.propose([Change("app/link.py", "a", "b")])
        (self.editor.root / "app" / "link.py").unlink()

    def test_dirty_source_refused(self):
        (self.repo / "app" / "validation.py").write_text("dirty\n")
        with self.assertRaises(ValueError):
            GitEditor(self.repo)

    def test_applied_patch_cannot_be_applied_twice(self):
        p = self.proposal()
        self.editor.apply(p.patch_id)
        with self.assertRaises(ValueError):
            self.editor.apply(p.patch_id)

    def test_clean_close_refuses_dirty_worktree(self):
        (self.editor.root / "new.txt").write_text("user data")
        with self.assertRaises(ConflictError):
            self.editor.close()
        (self.editor.root / "new.txt").unlink()

    def test_reversed_patch_preserves_source_repository(self):
        p = self.proposal()
        self.editor.apply(p.patch_id)
        self.editor.rollback()
        self.assertEqual(self.original, (self.repo / "app/validation.py").read_text())
        self.assertFalse(git(self.repo, "status", "--porcelain").strip())


if __name__ == "__main__":
    unittest.main()
