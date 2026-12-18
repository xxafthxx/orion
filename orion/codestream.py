"""Coding link: the live exchange between ORION (local) and the coding engineer, mirrored to the HUD.

Each event is one bubble in the HUD's Coding link window (ui/js/codelink.js): ORION's brief and checks on one lane,
the engineer's words, tool calls, edits and command output on the other. Events are kept per task so a HUD that
connects or reloads mid-job can replay them (sent in `hello`). Display only: nothing reads them back, and a
failure here must never disturb the coding job.
"""
from __future__ import annotations

import re
import threading
from collections import OrderedDict, deque
from datetime import datetime

from .hub import hub

TOOLS = {"develop_orion", "ask_claude_code", "consult_expert"}    # tasks that get a stream
RICH = ("Claude:", "Codex:")                    # progress lines these runners already send as full events
KEEP_TASKS, KEEP_EVENTS, LIMIT = 4, 400, 6000

_lock = threading.Lock()
_streams: OrderedDict[str, deque] = OrderedDict()
# Command output can echo configuration: hide anything that looks like a credential before it reaches a screen.
_SECRET = re.compile(r"(?i)\b([\w.-]*(?:key|token|secret|passw(?:or)?d|authorization|cookie)[\w.-]*\s*[=:]\s*)(\S+)")
_KEYLIKE = re.compile(r"\b(?:sk|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{16,}\b")


def redact(text: str) -> str:
    return _KEYLIKE.sub("[hidden]", _SECRET.sub(lambda m: m.group(1) + "[hidden]", text))


def emit(node_id: str, lane: str, kind: str, text: str = "", **extra) -> None:
    """lane: orion | engineer. kind: brief | note | say | tool | edit | output | error."""
    try:
        if not node_id:
            return
        ev = {"id": node_id, "lane": lane, "kind": kind, "text": redact(str(text or ""))[:LIMIT],
              "ts": datetime.now().strftime("%H:%M:%S"),
              **{k: (redact(v)[:LIMIT] if isinstance(v, str) else v) for k, v in extra.items()}}
        with _lock:
            q = _streams.get(node_id)
            if q is None:
                q = _streams[node_id] = deque(maxlen=KEEP_EVENTS)
                while len(_streams) > KEEP_TASKS:
                    _streams.popitem(last=False)
            q.append(ev)
        hub.emit("code_stream", **ev)
    except Exception:  # noqa: BLE001  (display only)
        pass


def mirror(node_id: str, tool_name: str, text: str) -> None:
    """A task's ordinary progress line, placed on the right lane (called from Ctx.progress)."""
    if tool_name not in TOOLS or text.startswith(RICH):
        return
    if text.startswith(("Local model:", "Local action")):
        emit(node_id, "engineer", "tool", text.removeprefix("Local model:").strip())
    else:
        emit(node_id, "orion", "note", text)


def tool_events(node_id: str, name: str, inp: dict) -> None:
    """One tool call by the engineer; file edits also carry the removed and added text for the running diff."""
    inp = inp or {}
    path = str(inp.get("file_path") or inp.get("path") or inp.get("notebook_path") or "")
    target = path or str(inp.get("pattern") or inp.get("command") or inp.get("description") or inp.get("query") or "")
    emit(node_id, "engineer", "tool", f"{name} {target[:300]}".strip())
    if name in ("Edit", "Write", "MultiEdit", "NotebookEdit") and path:
        edits = inp.get("edits") or [inp]
        removed = "\n".join(str(e.get("old_string") or "") for e in edits if isinstance(e, dict)).strip("\n")
        added = "\n".join(str(e.get("new_string") or e.get("content") or e.get("new_source") or "")
                          for e in edits if isinstance(e, dict)).strip("\n")
        emit(node_id, "engineer", "edit", "", file=path, removed=removed[:2400], added=added[:2400],
             new=name == "Write")


def result_text(content) -> str:
    """Text of a tool_result block (a string, or a list of text parts)."""
    if isinstance(content, list):
        return "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
    return str(content or "")


def snapshot() -> list[dict]:
    """Recent streams with who and what, for a HUD that has just connected."""
    from . import tools
    with _lock:
        items = [(k, list(v)) for k, v in _streams.items()]
    out = []
    for node_id, events in items:
        t = tools.TASKS.get(node_id)
        out.append({"id": node_id, "events": events, "label": t.label if t else "coding", "name": t.name if t else "",
                    "project": t.project if t else "", "engineer": t.engineer if t else "", "model": t.model if t else "",
                    "status": "live" if t and t.finished is None else "ok" if t and t.status == "done" else "ended"})
    return out
