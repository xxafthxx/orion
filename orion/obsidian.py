"""One-way, retryable exports of captured notes. Never overwrite a user's Markdown."""
from __future__ import annotations

import hashlib
import logging
import os
import re
import stat
import tempfile
import threading
from pathlib import Path

from . import config, store

log = logging.getLogger(__name__)
_lock = threading.Lock()
FOLDERS = {'insight': 'Insights', 'project': 'Projects', 'plan': 'Plans'}


def _publish(path: Path, content: str) -> None:
    """Publish a complete file atomically, without replacing an existing destination."""
    fd, temporary = tempfile.mkstemp(prefix='.orion-', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.link(temporary, path)  # Exclusive even if a file appeared after our existence check.
    finally:
        Path(temporary).unlink(missing_ok=True)


def vault_path() -> Path:
    # Private assistants and regression databases must never write into the owner's vault.
    if config.TEST or Path(store.DB_PATH).resolve() != config.DB_PATH.resolve():
        return Path(store.DB_PATH).parent / 'obsidian-test-vault'
    return Path(config.get('obsidian.vault') or str(config.DATA / 'vault'))


def sync() -> dict:
    """Reconcile durable memory with append-only files; retries survive process restarts."""
    from . import memory
    if not config.get('obsidian.enabled', True):
        return {'written': 0, 'pending': 0, 'status': 'Obsidian sync is disabled.'}
    memory.init()
    root = vault_path()
    written = pending = 0
    with _lock:
        with store.conn() as c:
            rows = [dict(r) for r in c.execute(
                "SELECT * FROM memories WHERE kind IN ('insight','project','plan') "
                "AND (expires_at IS NULL OR expires_at > ?) ORDER BY id", (memory._now(),))]
        for row in rows:
            if row['source'] == 'test' and not config.TEST:
                continue
            try:
                if not config.TEST and not root.is_dir():
                    raise OSError('The configured Obsidian vault is unavailable')
                folder = root / 'ORION' / FOLDERS[row['kind']]
                # Refuse junctions/symlinks in any component, including existing ancestors.
                for part in (folder, *folder.parents):
                    if part.exists() and (part.is_symlink() or getattr(part.lstat(), 'st_file_attributes', 0)
                                          & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        raise OSError('Vault paths must not contain links or junctions')
                folder.mkdir(parents=True, exist_ok=True)
                title = row['text'].splitlines()[0].lstrip('# ').strip().rstrip('.')
                slug = re.sub(r'[^\w -]', '', title, flags=re.UNICODE).strip(' .')[:70] or 'Note'
                digest = hashlib.sha256(row['text'].encode('utf-8')).hexdigest()[:16]
                path = folder / f"{row['id']:06d} - {slug} - {digest}.md"
                key = 'obsidian:' + hashlib.sha256(str(path).encode()).hexdigest()
                if store.kv_get(key):
                    continue  # User edits/deletions are respected after a successful export.
                content = (f"---\norion_memory_id: {row['id']}\nkind: {row['kind']}\n"
                           f"source: {row['source']}\nverification: {row['verification']}\n"
                           f"created: {row['created_at']}\nupdated: {row['updated_at']}\n---\n\n"
                           + (row['text'] if row['text'].startswith('# ') else f"# {title}\n\n{row['text']}")
                           + f"\n\n[[ORION/Second Brain]] · [[ORION/{FOLDERS[row['kind']]}/Index]]\n")
                # Exclusive creation prevents accidental replacement, including recovery after a crash.
                if path.exists():
                    if path.read_text(encoding='utf-8') != content:
                        raise OSError('An existing note conflicts with this export; it was preserved')
                else:
                    _publish(path, content)
                for hub, text in ((root / 'ORION' / 'Second Brain.md',
                                   '# Second Brain\n\n[[ORION/Insights/Index]]\n[[ORION/Projects/Index]]\n[[ORION/Plans/Index]]\n'),
                                  (folder / 'Index.md', f"# {FOLDERS[row['kind']]}\n\n[[ORION/Second Brain]]\n")):
                    try:
                        _publish(hub, text)
                    except FileExistsError:
                        pass
                store.kv_set(key, 'exported')
                written += 1
            except (OSError, ValueError) as exc:
                pending += 1
                log.warning('Obsidian export pending for memory %s: %s', row['id'], exc)
    return {'written': written, 'pending': pending, 'vault': str(root),
            'status': 'Some notes await retry; existing files were preserved.' if pending else 'Obsidian sync is up to date.'}
