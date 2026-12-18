"""The audit trail: every decision and every refusal, each entry chained to the one before by its hash.

Tamper-evident, not tamper-proof: the database refuses UPDATE and DELETE on it, and `verify()` finds any entry that
was changed or removed by other means. Someone with the file can still replace the whole file; a copy of the last
hash kept elsewhere (the dashboard shows it) is what would reveal that.
"""
from __future__ import annotations

import hashlib
import json

from . import db

GENESIS = "0" * 64


def _digest(prev: str, ts: str, actor: str, action: str, subject: str, detail: str) -> str:
    return hashlib.sha256("\x1f".join((prev, ts, actor, action, subject, detail)).encode("utf-8")).hexdigest()


def log(actor: str, action: str, subject: str = "", **detail) -> str:
    """Append one entry; returns its hash."""
    text = json.dumps(detail, ensure_ascii=False, sort_keys=True, default=str)
    with db.conn() as c:
        c.execute("BEGIN IMMEDIATE")          # one writer at a time, so the chain never forks
        last = c.execute("SELECT hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
        prev = last["hash"] if last else GENESIS
        ts = db.now()
        h = _digest(prev, ts, actor, action, subject, text)
        c.execute("INSERT INTO audit (ts, actor, action, subject, detail, prev_hash, hash) VALUES (?,?,?,?,?,?,?)",
                  (ts, actor, action, subject, text, prev, h))
    return h


def verify() -> dict:
    """Recompute the chain. `ok` is False with the first broken entry's id when anything was altered."""
    prev, n = GENESIS, 0
    with db.conn() as c:
        for r in c.execute("SELECT * FROM audit ORDER BY id"):
            if r["prev_hash"] != prev or r["hash"] != _digest(prev, r["ts"], r["actor"], r["action"], r["subject"],
                                                              r["detail"]):
                return {"ok": False, "broken_at": r["id"], "entries": n}
            prev, n = r["hash"], n + 1
    return {"ok": True, "entries": n, "head": prev}
