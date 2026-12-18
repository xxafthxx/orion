"""Regression evidence for dispatch, truthful receipts, memory migration and recovery."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from orion import brain, config, execution, jobstore, memory, selection, store
from orion.tools import Tool, Ctx, TOOLS, TASKS
from orion.tools.knowledge import calculate, search_documents
from scripts.test_brain import chunk, call


class ReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for obj, key, value in ((config, "DATA", Path(self.tmp.name)),
                                (store, "DB_PATH", Path(self.tmp.name) / "test.db"),
                                (memory, "_ready", False)):
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)
        store.init()

    def bare_brain(self, text):
        b = brain.Brain.__new__(brain.Brain)
        b.last_user = text
        b.messages = [{"role": "user", "content": text}]
        b.cancel = threading.Event()
        b._control_lock = threading.RLock()
        b._pending_choice = b._dispatch_choice = b._selected_choice = None
        b.recalled = ""
        b.turn_replies = []
        b.say = Mock()
        return b

    def test_recurring_failures_separate_cancellation_and_tool_identity(self):
        from orion import reliability
        for status in ('ok', 'failed', 'invalid_arguments', 'cancelled'):
            reliability.record('tool', name='example', status=status)
        reliability.record('tool', name='other', status='failed')
        result = reliability.summary()
        row = result['recurring_failures'][0]
        self.assertEqual(row['tool'], 'example')
        self.assertEqual(row['failures'], 2)
        self.assertEqual(row['completed_attempts'], 3)
        self.assertEqual(row['failure_rate'], .667)
        self.assertEqual(row['cancelled'], 1)
        self.assertTrue(row['latest_failure_at'])
        self.assertEqual(len(result['recurring_failures']), 1)

    def test_no_measurements_or_only_cancelled_never_implies_success(self):
        from orion import reliability
        self.assertEqual(reliability.summary()['events'], 0)
        reliability.record('tool', name='example', status='cancelled')
        result = reliability.summary()
        self.assertIsNone(result['tools']['example']['failure_rate'])
        self.assertEqual(result['recurring_failures'], [])

    def test_failure_summary_is_bounded_and_tolerates_invalid_json(self):
        from orion import reliability
        import sqlite3
        from contextlib import closing
        reliability.record('tool', name='old', status='failed')
        with closing(sqlite3.connect(config.DATA / 'reliability.db')) as c, c:
            c.executemany('INSERT INTO events VALUES (?, ?, ?)',
                         [('now', 'tool', '{broken')] * 1000)
        result = reliability.summary()
        self.assertEqual(result['events'], 1000)
        self.assertEqual(result['skipped_invalid_events'], 1000)
        self.assertEqual(result['tools'], {})

    def test_failure_focus_avoids_model_probe_and_raw_payloads(self):
        from orion import reliability
        from orion.tools.reliability import reliability_status
        reliability.record('tool', name='example', status='failed', output='PRIVATE_FIXTURE')
        with patch.object(reliability, 'baseline') as baseline:
            result = reliability_status(Ctx('test'), focus='failures')
        baseline.assert_not_called()
        self.assertNotIn('PRIVATE_FIXTURE', json.dumps(result))

    def test_followup_keeps_explicit_choice_conflict_does_not(self):
        choice = selection.Choice("codex", "gpt-6-astra")
        self.assertEqual(execution.provider("OK, do it", choice), choice)
        with self.assertRaises(selection.ChoiceRequired):
            execution.provider("Use Claude or Codex", choice)
        self.assertTrue(selection.is_choice_reply("Okay, just do Codex then, I confirm."))

    def test_direct_dispatch_without_model_and_full_reference(self):
        b = self.bare_brain("Make Codex do the changes on you, high effort.")
        store.kv_set("expert:last_report", "Build evaluation and multi-step verification.")
        b._run_tool = Mock(return_value="Started in the background (task 12345678).")
        with patch.object(brain.llm, "chat") as model:
            b._turn()
        model.assert_not_called()
        self.assertEqual(b._run_tool.call_args.args[0], "develop_orion")
        self.assertIn("multi-step verification", b._run_tool.call_args.args[1]["request"])
        self.assertIn("high effort", b._run_tool.call_args.args[1]["request"])

    def test_direct_request_reaches_actual_dispatcher_with_codex(self):
        b = self.bare_brain("Use Codex to fix ORION, high effort.")
        finished = threading.Event()
        b.announce = Mock(side_effect=lambda _: finished.set())
        worker = Mock(return_value="Stub worker completed; no production edits.")
        params = {key: {"type": "string"} for key in ("request", "engineer", "model")}
        t = Tool("develop_orion", "Development stub", worker, params, ["request"], background=True)
        with patch.dict(TOOLS, {"develop_orion": t}, clear=True), patch.dict(TASKS, {}, clear=True), \
                patch.object(brain.llm, "chat") as model, patch.object(brain.hub, "emit"), \
                patch.object(brain.hub, "feed_line"):
            b._turn()
            self.assertTrue(finished.wait(5))
        model.assert_not_called()
        worker.assert_called_once()
        self.assertEqual(worker.call_args.kwargs["engineer"], "codex")
        self.assertIn("high effort", worker.call_args.kwargs["request"])
        self.assertIn("task ", b.say.call_args.args[0])

    def test_questions_negations_are_not_direct_dispatch(self):
        for text in ("Why didn't you improve ORION?", "Don't fix yourself yet", "What should we add to ORION?"):
            self.assertFalse(execution.self_development(text), text)

    def test_research_cannot_be_dispatched_to_an_editing_worker(self):
        for text in ("Ask Codex to research how to improve ORION, do not change files.",
                     "Use Codex to review LoRA, research only.", "Ask Codex to explain the architecture.",
                     "Consult Codex about improving tool descriptions, report only."):
            self.assertTrue(execution.research_request(text))
            self.assertFalse(execution.self_development(text))
        self.assertFalse(execution.research_request("Use Codex to implement the plan on ORION."))

    def test_false_start_is_never_spoken_and_repair_executes(self):
        b = self.bare_brain("Please start the task with Codex")
        def run(*args):
            b._turn_receipts.append({"name": "develop_orion", "ok": True, "state": "accepted"})
            return "Started in the background (task 12345678)."
        b._run_tool = Mock(side_effect=run)
        streams = [[chunk("I am initiating the task now.")], [chunk(calls=[call("develop_orion")])],
                   [chunk("Task 12345678 was accepted and is running in the background.")]]
        with patch.object(brain.llm, "chat", side_effect=[iter(s) for s in streams]), \
                patch.object(brain, "system_prompt", return_value=""), \
                patch.object(brain, "running_jobs", return_value=""), \
                patch.object(brain.tts, "speak") as speech, patch.object(brain.hub, "emit"):
            b._turn()
        self.assertEqual(b._run_tool.call_count, 1)
        self.assertNotIn("initiating", " ".join(c.args[0] for c in speech.call_args_list))
        self.assertEqual(len(b.turn_replies), 1)

    def test_pending_provider_question_does_not_block_unrelated_conversation(self):
        b = self.bare_brain("What is the capital of France?")
        b._pending_choice = {"tool": "develop_orion", "args": {}, "original": "Improve yourself"}
        with patch.object(brain.llm, "chat", return_value=iter([chunk("Paris is the capital of France.")])), \
                patch.object(brain, "system_prompt", return_value=""), \
                patch.object(brain, "running_jobs", return_value=""), \
                patch.object(brain.tts, "speak"), patch.object(brain.hub, "emit"):
            b._turn()
        self.assertEqual(b.turn_replies, ["Paris is the capital of France."])
        self.assertIsNotNone(b._pending_choice)

    def test_failed_tools_and_readonly_status_cannot_ground_start(self):
        for receipt in ({"name": "develop_orion", "ok": False, "state": "failed"},
                        {"name": "task_status", "ok": True, "state": "completed"}):
            self.assertFalse(execution.supported_claim("I have started the job.", [receipt]))
        self.assertFalse(execution.supported_claim("I have implemented the changes.",
                         [{"name": "develop_orion", "ok": True, "state": "accepted"}]))

    def test_argument_validation_before_side_effects(self):
        t = Tool("example", "Example", Mock(), {"count": {"type": "integer", "minimum": 1}}, ["count"])
        for args in ({}, {"count": True}, {"count": "1"}, {"count": 0}, {"count": 1, "shell": "bad"}):
            with self.assertRaises(ValueError):
                execution.validate_arguments(t, args)
        execution.validate_arguments(t, {"count": 2})
        t.fn.assert_not_called()

    def test_readonly_intent_resolution_preserves_document_requests(self):
        self.assertEqual(execution.normalize_read_call("engineer_status", {}, "Is Codex working?")[0], "task_status")
        self.assertEqual(execution.normalize_read_call("engineer_status", {}, "Is Codex installed?")[0], "engineer_status")
        self.assertEqual(execution.normalize_read_call("search_documents", {}, "Look up my saved meeting preferences")[0],
                         "recall")
        self.assertEqual(execution.normalize_read_call("search_documents", {}, "Find saved preferences in documents")[0],
                         "search_documents")

    def test_plans_are_bounded_and_require_verification(self):
        step = {"action": "calculate total", "verification": "calculator returns a numeric total"}
        self.assertEqual(execution.validate_plan({"steps": [step]}), [step])
        for invalid in ({"steps": []}, {"steps": [step] * 7}, {"steps": [{"action": "do it"}]}):
            with self.assertRaises(ValueError):
                execution.validate_plan(invalid)

    def test_receipt_summary_does_not_confuse_acceptance_and_completion(self):
        result = execution.receipt_summary([{"name": "develop_orion", "ok": True,
                                            "state": "accepted", "id": "12345678"}])
        self.assertIn("accepted", result)
        self.assertNotIn("No action was started", result)

    def test_budget_limits_calls_within_one_model_response(self):
        b = self.bare_brain("Check the available information")
        b._run_tool = Mock(return_value="Verified")
        with patch.object(brain, "MAX_STEPS", 2), patch.object(brain.llm, "chat", side_effect=[
                iter([chunk(calls=[call(), call(), call()])]), iter([chunk("The remaining check is unfinished.")])]), \
                patch.object(brain, "system_prompt", return_value=""), \
                patch.object(brain, "running_jobs", return_value=""), \
                patch.object(brain.tts, "speak"), patch.object(brain.hub, "emit"):
            b._turn()
        self.assertEqual(b._run_tool.call_count, 2)
        self.assertTrue(any("budget exhausted" in m.get("content", "") for m in b.messages))

    def test_memory_correction_preserves_history_and_forget_removes_it(self):
        _, first = memory.add("Alex prefers blue interface themes", source="told")
        with patch.object(memory, "_replaces", return_value=True):
            status, row = memory.add("Alex prefers green interface themes", source="told")
        self.assertEqual(status, "updated")
        self.assertEqual(first["id"], row["id"])
        with store.conn() as c:
            self.assertIn("blue", c.execute("SELECT text FROM memory_history").fetchone()[0])
        self.assertIn("green", memory.search("interface")[0]["text"])
        memory.delete(row["id"])
        with store.conn() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM memory_history").fetchone()[0], 0)

    def test_failed_comparison_does_not_destroy_memory(self):
        memory.add("Petar wants a new company website", source="told")
        with patch.object(memory.llm, "chat", side_effect=RuntimeError("offline")):
            status, _ = memory.add("Maria wants a new company website", source="told")
        self.assertEqual(status, "added")
        self.assertEqual(memory.count(), 2)

    def test_expired_memory_and_secrets_are_not_retrieved(self):
        memory.add("Alex has a temporary meeting on Friday", expires_at="2001-01-01 00:00")
        self.assertEqual(memory.search("meeting"), [])
        self.assertEqual(memory.add("My password is example-test-only")[0], "refused")

    def test_old_database_migrates_without_changing_facts(self):
        with store.conn() as c:
            c.executescript(memory.SCHEMA)
            c.execute("INSERT INTO memories(text,created_at,updated_at) VALUES ('Original fact','2026','2026')")
        memory.init()
        memory.init()
        self.assertEqual(memory.all_memories()[0]["text"], "Original fact")
        self.assertEqual(memory.all_memories()[0]["verification"], "unverified")

    def test_checkpoint_preserves_brief_revisions_and_provider(self):
        job = NS(request="Build reliability tests", project="orion", cwd="C:/orion",
                 choice=selection.Choice("codex", "gpt-6-astra"), revisions=["Keep existing changes"], attempt=2)
        task = NS(id="123abc45", name="develop_orion", job=job, status="paused", stage="testing")
        jobstore.save(task)
        with patch("orion.tools.TASKS", {}):
            recovered = jobstore.recovery(task.id)
        self.assertEqual(recovered["choice"], "codex")
        self.assertIn("Keep existing changes", recovered["args"]["request"])
        self.assertIn("new transaction", recovered["args"]["request"])

    def test_arithmetic_rejects_code_and_extreme_exponents(self):
        self.assertEqual(calculate(Ctx("test"), "(125 * 1.2) - 20")["result"], 130)
        for expression in ("__import__('os').system('echo bad')", "2 ** 99999", "True + 1", "1 / 0"):
            with self.assertRaises(Exception):
                calculate(Ctx("test"), expression)

    def test_document_search_cites_line_and_skips_hidden_files(self):
        root = Path(self.tmp.name)
        (root / "notes.md").write_text("Heading\nLaunch budget is 100\n", encoding="utf-8")
        (root / ".private.md").write_text("Launch secret", encoding="utf-8")
        with patch.object(config, "get", return_value={"demo": str(root)}):
            result = search_documents(Ctx("test"), "launch", "demo")
        self.assertEqual(len(result["matches"]), 1)
        self.assertEqual(result["matches"][0]["line"], 2)


def run_checks():
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(ReliabilityTests).run(result)
    if not result.wasSuccessful():
        raise AssertionError("\n".join(detail for _, detail in result.failures + result.errors))
    return f"{result.testsRun} reliability checks passed"


if __name__ == "__main__":
    print(run_checks())
