"""Background runner: checks the queue every few minutes and publishes what is due."""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta

from . import db
from .brands import load_brand
from .config import settings
from .notify import notify
from .publishers import PublishError, get_publisher

log = logging.getLogger(__name__)

WAKE = threading.Event()   # set() to make the runner check right away
_STOP = threading.Event()
_THREAD: threading.Thread | None = None


def stop() -> None:
    """Stop future work and wake an idle runner; allow an active publish to finish."""
    _STOP.set()
    WAKE.set()


def is_stopping() -> bool:
    return _STOP.is_set() and _THREAD is not None and _THREAD.is_alive()


def posting_delay(channel: str, now: datetime | None = None) -> tuple[datetime | None, str]:
    """Return the earliest time allowed by the channel's current safety limits."""
    now = now or db.now_utc()
    cfg = settings()["runner"]
    recent = db.posted_since(channel, db.iso(now - timedelta(hours=24)))
    waits = []
    limit = int(cfg["max_posts_per_day_per_channel"])
    if limit <= 0:
        return None, "Posting is disabled by the daily channel limit."
    if len(recent) >= limit:
        # Enough posts must leave the rolling window, including if the limit was lowered.
        until = db.parse(recent[-limit]["posted_at"]) + timedelta(hours=24, seconds=1)
        waits.append((until, "Daily limit for this channel reached."))
    if recent:
        minutes = int(cfg["min_minutes_between_posts"])
        until = db.parse(recent[-1]["posted_at"]) + timedelta(minutes=minutes)
        if until > now:
            waits.append((until, f"Waiting for the {minutes}-minute gap between posts."))
    return max(waits, key=lambda item: item[0]) if waits else (None, "")


def recover_interrupted() -> None:
    """A post left in 'posting' means the app died mid-publish. Never retry blindly (could double-post)."""
    for p in db.list_posts(statuses=["posting"]):
        msg = "Interrupted while posting (app closed or crashed). Check the Page, then reschedule or mark as posted."
        db.update_post(p["id"], status="failed", error=msg)
        db.log(p["id"], "error", msg)
        notify("Post interrupted", f"#{p['id']} ({p['brand']}): {msg}", p["id"])


def _fail(post: dict, msg: str, screenshot: str = "") -> None:
    db.update_post(post["id"], status="failed", error=msg, screenshot=screenshot or post.get("screenshot"))
    db.log(post["id"], "error", msg + (f" [screenshot: {screenshot}]" if screenshot else ""))
    notify("Post failed", f"#{post['id']} {post['brand']}/{post['channel']}: {msg}", post["id"])


def publish_post(post: dict, dry_run: bool = False) -> None:
    brand = load_brand(post["brand"])
    ch = brand.channel(post["channel"])
    pub = get_publisher(ch.get("publisher", ""))
    if dry_run:
        try:
            res = pub.publish(post, ch, dry_run=True)
            db.update_post(post["id"], screenshot=res.screenshot)
            db.log(post["id"], "info", f"{res.message} [screenshot: {res.screenshot}]")
        except PublishError as e:
            db.update_post(post["id"], screenshot=e.screenshot)
            db.log(post["id"], "error", f"Dry run failed: {e} [screenshot: {e.screenshot}]")
            notify("Dry run failed", f"#{post['id']}: {e}", post["id"])
        return
    try:
        res = pub.publish(post, ch)
    except PublishError as e:
        _fail(post, str(e), e.screenshot)
        return
    except Exception as e:  # noqa: BLE001
        log.exception("Publisher crashed")
        _fail(post, f"Unexpected error: {type(e).__name__}: {e}")
        return
    db.update_post(post["id"], status="posted", posted_at=db.iso(db.now_utc()), post_url=res.url,
                   screenshot=res.screenshot, error=None)
    db.log(post["id"], "info", f"{res.message} [screenshot: {res.screenshot}]")
    log.info("Posted #%s", post["id"])


def tick() -> None:
    now = db.now_utc()
    for post in db.due_posts(db.iso(now)):
        if _STOP.is_set():
            return
        if not post.get("approved_at"):
            _fail(post, "Scheduled without an approval record; not posting.")
            continue
        if post.get("window_end") and now > db.parse(post["window_end"]):
            _fail(post, "Missed its posting window (PC off or runner not running). Reschedule it in the dashboard.")
            continue
        try:
            brand = load_brand(post["brand"])
        except Exception as e:  # noqa: BLE001
            _fail(post, f"Brand profile problem: {e}")
            continue
        ch = brand.channel(post["channel"])
        if not ch or not ch.get("enabled", True):
            _fail(post, f"Channel '{post['channel']}' is not enabled in the brand profile.")
            continue
        until, reason = posting_delay(post["channel"], now)
        if reason:
            message = reason + (f" Earliest eligible time: {db.iso(until)}." if until else "")
            events = db.events(post["id"])
            if not events or events[0]["message"] != message:
                db.log(post["id"], "warn", message)
            continue
        if _STOP.is_set() or not db.claim_post(post["id"]):
            continue
        log.info("Publishing #%s (%s/%s)", post["id"], post["brand"], post["channel"])
        publish_post(db.get_post(post["id"]))
        return  # at most one post per tick: modest pace


def loop() -> None:
    log.info("Runner started")
    recover_interrupted()
    interval = max(1, int(settings()["runner"]["check_every_minutes"])) * 60
    while not _STOP.is_set():
        try:
            tick()
        except Exception as e:  # noqa: BLE001
            log.exception("Runner tick failed")
            notify("Runner error", str(e))
        if _STOP.is_set():
            break
        WAKE.wait(interval)
        WAKE.clear()
    log.info("Runner stopped")


def start_thread() -> threading.Thread:
    global _THREAD
    if _THREAD is not None and _THREAD.is_alive():
        return _THREAD
    _STOP.clear()
    WAKE.clear()
    t = threading.Thread(target=loop, name="runner", daemon=True)
    _THREAD = t
    t.start()
    return t
