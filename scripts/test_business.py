"""ORION's link to ORION Enterprise, and the accessibility pass.

Run: .venv\\Scripts\\python.exe scripts\\test_business.py
Uses a throwaway registry (ENTERPRISE_DATA) and a headless Chrome on pages written here; touches no outside site.
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

_tmp = tempfile.TemporaryDirectory()
os.environ["ENTERPRISE_DATA"] = _tmp.name
os.environ.setdefault("ORION_TEST", "1")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from enterprise import db, guard, registry  # noqa: E402
from orion import enterprise_link  # noqa: E402
from orion.agency import accessibility  # noqa: E402
from orion.tools import Ctx, business  # noqa: E402

BROKEN = """<html><head></head><body><img src="a.png"><form><input type="text"></form>
<a href="/x"></a><button></button><p style="color:#bbb;background:#fff">pale text nobody can read</p></body></html>"""
SOUND = """<html lang="en"><head><title>A shop</title></head><body><main><h1>A shop</h1>
<img src="a.png" alt="A red kettle"><form><label for="q">Search</label><input id="q" type="text"></form>
<a href="/x">All kettles</a><button>Buy</button></main></body></html>"""


class Accessibility(unittest.TestCase):
    def test_the_pass_finds_known_failures_and_none_on_a_sound_page(self):
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome", headless=True)
            try:
                page = browser.new_page()
                page.set_content(BROKEN)
                bad = accessibility.check(page)
                page.set_content(SOUND)
                good = accessibility.check(page)
            finally:
                browser.close()
        ids = {r["id"] for r in bad["rules"]}
        self.assertTrue({"image-alt", "label", "link-name", "button-name", "html-has-lang", "document-title"} <= ids, ids)
        self.assertGreaterEqual(bad["serious_or_critical"], 4)
        self.assertEqual(bad["rules"][0]["impact"], "critical")          # worst first
        self.assertEqual(good["rules_failed"], 0, good["rules"])
        self.assertIn("not a statement about legal compliance", good["limits"])

    def test_a_page_that_cannot_be_checked_gives_none_not_an_error(self):
        self.assertIsNone(accessibility.check(object()))


class Link(unittest.TestCase):
    def test_an_idea_said_aloud_is_registered_in_its_department_once(self):
        ctx = Ctx("test")
        got = business.business_work(ctx, idea="Sell printed t-shirts for chess players")["idea"]
        self.assertEqual((got["department"], got["stage"], got["already_known"]), ("commerce", "discovery", False))
        self.assertTrue(business.business_work(ctx, idea="Sell printed t-shirts for chess players")["idea"]["already_known"])
        self.assertEqual(business.business_work(ctx, idea="A newsletter about Bulgarian startups")["idea"]["department"], "media")
        self.assertEqual(registry.get(got["registered_as"])["created_by"], "owner via ORION")
        self.assertIsInstance(business.business_work(ctx), str)          # nothing asked: says so, does nothing
        before = len(registry.ranking())
        again = business.business_work(ctx, idea="sell printed T-shirts for chess players!")["idea"]
        self.assertTrue(again["already_known"])                          # said a little differently: still the same idea
        self.assertEqual(len(registry.ranking()), before)

    def test_the_dashboard_opens_on_the_hud_and_a_challenge_never_registers_an_idea(self):
        from orion import engineers
        from orion.hub import hub
        sent, real_emit, real_run = [], hub.emit, engineers.run
        hub.emit = lambda type_, **data: sent.append(type_)
        engineers.run = lambda ctx, task, cwd, access, kind, prefer, *a, **k: (
            '{"verdict": "revise", "points": ["ask a buyer"]}', [], "Claude Code (test)" if prefer == "claude" else "Codex (test)")
        try:
            self.assertEqual(business.business_status(Ctx("test"), show=True)["dashboard"], "opened in a window on the HUD")
            self.assertIn("business_open", sent)
            fresh = registry.create("An idea nobody has challenged", "ventures", "Shops pay, false if none does.", "scout")
            e = registry.add_evidence(fresh["id"], "official", "A", "regulator", "allowed", "scout")
            registry.set_scores(fresh["id"], {"demand": {"score": 5, "why": "duty", "evidence": [e]}}, "researcher")
            registry.set_record(fresh["id"], {"business_model": "sell it"}, "researcher", as_researcher=True)
            registry.advance(fresh["id"], "scored", "researcher")
            before = len(registry.ranking())
            out = business.business_work(Ctx("test"), idea="Some title the model repeated while asking", run="challenge")
            self.assertNotIn("idea", out)
            self.assertEqual(len(registry.ranking()), before)
        finally:
            hub.emit, engineers.run = real_emit, real_run
        code = (ROOT / "orion/tools/business.py").read_text(encoding="utf-8")
        self.assertNotIn("open_in_chrome", code)                         # a browser tab cannot pass the desktop gate
        self.assertIn("business_open()", (ROOT / "ui/js/app.js").read_text(encoding="utf-8"))

    def test_the_summary_is_small_and_says_who_approves(self):
        s = enterprise_link.summary()
        self.assertIn("never by you", s["note"])
        self.assertEqual(s["actual_money_eur"]["revenue"], 0)
        self.assertLess(len(str(s)), 6000)                               # tool results are cut at 6000 characters
        self.assertEqual(s["night_shift"], "not running")

    def test_findings_are_said_in_the_daytime_only(self):
        self.assertTrue(enterprise_link.speaking_hours(9))
        self.assertTrue(enterprise_link.speaking_hours(21))
        self.assertFalse(enterprise_link.speaking_hours(5))
        self.assertFalse(enterprise_link.speaking_hours(23))

    def test_a_challenge_is_owed_once_and_again_only_after_the_record_was_revised(self):
        import time
        from orion import engineers
        o = registry.create("A thing to challenge", "ventures", "Shops will pay for the thing, false if none does.", "scout")
        e = registry.add_evidence(o["id"], "official", "A", "regulator", "the duty is in force", "scout")
        registry.set_scores(o["id"], {"demand": {"score": 5, "why": "duty", "evidence": [e]},
                                      "monetization": {"score": 5, "why": "duty", "evidence": [e]},
                                      "feasibility": {"score": 5, "why": "built", "evidence": [e]}}, "researcher")
        registry.set_record(o["id"], {"business_model": "sell the thing"}, "researcher", as_researcher=True)
        registry.advance(o["id"], "scored", "researcher")
        asked, real = [], engineers.run
        engineers.run = lambda ctx, task, *a, **k: (asked.append(task) or
                                                    ('Here you go: {"verdict": "revise", "points": ["no buyer was asked"]}',
                                                     [], "Codex (test)"))
        try:
            first = business._challenge(Ctx("test"), "codex")
            self.assertEqual((first["done"], first["verdict"], first["by"]), (True, "revise", "Codex (test)"))
            self.assertFalse(business._challenge(Ctx("test"), "codex")["done"])       # nothing changed: not asked again
            self.assertEqual(len(asked), 1)
            time.sleep(1.1)
            registry.set_record(o["id"], {"required_experiments": "ask twenty buyers"}, "researcher", as_researcher=True)
            self.assertTrue(business._challenge(Ctx("test"), "codex")["done"])        # revised: owed a second look
            self.assertIn("no buyer was asked", asked[1])                             # ...which sees the first one
            with self.assertRaises(RuntimeError):
                business._challenge(Ctx("test"), "local")                             # not the local model
        finally:
            engineers.run = real

    def test_research_is_written_by_the_cloud_engineer_and_challenged_by_the_other_one(self):
        from enterprise import research
        from orion import engineers
        o = registry.create("An idea for the night", "ventures", "Shops pay for it, false if none does.", "owner via ORION")
        asked, real_run, real_gather = [], engineers.run, research.gather
        research.gather = lambda opp, limit=5: [{"n": 1, "query": "q", "title": "A page", "url": "https://x.example/a", "snippet": "s", "age": ""}]
        def run(ctx, task, cwd, access, kind, prefer, *a, **k):
            asked.append(prefer)
            if "independent challenger" in task:
                return ('{"verdict": "revise", "points": ["no buyer was asked"]}', [], "Claude Code (test)")
            return ('{"record": {"business_model": "Sell it to shops."}, "sources": [{"n": 1, "shows": "A seller exists.", "stance": 1}], '
                    '"scores": {"demand": {"score": 4, "why": "a seller exists", "sources": [1]}}, "knockouts": [], '
                    '"verdict": "measure", "reason": "Worth measuring before anything is built.", "cheapest_test": "ask five shops"}',
                    [], "Codex (test)")
        engineers.run = run
        try:
            out = business.business_work(Ctx("test"), run="research")["research"]
            self.assertEqual((out["done"], out["by"], out["stage"], out["sources_used"]), (True, "Codex (test)", "scored", 1))
            self.assertEqual(registry.get(out["slug"])["researcher"], "Codex (test)")
            self.assertEqual(registry.get(out["slug"])["created_by"], "owner via ORION")     # the owner's ideas go first
            with self.assertRaises(RuntimeError) as cm:                  # named, but it wrote the research: said plainly
                business._challenge(Ctx("test"), "codex")
            self.assertIn("Ask Claude instead", str(cm.exception))
            self.assertEqual(asked, ["auto"])                            # ...and before any usage was spent
            ch = business._challenge(Ctx("test"))
            self.assertEqual((ch["opportunity"], ch["by"]), (out["opportunity"], "Claude Code (test)"))
            self.assertEqual(asked, ["auto", "claude"])                  # Codex wrote it, so Claude is asked to mark it
            with self.assertRaises(RuntimeError):
                business._research(Ctx("test"), "local")
            registry.create("Another idea of the owner's", "ventures", "People pay, false if none does.", "owner via ORION")
            research.gather = lambda opp, limit=5: []                    # the day's searches are used up
            calls = len(asked)
            none = business._research(Ctx("test"))
            self.assertEqual((none["done"], none["retry"]), (False, True))
            self.assertEqual(len(asked), calls)                          # no sources, so no expert was asked
        finally:
            engineers.run, research.gather = real_run, real_gather

    def test_orion_researches_by_itself_only_at_night_and_never_in_a_test_copy(self):
        self.assertTrue(enterprise_link.night_hours(3))
        self.assertFalse(enterprise_link.night_hours(12))
        self.assertFalse(enterprise_link.night_hours(23))
        from enterprise import research
        before = research.nightly_count()
        enterprise_link._night_research()                                # a test copy: must do nothing at any hour
        self.assertEqual(research.nightly_count(), before)
        self.assertEqual(research.nightly_count(1), before + 1)

    def test_orion_builds_a_missing_ability_only_through_its_own_self_development_and_learns_how_it_went(self):
        import json
        from enterprise import abilities
        from orion import store
        a = abilities.request("Read the public catalogue pages of a marketplace and count listings per category",
                              "Needed for a demand measurement.", "Codex (test)")
        enterprise_link._night_self_update()                             # a test copy never starts a build
        self.assertEqual(db.one("SELECT status s FROM abilities WHERE id=?", a["id"])["s"], "queued")
        abilities.mark(a["id"], "building", "sent", "orion")
        real = store.kv_get
        store.kv_get = lambda k: json.dumps({"request": abilities.brief(dict(a, status="queued")), "engineer": "Codex (test)",
                                             "report": "Added a catalogue reader and a test."}) if k == "dev:last" else real(k)
        try:
            enterprise_link._settle_abilities()
        finally:
            store.kv_get = real
        row = db.one("SELECT status, note FROM abilities WHERE id=?", a["id"])
        self.assertEqual(row["status"], "built")
        self.assertIn("Codex (test)", row["note"])
        self.assertTrue(db.one("SELECT id FROM events WHERE kind='ability' AND text LIKE '%new ability%'"))
        code = (ROOT / "orion/enterprise_link.py").read_text(encoding="utf-8")
        self.assertIn('_run_tool("develop_orion"', code)                 # the guarded path, not a shortcut around it
        self.assertIn("business_boundaries", (ROOT / "scripts/selftest.py").read_text(encoding="utf-8"))

    def test_a_spoken_yes_carries_the_idea_through_research_challenge_and_answer_with_different_engineers(self):
        from enterprise import pursuit, research
        from orion import engineers
        o = registry.create("The idea he said yes to", "ventures", "Shops pay for it, false if none does.", "owner via ORION")
        prop = next(p for p in pursuit.refresh(limit=80) if p["opportunity_id"] == o["id"])
        asked, real_run, real_gather = [], engineers.run, research.gather
        research.gather = lambda opp, limit=5: [{"n": 1, "query": "q", "title": "A page", "url": "https://x.example/a", "snippet": "s", "age": ""}]
        def run(ctx, task, cwd, access, kind, prefer, *a, **k):
            asked.append(("challenge" if "independent challenger" in task else "answer" if "after an independent challenge" in task
                          else "research", prefer))
            who = "Claude Code (test)" if prefer == "claude" else "Codex (test)"
            if asked[-1][0] == "challenge":
                return ('{"verdict": "revise", "points": ["no buyer was asked"]}', [], who)
            if asked[-1][0] == "answer":
                return ('{"record": {"required_experiments": "Ask twenty shops; pass at two deposits."}, "answered": ["a buyer test is set"], "cannot_answer": []}', [], who)
            return ('{"record": {"business_model": "Sell it to shops."}, "sources": [{"n": 1, "shows": "A seller exists.", "stance": 1}], '
                    '"scores": {"demand": {"score": 3, "why": "a seller exists", "sources": [1]}}, "knockouts": [], '
                    '"verdict": "measure", "reason": "Worth measuring before anything is built.", "cheapest_test": "ask five shops"}', [], who)
        engineers.run = run
        try:
            with self.assertRaises(RuntimeError):
                business.business_work(Ctx("test"), proposition=999, answer="yes")
            out = business.business_work(Ctx("test"), proposition=prop["id"], answer="yes")
        finally:
            engineers.run, research.gather = real_run, real_gather
        self.assertEqual(out["proposition"]["answer"], "yes")
        self.assertEqual([s["did"] for s in out["first_steps"]], ["research", "challenge", "answer"])
        self.assertEqual(asked, [("research", "auto"), ("challenge", "claude"), ("answer", "codex")])   # nobody marks their own work
        p = db.one("SELECT * FROM pursuits WHERE opportunity_id=?", o["id"])
        self.assertEqual((p["state"], p["calls_used"]), ("active", 3))            # the rest waits for the night
        self.assertEqual(registry.get(o["id"])["researcher"], "Codex (test)")
        self.assertIn("pass at two deposits", registry.get(o["id"])["record"]["required_experiments"])
        self.assertTrue(any(x["title"] == "The idea he said yes to" for x in enterprise_link.summary()["ideas_being_carried_through"]))
        named = registry.create("A second idea he names aloud", "ventures", "Shops pay for it, false if none does.", "scout")
        got = business.business_work(Ctx("test"), idea="a second idea he names aloud", answer="no")
        self.assertEqual(got["proposition"]["answer"], "no")
        self.assertIsNone(db.one("SELECT id FROM pursuits WHERE opportunity_id=?", named["id"]))
        self.assertEqual(list(enterprise_link.summary())[0], "propositions_to_read_out_by_number")   # what he hears first

    def test_while_stopped_the_tools_refuse_in_plain_words(self):
        guard.stop("test", "checking")
        try:
            with self.assertRaises(RuntimeError) as cm:
                business.business_work(Ctx("test"), idea="Anything at all to sell")
            self.assertIn("stopped", str(cm.exception))
        finally:
            guard.stop_file().unlink()

    def test_orion_has_no_way_to_grant_an_approval_or_lift_the_stop(self):
        for f in ("orion/tools/business.py", "orion/enterprise_link.py"):
            code = (ROOT / f).read_text(encoding="utf-8")
            for forbidden in ("approvals.decide", "approvals.resume", "set_passphrase", "decide("):
                self.assertNotIn(forbidden, code, f)
        self.assertFalse(enterprise_link.ensure_worker())                # a test copy never starts the night shift

    def test_the_dashboard_inside_orion_is_for_the_desktop_session_only(self):
        from fastapi.testclient import TestClient
        from orion import security, server
        c = TestClient(server.app, base_url=f"http://{security.expected_host()}", client=("127.0.0.1", 50000))
        self.assertIn("/enterprise", [getattr(r, "path", "") for r in server.app.routes])
        self.assertEqual(c.get("/enterprise/").status_code, 401)
        self.assertEqual(c.get("/enterprise/api/state").status_code, 401)
        self.assertEqual(c.post("/enterprise/api/approvals/1", json={"grant": True}).status_code, 403)   # no origin


if __name__ == "__main__":
    unittest.main()
