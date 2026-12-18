"""Additive checks for explainable, bounded local relationship discovery."""
import unittest
from orion.notegraph import suggested_connections


class CoreConnections(unittest.TestCase):
    def test_tags_and_explicit_precedence(self):
        notes = {'a': '#astronomy', 'b': '---\ntags: [astronomy]\n---\n', 'c': '#cooking'}
        edges = suggested_connections(notes, set())
        self.assertEqual([(e['source'], e['target']) for e in edges], [('a', 'b')])
        self.assertIn('astronomy', edges[0]['reason'])
        self.assertEqual(suggested_connections(notes, {('a', 'b')}), [])

    def test_distinctive_content_not_generic_or_code(self):
        notes = {'a': 'orbital telescope infrared calibration', 'b': 'infrared telescope orbital imaging',
                 'c': 'cooking recipes dinner', 'd': 'project notes ideas', 'e': 'project notes ideas',
                 'f': '```md\n#astronomy\n```', 'g': '#astronomy'}
        edges = suggested_connections(notes, set())
        self.assertEqual([(e['source'], e['target']) for e in edges], [('a', 'b')])
        self.assertIn('Shared terms:', edges[0]['reason'])

    def test_hub_cap_determinism_and_no_self_edges(self):
        notes = {str(i): '#shared' for i in range(30)}
        edges = suggested_connections(notes, set())
        self.assertEqual(edges, suggested_connections(dict(reversed(list(notes.items()))), set()))
        for n in notes:
            self.assertLessEqual(sum(n in (e['source'], e['target']) for e in edges), 3)
        self.assertTrue(all(e['source'] != e['target'] for e in edges))


if __name__ == '__main__':
    unittest.main()
