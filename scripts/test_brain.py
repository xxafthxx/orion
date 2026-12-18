"""Deterministic turn tests: no model, audio, tools or database writes."""
import threading
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from orion import brain


def chunk(text="", reason="stop", calls=None, done=True):
    return NS(message=NS(content=text, tool_calls=calls), done=done, done_reason=reason)


def call(name="example"):
    return NS(function=NS(name=name, arguments={}))


class BrainTests(unittest.TestCase):
    def setUp(self):
        self.b = brain.Brain.__new__(brain.Brain)
        self.b.messages = [{"role": "user", "content": "Compare both options; keep the budget under 100."}]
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

    def run_streams(self, *streams):
        with patch.object(brain.llm, "chat", side_effect=[iter(s) for s in streams]) as model:
            self.b._turn()
        return model

    def test_continuation_keeps_reply_and_sentence(self):
        model = self.run_streams([chunk("The answer is", "length")], [chunk(" complete.")])
        self.assertEqual(self.b.turn_replies, ["The answer is complete."])
        self.speech.assert_called_once_with("The answer is complete.", unittest.mock.ANY, [])      # [] = no gestures timed in it
        finals = [c.kwargs for c in self.events.call_args_list if c.args == ("reply",) and c.kwargs['final']]
        self.assertEqual(len(finals), 1)
        self.assertFalse(finals[0]['error'])
        self.assertEqual(model.call_args_list[1].kwargs['tools'], [])
        self.assertEqual(len(self.b.messages), 2)  # synthetic continuation is not a user mission

    def test_repeated_limit_reports_unfinished(self):
        model = self.run_streams(*[[chunk("More ", "length")] for _ in range(3)])
        self.assertEqual(model.call_count, 3)
        self.assertIn("not fully answered", self.b.turn_replies[-1])

    def test_broken_stream_and_empty_reply_are_not_success(self):
        for stream in ([chunk("Partial", None, done=False)], [chunk()]):
            with self.subTest(stream=stream):
                self.run_streams(stream)
                self.assertIn("not fully answered", self.b.turn_replies[-1])

    def test_truncated_tool_arguments_never_execute(self):
        self.run_streams([chunk(reason="length", calls=[call()])])
        self.b._run_tool.assert_not_called()
        self.assertNotIn("tool_calls", self.b.messages[-1])

    def test_budget_gets_final_summary(self):
        with patch.object(brain, "MAX_STEPS", 2):
            model = self.run_streams([chunk(calls=[call()])], [chunk(calls=[call()])],
                                     [chunk("Two checks passed; the remaining work is unfinished.")])
        self.assertEqual(self.b._run_tool.call_count, 2)
        self.assertEqual(model.call_args.kwargs['tools'], [])
        self.assertIn("unfinished", self.b.turn_replies[-1])

    def test_final_summary_continuation_keeps_budget_instruction(self):
        with patch.object(brain, "MAX_STEPS", 1):
            model = self.run_streams([chunk(calls=[call()])], [chunk("Verified", "length")],
                                     [chunk(" result; remaining work is unfinished.")])
        context = model.call_args.kwargs['messages']
        self.assertTrue(any('budget for this turn is exhausted' in m['content'] for m in context))
        self.assertEqual(self.b._run_tool.call_count, 1)

    def test_cancel_between_tools(self):
        def first(*args):
            self.b.cancel.set()
            return "First finished"
        self.b._run_tool.side_effect = first
        self.run_streams([chunk(calls=[call(), call()])])
        self.assertEqual(self.b._run_tool.call_count, 1)
        self.assertEqual(self.b.messages[-1]['content'], "Cancelled before execution.")

    def test_cancel_stream_closes_without_tools(self):
        closed = []
        def stream():
            try:
                yield chunk("Starting ", None, done=False)
                self.b.cancel.set()
                yield chunk(calls=[call()])
            finally:
                closed.append(True)
        with patch.object(brain.llm, "chat", return_value=stream()):
            self.b._turn()
        self.assertEqual(closed, [True])
        self.b._run_tool.assert_not_called()
        self.speech.assert_not_called()

    def test_music_receipt_is_acknowledged_without_second_model_call(self):
        self.b._run_tool.return_value = "Started in the background (task music-example)."
        model = self.run_streams([chunk(calls=[call("produce_music")])])
        self.assertEqual(model.call_count, 1)
        self.assertIn("Music Studio has started", self.b.turn_replies[0])
        self.assertTrue(any(event.args == ("reply",) and event.kwargs["final"]
                            for event in self.events.call_args_list))

    def test_long_exchange_keeps_original_request(self):
        original = self.b.messages[0]
        for _ in range(20):
            self.b.messages.extend([{'role': 'assistant', 'content': '', 'tool_calls': []},
                                    {'role': 'tool', 'content': 'result'}])
        self.assertEqual(self.b._context()[1], original)
        self.b.messages.append({'role': 'user', 'content': '[SYSTEM EVENT, not typed by the user] Finished'})
        self.assertEqual(self.b._context()[1], original)

    def test_history_starts_at_whole_exchange(self):
        self.b.messages = [{'role': role, 'content': str(i)} for i in range(20)
                           for role in ('user', 'assistant', 'tool', 'assistant')]
        ctx = self.b._context()
        self.assertEqual(ctx[1]['role'], 'user')
        self.assertEqual(len(ctx), 29)


