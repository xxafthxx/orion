"""ORION choosing its own engineer, handing a job over, the local coding method, incidents and worked examples.

No model, no provider and no real data: usage numbers, engineers and the quick self-test are faked, and every
record file lives in a temporary folder.
"""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from orion import engineers, execution, incidents, localcoding, localworker, playbooks, router, selection
from orion.tools import Ctx

ALL_READY = {"claude": (True, ""), "codex": (True, ""), "local": (True, "")}
MINDMAP = ("We need to make it so the mindmap looks a bit more like the design of the core, also I somehow dont like "
           "the connections of the projects. The big idea of this is to interconnect connected thoughts with this "
           "constellation. You can decide either to do it in the style of the core or make it like a galaxy.")


def windows(five, week):
    future = int(time.time()) + 3600
    return {"windows": {"5-hour": {"pct": five, "resets": future}, "weekly": {"pct": week, "resets": future}}}


class Records(unittest.TestCase):
    """Temporary record files, and the 'real running ORION' guard switched on."""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name).resolve()
        for target, name in ((router, "ledger_path"), (incidents, "path"), (playbooks, "path")):
            p = patch.object(target, name, return_value=self.root / f"{target.__name__.split('.')[-1]}.jsonl")
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(router, "live", return_value=True)
        p.start()
        self.addCleanup(p.stop)
        self.usage = {"claude": windows(10, 10), "codex": windows(10, 10)}
        p = patch.object(engineers, "usage", side_effect=lambda name: self.usage.get(name))
        p.start()
        self.addCleanup(p.stop)

    def plan(self, request, priority="", ready=None):
        return router.plan("develop", request, None, priority, available=ready or ALL_READY)


