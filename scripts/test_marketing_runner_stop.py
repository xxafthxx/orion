import threading
import unittest
from unittest.mock import patch

from orion.marketing import runner
from orion.marketing.dashboard import app as dashboard


class RunnerStopTests(unittest.TestCase):
    def setUp(self):
        self.stop_patch = patch.object(runner, "_STOP", threading.Event())
        self.wake_patch = patch.object(runner, "WAKE", threading.Event())
        self.thread_patch = patch.object(runner, "_THREAD", None)
        for p in (self.stop_patch, self.wake_patch, self.thread_patch):
            p.start()
            self.addCleanup(p.stop)

    def test_stop_wakes_idle_runner_and_is_repeatable(self):
        checked = threading.Event()
        with patch.object(runner, "recover_interrupted"), patch.object(
            runner, "tick", side_effect=checked.set
        ) as tick:
            thread = runner.start_thread()
            try:
                self.assertTrue(checked.wait(2))
                runner.stop()
                runner.stop()
                thread.join(2)
                self.assertFalse(thread.is_alive())
                self.assertEqual(tick.call_count, 1)
            finally:
                runner.stop()
                thread.join(2)

    def test_stop_during_publish_allows_completion_without_next_tick(self):
        entered, finish = threading.Event(), threading.Event()

        def work():
            entered.set()
            finish.wait(3)

        with patch.object(runner, "recover_interrupted"), patch.object(runner, "tick", side_effect=work) as tick:
            thread = runner.start_thread()
            try:
                self.assertTrue(entered.wait(2))
                runner.stop()
                self.assertTrue(runner.is_stopping())
                finish.set()
                thread.join(2)
                self.assertFalse(thread.is_alive())
                self.assertFalse(runner.is_stopping())
                self.assertEqual(tick.call_count, 1)
            finally:
                finish.set()
                runner.stop()
                thread.join(2)

    def test_stopped_tick_does_not_claim_a_post(self):
        runner.stop()
        with patch.object(runner.db, "due_posts", return_value=[{"id": 1}]), patch.object(
            runner.db, "claim_post"
        ) as claim:
            runner.tick()
            claim.assert_not_called()

    def test_dashboard_stop_disables_runner(self):
        with patch.dict(dashboard.STATE, runner_enabled=True):
            response = dashboard.stop_runner()
            self.assertEqual(response.status_code, 303)
            self.assertFalse(dashboard.STATE["runner_enabled"])
            self.assertTrue(runner._STOP.is_set())
            self.assertTrue(runner.WAKE.is_set())


if __name__ == "__main__":
    unittest.main()
