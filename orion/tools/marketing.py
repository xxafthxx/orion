"""ORION's side of the marketing engine (orion/marketing, moved in from the stand-alone Marketing Agent).

These tools read the queue, start the runner, open a post for review and start a week of drafts. No tool here
approves or publishes: approval is the owner's own click on the review pages, and the runner only sends posts that
carry that approval.
"""
from __future__ import annotations

from .. import control

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yaml

from .. import config
from ..hub import hub
from ..marketing import live
from . import Ctx, tool

live.install()          # the planner and renderer report their steps to the HUD from now on


def mk_path() -> Path:
    return Path(config.get("marketing.path", str(config.ROOT / "data" / "marketing")))


def dashboard_url() -> str:
    """The review and approval pages, served by ORION itself under /marketing."""
    from .. import security
    return f"http://{security.expected_host()}/marketing"


def brands() -> dict[str, dict]:
    out = {}
    for p in sorted((mk_path() / "brands").glob("*/profile.yaml")):
        try:
            out[p.parent.name] = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except Exception:  # noqa: BLE001
            pass
    return out


def page_urls() -> dict[str, str]:
    out = {}
    for slug, prof in brands().items():
        for ch in (prof.get("channels") or {}).values():
            if isinstance(ch, dict) and ch.get("page_url"):
                out[slug] = ch["page_url"]
                break
    return out


def is_running() -> bool:
    """Is the publishing runner (a thread in this process) switched on?"""
    from ..marketing import runner
    return bool(runner._THREAD and runner._THREAD.is_alive() and not runner._STOP.is_set())


def ensure_running() -> bool:
    """Switch the runner on. A test copy never runs it, so a test can never publish."""
    if is_running():
        return True
    if config.TEST or not (mk_path() / "brands").is_dir():
        return False
    from ..marketing import db as mdb, runner
    from ..marketing.dashboard import app as pages
    mdb.init()
    runner.start_thread()
    pages.STATE["runner_enabled"] = True
    return True


def _rows(q: str, args: tuple = ()) -> list[dict]:
    db = mk_path() / "data" / "agent.db"
    if not db.exists():
        return []
    c = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        return [dict(r) for r in c.execute(q, args).fetchall()]
    except sqlite3.Error:
        return []
    finally:
        c.close()


def _local(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        return datetime.fromisoformat(ts).astimezone()
    except ValueError:
        return None


def _fmt(ts: str | None) -> str:
    d = _local(ts)
    return d.strftime("%a %d %b %H:%M") if d else "no time set"


def _brief(p: dict) -> dict:
    return {"id": p["id"], "brand": p["brand"], "kind": p["kind"], "topic": (p.get("topic") or p["text"])[:70],
            "when": _fmt(p.get("scheduled_at")), "status": p["status"],
            "media": "video" if str(p.get("image_path") or "").lower().endswith(".mp4") else "image"}


def snapshot() -> dict:
    """Queue state for the HUD panel, reminders and the marketing_status tool."""
    now = datetime.now(timezone.utc)
    posts = _rows("SELECT * FROM posts WHERE status IN ('draft','approved','scheduled','posting','failed') "
                  "ORDER BY scheduled_at IS NULL, scheduled_at, id")
    by = lambda s: [p for p in posts if p["status"] == s]  # noqa: E731
    scheduled = by("scheduled")
    week_ago = (now - timedelta(days=7)).replace(microsecond=0).isoformat()
    posted7 = _rows("SELECT COUNT(*) AS n FROM posts WHERE status='posted' AND posted_at>=?", (week_ago,))
    last = _rows("SELECT * FROM posts WHERE status='posted' ORDER BY posted_at DESC LIMIT 1")
    return {
        "running": is_running(),
        "counts": {s: len(by(s)) for s in ("draft", "approved", "scheduled", "failed")},
        "posted_last_7_days": posted7[0]["n"] if posted7 else 0,
        "next_scheduled": [_brief(p) for p in scheduled[:5]],
        "next_at": scheduled[0]["scheduled_at"] if scheduled else None,
        "drafts": [_brief(p) for p in by("draft")[:8]],
        "failed": [{**_brief(p), "error": (p.get("error") or "")[:140]} for p in by("failed")[:5]],
        "last_posted": ({**_brief(last[0]), "posted": _fmt(last[0].get("posted_at"))} if last else None),
    }


MEDIA_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
               ".mp4": "video/mp4"}


