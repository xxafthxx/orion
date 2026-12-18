"""Voice actions on marketing posts: edits and rejections happen at once; delete, approve and post wait for the
owner's own confirmation, one confirmation per batch, and the language model has no way to give it."""
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from orion import config, tools
from orion.marketing import actions, db
from orion.tools import Ctx, marketing as mk


class MarketingActionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [patch.object(db, "DB_PATH", Path(self.tmp.name) / "agent.db"),
                        patch.object(actions.hub, "emit"), patch.object(mk.hub, "emit"),
                        patch.object(mk, "snapshot", return_value={})]
        for p in self.patches:
            p.start()
        self.emit = actions.hub.emit
        db.init()
        soon = db.now_utc() + timedelta(days=2)
        self.ids = [db.add_post(brand="siteaudit", channel="linkedin" if i % 2 else "facebook_page", kind="tip",
                                topic=f"Topic {i}", text=f"Body {i}", hashtags="#ux", link="", image_path="",
                                scheduled_at=db.iso(soon + timedelta(hours=i)),
                                window_end=db.iso(soon + timedelta(hours=i + 2))) for i in range(12)]
        actions._pending = None

    def tearDown(self):
        actions._pending = None
        for p in reversed(self.patches):
            p.stop()
        self.tmp.cleanup()

    def status(self, pid):
        p = db.get_post(pid)
        return p["status"] if p else None

    def test_selection(self):
        self.assertEqual(len(actions.select(which="drafts")), 12)
        self.assertEqual(len(actions.select(which="drafts", channel="LinkedIn")), 6)
        self.assertEqual([p["id"] for p in actions.select(which="all", limit=10)], self.ids[:10])
        self.assertEqual([p["id"] for p in actions.select([self.ids[3], 99999])], [self.ids[3]])
        self.assertEqual(actions.select(which="everything"), [])

    def test_delete_ten_needs_one_confirmation(self):
        said = mk.marketing_remove_posts(Ctx("t"), action="delete", which="drafts", limit=10)
        self.assertIn("NOT DONE YET", said)
        self.assertIn("delete 10 posts", said)
        self.assertEqual(len(db.list_posts(statuses=["draft"])), 12, "nothing is deleted before the owner confirms")
        card = [c for c in self.emit.call_args_list if c.args[0] == "marketing_confirm"][-1].kwargs
        self.assertEqual((card["action"], card["total"]), ("delete", 10))
        self.assertEqual(actions.spoken("what is the weather"), "")
        self.assertEqual(actions.spoken("Confirm."), "confirm")
        out = actions.confirm()
        self.assertEqual(out, "Deleted 10 posts.")
        self.assertEqual([p["id"] for p in db.list_posts(statuses=["draft"])], self.ids[10:])
        self.assertEqual(actions.spoken("confirm"), "", "a confirmation is used up")
        self.assertIn("Nothing is waiting", actions.confirm())

    def test_approve_and_cancel(self):
        said = mk.marketing_approve_posts(Ctx("t"), post_ids=self.ids[:3])
        self.assertIn("NOT DONE YET", said)
        self.assertEqual({self.status(i) for i in self.ids[:3]}, {"draft"})
        self.assertEqual(actions.spoken("no, cancel"), "cancel")
        self.assertIn("did not approve 3 posts", actions.cancel())
        self.assertEqual({self.status(i) for i in self.ids[:3]}, {"draft"})
        mk.marketing_approve_posts(Ctx("t"), which="drafts", channel="linkedin")
        self.assertEqual(actions.confirm(), "Approved 6 posts.")
        self.assertEqual({self.status(i) for i in self.ids if i % 2 == self.ids[1] % 2}, {"scheduled"})
        self.assertTrue(db.get_post(self.ids[1])["approved_at"])

    def test_confirmation_expires_and_wrong_card_is_refused(self):
        actions.request("delete", actions.select([self.ids[0]]))
        self.assertIn("Nothing is waiting", actions.confirm("not-this-card"))
        actions.request("delete", actions.select([self.ids[0]]))
        actions._pending["expires"] = 0
        self.assertEqual(actions.spoken("confirm"), "")
        self.assertIn("Nothing is waiting", actions.confirm())
        self.assertEqual(self.status(self.ids[0]), "draft")

    def test_post_now_reports_what_could_not_be_done(self):
        mk.marketing_approve_posts(Ctx("t"), post_ids=[self.ids[0]], post_now=True)
        out = actions.confirm()                   # no runner in a test: nothing may be queued
        self.assertIn("Nothing was changed", out)
        self.assertIn("the runner is off", out)
        self.assertEqual(self.status(self.ids[0]), "draft")

    def test_reject_and_edit_happen_at_once(self):
        out = mk.marketing_remove_posts(Ctx("t"), post_ids=[self.ids[0], self.ids[1]])
        self.assertIn("Rejected 2 posts", out)
        self.assertEqual(self.status(self.ids[0]), "rejected")
        self.assertIsNone(actions.pending())
        pid = self.ids[2]
        actions.approve(pid)
        self.assertEqual(self.status(pid), "scheduled")
        out = mk.marketing_edit_post(Ctx("t"), pid, text="New wording.")
        self.assertIn("draft again", out)
        self.assertEqual((self.status(pid), db.get_post(pid)["text"], db.get_post(pid)["approved_at"]), ("draft", "New wording.", None))
        actions.approve(pid)
        out = mk.marketing_edit_post(Ctx("t"), pid, when="tomorrow 9:30")
        self.assertEqual(self.status(pid), "scheduled", "a new time alone keeps the approval")
        with self.assertRaisesRegex(RuntimeError, "in the past"):
            mk.marketing_edit_post(Ctx("t"), pid, when="2020-01-01 10:00")
        with self.assertRaisesRegex(RuntimeError, "No posts match"):
            mk.marketing_remove_posts(Ctx("t"), post_ids=[424242])

    def test_the_model_has_no_way_to_confirm(self):
        tools.load_all()
        names = set(tools.TOOLS)
        self.assertTrue({"marketing_write_post", "marketing_edit_post", "marketing_remove_posts", "marketing_approve_posts"} <= names)
        self.assertFalse([n for n in names if "confirm" in n], "confirmation must never be a tool")
        self.assertTrue(config.ROOT)


if __name__ == "__main__":
    unittest.main()
