"""Run the Lesson 22B tutorial against a newly initialized disposable repository."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

from git_editor import Change, GitEditor

BUGGY = "return value.startswith('TXN-')"
FIXED = (
    "return bool(value.startswith('TXN-') and 4 <= len(value[4:]) <= 12 "
    "and value[4:].isascii() and value[4:].isdigit())"
)


def run(*args: str, cwd: Path):
    subprocess.run(list(args), cwd=cwd, check=True, capture_output=True, text=True, timeout=10)


def create_demo_repository() -> Path:
    """Copy prior lesson's trusted sample, then initialize a local Git repository."""
    repo = Path(tempfile.mkdtemp(prefix="lesson22b-source-"))
    shutil.copytree(Path(__file__).resolve().parent / "workspace", repo, dirs_exist_ok=True)
    run("git", "init", "-q", cwd=repo)
    run("git", "add", "-A", cwd=repo)
    run(
        "git",
        "-c",
        "user.name=Lesson Bot",
        "-c",
        "user.email=lesson@example.invalid",
        "commit",
        "-qm",
        "lesson demo baseline",
        cwd=repo,
    )
    return repo


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--approve", action="store_true", help="ask to apply the previewed patch")
    args = parser.parse_args()
    source = create_demo_repository()
    editor = GitEditor(source)
    print("SOURCE REPO:", source)
    print("ISOLATED WORKTREE:", editor.root)
    print("BASE COMMIT:", editor.base_commit)
    try:
        proposal = editor.propose(
            [
                Change("payment_app/validation.py", BUGGY, FIXED),
                Change(
                    "tests/test_payment.py",
                    "assert get_payment_status('TXN-ABCD') == {'error': 'invalid_transaction_id'}",
                    "assert get_payment_status('TXN-ABCD') == {'error': 'invalid_transaction_id'}\n"
                    "    assert get_payment_status('TXN-1234')['status'] == 'pending'",
                ),
            ]
        )
        print("\nPROPOSED DIFF:\n", proposal.patch)
        print("PATCH SHA256:", proposal.patch_id)
        if args.approve:
            entered = input(
                "To apply, paste the full PATCH SHA256, otherwise press Enter: "
            ).strip()
            if entered == proposal.patch_id:
                editor.apply(entered)
                print("\nAPPLIED IN ISOLATED WORKTREE. git diff:\n", editor.diff())
                answer = input("Reverse this exact patch? Type 'rollback': ").strip()
                if answer == "rollback":
                    editor.rollback()
                    editor.close()
                    print("Rolled back and removed the clean worktree.")
                else:
                    print("Worktree kept for inspection:", editor.root)
            else:
                print("Approval not given; no changes applied.")
                editor.close()
        else:
            print("Preview only. Rerun with --approve to see approval and rollback.")
            editor.close()
    finally:
        if not editor.closed:
            print("Review or manually clean this worktree:", editor.root)
        print("Disposable demo source repository:", source)


if __name__ == "__main__":
    main()
