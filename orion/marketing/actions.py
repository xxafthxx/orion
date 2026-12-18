"""What ORION may do to posts when the owner tells it to: edit, reject, delete, approve, post now.

Editing and rejecting happen at once. Deleting, approving and posting are prepared here and wait for the owner's own
confirmation: the word "confirm" (spoken or typed) or the Confirm button in the HUD. That check is made by code in
orion/server.py, never by the language model, so a misheard command cannot publish or erase anything. One
confirmation covers the whole batch that was asked for.
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from ..hub import hub
from . import db, runner
from .brands import asset_usable, load_brand
from .publishers.base import images_of

OPEN = ("draft", "approved", "scheduled", "failed")
GROUPS = {"drafts": ("draft",), "approved": ("approved", "scheduled"), "scheduled": ("scheduled",), "failed": ("failed",),
          "all": OPEN}
NEEDS_CONFIRM = {"delete": "delete", "approve": "approve", "post_now": "approve and post right now"}
CONFIRM = re.compile(r"^(yes[, ]+)?(confirm(ed)?( it| that)?|go ahead|do it|yes do it)[.! ]*$", re.I)
CANCEL = re.compile(r"^(no[, ]+)?(cancel( it| that)?|never ?mind|stop|don'?t|no)[.! ]*$", re.I)
EXPIRES = 120
_lock = threading.Lock()
_pending: dict | None = None


def select(ids=None, which: str = "", channel: str = "", limit: int = 0) -> list[dict]:
    """The posts an instruction is about: explicit ids, or a group (drafts, approved, scheduled, failed, all)."""
    if ids:
        posts = [p for p in (db.get_post(int(i)) for i in ids) if p]
    elif which in GROUPS:
        posts = [p for p in db.list_posts(statuses=list(GROUPS[which]))]
    else:
        return []
    if channel:
        key = channel.lower().replace(" ", "_")
        posts = [p for p in posts if key in p["channel"].lower()]
    posts.sort(key=lambda p: (p.get("scheduled_at") or "9999", p["id"]))
    return posts[:int(limit)] if limit and int(limit) > 0 else posts


def label(p: dict) -> str:
    return f"#{p['id']} {p['channel'].replace('_', ' ')} {p['kind']}: {(p.get('topic') or p['text'])[:60]}"


def summary(posts: list[dict], shown: int = 4) -> str:
    more = f", and {len(posts) - shown} more" if len(posts) > shown else ""
    return "; ".join(label(p) for p in posts[:shown]) + more


def _image_problems(post: dict) -> list[str]:
    by_path = {a["path"]: a for a in load_brand(post["brand"]).assets()}
    out = []
    for img in images_of(post):
        a = by_path.get(str(Path(img).resolve()))
        if a and not asset_usable(a):
            out.append(f"{Path(img).name} shows a real business without the owner's agreement")
        if not Path(img).exists():
            out.append(f"{Path(img).name} does not exist")
    return out


def approve(pid: int) -> str:
    p = db.get_post(pid)
    if not p:
        raise ValueError("no such post")
    if p["status"] not in ("draft", "failed", "approved", "rejected"):
        raise ValueError(f"it is already {p['status']}")
    probs = _image_problems(p)
    if probs:
        raise ValueError("; ".join(probs))
    now, status = db.now_utc(), "approved"
    if p["scheduled_at"]:
        if p["window_end"] and db.parse(p["window_end"]) < now:
            raise ValueError("its time has passed; give it a new time first")
        status = "scheduled"
    db.update_post(pid, status=status, approved_at=db.iso(now), error=None)
    db.log(pid, "info", f"Approved -> {status} (owner confirmed through ORION)")
    runner.WAKE.set()
    return status


def post_now(pid: int) -> str:
    p = db.get_post(pid)
    if not p:
        raise ValueError("no such post")
    if p["status"] in ("posted", "posting"):
        raise ValueError(f"it is already {p['status']}")
    if not (runner._THREAD and runner._THREAD.is_alive() and not runner._STOP.is_set()):
        raise ValueError("the runner is off")
    if p["status"] not in ("approved", "scheduled") or not p["approved_at"]:
        if p["scheduled_at"] and p["window_end"] and db.parse(p["window_end"]) < db.now_utc():
            db.update_post(pid, scheduled_at=None, window_end=None)      # a stale time must not block "now"
        approve(pid)
    now = db.now_utc()
    db.update_post(pid, status="scheduled", scheduled_at=db.iso(now), window_end=db.iso(now + timedelta(hours=1)))
    db.log(pid, "info", "Post now requested")
    runner.WAKE.set()
    return "queued"


def reject(pid: int) -> str:
    p = db.get_post(pid)
    if not p:
        raise ValueError("no such post")
    if p["status"] in ("posted", "posting"):
        raise ValueError("it has already gone out")
    db.update_post(pid, status="rejected", approved_at=None)
    db.log(pid, "info", "Rejected (through ORION)")
    return "rejected"


def delete(pid: int) -> str:
    p = db.get_post(pid)
    if not p:
        raise ValueError("no such post")
    if p["status"] == "posting":
        raise ValueError("it is being posted right now")
    db.delete_post(pid)
    return "deleted"


def parse_when(text: str, tz) -> datetime:
    """'2026-11-27 10:30', '2026-11-27T10:30', 'today 18:00' or 'tomorrow 9:30', in the brand's own time zone."""
    s = text.strip().lower().replace("t", " ", 1) if re.match(r"^\d{4}-\d\d-\d\dt", text.strip().lower()) else text.strip().lower()
    m = re.match(r"^(today|tomorrow)\s+(\d{1,2})[:.](\d\d)$", s)
    if m:
        day = datetime.now(tz).date() + timedelta(days=m.group(1) == "tomorrow")
        return datetime(day.year, day.month, day.day, int(m.group(2)), int(m.group(3)), tzinfo=tz)
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=tz)
    except ValueError:
        raise ValueError("give the time as YYYY-MM-DD HH:MM, 'today HH:MM' or 'tomorrow HH:MM'") from None


