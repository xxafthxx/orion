"""Real-model implicit capture through Noter, with physical Markdown and graph assertions."""
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from orion import config, memory, notegraph, obsidian, store


def main():
    with tempfile.TemporaryDirectory(dir=config.ROOT / 'data') as folder:
        root = Path(folder)
        vault = root / 'vault'
        vault.mkdir()
        with patch.object(store, 'DB_PATH', root / 'probe.db'), patch.object(memory, '_ready', False), \
                patch.object(obsidian, 'vault_path', return_value=vault):
            store.init()
            noter = memory.Noter.__new__(memory.Noter)
            noter.lock = threading.Lock()
            noter.pending = []
            noter.add_exchange('I have noticed that protecting my mornings for focused work helps me finish projects. '
                               'I plan to review progress every Friday so I can avoid repeating mistakes.',
                               'That gives you focused work time and a weekly chance to learn.')
            rows = noter.flush()
            assert rows, 'The real model captured no memories'
            files = list(vault.glob('ORION/*/* - *.md'))
            text = '\n'.join(p.read_text(encoding='utf-8') for p in files)
            assert 'morning' in text.lower() and 'friday' in text.lower(), text
            assert notegraph.read_graph(str(vault))['edges']
            print(text, flush=True)
            print('PASS: real-model implicit capture wrote Markdown with morning focus, Friday review and graph links.',
                  flush=True)


if __name__ == '__main__':
    main()
