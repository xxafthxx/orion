"""Independent source checkout and conflict-aware promotion; not an OS security sandbox."""
import os
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import time

from . import control

GIT = ['git', '-c', 'user.name=ORION', '-c', 'user.email=orion@localhost', '-c', 'core.autocrlf=false']


def git(root, *args):
    r = control.run(GIT + list(args), cwd=str(root), capture_output=True, timeout=120,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    if r.returncode:
        raise RuntimeError('Isolated checkout Git operation failed: ' + r.stderr.decode('utf-8', errors='replace')[:300])
    return r.stdout


BINARY_ASSETS = {'.glb', '.gltf', '.fbx', '.blend', '.blend1', '.blend2', '.npz', '.npy', '.obj', '.png', '.jpg', '.jpeg', '.webp',
                 '.mp4', '.mov', '.wav', '.mp3', '.zip', '.7z', '.onnx', '.safetensors', '.bin', '.pt', '.ckpt'}


def source(root):
    names = git(root, 'ls-files', '--cached', '--others', '--exclude-standard', '-z').decode('utf-8').split('\0')
    result = {}
    for name in names:
        if not name:
            continue
        parts = Path(name).parts
        if any(part.lower().startswith('.env') or part.lower() in
               ('data', '.venv', 'venv', 'node_modules', '.git', '.aws', '.ssh') for part in parts):
            continue
        p = root / name
        if not p.resolve().is_relative_to(root) or p.is_symlink():
            raise RuntimeError('Source symlinks/escapes require manual review: ' + name)
        if p.is_file():
            if p.stat().st_size > 20_000_000:
                # 29 Nov 2026: the body's 3D files (assets-src/body, 33-66 MB) stopped every self-development job.
                # Large binary assets are not source a worker edits: they stay out of the copy, so they are never
                # read, compared or written back. An oversized text or code file still needs a person to look.
                if p.suffix.lower() in BINARY_ASSETS:
                    continue
                raise RuntimeError('Oversized source file requires manual review: ' + name)
            result[name] = p.read_bytes()
    return result


def put(root, name, content):
    p = root / name
    if not p.resolve().is_relative_to(root) or p.is_symlink():
        raise RuntimeError('Promotion path escaped source checkout: ' + name)
    if content is None:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.orion-apply-', dir=p.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(content)
        os.replace(temporary, p)
    finally:
        Path(temporary).unlink(missing_ok=True)


class Checkout:
    def __init__(self, root, revision):
        self.root = Path(root).resolve()
        self.before = source(self.root)
        self.path = Path(tempfile.mkdtemp(prefix='orion-selfdev-')).resolve()
        self.applied = {}
        # Copy source bytes, preserving Windows line endings; no shared Git metadata/runtime/secrets.
        if git(self.root, 'rev-parse', 'HEAD').decode().strip() != revision:
            raise RuntimeError('Git baseline changed while preparing isolated checkout.')
        for name, content in self.before.items():
            put(self.path, name, content)
        git(self.path, 'init', '-q')
        git(self.path, 'add', '-A')
        git(self.path, 'commit', '-q', '--allow-empty', '-m', 'Isolated baseline')
        # Baseline includes the original working state saved by ORION's snapshot.
        if source(self.path) != self.before:
            raise RuntimeError('Source changed while preparing isolated checkout; retry from current files.')
        (self.path / 'data').mkdir(exist_ok=True)

    def candidate(self):
        result = source(self.path)
        for name, content in self.before.items():
            if (name == 'scripts/selftest.py' or name.startswith('scripts/test_')) and result.get(name) != content:
                raise RuntimeError('Existing regression checks changed; manual review required: ' + name)
        return result

    def changed(self):
        candidate = self.candidate()
        return sorted(n for n in self.before.keys() | candidate.keys() if self.before.get(n) != candidate.get(n))

    def apply(self):
        control.check()
        candidate = self.candidate()
        if source(self.root) != self.before:
            raise RuntimeError('Production source changed during development. Nothing applied; review isolated checkout: ' + str(self.path))
        for name in self.before.keys() | candidate.keys():
            if self.before.get(name) != candidate.get(name):
                control.check()
                p = self.root / name
                current = p.read_bytes() if p.is_file() else None
                if current != self.before.get(name):
                    raise RuntimeError('Production file changed during promotion: ' + name)
                put(self.root, name, candidate.get(name))
                self.applied[name] = candidate.get(name)
        if source(self.root) != candidate:
            raise RuntimeError("Source changed during promotion; refusing completion.")

    def undo(self):
        conflicts = []
        for name, applied in list(self.applied.items()):
            p = self.root / name
            current = p.read_bytes() if p.is_file() else None
            if current != applied:
                conflicts.append(name)
                continue
            put(self.root, name, self.before.get(name))
            del self.applied[name]
        if conflicts:
            raise RuntimeError('Rollback preserved subsequent edits; manual reconciliation required: ' + ', '.join(conflicts))


PREFIX = 'orion-selfdev-'


def copies(folder=None):
    """Every isolated copy in the temp folder (plain directories directly inside it, never links)."""
    folder = Path(folder or tempfile.gettempdir()).resolve()
    return [p for p in folder.glob(PREFIX + '*') if p.is_dir() and not p.is_symlink() and p.resolve().parent == folder]


def cleanup(keep, min_age_hours=6.0, folder=None, now=None):
    """Delete isolated copies nobody needs any more; returns (deleted, kept).

    keep: paths that must stay whatever their age (a running job's copy, the last applied change, a failed or
    cancelled job that can still be recovered). Anything else stays until it is min_age_hours old, so a job or a
    test started a moment ago in another process never loses its folder. A copy that cannot be removed (a file
    still open) is left for the next sweep."""
    now = time.time() if now is None else now
    protected = {str(Path(p).resolve()).casefold() for p in keep if p}
    deleted = kept = 0

    def writable(func, path, _exc):
        os.chmod(path, stat.S_IWRITE)               # git marks its object files read-only
        func(path)

    for path in copies(folder):
        try:
            young = now - path.stat().st_mtime < min_age_hours * 3600
            if young or str(path.resolve()).casefold() in protected:
                kept += 1
                continue
            shutil.rmtree(path, onerror=writable)
            deleted += 1
        except OSError:
            kept += 1
    return deleted, kept