class RouterTests(Records):
    def test_size_reads_the_request(self):
        self.assertEqual(router.size_of("Fix the typo in the greeting label")[0], "small")
        self.assertEqual(router.size_of("Redesign the whole architecture of the memory pipeline and rewrite it "
                                        "from scratch, also add a new system for tests, and then migrate the data")[0], "large")
        size, visual, _ = router.size_of(MINDMAP)
        self.assertIn(size, ("medium", "large"))
        self.assertTrue(visual)

    def test_wrapped_request_is_sized_by_the_owners_sentence(self):
        wrapped = ("User's complete instruction (authoritative):\nFix the typo in the label\n\nORION's task brief "
                   "(must respect the user's instruction):\nCurrent instruction:\nFix the typo\nRecent user context:\n"
                   + "redesign the whole architecture " * 50)
        self.assertEqual(router.core_request(wrapped), "Fix the typo in the label")
        self.assertEqual(router.size_of(wrapped)[0], "small")

    def test_small_job_goes_to_the_free_local_model_first(self):
        route = self.plan("Fix the typo in the greeting label")
        self.assertEqual(route.order[0], "local")
        self.assertEqual(set(route.order), {"local", "claude", "codex"})
        self.assertEqual(route.planner, "")
        self.assertIn("local coding model", route.say())

    def test_large_job_goes_to_a_cloud_engineer_and_keeps_local_last(self):
        route = self.plan("Redesign the whole HUD architecture and rewrite the animation pipeline from scratch")
        self.assertIn(route.order[0], ("claude", "codex"))
        self.assertEqual(route.order[-1], "local")

    def test_priority_changes_the_order(self):
        small = "Fix the typo in the greeting label, it is urgent, everything is broken"
        self.assertEqual(router.priority_of(small), "high")
        self.assertEqual(self.plan(small).order[0], "claude")
        relaxed = self.plan("Redesign the whole HUD from scratch, no rush, low priority")
        self.assertEqual(relaxed.priority, "low")
        self.assertEqual(relaxed.order[0], "local")
        self.assertEqual(self.plan("Fix the label", priority="high").priority, "high")

    def test_a_plan_without_room_is_left_out_with_the_reason(self):
        self.usage["claude"] = windows(5, 99)
        route = self.plan("Redesign the whole HUD architecture and rewrite the animation pipeline from scratch")
        self.assertNotIn("claude", route.order)
        self.assertEqual(route.order[0], "codex")
        self.assertIn("weekly limit has 1% left", route.skipped["claude"])
        self.assertIn("Not used: Claude Code", route.say())

    def test_high_priority_spends_the_reserve_but_not_what_is_not_there(self):
        self.usage["claude"] = windows(85, 10)          # 15% left; a large job needs about 18%
        self.usage["codex"] = windows(75, 10)           # 25% left: fits with no reserve, not with 10% kept back
        text = "Redesign the whole HUD architecture and rewrite the animation pipeline from scratch"
        self.assertEqual(self.plan(text).order, ["local"])
        self.assertEqual(self.plan(text, "high").order[0], "codex")

    def test_expired_window_counts_as_empty(self):
        past = int(time.time()) - 60
        self.usage["claude"] = {"windows": {"weekly": {"pct": 99, "resets": past}}}
        self.assertEqual(router.usage_snapshot("claude"), {"weekly": 0.0})

    def test_record_teaches_ability_and_cost(self):
        self.assertGreaterEqual(router.ability("local", "small"), 0.5)
        for _ in range(4):
            router.record("local", "develop", "small", False, 600, reason="tests failed")
        self.assertLess(router.ability("local", "small"), 0.5)
        self.assertNotEqual(self.plan("Fix the typo in the greeting label").order[0], "local")
        self.assertEqual(router.cost("codex", "medium"), router.COST["medium"])
        router.record("codex", "develop", "medium", True, 900, {"5-hour": 10, "weekly": 40}, {"5-hour": 24, "weekly": 43})
        router.record("codex", "develop", "medium", True, 900, {"5-hour": 30, "weekly": 43}, {"5-hour": 42, "weekly": 45})
        self.assertEqual(router.cost("codex", "medium"), 13.0)
        self.assertEqual(router.cost("codex", "medium", "weekly"), 2.5)

    def test_nothing_is_recorded_outside_the_running_service(self):
        with patch.object(router, "live", return_value=False):
            router.record("local", "develop", "small", True, 1)
            self.assertEqual(incidents.record("tool_error", "x"), "")
        self.assertEqual(router.history(), [])
        self.assertEqual(incidents.recent(), [])

    def test_local_on_a_bigger_job_gets_a_cloud_plan(self):
        route = self.plan("Add a settings panel with three options and also store them, no rush")
        self.assertEqual(route.order[0], "local")
        self.assertIn(route.planner, ("claude", "codex"))
        self.assertTrue(route.demote("local", "tests failed twice"))
        self.assertNotIn("local", route.order)
        self.assertFalse(router.Route(["local"]).demote("local", "x"))


