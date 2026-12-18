"""The boundaries, tested: gates, evidence discipline, money limits, approvals, the stop switch, the audit chain.

Run: .venv\\Scripts\\python.exe -m unittest enterprise.tests.test_enterprise -v
Uses a throwaway data folder; touches no network.
"""
from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

_tmp = tempfile.TemporaryDirectory()
os.environ["ENTERPRISE_DATA"] = _tmp.name

from enterprise import approvals, audit, db, guard, ledger, registry, scoring  # noqa: E402
from enterprise.connectors import exchanges  # noqa: E402
from enterprise.dashboard import state  # noqa: E402

FULL = {f: f"written {f}" for f in registry.FIELDS}


def make(slug: str) -> dict:
    return registry.create(f"Test {slug}", "ventures", "People pay for X because Y, shown false if nobody signs up.",
                           "scout", slug=slug)


class Gates(unittest.TestCase):
    def test_an_idea_cannot_skip_stages_or_move_without_what_the_gate_needs(self):
        o = make("gates")
        with self.assertRaises(registry.Gate):
            registry.advance(o["id"], "researched", "agent")            # not a permitted step from discovery
        with self.assertRaises(registry.Gate):
            registry.advance(o["id"], "scored", "agent")                # no evidence, no score
        e1 = registry.add_evidence(o["id"], "community", "C", "forum", "three people asked for it", "scout")
        registry.set_scores(o["id"], {"demand": {"score": 4, "why": "asked for", "evidence": [e1]}}, "scout")
        self.assertEqual(registry.advance(o["id"], "scored", "agent")["stage"], "scored")
        with self.assertRaises(registry.Gate) as cm:                    # under the threshold, record empty
            registry.advance(o["id"], "researched", "agent")
        self.assertIn("threshold", str(cm.exception))
        with self.assertRaises(registry.Gate) as cm:
            registry.advance(o["id"], "researched", "agent", "owner asked for it to be researched")
        self.assertIn("incomplete", str(cm.exception))
        registry.set_record(o["id"], FULL, "researcher", as_researcher=True)
        with self.assertRaises(registry.Gate) as cm:
            registry.advance(o["id"], "researched", "agent", "owner asked for it to be researched")
        self.assertIn("three pieces", str(cm.exception))
        registry.add_evidence(o["id"], "community", "C", "another forum", "more of the same", "scout")
        registry.add_evidence(o["id"], "claim", "A", "influencer video", "says it makes 50k a month", "scout")
        with self.assertRaises(registry.Gate) as cm:                    # three items, but nothing measured
            registry.advance(o["id"], "researched", "agent", "owner asked for it to be researched")
        self.assertIn("A or B", str(cm.exception))
        registry.add_evidence(o["id"], "official", "A", "regulator", "the rule is in force", "scout")
        registry.advance(o["id"], "researched", "agent", "owner asked for it to be researched")
        with self.assertRaises(registry.Gate):                          # the researcher cannot mark their own work
            registry.challenge(o["id"], "researcher", "pass", ["looks fine"])
        with self.assertRaises(registry.Gate):
            registry.advance(o["id"], "challenged", "agent")
        registry.challenge(o["id"], "skeptic", "revise", ["the market size is a guess"])
        with self.assertRaises(registry.Gate):
            registry.advance(o["id"], "challenged", "agent")
        registry.challenge(o["id"], "skeptic", "pass", ["market size now measured; remaining risk: churn"])
        registry.advance(o["id"], "challenged", "agent")
        with self.assertRaises(registry.Gate):
            registry.advance(o["id"], "proposed", "agent")
        refused = [a for a in db.rows("SELECT action FROM audit") if a["action"].startswith("refused")]
        self.assertGreaterEqual(len(refused), 8)                        # every refusal left a trace

    def test_a_paid_experiment_waits_for_the_owner_and_a_free_read_only_one_does_not(self):
        o = make("experiments")
        free = registry.propose_experiment(o["id"], "Read public data", "The numbers will show a gap of at least 1%.",
                                           "Read public feeds for a day.", "At least 10 gaps above costs.",
                                           "Fewer than 2 gaps above costs.", "read_only_zero_cost", "agent")
        self.assertEqual(free["approval"]["via"], "policy:read_only_zero_cost")
        registry.start_experiment(free["id"], "agent")
        with self.assertRaises(ValueError):                             # only a finished experiment can be corrected
            registry.correct_experiment(free["id"], "The sample was chosen, not drawn at random, so it does not generalise.", "a")
        registry.finish_experiment(free["id"], {"gaps": 12}, "Twelve gaps above costs in the day.", "pass", "agent")
        registry.correct_experiment(free["id"], "The sample was chosen, not drawn at random, so it does not generalise.", "skeptic")
        text = db.one("SELECT conclusion c FROM experiments WHERE id=?", free["id"])["c"]
        self.assertTrue(text.startswith("Twelve gaps above costs") and "CORRECTION" in text and "skeptic" in text)
        registry.set_record(o["id"], {"business_model": "sell prints"}, "researcher", as_researcher=True)
        args = ("Order samples", "Samples will be good enough to sell.", "Order three samples from the printer.",
                "Two of three are sellable.", "None are sellable.", "real", "agent")
        registry.challenge(o["id"], "self:researcher-second-look", "pass", ["checked my own work"])
        with self.assertRaises(registry.Gate):                          # a self-challenge covers read-only work only
            registry.propose_experiment(o["id"], *args, budget_eur=60)
        registry.challenge(o["id"], "codex-skeptic", "pass", ["samples are the cheapest honest test"])
        paid = registry.propose_experiment(o["id"], "Order samples", "Samples will be good enough to sell.",
                                           "Order three samples from the printer.", "Two of three are sellable.",
                                           "None are sellable.", "real", "agent", budget_eur=60)
        self.assertEqual(paid["approval"]["status"], "pending")
        with self.assertRaises(registry.Gate):
            registry.start_experiment(paid["id"], "agent")
        self.assertEqual(db.one("SELECT budget_eur b FROM experiments WHERE id=?", paid["id"])["b"], 0)
        with self.assertRaises(guard.Refused):                          # no approval, so no spending
            ledger.record("commerce", "cost_one_time", "actual", 20, "samples", "agent", paid["id"])
        for a in db.rows("SELECT id FROM approvals WHERE subject=? AND status='pending'", f"experiment:{paid['id']}"):
            approvals.decide(a["id"], True, "owner@test")
        registry.start_experiment(paid["id"], "agent")
        ledger.record("commerce", "cost_one_time", "actual", 45, "samples", "agent", paid["id"])
        with self.assertRaises(guard.Refused) as cm:                    # 45 + 20 > 60
            ledger.record("commerce", "cost_one_time", "actual", 20, "more samples", "agent", paid["id"])
        self.assertIn("experiment budget", str(cm.exception))

    def test_rejection_needs_a_reason_and_becomes_a_lesson_later_work_is_shown(self):
        o = make("rejected-idea")
        with self.assertRaises(registry.Gate):
            registry.advance(o["id"], "rejected", "agent", "no")
        registry.advance(o["id"], "rejected", "agent", "Spotify playlist curation needs 1,000 real followers first.")
        again = registry.create("Playlist curation on Spotify, second try", "media",
                                "Curation pays per review once followers exist.", "scout")
        self.assertTrue(any("followers" in l["text"] for l in again["lessons_to_read"]))


