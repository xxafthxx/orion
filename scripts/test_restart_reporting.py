"""Restart reporting regressions; no real service is launched or stopped."""
import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from orion import changes, control, store
from orion.tools import Ctx, selfcare


class RestartReportingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        db = patch.object(store, "DB_PATH", Path(self.tmp.name) / "test.db")
        db.start()
        self.addCleanup(db.stop)
        store.init()

    def test_task_report_keeps_every_change_and_file_without_old_history(self):
        root = Path(self.tmp.name)
        original = "# Journal\nOld unrelated change\n"
        added = "\n## This task\n" + "\n".join(f"- Change {i}" for i in range(90))
        (root / "CHANGES.md").write_text(original + added, encoding="utf-8")
        with patch.object(control, "run", return_value=SimpleNamespace(returncode=0, stdout=original)):
            report = changes.task_report(root, "abc123", [f"file{i}.py" for i in range(80)])
        self.assertNotIn("Old unrelated", report)
        self.assertIn("Change 89", report)
        self.assertIn("file79.py", report)

    def test_missing_journal_delta_does_not_reuse_old_history(self):
        root = Path(self.tmp.name)
        (root / "CHANGES.md").write_text("rewritten old history", encoding="utf-8")
        with patch.object(control, "run", return_value=SimpleNamespace(returncode=0, stdout="old")):
            report = changes.task_report(root, "abc123", ["changed.py"])
        self.assertNotIn("rewritten", report)
        self.assertIn("changed.py", report)

    def test_report_precedes_countdown_and_launch(self):
        events = []
        ctx = Mock(token=None)
        with patch.object(selfcare.config, "TEST", False), \
             patch.object(selfcare, "_present_report", side_effect=lambda *a: events.append("report")), \
             patch.object(control, "sleep", side_effect=lambda *a: events.append("countdown")), \
             patch.object(selfcare.threading, "Thread") as worker:
            worker.return_value.start.side_effect = lambda: events.append("launch")
            selfcare.restart(ctx=ctx, report="A complete report")
        self.assertEqual(events, ["report", "countdown", "launch"])
        self.assertTrue(store.kv_get(selfcare.FLAG))

    def test_cancel_before_report_prevents_launch_and_confirmation(self):
        store.kv_set(selfcare.FLAG, "1")
        with patch.object(selfcare.config, "TEST", False), \
             patch.object(selfcare, "_present_report", side_effect=control.Cancelled("stopped")), \
             patch.object(selfcare.threading, "Thread") as worker:
            with self.assertRaises(control.Cancelled):
                selfcare.restart(ctx=Mock())
        worker.assert_not_called()
        self.assertFalse(store.kv_get(selfcare.FLAG))

    def test_private_assistant_restart_is_safe(self):
        with patch.object(selfcare.config, "TEST", True), \
             patch.object(selfcare, "preflight", return_value=None), \
             patch.object(selfcare.threading, "Thread") as worker:
            text = selfcare.restart_orion(Ctx("test"))
            selfcare.restart()
        self.assertIn("No service was restarted", text)
        worker.assert_not_called()

    def test_report_is_sent_in_full_before_speech(self):
        loop = asyncio.new_event_loop()
        runner = threading.Thread(target=loop.run_forever)
        runner.start()
        events = []
        async def send(msg):
            events.append(msg)
        try:
            with patch.object(selfcare.hub, "loop", loop), \
                 patch.object(selfcare.hub, "clients", {object()}), \
                 patch.object(selfcare.hub, "_send", side_effect=send), \
                 patch("orion.voice.tts.speak", side_effect=lambda *a: events.append("speech")):
                selfcare._present_report("- First change\n- Last change", Ctx("test"))
            replies = [e for e in events if isinstance(e, dict) and e.get("type") == "reply"]
            self.assertIn("Last change", replies[0]["text"])
            self.assertLess(events.index(replies[0]), events.index("speech"))
        finally:
            loop.call_soon_threadsafe(loop.stop)
            runner.join()
            loop.close()

    def test_startup_confirms_after_dashboard_connects(self):
        store.kv_set(selfcare.FLAG, "The update is loaded.")
        clients = set()
        def connect(_):
            self.assertTrue(store.kv_get(selfcare.FLAG))
            clients.add("dashboard")
        with patch.object(selfcare.hub, "clients", clients), \
             patch.object(selfcare.time, "sleep", side_effect=connect), \
             patch.object(selfcare.threading, "Thread") as worker, patch("orion.brain.get") as brain:
            selfcare.announce_if_restarted()
            self.assertTrue(store.kv_get(selfcare.FLAG))
            worker.call_args.kwargs["target"]()
        self.assertIn("Okay, restart complete", brain.return_value.say.call_args.args[0])
        self.assertFalse(store.kv_get(selfcare.FLAG))

    def test_external_restart_also_confirms(self):
        store.kv_set(selfcare.ALIVE, str(time.time() - 120))       # it was running two minutes ago
        with patch.object(selfcare.hub, "clients", {object()}), \
             patch.object(selfcare.time, "sleep"), patch.object(selfcare.threading, "Thread") as worker, \
             patch("orion.brain.get") as brain:
            selfcare.announce_if_restarted()
            worker.call_args.kwargs["target"]()
        self.assertIn("Okay, restart complete", brain.return_value.say.call_args.args[0])

    def test_model_cannot_turn_private_restart_into_completion_claim(self):
        from orion import brain
        from scripts.test_brain import chunk, call
        b = brain.Brain.__new__(brain.Brain)
        b.messages = [{"role": "user", "content": "Restart yourself."}]
        b.cancel = threading.Event()
        b.recalled = ""
        b.turn_replies = []
        result = "Private test: restart checks passed. No service was restarted."
        def execute(*args):
            b._turn_receipts.append({"name":"restart_orion", "ok":True, "state":"completed", "verbatim":result})
            return result
        b._run_tool = Mock(side_effect=execute)
        with patch.object(brain.llm, "chat", side_effect=[
                iter([chunk(calls=[call("restart_orion")])]), iter([chunk("I have restarted.")])]), \
                patch.object(brain.tts, "speak") as speech, patch.object(brain.hub, "emit"), \
                patch.object(brain, "schemas", return_value=[]), patch.object(brain, "running_jobs", return_value=""), \
                patch.object(brain, "system_prompt", return_value=""):
            b._turn()
        self.assertEqual(b.turn_replies[-1], result)
        self.assertIn("No service was restarted", speech.call_args.args[0])


def run_checks():
    import io
    result = unittest.TextTestRunner(stream=io.StringIO()).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(RestartReportingTests))
    if not result.wasSuccessful():
        raise AssertionError(str(result.failures + result.errors))
    return f"{result.testsRun} restart reporting checks passed"


if __name__ == "__main__":
    unittest.main()