class HandOverTests(Records):
    def job_ctx(self, order):
        ctx = Mock()
        ctx.task.job.route = router.Route(list(order), "small")
        ctx.task.job.choice = selection.Choice("auto")
        ctx.task.job.__dict__["usage_start"] = {}
        return ctx

    def test_failure_of_orions_choice_hands_the_work_to_the_next_engineer(self):
        ctx = self.job_ctx(["local", "codex"])
        local = Mock(side_effect=RuntimeError("Local coding did not pass verification"))
        codex = Mock(return_value=("done", ["a.py"]))
        with patch.object(engineers, "RUNNERS", {"local": local, "codex": codex}), \
                patch.object(engineers, "cooldown", return_value=None), patch.object(engineers, "codex_usage"), \
                patch.object(engineers, "selected_model", return_value=""), patch.object(engineers.hub, "emit"), \
                patch.object(engineers.codestream, "emit"), patch("orion.jobstore.save"):
            text, files, who = engineers.run(ctx, "task", ".", "full", "develop", "auto")
        self.assertEqual((text, who), ("done", engineers.LABELS["codex"]))
        self.assertIn("could not finish it", codex.call_args.args[1])
        self.assertEqual(ctx.task.job.route.order, ["codex"])
        self.assertEqual([r["engineer"] for r in router.history()], ["local"])
        self.assertFalse(router.history()[0]["ok"])

    def test_failure_of_the_owners_choice_is_not_handed_over(self):
        ctx = self.job_ctx(["local", "codex"])
        local = Mock(side_effect=RuntimeError("Local coding did not pass verification"))
        codex = Mock()
        with patch.object(engineers, "RUNNERS", {"local": local, "codex": codex}), \
                patch.object(engineers, "cooldown", return_value=None), patch.object(engineers.hub, "emit"), \
                patch.object(engineers, "selected_model", return_value=""), \
                patch.object(engineers.codestream, "emit"), patch("orion.jobstore.save"):
            with self.assertRaises(RuntimeError):
                engineers.run(ctx, "task", ".", "full", "develop", "local")
        codex.assert_not_called()

    def test_a_plan_used_up_since_routing_is_skipped(self):
        ctx = self.job_ctx(["codex", "local"])
        self.usage["codex"] = windows(99, 10)
        codex, local = Mock(), Mock(return_value=("done", []))
        with patch.object(engineers, "RUNNERS", {"local": local, "codex": codex}), \
                patch.object(engineers, "cooldown", return_value=None), patch.object(engineers.hub, "emit"), \
                patch.object(engineers, "selected_model", return_value=""), \
                patch.object(engineers.codestream, "emit"), patch("orion.jobstore.save"):
            self.assertEqual(engineers.run(ctx, "task", ".", "full", "develop", "auto")[2], engineers.LABELS["local"])
        codex.assert_not_called()


class IndependentReviewTests(Records):
    """A local change to ORION is read by a cloud engineer before it lands."""

    def review(self, runners, route=True):
        from orion.tools import claude_code
        job = Mock()
        job.route = router.Route(["local", "codex", "claude"], "small") if route else None
        with patch.object(engineers, "RUNNERS", runners), patch.object(engineers, "cooldown", return_value=None), \
                patch.object(engineers, "set_cooldown") as cooled:
            self.cooled = cooled
            return claude_code.independent_review(Mock(), job, self.root, "Rename one button")

    def test_reject_becomes_a_failed_check_with_the_objections(self):
        codex = Mock(return_value=("REJECT\n1. ui/index.html: unrequested change; revert it.", []))
        self.usage["claude"] = windows(50, 10)          # Codex has more room, so Codex reviews
        with self.assertRaisesRegex(RuntimeError, "rejected the change:\nREJECT\n1. ui/index.html"):
            self.review({"codex": codex, "claude": Mock()})
        self.assertEqual(codex.call_args.args[3], "read")
        self.assertIn("Rename one button", codex.call_args.args[1])

    def test_approve_is_reported_and_the_roomier_plan_reviews(self):
        self.usage["codex"] = windows(70, 10)
        claude, codex = Mock(return_value=("APPROVE", [])), Mock()
        self.assertIn("approved by Claude Code", self.review({"codex": codex, "claude": claude}))
        codex.assert_not_called()

    def test_unreachable_reviewer_is_said_not_hidden(self):
        limited = Mock(side_effect=engineers.Limit("usage limit", engineers.datetime.now()))
        broken = Mock(side_effect=RuntimeError("workspace routing discovery failed"))
        text = self.review({"codex": limited, "claude": broken})
        self.assertIn("Not independently reviewed", text)
        self.cooled.assert_called_once()

    def test_owners_own_choice_of_local_uses_no_other_provider(self):
        codex = Mock()
        self.assertIn("you chose the local model yourself", self.review({"codex": codex}, route=False))
        codex.assert_not_called()