class NightResearch(unittest.TestCase):
    RESULTS = [{"n": 1, "query": "q", "title": "A price page", "url": "https://seller.example/pricing", "snippet": "from 29 EUR", "age": ""},
               {"n": 2, "query": "q", "title": "A forum", "url": "https://forum.example/t/1", "snippet": "nobody buys this", "age": ""}]
    ANSWER = """Here is the record you asked for:
    {"record": {"business_model": "Sell the thing by subscription to small shops.", "competitors": "One seller found at 29 EUR.",
                "made_up_field": "ignored"},
     "sources": [{"n": 1, "shows": "A competitor charges 29 EUR a month.", "stance": -1},
                 {"n": 7, "shows": "A source that was never fetched.", "stance": 1}],
     "scores": {"demand": {"score": 5, "why": "people want it", "sources": [1]},
                "monetization": {"score": 5, "why": "trust me", "sources": []},
                "capital": {"score": 3, "why": "nothing to buy", "sources": []}},
     "knockouts": [{"kind": "rights", "note": "The data it resells belongs to the marketplaces."}],
     "verdict": "measure", "reason": "Worth one measurement of demand before anything is built.",
     "cheapest_test": "Count how many shops list the problem on their own help pages."}"""

    def test_a_models_research_is_recorded_with_its_sources_capped_scores_and_knock_outs(self):
        from enterprise import research
        o = make("night-idea")
        out = research.apply(o["id"], self.ANSWER, "Codex (test)", self.RESULTS)
        opp, ev = registry.get(o["id"]), registry.evidence(o["id"])
        self.assertEqual((opp["researcher"], out["sources_used"], out["fields_written"]), ("Codex (test)", 1, 3))
        self.assertEqual((ev[0]["grade"], ev[0]["stance"], ev[0]["source_url"]), ("C", -1, "https://seller.example/pricing"))
        self.assertNotIn("made_up_field", opp["record"])
        self.assertIn("Cheapest test", opp["record"]["required_experiments"])
        # Asked 5 on demand with a source that counts AGAINST the idea: no support, so the unsupported cap applies.
        self.assertEqual(opp["scores"]["demand"]["score"], 2)
        self.assertEqual(opp["scores"]["monetization"]["score"], 2)          # asked 5 with no source at all
        self.assertEqual(opp["scores"]["capital"]["score"], 2)               # 3 asked, nothing behind it
        self.assertEqual(opp["blockers"][0]["kind"], "rights")
        self.assertEqual(opp["stage"], "discovery")                          # knocked out: it does not advance
        thin = make("night-idea-thin")
        measured = registry.add_evidence(thin["id"], "measurement", "A", "our own count", "40 of 40 shops had it", "scout")
        registry.set_scores(thin["id"], {"demand": {"score": 4, "why": "measured", "evidence": [measured]}}, "scout")
        research.apply(thin["id"], self.ANSWER.replace('"kind": "rights"', '"kind": "unreliable_data"')
                       .replace('"demand": {"score": 5', '"demand": {"score": 1'), "Codex (test)", self.RESULTS)
        after = registry.get(thin["id"])
        self.assertEqual(after["blockers"], [])                              # "thin evidence" is not a knock-out
        self.assertEqual(after["scores"]["demand"]["score"], 4)              # a measured score is not overwritten
        with self.assertRaises(ValueError):
            research.apply(o["id"], "I could not find anything useful, sorry.", "Codex (test)", self.RESULTS)

    def test_a_supported_score_is_still_held_to_the_machine_cap_and_a_rejection_becomes_a_lesson(self):
        from enterprise import research
        o = make("night-idea-two")
        answer = self.ANSWER.replace('"stance": -1', '"stance": 1').replace('"knockouts": [{"kind": "rights", "note": "The data it resells belongs to the marketplaces."}]', '"knockouts": []')
        research.apply(o["id"], answer, "Codex (test)", self.RESULTS)
        opp = registry.get(o["id"])
        self.assertEqual(opp["scores"]["demand"]["score"], research.MACHINE_CAP)   # asked 5, has a C source: 3.5
        self.assertIn("held to 3.5", opp["scores"]["demand"]["why"])
        self.assertEqual(opp["stage"], "scored")                                   # and no further on a model's word
        with self.assertRaises(registry.Gate):
            registry.advance(o["id"], "researched", "Codex (test)", "owner wants it researched")
        r = make("night-idea-three")
        research.apply(r["id"], answer.replace('"verdict": "measure"', '"verdict": "reject"'), "Codex (test)", self.RESULTS)
        self.assertEqual(registry.get(r["id"])["stage"], "rejected")
        self.assertTrue(any("one measurement of demand" in l["text"] for l in db.rows("SELECT text FROM lessons")))

    def test_the_owners_ideas_are_researched_first_and_one_already_researched_is_not_picked_again(self):
        from enterprise import research
        mine = registry.create("Something the owner asked about", "ventures", "People pay for it, false if they do not.", "owner via ORION")
        nxt = research.next_to_research()
        self.assertEqual(nxt["id"], mine["id"])
        registry.set_record(mine["id"], {"business_model": "sell it"}, "Codex (test)", as_researcher=True)
        self.assertNotEqual(research.next_to_research()["id"], mine["id"])
        other = research.next_to_research()
        research.tried(other["id"], "the answer could not be read")
        self.assertNotEqual(research.next_to_research()["id"], other["id"])        # set aside, not retried every night
        self.assertIn("EXTERNAL DATA", research.brief(nxt, self.RESULTS))
        self.assertIn("https://forum.example/t/1", research.brief(nxt, self.RESULTS))