def _media(path: str) -> Path | None:
    """A post's picture or reel, only if it really is a media file inside the agent's own media folder."""
    if not path:
        return None
    try:
        f, root = Path(path).resolve(), (mk_path() / "data" / "media").resolve()
    except OSError:
        return None
    return f if f.is_relative_to(root) and f.suffix.lower() in MEDIA_TYPES and f.is_file() else None


def media_file(post_id: int) -> Path | None:
    """The file behind /api/marketing/media/<id>: looked up by post id, never by a path from the page."""
    rows = _rows("SELECT image_path FROM posts WHERE id=?", (int(post_id),))
    return _media(str(rows[0]["image_path"] or "")) if rows else None


def _card(p: dict) -> dict:
    posted = p["status"] == "posted"
    at = _local(p.get("posted_at") if posted else p.get("scheduled_at"))
    return {**_brief(p), "text": (p.get("text") or "")[:1500], "hashtags": p.get("hashtags") or "",
            "link": p.get("link") or "", "angle": p.get("angle") or "", "error": (p.get("error") or "")[:300],
            "day": at.strftime("%Y-%m-%d") if at else "", "time": at.strftime("%H:%M") if at else "",
            "when": _fmt(p.get("posted_at") if posted else p.get("scheduled_at")),
            "post_url": (p.get("post_url") or "") if posted else "", "has_media": _media(str(p.get("image_path") or "")) is not None}


def studio() -> dict:
    """Everything the HUD's Marketing studio window shows. Read-only: ORION never approves or publishes."""
    since = (datetime.now(timezone.utc) - timedelta(days=45)).replace(microsecond=0).isoformat()
    posts = _rows("SELECT * FROM posts WHERE status IN ('draft','approved','scheduled','posting','failed') "
                  "OR (status='posted' AND posted_at>=?) ORDER BY COALESCE(posted_at, scheduled_at, created_at) DESC "
                  "LIMIT 150", (since,))
    today = datetime.now().astimezone().date()
    return {**snapshot(), "today": today.isoformat(), "week_start": (today - timedelta(days=today.weekday())).isoformat(),
            "brands": list(brands()), "posts": [_card(p) for p in posts]}


def shot_file(post_id: int) -> Path | None:
    """The agent's own screenshot of a post after publishing (proof of the result), from its screenshots folder only."""
    rows = _rows("SELECT screenshot FROM posts WHERE id=?", (int(post_id),))
    try:
        f = Path(str(rows[0]["screenshot"] or "")).resolve() if rows and rows[0]["screenshot"] else None
        root = (mk_path() / "data" / "screenshots").resolve()
    except OSError:
        return None
    return f if f and f.is_relative_to(root) and f.suffix.lower() == ".png" and f.is_file() else None


def publish_watch(state: dict) -> list[dict]:
    """What moved in the agent's publishing since the last call, for the HUD's Transmission window.

    Read-only: ORION watches the agent publish what the owner approved; it never publishes itself. `state` is the
    caller's dict; the first call only takes a bearing, so old events are not replayed."""
    top = _rows("SELECT COALESCE(MAX(id),0) AS n FROM events")
    newest = top[0]["n"] if top else 0
    posting = {r["id"] for r in _rows("SELECT id FROM posts WHERE status='posting'")}
    if "last" not in state:
        state.update(last=newest, posting=posting)
        return []
    fresh = _rows("SELECT post_id, message FROM events WHERE id>? AND post_id IS NOT NULL ORDER BY id", (state["last"],))
    asked = {r["post_id"] for r in fresh if "post now requested" in str(r["message"]).lower()}
    touched = {r["post_id"] for r in fresh}
    was = state["posting"]
    out = []
    for post_id in sorted(asked | posting | was | touched):
        rows = _rows("SELECT * FROM posts WHERE id=?", (post_id,))
        if not rows:
            continue
        p = rows[0]
        if p["status"] == "posting":
            stage = "posting" if post_id not in was or post_id in touched else ""
        elif p["status"] in ("posted", "failed"):
            stage = p["status"] if post_id in was or post_id in touched else ""
        else:
            stage = "queued" if post_id in asked else ""
        if not stage:
            continue
        events = _rows("SELECT ts, level, message FROM events WHERE post_id=? ORDER BY id DESC LIMIT 6", (post_id,))
        out.append({"post": _card(p), "stage": stage, "channel": p.get("channel") or "",
                    "has_shot": shot_file(post_id) is not None,
                    "events": [{"ts": (_local(e["ts"]) or datetime.now()).strftime("%H:%M:%S"), "level": e["level"],
                                "text": str(e["message"]).split(" [screenshot:")[0][:200]} for e in reversed(events)]})
    state.update(last=newest, posting=posting)
    return out


