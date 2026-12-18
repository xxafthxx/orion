"""Opt-in isolated Codex resume probe; spends a small amount of the selected Codex account usage."""
import json
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch
from orion import coding, config, engineers, selection, store
from orion.tools import Ctx, TASKS, Tool, task_begin


def main():
    with tempfile.TemporaryDirectory(prefix='orion-codex-resume-') as folder:
        root = Path(folder)
        with patch.object(config, 'DATA', root/'data'), patch.object(store, 'DB_PATH', root/'store.db'):
            store.init()
            node = 'probe123'
            task = task_begin(node, Tool('ask_claude_code', 'resume probe', lambda: None), 'isolated probe')
            job = coding.CodingJob(Ctx(node),
                'Create resume-proof.txt in this folder. It must contain ORIGINAL_REQUIREMENT. '
                'Only write that file; do not access other projects or launch services.',
                'isolated resume probe', str(root), 'codex')
            job.revisions.append('Also include CORRECTION_RETAINED on its own line.')
            results, errors = [], []
            def action(current):
                if current.attempt == 1:
                    current.observe('Pending acceptance: resume-proof.txt must also contain CHECKPOINT_RETAINED.')
                    raise selection.ChoiceRequired('Simulated usage-limit interruption before the live Codex attempt')
                return engineers.run(current.ctx, current.brief() +
                    '\nFor this isolated probe, satisfy the pending acceptance check recorded above.',
                    str(root), 'edit', 'task', 'codex', 'resume-probe', True)
            def run():
                try: results.append(job.run(action))
                except Exception as exc: errors.append(str(exc))
            worker = threading.Thread(target=run)
            worker.start()
            try:
                deadline = time.monotonic()+10
                while not job.paused and time.monotonic()<deadline: time.sleep(.02)
                if not job.paused: raise RuntimeError('Probe did not pause')
                job.change('resume')
                worker.join(120)
                if worker.is_alive(): raise RuntimeError('Live Codex probe did not finish in 120 seconds')
                if errors: raise RuntimeError('; '.join(errors))
                text = (root/'resume-proof.txt').read_text(encoding='utf-8')
                for marker in ('ORIGINAL_REQUIREMENT', 'CORRECTION_RETAINED', 'CHECKPOINT_RETAINED'):
                    if marker not in text: raise AssertionError('Missing '+marker)
                print(json.dumps({'ok': True, 'provider': job.choice.engineer,
                    'model': job.models.get('codex') or 'configured/CLI default',
                    'attempts': job.attempt, 'proof': text, 'report': results[0][0]}, ensure_ascii=True))
            finally:
                job.token.cancel(); worker.join(15)
                TASKS.pop(node, None)


if __name__ == '__main__': main()
