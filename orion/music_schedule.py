"""One explicitly enabled, bounded daily production slot in Orion's scheduler."""
from datetime import datetime
import logging
import time

from . import config, music, music_director, store
from .hub import hub

log = logging.getLogger(__name__)


def tick(now):
    schedule = config.get("music.schedule", {}) or {}
    if schedule.get("enabled") is not True:
        return
    local_at = datetime.strptime(str(schedule.get("at", "02:00")), "%H:%M").time()
    if now.strftime("%H:%M") != local_at.strftime("%H:%M"):
        return
    key = f"music:schedule:{now.date()}"
    if store.kv_get(key):
        return
    store.kv_set(key, "started")
    minutes = int(schedule.get("minutes", 30))
    if not 1 <= minutes <= 180:
        raise ValueError("Scheduled production length must be between 1 and 180 minutes.")
    if any(row["state"] in {"queued", "generating", "paused"} for row in music.list_tracks()):
        store.kv_set(key, "skipped: existing music queue")
        hub.feed_line("Music Studio: scheduled production skipped because the queue contains unfinished tracks.")
        return
    title = str(schedule.get("title", "After Hours"))
    brief = str(schedule.get("brief", "Executive focus jazz with a distinct cinematic noir theme."))
    try:
        tracks = music_director.queue(f"{brief} Build a distinct edition for {now.date()}.",
                                      f"{title} · {now.date()}", minutes, auto_package=True)
    except Exception:
        store.kv_set(key, "failed")
        raise
    store.kv_set(key, tracks[0]["album"])
    hub.feed_line(f"Music Studio: scheduled production queued {len(tracks)} tracks.")


def loop():
    while True:
        try:
            tick(datetime.now().astimezone())
        except Exception:
            log.exception("Scheduled music production failed")
            hub.feed_line("Music Studio: scheduled production failed. See the ORION log.", "error")
        time.sleep(20)
