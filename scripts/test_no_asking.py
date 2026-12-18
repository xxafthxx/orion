"""ORION does what it is asked without asking leave, never says it did what it did not, and tidies the mind map.

The sentences in the first tests are the ones from 29 Nov 2026, when "clear out the mind map" got a question, a promise
and then "I have completed the cleanup" with no tool call behind any of them.

    .venv\\Scripts\\python.exe scripts\\test_no_asking.py
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from orion import brain as brain_module, config, execution, notegraph, notetidy, store  # noqa: E402


class Words(unittest.TestCase):
    def test_a_claim_with_no_tool_behind_it_is_caught(self):
        for said in ("Understood, sir. I am cleaning up the redundant and completed notes from your mind map now.",
                     "I have completed the cleanup of the mind map.", "I removed the historical design iterations.",
                     "I will go ahead and remove these redundant and outdated entries.", "I'll remove them now.",
                     "I have started the redesign."):
            self.assertTrue(execution.action_claim(said, wide=True), said)
            self.assertFalse(execution.supported_claim(said, [], wide=True), said)
        looked, acted = ({"name": n, "ok": True, "state": "completed"} for n in ("recall", "tidy_mind_map"))
        self.assertTrue(execution.supported_claim("I removed 14 notes.", [acted], wide=True))
        self.assertFalse(execution.supported_claim("I removed 14 notes.", [looked], wide=True))
        # "Check the audit": a tool that looked is enough for a report; and answering a question is not policed.
        self.assertTrue(execution.supported_claim("I have finished the audit.", [looked], wide=True, looking=True))
        self.assertTrue(execution.supported_claim("I have finished the audit of three sites.", []))
        self.assertTrue(execution.looking("Check how the redesign is going") and not execution.looking("Clear the map"))

    def test_ordinary_talk_is_not_a_claim(self):
        for said in ("I clearly understand the request.", "I completely agree, sir.", "I can remove those for you.",
                     "Take your time, sir. I am here whenever you are ready to proceed.", "I did not find anything.",
                     "I have analyzed the mind map and our shared memories.", "I am ready to assist you."):
            self.assertFalse(execution.action_claim(said, wide=True), said)

    def test_asking_leave(self):
        for said in ("Is there anything specific you'd like me to double-check before I do?", "Shall I go ahead?",
                     "Would you like me to start the next step for the accessibility project?",
                     "Could you tell me which projects or topics you'd like me to clear out from the mind map?"):
            self.assertTrue(execution.asks_leave(said), said)
        self.assertFalse(execution.asks_leave("I removed 14 notes. They are in the archive."))

    def test_what_counts_as_an_instruction(self):
        for said in ("Clear out the mind map a little bit because there are some definitely unused or already finished",
                     "Uh, I would like you to analyze the mind map, see what kind of notes we have there, and just "
                     "remove anything that you think is not useful.", "No, just do it. Thank you. Just do it.",
                     "Can you do it?", "Show me the mind map", "Redesign lead 2 in another look.",
                     "Please, remove the notes about the poodle"):
            self.assertTrue(execution.instruction(said), said)
        for said in ("What business propositions do you have for me?", "I don't understand this idea about the...",
                     "This is about accessibility audit. I don't understand that.", "Don't remove anything yet",
                     "Uh, yeah. Okay, give me one second. Let me think about it.",
                     "No, explain me the other idea about the YouTube channel"):
            self.assertFalse(execution.instruction(said), said)
        self.assertTrue(execution.instruction("Yes.", "Would you like me to start it?"))
        self.assertFalse(execution.instruction("Yes.", "It is sunny in Sofia."))

    def test_money_is_the_exception(self):
        for said in ("Buy me that domain", "upgrade my plan", "Pay the invoice", "boost the post for ten euro"):
            self.assertTrue(execution.costs_money(said), said)
        for said in ("Clear out the mind map", "Find clients who want paid audits, in that order", "Redesign lead 2"):
            self.assertFalse(execution.costs_money(said), said)


def note(vault: Path, number: int, title: str, body: str, created: str, kind: str = "insight",
         source: str = "auto") -> str:
    folder = vault / "ORION" / ("Insights" if kind == "insight" else "Projects")
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{number:06d} - {title[:40]} - abc.md"
    path.write_text(f"---\norion_memory_id: {number}\nkind: {kind}\nsource: {source}\nverification: inferred\n"
                    f"created: {created}\nupdated: {created}\n---\n\n# {title}\n\n{body}\n\n[[ORION/Second Brain]] · "
                    f"[[ORION/{folder.name}/Index]]\n", encoding="utf-8")
    return path.relative_to(vault).as_posix()


class Tidy(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=config.DATA)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.vault = self.root / "Vault"
        self.vault.mkdir()
        for obj, name, value in [(store, "DB_PATH", self.root / "test.db"), (config, "DATA", self.root)]:
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        store.init()
        store.kv_set("mind_map_vault", str(self.vault))
        (self.vault / "Mine.md").write_text("# My own note\n\nWritten by the owner.", encoding="utf-8")
        self.old = note(self.vault, 80, "Mind Map Design Preferences", "- Wants the mind map to resemble the design "
                        "of the core.\n- Dislikes the current project connections.\n- Thoughts should interconnect.",
                        "2026-11-24 00:33")
        self.new = note(self.vault, 82, "Mindmap Design Preferences", "- Wants the mindmap to resemble the design of "
                        "the core.\n- Dislikes the current project connections.\n- Thoughts should interconnect as a "
                        "constellation.", "2026-11-24 02:11")
        self.task = note(self.vault, 12, "Alex is looking for plumbing clients in Leeds, UK", "", "2026-11-16 23:59",
                         "project")
        self.goal = note(self.vault, 71, "Goals and Aspirations", "- He wants to become successful as a developer "
                         "and entrepreneur.", "2026-11-20 10:39")
        self.poodle = note(self.vault, 42, "Aria the poodle should sit and walk better", "", "2026-11-17 00:31",
                           "project")
        (self.vault / "ORION" / "Insights" / "Index.md").write_text("# Insights\n\n[[ORION/Second Brain]]\n",
                                                                    encoding="utf-8")

    def model(self, numbers_by_title: dict):
        """A stand-in for the local model that removes the notes whose title contains one of the given words."""
        def chat(**kwargs):
            listed = kwargs["messages"][-1]["content"].splitlines()
            picks = [{"n": int(line.split(".")[0]), "reason": why} for line in listed
                     for word, why in numbers_by_title.items() if word in line]
            return SimpleNamespace(message=SimpleNamespace(content=json.dumps({"remove": picks})))
        return patch.object(notetidy.llm, "chat", chat)

    def test_only_orions_own_notes_are_candidates(self):
        titles = [n["title"] for n in notetidy.own_notes(self.vault)]
        self.assertEqual(len(titles), 5)
        self.assertNotIn("My own note", titles)
        self.assertNotIn("Insights", titles)

    def test_an_older_copy_goes_without_any_model(self):
        with patch.object(notetidy.llm, "chat", side_effect=RuntimeError("model is down")):
            picks = notetidy.choose(notetidy.own_notes(self.vault))
        self.assertEqual(list(picks), [self.old])

    def test_tidy_moves_notes_out_of_the_map_and_restore_brings_them_back(self):
        from orion.tools import Ctx
        from orion.tools.mindmap import tidy_mind_map
        before = len(notegraph.current_graph()["nodes"])
        with self.model({"plumbing": "one-off search that is over"}):
            said = tidy_mind_map(Ctx("test"))
        self.assertIn("Removed 2 of 5 notes", said)
        self.assertIn("plumbing clients", said)
        self.assertFalse((self.vault / self.old).exists())
        self.assertFalse((self.vault / self.task).exists())
        self.assertTrue((self.vault / self.new).exists() and (self.vault / self.goal).exists())
        self.assertTrue((self.vault / "Mine.md").exists())
        self.assertEqual(len(notegraph.current_graph()["nodes"]), before - 2)       # the archive is not in the map
        archived = list((self.vault / notetidy.ARCHIVE).rglob("*.md"))
        self.assertEqual(len(archived), 2)                                          # moved, not deleted
        said = tidy_mind_map(Ctx("test"), action="restore")
        self.assertIn("Put 2 notes back", said)
        self.assertTrue((self.vault / self.old).exists() and (self.vault / self.task).exists())
        self.assertEqual(len(notegraph.current_graph()["nodes"]), before)
        self.assertIn("Nothing to put back", tidy_mind_map(Ctx("test"), action="restore"))

    def test_a_topic_takes_only_what_matches(self):
        from orion.tools import Ctx
        from orion.tools.mindmap import tidy_mind_map
        with self.model({"poodle": "about the poodle"}):
            said = tidy_mind_map(Ctx("test"), topic="the poodle")
        self.assertIn("Removed 1 of 5", said)
        self.assertFalse((self.vault / self.poodle).exists())
        self.assertTrue((self.vault / self.old).exists())          # a repeat is left alone when he named a topic

    def test_a_note_he_asked_to_save_is_not_orions_to_judge(self):
        kept = note(self.vault, 72, "Success Habits", "- Intentional planning.", "2026-11-20 10:43", source="told")
        with self.model({"Success": "superseded by note 3 and 4", "plumbing": "over; see note 12"}):
            picks = notetidy.choose(notetidy.own_notes(self.vault))
        self.assertNotIn(kept, picks)
        self.assertEqual(picks[self.task], "over; see a later note")

    def test_one_tidy_never_takes_more_than_half(self):
        with self.model({"2026": "everything"}):
            picks = notetidy.choose(notetidy.own_notes(self.vault))
        self.assertEqual(len(picks), 2)

    def test_nothing_stale_is_said_plainly(self):
        from orion.tools import Ctx
        from orion.tools.mindmap import tidy_mind_map
        (self.vault / self.old).unlink()
        with self.model({}):
            self.assertIn("Nothing removed", tidy_mind_map(Ctx("test")))


class FakeStream(list):
    def close(self):
        pass


def reply(text="", calls=()):
    made = [SimpleNamespace(function=SimpleNamespace(name=n, arguments=a)) for n, a in calls]
    return SimpleNamespace(done=True, done_reason="stop", message=SimpleNamespace(content=text, tool_calls=made))


class Turn(unittest.TestCase):
    """The turn loop with a scripted model: what reaches the owner's ears, and which tools really ran."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=config.DATA)
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        for obj, name, value in [(store, "DB_PATH", root / "test.db"), (config, "DATA", root), (config, "TEST", True)]:
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        store.init()
        self.spoken, self.ran = [], []
        self.b = brain_module.Brain.__new__(brain_module.Brain)
        self.b.messages, self.b.turn_replies, self.b.recalled = [], [], ""
        import threading
        self.b.cancel, self.b._control_lock = threading.Event(), threading.RLock()
        self.b._pending_choice = self.b._pending_control = self.b._dispatch_choice = self.b._selected_choice = None
        for target, name, value in [
                (brain_module.tts, "speak", lambda words, *a, **k: self.spoken.append(words)),
                (brain_module.hub, "emit", lambda *a, **k: None), (brain_module.hub, "feed_line", lambda *a, **k: None),
                (brain_module.store, "add_chat", lambda *a, **k: None),
                (brain_module.memory, "relevant_block", lambda *a, **k: "")]:
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

        def run_tool(name, args):
            self.ran.append((name, args))
            self.b._turn_receipts.append({"name": name, "ok": True,
                                          "state": "accepted" if name == "develop_orion" else "completed", "id": "t1"})
            return ("Started in the background (task t1). You will get the result when it finishes."
                    if name == "develop_orion" else "Removed 14 of 55 notes from the mind map; 41 remain.")
        self.b._run_tool = run_tool

    def turn(self, said: str, script: list, before: str = ""):
        """Run one turn. `script` is what the model answers, in order; a dict is a structured (JSON) answer."""
        answers = list(script)

        def chat(**kwargs):
            answer = answers.pop(0)
            if isinstance(answer, dict):
                return SimpleNamespace(message=SimpleNamespace(content=json.dumps(answer), tool_calls=None))
            return FakeStream([answer]) if kwargs.get("stream") else answer
        if before:
            self.b.messages.append({"role": "assistant", "content": before})
        self.b.messages.append({"role": "user", "content": said})
        self.b.last_user = said
        with patch.object(brain_module.llm, "chat", chat), patch.object(brain_module, "live_context",
                                                                         lambda *a: {"role": "system", "content": ""}):
            self.b._turn()
        self.assertEqual(answers, [], "the model was asked fewer times than scripted")
        return " ".join(self.spoken)

    def test_a_question_instead_of_acting_is_not_heard_and_the_tool_runs(self):
        heard = self.turn("Clear out the mind map a little bit", [
            reply("Could you tell me which projects you'd like me to clear out from the mind map?"),
            reply(calls=[("tidy_mind_map", {})]),
            reply("I removed fourteen of fifty-five notes; they are in the archive.")])
        self.assertEqual([n for n, _ in self.ran], ["tidy_mind_map"])
        self.assertNotIn("Could you tell me", heard)
        self.assertIn("fourteen", heard)

    def test_a_false_done_is_not_heard_and_the_tool_is_found_for_it(self):
        heard = self.turn("No, just do it. Thank you. Just do it.", [
            reply("Understood, sir. I am cleaning up the redundant notes from your mind map now."),
            reply("I have completed the cleanup of the mind map."),
            {"tool": "tidy_mind_map"},                                     # asked outright which tool does it
            reply(calls=[("tidy_mind_map", {})]),                          # ...and for its arguments
            reply("I removed fourteen notes; they are in the archive.")],
            before="I will remove these. Is there anything you'd like me to double-check before I do?")
        self.assertEqual([n for n, _ in self.ran], ["tidy_mind_map"])
        self.assertNotIn("cleaning up", heard)
        self.assertNotIn("completed the cleanup", heard)
        self.assertIn("fourteen", heard)

    def test_with_no_tool_for_it_orion_builds_the_ability_and_keeps_the_request(self):
        heard = self.turn("Remove the duplicate photos from my holiday folder", [
            reply("Would you like me to look into how that could be done?"),
            reply("I have removed the duplicates."),
            {"tool": "none"}])
        self.assertEqual([n for n, _ in self.ran], ["develop_orion"])
        self.assertIn("holiday folder", self.ran[0][1]["request"])
        self.assertIn("building", heard)
        self.assertNotIn("Would you like", heard)
        kept = json.loads(store.kv_get(brain_module.FOLLOW_UP))
        self.assertEqual(kept["text"], "Remove the duplicate photos from my holiday folder")

    def test_money_still_gets_a_question(self):
        heard = self.turn("Buy the domain orion-studio.com", [
            reply("That costs about twelve euro a year. Shall I go ahead?")])
        self.assertEqual(self.ran, [])
        self.assertIn("Shall I go ahead", heard)

    def test_a_question_from_him_may_still_end_with_an_offer(self):
        heard = self.turn("What business propositions do you have for me?", [
            reply("Three, sir. Would you like me to start the first?")])
        self.assertEqual(self.ran, [])
        self.assertIn("Would you like me to start", heard)

    def test_after_the_update_the_request_is_carried_out_once_and_never_rebuilt(self):
        self.b._resumed = True
        heard = self.turn("Remove the duplicate photos from my holiday folder", [
            reply("I have removed the duplicates."), reply("I removed them."), {"tool": "none"}])
        self.assertEqual(self.ran, [])                                     # no second self-development
        self.assertIn("still cannot", heard)


if __name__ == "__main__":
    unittest.main(verbosity=1)