@tool("marketing_status", "State of the marketing agent's post queue: drafts waiting for approval, scheduled posts and "
      "reels with times, failures, what was posted last. Use for 'what is scheduled', 'anything to approve', "
      "'did the post go out'.", label="marketing queue")
def marketing_status(ctx: Ctx) -> dict:
    ctx.progress("Reading the marketing queue")
    s = snapshot()
    if not s["running"]:
        s["note"] = "The marketing agent is not running, so nothing will be posted until it is started."
    return s


@tool("marketing_start", "Start the marketing agent (its runner posts approved items on schedule) if it is not running.",
      label="start marketing agent")
def marketing_start(ctx: Ctx) -> str:
    ctx.progress("Starting the marketing runner")
    return "The marketing runner is on; approved posts go out on schedule." if ensure_running() else \
        "I could not start the runner (a test copy never runs it, and it needs the brands folder)."


@tool("marketing_open_post", "Open one post or reel from the marketing queue in the dashboard so the user can review, "
      "edit and approve it. Approval is always done by the user there.",
      {"post_id": {"type": "integer"}}, ["post_id"], label="open post")
def marketing_open_post(ctx: Ctx, post_id: int) -> str:
    if not _rows("SELECT id FROM posts WHERE id=?", (int(post_id),)):
        raise RuntimeError(f"There is no post {post_id} in the marketing queue.")
    hub.emit("marketing_review", path=f"/post/{int(post_id)}")
    return f"Post {post_id} is open in the review window on my screen. Approving it is your click there."


@tool("marketing_generate_week", "Ask the marketing agent to write a new week of draft posts and reels for a brand. "
      "They are drafts only; nothing is published without the user's approval. Takes 1-2 minutes.",
      {"brand": {"type": "string", "description": "Brand slug; leave empty for the default brand"}},
      label="draft a week of posts")
def marketing_generate_week(ctx: Ctx, brand: str = "") -> str:
    slugs = list(brands())
    if not slugs:
        return "No brands found in the marketing agent."
    slug = brand if brand in slugs else slugs[0]
    if config.TEST:
        return f"Test copy: a week of {slug} drafts would be written now (nothing was generated)."
    ctx.progress(f"Starting a week of {slug} posts")
    control.check()
    answer = live.generate(slug)
    if answer != "started":
        return answer
    return (f"I am writing a week of drafts for {slug} now. The Production window on my screen shows each post being "
            "written and each picture or reel being made; it takes a few minutes. They are drafts for your approval.")


@tool("marketing_stats", "Marketing results: how many posts went out, by type and theme, engagement metrics if collected. "
      "Use for 'statistics', 'how are the posts doing', 'conversion'.",
      {"days": {"type": "integer", "description": "Look-back window in days, default 30"}}, label="marketing statistics")
