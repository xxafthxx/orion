"""Coding steering/selection regressions; no paid agents or production edits."""
import io
import contextlib
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import psutil

from orion import brain, coding, config, control, engineers, selection
from orion.tools import Ctx, TASKS, TOOLS, Tool, task_begin
from orion.tools import claude_code as cc
from orion.tools.tasks import describe, task_status


def wait_for(condition, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return
        time.sleep(0.02)
    raise AssertionError("Timed out waiting for task state")


class SteeringTests(unittest.TestCase):
    def setUp(self):
        for name in ("emit", "feed_line"):
            p = patch("orion.hub.hub." + name)
            p.start()
            self.addCleanup(p.stop)
        TASKS.clear()
        self.addCleanup(TASKS.clear)

    def job(self, folder=".", project="website", provider="codex", model="", node="abcdef12"):
        task_begin(node, Tool("develop_orion", "test", lambda: None, background=True), "test")
        return coding.CodingJob(Ctx(node), "Build a blue site. Keep the budget under 100.", project,
                                folder, provider, model)

    def brain(self):
        b = brain.Brain.__new__(brain.Brain)
        b.cancel = threading.Event()
        b._control_lock = threading.RLock()
        b._generation = 0
        b._pending_choice = b._pending_control = b._dispatch_choice = None
        b.q = queue.Queue()
        b.last_user = ""
        b.say = Mock()
        return b

    def test_choices_and_exact_models(self):
        for text, provider, model in [("use Codex gpt-6-astra", "codex", "gpt-6-astra"),
                                       ("use Claude Opus", "claude", "opus"),
                                       ("use claude-sonnet-4-6", "claude", "claude-sonnet-4-6"),
                                       ("use the local model gemma4:12b", "local", "gemma4:12b"),
                                       ("use local", "local", ""),
                                       ("don't use Claude; use Codex", "codex", ""),
                                       ("auto", "auto", "")]:
            self.assertEqual(selection.explicit(text), selection.Choice(provider, model))
        self.assertIsNone(selection.explicit("build it in local development"))
        for text in ("use Claude or Codex", "use Opus or Sonnet"):
            with self.assertRaises(selection.ChoiceRequired):
                selection.explicit(text)
        for provider, model in (("mystery", ""), ("", ""), ("claude", "gpt-6-astra"), ("auto", "opus")):
            with self.assertRaises(selection.ChoiceRequired):
                selection.validate(provider, model)

    def test_explicit_choice_has_no_fallback(self):
        self.assertEqual(engineers.order("develop", "codex"), ["codex"])
        self.assertEqual(engineers.order("task", "claude"), ["claude"])
        job = self.job()
        fallback = Mock()
        with patch.object(engineers, "RUNNERS", {"codex": Mock(side_effect=engineers.Unavailable("not signed in")),
                                                 "claude": fallback}), \
                patch.object(engineers, "cooldown", return_value=None), \
                patch.object(engineers, "model", return_value=""):
            with self.assertRaises(selection.ChoiceRequired):
                engineers.run(job.ctx, "task", ".", prefer="codex")
        fallback.assert_not_called()

    def test_explicit_auto_can_fall_back(self):
        job = self.job(provider="auto")
        next_runner = Mock(return_value=("done", [],))
        with patch.object(engineers, "RUNNERS", {"claude": Mock(side_effect=engineers.Unavailable("missing")),
                                                 "codex": next_runner}), \
                patch.object(engineers, "cooldown", return_value=None), \
                patch.object(engineers, "model", return_value=""), patch.object(engineers, "codex_usage"):
            self.assertEqual(engineers.run(job.ctx, "task", ".", prefer="auto")[0], "done")
        next_runner.assert_called_once()

    def test_unknown_provider_never_starts_worker(self):
        with patch.object(engineers, "RUNNERS", {"claude": Mock()}) as runners:
            with self.assertRaises(selection.ChoiceRequired):
                engineers.run(Ctx("none"), "task", ".", prefer="mystery")
            runners["claude"].assert_not_called()

    def test_task_identity_requires_unique_match(self):
        first = self.job(project="marketing", node="11111111")
        second = self.job(project="site audit", node="22222222")
        self.assertIs(coding.identify("marketing"), first)
        self.assertIs(coding.identify("task 22222222"), second)
        for target in ("", "codex", "unrelated project"):
            with self.assertRaises(selection.ChoiceRequired):
                coding.identify(target)
        self.assertFalse(first.token.event.is_set())
        self.assertFalse(second.token.event.is_set())

    def test_pause_kills_worker_retains_edits_and_revision_restarts(self):
        with tempfile.TemporaryDirectory() as folder:
            job = self.job(folder)
            pidfile = Path(folder) / "worker.pid"
            output, failures = [], []
            def action(job):
                if job.attempt == 1:
                    Path(folder, "partial.txt").write_text("keep this edit")
                    code = f"import os,time; from pathlib import Path; Path({str(pidfile)!r}).write_text(str(os.getpid())); time.sleep(60)"
                    control.run([sys.executable, "-c", code], timeout=10)
                output.append(job.brief())
                return "done"
            def run():
                try:
                    job.run(action)
                except BaseException as e:
                    failures.append(e)
            thread = threading.Thread(target=run)
            thread.start()
            try:
                wait_for(pidfile.exists)
                pid = int(pidfile.read_text())
                job.change("pause")
                wait_for(lambda: job.ctx.task.status == "paused")
                self.assertFalse(psutil.pid_exists(pid))
                self.assertEqual(Path(folder, "partial.txt").read_text(), "keep this edit")
                self.assertEqual(job.attempt, 1)
                job.change("revise", "Make it green instead; keep the budget.", "claude", "sonnet")
                thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertFalse(failures, failures)
                self.assertIn("blue site", output[0])
                self.assertIn("green instead", output[0])
                self.assertIn("under 100", output[0])
                self.assertEqual(job.choice, selection.Choice("claude", "sonnet"))
            finally:
                job.token.cancel()
                thread.join(5)

    def test_cancel_while_paused_ends_without_new_attempt(self):
        job = self.job()
        job.change("pause")
        errors = []
        def run():
            try:
                job.run(lambda _: self.fail("paused job executed"))
            except control.Cancelled as e:
                errors.append(e)
        thread = threading.Thread(target=run)
        thread.start()
        try:
            wait_for(lambda: job.ctx.task.status == "paused")
            job.token.cancel()
            thread.join(5)
            self.assertEqual(len(errors), 1)
            self.assertEqual(job.attempt, 0)
        finally:
            job.token.cancel()
            thread.join(5)

    def test_revised_self_development_cancels_back_to_original_snapshot(self):
        for provider in ("claude", "codex", "local"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                Path(root, "code.txt").write_text("pre-existing work")
                ctx = self.job(folder, "orion", provider).ctx
                errors, briefs = [], []
                values = {}
                def runner(ctx, brief, *a, **k):
                    briefs.append(brief)
                    Path(a[0], "code.txt").write_text("partial revision")
                    if len(briefs) == 1:
                        ctx.task.job.change("pause")
                    else:
                        ctx.token.cancel()
                    ctx.check()
                def run():
                    try:
                        with control.use(ctx.token):
                            cc.develop_orion(ctx, "Original task, keep constraints", engineer=provider)
                    except control.Cancelled as e:
                        errors.append(str(e))
                with patch.object(config, "ROOT", root), patch.object(engineers, "run", side_effect=runner), \
                        patch.object(cc.store, "kv_get", side_effect=values.get), \
                        patch.object(cc.store, "kv_set", side_effect=lambda k,v: values.__setitem__(k,v)):
                    thread = threading.Thread(target=run)
                    thread.start()
                    try:
                        wait_for(lambda: ctx.task.status == "paused")
                        ctx.task.job.change("revise", "Keep the original requirements but fix the color")
                        thread.join(10)
                        self.assertFalse(thread.is_alive())
                    finally:
                        ctx.token.cancel()
                        thread.join(10)
                self.assertIn("rolled back", errors[0])
                self.assertEqual(Path(root,"code.txt").read_text(), "pre-existing work")
                self.assertIn("fix the color", briefs[-1])
                self.assertIn("Original task", briefs[-1])

    def test_project_lock_prevents_two_writers(self):
        first = self.job(project="same", node="11111111")
        second = self.job(project="same", node="22222222")
        def action(_):
            with self.assertRaisesRegex(RuntimeError, "Another coding job"):
                second.run(lambda _: "should not run")
            return "done"
        self.assertEqual(first.run(action), "done")

    def test_per_task_model_does_not_mutate_other_jobs(self):
        first = self.job(provider="claude", model="opus", node="11111111")
        second = self.job(provider="claude", model="haiku", node="22222222")
        self.assertEqual(engineers.selected_model(first.ctx, "claude"), "opus")
        self.assertEqual(engineers.selected_model(second.ctx, "claude"), "haiku")
        first.change("revise", "correct this", "codex", "gpt-6-astra")
        self.assertEqual(engineers.selected_model(first.ctx, "codex"), "gpt-6-astra")
        self.assertEqual(engineers.selected_model(second.ctx, "claude"), "haiku")

    def test_progress_is_observed_not_guessed(self):
        job = self.job(model="gpt-6-astra")
        job.ctx.activity("running command: python test_api.py")
        report = describe(job.ctx.task, time.time() + 15)
        for detail in ("website", "gpt-6-astra", "test_api.py", "15 seconds", "Last reported"):
            self.assertIn(detail, report)
        self.assertNotIn("%", report)
        self.assertIn("No task matches", task_status(Ctx("status"), "unrelated"))
        direct = self.brain()._coding_input("How far along are we with the coding process?")
        self.assertIn("test_api.py", direct)
        self.assertIn("website", direct)

    def test_status_questions_do_not_accept_pending_instructions(self):
        job = self.job(project="marketing")
        b = self.brain()
        b._pending_control = ("revise", "", "make it green")
        response = b._coding_input("How far along is the marketing coding process?")
        self.assertIn("marketing", response)
        self.assertFalse(job.token.event.is_set())
        self.assertEqual(job.revisions, [])

    def test_brain_lets_orion_choose_when_nobody_is_named(self):
        """Owner's rule of 24 Nov 2026: no named provider means ORION decides, never the chat model's guess."""
        b = self.brain()
        b.last_user = "Build a website"
        worker = Mock(return_value="started")
        t = Tool("ask_claude_code", "test", worker, params={"task":{}, "engineer":{}, "model":{}})
        with patch.dict(TOOLS, {t.name:t}):
            b._run_tool(t.name, {"task":"website", "engineer":"claude", "model":"opus"})
        self.assertEqual(worker.call_args.kwargs["engineer"], "auto")
        self.assertEqual(worker.call_args.kwargs["model"], "")
        self.assertIsNone(b._selected_choice)

    def test_brain_still_asks_when_the_choice_contradicts_itself(self):
        b = self.brain()
        b.last_user = "Build a website with Claude or Codex"
        worker = Mock()
        t = Tool("ask_claude_code", "test", worker, params={"task":{}, "engineer":{}, "model":{}})
        with patch.dict(TOOLS, {t.name:t}):
            result = b._run_tool(t.name, {"task":"website", "engineer":"claude"})
        self.assertIn("Which single provider", result)
        worker.assert_not_called()
        self.assertIsNone(b._coding_input("How much Codex usage is left?"))
        self.assertIn("Using codex", b._coding_input("Use Codex gpt-6-astra"))
        pending = b.q.get()
        self.assertEqual(pending[0], "coding_dispatch")
        self.assertEqual(pending[1]["original"], "Build a website with Claude or Codex")

    def test_brain_overrides_hallucinated_provider_and_model(self):
        b = self.brain()
        b.last_user = "Use Codex gpt-6-astra to improve ORION"
        worker = Mock(return_value="verified")
        t = Tool("develop_orion", "test", worker, params={"request":{}, "engineer":{}, "model":{}})
        with patch.dict(TOOLS, {t.name:t}):
            self.assertEqual(b._run_tool(t.name, {"request":"improve", "engineer":"claude", "model":"opus"}), "verified")
        self.assertEqual(worker.call_args.kwargs["engineer"], "codex")
        self.assertEqual(worker.call_args.kwargs["model"], "gpt-6-astra")

    def test_ambiguous_correction_pauses_identified_job(self):
        job = self.job()
        b = self.brain()
        result = b._coding_input("Actually use Claude or Codex instead")
        self.assertIn("paused", result)
        self.assertTrue(job.paused)
        result = b._coding_input("Use Codex gpt-6-astra and keep the footer")
        self.assertIn("accepted", result)
        self.assertEqual(job.choice.model, "gpt-6-astra")
        self.assertIn("keep the footer", job.revisions[-1])

    def test_ambiguous_job_reply_retains_the_original_correction(self):
        first = self.job(project="marketing", node="11111111")
        second = self.job(project="site audit", node="22222222")
        b = self.brain()
        self.assertIn("Which coding job", b._coding_input("Actually make it green"))
        self.assertFalse(first.token.event.is_set())
        self.assertFalse(second.token.event.is_set())
        self.assertIn("marketing", b._coding_input("marketing"))
        self.assertIn("Actually make it green", first.revisions[-1])
        self.assertEqual(second.revisions, [])

    def test_replacement_provider_is_not_a_task_selector(self):
        first = self.job(project="marketing", provider="claude", node="11111111")
        second = self.job(project="site audit", provider="codex", node="22222222")
        result = self.brain()._coding_input("Actually use Codex instead")
        self.assertIn("Which coding job", result)
        self.assertFalse(first.token.event.is_set())
        self.assertFalse(second.token.event.is_set())

    def test_named_project_in_a_correction_is_used(self):
        first = self.job(project="marketing", node="11111111")
        second = self.job(project="site audit", node="22222222")
        result = self.brain()._coding_input("Actually make the site audit green")
        self.assertIn("accepted", result)
        self.assertFalse(first.token.event.is_set())
        self.assertTrue(second.token.event.is_set())
        with self.assertRaises(selection.ChoiceRequired):
            coding.identify_message("Actually update the unknown project")

    def test_hard_stop_discards_a_pending_provider_question(self):
        b = self.brain()
        b._pending_choice = {"original":"old request"}
        with patch.object(brain.tts, "cancel"):
            b.stop()
        self.assertIsNone(b._pending_choice)

    def test_resume_of_running_job_does_not_interrupt_it(self):
        job = self.job()
        self.assertIn("already running", job.change("resume"))
        self.assertFalse(job.token.event.is_set())

    def test_pause_and_resume_preserve_the_pinned_model(self):
        job = self.job(model="gpt-6-astra")
        b = self.brain()
        self.assertIn("Pause requested", b._coding_input("pause Codex"))
        self.assertEqual(job.choice.model, "gpt-6-astra")
        b._coding_input("resume Codex")
        self.assertEqual(job.choice.model, "gpt-6-astra")
        job.change("pause")
        b._coding_input("resume with Claude Sonnet")
        self.assertEqual(job.choice, selection.Choice("claude", "sonnet"))
        job.change("revise", "use the default", "claude", "default")
        self.assertEqual(job.choice, selection.Choice("claude", ""))

    def test_provider_cli_receives_the_exact_bound_model(self):
        for provider, model in (("claude", "sonnet"), ("codex", "gpt-6-astra")):
            with self.subTest(provider=provider):
                job = self.job(provider=provider, model=model)
                received = []
                event = ({"type":"result", "result":"done", "is_error":False} if provider == "claude" else
                         {"type":"item.completed", "item":{"type":"agent_message", "text":"done"}})
                @contextlib.contextmanager
                def fake(args, **kwargs):
                    received.extend(args)
                    proc = Mock(stdin=io.StringIO(), stdout=io.StringIO(json.dumps(event)+"\n"), returncode=0)
                    yield proc
                with patch.object(control, "process", fake), patch.object(cc, "cli_path", return_value="claude.exe"), \
                        patch.object(engineers, "codex_path", return_value="codex.exe"), \
                        patch.object(cc.store, "kv_get", return_value=None), patch.object(cc.store, "kv_set"):
                    engineers.RUNNERS[provider](job.ctx, "complete brief", ".", "edit", "test", True)
                flag = "--model" if provider == "claude" else "-m"
                self.assertEqual(received[received.index(flag)+1], model)


def run_checks():
    stream = io.StringIO()
    result = unittest.TextTestRunner(stream=stream, verbosity=2).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(SteeringTests))
    if not result.wasSuccessful():
        raise AssertionError(stream.getvalue())
    return f"{result.testsRun} steering checks passed (provider binding, pause/resume, revision, identity, rollback)"


if __name__ == "__main__":
    print(run_checks())
