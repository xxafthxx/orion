"""Read-only graph, bounded parsing, tool behavior and real HTTP security regressions."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from orion import config, notegraph, security, store
from orion.server import app
from orion.tools import Ctx
from orion.tools.mindmap import mind_map


class MindMapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=config.DATA)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.vault = self.root / 'Vault'
        self.vault.mkdir()
        for obj, name, value in [(store, 'DB_PATH', self.root / 'test.db'), (config, 'DATA', self.root),
                                 (security, '_key', None)]:
            p = patch.object(obj, name, value)
            p.start()
            self.addCleanup(p.stop)
        store.init()

    def note(self, name, text):
        path = self.vault / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def test_wiki_markdown_embeds_aliases_headings_and_dedup(self):
        self.note('Home.md', '[[Ideas/Blue#Heading|Label]] ![[Ideas/Blue]] [Blue](Ideas/Blue.md) '
                  '[Red](Ideas/Red%20idea.md) [[Missing]] https://example.com')
        self.note('Ideas/Blue.md', '[[Home]]')
        self.note('Ideas/Red idea.md', '[Home](../Home.md)')
        graph = notegraph.read_graph(str(self.vault))
        self.assertEqual(len(graph['nodes']), 3)
        self.assertEqual(len(graph['edges']), 2)
        self.assertEqual(graph['unresolved'], 1)
        self.assertIn('obsidian://open?path=', graph['nodes'][0]['uri'])
        self.assertNotIn(' ', graph['nodes'][0]['uri'])

    def test_no_false_links_from_code_comments_attachments_or_outside(self):
        self.note('Home.md', '```md\n[[Other]]\n```\n`[[Other]]`\n<!-- [[Other]] -->\n'
                  '%% [[Other]] %%\n[[photo.png]] [web](https://example.com) [[../../Other]]')
        self.note('Other.md', 'Text')
        self.assertEqual(notegraph.read_graph(str(self.vault))['edges'], [])

    def test_ambiguous_titles_not_invented_and_relative_link_resolves(self):
        self.note('Home.md', '[[Same]]')
        self.note('A/Same.md', '[[Same]] [neighbor](../B/Same.md)')
        self.note('B/Same.md', '')
        graph = notegraph.read_graph(str(self.vault))
        self.assertEqual(graph['unresolved'], 1)
        self.assertEqual(graph['edges'], [{'source': 'A/Same.md', 'target': 'B/Same.md'}])

    def test_limits_hidden_files_and_read_only(self):
        self.note('Home.md', '[[Other]]')
        self.note('Other.md', 'Content')
        self.note('.obsidian/private.md', 'Hidden')
        before = {p: p.read_bytes() for p in self.vault.rglob('*.md')}
        with patch.object(notegraph, 'MAX_NOTES', 1):
            graph = notegraph.read_graph(str(self.vault))
        self.assertEqual(len(graph['nodes']), 1)
        self.assertTrue(graph['warnings'])
        self.assertEqual(before, {p: p.read_bytes() for p in self.vault.rglob('*.md')})
        with patch.object(notegraph, 'MAX_BYTES', 2):
            self.assertEqual(notegraph.read_graph(str(self.vault))['nodes'], [])

    def test_configure_status_refresh_and_bad_path_preserves_selection(self):
        self.note('One.md', '')
        with patch.object(config, 'TEST', True):
            result = mind_map(Ctx('test'), str(self.vault), 'open')
        self.assertIn('1 notes and 0 connections', result)
        self.assertNotIn('Opened', result)
        self.note('Two.md', '[[One]]')
        self.assertEqual(len(notegraph.current_graph()['edges']), 1)
        with self.assertRaises(RuntimeError):
            mind_map(Ctx('test'), str(self.root / 'missing'))
        self.assertEqual(notegraph.vault_path(), str(self.vault))

    def test_open_and_close_drive_the_hud_core_not_a_window(self):
        from orion.hub import hub
        with patch.object(config, 'TEST', False), patch.object(hub, 'clients', {object()}),                 patch.object(hub, 'emit') as emit, patch('orion.tools.windows.open_in_chrome') as opener:
            result = mind_map(Ctx('test'))
            closed = mind_map(Ctx('test'), action='close')
        self.assertIn('Example only', result)
        self.assertIn('inside the core', result)
        opener.assert_not_called()
        mapped = [c.kwargs['action'] for c in emit.call_args_list if c.args[0] == 'mind_map']
        self.assertEqual(mapped, ['open', 'close'])
        self.assertIn('Closed', closed)
        self.assertNotIn(security.access_key(), result)
        with patch.object(config, 'TEST', False), patch.object(hub, 'clients', set()):
            with self.assertRaises(RuntimeError):
                mind_map(Ctx('test'))

    def test_http_auth_and_no_arbitrary_path_parameter(self):
        client = TestClient(app, base_url='http://127.0.0.1:8790', client=('127.0.0.1', 1234))
        self.addCleanup(client.close)
        self.assertEqual(client.get('/api/mind-map').status_code, 401)
        response = client.post('/api/session', headers={'X-Orion-Setup': security.access_key(),
                                                       'Origin': 'http://127.0.0.1:8790'})
        self.assertEqual(response.status_code, 204)
        result = client.get('/api/mind-map?path=C:/')
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json()['demo'])
        self.assertEqual(result.headers['cache-control'], 'no-store')
        self.assertEqual(client.get('/api/mind-map', headers={'host': 'evil.example'}).status_code, 403)


if __name__ == '__main__':
    unittest.main()
