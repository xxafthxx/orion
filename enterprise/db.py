"""The registry database (SQLite). One file holds opportunities, evidence, experiments, money and the audit trail."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone

from .settings import data_dir

SCHEMA = """
CREATE TABLE IF NOT EXISTS opportunities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    department TEXT NOT NULL,            -- quant | media | commerce | ventures | proposed:<name>
    stage TEXT NOT NULL DEFAULT 'discovery',
    record TEXT NOT NULL DEFAULT '{}',   -- the research record (registry.FIELDS)
    scores TEXT NOT NULL DEFAULT '{}',   -- criterion -> {score, why, evidence:[ids], capped}
    score REAL DEFAULT 0,                -- 0-100 before confidence
    confidence REAL DEFAULT 0,           -- 0-1, how good the evidence under the score is
    ranked REAL DEFAULT 0,               -- score discounted by confidence: what the ranking uses
    researcher TEXT DEFAULT '',          -- who wrote the deep research (the challenger must be someone else)
    decision TEXT DEFAULT '',            -- why it was accepted, rejected or sent back
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id INTEGER NOT NULL REFERENCES opportunities(id),
    kind TEXT NOT NULL,                  -- measurement | official | dataset | third_party | community | claim | projection
    grade TEXT NOT NULL,                 -- A | B | C | D (registry.GRADES)
    stance INTEGER NOT NULL DEFAULT 1,   -- 1 supports the opportunity, -1 counts against it, 0 neutral
    source_name TEXT NOT NULL,
    source_url TEXT DEFAULT '',
    summary TEXT NOT NULL,
    data TEXT DEFAULT '{}',
    collected_by TEXT NOT NULL,
    collected_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id INTEGER NOT NULL,
    from_stage TEXT, to_stage TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT DEFAULT '', ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS challenges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id INTEGER NOT NULL,
    author TEXT NOT NULL,
    verdict TEXT NOT NULL,               -- pass | revise | reject
    points TEXT NOT NULL,                -- JSON list of objections and what would answer each
    ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS experiments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id INTEGER NOT NULL,
    title TEXT NOT NULL,
    hypothesis TEXT NOT NULL,            -- written before the run
    method TEXT NOT NULL,
    success TEXT NOT NULL,               -- measurable: what result counts as a pass
    abandon TEXT NOT NULL,               -- measurable: what result ends it
    mode TEXT NOT NULL,                  -- read_only_zero_cost | simulation | real
    budget_eur REAL NOT NULL DEFAULT 0,
    max_days INTEGER NOT NULL DEFAULT 14,
    status TEXT NOT NULL DEFAULT 'proposed',   -- proposed | approved | running | analysed | abandoned
    result TEXT DEFAULT '{}',
    conclusion TEXT DEFAULT '',
    outcome TEXT DEFAULT '',             -- pass | fail | inconclusive
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL, started_at TEXT, ended_at TEXT
);
CREATE TABLE IF NOT EXISTS lessons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    opportunity_id INTEGER, experiment_id INTEGER,
    department TEXT NOT NULL, text TEXT NOT NULL, tags TEXT DEFAULT '', ts TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ledger (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    business TEXT NOT NULL,              -- department, or an opportunity slug once it is a business
    experiment_id INTEGER,
    kind TEXT NOT NULL,                  -- revenue | refund | cost_one_time | cost_recurring | infrastructure
    reality TEXT NOT NULL,               -- actual | simulated   (never added together)
    amount_eur REAL NOT NULL,            -- always positive; the kind says which way it goes
    memo TEXT NOT NULL, actor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS approvals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,                  -- approvals.KINDS
    subject TEXT NOT NULL,               -- e.g. experiment:3
    summary TEXT NOT NULL,
    amount_eur REAL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending',    -- pending | granted | denied | expired
    requested_by TEXT NOT NULL, requested_at TEXT NOT NULL,
    decided_at TEXT, decided_via TEXT DEFAULT '', note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    department TEXT NOT NULL, name TEXT NOT NULL, status TEXT NOT NULL,   -- running | done | failed | stopped
    detail TEXT DEFAULT '', started_at TEXT NOT NULL, ended_at TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, subject TEXT NOT NULL,
    detail TEXT NOT NULL, prev_hash TEXT NOT NULL, hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (            -- what the night shift wants the owner to know; ORION reads these out
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, level TEXT NOT NULL DEFAULT 'info',
    speak INTEGER NOT NULL DEFAULT 0, announced INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS videos (video_id TEXT PRIMARY KEY, niche TEXT, channel TEXT, title TEXT, subject TEXT,
                                   first_seen TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS channels (channel_id TEXT PRIMARY KEY, title TEXT, niche TEXT, subs INTEGER, video_count INTEGER,
                                     country TEXT, source TEXT, first_seen TEXT NOT NULL, checked_at TEXT);
CREATE TABLE IF NOT EXISTS video_views (video_id TEXT NOT NULL, ts TEXT NOT NULL, views INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS video_views_id ON video_views (video_id, ts);
CREATE TABLE IF NOT EXISTS netlog (day TEXT NOT NULL, host TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (day, host));
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
-- The audit trail and the money book are append-only: the database itself refuses edits.
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ledger_no_update BEFORE UPDATE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS ledger_no_delete BEFORE DELETE ON ledger BEGIN SELECT RAISE(ABORT, 'ledger is append-only'); END;
CREATE TRIGGER IF NOT EXISTS evidence_no_delete BEFORE DELETE ON evidence BEGIN SELECT RAISE(ABORT, 'evidence is kept'); END;
"""

_ready: set[str] = set()


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def conn(name: str = "enterprise.db"):
    """A committed connection. Writers queue (30 s) instead of failing while the collector is busy."""
    path = data_dir() / name
    c = sqlite3.connect(path, timeout=30)
    c.row_factory = sqlite3.Row
    if str(path) not in _ready:
        c.execute("PRAGMA journal_mode=WAL")
        if name == "enterprise.db":
            c.executescript(SCHEMA)
            if "blockers" not in {r[1] for r in c.execute("PRAGMA table_info(opportunities)")}:
                c.execute("ALTER TABLE opportunities ADD COLUMN blockers TEXT NOT NULL DEFAULT '[]'")
        _ready.add(str(path))
    try:
        yield c
        c.commit()
    finally:
        c.close()


def rows(sql: str, *args) -> list[dict]:
    with conn() as c:
        return [unpack(r) for r in c.execute(sql, args).fetchall()]


def one(sql: str, *args) -> dict | None:
    r = rows(sql, *args)
    return r[0] if r else None


JSON_COLUMNS = {"record", "scores", "data", "result", "points", "detail", "blockers"}


def unpack(row: sqlite3.Row) -> dict:
    """A row as a dict with its JSON columns decoded."""
    d = dict(row)
    for k in JSON_COLUMNS & d.keys():
        try:
            d[k] = json.loads(d[k]) if d[k] else {}
        except (TypeError, ValueError):
            pass
    return d
