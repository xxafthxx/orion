"""Resume handoff regressions with isolated stores and simulated Codex output."""
import io
import json
import queue
import tempfile
import threading
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from orion import brain, coding, config, control, engineers, jobstore, selection, store
from orion.tools import Ctx, TASKS, Tool, task_begin

class ResumeTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for target, name, value in [(config, 'DATA', self.root), (store, 'DB_PATH', self.root/'store.db')]:
            p = patch.object(target, name, value); p.start(); self.addCleanup(p.stop)
        store.init()
        self.old = dict(TASKS); TASKS.clear()
        self.addCleanup(lambda: (TASKS.clear(), TASKS.update(self.old)))
        self.task = task_begin('abcd1234', Tool('develop_orion', 'test', lambda: None, background=True), 'test')
        self.job = coding.CodingJob(Ctx(self.task.id), 'Report changes before restart', 'orion', str(self.root), 'codex', 'gpt-6-astra')

    def test_actual_resume_phrase_targets_existing_job(self):
        phrase = 'Ask Codex to continue where he left off, because my token usage was refreshed. Resume it.'
        self.assertEqual(coding.command(phrase), ('resume', 'codex', ''))
        self.assertIs(coding.identify('codex'), self.job)
        self.job.paused = True
        engineers.set_cooldown('codex', datetime.now()+timedelta(hours=1))
        self.job.change('resume')
        self.assertIsNone(engineers.cooldown('codex'))
        self.assertEqual(self.job.choice.model, 'gpt-6-astra')

    def test_handoff_roundtrip_after_registry_loss(self):
        self.job.revisions.append('Keep automatic restart')
        self.job.observe('Command failed: test_restart_reporting.py exit 1')
        self.job.pause_reason = 'Usage limit'
        self.job.workspace = str(self.root/'candidate')
        self.task.status = 'paused'
        jobstore.save(self.task)
        TASKS.clear()
        recovered = jobstore.recovery(coding.saved_target('codex'))
        text = recovered['args']['request']
        for expected in ['Report changes before restart', 'Keep automatic restart', 'test_restart_reporting.py', 'Usage limit', 'candidate']:
            self.assertIn(expected, text)
        self.assertEqual(recovered['model'], 'gpt-6-astra')

    def test_natural_retry_queues_saved_brief_not_new_summary(self):
        self.task.status = 'cancelled'; self.task.finished = 1
        jobstore.save(self.task)
        b = brain.Brain.__new__(brain.Brain)
        b._control_lock = threading.RLock(); b._generation = 0; b.q = queue.Queue()
        result = b._coding_input('Try again the previous request')
        self.assertIn('Recovery queued', result)
        pending = b.q.get()[1]
        self.assertEqual(pending['recovery_id'], self.task.id)
        self.assertIn('Report changes before restart', pending['args']['request'])
        self.assertEqual(pending['choice'].model, 'gpt-6-astra')

    def test_multiple_projects_require_identity(self):
        self.task.finished = 1; self.task.status = 'failed'; jobstore.save(self.task)
        other = task_begin('eeee1234', Tool('develop_orion', 'test', lambda: None), 'test')
        coding.CodingJob(Ctx(other.id), 'Other', 'other', str(self.root/'other'), 'codex')
        other.finished = 1; other.status = 'failed'; jobstore.save(other)
        with self.assertRaisesRegex(selection.ChoiceRequired, 'Which saved task'):
            coding.saved_target('codex')

    def test_codex_command_denial_is_limit_even_with_last_message(self):
        events = [
            {'type':'item.completed','item':{'type':'agent_message','text':'I will run tests now'}},
            {'type':'item.completed','item':{'type':'command_execution','command':'python tests.py','exit_code':1,
                'aggregated_output':"Automatic approval review failed: You have hit your usage limit"}}]
        proc = Mock(returncode=0)
        proc.stdin = Mock()
        proc.stdout = io.StringIO('\n'.join(json.dumps(e) for e in events))
        cm = Mock(); cm.__enter__ = Mock(return_value=proc); cm.__exit__ = Mock(return_value=False)
        with patch.object(engineers, 'codex_path', return_value='codex.exe'), patch.object(control, 'process', return_value=cm):
            with self.assertRaises(engineers.Limit):
                engineers._codex(self.job.ctx, 'brief', str(self.root), 'edit', 'test', True)
        self.assertIn('tests.py', self.job.brief())
        self.assertIn('usage limit', self.job.brief())

    def test_worker_error_never_counts_as_success_after_commentary(self):
        events = [{'type':'item.completed','item':{'type':'agent_message','text':'Starting'}},
                  {'type':'turn.failed','error':{'message':'connection lost'}}]
        proc = Mock(returncode=1, stdout=io.StringIO('\n'.join(json.dumps(e) for e in events)))
        cm = Mock(); cm.__enter__ = Mock(return_value=proc); cm.__exit__ = Mock(return_value=False)
        with patch.object(engineers, 'codex_path', return_value='codex.exe'), patch.object(control, 'process', return_value=cm):
            with self.assertRaisesRegex(RuntimeError, 'connection lost'):
                engineers._codex(self.job.ctx, 'brief', str(self.root), 'edit', 'test', True)

    def test_successful_source_read_mentioning_quota_does_not_pause(self):
        events = [{'type':'item.completed','item':{'type':'command_execution','exit_code':0,
                    'aggregated_output':'Source code: usage limit, automatic approval review'}},
                  {'type':'item.completed','item':{'type':'agent_message','text':'Verified'}}]
        proc = Mock(returncode=0, stdout=io.StringIO('\n'.join(json.dumps(e) for e in events)))
        cm = Mock(); cm.__enter__ = Mock(return_value=proc); cm.__exit__ = Mock(return_value=False)
        with patch.object(engineers, 'codex_path', return_value='codex.exe'), patch.object(control, 'process', return_value=cm):
            answer, _ = engineers._codex(self.job.ctx, 'brief', str(self.root), 'edit', 'test', True)
        self.assertEqual(answer, 'Verified')

    def test_pause_and_resume_carries_evidence_into_real_coordinator(self):
        seen = []
        def action(job):
            seen.append(job.brief())
            if len(seen) == 1:
                job.observe('Partial source saved; build not run')
                raise selection.ChoiceRequired('Usage limit reached')
            return 'verified'
        result = []
        worker = threading.Thread(target=lambda: result.append(self.job.run(action)))
        worker.start()
        try:
            import time
            until = time.monotonic()+5
            while not self.job.paused and time.monotonic()<until: time.sleep(.01)
            self.assertTrue(self.job.paused)
            self.job.change('resume')
            worker.join(5)
            self.assertEqual(result, ['verified'])
            self.assertIn('Partial source saved', seen[1])
            self.assertIn('Usage limit', seen[1])
        finally:
            self.job.token.cancel(); worker.join(5)

def run_checks():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(ResumeTests)
    result = unittest.TextTestRunner(stream=io.StringIO()).run(suite)
    if not result.wasSuccessful(): raise AssertionError(str(result.failures+result.errors))
    return f'{result.testsRun} resume checks passed'

if __name__ == '__main__': unittest.main()
