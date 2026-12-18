"""Cancellation regressions using temporary repositories and owned dummy workers only."""
import asyncio
import contextlib
import io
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

from orion import brain, config, control, engineers, llm
from orion.tools import Ctx, TASKS, TOOLS, Tool, cancel_tasks, task_begin, task_end
from orion.tools import claude_code as cc, selfcare
from orion.tools.tasks import stop_target


class CancellationTests(unittest.TestCase):
    def setUp(self):
        self.emit = patch("orion.hub.hub.emit").start()
        patch("orion.hub.hub.feed_line").start()
        self.addCleanup(patch.stopall)
        TASKS.clear()
        self.addCleanup(TASKS.clear)

    def ctx(self, name="develop_orion", engineer="claude"):
        task = task_begin("1234abcd", Tool(name, "test", lambda: None, background=True), "test")
        task.engineer = engineer
        return Ctx(task.id)

    def test_stop_language_and_media_are_distinct(self):
        for text, expected in [("Stop", "all"), ("Orion, stop coding because you chose the wrong model", "coding"),
                               ("Please cancel Codex", "codex"), ("stop the local model", "local"),
                               ("cancel task 1234abcd", "1234abcd"), ("stop talking", "response")]:
            self.assertEqual(stop_target(text), expected, text)
        for text in ("stop music", "don't stop coding", "explain how to stop coding", "stop listening"):
            self.assertIsNone(stop_target(text))

    def test_targeting_and_cleanup_state(self):
        ctx = self.ctx(engineer="codex")
        other = task_begin("87654321", Tool("find_clients", "test", lambda: None, background=True), "dentists")
        self.assertIn("requested", cancel_tasks("codex"))
        self.assertTrue(ctx.token.event.is_set())
        self.assertEqual(ctx.task.status, "cancelling")
        self.assertIsNone(ctx.task.finished)
        self.assertFalse(other.token.event.is_set())
        task_end(ctx.node_id, False, "restored", cancelled=True)
        self.assertEqual(ctx.task.status, "cancelled")

    def test_cancelled_token_never_starts_process(self):
        token = control.Token()
        token.cancel()
        with patch.object(control.subprocess, "Popen") as spawn, control.use(token):
            with self.assertRaises(control.Cancelled):
                control.run([sys.executable, "-c", "pass"])
        spawn.assert_not_called()

    def test_silent_process_and_grandchild_are_reaped(self):
        token = control.Token()
        child = "import time; time.sleep(60)"
        parent = ("import subprocess,sys,time; "
                  f"p=subprocess.Popen([sys.executable,'-c',{child!r}]); "
                  "print(p.pid,flush=True); time.sleep(60)")
        with control.use(token), self.assertRaises(control.Cancelled):
            with control.process([sys.executable, "-u", "-c", parent], stdout=subprocess.PIPE,
                                 text=True, timeout=10) as proc:
                grandchild = int(proc.stdout.readline())
                self.assertTrue(psutil.pid_exists(grandchild))
                token.cancel()
                proc.stdout.read()  # no output is needed to notice the cancellation
        self.assertIsNotNone(proc.poll())
        self.assertFalse(psutil.pid_exists(grandchild))

    def test_timeout_reaps_worker(self):
        with self.assertRaises(TimeoutError):
            control.run([sys.executable, "-c", "import time; time.sleep(60)"], timeout=0.2, capture_output=True)

    def test_process_normal_output(self):
        result = control.run([sys.executable, "-c", "print('finished')"], timeout=5, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout.strip(), "finished")

    def test_each_provider_stops_without_fallback(self):
        real_process = control.process
        for provider in ("claude", "codex", "local"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as folder:
                ctx = self.ctx(engineer=provider)
                visited = []

                @contextlib.contextmanager
                def dummy(args, **kwargs):
                    visited.append(args)
                    # Keep the adapter's real stdin/stdout handling, substitute only the executable.
                    with real_process([sys.executable, "-u", "-c", "import time; time.sleep(60)"],
                                      **kwargs) as proc:
                        ctx.token.cancel()
                        yield proc

                with patch.dict(config.CFG["engineers"], {"local_backend": "opencode"}), \
                        control.use(ctx.token), patch.object(control, "process", dummy), \
                        patch.object(cc, "cli_path", return_value=sys.executable), \
                        patch.object(engineers, "codex_path", return_value=sys.executable), \
                        patch.object(engineers, "opencode_path", return_value=sys.executable), \
                        patch.object(engineers, "cooldown", return_value=None), \
                        patch.object(engineers, "model", return_value=""), \
                        patch.object(config, "DATA", Path(folder)), \
                        patch.object(cc.store, "kv_get", return_value=None), patch.object(cc.store, "kv_set"):
                    with self.assertRaises(control.Cancelled):
                        engineers.run(ctx, "dummy task", folder, prefer=provider)
                self.assertEqual(len(visited), 1)

    def test_cancel_at_limit_never_switches(self):
        ctx = self.ctx()
        def limited(*args):
            ctx.token.cancel()
            raise engineers.Limit("limit", engineers.reset_time(""))
        next_runner = Mock()
        with control.use(ctx.token), patch.object(engineers, "RUNNERS", {"claude": limited, "codex": next_runner}), \
                patch.object(engineers, "order", return_value=["claude", "codex"]), \
                patch.object(engineers, "cooldown", return_value=None):
            with self.assertRaises(control.Cancelled):
                engineers.run(ctx, "task", ".", prefer="claude")
        next_runner.assert_not_called()

    def test_development_rollback_preserves_preexisting_work_and_data(self):
        for phase in ("coding", "testing", "restart"):
            for provider in ("claude", "codex", "local"):
                with self.subTest(phase=phase, provider=provider), tempfile.TemporaryDirectory() as folder:
                    root = Path(folder).resolve()
                    (root / "source.py").write_text("pre-existing user work")
                    (root / ".gitignore").write_text("data/\n.env\n")
                    (root / "data").mkdir()
                    (root / "data" / "keep").write_text("keep")
                    ctx = self.ctx(engineer=provider)
                    values = {"dev:undo": "previous-undo", "dev:last": "previous-result", selfcare.FLAG: ""}
                    before_values = dict(values)
                    def edit(*args, **kwargs):
                        (Path(args[2]) / "source.py").write_text("unfinished change")
                        (Path(args[2]) / "new.py").write_text("unfinished new file")
                        if phase == "coding":
                            ctx.token.cancel()
                            ctx.check()
                        return "edited", ["source.py"], provider
                    def tests(*args, **kwargs):
                        if phase == "testing":
                            ctx.token.cancel()
                            ctx.check()
                        return {"ok": True, "passed": 1}
                    def countdown(*args, **kwargs):
                        ctx.token.cancel()
                        ctx.check()
                    with patch.object(config, "ROOT", root), control.use(ctx.token), \
                            patch.object(cc.store, "kv_get", side_effect=values.get), \
                            patch.object(cc.store, "kv_set", side_effect=lambda k, v: values.__setitem__(k, v)), \
                            patch.object(cc, "_show"), patch.object(engineers, "run", side_effect=edit), \
                            patch.object(cc, "selftest", side_effect=tests), \
                            patch.object(selfcare, "restart", side_effect=countdown), \
                            patch.object(engineers, "heads_up", return_value=""):
                        with self.assertRaisesRegex(control.Cancelled, "rolled back"):
                            cc.develop_orion(ctx, "test", engineer=provider)
                    self.assertEqual((root / "source.py").read_text(), "pre-existing user work")
                    self.assertFalse((root / "new.py").exists())
                    self.assertEqual((root / "data" / "keep").read_text(), "keep")
                    self.assertEqual(values, before_values)
                    self.assertFalse(cc._dev_lock.locked())

    def test_unconfirmed_process_exit_prevents_rollback(self):
        ctx = self.ctx()
        with control.use(ctx.token), patch.object(cc, "snapshot", return_value="before"), \
                patch.object(cc.store, "kv_get", return_value=None), patch.object(cc.store, "kv_set"), \
                patch.object(engineers, "run", side_effect=control.ProcessCleanupError("still alive")), \
                patch.object(cc, "rollback") as rollback, patch.object(cc.isolation, "Checkout"):
            with self.assertRaises(control.ProcessCleanupError):
                cc.develop_orion(ctx, "test", engineer="claude")
        rollback.assert_not_called()

    def test_restart_countdown_cancels_without_launch(self):
        ctx = self.ctx()
        timer = threading.Timer(0.1, ctx.token.cancel)
        with control.use(ctx.token), patch.object(selfcare.subprocess, "Popen") as spawn, \
                patch.object(selfcare.store, "kv_set"):
            timer.start()
            try:
                with self.assertRaises(control.Cancelled):
                    selfcare.restart(delay=5, ctx=ctx)
            finally:
                timer.join()
        spawn.assert_not_called()

    def test_atomic_restart_handoff(self):
        token = control.Token()
        action = Mock()
        token.commit(action)
        self.assertFalse(token.cancel())
        token.check()
        action.assert_called_once()

    def test_model_cancel_before_first_token_closes_connection(self):
        token = control.Token()
        entered = threading.Event()
        closed = threading.Event()
        class API:
            def __init__(self, **kwargs):
                self._client = self
            async def chat(self, **kwargs):
                entered.set()
                await asyncio.sleep(60)
            async def aclose(self):
                closed.set()
        def cancel():
            entered.wait(5)
            token.cancel()
        canceller = threading.Thread(target=cancel)
        with control.use(token), patch.object(llm.ollama, "AsyncClient", API):
            canceller.start()
            with self.assertRaises(control.Cancelled):
                next(llm.chat(model="test", stream=True, messages=[]))
            canceller.join(timeout=5)
        self.assertTrue(closed.is_set())

    def test_direct_stop_bypasses_queue_and_invalidates_pending_prompts(self):
        b = brain.Brain.__new__(brain.Brain)
        b.q = queue.Queue()
        b.cancel = threading.Event()
        b._control_lock = threading.RLock()
        b._generation = 0
        b.say = Mock()
        with patch.object(brain.store, "add_chat"), patch.object(brain.tts, "cancel"):
            b.ask("code something")
            b.ask("stop coding because it is the wrong model")
        self.assertTrue(b.cancel.is_set())
        self.assertNotEqual(b.q.get()[3], b._generation)
        self.assertEqual(b.q.get()[0], "cancel_note")
        self.assertTrue(b.q.empty())
        b.say.assert_called_once()

    def test_foreground_tool_cancels_without_waiting_for_model(self):
        b = brain.Brain.__new__(brain.Brain)
        b.cancel = threading.Event()
        b._control_lock = threading.RLock()
        entered = threading.Event()
        def tool(ctx):
            entered.set()
            control.sleep(60)
            self.fail("Tool continued after stop")
        with patch.dict(TOOLS, {"dummy": Tool("dummy", "test", tool)}):
            thread = threading.Thread(target=lambda: b._run_tool("dummy", {}))
            thread.start()
            self.assertTrue(entered.wait(5))
            cancel_tasks("all")
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(next(iter(TASKS.values())).status, "cancelled")

    def test_response_interrupt_leaves_background_worker_running(self):
        ctx = self.ctx(engineer="codex")
        b = brain.Brain.__new__(brain.Brain)
        b.q = queue.Queue()
        b.cancel = threading.Event()
        b._control_lock = threading.RLock()
        b._generation = 0
        with patch.object(brain.tts, "cancel"):
            b.stop("response")
        self.assertTrue(b.cancel.is_set())
        self.assertFalse(ctx.token.event.is_set())

    def test_browser_checks_before_next_operation(self):
        from orion.browser import _Page
        token = control.Token()
        page = Mock()
        page.goto.side_effect = lambda *a: token.cancel()
        with control.use(token), self.assertRaises(control.Cancelled):
            proxy = _Page(page)
            proxy.goto("https://example.invalid")
            proxy.screenshot()
        page.screenshot.assert_not_called()


def run_checks():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CancellationTests)
    output = io.StringIO()
    result = unittest.TextTestRunner(stream=output, verbosity=2).run(suite)
    if not result.wasSuccessful():
        raise AssertionError(output.getvalue())
    return f"{result.testsRun} cancellation checks passed (including all three providers and rollback phases)"


if __name__ == "__main__":
    print(run_checks())
