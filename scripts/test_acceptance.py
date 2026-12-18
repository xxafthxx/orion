"""Artifact acceptance and real isolated promotion, using temporary repositories."""
import shutil
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from orion import acceptance, isolation, control, config
from orion.tools import claude_code as cc


class Checks(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        (self.root / 'source.py').write_text('original')
        (self.root / '.gitignore').write_text('data/\n.env\n')
        (self.root / '.env').write_text('private fixture')
        (self.root / 'data').mkdir()
        (self.root / 'data/keep').write_text('preserve')
        isolation.git(self.root, 'init', '-q')
        isolation.git(self.root, 'add', '-A')
        isolation.git(self.root, 'commit', '-qm', 'baseline')
        self.revision = isolation.git(self.root, 'rev-parse', 'HEAD').decode().strip()

    def checkout(self):
        tx = isolation.Checkout(self.root, self.revision)
        def cleanup():
            resolved = tx.path.resolve()
            assert resolved.parent == Path(tempfile.gettempdir()).resolve() and resolved.name.startswith('orion-selfdev-')
            def writable(fn, name, error):
                assert Path(name).resolve().is_relative_to(resolved)
                os.chmod(name, stat.S_IWRITE)
                fn(name)
            shutil.rmtree(resolved, onerror=writable)
        self.addCleanup(cleanup)
        return tx

    def test_missing_and_wrong_content_fail(self):
        for check in ({'kind':'file','path':'README.md'}, {'kind':'contains','path':'source.py','value':'required'}):
            with self.assertRaisesRegex(RuntimeError, 'Acceptance failed'):
                acceptance.verify(self.root, [check])
        self.assertIn('passed', acceptance.verify(self.root, [{'kind':'contains','path':'source.py','value':'original'}]))

    def test_rejects_shell_private_and_escape(self):
        for check in ({'kind':'shell','path':'source.py'}, {'kind':'file','path':'../outside'},
                      {'kind':'file','path':'.env'}, {'kind':'file','path':'data/keep'}):
            with self.assertRaises(ValueError):
                acceptance.validate([check])

    def test_worker_isolated_and_secrets_not_exported(self):
        tx = self.checkout()
        (tx.path/'source.py').write_text('candidate')
        self.assertEqual((self.root/'source.py').read_text(), 'original')
        self.assertFalse((tx.path/'.env').exists())
        self.assertFalse((tx.path/'data/keep').exists())
        self.assertTrue((tx.path/'.git').is_dir())

    def test_apply_and_owned_rollback(self):
        tx = self.checkout()
        (tx.path/'source.py').write_text('candidate')
        (tx.path/'new.py').write_text('added')
        tx.apply()
        self.assertEqual((self.root/'source.py').read_text(), 'candidate')
        tx.undo()
        self.assertEqual((self.root/'source.py').read_text(), 'original')
        self.assertFalse((self.root/'new.py').exists())
        self.assertEqual((self.root/'data/keep').read_text(), 'preserve')

    def test_concurrent_production_edit_blocks_all_application(self):
        tx = self.checkout()
        (tx.path/'source.py').write_text('candidate')
        (self.root/'another.py').write_text('external change')
        with self.assertRaisesRegex(RuntimeError, 'Production source changed'):
            tx.apply()
        self.assertEqual((self.root/'source.py').read_text(), 'original')
        self.assertEqual((self.root/'another.py').read_text(), 'external change')

    def test_rollback_preserves_later_edits(self):
        tx = self.checkout()
        (tx.path/'source.py').write_text('candidate')
        tx.apply()
        (self.root/'source.py').write_text('external change')
        with self.assertRaisesRegex(RuntimeError, 'preserved subsequent edits'):
            tx.undo()
        self.assertEqual((self.root/'source.py').read_text(), 'external change')

    def test_partial_promotion_failure_can_roll_back(self):
        tx = self.checkout()
        (tx.path/'source.py').write_text('candidate')
        (tx.path/'other.py').write_text('added')
        original = isolation.put
        calls = []
        def fail(root, name, content):
            calls.append(name)
            if len(calls) == 2:
                raise OSError('disk failure')
            original(root, name, content)
        with patch.object(isolation, 'put', side_effect=fail):
            with self.assertRaises(OSError):
                tx.apply()
        tx.undo()
        self.assertEqual(isolation.source(self.root), tx.before)

    def test_existing_regressions_cannot_be_weakened(self):
        (self.root/'scripts').mkdir()
        (self.root/'scripts/test_existing.py').write_text('assert True')
        isolation.git(self.root, 'add', '-A')
        isolation.git(self.root, 'commit', '-qm', 'tests')
        self.revision = isolation.git(self.root, 'rev-parse', 'HEAD').decode().strip()
        tx = self.checkout()
        (tx.path/'scripts/test_existing.py').write_text('pass')
        with self.assertRaisesRegex(RuntimeError, 'manual review'):
            tx.apply()

    def test_cancel_prevents_promotion(self):
        tx = self.checkout()
        (tx.path/'source.py').write_text('candidate')
        token = control.Token(); token.cancel()
        with control.use(token), self.assertRaises(control.Cancelled):
            tx.apply()
        self.assertEqual((self.root/'source.py').read_text(), 'original')

    def test_external_provider_repairs_failed_artifact_check(self):
        from orion import engineers
        from orion.tools import Ctx, Tool, task_begin, TASKS
        task = task_begin('acceptance-test', Tool('ask_claude_code', 'test', lambda: None), 'test')
        ctx = Ctx(task.id)
        self.addCleanup(lambda: TASKS.pop(task.id, None))
        calls = []
        def worker(ctx, prompt, cwd, *args):
            calls.append(prompt)
            if len(calls) == 2:
                Path(cwd, 'README.md').write_text('Run instructions')
            return 'Worker claims done', [], 'codex'
        with patch.object(cc, 'projects', return_value={'fixture': str(self.root)}), \
                patch.object(cc, '_show'), patch.object(engineers, 'run', side_effect=worker):
            answer = cc.ask_claude_code(ctx, 'Create README.md', project='fixture', engineer='codex',
                                       checks=[{'kind':'file','path':'README.md'}])
        self.assertEqual(len(calls), 2)
        self.assertIn('Acceptance failed', calls[1])
        self.assertIn('Artifact acceptance passed', answer)

    def test_crlf_baseline_is_preserved(self):
        (self.root/'source.py').write_bytes(b'line one\r\nline two\r\n')
        isolation.git(self.root, 'add', '-A')
        isolation.git(self.root, 'commit', '-qm', 'windows source')
        self.revision = isolation.git(self.root, 'rev-parse', 'HEAD').decode().strip()
        tx = self.checkout()
        self.assertEqual((tx.path/'source.py').read_bytes(), (self.root/'source.py').read_bytes())

    def test_selftest_uses_candidate_cwd_and_external_models(self):
        from types import SimpleNamespace
        with patch.object(control, 'run', return_value=SimpleNamespace(stdout='{"ok":true}', stderr='')) as run:
            cc.selftest(cwd=self.root)
        self.assertEqual(run.call_args.kwargs['cwd'], str(self.root))
        self.assertEqual(run.call_args.kwargs['env']['ORION_MODELS_DIR'], str(config.MODELS))


def run_checks():
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(Checks).run(result)
    if not result.wasSuccessful():
        raise AssertionError('\n'.join(detail for _, detail in result.failures + result.errors))
    return f'{result.testsRun} acceptance/isolation checks passed'

if __name__ == '__main__':
    print(run_checks())