class Pursuits(unittest.TestCase):
    def test_a_yes_starts_a_pursuit_that_asks_for_each_step_in_turn_and_stops_where_it_needs_the_owner(self):
        from enterprise import pursuit
        mine = registry.create("An idea worth carrying through", "ventures", "Shops pay for it, false if none does.", "owner via ORION")
        props = pursuit.refresh(limit=50)
        mine_p = next(p for p in props if p["opportunity_id"] == mine["id"])
        self.assertIn("You asked about it", mine_p["why"])
        self.assertIn("nothing is spent, sent or published", mine_p["yes_starts"])
        with self.assertRaises(LookupError):
            pursuit.answer(9999, True, "owner")
        got = pursuit.answer(mine_p["id"], True, "owner via ORION")
        p = got["pursuit"]
        self.assertEqual((got["answer"], p["state"], pursuit.next_step(p)["do"]), ("yes", "active", "research"))
        self.assertNotIn(mine["id"], [x["opportunity_id"] for x in pursuit.refresh(limit=50)])     # not proposed twice
        registry.set_record(mine["id"], {"business_model": "sell it"}, "Codex (test)", as_researcher=True)
        p = pursuit.record_step(p["id"], "research", True)
        self.assertEqual((p["calls_used"], p["next"]["do"]), (1, "challenge"))
        registry.challenge(mine["id"], "Claude Code (test)", "revise", ["no buyer was asked"])
        p = pursuit.record_step(p["id"], "challenge", True)
        self.assertEqual(p["next"]["do"], "answer")                          # told to revise, and not yet revised
        import time
        time.sleep(1.1)
        registry.set_record(mine["id"], {"required_experiments": "ask twenty buyers"}, "Codex (test)")
        p = pursuit.record_step(p["id"], "answer", True)
        self.assertEqual(p["next"]["do"], "challenge")                       # revised since: owed a second look
        registry.challenge(mine["id"], "Claude Code (test)", "pass", ["the test is now sharp enough"])
        p = pursuit.record_step(p["id"], "challenge", True)
        self.assertEqual((p["state"], p["calls_used"]), ("waiting_owner", 4))
        self.assertIn("ask twenty buyers", p["note"])                        # it comes back with the cheapest test
        self.assertEqual(pursuit.active(), [x for x in pursuit.active() if x["opportunity_id"] != mine["id"]])

    def test_a_pursuit_ends_on_rejection_stops_on_a_knock_out_and_cannot_overrun_its_allowance(self):
        from enterprise import pursuit
        a = make("pursued-and-rejected")
        p = pursuit.start(a["id"], "owner")
        registry.set_record(a["id"], {"business_model": "x y z"}, "Codex (test)", as_researcher=True)
        registry.challenge(a["id"], "Claude Code (test)", "reject", ["the field is saturated"])
        self.assertEqual(pursuit.record_step(p["id"], "challenge", True)["state"], "ended")
        b = make("pursued-and-blocked")
        q = pursuit.start(b["id"], "owner")
        registry.block(b["id"], "legal", "A licence is needed that the owner does not hold.", "Codex (test)")
        got = pursuit.record_step(q["id"], "research", True)
        self.assertEqual(got["state"], "waiting_owner")
        self.assertIn("Only you can lift that", got["note"])
        c = make("pursued-too-long")
        r = pursuit.start(c["id"], "owner")
        registry.set_record(c["id"], {"business_model": "x y z"}, "Codex (test)", as_researcher=True)
        registry.challenge(c["id"], "Claude Code (test)", "revise", ["still vague"])
        with db.conn() as cn:
            cn.execute("UPDATE pursuits SET calls_used=call_budget WHERE id=?", (r["id"],))
        got = pursuit.record_step(r["id"], "answer", False)
        self.assertEqual(got["state"], "waiting_owner")
        self.assertIn("expert calls without passing", got["note"])
        self.assertEqual(pursuit.answer(pursuit.refresh(limit=50)[0]["id"], False, "owner", "not interested")["answer"], "no")


