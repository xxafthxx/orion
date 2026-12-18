"""SQLite queue + store.

Post statuses: draft -> approved -> scheduled -> posting -> posted | failed  (plus rejected).
'approved' means approved but without a time yet; approving a post that has a time makes it
'scheduled'. 'posting' is held only while a publisher is working, so a crash mid-post is
detected on the next start instead of posting twice.
All timestamps are UTC ISO strings (YYYY-MM-DDTHH:MM:SS+00:00), so they sort as text.
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .config import DB_PATH, ensure_dirs

STATUSES = ["draft", "approved", "scheduled", "posting", "posted", "failed", "rejected"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    brand TEXT NOT NULL,
    channel TEXT NOT NULL,
    kind TEXT NOT NULL,
    angle TEXT,
    topic TEXT,
    text TEXT NOT NULL,
    hashtags TEXT DEFAULT '',
    link TEXT DEFAULT '',
    image_path TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'draft',
    scheduled_at TEXT,
    window_end TEXT,
    week TEXT,
    attempts INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    approved_at TEXT,
    posted_at TEXT,
    post_url TEXT,
    error TEXT,
    screenshot TEXT
);
CREATE INDEX IF NOT EXISTS posts_status ON posts(status, scheduled_at);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER,
    ts TEXT NOT NULL,
    level TEXT NOT NULL,
    message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    post_id INTEGER,
    seen INTEGER DEFAULT 0
);
-- Filled by the feedback loop (later milestone).
CREATE TABLE IF NOT EXISTS metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL,
    ts TEXT NOT NULL,
    likes INTEGER, comments INTEGER, shares INTEGER, clicks INTEGER, reach INTEGER
);
CREATE TABLE IF NOT EXISTS jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    brand TEXT,
    status TEXT NOT NULL,
    message TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT
);
"""


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat()


def parse(s: str | None) -> datetime | None:
    return datetime.fromisoformat(s) if s else None


def _connect() -> sqlite3.Connection:
    ensure_dirs()
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c


@contextmanager
def conn():
    c = _connect()
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init() -> None:
    with conn() as c:
        c.executescript(SCHEMA)
        cols = {r["name"] for r in c.execute("PRAGMA table_info(posts)")}
        for col in ("angle", "template", "visual", "theme", "variants"):  # added after the first release
            if col not in cols:
                c.execute(f"ALTER TABLE posts ADD COLUMN {col} TEXT")


def theme_counts(brand: str, names: list[str]) -> dict[str, int]:
    if not names:
        return {}
    with conn() as c:
        rows = c.execute(
            f"SELECT theme, COUNT(*) AS n FROM posts WHERE brand=? AND status!='rejected' "
            f"AND theme IN ({','.join('?' for _ in names)}) GROUP BY theme", [brand, *names]).fetchall()
    return {r["theme"]: r["n"] for r in rows}


def angle_last_used(brand: str, angles: list[str]) -> dict[str, str]:
    if not angles:
        return {}
    with conn() as c:
        rows = c.execute(
            f"SELECT angle, MAX(created_at) AS t FROM posts WHERE brand=? AND status!='rejected' "
            f"AND angle IN ({','.join('?' for _ in angles)}) GROUP BY angle", [brand, *angles]).fetchall()
    return {r["angle"]: r["t"] for r in rows}


# ---- posts -------------------------------------------------------------------------------

def add_post(**fields) -> int:
    ts = iso(now_utc())
    fields.setdefault("status", "draft")
    fields["created_at"] = fields["updated_at"] = ts
    cols = ", ".join(fields)
    qs = ", ".join("?" for _ in fields)
    with conn() as c:
        cur = c.execute(f"INSERT INTO posts ({cols}) VALUES ({qs})", list(fields.values()))
        pid = cur.lastrowid
    log(pid, "info", f"Created as {fields['status']}")
    return pid


