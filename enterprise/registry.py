"""The opportunity registry and its lifecycle: what must be true before an idea may move a stage.

Stages (the owner's eleven): discovery, scored, researched, challenged, proposed, approved, experimenting, analysed,
then launched / operating / expanded, or rejected / shutdown. `advance()` is the only way to move, and each move
is checked against the gate for its target. A refusal says what is missing and is written to the audit trail.
"""
from __future__ import annotations

import json
import re

from . import approvals, audit, db, guard, scoring

# The research record. Source evidence is the evidence table; the rest are these fields.
FIELDS = {
    "business_model": "How it makes money, from whom, how often",
    "hypothesis": "The customer demand or financial hypothesis, stated so that it can be shown false",
    "competitors": "Who already does this, with their prices and size where known",
    "existing_solutions": "What people use today instead, including doing nothing",
    "differentiation": "What we would do that those do not",
    "required_capital": "Money needed before the first sale or trade, in EUR",
    "operating_expenses": "Recurring costs per month, in EUR",
    "revenue_scenarios": "Low / expected / high revenue AND profit, each with the assumption it rests on",
    "time_to_first_revenue": "How long until the first actual euro",
    "automation_potential": "What can run alone and what still needs the owner",
    "technical_feasibility": "Can it be built here, with what",
    "scalability": "What limits growth",
    "risks": "What can go wrong, most likely first",
    "regulatory": "Licences, taxes, platform rules, consumer law",
    "required_experiments": "The cheapest tests that would change our mind",
    "evidence_confidence": "How far the evidence can be trusted and what is still unknown",
}
# How far a source can be trusted.
GRADES = {
    "A": "Measured by us from primary data, or stated by an official / regulatory source",
    "B": "Independent third-party data with a known method",
    "C": "Community signal or anecdote: forum posts, reviews, a competitor's own marketing",
    "D": "Claim, projection or modelled revenue: influencer figures, estimate tools, model output. Never proof",
}
KIND_MAX_GRADE = {"measurement": "A", "official": "A", "dataset": "B", "third_party": "B", "community": "C",
                  "claim": "D", "projection": "D"}
DEPARTMENTS = ("quant", "media", "commerce", "ventures")

NEXT = {
    "discovery": ["scored", "rejected"],
    "scored": ["researched", "rejected"],
    "researched": ["challenged", "rejected"],
    "challenged": ["proposed", "researched", "rejected"],
    "proposed": ["approved", "rejected"],
    "approved": ["experimenting", "rejected"],
    "experimenting": ["analysed"],
    "analysed": ["launched", "researched", "proposed", "rejected"],
    "launched": ["operating", "shutdown"],
    "operating": ["expanded", "shutdown"],
    "expanded": ["operating", "shutdown"],
    "rejected": ["discovery"],
    "shutdown": [],
}
STAGES = list(NEXT)


# Knock-outs: reasons that stop an idea whatever it scores (from the owner's brief). A score cannot buy these off.
KNOCKOUTS = {
    "legal": "A law, licence or platform rule forbids it or has not been cleared",
    "financial_risk": "It could lose more than the owner has agreed to risk",
    "rights": "Commercial rights to an asset, name or data are missing",
    "unreliable_data": "The evidence it rests on cannot be trusted",
}


class Gate(guard.Refused):
    """A stage change that the lifecycle does not allow yet."""


def get(ref: int | str) -> dict:
    row = db.one("SELECT * FROM opportunities WHERE id=? OR slug=?", ref if isinstance(ref, int) else -1, str(ref))
    if not row:
        raise LookupError(f"no opportunity {ref!r}")
    return row


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60]


def similar_lessons(text: str, limit: int = 5) -> list[dict]:
    """Lessons from failed work that share words with `text`: read before repeating a mistake."""
    words = {w for w in re.findall(r"[a-z]{4,}", text.lower())} - {"with", "from", "that", "this", "have", "will"}
    scored = []
    for l in db.rows("SELECT * FROM lessons ORDER BY id DESC"):
        hit = len(words & set(re.findall(r"[a-z]{4,}", (l["text"] + " " + l["tags"]).lower())))
        if hit >= 2:
            scored.append((hit, l))
    return [l for _, l in sorted(scored, key=lambda x: -x[0])[:limit]]


