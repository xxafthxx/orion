"""Isolated export regressions; no access to the owner's vault."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orion import config, memory, notegraph, obsidian, store
from orion.tools import Ctx
from orion.tools.memory import capture_note

REAL_VAULT_PATH = obsidian.vault_path


class ObsidianTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=config.ROOT / 'data')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'vault'
        self.root.mkdir()
        for obj, name, value in ((store, 'DB_PATH', Path(self.tmp.name) / 'test.db'),
                                 (memory, '_ready', False), (config, 'TEST', False)):
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = patch.object(obsidian, 'vault_path', return_value=self.root)
        p.start()
        self.addCleanup(p.stop)
        store.init()

    def notes(self):
        return list(self.root.glob('ORION/*/* - *.md'))

    def test_capture_complete_markdown_and_graph(self):
        reply = capture_note(Ctx('test'), '../Focus: planning?', '- Protect mornings\n- Review every Friday')
        self.assertIn('up to date', reply)
        self.assertEqual(len(self.notes()), 1)
        text = self.notes()[0].read_text(encoding='utf-8')
        self.assertIn('- Review every Friday', text)
        self.assertIn('verification: user_stated', text)
        self.assertTrue(notegraph.read_graph(str(self.root))['edges'])

    def test_duplicate_and_user_edits_preserved(self):
        memory.add('A detailed observation about focused mornings', 'insight')
        path = self.notes()[0]
        path.write_text('Owner edited this note', encoding='utf-8')
        memory.add('A detailed observation about focused mornings', 'insight')
        self.assertEqual(len(self.notes()), 1)
        self.assertEqual(path.read_text(), 'Owner edited this note')

    def test_unavailable_vault_retry_after_restart(self):
        self.root.rmdir()
        status, row = memory.add('Retry the detailed project plan next Friday', 'plan')
        self.assertEqual(status, 'added')
        self.assertEqual(row['obsidian']['pending'], 1)
        memory._ready = False
        self.root.mkdir()
        self.assertEqual(obsidian.sync()['written'], 1)
        self.assertEqual(obsidian.sync()['written'], 0)

    def test_updates_preserve_prior_version(self):
        memory.add('The project launch is planned for Monday', 'project')
        with patch.object(memory, '_replaces', return_value=True):
            status, _ = memory.add('The project launch is planned for Friday', 'project')
        self.assertEqual(status, 'updated')
        self.assertEqual(len(self.notes()), 2)

    def test_implicit_noter_exports(self):
        n = memory.Noter.__new__(memory.Noter)
        n.pending = []
        n.lock = threading.Lock()
        n.add_exchange('We should plan a Friday review', 'Agreed')
        with patch.object(memory, 'extract', return_value=[{'text': 'Plan: review progress every Friday', 'kind': 'plan'}]):
            n.flush()
        self.assertEqual(len(self.notes()), 1)

    def test_secrets_and_test_rows_not_exported(self):
        memory.add('My password is a dummy value', 'insight')
        memory.add('A private testing observation', 'insight', source='test')
        self.assertEqual(self.notes(), [])

    def test_conflicting_file_is_preserved_and_reported(self):
        memory.add('Preserve the owners written observations', 'insight')
        path = self.notes()[0]
        path.write_text('Independent owner content', encoding='utf-8')
        with store.conn() as c:
            c.execute("DELETE FROM kv WHERE k LIKE 'obsidian:%'")
        self.assertEqual(obsidian.sync()['pending'], 1)
        self.assertEqual(path.read_text(), 'Independent owner content')

    def test_test_mode_vault_is_local(self):
        with patch.object(config, 'TEST', True):
            self.assertEqual(REAL_VAULT_PATH().parent, Path(store.DB_PATH).parent)


if __name__ == '__main__':
    unittest.main()
