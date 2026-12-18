"""Run the unmodified self-test and retain the complete real assistant reply for review."""
import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import ask, selftest

original = ask.ask


async def inspect_reply(*args, **kwargs):
    result = await original(*args, **kwargs)
    print('GALAXY LIVE: ' + json.dumps(result, ensure_ascii=False, default=str), flush=True)
    assert any(t['name'] == 'mind_map' and t['ok'] for t in result['tools']), result
    reply = ' '.join(r['text'] for r in result['replies']).lower()
    assert 'pan' in reply and ('drag' in reply or 'mouse' in reply), reply
    return result


if __name__ == '__main__':
    with patch.object(ask, 'ask', inspect_reply):
        sys.exit(selftest.main())
