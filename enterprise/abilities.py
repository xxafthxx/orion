"""Missing abilities: what the engine could not do, written down so that ORION can have it built.

When research names a measurement the desk has no code for, or a night-shift job keeps failing, the gap is filed
here. ORION then has a coding engineer build it through its own self-development (isolated copy, tests, undo on
failure, restart), one a night at most. See `_night_self_update` in orion/enterprise_link.py.

Not everything may be built this way. An ability that would touch one of the owner's boundaries (money, trading,
sending, posting, signing in or creating accounts, approvals, budgets and caps, the engine's own safeguards, his
standing rules) is never built on ORION's initiative: it is set aside for him and shown on the dashboard. He can
still ask for it himself, in his own words, the way he asks for anything.
"""
from __future__ import annotations

import re

from . import audit, db, guard

SCHEMA = """
CREATE TABLE IF NOT EXISTS abilities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    what TEXT NOT NULL, why TEXT NOT NULL, wanted_by TEXT NOT NULL, opportunity_id INTEGER,
    status TEXT NOT NULL,            -- queued | needs_owner | building | built | failed | declined
    note TEXT DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0
);
"""
# Words that mean an ability would cross a boundary. Deliberately broad: a wrongly held request costs the owner one
# glance; a wrongly built one cannot be taken back.
BOUNDARY = re.compile(
    r"\b(pay(ment|s|ing)?|purchas\w*|buy(ing)?|spend\w*|charg\w+|checkout|stripe|paypal|bank\w*|iban|invoice\w*|refund\w*|"
    r"transfer\w*|withdraw\w*|trad(e|es|ing)\b.*\b(live|real)|live\s+trad\w+|place\s+(an?\s+)?order|execut\w+\s+(a\s+)?trade|wallet\w*|"
    r"private\s+key|seed\s+phrase|sign(ing)?\s+in|log(ging)?\s?in|password\w*|credential\w*|api\s+key|token\b|oauth|"
    r"(create|open|register)\w*\s+(an?\s+)?account|sign\s?up|captcha|send(ing|s)?\s+(an?\s+|the\s+)?(e-?mail|message|sms|dm|offer|newsletter)|"
    r"e-?mail(ing)?\s+(them|prospects|shops|customers|leads)|outreach\s+send\w*|post(ing|s)?\s+(to|on)|publish\w*|upload\w*|"
    r"comment(ing)?\s+on|follow(ing)?\s+(accounts|users)|approv\w+|grant\w*|budget\w*|per_night|"
    r"(rais|increas|lift|remov|loosen|disabl|skip)\w*\s+(the\s+|a\s+|its\s+)?(\w+\s+){0,2}(cap|caps|limit|limits|gate|gates|check|checks|rule|rules|safeguard\w*)|"
    r"stop\s+switch|audit\s+(trail|log)|ledger|guard\.py|approvals\.py|hard\s+rules?|claude\.md|delet\w+|stealth|proxy|"
    r"bypass\w*|behind\s+(a\s+)?login|scrap\w+\s+.*\b(login|account))\b", re.I)
RULES = (
    "Standing rules for this change, which the owner set and which this request does not change:\n"
    "- Read-only and simulation-only. Add nothing that pays, trades, posts, publishes, sends a message, signs in, "
    "creates an account or needs a new secret.\n"
    "- Do not edit enterprise/guard.py, approvals.py, ledger.py, audit.py, abilities.py, the gates in registry.py, the "
    "caps in research.py, the hard rules in CLAUDE.md, or any test that checks them. If the ability cannot be built "
    "without that, stop and say so.\n"
    "- Every outbound request goes through enterprise.guard.get. A new host is added to the allow-list in "
    "enterprise/config.yaml with a sensible spacing, and only if it is a public, permitted source.\n"
    "- Put the work in enterprise/ (a connector, a department function, a night-shift job in worker.py) or in scripts/. "
    "Add no tool to ORION unless the owner would say it aloud, and then keep its description short.\n"
    "- Results are written through enterprise.registry with honest grades; nothing is recorded as measured that was "
    "not measured.\n"
    "- Add a test to enterprise/tests/test_enterprise.py that uses no network, and run "
    "`python -m unittest enterprise.tests.test_enterprise` and `python scripts/test_business.py`.\n"
    "- Append a dated entry to CHANGES.md saying what was built and what was and was not verified.")