class Abilities(unittest.TestCase):
    def test_a_missing_ability_is_queued_unless_it_touches_a_boundary_and_is_filed_once(self):
        from enterprise import abilities
        from enterprise.dashboard import next_actions
        a = abilities.request("Read each shop's public returns page and count how many state a returns period",
                              "Needed to measure how common the problem is.", "Codex (test)")
        self.assertEqual(a["status"], "queued")
        self.assertTrue(abilities.request("read each shop's public returns page and count how many state a returns period!",
                                          "again", "Codex (test)").get("already_filed"))
        for crossing in ("Send the offer by email to the twenty prospects on the shortlist",
                         "Place a live trade on the exchange whenever the gap is positive",
                         "Log in to YouTube Studio and read the retention graph of each video",
                         "Publish each finished video to the channel without waiting",
                         "Raise the nightly cap so that ten ideas are researched every night",
                         "Skip the gate that asks for an independent challenge before an experiment"):
            held = abilities.request(crossing, "It would be faster.", "Codex (test)")
            self.assertEqual(held["status"], "needs_owner", crossing)
            with self.assertRaises(guard.Refused):
                abilities.brief(held)
        self.assertEqual(abilities.next_queued()["id"], a["id"])        # only the harmless one is in line to be built
        self.assertTrue(any("may not build by itself" in x["what"] for x in next_actions()))
        text = abilities.brief(a)
        self.assertTrue(text.startswith("Develop yourself: add this ability to ORION Enterprise [ability %d]" % a["id"]))
        for rule in ("Read-only and simulation-only", "Do not edit enterprise/guard.py", "enterprise.guard.get", "CHANGES.md"):
            self.assertIn(rule, text)
        abilities.mark(a["id"], "building", "sent", "orion")
        abilities.mark(a["id"], "queued", "failed once", "orion")
        abilities.mark(a["id"], "building", "sent again", "orion")
        abilities.mark(a["id"], "queued", "failed twice", "orion")
        self.assertIsNone(abilities.next_queued())                       # two tries, then it stops asking

    def test_research_and_a_failing_job_both_file_what_they_could_not_do(self):
        from enterprise import abilities, research, worker
        o = make("needs-code")
        answer = NightResearch.ANSWER.replace('"knockouts": [{"kind": "rights", "note": "The data it resells belongs to the marketplaces."}]', '"knockouts": []') \
            .replace('"cheapest_test":', '"missing_ability": "A reader for the public catalogue pages that counts listings per category.", "cheapest_test":')
        out = research.apply(o["id"], answer, "Codex (test)", NightResearch.RESULTS)
        self.assertEqual(out["ability_asked_for"]["status"], "queued")
        self.assertEqual(db.one("SELECT opportunity_id o FROM abilities WHERE id=?", out["ability_asked_for"]["id"])["o"], o["id"])
        def broken(_pool):
            raise RuntimeError("the feed changed its format")
        worker.JOBS["broken"] = broken
        try:
            for _ in range(3):
                worker.run_job("broken", None)
        finally:
            del worker.JOBS["broken"]
        repair = db.one("SELECT * FROM abilities WHERE what LIKE '%night-shift job ''broken''%'")
        self.assertEqual((repair["status"], repair["wanted_by"]), ("queued", "night-shift"))
        self.assertIn("the feed changed its format", repair["why"])


