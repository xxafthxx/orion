"""A shared source-change journal plus Git evidence for edits made outside ORION."""
from __future__ import annotations

import threading
from datetime import datetime

from . import config, control

_lock = threading.Lock()


def task_report(root, before: str, files: list[str]) -> str:
    """Use only this task's appended journal, plus its complete changed-file inventory."""
    result = control.run(["git", "show", f"{before}:CHANGES.md"], cwd=str(root),
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    path = root / "CHANGES.md"
    current = path.read_text(encoding="utf-8") if path.exists() else ""
    original = result.stdout if result.returncode == 0 else ""
    journal = current[len(original):].strip() if original and current.startswith(original) else ""
    return ((journal or "No task-specific change description was recorded; the changed files are listed below.")
            + "\n\nAll files changed in this task:\n" + "\n".join(f"- {name}" for name in files))


def record(provider: str, task_id: str, files: list[str], checks: int, root=None):
    """Record verified metadata, never prompts, secrets or raw agent output."""
    entry = (f"\n## {datetime.now():%Y-%m-%d %H:%M} — ORION self-development\n\n"
             f"- Provider: {provider}; task: {task_id}.\n"
             f"- Files: {', '.join(files[:50]) or 'none'}.\n"
             f"- Validation: {checks} self-test checks passed. Source saved; restart/activation pending.\n")
    with _lock:
        path = (root or config.ROOT) / "CHANGES.md"
        if not path.exists():
            path.write_text("# ORION changes\n", encoding="utf-8")
        with path.open("a", encoding="utf-8") as f:
            f.write(entry)


def recent() -> str:
    path = config.ROOT / "CHANGES.md"
    journal = path.read_text(encoding="utf-8")[-9000:] if path.exists() else "No shared change journal yet."
    sections = [journal]
    for title, args in (("Recent Git snapshots", ["log", "-6", "--format=%h %ad %s", "--date=short"]),
                        ("Current uncommitted files (may not yet be documented)", ["status", "--short"])):
        result = control.run(["git", *args], cwd=str(config.ROOT), capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=15)
        sections.append(title + ":\n" + (result.stdout.strip() if result.returncode == 0 else "Git unavailable"))
    return "\n\n".join(sections)