class TimeLimitTests(unittest.TestCase):
    """From the failed mind map job of 24 Nov 2026: Codex picked by a comparison, then Claude killed at 20 minutes
    during its last test with the redesign finished and 92 minutes of job budget left."""

    def test_provider_named_as_a_comparison_is_not_a_choice(self):
        said = ("You can decide either to do it in the style of the core a bit OR make it like the CHATGPT Astra "
                "galaxy thing.")
        self.assertIsNone(selection.explicit(said))
        self.assertIsNone(selection.explicit("make it look like ChatGPT"))
        self.assertEqual(selection.explicit("make it like the Claude app, use Codex").engineer, "codex")
        self.assertEqual(selection.explicit("ask claude to make it like the chatgpt ui").engineer, "claude")
        self.assertEqual(selection.explicit("Ask ChatGPT to build a site").engineer, "codex")

    def test_worker_gets_the_jobs_remaining_time_not_twenty_minutes(self):
        ctx = Mock()
        ctx.task.job.budget.snapshot.return_value = {"remaining_seconds": 5540.0}
        self.assertEqual(engineers.worker_timeout(ctx), 5400.0)          # capped at 90 minutes
        ctx.task.job.budget.snapshot.return_value = {"remaining_seconds": 700.0}
        self.assertEqual(engineers.worker_timeout(ctx), 700.0)
        ctx.task.job = None
        self.assertEqual(engineers.worker_timeout(ctx), 1200.0)          # a consultation, no job

    def test_work_of_a_worker_stopped_at_its_limit_is_checked_and_applied(self):
        from orion import config, control
        from orion.tools import TASKS, Tool, task_begin
        from orion.tools import claude_code as cc, selfcare
        for target in ("orion.hub.hub.emit", "orion.hub.hub.feed_line"):
            p = patch(target)
            p.start()
            self.addCleanup(p.stop)
        TASKS.clear()
        self.addCleanup(TASKS.clear)
        task = task_begin("5678abcd", Tool("develop_orion", "test", lambda: None, background=True), "test")
        ctx = Ctx(task.id)
        values = {}
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "source.py").write_text("old")
            (root / ".gitignore").write_text("data/\n.env\n")

            def cut_off(*args, **kwargs):
                (Path(args[2]) / "source.py").write_text("finished redesign")
                task.engineer = "claude"
                raise TimeoutError("Worker exceeded its 5400 second limit and was stopped.")

            with patch.object(config, "ROOT", root), control.use(ctx.token), \
                    patch.object(cc.store, "kv_get", side_effect=values.get), \
                    patch.object(cc.store, "kv_set", side_effect=lambda k, v: values.__setitem__(k, v)), \
                    patch.object(cc, "_show"), patch.object(engineers, "run", side_effect=cut_off) as worker, \
                    patch.object(cc, "selftest", return_value={"ok": True, "passed": 44}), \
                    patch.object(selfcare, "restart"), patch.object(engineers, "heads_up", return_value=""):
                result = cc.develop_orion(ctx, "Redesign the mind map", engineer="claude")
            self.assertEqual((root / "source.py").read_text(), "finished redesign")
            self.assertEqual(worker.call_count, 1)
            self.assertIn("Source applied by Claude Code after 44", result)
            self.assertIn("stopped at its time limit", result)

    def test_a_worker_stopped_before_changing_anything_still_fails(self):
        from orion import config, control
        from orion.tools import TASKS, Tool, task_begin
        from orion.tools import claude_code as cc, selfcare
        for target in ("orion.hub.hub.emit", "orion.hub.hub.feed_line"):
            p = patch(target)
            p.start()
            self.addCleanup(p.stop)
        TASKS.clear()
        self.addCleanup(TASKS.clear)
        task = task_begin("9abc5678", Tool("develop_orion", "test", lambda: None, background=True), "test")
        ctx = Ctx(task.id)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            (root / "source.py").write_text("old")
            with patch.object(config, "ROOT", root), control.use(ctx.token), \
                    patch.object(cc.store, "kv_get", return_value=None), patch.object(cc.store, "kv_set"), \
                    patch.object(engineers, "run", side_effect=TimeoutError("Worker exceeded its limit")), \
                    patch.object(selfcare, "restart"), patch.object(engineers, "heads_up", return_value=""):
                with self.assertRaisesRegex(RuntimeError, "exceeded its limit.*rolled back"):
                    cc.develop_orion(ctx, "Redesign the mind map", engineer="claude")
            self.assertEqual((root / "source.py").read_text(), "old")