def create(title: str, department: str, hypothesis: str, actor: str, slug: str = "", record: dict | None = None) -> dict:
    """Register a discovery. A department that does not exist yet is written `proposed:<name>`."""
    guard.check()
    if department not in DEPARTMENTS and not department.startswith("proposed:"):
        raise ValueError(f"department must be one of {DEPARTMENTS} or 'proposed:<name>'")
    slug = slug or _slug(title)
    existing = db.one("SELECT id FROM opportunities WHERE slug=?", slug)
    if existing:
        return {**get(existing["id"]), "existed": True}
    rec = {"hypothesis": hypothesis, **(record or {})}
    with db.conn() as c:
        oid = c.execute("INSERT INTO opportunities (slug, title, department, record, created_by, created_at, updated_at)"
                        " VALUES (?,?,?,?,?,?,?)", (slug, title, department, json.dumps(rec, ensure_ascii=False), actor,
                                                    db.now(), db.now())).lastrowid
        c.execute("INSERT INTO transitions (opportunity_id, from_stage, to_stage, actor, reason, ts) VALUES (?,?,?,?,?,?)",
                  (oid, None, "discovery", actor, "discovered", db.now()))
    audit.log(actor, "opportunity_created", slug, department=department)
    return {**get(oid), "lessons_to_read": similar_lessons(title + " " + hypothesis)}


def add_evidence(ref, kind: str, grade: str, source_name: str, summary: str, actor: str, source_url: str = "",
                 data: dict | None = None, stance: int = 1) -> int:
    """Attach a source. The kind limits the grade: a claim or a projection is D whatever the caller says."""
    guard.check()
    opp = get(ref)
    if kind not in KIND_MAX_GRADE or grade not in GRADES:
        raise ValueError(f"kind must be one of {list(KIND_MAX_GRADE)}, grade one of {list(GRADES)}")
    ceiling = KIND_MAX_GRADE[kind]
    if scoring.RANK[grade] > scoring.RANK[ceiling]:
        grade = ceiling
    with db.conn() as c:
        eid = c.execute("INSERT INTO evidence (opportunity_id, kind, grade, stance, source_name, source_url, summary, "
                        "data, collected_by, collected_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (opp["id"], kind, grade, max(-1, min(1, stance)), source_name, source_url, summary,
                         json.dumps(data or {}, ensure_ascii=False, default=str), actor, db.now())).lastrowid
    audit.log(actor, "evidence_added", opp["slug"], id=eid, kind=kind, grade=grade, stance=stance, source=source_name)
    return eid


def evidence(ref) -> list[dict]:
    return db.rows("SELECT * FROM evidence WHERE opportunity_id=? ORDER BY id", get(ref)["id"])


def set_record(ref, fields: dict, actor: str, as_researcher: bool = False) -> dict:
    guard.check()
    opp = get(ref)
    unknown = set(fields) - set(FIELDS)
    if unknown:
        raise ValueError(f"unknown record fields: {sorted(unknown)}")
    rec = {**opp["record"], **{k: v for k, v in fields.items() if str(v).strip()}}
    with db.conn() as c:
        c.execute("UPDATE opportunities SET record=?, updated_at=?, researcher=CASE WHEN ? THEN ? ELSE researcher END "
                  "WHERE id=?", (json.dumps(rec, ensure_ascii=False), db.now(), int(as_researcher), actor, opp["id"]))
    audit.log(actor, "record_updated", opp["slug"], fields=sorted(fields))
    return get(opp["id"])


def set_scores(ref, scores: dict, actor: str) -> dict:
    """Score the criteria. Caps and confidence are applied by `scoring.compute`, not by the caller."""
    guard.check()
    opp = get(ref)
    merged = {**{k: {"score": v["asked"], "why": v["why"], "evidence": v["evidence"]}
                 for k, v in opp["scores"].items()}, **scores}
    res = scoring.compute(merged, {e["id"]: e for e in evidence(opp["id"])})
    with db.conn() as c:
        c.execute("UPDATE opportunities SET scores=?, score=?, confidence=?, ranked=?, updated_at=? WHERE id=?",
                  (json.dumps(res["scores"], ensure_ascii=False), res["score"], res["confidence"], res["ranked"],
                   db.now(), opp["id"]))
    audit.log(actor, "scored", opp["slug"], score=res["score"], confidence=res["confidence"], ranked=res["ranked"],
              capped=[k for k, v in res["scores"].items() if v["capped"]])
    return res