def edit(pid: int, text: str = "", hashtags: str = "", when: str = "", link: str = "") -> str:
    """Change a post that has not gone out. New wording takes an approved post back to draft: approval is for the
    exact text that was approved."""
    p = db.get_post(pid)
    if not p:
        raise ValueError("no such post")
    if p["status"] in ("posted", "posting"):
        raise ValueError("it has already gone out")
    brand, fields, changed = load_brand(p["brand"]), {}, []
    if text.strip() and text.strip() != p["text"]:
        fields["text"] = text.replace("\r\n", "\n").strip()
        changed.append("text")
    if hashtags.strip():
        fields["hashtags"] = " ".join("#" + t.lstrip("#") for t in hashtags.replace(",", " ").split())
        changed.append("hashtags")
    if link.strip():
        fields["link"] = link.strip()
        changed.append("link")
    if when.strip():
        at = parse_when(when, brand.tz)
        if at < datetime.now(brand.tz):
            raise ValueError("that time is in the past")
        late = int((brand.data.get("cadence") or {}).get("late_minutes", 120))
        fields.update(scheduled_at=db.iso(at), window_end=db.iso(at + timedelta(minutes=late)))
        changed.append(f"time ({at:%a %d %b %H:%M})")
        if p["status"] == "approved":
            fields["status"] = "scheduled"
    if not changed:
        raise ValueError("nothing to change was given")
    back_to_draft = any(c in ("text", "hashtags", "link") for c in changed) and p["status"] in ("approved", "scheduled")
    if back_to_draft:
        fields.update(status="draft", approved_at=None)
    db.update_post(pid, **fields)
    db.log(pid, "info", "Edited through ORION: " + ", ".join(changed))
    return "Changed " + ", ".join(changed) + (". It is a draft again and needs approval for the new wording." if back_to_draft else ".")


# ---- confirmation -----------------------------------------------------------------------------------------------

def request(action: str, posts: list[dict]) -> str:
    """Hold an action for the owner's confirmation and show it in the HUD. Returns what ORION should say."""
    global _pending
    if action not in NEEDS_CONFIRM:
        raise ValueError(action)
    if not posts:
        raise ValueError("no matching posts")
    token = uuid.uuid4().hex[:10]
    what = f"{NEEDS_CONFIRM[action]} {len(posts)} post{'s' if len(posts) != 1 else ''}"
    with _lock:
        _pending = {"id": token, "action": action, "ids": [p["id"] for p in posts], "what": what,
                    "expires": time.time() + EXPIRES}
    hub.emit("marketing_confirm", id=token, action=action, what=what, seconds=EXPIRES,
             posts=[{"id": p["id"], "label": label(p), "status": p["status"]} for p in posts[:12]], total=len(posts))
    return (f"NOT DONE YET. Waiting for the owner's confirmation to {what}: {summary(posts)}. "
            "Tell the owner what it covers and ask them to say 'confirm' or 'cancel'. Do not claim it is done.")


def pending() -> dict | None:
    global _pending
    with _lock:
        if _pending and _pending["expires"] < time.time():
            _pending = None
            hub.emit("marketing_confirm_done", result="expired")
        return dict(_pending) if _pending else None


def spoken(text: str) -> str:
    """'confirm', 'cancel' or '' for what the owner just said, only while something is waiting."""
    if not pending():
        return ""
    t = text.strip()
    return "confirm" if CONFIRM.match(t) else "cancel" if CANCEL.match(t) else ""


def cancel() -> str:
    global _pending
    with _lock:
        had, _pending = _pending, None
    hub.emit("marketing_confirm_done", result="cancelled")
    return f"Cancelled. I did not {had['what']}." if had else "Nothing was waiting."


def confirm(token: str = "") -> str:
    """Carry out the waiting action. Called only from the owner's own 'confirm' or Confirm click."""
    global _pending
    with _lock:
        job = _pending
        if not job or job["expires"] < time.time() or (token and token != job["id"]):
            return "Nothing is waiting for confirmation (it may have expired). Ask me again."
        _pending = None
    fn = {"delete": delete, "approve": approve, "post_now": post_now}[job["action"]]
    done, failed = [], []
    for pid in job["ids"]:
        try:
            fn(pid)
            done.append(pid)
        except Exception as e:  # noqa: BLE001
            failed.append(f"#{pid}: {e}")
    verb = {"delete": "Deleted", "approve": "Approved", "post_now": "Approved and queued to post now"}[job["action"]]
    out = f"{verb} {len(done)} post{'s' if len(done) != 1 else ''}." if done else "Nothing was changed."
    if failed:
        out += f" {len(failed)} could not be done: " + "; ".join(failed[:4]) + ("; and more." if len(failed) > 4 else ".")
    hub.emit("marketing_confirm_done", result="done", text=out)
    return out