class CopyCleanupTests(Records):
    """Old isolated copies are swept; anything a job may still need, or that is young, stays."""

    def make(self, name, age_hours, readonly=False):
        import os
        import stat
        folder = self.root / name
        (folder / "sub").mkdir(parents=True)
        file = folder / "sub" / "pack.idx"
        file.write_text("x", encoding="utf-8")
        if readonly:
            os.chmod(file, stat.S_IREAD)
        then = time.time() - age_hours * 3600
        os.utime(folder, (then, then))
        return folder

    def test_only_old_unneeded_copies_are_deleted(self):
        from orion import isolation
        old = self.make("orion-selfdev-old", 30, readonly=True)
        young = self.make("orion-selfdev-young", 1)
        needed = self.make("orion-selfdev-needed", 300)
        other = self.make("some-other-folder", 300)
        self.assertEqual(isolation.cleanup({str(needed), ""}, 6, folder=self.root), (1, 2))
        self.assertFalse(old.exists())
        self.assertTrue(young.exists() and needed.exists() and other.exists())

    def test_needed_copies_are_running_last_applied_and_recent_failures(self):
        from orion.tools import claude_code
        now = time.time()
        saved = [{"workspace": "C:/t/orion-selfdev-done", "status": "done", "updated": now},
                 {"workspace": "C:/t/orion-selfdev-failed", "status": "failed", "updated": now - 86400},
                 {"workspace": "C:/t/orion-selfdev-oldfail", "status": "cancelled", "updated": now - 30 * 86400},
                 {"workspace": "", "status": "failed", "updated": now}]
        running = Mock(finished=None)
        running.job.workspace = "C:/t/orion-selfdev-running"
        with patch("orion.jobstore.list_saved", return_value=saved), \
                patch.object(claude_code.store, "kv_get", return_value=json.dumps({"checkout": "C:/t/orion-selfdev-last"})), \
                patch.dict("orion.tools.TASKS", {"a": running, "b": Mock(finished=1.0)}, clear=True):
            keep = claude_code.needed_copies(now)
        self.assertEqual(keep, {"C:/t/orion-selfdev-running", "C:/t/orion-selfdev-last", "C:/t/orion-selfdev-failed"})

    def test_tests_and_test_copies_never_sweep(self):
        from orion import isolation
        from orion.tools import claude_code
        with patch.object(router, "live", return_value=False), patch.object(isolation, "cleanup") as cleanup:
            claude_code.sweep_copies()
        cleanup.assert_not_called()


class LocalMethodTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name).resolve()
        (self.root / "orion").mkdir()
        (self.root / "orion" / "greet.py").write_text("def greet(name):\n    return 'Hello ' + name\n\n\nclass Door:\n    pass\n",
                                                      encoding="utf-8")
        (self.root / "ui").mkdir()
        (self.root / "ui" / "app.js").write_text("export function start() {\n  return 1;\n}\n", encoding="utf-8")

    def act(self, request, read=None, access="edit"):
        base = {"path": "", "content": "", "old": "", "line": 1, "summary": ""}
        return localworker.action(self.root, {**base, **request}, access, read if read is not None else set(), set())

    def test_search_and_outline_find_code_without_paging(self):
        found = self.act({"action": "search", "content": "hello"})
        self.assertEqual(found["matches"], ["orion/greet.py:2: return 'Hello ' + name"])
        self.assertEqual(self.act({"action": "search", "content": "nothing-like-this"})["matches"], [])
        outline = self.act({"action": "outline", "path": "orion/greet.py"})["outline"]
        self.assertEqual(outline, ["1: def greet(name):", "5: class Door:"])
        self.assertIn("1: export function start() {", self.act({"action": "outline", "path": "ui/app.js"})["outline"])

    def test_an_edit_that_breaks_a_working_file_is_refused_and_not_written(self):
        path = self.root / "orion" / "greet.py"
        before = path.read_text(encoding="utf-8")
        read = localworker.ReadState()
        self.act({"action": "read", "path": "orion/greet.py"}, read)
        with self.assertRaisesRegex(ValueError, "REFUSED, file unchanged.*line 2"):
            self.act({"action": "replace", "path": "orion/greet.py", "old": "return 'Hello ' + name",
                      "content": "return ('Hello ' + name"}, read)
        self.assertEqual(path.read_text(encoding="utf-8"), before)
        done = self.act({"action": "replace", "path": "orion/greet.py", "old": "'Hello '", "content": "'Hi '"}, read)
        self.assertEqual(done["syntax"], "ok")

    def test_javascript_and_new_files_are_checked_too(self):
        if not localworker.shutil.which("node"):
            self.skipTest("node not installed")
        read = localworker.ReadState()
        self.act({"action": "read", "path": "ui/app.js"}, read)
        with self.assertRaisesRegex(ValueError, "REFUSED"):
            self.act({"action": "replace", "path": "ui/app.js", "old": "return 1;", "content": "return (1;"}, read)
        fresh = self.act({"action": "write", "path": "orion/new.py", "content": "def broken(:\n"})
        self.assertIn("does not parse yet", fresh["warning"])

    def test_writes_are_remembered_for_undo(self):
        undo = {}
        marker = localcoding._UNDO.set(undo)
        try:
            read = localworker.ReadState()
            self.act({"action": "read", "path": "orion/greet.py"}, read)
            self.act({"action": "replace", "path": "orion/greet.py", "old": "'Hello '", "content": "'Hi '"}, read)
            self.act({"action": "write", "path": "orion/extra.py", "content": "X = 1\n"})
        finally:
            localcoding._UNDO.reset(marker)
        self.assertEqual(sorted(p.name for p in undo), ["extra.py", "greet.py"])
        localcoding.restore(undo)
        self.assertIn("'Hello '", (self.root / "orion" / "greet.py").read_text(encoding="utf-8"))
        self.assertFalse((self.root / "orion" / "extra.py").exists())

    def test_failing_step_is_undone_replanned_and_the_job_still_finishes(self):
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "selftest.py").write_text("", encoding="utf-8")
        target = self.root / "orion" / "greet.py"
        original = target.read_bytes()
        prompts = []

        def worker(ctx, task, cwd, access, key, fresh):
            prompts.append(task)
            if access == "read":
                if "READ ONLY REPLAN" in task:
                    return "1. Update greet in orion/greet.py with the safe approach.", []
                if "READ ONLY REVIEW" in task:
                    return "COMPLETE", []
                return "1. Update greet in orion/greet.py the risky way.", []
            undo = localcoding._UNDO.get()
            undo.setdefault(target, target.read_bytes())
            target.write_text("RISKY\n" if "risky way" in task.split("CURRENT WORK UNIT")[-1] else "SAFE\n", encoding="utf-8")
            return "edited", ["greet.py"]

        def checks(ctx, root):
            text = target.read_text(encoding="utf-8")
            return {"brain continuity": "AssertionError: 3 != 1"} if text == "RISKY\n" else {}

        ctx = Mock()
        with patch.object(localcoding, "quick_failures", side_effect=checks), \
                patch.object(localcoding, "diff_text", return_value="diff"), \
                patch.object(playbooks, "similar", return_value=""):
            report, touched = localcoding.run(ctx, "Change the greeting", str(self.root), "full", "k", True, worker)
        self.assertEqual(target.read_text(encoding="utf-8"), "SAFE\n")
        self.assertEqual(touched, ["greet.py"])
        repair = next(p for p in prompts if "REPAIR ONLY" in p)
        self.assertIn("AssertionError: 3 != 1", repair)
        self.assertTrue(any("PROJECT MAP" in p and "orion/greet.py (6)" in p for p in prompts))
        self.assertTrue(any("FAILED its checks and was undone" in p for p in prompts))
        self.assertNotEqual(original, target.read_bytes())

    def test_unfinished_steps_fail_the_attempt_instead_of_reporting_done(self):
        (self.root / "scripts").mkdir()
        (self.root / "scripts" / "selftest.py").write_text("", encoding="utf-8")
        target = self.root / "orion" / "greet.py"
        original = target.read_bytes()

        def worker(ctx, task, cwd, access, key, fresh):
            if access == "read":
                return "no numbered plan here", []
            localcoding._UNDO.get() is not None and localcoding._UNDO.get().setdefault(target, target.read_bytes())
            target.write_text("BROKEN\n", encoding="utf-8")
            return "edited", ["greet.py"]

        def checks(ctx, root):
            return {"brain continuity": "boom"} if target.read_text(encoding="utf-8") == "BROKEN\n" else {}

        with patch.object(localcoding, "quick_failures", side_effect=checks), \
                patch.object(localcoding, "diff_text", return_value="diff"), \
                patch.object(playbooks, "similar", return_value=""):
            with self.assertRaisesRegex(RuntimeError, "did not pass verification"):
                localcoding.run(Mock(), "Change the greeting", str(self.root), "full", "k", True, worker)

    def test_delegated_plan_is_used_and_a_failed_delegate_falls_back(self):
        calls = []

        def worker(ctx, task, cwd, access, key, fresh):
            calls.append((access, task))
            return ("1. Local plan step.", []) if access == "read" else ("edited", [])

        with patch.object(localcoding, "verify", return_value=[]):
            localcoding.run(Mock(), "Build it", str(self.root), "edit", "k", True, worker,
                            planner=lambda prompt: "1. Cloud step in orion/greet.py.\n2. Second cloud step.")
            self.assertEqual([a for a, _ in calls], ["edit", "edit"])
            self.assertIn("Cloud step in orion/greet.py", calls[0][1])
            calls.clear()
            localcoding.run(Mock(), "Build it", str(self.root), "edit", "k", True, worker,
                            planner=Mock(side_effect=RuntimeError("usage limit")))
            self.assertEqual([a for a, _ in calls], ["read", "edit"])

    def test_reading_the_same_range_a_third_time_is_refused(self):
        """From the real trial of 24 Nov 2026: the model cycled coin.py, brain.py, __init__.py four times."""
        def reply(action, **extra):
            return Mock(message=Mock(content=json.dumps(
                {"action": action, "path": "", "content": "", "old": "", "line": 1, "summary": "", **extra})))
        cycle = [reply("read", path="orion/greet.py"), reply("read", path="ui/app.js")] * 3
        seen = []

        def chat(**kwargs):
            seen.append(kwargs["messages"][-1]["content"])
            return (cycle + [reply("done", summary="ok")])[len(seen) - 1]

        with patch.object(localworker.llm, "chat", side_effect=chat), \
                patch("orion.engineers.selected_model", return_value="m"):
            localworker.run(Mock(), "Look around", str(self.root), "read", "k", True)
        self.assertNotIn("already read", " ".join(seen[:5]))
        self.assertIn("already read orion/greet.py from line 1 twice", seen[5])
        self.assertIn("read ui/app.js lines 1-3 of 3", seen[4])

    def test_oversized_brief_keeps_the_instruction_and_the_current_step(self):
        replies = iter([json.dumps({"action": "done", "path": "", "content": "", "old": "", "line": 1, "summary": "ok"})])
        sent = {}

        def chat(**kwargs):
            sent.update(kwargs)
            return Mock(message=Mock(content=next(replies)))

        task = "HEAD-OF-BRIEF " + "x" * 80000 + " CURRENT WORK UNIT 2/3: edit greet"
        ctx = Mock()
        with patch.object(localworker.llm, "chat", side_effect=chat), \
                patch("orion.engineers.selected_model", return_value="m"):
            localworker.run(ctx, task, str(self.root), "edit", "k", True)
        user = sent["messages"][1]["content"]
        self.assertIn("HEAD-OF-BRIEF", user)
        self.assertIn("CURRENT WORK UNIT 2/3: edit greet", user)
        self.assertLess(len(user), 32000)                 # a third of the 32k-token window, not all of it


