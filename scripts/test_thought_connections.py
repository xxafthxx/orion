"""The constellation distinguishes generated filing links from relationships between thoughts."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from orion import config, notegraph


class ThoughtConnections(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=config.ROOT / 'data')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def note(self, path, content):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding='utf-8')
        return path

    def hubs(self):
        self.note('ORION/Second Brain.md', '# Second Brain\n\n[[ORION/Insights/Index]]\n'
                  '[[ORION/Projects/Index]]\n[[ORION/Plans/Index]]\n')
        for folder in ('Insights', 'Projects', 'Plans'):
            self.note(f'ORION/{folder}/Index.md', f'# {folder}\n\n[[ORION/Second Brain]]\n')

    def export(self, number, kind, title, body):
        folder = {'insight': 'Insights', 'project': 'Projects', 'plan': 'Plans'}[kind]
        return self.note(f'ORION/{folder}/{number:06d} - filename - 0123456789abcdef.md',
                         f'---\norion_memory_id: {number}\nkind: {kind}\nsource: user\n'
                         f'verification: user_stated\n---\n\n# {title}\n\n{body}\n\n'
                         f'[[ORION/Second Brain]] \u00b7 [[ORION/{folder}/Index]]\n')

    def graph(self):
        return notegraph.read_graph(str(self.root))

    def edge(self, graph, a, b):
        return next(e for e in graph['edges'] if {e['source'], e['target']} == {a, b})

    def test_exported_filing_links_are_retained_and_identified(self):
        self.hubs()
        thought = self.export(1, 'project', 'Telescope', 'Infrared imaging')
        graph = self.graph()
        self.assertEqual(len(graph['edges']), 5)
        self.assertTrue(all(e.get('kind') == 'navigation' for e in graph['edges']))
        self.assertEqual(sum(bool(n.get('navigation')) for n in graph['nodes']), 4)
        self.assertFalse(next(n for n in graph['nodes'] if n['id'] == thought).get('navigation'))
        self.assertEqual(graph['unresolved'], 0)

    def test_related_thoughts_connect_across_project_and_insight_folders(self):
        self.hubs()
        a = self.export(1, 'project', 'Observatory', 'Telescope infrared calibration instruments')
        b = self.export(2, 'insight', 'Stargazing', 'Telescope infrared calibration imaging')
        self.export(3, 'plan', 'Cooking', 'Dinner recipes spinach potatoes')
        graph = self.graph()
        self.assertEqual(len(graph['suggested_edges']), 1)
        edge = graph['suggested_edges'][0]
        self.assertEqual({edge['source'], edge['target']}, {a, b})
        self.assertIn('Shared terms:', edge['reason'])
        self.assertIn('telescope', edge['reason'])

    def test_folder_and_export_metadata_do_not_imply_related_thoughts(self):
        self.hubs()
        self.export(1, 'project', 'Observatory', 'Infrared telescope optics')
        self.export(2, 'project', 'Bakery', 'Sourdough fermentation bread')
        graph = self.graph()
        self.assertEqual(graph['suggested_edges'], [])

    def test_authored_link_in_thought_takes_precedence_over_footer(self):
        self.hubs()
        thought = self.export(1, 'project', 'Navigation design', 'Discuss [[ORION/Second Brain]] intentionally.')
        graph = self.graph()
        self.assertNotIn('kind', self.edge(graph, thought, 'ORION/Second Brain.md'))
        self.assertEqual(self.edge(graph, thought, 'ORION/Projects/Index.md')['kind'], 'navigation')

    def test_code_example_does_not_promote_a_filing_link(self):
        self.hubs()
        thought = self.export(1, 'project', 'Syntax', '```md\n[[ORION/Second Brain]]\n```')
        self.assertEqual(self.edge(self.graph(), thought, 'ORION/Second Brain.md')['kind'], 'navigation')

    def test_ordinary_index_and_user_edited_hub_are_real_notes(self):
        self.note('Projects/Index.md', '# Project thoughts\n\n[[Other]]')
        self.note('Other.md', 'Owner-written thought')
        self.note('ORION/Projects/Index.md', '# Projects\n\n[[ORION/Second Brain]]\n\nMy research observations')
        self.note('ORION/Second Brain.md', '# My second brain\n\nCustom content')
        graph = self.graph()
        self.assertFalse(any(n.get('navigation') for n in graph['nodes']))
        self.assertTrue(all('kind' not in e for e in graph['edges']))

    def test_export_display_is_readable_without_changing_identity_or_files(self):
        self.hubs()
        thought = self.export(1, 'insight', 'Useful thought', '- First insight\n- Second insight')
        before = {p: p.read_bytes() for p in self.root.rglob('*.md')}
        node = next(n for n in self.graph()['nodes'] if n['id'] == thought)
        self.assertEqual(node['title'], 'Useful thought')
        self.assertEqual(node['preview'], '# Useful thought\n\n- First insight\n- Second insight')
        self.assertTrue(node['uri'].startswith('obsidian://open?path='))
        self.assertIn('0123456789abcdef.md', node['uri'])
        self.assertEqual(before, {p: p.read_bytes() for p in self.root.rglob('*.md')})

    def test_similar_footer_in_non_export_stays_authored(self):
        self.hubs()
        thought = self.note('ORION/Projects/Handwritten.md', '# My title\n\n'
                            '[[ORION/Second Brain]] \u00b7 [[ORION/Projects/Index]]\n')
        graph = self.graph()
        self.assertNotIn('kind', self.edge(graph, thought, 'ORION/Second Brain.md'))
        self.assertEqual(next(n for n in graph['nodes'] if n['id'] == thought)['title'], 'Handwritten')

    def test_authored_reciprocal_edge_wins_even_at_connection_cap(self):
        self.note('ORION/Projects/Index.md', '# Projects\n\n[[ORION/Second Brain]]\n')
        self.note('ORION/Second Brain.md', '# Custom brain\n\n[[ORION/Projects/Index]]')
        with patch.object(notegraph, 'MAX_LINKS', 1):
            graph = self.graph()
        self.assertEqual(graph['edges'], [{'source': 'ORION/Projects/Index.md', 'target': 'ORION/Second Brain.md'}])


if __name__ == '__main__':
    unittest.main()
