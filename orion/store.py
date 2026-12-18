"""ORION's own SQLite store: reminders, leads, chat history, small key/value flags."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from .config import DB_PATH, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    due_at TEXT NOT NULL,              -- local time, YYYY-MM-DD HH:MM
    repeat TEXT DEFAULT 'none',        -- none | daily | weekly
    done INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS leads (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    domain TEXT UNIQUE NOT NULL,
    url TEXT NOT NULL,
    name TEXT,
    niche TEXT,
    location TEXT,
    emails TEXT DEFAULT '[]',
    phones TEXT DEFAULT '[]',
    score INTEGER DEFAULT 0,           -- 0-100, higher = site needs more work = better prospect
    issues TEXT DEFAULT '[]',
    facts TEXT DEFAULT '{}',
    status TEXT DEFAULT 'new',         -- new | drafted | contacted | replied | won | dismissed
    outreach TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chat (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    role TEXT NOT NULL,
    text TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def now_local() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


@contextmanager
def conn():
    ensure_dirs()
    c = sqlite3.connect(DB_PATH, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init() -> None:
    with conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
        if "images" not in {r[1] for r in c.execute("PRAGMA table_info(chat)")}:
            c.execute("ALTER TABLE chat ADD COLUMN images TEXT NOT NULL DEFAULT '[]'")


# ---- kv ----------------------------------------------------------------------------------

def kv_get(k: str) -> str | None:
    with conn() as c:
        r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return r["v"] if r else None


def kv_set(k: str, v: str) -> None:
    with conn() as c:
        c.execute("INSERT INTO kv (k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, v))


# ---- chat --------------------------------------------------------------------------------

def add_chat(role: str, text: str, image_ids=None) -> None:
    with conn() as c:
        c.execute("INSERT INTO chat (ts, role, text, images) VALUES (?,?,?,?)",
                  (now_local(), role, text, json.dumps(image_ids or [])))


def recent_chat(limit: int = 30) -> list[dict]:
    with conn() as c:
        rows = c.execute("SELECT * FROM chat ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{**dict(r), "images": json.loads(r["images"])} for r in reversed(rows)]


# ---- reminders ---------------------------------------------------------------------------

def add_reminder(text: str, due_at: str, repeat: str = "none") -> int:
    with conn() as c:
        return c.execute("INSERT INTO reminders (text, due_at, repeat, created_at) VALUES (?,?,?,?)",
                         (text, due_at, repeat, now_local())).lastrowid


def list_reminders(include_done: bool = False) -> list[dict]:
    q = "SELECT * FROM reminders" + ("" if include_done else " WHERE done=0") + " ORDER BY due_at"
    with conn() as c:
        return [dict(r) for r in c.execute(q).fetchall()]


def due_reminders() -> list[dict]:
    with conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM reminders WHERE done=0 AND due_at<=? ORDER BY due_at", (now_local(),)).fetchall()]


def update_reminder(rid: int, **fields) -> None:
    sets = ", ".join(f"{k}=?" for k in fields)
    with conn() as c:
        c.execute(f"UPDATE reminders SET {sets} WHERE id=?", [*fields.values(), rid])


def delete_reminder(rid: int) -> bool:
    with conn() as c:
        return c.execute("DELETE FROM reminders WHERE id=?", (rid,)).rowcount > 0


# ---- leads -------------------------------------------------------------------------------

def _lead(r) -> dict:
    d = dict(r)
    for k in ("emails", "phones", "issues", "facts"):
        try:
            d[k] = json.loads(d[k] or "null") or ([] if k != "facts" else {})
        except ValueError:
            d[k] = [] if k != "facts" else {}
    return d


def lead_exists(domain: str) -> bool:
    with conn() as c:
        return c.execute("SELECT 1 FROM leads WHERE domain=?", (domain,)).fetchone() is not None


def upsert_lead(domain: str, **f) -> int:
    for k in ("emails", "phones", "issues", "facts"):
        if k in f:
            f[k] = json.dumps(f[k])
    ts = now_local()
    with conn() as c:
        row = c.execute("SELECT id FROM leads WHERE domain=?", (domain,)).fetchone()
        if row:
            f["updated_at"] = ts
            c.execute(f"UPDATE leads SET {', '.join(k + '=?' for k in f)} WHERE id=?", [*f.values(), row["id"]])
            return row["id"]
        f.update(domain=domain, created_at=ts, updated_at=ts)
        return c.execute(f"INSERT INTO leads ({', '.join(f)}) VALUES ({', '.join('?' for _ in f)})",
                         list(f.values())).lastrowid


def get_lead(lid: int) -> dict | None:
    with conn() as c:
        r = c.execute("SELECT * FROM leads WHERE id=?", (lid,)).fetchone()
    return _lead(r) if r else None


def list_leads(status: str | None = None, limit: int = 50) -> list[dict]:
    q, args = "SELECT * FROM leads", []
    if status:
        q += " WHERE status=?"; args.append(status)
    else:
        q += " WHERE status!='dismissed'"
    q += " ORDER BY (status='new') DESC, score DESC, id DESC LIMIT ?"; args.append(limit)
    with conn() as c:
        return [_lead(r) for r in c.execute(q, args).fetchall()]


def update_lead(lid: int, **f) -> None:
    f["updated_at"] = now_local()
    with conn() as c:
        c.execute(f"UPDATE leads SET {', '.join(k + '=?' for k in f)} WHERE id=?", [*f.values(), lid])
