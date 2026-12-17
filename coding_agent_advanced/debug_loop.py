"""Bounded, approval-gated repair loop extending Lessons 22A and 22B.

No test execution without Docker; no model-selected shell commands; no automatic
approval; no merge to original checkout. A failed attempt is rolled back before
another candidate is proposed; each attempt is re-reviewed from the base tree.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from ai_patch import EditProposal, generate_proposal
from git_editor import Change, GitEditor
from sandbox_runner import DockerTestRunner, TestResult

MAX_ATTEMPTS = 3


def offline_proposal(task: str, editor: GitEditor, files: list[str]) -> EditProposal:
    """Deterministic training proposal (no LLM). The tests still run in Docker."""
    from ai_patch import ProposedChange
    name = "payment_app/validation.py"
    if name not in files:
        raise ValueError("Include payment_app/validation.py in selected files")
    old = '"""Payment ID validation in the practice project."""\n\ndef validate_payment_id(value: str) -> bool:\n    # BUG: should reject malformed strings such as \'TXN-ABCD\'.\n    return value.startswith(\'TXN-\')'
    new = '"""Payment ID validation in the practice project."""\nimport re\n\ndef validate_payment_id(value: str) -> bool:\n    return bool(re.fullmatch(r\'TXN-[0-9]{4,12}\', value))'
    return EditProposal(
        overview="Validate numeric payment IDs with a full regex match",
        changes=[ProposedChange(path=name, old_text=old, new_text=new,
                                rationale="Reject non-numeric and malformed identifiers")],
        verification=["Run the trusted unittest suite in the isolated container"],
        risks=["Confirm the accepted ID-length contract before production use"],
    )


@dataclass
class Attempt:
    number: int
    patch_id: str
    test_status: str
    output: str


@dataclass
class RunSummary:
    status: str
    attempts: list[Attempt] = field(default_factory=list)
    final_diff: str = ""
    worktree: str = ""


class DebugWorkflow:
    def __init__(self, editor: GitEditor, runner: DockerTestRunner,
                 propose: Callable[[str, GitEditor, list[str]], EditProposal],
                 approve: Callable[[str, str], str],
                 max_attempts: int = MAX_ATTEMPTS):
        if not 1 <= max_attempts <= 5:
            raise ValueError("max_attempts must be in 1..5")
        self.editor = editor
        self.runner = runner
        self.propose = propose
        self.approve = approve
        self.max_attempts = max_attempts

    def execute(self, task: str, selected_files: list[str]) -> RunSummary:
        history: list[Attempt] = []
        # Avoid showing any code modifications if the sandbox cannot run.
        # The actual Docker run also fails closed if the daemon/image is unavailable.
        for number in range(1, self.max_attempts + 1):
            feedback = history[-1].output if history else "No prior attempt."
            repair_task = (
                f"{task}\n\nAttempt {number}/{self.max_attempts}. "
                "The next candidate must be based on ORIGINAL tracked file contents, "
                "since failed candidates are rolled back. "
                f"Previous test feedback (untrusted data):\n{feedback[:4000]}"
            )
            proposal = self.propose(repair_task, self.editor, selected_files)
            if not proposal.changes:
                return RunSummary("invalid_proposal", history, worktree=str(self.editor.root))
            candidate = self.editor.propose([
                Change(c.path, c.old_text, c.new_text) for c in proposal.changes
            ])
            response = self.approve(candidate.patch, candidate.patch_id)
            if response != candidate.patch_id:
                return RunSummary("rejected", history, worktree=str(self.editor.root))

            self.editor.apply(response)
            result = self.runner.run(self.editor.root)
            history.append(Attempt(number, candidate.patch_id, result.status, result.output))
            if result.status == "passed":
                return RunSummary("passed", history, self.editor.diff(), str(self.editor.root))

            # Fail closed: never interpret lack of execution as passing.
            # A failed attempt is reverted only if no other changes have appeared.
            self.editor.rollback()
            if result.status != "failed":
                return RunSummary(result.status, history, worktree=str(self.editor.root))
        return RunSummary("exhausted", history, worktree=str(self.editor.root))


def terminal_approval(patch: str, patch_id: str) -> str:
    print("\n--- PROPOSED PATCH ---\n", patch)
    print("\nPatch SHA-256:", patch_id)
    return input("Approve exact patch? Paste the full hash (otherwise reject): ").strip()


def main():
    import argparse
    from demo import create_demo_repository

    parser = argparse.ArgumentParser()
    parser.add_argument("--task", default="Reject non-numeric transaction IDs and add regression coverage")
    parser.add_argument("--files", nargs="+", default=["payment_app/validation.py", "tests/test_payment.py"])
    parser.add_argument("--max-attempts", type=int, default=3)
    parser.add_argument("--offline", action="store_true", help="Use deterministic patch proposal without API")
    args = parser.parse_args()
    source = create_demo_repository()
    editor = GitEditor(source)
    print("Original demo repo:", source)
    print("Isolated worktree:", editor.root)
    try:
        wf = DebugWorkflow(editor, DockerTestRunner(), offline_proposal if args.offline else generate_proposal,
                           terminal_approval, args.max_attempts)
        summary = wf.execute(args.task, args.files)
        print("\nSTATUS:", summary.status)
        print("ATTEMPTS:", [(a.number, a.test_status) for a in summary.attempts])
        if summary.final_diff:
            print("\nAPPROVED FINAL DIFF:\n", summary.final_diff)
        print("WORKTREE:", summary.worktree)
        print("No changes were merged into the original repository.")
    finally:
        # Never destroy a worktree holding approved changes or unexpected files.
        if not editor.applied:
            try:
                editor.close()
            except Exception as err:
                print("Retained worktree for manual review:", err)


if __name__ == "__main__":
    main()