def get_post(pid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
    return dict(r) if r else None


def update_post(pid: int, **fields) -> None:
    fields["updated_at"] = iso(now_utc())
    sets = ", ".join(f"{k}=?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE posts SET {sets} WHERE id=?", [*fields.values(), pid])


def claim_post(pid: int, from_status: str = "scheduled") -> bool:
    """Atomically move a post to 'posting'. False if someone else got it first."""
    with conn() as c:
        cur = c.execute(
            "UPDATE posts SET status='posting', attempts=attempts+1, updated_at=? WHERE id=? AND status=?",
            (iso(now_utc()), pid, from_status),
        )
        return cur.rowcount == 1


def delete_post(pid: int) -> None:
    with conn() as c:
        c.execute("DELETE FROM posts WHERE id=?", (pid,))
        c.execute("DELETE FROM events WHERE post_id=?", (pid,))


def list_posts(brand: str | None = None, statuses: list[str] | None = None,
               start: str | None = None, end: str | None = None, order: str = "scheduled_at") -> list[dict]:
    q, args = "SELECT * FROM posts WHERE 1=1", []
    if brand:
        q += " AND brand=?"; args.append(brand)
    if statuses:
        q += f" AND status IN ({','.join('?' for _ in statuses)})"; args += statuses
    if start:
        q += " AND scheduled_at>=?"; args.append(start)
    if end:
        q += " AND scheduled_at<?"; args.append(end)
    q += " ORDER BY " + {"scheduled_at": "scheduled_at IS NULL, scheduled_at, id",
                         "recent": "COALESCE(posted_at, updated_at) DESC"}[order]
    with conn() as c:
        return [dict(r) for r in c.execute(q, args).fetchall()]


def due_posts(now: str) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM posts WHERE status='scheduled' AND scheduled_at<=? ORDER BY scheduled_at", (now,)
        ).fetchall()]


def posted_since(channel: str, since: str) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM posts WHERE channel=? AND status='posted' AND posted_at>=? ORDER BY posted_at",
            (channel, since),
        ).fetchall()]


def recent_topics(brand: str, limit: int = 30) -> list[str]:
    with conn() as c:
        rows = c.execute(
            "SELECT topic, text FROM posts WHERE brand=? AND status!='rejected' ORDER BY id DESC LIMIT ?",
            (brand, limit),
        ).fetchall()
    return [r["topic"] or r["text"][:80] for r in rows]


# ---- events / notifications / jobs -----------------------------------------------------

def log(post_id: int | None, level: str, message: str) -> None:
    with conn() as c:
        c.execute("INSERT INTO events (post_id, ts, level, message) VALUES (?,?,?,?)",
                  (post_id, iso(now_utc()), level, message))


def events(post_id: int) -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM events WHERE post_id=? ORDER BY id DESC", (post_id,)).fetchall()]


def add_notification(title: str, message: str, post_id: int | None = None) -> None:
    with conn() as c:
        c.execute("INSERT INTO notifications (ts, title, message, post_id) VALUES (?,?,?,?)",
                  (iso(now_utc()), title, message, post_id))


def notifications(unseen_only: bool = False, limit: int = 50) -> list[dict]:
    q = "SELECT * FROM notifications" + (" WHERE seen=0" if unseen_only else "") + " ORDER BY id DESC LIMIT ?"
    with conn() as c:
        return [dict(r) for r in c.execute(q, (limit,)).fetchall()]


def mark_notifications_seen() -> None:
    with conn() as c:
        c.execute("UPDATE notifications SET seen=1 WHERE seen=0")


def start_job(kind: str, brand: str | None) -> int:
    with conn() as c:
        return c.execute("INSERT INTO jobs (kind, brand, status, started_at) VALUES (?,?,?,?)",
                         (kind, brand, "running", iso(now_utc()))).lastrowid


def finish_job(jid: int, status: str, message: str) -> None:
    with conn() as c:
        c.execute("UPDATE jobs SET status=?, message=?, finished_at=? WHERE id=?",
                  (status, message, iso(now_utc()), jid))


def latest_job(kind: str, brand: str | None) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM jobs WHERE kind=? AND brand IS ? ORDER BY id DESC LIMIT 1",
                      (kind, brand)).fetchone()
    return dict(r) if r else None