def marketing_stats(ctx: Ctx, days: int = 30) -> dict:
    ctx.progress(f"Collecting the last {days} days")
    since = (datetime.now(timezone.utc) - timedelta(days=int(days or 30))).replace(microsecond=0).isoformat()
    posted = _rows("SELECT * FROM posts WHERE status='posted' AND posted_at>=? ORDER BY posted_at DESC", (since,))
    failed = _rows("SELECT COUNT(*) AS n FROM posts WHERE status='failed' AND updated_at>=?", (since,))
    def tally(key):
        out: dict[str, int] = {}
        for p in posted:
            out[p.get(key) or "none"] = out.get(p.get(key) or "none", 0) + 1
        return out
    m = _rows("SELECT COALESCE(SUM(likes),0) likes, COALESCE(SUM(comments),0) comments, COALESCE(SUM(shares),0) shares, "
              "COALESCE(SUM(clicks),0) clicks, COALESCE(SUM(reach),0) reach, COUNT(*) n FROM metrics WHERE ts>=?", (since,))
    metrics = m[0] if m else {"n": 0}
    out = {"days": days, "posted": len(posted), "failed": failed[0]["n"] if failed else 0,
           "by_kind": tally("kind"), "by_theme": tally("theme"),
           "recent": [{"id": p["id"], "kind": p["kind"], "posted": _fmt(p["posted_at"]),
                       "topic": (p.get("topic") or p["text"])[:60]} for p in posted[:5]]}
    if metrics.get("n"):
        out["engagement"] = {k: metrics[k] for k in ("likes", "comments", "shares", "clicks", "reach")}
    else:
        out["engagement"] = ("Not collected yet: the marketing agent's metrics milestone (likes, comments, clicks) is "
                             "not built. Sales and audit conversions are on the site admin page and in Stripe; "
                             "offer to open 'site admin' or 'stripe'.")
    return out


# ---- making and managing posts by voice (orion/marketing/actions.py) ---------------------------------------------
# Writing, editing and rejecting happen at once. Deleting, approving and posting only PREPARE the action: the owner's
# own "confirm" (checked by code in server.py, not by the model) carries it out, once for the whole batch.

WHICH = {"type": "string", "enum": ["", "drafts", "approved", "scheduled", "failed", "all"],
         "description": "A whole group instead of ids: drafts, approved, scheduled, failed, or all (everything not yet posted)."}
IDS = {"type": "array", "items": {"type": "integer"}, "description": "Post numbers, e.g. [31, 32]. Leave empty when using 'which'."}
CHANNEL = {"type": "string", "description": "Only this channel: facebook, linkedin or instagram. Empty for every channel."}
LIMIT = {"type": "integer", "description": "At most this many posts, soonest first (e.g. 10 for 'ten posts'). 0 = no limit."}


def _selected(post_ids, which, channel, limit) -> list[dict]:
    from ..marketing import actions
    posts = actions.select(post_ids or [], which or "", channel or "", int(limit or 0))
    if not posts:
        raise RuntimeError("No posts match that. Use marketing with action queue to see the queue and its post numbers.")
    return posts


@tool("marketing_write_post",
      "Write ONE new marketing post as a draft, with its picture or reel, in the brand's voice. Use for 'write a post "
      "about ...', 'make a LinkedIn post about ...', 'create a Facebook post on ...'. It is a draft: nothing is "
      "published. Takes about a minute; the Production window shows it being written.",
      {"topic": {"type": "string", "description": "What the post is about, in the user's words"},
       "channel": {"type": "string", "description": "facebook, linkedin or instagram. Default facebook."},
       "kind": {"type": "string", "description": "tip, offer, question, showcase or use_case. Default tip."},
       "when": {"type": "string", "description": "Optional time: 'YYYY-MM-DD HH:MM', 'today HH:MM' or 'tomorrow HH:MM'."}},
      ["topic"], label="write a post", background=True)
def marketing_write_post(ctx: Ctx, topic: str, channel: str = "", kind: str = "tip", when: str = "") -> str:
    from ..marketing import actions, planner
    from ..marketing.brands import load_brand
    slugs = list(brands())
    if not slugs:
        raise RuntimeError("No brands found for marketing.")
    brand = load_brand(slugs[0])
    key = (channel or "facebook").lower().replace(" ", "_")
    match = [c for c in brand.channels() if key in c]
    if not match:
        raise RuntimeError(f"The channel '{channel}' is not switched on. On now: " + ", ".join(brand.channels()))
    at = actions.parse_when(when, brand.tz) if when.strip() else None
    if config.TEST:
        return f"Test copy: a {kind} post about '{topic}' for {match[0]} would be written now (nothing was generated)."
    ctx.progress(f"Writing a {kind} post for {match[0].replace('_', ' ')}")
    control.check()
    try:
        pid = planner.write_post(slugs[0], match[0], (kind or "tip").lower(), topic.strip(), at)
    except Exception as e:  # noqa: BLE001
        live.emit("error", message=str(e)[:300])
        raise RuntimeError(f"The post could not be written: {e}") from e
    hub.emit("marketing", **snapshot())
    return (f"Post {pid} is written and saved as a draft for {match[0].replace('_', ' ')}"
            + (f", set for {at:%A %d %B %H:%M}" if at else ", with no time yet") + ". It needs your approval before it goes out.")