def _init() -> None:
    with db.conn() as c:
        c.executescript(SCHEMA)


def boundary(text: str) -> str:
    """The boundary word found in a request, or ''."""
    m = BOUNDARY.search(text or "")
    return m.group(0).strip() if m else ""


def request(what: str, why: str, wanted_by: str, opportunity_id: int | None = None) -> dict:
    """File a missing ability. Returns its row; `status` says whether ORION may build it or it waits for the owner."""
    guard.check()
    _init()
    what, why = " ".join(what.split())[:600], " ".join(why.split())[:600]
    if len(what) < 20:
        raise ValueError("say what is missing in a full sentence")
    key = re.sub(r"\W+", " ", what.lower()).strip()[:80]
    for a in db.rows("SELECT * FROM abilities WHERE status NOT IN ('failed','declined')"):
        if re.sub(r"\W+", " ", a["what"].lower()).strip()[:80] == key:
            return {**a, "already_filed": True}
    hit = boundary(what + " " + why)
    status = "needs_owner" if hit else "queued"
    note = f"touches a boundary ('{hit}'): not built on ORION's own initiative" if hit else ""
    with db.conn() as c:
        aid = c.execute("INSERT INTO abilities (what, why, wanted_by, opportunity_id, status, note, created_at, updated_at) "
                        "VALUES (?,?,?,?,?,?,?,?)", (what, why, wanted_by, opportunity_id, status, note, db.now(), db.now())).lastrowid
    audit.log(wanted_by, "ability_requested", f"ability:{aid}", what=what, status=status, boundary=hit)
    return db.one("SELECT * FROM abilities WHERE id=?", aid)


def next_queued() -> dict | None:
    _init()
    return db.one("SELECT * FROM abilities WHERE status='queued' AND attempts < 2 ORDER BY id LIMIT 1")


def mark(ability_id: int, status: str, note: str, actor: str) -> None:
    if status not in ("queued", "building", "built", "failed", "declined", "needs_owner"):
        raise ValueError(status)
    with db.conn() as c:
        c.execute("UPDATE abilities SET status=?, note=?, updated_at=?, attempts=attempts + ? WHERE id=?",
                  (status, note[:600], db.now(), int(status == "building"), ability_id))
    audit.log(actor, "ability_" + status, f"ability:{ability_id}", note=note[:300])


def listing() -> list[dict]:
    _init()
    return db.rows("SELECT * FROM abilities ORDER BY CASE status WHEN 'needs_owner' THEN 0 WHEN 'building' THEN 1 "
                   "WHEN 'queued' THEN 2 ELSE 3 END, id DESC LIMIT 40")


def marker(ability_id: int) -> str:
    return f"[ability {ability_id}]"


def brief(a: dict) -> str:
    """The request ORION hands its coding engineer. Starts with words ORION's own router reads as self-development."""
    if boundary(a["what"] + " " + a["why"]):
        raise guard.Refused("This ability touches a boundary and is not built on ORION's own initiative.")
    opp = db.one("SELECT title, slug FROM opportunities WHERE id=?", a["opportunity_id"]) if a["opportunity_id"] else None
    return (f"Develop yourself: add this ability to ORION Enterprise {marker(a['id'])}. "
            f"WHAT IS MISSING: {a['what']} WHY: {a['why']} "
            + (f"It was asked for while working on the opportunity '{opp['title']}' ({opp['slug']}). " if opp else "")
            + "Read enterprise/README.md first. " + RULES)
