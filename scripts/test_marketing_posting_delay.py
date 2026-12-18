import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from urllib.parse import unquote

from orion.marketing import runner
from orion.marketing.dashboard import app as dashboard


class PostingDelayTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 19, 12, 59, 45, tzinfo=timezone.utc)
        self.cfg = {"runner": {"max_posts_per_day_per_channel": 3,
                               "min_minutes_between_posts": 30}}

    def delay(self, timestamps, now=None):
        with patch.object(runner, "settings", return_value=self.cfg), patch.object(
            runner.db, "posted_since", return_value=[{"posted_at": t.isoformat()} for t in timestamps]
        ):
            return runner.posting_delay("facebook_page", now or self.now)

    def test_reported_cooldown(self):
        posted = self.now.replace(minute=50, second=24)
        until, reason = self.delay([posted])
        self.assertEqual(until, posted + timedelta(minutes=30))
        self.assertIn("30-minute", reason)
        self.assertEqual(self.delay([posted], until), (None, ""))

    def test_daily_limit_and_lowered_limit(self):
        times = [self.now - timedelta(hours=h) for h in (10, 5, 1)]
        self.assertEqual(self.delay(times)[0], times[0] + timedelta(hours=24, seconds=1))
        self.cfg["runner"]["max_posts_per_day_per_channel"] = 2
        self.assertEqual(self.delay(times)[0], times[1] + timedelta(hours=24, seconds=1))

    def test_no_previous_posts(self):
        self.assertEqual(self.delay([]), (None, ""))

    def test_runner_does_not_launch_while_waiting(self):
        post = {"id": 28, "approved_at": "yes", "brand": "siteaudit", "channel": "facebook_page"}
        with patch.object(runner.db, "due_posts", return_value=[post]), patch.object(
            runner, "load_brand"
        ), patch.object(runner, "posting_delay", return_value=(self.now, "Cooldown")), patch.object(
            runner.db, "events", return_value=[]
        ), patch.object(runner.db, "log") as log, patch.object(runner.db, "claim_post") as claim:
            runner.tick()
            claim.assert_not_called()
            self.assertIn("Cooldown", log.call_args.args[2])

    def test_post_now_reports_wait(self):
        post = {"id": 28, "status": "approved", "approved_at": "yes", "brand": "siteaudit",
                "channel": "facebook_page", "window_end": None}
        with patch.object(dashboard, "get_post_or_404", return_value=post), patch.dict(
            dashboard.STATE, runner_enabled=True
        ), patch.object(dashboard.db, "update_post"), patch.object(dashboard.db, "log"), patch.object(
            dashboard.runner.WAKE, "set"
        ), patch.object(dashboard, "load_brand"), patch.object(
            dashboard, "posting_wait_message", return_value="Waiting for the 30-minute gap between posts."
        ):
            response = dashboard.post_now(28)
            self.assertIn("Waiting for the 30-minute gap", unquote(response.headers["location"]))
            self.assertNotIn("Chrome will open shortly", unquote(response.headers["location"]))


if __name__ == "__main__":
    unittest.main()