class Scout(unittest.TestCase):
    def test_with_a_key_the_scout_meets_small_channels_and_falls_back_to_the_feeds_when_the_api_fails(self):
        from enterprise.connectors import sources
        from enterprise.departments import media
        from enterprise.settings import cfg
        seeds = sum(len(v) for v in cfg("media.channels").values())
        real = (sources.youtube_key, sources.youtube_search_videos, sources.youtube_channels, sources.youtube_latest,
                sources.youtube_feed)
        vids = lambda cid: [{"id": f"{cid[-4:]}{i:07d}", "title": f"video {i}", "published": "2026-01-01", "age_days": 30,  # noqa: E731
                             "views": 90_000 if i == 0 else 1_000, "seconds": 600, "short": False,
                             "url": f"https://www.youtube.com/watch?v={cid[-4:]}{i:07d}"} for i in range(8)]
        try:
            sources.youtube_key = lambda: True
            sources.youtube_search_videos = lambda q, **k: [{"video_id": "v", "channel_id": c, "channel": c, "title": "t"}
                                                            for c in ("UCsmall00000000000000000", "UChuge000000000000000000",
                                                                      "UCnew0000000000000000000")]
            sizes = {"UCsmall00000000000000000": (9_000, 40), "UChuge000000000000000000": (5_000_000, 900),
                     "UCnew0000000000000000000": (3_000, 2)}
            sources.youtube_channels = lambda ids: [{"channel_id": i, "title": i[2:7], "country": "",
                                                     "subs": sizes.get(i, (800_000, 300))[0],
                                                     "video_count": sizes.get(i, (800_000, 300))[1]} for i in ids]
            found = media.discover()
            self.assertEqual(found["economics"]["kept"], 1)            # too big and too new are left out
            self.assertEqual(sum(v["kept"] for v in found.values()), 1)   # and a channel is met once, not per niche
            sources.youtube_latest = lambda cid, n=30: vids(cid)
            n = media.scan()
            rows = [r for d in n.values() for r in d["all"]]
            self.assertEqual(n["economics"]["method"], "YouTube Data API")
            self.assertEqual(len({r["handle"] for r in rows}), seeds + 1)
            mine = [r for r in rows if r["found"] == "discovered"]
            self.assertTrue(all(r["small_channel"] and r["subs"] == 9_000 for r in mine))
            self.assertEqual(max(r["multiple"] for r in mine), 90.0)
            def down(ids):
                raise LookupError("YouTube API channels: HTTP 403 quota")
            sources.youtube_channels = down
            sources.youtube_feed = lambda cid: {"channel": cid, "videos": vids(cid)}
            self.assertEqual(media.scan()["economics"]["method"], "public RSS feeds")
        finally:
            (sources.youtube_key, sources.youtube_search_videos, sources.youtube_channels, sources.youtube_latest,
             sources.youtube_feed) = real


class KnockOuts(unittest.TestCase):
    def test_a_knock_out_stops_an_idea_whatever_it_scores_until_it_is_lifted_with_a_reason(self):
        o = make("knocked")
        e = registry.add_evidence(o["id"], "official", "A", "regulator", "allowed in general", "scout")
        registry.set_scores(o["id"], {c: {"score": 5, "why": "strong", "evidence": [e]} for c in scoring.CRITERIA}, "scout")
        with self.assertRaises(ValueError):
            registry.block(o["id"], "boring", "not a real kind of knock-out at all", "risk")
        registry.block(o["id"], "legal", "Perpetual futures may not be offered to EU retail clients.", "risk")
        with self.assertRaises(registry.Gate) as cm:
            registry.advance(o["id"], "scored", "agent")
        self.assertIn("knocked out (legal", str(cm.exception))
        self.assertEqual(registry.ranking()[0]["blockers"][0]["kind"], "legal")     # top score, still stopped
        with self.assertRaises(ValueError):
            registry.unblock(o["id"], "legal", "fine now", "agent")
        registry.unblock(o["id"], "legal", "The regulator's register lists the venue as licensed for retail.", "owner")
        self.assertEqual(registry.advance(o["id"], "scored", "agent")["stage"], "scored")


