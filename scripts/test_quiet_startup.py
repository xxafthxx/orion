"""What ORION says when it starts (13 Dec 2026): "restart complete" only after a real self-restart, and the daily
briefing only when something changed (the same 8 drafts and the same 3 propositions were read out every day).

Run: .venv\\Scripts\\python.exe scripts\\test_quiet_startup.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

_tmp = tempfile.TemporaryDirectory()
os.environ["ENTERPRISE_DATA"] = _tmp.name
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from enterprise import worker  # noqa: E402
from orion import enterprise_link, scheduler, store  # noqa: E402
from orion.tools import selfcare  # noqa: E402


class Store(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        p = patch.object(store, "DB_PATH", Path(self.tmp.name) / "test.db")
        p.start()
        self.addCleanup(p.stop)
        store.init()


class StartLine(Store):
    def spoken(self) -> str:
        with patch.object(selfcare.threading, "Thread") as thread:
            selfcare.announce_if_restarted()
        target = thread.call_args.kwargs["target"]
        with patch.object(selfcare.hub, "clients", {object()}), patch.object(selfcare.time, "sleep"), \
             patch("orion.brain.get") as brain, patch("orion.goals.after_restart", return_value=[]):
            target()
        return brain.return_value.say.call_args.args[0]

    def test_an_ordinary_start_only_greets(self):
        line = self.spoken()
        self.assertNotIn("restart", line.lower())
        self.assertTrue(line.startswith("Good "))

    def test_after_hours_off_it_only_greets(self):
        store.kv_set(selfcare.ALIVE, str(datetime.now().timestamp() - 6 * 3600))
        self.assertTrue(self.spoken().startswith("Good "))

    def test_a_self_restart_says_so_once(self):
        store.kv_set(selfcare.FLAG, "1")
        self.assertEqual(self.spoken(), "Okay, restart complete. The new code is loaded.")
        self.assertNotIn("restart", self.spoken().lower())


def snap(drafts: int) -> dict:
    return {"failed": [], "next_scheduled": [], "next_at": None, "running": False, "counts": {"draft": drafts}}


class Drafts(Store):
    def lines(self, n: int, when: datetime) -> list[str]:
        fake = type("D", (datetime,), {"now": classmethod(lambda cls, tz=None: when)})
        with patch.object(scheduler, "datetime", fake):
            return scheduler.posting_reminders(snap(n))

    def test_the_same_count_is_not_repeated_daily_but_a_change_is(self):
        day = datetime(2026, 12, 13, 10)
        self.assertTrue(any("8 draft posts" in s for s in self.lines(8, day)))
        self.assertEqual(self.lines(8, day + timedelta(days=1)), [])
        self.assertEqual(self.lines(8, day + timedelta(days=3)), [])
        self.assertTrue(any("9 draft posts" in s for s in self.lines(9, day + timedelta(days=4))))

    def test_an_unchanged_count_comes_back_after_a_week(self):
        day = datetime(2026, 12, 13, 10)
        self.lines(8, day)
        self.assertTrue(any("8 draft posts" in s for s in self.lines(8, day + timedelta(days=7))))


class Findings(unittest.TestCase):
    def test_one_waiting_finding_is_said_as_it_is(self):
        e = {"kind": "research", "text": "Overnight I had Codex research X. It ranks 28."}
        self.assertEqual(enterprise_link.spoken_digest([e]), e["text"])

    def test_several_become_one_line_with_the_propositions_first(self):
        events = [{"kind": "research", "text": "Overnight I had Codex research X. It ranks 28."},
                  {"kind": "media", "text": "The channel scan found a new outlier. The strongest: \"A\"."},
                  {"kind": "propositions", "text": "I have 3 propositions: 1, a; 2, b; 3, c. Say yes or no."}]
        line = enterprise_link.spoken_digest(events)
        self.assertTrue(line.startswith("I have 3 propositions"))
        self.assertIn("2 more business updates are in the feed", line)
        self.assertNotIn("Codex", line)

    def test_a_title_the_voice_cannot_read_is_described(self):
        line = enterprise_link._speakable('The strongest: "తెలుగోళ్లకు | Surname History" by X')
        self.assertIn("a video in another language", line)
        self.assertIn('"Anthropic\'s Engineers"', enterprise_link._speakable('"Anthropic\'s Engineers"'))


class Propositions(unittest.TestCase):
    def run_morning(self, props: list[dict]) -> list[str]:
        real = worker.cfg
        with patch.object(worker, "cfg", lambda k, d=None: [0, 0] if k == "work.quiet_hours" else real(k, d)), \
             patch.object(worker.pursuit, "refresh", return_value=props), \
             patch.object(worker.pursuit, "listing", return_value=[]), \
             patch.object(worker, "event") as event:
            worker.job_housekeeping(None)
        return [c.args[1] for c in event.call_args_list if c.args[0] == "propositions"]

    def forget_today(self):
        with worker.db.conn() as c:
            c.execute("DELETE FROM kv WHERE k LIKE 'event:morning-%'")

    def test_an_unchanged_list_is_not_read_out_again(self):
        props = [{"id": 1, "title": "a"}, {"id": 2, "title": "b"}]
        said = self.run_morning(props)
        self.assertEqual(len(said), 1)
        self.assertFalse(said[0].startswith("Good morning"))
        self.forget_today()
        self.assertEqual(self.run_morning(props), [])
        self.forget_today()
        self.assertEqual(len(self.run_morning(props + [{"id": 3, "title": "c"}])), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
