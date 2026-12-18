"""Durable progress and cumulative coding budget tests; no paid workers."""
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from orion import coding, config, control, jobstore
from orion.codingbudget import Budget
from orion.tools import Ctx, Tool, TASKS, task_begin, task_end
from orion.tools.tasks import task_status


class DurableTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        p=patch.object(config,'DATA',self.root);p.start();self.addCleanup(p.stop)
        self.task=task_begin('durable-test',Tool('ask_claude_code','test',lambda:None,background=True),'test')
        self.addCleanup(lambda:TASKS.pop(self.task.id,None))
        self.ctx=Ctx(self.task.id)
        self.job=coding.CodingJob(self.ctx,'Keep original requirements','fixture',str(self.root),'local')

    def test_elapsed_time_survives_revisions_excludes_pause(self):
        clock=[0.0];budget=Budget(100);token=control.Token()
        with patch('orion.codingbudget.time.monotonic',side_effect=lambda:clock[0]):
            with budget.active(token): clock[0]=5
            clock[0]=100
            self.assertEqual(budget.snapshot()['used_seconds'],5)
            with budget.active(token): clock[0]=103
            self.assertEqual(budget.snapshot()['used_seconds'],8)
            self.assertEqual(budget.snapshot()['remaining_seconds'],92)

    def test_budget_stops_owned_silent_process(self):
        token=control.Token();budget=Budget(.15)
        started=time.monotonic()
        with self.assertRaisesRegex(control.Cancelled,'budget exhausted'):
            with budget.active(token),control.use(token):
                control.run([sys.executable,'-c','import time; time.sleep(20)'],timeout=25,capture_output=True)
        self.assertTrue(budget.snapshot()['exhausted'])
        self.assertLess(time.monotonic()-started,5)

    def test_budget_is_terminal_not_revision_retry(self):
        self.job.budget=Budget(.05)
        attempts=[]
        def action(job):
            attempts.append(job.attempt)
            control.sleep(5)
        with self.assertRaisesRegex(control.Cancelled,'budget exhausted'):
            self.job.run(action)
        self.assertEqual(attempts,[1])
        saved=jobstore.list_saved()[0]
        self.assertTrue(saved['budget']['exhausted'])

    def test_finished_attempt_cannot_late_cancel(self):
        token=control.Token();budget=Budget(.06)
        with budget.active(token): pass
        time.sleep(.09)
        self.assertFalse(token.event.is_set())

    def test_checkpoint_roundtrip_includes_evidence_and_recovery_context(self):
        self.ctx.plan('editing','testing')
        self.ctx.stage('testing','Running build')
        self.ctx.activity('building app')
        self.job.verification={'tests_passed':12,'tests_ok':True}
        self.job.workspace=str(self.root/'candidate')
        self.job.checks=[{'kind':'file','path':'README.md','value':''}]
        jobstore.save(self.task)
        row=jobstore.list_saved()[0]
        self.assertEqual(row['activity'],'building app')
        self.assertEqual(row['plan'],['editing','testing'])
        self.assertEqual(row['verification']['tests_passed'],12)
        TASKS.pop(self.task.id)
        recovered=jobstore.recovery(self.task.id)
        self.assertIn('building app',recovered['args']['task'])
        self.assertIn('new transaction',recovered['args']['task'])
        self.assertEqual(recovered['args']['checks'],self.job.checks)

    def test_finished_result_visible_after_registry_loss(self):
        task_end(self.task.id,True,'Build and artifact checks passed')
        TASKS.pop(self.task.id)
        result=task_status(Ctx('observer'))
        self.assertIn('Saved task durable-test',result)
        self.assertIn('done, not running',result)
        self.assertIn('Build and artifact checks passed',result)
        self.assertEqual(jobstore.interrupted(),[])

    def test_old_checkpoint_without_new_fields_can_recover(self):
        jobstore.save(self.task)
        row=jobstore.list_saved()[0]
        import json,sqlite3
        for key in ('budget','activity','plan','steps','verification','result','finished'): row.pop(key,None)
        with sqlite3.connect(config.DATA/'jobs.db') as c:
            c.execute('UPDATE jobs SET payload=? WHERE id=?',(json.dumps(row),self.task.id))
        c.close()
        TASKS.pop(self.task.id)
        self.assertEqual(jobstore.recovery(self.task.id)['choice'],'local')

    def test_terminal_save_bypasses_progress_throttle(self):
        self.ctx.progress('editing')
        with patch.object(jobstore,'_save',wraps=jobstore._save) as save:
            jobstore.save(self.task,force=False)
            self.assertEqual(save.call_count,0)
            task_end(self.task.id,False,'budget exhausted',cancelled=True)
            self.assertEqual(save.call_count,1)
        self.assertEqual(jobstore.list_saved()[0]['result'],'budget exhausted')


def run_checks():
    result=unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(DurableTests).run(result)
    if not result.wasSuccessful(): raise AssertionError('\n'.join(d for _,d in result.failures+result.errors))
    return f'{result.testsRun} durable progress/budget checks passed'

if __name__=='__main__': print(run_checks())