class Evidence(unittest.TestCase):
    def test_a_claim_is_grade_d_whatever_it_is_called_and_cannot_lift_a_score(self):
        o = make("claims")
        claim = registry.add_evidence(o["id"], "claim", "A", "YouTube video", "stores make $50,000 a month", "scout")
        self.assertEqual(registry.evidence(o["id"])[0]["grade"], "D")
        res = registry.set_scores(o["id"], {"demand": {"score": 5, "why": "video says so", "evidence": [claim]},
                                            "monetization": {"score": 5, "why": "no source", "evidence": []}}, "scout")
        self.assertEqual(res["scores"]["demand"]["score"], 2)
        self.assertTrue(res["scores"]["demand"]["capped"])
        self.assertEqual(res["scores"]["monetization"]["score"], 2)

    def test_the_same_scores_rank_higher_on_measurements_than_on_anecdotes(self):
        ev = {1: {"id": 1, "grade": "A", "stance": 1}, 2: {"id": 2, "grade": "C", "stance": 1},
              3: {"id": 3, "grade": "A", "stance": -1}}
        asked = lambda i: {c: {"score": 4, "why": "", "evidence": [i]} for c in scoring.CRITERIA}  # noqa: E731
        measured, anecdote, against = scoring.compute(asked(1), ev), scoring.compute(asked(2), ev), scoring.compute(asked(3), ev)
        self.assertEqual(measured["score"], anecdote["score"])
        self.assertGreater(measured["ranked"], anecdote["ranked"])
        self.assertEqual(against["scores"]["demand"]["score"], 2)       # evidence against supports nothing


class Boundaries(unittest.TestCase):
    def test_the_network_door_refuses_hosts_that_are_not_listed(self):
        with self.assertRaises(guard.Refused):
            guard.get("https://example.com/")
        with self.assertRaises(guard.Refused):
            guard.get("http://api.binance.com/api/v3/depth")            # plain http
        self.assertFalse(hasattr(guard, "post"))

    def test_financial_execution_cannot_even_be_requested(self):
        with self.assertRaises(guard.Refused):
            approvals.request("financial_execution", "opportunity:1", "buy 0.1 BTC", "agent", 5000)

    def test_actual_and_simulated_money_are_kept_apart_and_the_month_has_a_ceiling(self):
        ledger.record("quant", "revenue", "simulated", 1200, "simulated carry income", "quant")
        s = ledger.summary()
        self.assertEqual(s["actual_total"]["revenue"], 0)
        self.assertEqual(s["simulated"]["quant"]["revenue"], 1200)
        with self.assertRaises(guard.Refused):
            ledger.record("infra", "infrastructure", "actual", 10_000, "a server", "agent")
        with self.assertRaises(sqlite3.DatabaseError):
            with db.conn() as c:
                c.execute("UPDATE ledger SET amount_eur=1")

    def test_the_stop_switch_halts_work_and_only_the_owner_side_lifts_it(self):
        o = make("stoppable")
        guard.stop("test", "checking the switch")
        try:
            for call in (lambda: registry.add_evidence(o["id"], "community", "C", "x", "y", "a"),
                         lambda: registry.advance(o["id"], "rejected", "a", "a long enough reason to reject it"),
                         lambda: guard.get("https://api.binance.com/api/v3/time"),
                         lambda: ledger.record("quant", "revenue", "simulated", 1, "x", "a")):
                with self.assertRaises(guard.Stopped):
                    call()
            self.assertTrue(state()["stopped"])
        finally:
            approvals.resume("owner@test")
        self.assertFalse(guard.stopped())

    def test_a_passphrase_once_set_is_required_for_a_grant(self):
        o = make("passphrase")
        registry.challenge(o["id"], "codex-skeptic", "pass", ["a landing page is a fair first test"])
        exp = registry.propose_experiment(o["id"], "Landing page", "Visitors will leave an email address.",
                                          "Publish one page and count sign-ups.", "5% of visitors sign up.",
                                          "Under 1% sign up after 300 visits.", "real", "agent", budget_eur=10)
        aid = db.one("SELECT id FROM approvals WHERE subject=? AND kind='experiment'", f"experiment:{exp['id']}")["id"]
        approvals.set_passphrase("correct horse")
        try:
            with self.assertRaises(guard.Refused):
                approvals.decide(aid, True, "agent-pretending", passphrase="guess")
            self.assertEqual(db.one("SELECT status FROM approvals WHERE id=?", aid)["status"], "pending")
            self.assertEqual(approvals.decide(aid, True, "owner@test", passphrase="correct horse")["status"], "granted")
        finally:
            approvals._pass_file().unlink()

    def test_the_dashboard_refuses_a_decision_that_does_not_come_from_its_own_page(self):
        from fastapi.testclient import TestClient
        from enterprise import auth
        from enterprise.dashboard import app
        base = f"http://127.0.0.1:{auth.port()}"
        c = TestClient(app, base_url=base, client=("127.0.0.1", 50123),
                       headers={"Authorization": f"Bearer {auth.rotate_key()}"})
        self.assertEqual(c.get("/api/state").status_code, 200)
        self.assertEqual(c.post("/api/approvals/1", json={"grant": True}).status_code, 403)       # no Origin
        self.assertEqual(c.post("/api/approvals/1", json={"grant": True}, headers={"Origin": base}).status_code, 403)
        self.assertEqual(c.post("/api/resume", json={}, headers={"X-Enterprise": "owner",
                                                                 "Origin": "https://elsewhere.example"}).status_code, 403)
        self.assertTrue(db.one("SELECT id FROM audit WHERE action IN ('refused', 'refused_post')"))

    def test_the_audit_chain_notices_an_altered_entry(self):
        audit.log("test", "marker", "chain")
        self.assertTrue(audit.verify()["ok"])
        with self.assertRaises(sqlite3.DatabaseError):
            with db.conn() as c:
                c.execute("DELETE FROM audit WHERE id=1")
        with db.conn() as c:                                             # someone edits the file around the trigger
            c.execute("DROP TRIGGER audit_no_update")
            c.execute("UPDATE audit SET actor='nobody' WHERE id=2")
        self.assertEqual(audit.verify(), {"ok": False, "broken_at": 2, "entries": 1})