def challenge(ref, author: str, verdict: str, points: list[str]) -> int:
    """The independent challenge. The author must not be the one who wrote the research."""
    guard.check()
    opp = get(ref)
    if verdict not in ("pass", "revise", "reject"):
        raise ValueError("verdict is pass, revise or reject")
    if not points:
        raise ValueError("a challenge lists its objections, even when it passes")
    if author == opp["researcher"]:
        audit.log(author, "refused_challenge", opp["slug"], reason="author wrote the research")
        raise Gate("The challenger must be someone other than the researcher.")
    with db.conn() as c:
        cid = c.execute("INSERT INTO challenges (opportunity_id, author, verdict, points, ts) VALUES (?,?,?,?,?)",
                        (opp["id"], author, verdict, json.dumps(points, ensure_ascii=False), db.now())).lastrowid
    audit.log(author, "challenged", opp["slug"], verdict=verdict, points=len(points))
    return cid


def block(ref, kind: str, note: str, actor: str) -> dict:
    """Knock an opportunity out: it cannot advance, whatever its score, until the block is lifted."""
    guard.check()
    opp = get(ref)
    if kind not in KNOCKOUTS or len(note.strip()) < 15:
        raise ValueError(f"a knock-out is one of {list(KNOCKOUTS)} with a sentence saying why")
    blockers = [*opp["blockers"], {"kind": kind, "note": note.strip(), "by": actor, "at": db.now()}]
    with db.conn() as c:
        c.execute("UPDATE opportunities SET blockers=?, updated_at=? WHERE id=?",
                  (json.dumps(blockers, ensure_ascii=False), db.now(), opp["id"]))
    audit.log(actor, "knocked_out", opp["slug"], kind=kind, note=note)
    return get(opp["id"])


def unblock(ref, kind: str, reason: str, actor: str) -> dict:
    """Lift a knock-out, saying what settled it (for a legal one: the source that cleared it)."""
    guard.check()
    opp = get(ref)
    if len(reason.strip()) < 20 or not any(b["kind"] == kind for b in opp["blockers"]):
        raise ValueError("name a standing knock-out and say what settled it")
    with db.conn() as c:
        c.execute("UPDATE opportunities SET blockers=?, updated_at=? WHERE id=?",
                  (json.dumps([b for b in opp["blockers"] if b["kind"] != kind], ensure_ascii=False), db.now(), opp["id"]))
    audit.log(actor, "knock_out_lifted", opp["slug"], kind=kind, reason=reason)
    return get(opp["id"])


def lesson(department: str, text: str, actor: str, opportunity_id: int | None = None,
           experiment_id: int | None = None, tags: str = "") -> int:
    with db.conn() as c:
        lid = c.execute("INSERT INTO lessons (opportunity_id, experiment_id, department, text, tags, ts) "
                        "VALUES (?,?,?,?,?,?)", (opportunity_id, experiment_id, department, text, tags, db.now())).lastrowid
    audit.log(actor, "lesson", department, id=lid)
    return lid


# --------------------------------------------------------------------------------------------- experiments

def propose_experiment(ref, title: str, hypothesis: str, method: str, success: str, abandon: str, mode: str,
                       actor: str, budget_eur: float = 0.0, max_days: int = 14) -> dict:
    """Write the experiment down before it runs. A budget above zero is a request, not money."""
    guard.check()
    opp = get(ref)
    if mode not in ("read_only_zero_cost", "simulation", "real"):
        raise ValueError("mode is read_only_zero_cost, simulation or real")
    if mode == "read_only_zero_cost" and budget_eur:
        raise ValueError("a read-only zero-cost experiment has no budget")
    if mode == "real" and not db.one("SELECT id FROM challenges WHERE opportunity_id=? AND verdict='pass' AND author!=? "
                                     "AND author NOT LIKE 'self:%' ORDER BY id DESC LIMIT 1", opp["id"], opp["researcher"]):
        audit.log(actor, "refused_experiment", opp["slug"], reason="no independent challenge", title=title)
        raise Gate("An experiment that spends money or touches the outside world needs a passed challenge written by "
                   "a different agent than the researcher (a 'self:' challenge only covers read-only work).")
    for name, text in (("hypothesis", hypothesis), ("method", method), ("success", success), ("abandon", abandon)):
        if len(text.strip()) < 15:
            raise ValueError(f"the experiment's {name} must be written out")
    with db.conn() as c:
        eid = c.execute("INSERT INTO experiments (opportunity_id, title, hypothesis, method, success, abandon, mode, "
                        "budget_eur, max_days, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (opp["id"], title, hypothesis, method, success, abandon, mode, 0.0, max_days, actor,
                         db.now())).lastrowid
    audit.log(actor, "experiment_proposed", opp["slug"], id=eid, mode=mode, asked_budget_eur=budget_eur)
    ask = approvals.request("experiment", f"experiment:{eid}", f"{opp['title']}: {title} ({mode})", actor, budget_eur)
    if budget_eur:
        approvals.request("budget_increase", f"experiment:{eid}", f"Budget of {budget_eur:.2f} EUR for: {title}",
                          actor, budget_eur)
    if ask["status"] == "granted":
        with db.conn() as c:
            c.execute("UPDATE experiments SET status='approved' WHERE id=?", (eid,))
    return {"id": eid, "approval": ask}


