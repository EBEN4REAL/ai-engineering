import tempfile
from pathlib import Path
from unittest.mock import patch
import unittest

from ai_patch import EditProposal, ProposedChange
from demo import create_demo_repository
from git_editor import GitEditor
from debug_loop import DebugWorkflow
from sandbox_runner import DockerTestRunner, TestResult


GOOD = """import re\n\ndef validate_payment_id(value: str) -> bool:\n    return bool(re.fullmatch(r'TXN-[0-9]{4,12}', value))\n"""


class StubRunner:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.calls = 0

    def run(self, root):
        self.calls += 1
        status = self.statuses.pop(0)
        return TestResult(status, 0 if status == 'passed' else 1, 'FAIL: malformed ID' if status == 'failed' else 'Ran 2 tests in 0.00s\nOK')


class DebugLoopTests(unittest.TestCase):
    def setUp(self):
        self.source = create_demo_repository()
        self.editor = GitEditor(self.source)
        self.path = 'payment_app/validation.py'
        self.original = (self.editor.root / self.path).read_text()

    def tearDown(self):
        if not self.editor.closed:
            if self.editor.applied:
                self.editor.rollback()
            self.editor.close()

    def proposal(self, task, editor, selected):
        self.assertEqual(selected, [self.path])
        self.assertIn('Attempt', task)
        return EditProposal(overview='fix', changes=[ProposedChange(
            path=self.path, old_text='return value.startswith(\'TXN-\')',
            new_text="return bool(__import__('re').fullmatch(r'TXN-[0-9]{4,12}', value))",
            rationale='numeric identifiers only')], verification=['unit tests'], risks=[])

    @staticmethod
    def approve(patch, patch_id):
        return patch_id

    def test_success_keeps_approved_patch_in_worktree(self):
        runner = StubRunner(['passed'])
        summary = DebugWorkflow(self.editor, runner, self.proposal, self.approve).execute('fix', [self.path])
        self.assertEqual(summary.status, 'passed')
        self.assertEqual(len(summary.attempts), 1)
        self.assertTrue(self.editor.applied)
        self.assertIn('+    return bool(', summary.final_diff)
        self.assertEqual((self.source / self.path).read_text(), self.original)

    def test_rejection_never_executes_tests(self):
        runner = StubRunner(['passed'])
        summary = DebugWorkflow(self.editor, runner, self.proposal, lambda p,h: 'no').execute('fix', [self.path])
        self.assertEqual(summary.status, 'rejected')
        self.assertEqual(runner.calls, 0)
        self.assertEqual(self.editor.diff(), '')

    def test_failed_then_passed_reapproves_new_proposal(self):
        runner = StubRunner(['failed', 'passed'])
        attempts = []
        def review(patch, patch_id):
            attempts.append(patch_id)
            return patch_id
        summary = DebugWorkflow(self.editor, runner, self.proposal, review).execute('fix', [self.path])
        self.assertEqual(summary.status, 'passed')
        self.assertEqual(len(summary.attempts), 2)
        self.assertEqual(len(attempts), 2)
        self.assertEqual(runner.calls, 2)

    def test_exhausted_rolls_back(self):
        runner = StubRunner(['failed', 'failed'])
        summary = DebugWorkflow(self.editor, runner, self.proposal, self.approve, max_attempts=2).execute('fix', [self.path])
        self.assertEqual(summary.status, 'exhausted')
        self.assertFalse(self.editor.applied)
        self.assertEqual(self.editor.diff(), '')

    def test_unavailable_fails_closed_and_rolls_back(self):
        runner = StubRunner(['unavailable'])
        summary = DebugWorkflow(self.editor, runner, self.proposal, self.approve).execute('fix', [self.path])
        self.assertEqual(summary.status, 'unavailable')
        self.assertFalse(self.editor.applied)
        self.assertEqual(runner.calls, 1)

    def test_approval_hash_mismatch_rejected(self):
        runner = StubRunner(['passed'])
        summary = DebugWorkflow(self.editor, runner, self.proposal, lambda p,h: '0'*64).execute('fix', [self.path])
        self.assertEqual(summary.status, 'rejected')

    def test_attempt_bounds(self):
        with self.assertRaises(ValueError):
            DebugWorkflow(self.editor, StubRunner([]), self.proposal, self.approve, max_attempts=0)


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.source = create_demo_repository()
        self.editor = GitEditor(self.source)

    def tearDown(self):
        self.editor.close()

    def test_command_uses_docker_and_is_read_only(self):
        cmd = DockerTestRunner().build_command(self.editor.root)
        self.assertIn('--network=none', cmd)
        self.assertIn('--read-only', cmd)
        self.assertIn('--cap-drop=ALL', cmd)
        self.assertIn('--pull=never', cmd)
        self.assertIn('--user=65534:65534', cmd)
        self.assertIn('type=bind,src=', ' '.join(cmd))
        self.assertIn('readonly', ' '.join(cmd))
        self.assertEqual(cmd[-7:], ['python','-B','-m','unittest','discover','-s','tests','-p','test_*.py','-v'][-7:])

    def test_missing_docker_does_not_run_host_python(self):
        with patch('sandbox_runner.shutil.which', return_value=None):
            output = DockerTestRunner().run(self.editor.root)
        self.assertEqual(output.status, 'unavailable')

    def test_timeout_status(self):
        import subprocess
        with patch('sandbox_runner.shutil.which', return_value='/usr/bin/docker'), \
             patch('sandbox_runner.subprocess.run', side_effect=subprocess.TimeoutExpired('docker', 1)):
            output = DockerTestRunner(timeout=1).run(self.editor.root)
        self.assertEqual(output.status, 'timeout')

    def test_zero_test_count_not_pass(self):
        from subprocess import CompletedProcess
        with patch('sandbox_runner.shutil.which', return_value='/usr/bin/docker'), \
             patch('sandbox_runner.subprocess.run', return_value=CompletedProcess(['docker'], 0, 'Ran 0 tests in 0s\nOK', '')):
            output = DockerTestRunner().run(self.editor.root)
        self.assertNotEqual(output.status, 'passed')


if __name__ == '__main__':
    unittest.main()
