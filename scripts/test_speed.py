"""Speed regressions: a cache-stable prompt prefix and sentence-by-sentence speech. No model, audio or database."""
import threading
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from orion import brain
from scripts.test_brain import call, chunk


class PromptCacheTests(unittest.TestCase):
    def test_system_prompt_has_no_clock_and_is_stable(self):
        first = brain.system_prompt()
        with patch.object(brain, "datetime") as clock:
            clock.now.return_value = datetime(2030, 1, 2, 3, 4)
            later = brain.system_prompt()
        self.assertEqual(first, later)
        self.assertNotIn(f"{datetime.now():%H:%M}", first)

    def test_changing_facts_go_in_a_trailing_message(self):
        with patch.object(brain, "running_jobs", return_value=" Running: build job."):
            live = brain.live_context("\nRemembered: sister Mila.")
        self.assertEqual(live["role"], "system")
        for part in (f"{datetime.now():%d %B %Y}", "Running: build job.", "sister Mila"):
            self.assertIn(part, live["content"])

    def test_context_system_message_excludes_memories_and_jobs(self):
        b = brain.Brain.__new__(brain.Brain)
        b.messages = [{"role": "user", "content": "Hello"}]
        b.recalled = "\nRemembered: sister Mila."
        with patch.object(brain, "running_jobs", return_value=" Running: build job."):
            system = b._context()[0]["content"]
        self.assertEqual(system, brain.system_prompt())


class LiveSpeechTests(unittest.TestCase):
    def setUp(self):
        self.b = brain.Brain.__new__(brain.Brain)
        self.b.messages = [{"role": "user", "content": "Tell me about the weather and the plan."}]
        self.b.cancel = threading.Event()
        self.b.recalled = ""
        self.b.turn_replies = []
        self.b._run_tool = Mock(return_value="Verified result")
        for target in ("tts.speak", "store.add_chat", "hub.emit", "schemas", "running_jobs", "system_prompt"):
            p = patch("orion.brain." + target)
            mock = p.start()
            self.addCleanup(p.stop)
            if target in ("running_jobs", "system_prompt"):
                mock.return_value = ""
        self.speech = brain.tts.speak
        self.events = brain.hub.emit

    def spoken(self):
        return [c.args[0] for c in self.speech.call_args_list]

    def test_first_sentence_is_spoken_before_the_reply_finishes(self):
        heard_before_end = []

        def stream():
            yield chunk("It will be sunny all afternoon. ", None, done=False)
            yield chunk("The plan stays", None, done=False)
            heard_before_end.extend(self.spoken())
            yield chunk(" the same for tomorrow.")
        with patch.object(brain.llm, "chat", return_value=stream()):
            self.b._turn()
        self.assertEqual(heard_before_end, ["It will be sunny all afternoon."])
        self.assertEqual(self.spoken(), ["It will be sunny all afternoon.", "The plan stays the same for tomorrow."])
        self.assertEqual(self.b.turn_replies, ["It will be sunny all afternoon. The plan stays the same for tomorrow."])
        partial = [c.kwargs for c in self.events.call_args_list if c.args == ("reply",) and not c.kwargs["final"]]
        self.assertEqual(partial[0]["text"], "It will be sunny all afternoon.")

    def test_short_fragments_merge_with_the_next_sentence(self):
        with patch.object(brain.llm, "chat", return_value=iter([
                chunk("Sure. ", None, done=False), chunk("The weather looks fine today. ", None, done=False),
                chunk("Anything else?")])):
            self.b._turn()
        self.assertEqual(self.spoken()[0], "Sure. The weather looks fine today.")

    def test_unsupported_action_claim_is_never_spoken_live(self):
        streams = [[chunk("Here is the situation now. ", None, done=False),
                    chunk("I have started the build for you. ", None, done=False), chunk("It runs in the background.")],
                   [chunk("No build was started; I need your go-ahead first.")]]
        with patch.object(brain.llm, "chat", side_effect=[iter(s) for s in streams]):
            self.b._turn()
        words = " ".join(self.spoken())
        self.assertNotIn("started the build", words)
        self.assertIn("Here is the situation now.", words)

    def test_rejected_answer_is_not_retyped_or_repeated(self):
        """24 Nov 2026: three rejected attempts rewound one bubble and spoke the same opening three times."""
        attempt = [chunk("Here is the situation now. ", None, done=False),
                   chunk("The mind map can follow the core. ", None, done=False),
                   chunk("I have started the redesign for you.")]
        with patch.object(brain.llm, "chat", side_effect=[iter(attempt) for _ in range(3)]):
            self.b._turn()
        self.assertEqual(self.spoken().count("Here is the situation now."), 1)
        self.assertNotIn("started the redesign", " ".join(self.spoken()))
        shown: dict = {}
        closed = set()
        for c in self.events.call_args_list:
            if c.args != ("reply",):
                continue
            rid, text = c.kwargs["id"], c.kwargs["text"]
            self.assertNotIn(rid, closed, "a finished bubble was written again")
            self.assertGreaterEqual(len(text), len(shown.get(rid, "")), "a bubble lost text it had already shown")
            shown[rid] = text
            if c.kwargs["final"]:
                closed.add(rid)
        self.assertEqual(self.b.turn_replies, ["No action was started. My model did not produce a valid tool request."])

    def test_spoken_preamble_before_a_tool_call_is_closed(self):
        streams = [[chunk("Let me look that up properly. ", None, done=False), chunk(calls=[call("web_search")])],
                   [chunk("The result is verified.")]]
        with patch.object(brain.llm, "chat", side_effect=[iter(s) for s in streams]):
            self.b._turn()
        self.b._run_tool.assert_called_once()
        finals = [c.kwargs["text"] for c in self.events.call_args_list if c.args == ("reply",) and c.kwargs["final"]]
        self.assertEqual(finals, ["Let me look that up properly.", "The result is verified."])
        self.assertEqual(self.spoken(), ["Let me look that up properly.", "The result is verified."])

    def test_live_context_is_the_last_message_sent(self):
        with patch.object(brain.llm, "chat", return_value=iter([chunk("Fine.")])) as model:
            self.b._turn()
        sent = model.call_args.kwargs["messages"]
        self.assertTrue(sent[-1]["content"].startswith("Live context"))


def run_checks():
    result = unittest.TestResult()
    for case in (PromptCacheTests, LiveSpeechTests):
        unittest.defaultTestLoader.loadTestsFromTestCase(case).run(result)
    if not result.wasSuccessful():
        raise AssertionError("\n".join(detail for _, detail in result.failures + result.errors))
    return f"{result.testsRun} prompt-cache and live-speech checks passed"


if __name__ == "__main__":
    print(run_checks())