def start_experiment(exp_id: int, actor: str) -> None:
    guard.check()
    exp = db.one("SELECT * FROM experiments WHERE id=?", exp_id)
    if not exp or exp["status"] != "approved" or not approvals.granted("experiment", f"experiment:{exp_id}"):
        audit.log(actor, "refused_start", f"experiment:{exp_id}", status=exp and exp["status"])
        raise Gate("This experiment has no live approval.")
    with db.conn() as c:
        c.execute("UPDATE experiments SET status='running', started_at=? WHERE id=?", (db.now(), exp_id))
    audit.log(actor, "experiment_started", f"experiment:{exp_id}")


def finish_experiment(exp_id: int, result: dict, conclusion: str, outcome: str, actor: str) -> None:
    """Record what was measured and what it means against the criteria written beforehand."""
    if outcome not in ("pass", "fail", "inconclusive"):
        raise ValueError("outcome is pass, fail or inconclusive")
    exp = db.one("SELECT * FROM experiments WHERE id=?", exp_id)
    if not exp or exp["status"] != "running":
        raise Gate("Only a running experiment can be finished.")
    with db.conn() as c:
        c.execute("UPDATE experiments SET status='analysed', result=?, conclusion=?, outcome=?, ended_at=? WHERE id=?",
                  (json.dumps(result, ensure_ascii=False, default=str), conclusion, outcome, db.now(), exp_id))
    audit.log(actor, "experiment_finished", f"experiment:{exp_id}", outcome=outcome)


def correct_experiment(exp_id: int, correction: str, actor: str) -> None:
    """Add a dated correction to a finished experiment's conclusion. The original words stay; nothing is rewritten."""
    guard.check()
    exp = db.one("SELECT * FROM experiments WHERE id=?", exp_id)
    if not exp or exp["status"] != "analysed" or len(correction.strip()) < 30:
        raise ValueError("a correction is a full sentence added to a finished experiment")
    with db.conn() as c:
        c.execute("UPDATE experiments SET conclusion=? WHERE id=?",
                  (exp["conclusion"] + f"\n\nCORRECTION {db.now()[:10]} ({actor}): {correction.strip()}", exp_id))
    audit.log(actor, "experiment_corrected", f"experiment:{exp_id}", correction=correction.strip())


def experiments(ref=None) -> list[dict]:
    if ref is None:
        return db.rows("SELECT * FROM experiments ORDER BY id DESC")
    return db.rows("SELECT * FROM experiments WHERE opportunity_id=? ORDER BY id DESC", get(ref)["id"])


# ---------------------------------------------------------------------------------------------- lifecycle