class IncidentAndExampleTests(Records):
    def test_incident_is_kept_listed_and_turned_into_a_repair_brief(self):
        first = incidents.record("tool_error", "Tool web_search failed: timeout", "Traceback ...\nTimeoutError",
                                 said="search for flights", check=False)
        second = incidents.record("no_action", "The model described an action instead of calling a tool.", check=False)
        self.assertEqual([r["id"] for r in incidents.recent()], [second, first])
        self.assertEqual(incidents.get("last")["id"], second)
        text = incidents.brief(incidents.get(first))
        for part in ("Tool web_search failed", "search for flights", "TimeoutError", "regression test that fails"):
            self.assertIn(part, text)
        incidents.update(second, fixed=True)
        self.assertEqual(incidents.get("last")["id"], first)
        self.assertIsNone(incidents.get("ffffff"))

    def test_failed_turn_runs_the_quick_self_test_once(self):
        ran = threading.Event()
        with patch("orion.tools.claude_code.selftest", side_effect=lambda **k: ran.set() or {"ok": True, "passed": 42}), \
                patch.object(incidents, "_last_check", 0.0):
            first = incidents.record("turn_error", "A turn failed: boom", "trace")
            self.assertTrue(ran.wait(5))
            for _ in range(50):
                if incidents.get(first).get("selftest"):
                    break
                time.sleep(0.05)
            self.assertIn("passed (42 checks)", incidents.get(first)["selftest"])
            ran.clear()
            incidents.record("turn_error", "A turn failed again", "trace")
            self.assertFalse(ran.wait(0.3))

    def test_repair_phrases(self):
        self.assertEqual(execution.incident_fix("fix that error"), "last")
        self.assertEqual(execution.incident_fix("Please repair incident a1b2c3"), "a1b2c3")
        self.assertEqual(execution.incident_fix("fix the kitchen light problem"), "")
        self.assertEqual(execution.incident_fix("why did that fail"), "")
        self.assertTrue(execution.self_development(MINDMAP))
        self.assertFalse(execution.self_development("Add a note to the mind map about the design meeting"))
        self.assertFalse(execution.self_development("open the mind map"))

    def test_closest_finished_change_becomes_the_worked_example(self):
        rows = [{"request": "Make the poodle wag its tail", "engineer": "Codex (ChatGPT)", "files": ["ui/js/poodle.js"],
                 "stat": " ui/js/poodle.js | 12 +", "diff": "+ wag()"},
                {"request": "Redesign the mind map constellation", "engineer": "Claude Code",
                 "files": ["ui/js/mindmap.js"], "stat": " ui/js/mindmap.js | 40 +", "diff": "+ constellation()"}]
        playbooks.path().write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
        example = playbooks.similar("Change the mind map so the constellation links related notes")
        self.assertIn("constellation()", example)
        self.assertIn("Claude Code", example)
        self.assertEqual(playbooks.similar("Order a pizza"), "")


def run_checks():
    result = unittest.TestResult()
    for case in (RouterTests, HandOverTests, IndependentReviewTests, TimeLimitTests, CopyCleanupTests, LocalMethodTests,
                 IncidentAndExampleTests):
        unittest.defaultTestLoader.loadTestsFromTestCase(case).run(result)
    if not result.wasSuccessful():
        raise AssertionError("\n".join(detail for _, detail in result.failures + result.errors))
    return f"{result.testsRun} routing, hand-over, local-method and incident checks passed"


if __name__ == "__main__":
    print(run_checks())
