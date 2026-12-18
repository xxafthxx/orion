"""Propositions and pursuits: what ORION proposes each morning, and what the owner's "yes" sets going.

A proposition is one concrete offer: "let me take this idea through research, challenge and a cheapest test".
The owner answers yes or no. A yes starts a *pursuit*: the idea is carried step by step, by cloud engineers that
ORION calls, until it either dies (rejected, knocked out), needs something only the owner can give, or has a
cheapest test ready to propose. Each pursuit has an allowance of expert calls, so a yes has a known price.

This module only decides: which propositions to make, and for a pursuit, what the next step is. It calls nobody.
ORION carries out the step it is told (orion/tools/business.py) and reports back with `record_step`.

A yes here authorises reading, research and simulation only. It is not an approval: anything that spends money,
goes public or contacts anyone still goes through approvals.py and waits for the owner there.
"""
from __future__ import annotations

from . import audit, db, guard, registry
from .settings import cfg

SCHEMA = """
CREATE TABLE IF NOT EXISTS propositions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, opportunity_id INTEGER NOT NULL, title TEXT NOT NULL, why TEXT NOT NULL,
    yes_starts TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open',      -- open | accepted | declined | withdrawn
    created_at TEXT NOT NULL, decided_at TEXT, decided_by TEXT DEFAULT '', reason TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS pursuits (
    id INTEGER PRIMARY KEY AUTOINCREMENT, opportunity_id INTEGER NOT NULL UNIQUE, state TEXT NOT NULL,   -- active | waiting_owner | ended
    calls_used INTEGER NOT NULL DEFAULT 0, call_budget INTEGER NOT NULL, last_step TEXT DEFAULT '', note TEXT DEFAULT '',
    started_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
"""
YES_STARTS = ("I research it from web sources, have a second engineer challenge it, answer the challenge, and come back "
              "with the cheapest test, or with the reason it is not worth one. Up to {n} expert calls on your "
              "subscriptions; nothing is spent, sent or published.")


def _init() -> None:
    with db.conn() as c:
        c.executescript(SCHEMA)


def _independent(opp: dict) -> dict | None:
    return db.one("SELECT * FROM challenges WHERE opportunity_id=? AND author!=? AND author NOT LIKE 'self:%' "
                  "ORDER BY id DESC LIMIT 1", opp["id"], opp["researcher"])


def refresh(limit: int = 3) -> list[dict]:
    """Make sure the best ideas nobody is pursuing each have an open proposition; return the open ones, best first."""
    _init()
    budget = int(cfg("pursuit.calls_per_idea", 6))
    busy = {r["opportunity_id"] for r in db.rows("SELECT opportunity_id FROM pursuits")}
    seen = {r["opportunity_id"] for r in db.rows("SELECT opportunity_id FROM propositions WHERE status IN ('open','declined')")}
    cands = [o for o in db.rows("SELECT * FROM opportunities WHERE stage IN ('discovery','scored','analysed')")
             if o["id"] not in busy and o["id"] not in seen and not o["blockers"]]
    cands.sort(key=lambda o: (0 if o["created_by"].startswith("owner") else 1, -o["ranked"], o["id"]))
    room = limit - db.one("SELECT COUNT(*) n FROM propositions WHERE status='open'")["n"]
    for o in cands[:max(0, room)]:
        ev = registry.evidence(o["id"])
        measured = sum(1 for e in ev if e["grade"] in ("A", "B"))
        why = (f"{'You asked about it. ' if o['created_by'].startswith('owner') else ''}Ranked {o['ranked']:g} with "
               f"{len(ev)} piece(s) of evidence, {measured} of them measured or independent."
               + (" Nobody has researched it yet." if not o["researcher"] else ""))
        with db.conn() as c:
            c.execute("INSERT INTO propositions (opportunity_id, title, why, yes_starts, created_at) VALUES (?,?,?,?,?)",
                      (o["id"], o["title"], why, YES_STARTS.format(n=budget), db.now()))
    return open_ones()


def open_ones() -> list[dict]:
    _init()
    return db.rows("SELECT p.*, o.slug, o.department, o.ranked FROM propositions p JOIN opportunities o ON o.id=p.opportunity_id "
                   "WHERE p.status='open' ORDER BY p.id")


def answer(number: int, yes: bool, by: str, reason: str = "") -> dict:
    """The owner's yes or no to a proposition, by its number in the list he was read (1 = first) or by its id."""
    guard.check()
    listed = open_ones()
    p = next((x for x in listed if x["id"] == number), None) or (listed[number - 1] if 0 < number <= len(listed) else None)
    if not p:
        raise LookupError("There is no open proposition with that number.")
    with db.conn() as c:
        c.execute("UPDATE propositions SET status=?, decided_at=?, decided_by=?, reason=? WHERE id=?",
                  ("accepted" if yes else "declined", db.now(), by, reason[:300], p["id"]))
    audit.log(by, "proposition_" + ("accepted" if yes else "declined"), p["slug"], id=p["id"], reason=reason[:200])
    if not yes:
        return {"proposition": p["title"], "answer": "no"}
    return {"proposition": p["title"], "answer": "yes", "pursuit": start(p["opportunity_id"], by)}