def _gate(opp: dict, to: str, reason: str) -> str | None:
    """Why this move is not allowed yet, or None."""
    ev = evidence(opp["id"])
    rec = opp["record"]
    exps = experiments(opp["id"])
    if opp.get("blockers") and to not in ("rejected", "shutdown"):
        return "knocked out (" + "; ".join(f"{b['kind']}: {b['note']}" for b in opp["blockers"]) + ")"
    if to == "scored":
        if not rec.get("hypothesis") or not ev:
            return "needs a hypothesis and at least one piece of evidence"
        if not opp["scores"]:
            return "has not been scored"
    elif to == "researched":
        if opp["stage"] == "scored" and opp["ranked"] < scoring.cfg("scoring.research_threshold", 55) \
                and "owner" not in reason.lower():
            return (f"ranked {opp['ranked']} is under the research threshold; give a reason naming the owner's "
                    "decision to research it anyway")
        missing = [f for f in FIELDS if not str(rec.get(f, "")).strip()]
        if missing:
            return "research record incomplete: " + ", ".join(missing)
        if len(ev) < 3 or len({e["source_name"] for e in ev}) < 2:
            return "needs at least three pieces of evidence from at least two sources"
        if not any(e["grade"] in ("A", "B") for e in ev):
            return "needs at least one piece of evidence graded A or B (measured or independent data)"
        if not opp["researcher"]:
            return "the research record has no named researcher"
    elif to == "challenged":
        ch = db.one("SELECT * FROM challenges WHERE opportunity_id=? ORDER BY id DESC LIMIT 1", opp["id"])
        if not ch:
            return "no independent challenge has been written"
        if ch["verdict"] != "pass":
            return f"the challenge's verdict is '{ch['verdict']}': answer it or reject the opportunity"
    elif to == "proposed":
        if not any(e["status"] in ("proposed", "approved") for e in exps):
            return "no experiment has been proposed"
    elif to == "approved":
        if not any(e["status"] == "approved" and approvals.granted("experiment", f"experiment:{e['id']}") for e in exps):
            return "no experiment has the owner's approval (or a policy pre-approval)"
    elif to == "experimenting":
        if not any(e["status"] == "running" for e in exps):
            return "no experiment is running"
    elif to == "analysed":
        if not any(e["status"] == "analysed" and e["conclusion"] for e in exps) or any(e["status"] == "running" for e in exps):
            return "an experiment must be finished with a written conclusion, and none still running"
    elif to == "launched":
        if not any(e["outcome"] == "pass" and e["mode"] == "real" for e in exps):
            return "no real-world experiment has passed (a read-only measurement cannot justify a launch)"
        if not approvals.granted("public_launch", f"opportunity:{opp['id']}"):
            return "a public launch needs the owner's approval"
    elif to in ("rejected", "shutdown", "discovery"):
        if len(reason.strip()) < 20:
            return "say why, in a sentence that a later reader can learn from"
    return None


def advance(ref, to: str, actor: str, reason: str = "") -> dict:
    """Move an opportunity one stage. Refusals are audited; a rejection is stored as a lesson."""
    guard.check()
    opp = get(ref)
    if to not in NEXT.get(opp["stage"], []):
        audit.log(actor, "refused_transition", opp["slug"], frm=opp["stage"], to=to, reason="not a permitted step")
        raise Gate(f"'{opp['stage']}' cannot move to '{to}'. Allowed: {NEXT.get(opp['stage'])}")
    why = _gate(opp, to, reason)
    if why:
        audit.log(actor, "refused_transition", opp["slug"], frm=opp["stage"], to=to, reason=why)
        raise Gate(f"{opp['slug']} cannot move to '{to}': {why}.")
    with db.conn() as c:
        c.execute("UPDATE opportunities SET stage=?, updated_at=?, decision=CASE WHEN ?!='' THEN ? ELSE decision END "
                  "WHERE id=?", (to, db.now(), reason, reason, opp["id"]))
        c.execute("INSERT INTO transitions (opportunity_id, from_stage, to_stage, actor, reason, ts) VALUES (?,?,?,?,?,?)",
                  (opp["id"], opp["stage"], to, actor, reason, db.now()))
    audit.log(actor, "transition", opp["slug"], frm=opp["stage"], to=to, reason=reason)
    if to in ("rejected", "shutdown"):
        lesson(opp["department"], f"{opp['title']}: {reason}", actor, opportunity_id=opp["id"], tags=to)
    return get(opp["id"])


def ranking() -> list[dict]:
    return db.rows("SELECT id, slug, title, department, stage, score, confidence, ranked, decision, updated_at, blockers, "
                   "(SELECT e.outcome || ': ' || e.conclusion FROM experiments e WHERE e.opportunity_id=opportunities.id "
                   "AND e.status='analysed' ORDER BY e.id DESC LIMIT 1) AS finding "
                   "FROM opportunities ORDER BY CASE stage WHEN 'rejected' THEN 1 WHEN 'shutdown' THEN 1 ELSE 0 END, "
                   "ranked DESC, id")
