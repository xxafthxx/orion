"""Prove implicit discussion capture with the configured real model and an isolated database."""
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orion import memory, store
from orion.tools import Ctx
from orion.tools.memory import recall


def main():
    with tempfile.TemporaryDirectory(prefix='orion-note-probe-') as folder:
        with patch.object(store, 'DB_PATH', Path(folder) / 'probe.db'), patch.object(memory, '_ready', False):
            store.init()
            facts = memory.extract(
                'Alex: I have noticed three behavior patterns in successful people: they protect morning focus, '
                'seek honest feedback, and review mistakes every Friday. The Friday review matters because '
                'it stops repeated mistakes. These are the patterns I want to apply in my own life.\n'
                'ORION: We could also add daily cold showers.\n'
                'Alex: No, cold showers are not one of my observations.')
            for fact in facts:
                status, row = memory.add(fact['text'], fact.get('kind', 'fact'))
                assert status in ('added', 'kept'), row
            result = recall(Ctx('live-note-probe'), 'successful people behavior patterns')
            print(result, flush=True)
            for point in ('morning', 'feedback', 'Friday'):
                assert point.lower() in result.lower(), f'Missing point: {point}'
            assert any(f.get('kind') == 'insight' for f in facts), 'No topic note captured'
            print('PASS: real-model implicit capture retained all three points and is retrievable.', flush=True)


if __name__ == '__main__':
    main()
