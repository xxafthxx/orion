"""Background loops: live system gauges, due reminders, and posting reminders from the marketing queue."""
from __future__ import annotations

import json
import logging
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from xml.sax.saxutils import escape

from . import brain, config, store
from .hub import hub
from .tools import marketing, reminders, system

log = logging.getLogger(__name__)

APP_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
TOAST = r"""
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml(@'
<toast><visual><binding template="ToastGeneric"><text>{title}</text><text>{body}</text></binding></visual></toast>
'@)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{app}').Show([Windows.UI.Notifications.ToastNotification]::new($xml))
"""


def toast(title: str, body: str) -> None:
    if sys.platform != "win32":
        return
    script = TOAST.replace("{title}", escape(title[:120])).replace("{body}", escape(body[:300])).replace("{app}", APP_ID)
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], timeout=20,
                       capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:  # noqa: BLE001
        log.warning("Toast failed: %s", e)


def _sysmon() -> None:
    n = 0
    while True:
        try:
            if hub.clients:
                hub.emit("sysmon", **system.live_stats(with_gpu=(n % 2 == 0)))
            n += 1
        except Exception:  # noqa: BLE001
            log.exception("sysmon")
        time.sleep(2)


def _reminders() -> None:
    while True:
        time.sleep(15)
        try:
            for r in store.due_reminders():
                if r["repeat"] in ("daily", "weekly"):
                    due = datetime.strptime(r["due_at"], "%Y-%m-%d %H:%M")
                    step = timedelta(days=1 if r["repeat"] == "daily" else 7)
                    while due <= datetime.now():
                        due += step
                    store.update_reminder(r["id"], due_at=due.strftime("%Y-%m-%d %H:%M"))
                else:
                    store.update_reminder(r["id"], done=1)
                hub.emit("alert", title="Reminder", text=r["text"])
                hub.feed_line(f"Reminder: {r['text']}", "warn")
                brain.get().say(f"A reminder, {config.get('owner.address', 'sir')}: {r['text']}")
                threading.Thread(target=toast, args=("ORION reminder", r["text"]), daemon=True).start()
                reminders.push_list()
        except Exception:  # noqa: BLE001
            log.exception("reminders")


def _once(key: str) -> bool:
    """True the first time a key is seen."""
    k = "said:" + key
    if store.kv_get(k):
        return False
    store.kv_set(k, datetime.now().isoformat(timespec="minutes"))
    return True


def _news(key: str, value: str, days: int = 7) -> bool:
    """True when `value` differs from what was last said under `key`, or that was `days` ago: the same unchanged
    count read out every day is noise (13 Dec 2026, 8 drafts announced daily for two weeks)."""
    k = "said:" + key
    try:
        last = json.loads(store.kv_get(k) or "{}")
        old = (datetime.now() - datetime.fromisoformat(last["at"])).days >= days
    except (ValueError, KeyError, TypeError):
        last, old = {}, True
    if last.get("value") == value and not old:
        return False
    store.kv_set(k, json.dumps({"value": value, "at": datetime.now().isoformat(timespec="minutes")}))
    return True


def posting_reminders(snap: dict) -> list[str]:
    cfg = config.get("marketing.reminders", {}) or {}
    now, today = datetime.now(), datetime.now().strftime("%Y-%m-%d")
    out: list[str] = []
    for p in snap["failed"]:
        if _once(f"failed-{p['id']}"):
            out.append(f"Post {p['id']} failed to publish and needs your attention.")
    nxt = snap["next_scheduled"][0] if snap["next_scheduled"] else None
    if snap["next_at"]:
        due = datetime.fromisoformat(snap["next_at"]).astimezone(timezone.utc)
        mins = (due - datetime.now(timezone.utc)).total_seconds() / 60
        if 0 < mins <= int(cfg.get("heads_up_minutes_before_post", 15)) and _once(f"headsup-{nxt['id']}"):
            out.append(f"Heads up: your {nxt['kind']} {nxt['media']} post goes out in about {max(1, round(mins))} minutes.")
        if mins <= 90 and not snap["running"] and _once(f"notrunning-{nxt['id']}"):
            out.append("A post is due soon but the marketing agent is not running. Say the word and I will start it.")
    if 9 <= now.hour < 21:
        n = snap["counts"]["draft"]
        drafts = bool(n) and _news("drafts", str(n))
        if drafts:
            out.append(f"You have {n} draft post{'s' if n != 1 else ''} waiting for your approval.")
        horizon = int(cfg.get("warn_if_nothing_scheduled_hours", 36))
        empty = not snap["next_at"] or \
            datetime.fromisoformat(snap["next_at"]) > datetime.now(timezone.utc) + timedelta(hours=horizon)
        # "Nothing scheduled" goes with the drafts line (it is why they matter), or on its own when it is new.
        if empty and (drafts or not n) and _once(f"empty-{today}"):
            out.append(f"Nothing is scheduled to post in the next {horizon} hours."
                       + ("" if n else " Shall I have a new week drafted?"))
    return out


def _marketing() -> None:
    time.sleep(8)
    every = max(2, int(config.get("marketing.reminders.check_every_minutes", 20))) * 60
    last_check = 0.0
    while True:
        try:
            snap = marketing.snapshot()
            hub.emit("marketing", **snap)
            # Speak only when a HUD is open to hear it, and not over an ongoing conversation.
            if hub.clients and not brain.get().busy and time.time() - last_check > every:
                last_check = time.time()
                lines = posting_reminders(snap)
                if lines:
                    for line in lines:
                        hub.feed_line(line, "warn")
                    hub.emit("alert", title="Marketing", text=" ".join(lines))
                    brain.get().say(" ".join(lines))
        except Exception:  # noqa: BLE001
            log.exception("marketing loop")
        time.sleep(30)


def publish_lines(item: dict) -> str:
    """One spoken sentence when a post goes live or fails; nothing for the steps in between."""
    post, where = item["post"], str(item.get("channel") or "").replace("_", " ")
    what = "reel" if post.get("media") == "video" else f"{post.get('kind') or ''} post".strip()
    if item["stage"] == "posted":
        return f"The {what} is live on {where}." if where else f"The {what} is live."
    if item["stage"] == "failed":
        return f"The {what} did not go out: {post.get('error') or 'the agent reported a failure'}"
    return ""


def _publishing() -> None:
    """Watch the Marketing Agent publish (its database, read-only) and mirror each step to the HUD."""
    time.sleep(10)
    state: dict = {}
    while True:
        try:
            for item in marketing.publish_watch(state):
                hub.emit("publish", **item)
                line = publish_lines(item)
                if line:
                    hub.feed_line(line, "ok" if item["stage"] == "posted" else "error")
                    hub.emit("marketing", **marketing.snapshot())
                    if hub.clients and not brain.get().busy and config.get("marketing.announce_posts", True):
                        brain.get().say(line)
        except Exception:  # noqa: BLE001
            log.exception("publish watch")
        time.sleep(3)


def start() -> None:
    try:                                   # the publishing runner lives in this process now (never in a test copy)
        marketing.ensure_running()
    except Exception:  # noqa: BLE001
        log.exception("marketing runner")
    from . import music_schedule
    for fn in (_sysmon, _reminders, _marketing, _publishing, music_schedule.loop):
        threading.Thread(target=fn, daemon=True, name=f"orion{fn.__name__}").start()
    try:                                   # the business engine's night shift, and reading out what it finds
        from . import enterprise_link
        enterprise_link.start()
    except Exception:  # noqa: BLE001
        log.exception("enterprise link")
