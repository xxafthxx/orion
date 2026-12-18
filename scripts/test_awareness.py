"""Runtime source identity, verification freshness and factual status regressions."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from orion import awareness, execution, config


class AwarenessTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        (self.root/'orion').mkdir();(self.root/'ui').mkdir();(self.root/'scripts').mkdir()
        (self.root/'orion/app.py').write_text('baseline')
        (self.root/'ui/app.js').write_text('baseline')
        (self.root/'scripts/test_app.py').write_text('test baseline')
        (self.root/'config.yaml').write_text('local: true')

    def test_detects_changes_additions_and_deletions(self):
        boot=awareness.Startup(self.root)
        self.assertEqual(boot.changes()['state'],'matches_startup_snapshot')
        (self.root/'orion/app.py').write_text('new code')
        (self.root/'orion/new.py').write_text('new tool')
        (self.root/'config.yaml').unlink()
        changed=boot.changes()
        self.assertEqual(changed['state'],'restart_required')
        self.assertEqual(set(changed['backend_changed']),{'orion/app.py','orion/new.py','config.yaml'})

    def test_hud_changes_are_separate_from_backend(self):
        boot=awareness.Startup(self.root)
        (self.root/'ui/app.js').write_text('updated HUD')
        self.assertEqual(boot.changes()['backend_changed'],[])
        self.assertEqual(boot.changes()['hud_changed'],['ui/app.js'])

    def test_secrets_runtime_and_journal_not_hashed(self):
        before=awareness.files(self.root,True)
        (self.root/'.env').write_text('secret fixture')
        (self.root/'CHANGES.md').write_text('journal')
        (self.root/'data').mkdir();(self.root/'data/chat.json').write_text('private fixture')
        self.assertEqual(awareness.files(self.root,True),before)

    def test_verification_invalidates_on_source_or_test_change(self):
        before=awareness.files(self.root,True)
        awareness.record_verification(self.root,before,[{'ok':True}],True)
        self.assertEqual(awareness.verification(self.root)['state'],'passed_for_current_source')
        (self.root/'scripts/test_app.py').write_text('changed test')
        self.assertEqual(awareness.verification(self.root)['state'],'stale_or_changed_during_test')

    def test_edit_during_test_cannot_certify_new_source(self):
        before=awareness.files(self.root,True)
        (self.root/'orion/app.py').write_text('changed while testing')
        awareness.record_verification(self.root,before,[{'ok':True}],True)
        self.assertEqual(awareness.verification(self.root)['state'],'stale_or_changed_during_test')

    def test_failed_missing_and_broken_reports_are_not_success(self):
        self.assertEqual(awareness.verification(self.root)['state'],'not_recorded')
        awareness.record_verification(self.root,awareness.files(self.root,True),[{'ok':False}],False)
        self.assertEqual(awareness.verification(self.root)['state'],'failed_for_current_source')
        (self.root/'data/last-verification.json').write_text('{broken')
        self.assertEqual(awareness.verification(self.root)['state'],'unreadable_report')

    def test_report_pass_does_not_imply_pending_changes_loaded(self):
        boot=awareness.Startup(self.root)
        (self.root/'orion/app.py').write_text('saved only')
        awareness.record_verification(self.root,awareness.files(self.root,True),[{'ok':True}],True)
        from orion import jobstore
        with patch.object(awareness,'STARTUP',boot),patch.object(config,'ROOT',self.root),patch.object(jobstore,'interrupted',return_value=[]):
            report=awareness.status(check_services=False)
        message=awareness.describe(report)
        self.assertIn('Restart required',message)
        self.assertIn('current disk source',message)
        self.assertIn('not confirmed loaded',message)

    def test_narrow_status_routing_preserves_actions_and_other_questions(self):
        for text in ('Are the new changes live?', 'What model are you running?', 'What can you do?',
                     'Check your capabilities', 'Do you need a restart?'):
            self.assertTrue(execution.system_status_request(text),text)
        for text in ('Restart yourself', 'Use Codex to add capabilities', 'Do not check your capabilities',
                     'What can you do with this image?', 'How far along is coding?', 'Are the changes to my website correct?'):
            self.assertFalse(execution.system_status_request(text),text)

    def test_diagnostic_receipt_does_not_prove_a_mutation(self):
        self.assertFalse(execution.supported_claim('I updated your code.',
            [{'name':'system_status','ok':True,'state':'completed'}]))

    def test_status_route_uses_tool_receipt_without_inference(self):
        from scripts.test_reliability import ReliabilityTests
        from orion import llm
        from orion.hub import hub
        helper=ReliabilityTests()
        brain=helper.bare_brain('Are the new changes live?')
        brain._run_tool=Mock(return_value='Restart required: saved source differs.')
        with patch.object(llm,'chat') as inference, patch.object(hub,'emit') as emit:
            brain._turn()
        emit.assert_any_call('request_done', source='system_status')
        inference.assert_not_called()
        brain._run_tool.assert_called_once_with('system_status', {"focus":"activation"})
        brain.say.assert_called_once_with('Restart required: saved source differs.')


def run_checks():
    result=unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(AwarenessTests).run(result)
    if not result.wasSuccessful(): raise AssertionError('\n'.join(d for _,d in result.failures+result.errors))
    return f'{result.testsRun} runtime awareness checks passed'

if __name__=='__main__': print(run_checks())
