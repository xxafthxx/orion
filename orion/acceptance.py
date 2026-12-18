"""Small declarative acceptance checks. Never execute model-supplied commands."""
import json
from pathlib import Path

PARAM = {"type": "array", "description": "Only checks he asked for: objects {kind: file|contains, path, value}", "items": {"type": "object"}}


def validate(checks):
    if checks is None:
        return []
    if not isinstance(checks, list) or len(checks) > 20:
        raise ValueError("Acceptance checks must be a list of at most 20 items.")
    result = []
    for c in checks:
        if not isinstance(c, dict) or set(c) - {"kind", "path", "value"}:
            raise ValueError("Acceptance check fields are kind, path and value.")
        kind, name, value = c.get("kind"), c.get("path"), c.get("value", "")
        if kind not in ("file", "contains") or not isinstance(name, str) or not name.strip():
            raise ValueError("Acceptance checks need kind file/contains and a relative path.")
        p = Path(name)
        if p.is_absolute() or '..' in p.parts or ':' in name or '\\' in name or any(
                part.lower().startswith('.env') or part.lower() in ('.git', 'data', '.venv', 'node_modules') for part in p.parts):
            raise ValueError("Acceptance paths must stay in project source, using forward slashes.")
        if not isinstance(value, str) or len(value) > 2000 or (kind == 'contains' and not value):
            raise ValueError("Contains checks need a nonempty literal value, at most 2000 characters.")
        result.append(dict(kind=kind, path=p.as_posix(), value=value))
    return result


def brief(checks):
    return '\nRequired artifact checks (not a substitute for the full request):\n' + json.dumps(checks) if checks else ''


def verify(root, checks):
    root = Path(root).resolve()
    passed = []
    for c in validate(checks):
        p = (root / c['path']).resolve()
        if (not p.is_relative_to(root) or any(part.lower().startswith('.env') or part.lower() in
                ('.git', 'data', '.venv', 'node_modules') for part in p.relative_to(root).parts)
                or not p.is_file() or p.stat().st_size == 0):
            raise RuntimeError(f"Acceptance failed: nonempty file required: {c['path']}")
        if c['kind'] == 'contains':
            if p.stat().st_size > 2_000_000 or c['value'] not in p.read_text(encoding='utf-8', errors='replace'):
                raise RuntimeError(f"Acceptance failed: required content missing in {c['path']}")
        passed.append(c['kind'] + ': ' + c['path'])
    return ('Artifact acceptance passed: ' + '; '.join(passed) if passed else
            'No explicit artifact acceptance checks supplied.') + ' Overall requirements and visual quality are not certified by these checks.'
