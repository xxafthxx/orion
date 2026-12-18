"""Reminders: ORION speaks them, shows them in the HUD and raises a Windows notification."""
from __future__ import annotations

from datetime import datetime, timedelta

from .. import store
from ..hub import hub
from . import Ctx, tool


def push_list() -> None:
    hub.emit("reminders", items=store.list_reminders())


@tool("add_reminder", "Set a reminder. Give either 'in_minutes' or an exact local 'at' time (YYYY-MM-DD HH:MM, 24h; "
      "work it out from the current date and time in the live context).",
      {"text": {"type": "string", "description": "What to remind about, phrased for the user"},
       "at": {"type": "string", "description": "Local date and time, YYYY-MM-DD HH:MM"},
       "in_minutes": {"type": "integer"},
       "repeat": {"type": "string", "enum": ["none", "daily", "weekly"]}}, ["text"], label="set reminder")
def add_reminder(ctx: Ctx, text: str, at: str = "", in_minutes: int | None = None, repeat: str = "none") -> str:
    if in_minutes:
        due = datetime.now() + timedelta(minutes=int(in_minutes))
    else:
        due = None
        for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                due = datetime.strptime(at.strip(), fmt)
                break
            except ValueError:
                continue
        if due is None:
            return "I need a time: either in_minutes or at as YYYY-MM-DD HH:MM."
    if due < datetime.now() - timedelta(minutes=1):
        return f"That time ({due:%Y-%m-%d %H:%M}) is in the past. Ask the user for a future time."
    rid = store.add_reminder(text, due.strftime("%Y-%m-%d %H:%M"), repeat if repeat in ("daily", "weekly") else "none")
    push_list()
    return f"Reminder {rid} set for {due:%A %d %B at %H:%M}" + (f", repeating {repeat}." if repeat != "none" else ".")


@tool("list_reminders", "List the pending reminders.", label="reminders")
def list_reminders(ctx: Ctx) -> list[dict] | str:
    items = store.list_reminders()
    return [{"id": r["id"], "text": r["text"], "due": r["due_at"], "repeat": r["repeat"]} for r in items] or \
        "There are no pending reminders."


@tool("delete_reminder", "Delete a reminder by its id.", {"reminder_id": {"type": "integer"}}, ["reminder_id"],
      label="delete reminder")
def delete_reminder(ctx: Ctx, reminder_id: int) -> str:
    ok = store.delete_reminder(int(reminder_id))
    push_list()
    return "Reminder deleted." if ok else "No reminder has that id."
