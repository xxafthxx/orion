"""Isolated topic-memory regressions; optional real-model automatic capture probe."""
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orion import memory, store
from orion.tools import Ctx
from orion.tools.memory import capture_note, recall, forget


class SecondBrainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for obj, key, value in ((store, 'DB_PATH', Path(self.tmp.name) / 'memory.db'),
                                (memory, '_ready', False)):
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)
        store.init()
        self.ctx = Ctx('memory-test')

    def noter(self):
        n = memory.Noter.__new__(memory.Noter)
        n.pending = []
        n.lock = threading.Lock()
        return n

    def test_complete_list_survives_reopen_and_forget(self):
        content = '\n'.join(f'- Pattern {i}: review the specific lesson from experiment {i}.' for i in range(20))
        capture_note(self.ctx, 'Successful people patterns', content)
        memory._ready = False
        row = memory.search('successful people')[0]
        self.assertIn(content, row['text'])
        self.assertIn('Pattern 19', recall(self.ctx, 'successful people'))
        forget(self.ctx, str(row['id']))
        self.assertEqual(memory.search('successful people'), [])

    def test_related_notes_are_not_overwritten(self):
        with patch.object(memory, '_replaces', side_effect=AssertionError('No speculative merging')):
            capture_note(self.ctx, 'Success patterns', '- Review failures every Friday')
            capture_note(self.ctx, 'Success patterns', '- Review successes every Monday')
            capture_note(self.ctx, 'Success patterns', '- Review failures every Friday')
        self.assertEqual(memory.count(), 2)

    def test_no_silent_truncation_or_secrets(self):
        for content in ('word ' * 800, 'My password is fake-test-value'):
            with self.assertRaises(RuntimeError):
                capture_note(self.ctx, 'Private note', content)
        self.assertEqual(memory.count(), 0)

    def test_pagination_keeps_whole_notes(self):
        for i in range(3):
            capture_note(self.ctx, f'Success topic {i}', 'A specific observation. ' * 110)
        page = recall(self.ctx, 'success')
        self.assertLess(len(page), 6000)
        self.assertIn('offset=1', page)
        self.assertIn('#2 ', recall(self.ctx, 'success', 1))

    def test_retry_keeps_exchange_and_full_reply(self):
        n = self.noter()
        n.add_exchange('Here are my observations', 'specific details ' * 100)
        with patch.object(memory, 'extract', side_effect=RuntimeError('offline')):
            self.assertEqual(n.flush(), [])
        self.assertIn('specific details ' * 99, n.pending[0])
        with patch.object(memory, 'extract', return_value=[{'text': 'Insights: keep a learning journal', 'kind': 'insight'}]):
            self.assertEqual(n.flush()[0][0], 'added')
        self.assertEqual(n.pending, [])

    def test_many_short_notes_have_next_page(self):
        for i in range(28):
            capture_note(self.ctx, f'Learning {i}', f'- Observation number {i}')
        self.assertIn('offset=25', recall(self.ctx, 'learning'))
        self.assertIn('#28 ', recall(self.ctx, 'learning', 25))
        self.assertEqual(recall(self.ctx, 'learning', 30), 'No more memories on this page.')

    def test_batch_preserves_earlier_exchanges(self):
        n = self.noter()
        n.add_exchange('first ' * 1500, 'reply')
        n.add_exchange('second ' * 1500, 'reply')
        with patch.object(memory, 'extract', return_value=[]) as extract:
            n.flush()
            self.assertTrue(extract.call_args.args[0].startswith('User: first'))
        self.assertEqual(len(n.pending), 1)

    def test_extraction_passes_full_transcript(self):
        transcript = 'First important observation\n' + 'context ' * 900
        response = SimpleNamespace(message=SimpleNamespace(content=json.dumps({'facts': []})))
        with patch.object(memory.llm, 'chat', return_value=response) as chat:
            memory.extract(transcript)
        self.assertEqual(chat.call_args.kwargs['messages'][1]['content'], transcript)


if __name__ == '__main__':
    unittest.main()
