"""Worked examples of finished changes, shown to the local model as a pattern to follow.

A small model cannot be retrained here, but it copies a good example well. Every coding job that passed its tests
is saved as: what was asked, which files changed, how much, and the opening of the diff. The first time this is
used it is seeded from ORION's own git history (the changes Claude Code and Codex made). The closest example to a
new request goes into the local model's planning prompt.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
from datetime import datetime
from pathlib import Path

from . import config, router

_lock = threading.Lock()
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
SECRET = re.compile(r"(?i)(api[_-]?key|secret|token|password|passwd|authorization)\s*[:=]\s*\S+")


def path() -> Path:
    return config.DATA / "playbooks.jsonl"


def _git(root, *args) -> str:
    r = subprocess.run(["git", "--no-pager", "-c", "core.fsmonitor=false", *args], cwd=str(root), capture_output=True,
                       text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=NO_WINDOW)
    return r.stdout if r.returncode == 0 else ""


def _clean(text: str) -> str:
    return SECRET.sub(lambda m: m.group(1) + "=<removed>", text)


def _entry(request: str, engineer: str, files: list[str], stat: str, diff: str, report: str = "") -> dict:
    return {"when": datetime.now().isoformat(timespec="seconds"), "request": router.core_request(request)[:700],
            "engineer": engineer, "files": files[:30], "stat": stat[-900:], "diff": _clean(diff)[:5000],
            "report": _clean(report)[:900]}


def _append(row: dict) -> None:
    with _lock:
        p = path()
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as out:
            out.write(json.dumps(row) + "\n")


def record(request: str, engineer: str, files: list[str], root, report: str = "") -> None:
    """Save a job that passed, from a git working tree whose uncommitted diff is exactly that job. Never raises."""
    try:
        if not router.live():
            return
        code = [f for f in files if not f.endswith(".md")]
        _git(root, "add", "-A", "-N")              # so new files appear in the diff
        stat = _git(root, "diff", "--stat", "--", *code) if code else ""
        diff = _git(root, "diff", "--no-ext-diff", "-U2", "--", *code) if code else ""
        if diff:
            _append(_entry(request, engineer, files, stat, diff, report))
    except Exception:  # noqa: BLE001  an example that cannot be saved must not fail a finished job
        pass


def seed(root=None) -> int:
    """Once: turn the self-development commits already in git into examples."""
    if path().exists():
        return 0
    root = root or config.ROOT
    count = 0
    for line in _git(root, "log", "-40", "--format=%H\t%s\t%b%x00").split("\x00"):
        parts = line.strip().split("\t", 2)
        if len(parts) < 2 or "isolated revision" not in line or parts[1].startswith("Before:"):
            continue
        commit, subject = parts[0], re.sub(r"\s*\[[^\]]+\] isolated revision \d+", "", parts[1])
        engineer = (re.search(r"\[([^\]]+)\] isolated revision", line) or [None, "an engineer"])[1]
        files = [f for f in _git(root, "show", "--name-only", "--format=", commit).split() if f]
        code = [f for f in files if not f.endswith(".md")]
        if not code:
            continue
        diff = _git(root, "show", "--no-ext-diff", "-U2", "--format=", commit, "--", *code[:8])
        stat = _git(root, "show", "--stat", "--format=", commit)
        _append(_entry(subject, engineer, files, stat, diff))
        count += 1
    if not count:
        path().parent.mkdir(parents=True, exist_ok=True)
        path().touch()
    return count


def similar(request: str, limit_chars: int = 2600) -> str:
    """The closest finished change, as text for a prompt; '' when nothing resembles the request."""
    try:
        seed()
        rows = [json.loads(line) for line in path().read_text(encoding="utf-8", errors="replace").splitlines() if line]
    except Exception:  # noqa: BLE001
        return ""
    want = router.tokens(router.core_request(request))
    best, score = None, 0.0
    for row in rows:
        have = router.tokens(row["request"] + " " + " ".join(Path(f).stem for f in row["files"]))
        overlap = len(want & have) / (len(want | have) or 1)
        if row.get("engineer", "").lower().startswith(("claude", "codex")):
            overlap *= 1.2                          # prefer how the large models did it
        if overlap > score:
            best, score = row, overlap
    if not best or score < 0.06:
        return ""
    text = (f"WORKED EXAMPLE of a finished, tested change in this project (by {best['engineer']}). Copy its METHOD "
            f"(small exact edits in the right files, tests added), not its content.\nRequest: {best['request']}\n"
            f"Files changed:\n{best['stat']}\nStart of the diff:\n{best['diff']}")
    return text[:limit_chars]