def start(opportunity_id: int, by: str) -> dict:
    _init()
    guard.check()
    existing = db.one("SELECT * FROM pursuits WHERE opportunity_id=?", opportunity_id)
    if existing:
        return existing
    with db.conn() as c:
        c.execute("INSERT INTO pursuits (opportunity_id, state, call_budget, started_at, updated_at) VALUES (?,?,?,?,?)",
                  (opportunity_id, "active", int(cfg("pursuit.calls_per_idea", 6)), db.now(), db.now()))
    audit.log(by, "pursuit_started", f"opportunity:{opportunity_id}")
    return db.one("SELECT * FROM pursuits WHERE opportunity_id=?", opportunity_id)


def next_step(p: dict) -> dict:
    """What this pursuit needs now. `do` is research | challenge | answer (ORION calls an engineer), or wait | owner | end."""
    opp = registry.get(p["opportunity_id"])
    if opp["stage"] in ("rejected", "shutdown"):
        return {"do": "end", "why": f"The idea was rejected: {opp['decision'][:200]}"}
    if opp["blockers"]:
        b = opp["blockers"][0]
        return {"do": "owner", "why": f"It is knocked out on {b['kind']} grounds ({b['note'][:160]}). Only you can lift that."}
    if not opp["researcher"]:
        return {"do": "research", "why": "Nobody has researched it yet."}
    ch = _independent(opp)
    if ch and ch["verdict"] == "reject":
        return {"do": "end", "why": f"{ch['author']} rejected it: {ch['points'][0][:200] if ch['points'] else ''}"}
    if ch and ch["verdict"] == "pass":
        ab = db.one("SELECT * FROM abilities WHERE opportunity_id=? AND status IN ('queued','building','needs_owner') ORDER BY id DESC",
                    opp["id"]) if db.one("SELECT name FROM sqlite_master WHERE name='abilities'") else None
        if ab and ab["status"] == "needs_owner":
            return {"do": "owner", "why": f"Its test needs an ability I may not build by myself: {ab['what'][:160]}"}
        if ab:
            return {"do": "wait", "why": "The code for its test is being built."}
        return {"do": "owner", "why": "It passed an independent challenge. The cheapest test is: "
                + str(opp["record"].get("required_experiments", ""))[-300:]}
    if p["calls_used"] >= p["call_budget"]:
        return {"do": "owner", "why": f"It has used its {p['call_budget']} expert calls without passing a challenge."
                + (f" Last verdict: {ch['verdict']}." if ch else "")}
    if ch is None or opp["updated_at"] > ch["ts"]:
        return {"do": "challenge", "why": "Its research has not been challenged since it was last changed."}
    return {"do": "answer", "why": f"{ch['author']} said revise; the research has to answer {len(ch['points'])} points."}


def record_step(pursuit_id: int, did: str, used_call: bool, note: str = "") -> dict:
    """ORION reports what it did; the pursuit moves to waiting or ended when the next step says so."""
    with db.conn() as c:
        c.execute("UPDATE pursuits SET calls_used=calls_used+?, last_step=?, note=?, updated_at=? WHERE id=?",
                  (int(used_call), did, note[:400], db.now(), pursuit_id))
    p = db.one("SELECT * FROM pursuits WHERE id=?", pursuit_id)
    nxt = next_step(p)
    state = {"end": "ended", "owner": "waiting_owner"}.get(nxt["do"], "active")
    with db.conn() as c:
        c.execute("UPDATE pursuits SET state=?, note=? WHERE id=?", (state, (nxt["why"] if state != "active" else note)[:400], pursuit_id))
    audit.log("orion", "pursuit_step", f"opportunity:{p['opportunity_id']}", did=did, state=state, calls=p["calls_used"])
    return {**db.one("SELECT * FROM pursuits WHERE id=?", pursuit_id), "next": nxt}


def active() -> list[dict]:
    _init()
    return db.rows("SELECT p.*, o.title, o.slug FROM pursuits p JOIN opportunities o ON o.id=p.opportunity_id "
                   "WHERE p.state='active' ORDER BY p.updated_at")


def listing() -> list[dict]:
    _init()
    return db.rows("SELECT p.*, o.title, o.slug, o.ranked, o.stage FROM pursuits p JOIN opportunities o ON o.id=p.opportunity_id "
                   "ORDER BY CASE p.state WHEN 'waiting_owner' THEN 0 WHEN 'active' THEN 1 ELSE 2 END, p.updated_at DESC LIMIT 20")