def run_checks():
    result = unittest.TestResult()
    unittest.defaultTestLoader.loadTestsFromTestCase(BrainTests).run(result)
    if not result.wasSuccessful():
        raise AssertionError("\n".join(detail for _, detail in result.failures + result.errors))
    return f"{result.testsRun} brain continuity checks passed"


class WindowTests(unittest.TestCase):
    """The conversation sent to the model has to fit what is left of its window after the instructions and tools."""

    def brain_with(self, messages, room):
        b = brain.Brain.__new__(brain.Brain)
        b.messages = messages
        self.enterContext(patch.object(brain, "room_for_talk", return_value=room))
        return b

    def test_old_exchanges_go_first_and_the_current_request_stays(self):
        talk = []
        for n in range(6):
            talk += [{"role": "user", "content": f"Question {n}: " + "word " * 120}, {"role": "assistant", "content": "Answer. " * 80}]
        talk.append({"role": "user", "content": "Redesign ER Constructions."})
        b = self.brain_with(talk, room=900)
        kept = b._within(talk)
        self.assertEqual(kept[-1]["content"], "Redesign ER Constructions.")
        self.assertEqual(kept[0]["role"], "user")                                   # whole exchanges, never half of one
        self.assertLess(len(kept), len(talk))
        self.assertLessEqual(sum(b._cost(m) for m in kept), 900)
        self.assertEqual(b._within(talk[-1:]), talk[-1:])                           # with plenty of room nothing is touched
        self.assertEqual(len(self.brain_with(talk, room=100000)._within(talk)), len(talk))

    def test_one_request_with_long_results_is_shortened_not_refused(self):
        turn = [{"role": "user", "content": "Audit these."}] + [{"role": "tool", "tool_name": "audit_site", "content": "finding " * 700} for _ in range(4)]
        b = self.brain_with(turn, room=1500)
        kept = b._within(turn)
        self.assertEqual(len(kept), 5)
        self.assertIn("[shortened", kept[1]["content"])
        self.assertEqual(turn[1]["content"], "finding " * 700)                      # the stored conversation is not altered

    def test_cyrillic_is_counted_dearer_and_errors_end_at_a_word(self):
        self.assertGreater(brain.tokens_in("Ремонт на покриви в София" * 10), brain.tokens_in("Roof repairs in the city." * 10) * 1.5)
        refused = RuntimeError("the prompt is longer than the context length currently available to the model; shorten the prompt, "
                               "adjust the context length in settings, or use a model with a larger context window (status code: 400)")
        self.assertTrue(brain.too_long(refused))
        self.assertFalse(brain.too_long(RuntimeError("connection refused")))
        said = brain.in_brief(refused)
        self.assertTrue(said.endswith("…") and not said.endswith(" a…"))
        self.assertEqual(brain.in_brief(RuntimeError("Short and whole.")), "Short and whole.")

    def test_a_refused_turn_keeps_only_the_request_in_hand(self):
        b = brain.Brain.__new__(brain.Brain)
        b.messages = [{"role": "user", "content": "Old question"}, {"role": "assistant", "content": "Old answer"},
                      {"role": "user", "content": "[SYSTEM EVENT, not typed by the user] a job finished"},
                      {"role": "user", "content": "Redesign ER Constructions."}, {"role": "assistant", "content": "", "tool_calls": [{"function": {"name": "redesign_site", "arguments": {}}}]}]
        b._forget_older()
        self.assertEqual([m["content"] for m in b.messages], ["Redesign ER Constructions.", ""])


if __name__ == '__main__':
    print(run_checks())
