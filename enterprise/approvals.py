"""Approvals: what only the owner may allow.

Agents can *request*. Granting happens in the dashboard (localhost), with the owner's passphrase once he has set
one (`python -m enterprise owner-passphrase`). The command line has no grant command on purpose.

The one thing pre-authorised by policy is an experiment that is read-only and costs nothing: no spend, no account
created, nothing published, nothing sent. Everything else waits.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from datetime import datetime, timedelta, timezone

from . import audit, db, guard
from .settings import cfg

KINDS = {
    "experiment": "run an experiment within its stated budget",
    "public_launch": "make something visible to the public",
    "ad_spend": "spend on advertising",
    "paid_subscription": "start or change a paid subscription",
    "account_creation": "create an account on an outside service",
    "budget_increase": "raise an experiment's or the month's budget",
    "financial_execution": "place a trade or move funds",
    "other": "another consequential outside action",
}


def request(kind: str, subject: str, summary: str, actor: str, amount_eur: float = 0.0) -> dict:
    guard.check()
    if kind not in KINDS:
        raise ValueError(f"unknown approval kind {kind!r}")
    if kind == "financial_execution":
        audit.log(actor, "refused_approval_request", subject, kind=kind, summary=summary)
        raise guard.Refused("Financial execution does not exist in this version: there is nothing to approve. "
                            "The engine is read-only and simulation-only.")
    status, via = "pending", ""
    if kind == "experiment" and subject.startswith("experiment:"):
        exp = db.one("SELECT mode, budget_eur FROM experiments WHERE id=?", int(subject.split(":")[1]))
        if (exp and exp["mode"] == "read_only_zero_cost" and not exp["budget_eur"]
                and "read_only_zero_cost" in (cfg("approvals.preapproved") or [])):
            status, via = "granted", "policy:read_only_zero_cost"
    with db.conn() as c:
        rid = c.execute("INSERT INTO approvals (kind, subject, summary, amount_eur, status, requested_by, requested_at,"
                        " decided_at, decided_via) VALUES (?,?,?,?,?,?,?,?,?)",
                        (kind, subject, summary, amount_eur, status, actor, db.now(),
                         db.now() if via else None, via)).lastrowid
    audit.log(actor, "approval_requested", subject, id=rid, kind=kind, amount_eur=amount_eur, status=status, via=via)
    return {"id": rid, "status": status, "via": via}


def granted(kind: str, subject: str) -> dict | None:
    """The newest live grant for this subject, or None."""
    limit = (datetime.now(timezone.utc) - timedelta(hours=cfg("approvals.expire_hours", 168))
             ).strftime("%Y-%m-%dT%H:%M:%SZ")
    return db.one("SELECT * FROM approvals WHERE kind=? AND subject=? AND status='granted' AND decided_at>=? "
                  "ORDER BY id DESC LIMIT 1", kind, subject, limit)


# ----------------------------------------------------------------------------------------- the owner's side

def _pass_file():
    from .settings import data_dir
    return data_dir() / "owner.pass"


def set_passphrase(passphrase: str) -> None:
    salt = os.urandom(16)
    h = hashlib.scrypt(passphrase.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1)
    _pass_file().write_text(salt.hex() + ":" + h.hex(), encoding="ascii")
    audit.log("owner", "passphrase_set", "approvals")


def passphrase_required() -> bool:
    return _pass_file().exists()


def _check_passphrase(passphrase: str) -> bool:
    if not passphrase_required():
        return True
    salt, h = _pass_file().read_text(encoding="ascii").strip().split(":")
    got = hashlib.scrypt((passphrase or "").encode("utf-8"), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1)
    return hmac.compare_digest(got.hex(), h)


def decide(approval_id: int, grant: bool, via: str, note: str = "", passphrase: str = "") -> dict:
    """The owner's decision. Called by the dashboard only; a wrong passphrase is refused and audited."""
    row = db.one("SELECT * FROM approvals WHERE id=?", approval_id)
    if not row or row["status"] != "pending":
        raise guard.Refused("No pending approval with that number.")
    if not _check_passphrase(passphrase):
        audit.log(via, "refused_decision", f"approval:{approval_id}", reason="wrong passphrase")
        raise guard.Refused("Wrong passphrase.")
    status = "granted" if grant else "denied"
    with db.conn() as c:
        c.execute("UPDATE approvals SET status=?, decided_at=?, decided_via=?, note=? WHERE id=?",
                  (status, db.now(), via, note, approval_id))
        if grant and row["kind"] == "budget_increase" and row["subject"].startswith("experiment:"):
            c.execute("UPDATE experiments SET budget_eur=? WHERE id=?",
                      (row["amount_eur"], int(row["subject"].split(":")[1])))
        if grant and row["kind"] == "experiment" and row["subject"].startswith("experiment:"):
            c.execute("UPDATE experiments SET status='approved' WHERE id=? AND status='proposed'",
                      (int(row["subject"].split(":")[1]),))
    audit.log(via, "approval_" + status, row["subject"], id=approval_id, kind=row["kind"],
              amount_eur=row["amount_eur"], note=note, passphrase_checked=passphrase_required())
    return {"id": approval_id, "status": status}


def resume(via: str, passphrase: str = "") -> None:
    """Lift the stop switch. Owner only, same proof as a grant."""
    if not _check_passphrase(passphrase):
        audit.log(via, "refused_resume", "engine", reason="wrong passphrase")
        raise guard.Refused("Wrong passphrase.")
    guard.stop_file().unlink(missing_ok=True)
    audit.log(via, "resume", "engine")