@tool("marketing_edit_post",
      "Change a marketing post that has not gone out: new text, hashtags, link, or a new time. Use for 'change the "
      "text of post 31 to ...', 'move post 31 to Friday 10:00', 'reschedule post 31'. New wording puts an approved "
      "post back to draft.",
      {"post_id": {"type": "integer"},
       "text": {"type": "string", "description": "The complete new text. Leave empty to keep the text."},
       "hashtags": {"type": "string", "description": "New hashtags, space separated. Empty to keep."},
       "when": {"type": "string", "description": "New time: 'YYYY-MM-DD HH:MM', 'today HH:MM' or 'tomorrow HH:MM'. Empty to keep."},
       "link": {"type": "string", "description": "New link. Empty to keep."}},
      ["post_id"], label="edit post")
def marketing_edit_post(ctx: Ctx, post_id: int, text: str = "", hashtags: str = "", when: str = "", link: str = "") -> str:
    from ..marketing import actions
    ctx.progress(f"Editing post {post_id}")
    try:
        out = actions.edit(int(post_id), text, hashtags, when, link)
    except ValueError as e:
        raise RuntimeError(f"Post {post_id} was not changed: {e}") from e
    hub.emit("marketing", **snapshot())
    return f"Post {post_id}: {out}"


@tool("marketing_remove_posts",
      "Reject or delete marketing posts that have not gone out: one, several, or a whole group. Use for 'reject post "
      "31', 'delete post 31', 'delete all drafts', 'remove ten posts', 'clear the failed posts'. reject keeps the "
      "post in history and happens at once; delete erases it and waits for the user to say confirm (once for all of "
      "them).",
      {"action": {"type": "string", "enum": ["reject", "delete"], "description": "reject (default) or delete (permanent)."},
       "post_ids": IDS, "which": WHICH, "channel": CHANNEL, "limit": LIMIT},
      [], label="remove posts")
def marketing_remove_posts(ctx: Ctx, action: str = "reject", post_ids: list | None = None, which: str = "",
                           channel: str = "", limit: int = 0) -> str:
    from ..marketing import actions
    posts = _selected(post_ids, which, channel, limit)
    if (action or "reject").lower() == "delete":
        return actions.request("delete", posts)
    done, failed = [], []
    for p in posts:
        try:
            actions.reject(p["id"])
            done.append(p["id"])
        except ValueError as e:
            failed.append(f"#{p['id']}: {e}")
    hub.emit("marketing", **snapshot())
    return (f"Rejected {len(done)} post{'s' if len(done) != 1 else ''}: {actions.summary([p for p in posts if p['id'] in done])}."
            + (" Not rejected: " + "; ".join(failed[:4]) + "." if failed else ""))


@tool("marketing_approve_posts",
      "Approve marketing posts so they go out at their scheduled time, or approve and post them right now. Use for "
      "'approve post 31', 'approve all drafts', 'approve the LinkedIn drafts', 'post it now', 'publish post 31 now'. "
      "Nothing is approved or posted until the user says confirm (once for all of them); say what it covers and ask.",
      {"post_ids": IDS, "which": WHICH, "channel": CHANNEL, "limit": LIMIT,
       "post_now": {"type": "boolean", "description": "true = also send it right away instead of at its scheduled time."}},
      [], label="approve posts")
def marketing_approve_posts(ctx: Ctx, post_ids: list | None = None, which: str = "", channel: str = "", limit: int = 0,
                            post_now: bool = False) -> str:
    from ..marketing import actions
    posts = _selected(post_ids, which, channel, limit)
    return actions.request("post_now" if post_now else "approve", posts)