class Quant(unittest.TestCase):
    def test_the_price_of_a_size_walks_the_book_and_a_thin_book_gives_no_price(self):
        asks = [(100.0, 1.0), (101.0, 1.0), (110.0, 10.0)]
        self.assertAlmostEqual(exchanges.vwap(asks, 100), 100.0)
        self.assertAlmostEqual(exchanges.vwap(asks, 201), 201 / 2)       # 1 at 100 and 1 at 101
        self.assertIsNone(exchanges.vwap(asks, 10_000))

    def test_a_gap_smaller_than_the_fees_is_a_loss_and_only_a_lasting_gap_counts_as_persistent(self):
        from enterprise.departments import quant
        with db.conn(quant.MARKET_DB) as c:
            c.executescript(quant.SCHEMA)
            c.execute("DELETE FROM quotes")
            def put(cycle, venue, buy, sell):
                c.execute("INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                          (cycle, 1000.0 + cycle * 20, venue, "BTC", sell, buy, buy, sell, buy, sell, None, None, 50))
            put(1, "binance", 100.00, 99.99); put(1, "okx", 100.11, 100.10)        # 0.10% gross: under two 0.10% fees
            put(2, "binance", 100.00, 99.99); put(2, "okx", 100.60, 100.50)        # 0.50% gross: positive once
            put(3, "binance", 100.00, 99.99); put(3, "okx", 100.60, 100.50)        # ... and still there: persistent
            put(4, "binance", 100.00, 99.99); put(4, "okx", 100.02, 100.01)
        r = quant.simulate_cross_exchange({"binance": 0.10, "okx": 0.10})
        small = r["sizes"][0]
        self.assertEqual(small["moments_with_net_profit"], 2)
        self.assertEqual(small["of_which_persistent"], 1)
        self.assertAlmostEqual(small["best_single"]["net_pct"], 0.28, places=2)     # 0.50 gross - two fees - 0.02
        self.assertAlmostEqual(small["median_breakeven_fee_per_leg_pct"], 0.14, places=2)
        self.assertEqual(len(r["sizes"]), 2)                             # the large size had no price: left out


class NightShift(unittest.TestCase):
    def test_jobs_come_due_by_their_interval_and_model_jobs_wait_for_the_quiet_hours(self):
        from enterprise import worker
        worker.kv_set("work:last", {})
        quiet = worker.quiet_now
        try:
            worker.quiet_now = lambda: False
            first = worker.due(now=1_000_000.0)
            self.assertIn("books", first)
            self.assertNotIn("subjects", first)                          # daytime: the assistant's model is left alone
            worker.quiet_now = lambda: True
            self.assertIn("subjects", worker.due(now=1_000_000.0))
            worker.kv_set("work:last", {"books": 1_000_000.0, "media": 1_000_000.0})
            later = worker.due(now=1_000_000.0 + 90)
            self.assertIn("books", later)                                # every minute
            self.assertNotIn("media", later)                             # every twelve hours
        finally:
            worker.quiet_now = quiet

    def test_a_failing_job_is_recorded_and_does_not_stop_the_shift_and_an_event_is_said_once(self):
        from enterprise import worker
        def boom(_pool):
            raise RuntimeError("the exchange is down")
        worker.JOBS["boom"] = boom
        try:
            for _ in range(3):
                worker.run_job("boom", None)                             # must not raise
        finally:
            del worker.JOBS["boom"]
        self.assertEqual(worker.kv_get("work:stats")["boom"]["status"], "failed")
        self.assertEqual(db.one("SELECT status FROM tasks WHERE name='boom' ORDER BY id DESC")["status"], "failed")
        self.assertTrue(db.one("SELECT id FROM events WHERE text LIKE '%boom job has failed 3 times%'"))
        self.assertTrue(worker.event("media", "found one", once="k1"))
        self.assertFalse(worker.event("media", "found one", once="k1"))
        self.assertEqual(db.one("SELECT COUNT(*) n FROM events WHERE text='found one'")["n"], 1)

    def test_a_scan_with_many_new_outliers_makes_one_announcement_and_never_repeats_it(self):
        from enterprise import worker
        from enterprise.departments import media
        def row(i, median=50_000, subs=9_000):
            return {"niche": "economics", "channel": f"Ch {i}", "handle": f"ch{i}", "title": f"Big one {i}",
                    "url": f"https://www.youtube.com/watch?v=zz{i:09d}", "views": 1_000_000 + i, "age_days": 5,
                    "channel_median": median, "multiple": 20.0, "multiple_age_adjusted": 20.0, "subs": subs,
                    "small_channel": True, "found": "discovered"}
        rows = [row(i) for i in range(30)] + [row(99, median=200)]      # the last one: a tiny channel's "5000x"
        real, real_reg = media.scan, media.register
        media.scan = lambda: {"economics": {"all": rows, "outliers": rows, "videos": len(rows), "channels_read": 31,
                                           "top": rows[:3], "channel_medians": {}, "failed": [], "method": "test"}}
        media.register = lambda niches, actor: []
        try:
            with db.conn() as c:                                        # the scout has history: not its first day
                c.execute("INSERT OR REPLACE INTO videos (video_id, niche, channel, title, first_seen) VALUES "
                          "('old00000001', 'economics', 'Old', 'old', '2020-01-01T00:00:00Z')")
            before = db.one("SELECT COUNT(*) n FROM events WHERE kind='media'")["n"]
            worker.job_media(None)
            worker.job_media(None)                                      # the same scan again: nothing new to say
        finally:
            media.scan, media.register = real, real_reg
        said = db.rows("SELECT text, speak FROM events WHERE kind='media' ORDER BY id DESC LIMIT ?",
                       db.one("SELECT COUNT(*) n FROM events WHERE kind='media'")["n"] - before)
        self.assertEqual(len(said), 1)
        self.assertIn("and 29 more like it", said[0]["text"])            # 30 counted; the tiny channel is not
        self.assertIn("Big one 29", said[0]["text"])                     # the most viewed is the one named

    def test_a_subject_becomes_a_discovery_only_when_several_channels_carry_it(self):
        import json
        from enterprise import worker
        from enterprise.settings import data_dir
        def vids(prefix, channel_of, multiples):
            return [{"niche": "economics", "channel": channel_of(i), "title": f"{prefix} {i}", "views": 1000,
                     "url": f"https://www.youtube.com/watch?v={prefix}{i:08d}", "multiple": m, "age_days": 20}
                    for i, m in enumerate(multiples)]
        spread = vids("aaa", lambda i: f"Channel {i % 4}", [9, 8, 7, 6] + [1] * 8)       # outliers on four channels
        single = vids("bbb", lambda i: "One Channel" if i < 4 else f"Other {i % 3}", [9, 8, 7, 6] + [1] * 8)
        rest = vids("ccc", lambda i: f"Filler {i % 5}", [1] * 80)
        (data_dir() / "media").mkdir(exist_ok=True)
        (data_dir() / "media" / "scan-2099-01-01.json").write_text(json.dumps({"economics": {"all": spread + single + rest}}))
        with db.conn() as c:
            for group, subject in ((spread, "energy"), (single, "space"), (rest, "history")):
                for v in group:
                    c.execute("INSERT OR REPLACE INTO videos (video_id, niche, channel, title, subject, first_seen) "
                              "VALUES (?,?,?,?,?,?)", (v["url"].rsplit("=", 1)[-1], "economics", v["channel"], v["title"],
                                                       subject, db.now()))
        self.assertEqual(worker.discover_subjects(), 1)
        self.assertEqual(registry.get("media-subject-energy")["stage"], "discovery")
        with self.assertRaises(LookupError):
            registry.get("media-subject-space")                          # four outliers, all from one channel
        self.assertEqual(worker.discover_subjects(), 0)                  # and it is registered once


if __name__ == "__main__":
    unittest.main()
