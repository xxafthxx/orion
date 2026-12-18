"""The executive dashboard: one page on localhost, fed by one JSON document built from the registry.

It is also the only place a grant, a denial or a resume can be given. Every request is authenticated (see auth.py):
an access key or session cookie on its own server, ORION's desktop session at /enterprise. State-changing requests
must also be same-origin, and grants and resumes ask for the owner's passphrase once one is set.
"""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from . import abilities, approvals, audit, auth, db, guard, ledger, pursuit, registry
from .settings import ROOT, cfg, secret

app = FastAPI(title="ORION Enterprise", docs_url=None, redoc_url=None, openapi_url=None)

PUBLIC = {("GET", "/"), ("HEAD", "/"), ("POST", "/auth/session")}   # the bare page (no data) and the key exchange


def _refuse(request: Request, status: int, reason: str) -> JSONResponse:
    audit.log("dashboard", "refused", f"{request.method} {request.url.path}", reason=reason)
    return JSONResponse({"detail": reason}, status_code=status)


@app.middleware("http")
async def authenticate(request: Request, call_next):
    """No request is trusted for what its own headers claim: each one proves it holds the key or a session."""
    if request.scope.get(auth.ORION_SCOPE_FLAG) is True:       # set by ORION's server after its own desktop gate
        return await call_next(request)
    if not auth.host_ok(request.headers.get("host")) or not auth.loopback(request.client.host if request.client else None):
        return _refuse(request, 403, "Forbidden host.")
    if request.method not in auth.SAFE_METHODS and not auth.origin_ok(request.headers.get("origin")):
        return _refuse(request, 403, "Not from the dashboard.")
    if (request.method, request.url.path) not in PUBLIC:
        if not (auth.session_ok(request.cookies.get(auth.COOKIE)) or auth.key_ok(auth.bearer(request.headers.get("authorization")))):
            return _refuse(request, 401, "Authentication required: open the dashboard from `python -m enterprise dashboard`.")
    resp = await call_next(request)
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "SAMEORIGIN"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; form-action 'self'; frame-ancestors 'self'; base-uri 'none'; object-src 'none'")
    return resp


@app.post("/auth/session")
def auth_session(request: Request):
    """Swap the launcher's access key (sent in a header, never in a URL) for an HttpOnly session cookie."""
    if not auth.key_ok(request.headers.get("x-enterprise-key", "")[:200]):
        audit.log("dashboard", "refused", "POST /auth/session", reason="wrong key")
        raise HTTPException(401, "Wrong or expired access key: open the address the launcher printed.")
    resp = Response(status_code=204)
    resp.set_cookie(auth.COOKIE, auth.session_value(), httponly=True, samesite="strict", path="/")
    return resp


def next_actions() -> list[dict]:
    """What would move things forward, worked out from the gates rather than written by a model."""
    acts = []
    for a in db.rows("SELECT * FROM approvals WHERE status='pending' ORDER BY id"):
        acts.append({"who": "owner", "what": f"Decide approval #{a['id']}: {a['summary']}"
                     + (f" ({a['amount_eur']:.0f} EUR)" if a["amount_eur"] else "")})
    for o in db.rows("SELECT * FROM opportunities WHERE stage NOT IN ('rejected','shutdown') ORDER BY ranked DESC"):
        if o["stage"] == "analysed" and not any(e["outcome"] == "pass" and e["mode"] == "real"
                                                for e in registry.experiments(o["id"])):
            independent = db.one("SELECT id FROM challenges WHERE opportunity_id=? AND verdict='pass' AND author!=? AND "
                                 "author NOT LIKE 'self:%'", o["id"], o["researcher"])
            acts.append({"who": "owner", "what": f"{o['title']}: no real-world test has been run yet. "
                         + ("Next: propose the real-world test for approval." if independent else
                            "Before a real-world test can even be proposed, have a different agent (Codex, or a fresh "
                            "Claude session) write the independent challenge. ")
                         + " Tests named in the record: " + str(o["record"].get("required_experiments", ""))[:260]})
            continue
        for to in registry.NEXT.get(o["stage"], []):
            if to in ("rejected", "shutdown", "discovery") or (o["stage"] == "analysed" and to != "launched"):
                continue
            why = registry._gate(o, to, "")
            if why and "under the research threshold" in why:
                break                               # parked by its own score: not an action, it is in the ranking
            acts.append({"who": "agent" if why and "owner" not in why else "owner" if why else "agent",
                         "what": f"{o['title']}: " + (f"to reach '{to}', {why}" if why else f"ready to move to '{to}'")})
            break
    for a in abilities.listing():
        if a["status"] == "needs_owner":
            acts.append({"who": "owner", "what": f"ORION is missing an ability it may not build by itself ({a['note']}): {a['what'][:200]} "
                         "If you want it, ask ORION for it in your own words."})
    if not secret("YOUTUBE_API_KEY"):
        acts.append({"who": "owner", "what": "Media: add a free YouTube Data API key (YOUTUBE_API_KEY in .env) so the "
                     "scout can find small channels and read subscriber counts. Without it only seeded channels are read."})
    if not approvals.passphrase_required():
        acts.append({"who": "owner", "what": "Set an approval passphrase (python -m enterprise owner-passphrase): until "
                     "then a grant from this page is not proof that it was you."})
    return acts


def worker_state() -> dict:
    """Is the night shift alive, and when did each job last run?"""
    from . import worker
    hb = worker.kv_get("work:heartbeat") or {}
    return {"alive": worker.alive(), "pid": hb.get("pid"), "quiet_hours": cfg("work.quiet_hours"),
            "jobs": worker.kv_get("work:stats", {}), "every_minutes": cfg("work.every_minutes", {}),
            "funding90": worker.kv_get("quant:funding90", {}), "quant_days": (worker.kv_get("quant:days", []) or [])[-7:]}


def state() -> dict:
    opps = registry.ranking()
    stages = {}
    for o in opps:
        stages[o["stage"]] = stages.get(o["stage"], 0) + 1
    depts = {}
    for d in registry.DEPARTMENTS:
        mine = [o for o in opps if o["department"] == d]
        depts[d] = {"opportunities": len(mine), "live": sum(1 for o in mine if o["stage"] not in ("rejected", "shutdown")),
                    "best": mine[0]["title"] if mine else "", "best_ranked": mine[0]["ranked"] if mine else 0,
                    "experiments_running": db.one(
                        "SELECT COUNT(*) n FROM experiments e JOIN opportunities o ON o.id=e.opportunity_id "
                        "WHERE o.department=? AND e.status='running'", d)["n"]}
    proposed = sorted({o["department"] for o in opps if o["department"].startswith("proposed:")})
    exps = db.rows("SELECT e.*, o.title opportunity, o.department FROM experiments e JOIN opportunities o "
                   "ON o.id=e.opportunity_id ORDER BY e.id DESC")
    return {
        "now": db.now(), "stopped": guard.stopped(), "passphrase": approvals.passphrase_required(),
        "departments": depts, "proposed_departments": proposed, "stages": stages, "opportunities": opps,
        "experiments": exps,
        "approvals_waiting": db.rows("SELECT * FROM approvals WHERE status='pending' ORDER BY id"),
        "approvals_recent": db.rows("SELECT * FROM approvals WHERE status!='pending' ORDER BY id DESC LIMIT 12"),
        "money": ledger.summary(),
        "lessons": db.rows("SELECT * FROM lessons ORDER BY id DESC LIMIT 30"),
        "tasks": db.rows("SELECT * FROM tasks ORDER BY id DESC LIMIT 15"),
        "audit": {**audit.verify(), "tail": db.rows("SELECT id, ts, actor, action, subject FROM audit ORDER BY id DESC "
                                                   "LIMIT 25")},
        "next_actions": next_actions(),
        "worker": worker_state(),
        "abilities": abilities.listing(),
        "propositions": pursuit.open_ones(), "pursuits": pursuit.listing(),
        "events": db.rows("SELECT * FROM events ORDER BY id DESC LIMIT 20"),
        "network_today": db.rows("SELECT host, n FROM netlog WHERE day=? ORDER BY n DESC", db.now()[:10]),
        "budget": cfg("budget"),
    }


@app.get("/")
def page():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/state")
def api_state():
    return state()


@app.get("/api/opportunity/{oid}")
def api_opportunity(oid: int):
    try:
        o = registry.get(oid)
    except LookupError:
        raise HTTPException(404)
    return {**o, "fields": registry.FIELDS, "grades": registry.GRADES, "evidence": registry.evidence(oid),
            "experiments": registry.experiments(oid),
            "challenges": db.rows("SELECT * FROM challenges WHERE opportunity_id=? ORDER BY id", oid),
            "transitions": db.rows("SELECT * FROM transitions WHERE opportunity_id=? ORDER BY id", oid)}


def _owner(request: Request) -> None:
    """Authentication and the same-origin check are done by the middleware; the page's own header is kept as a
    second CSRF guard (a form on another site cannot set it)."""
    if request.headers.get("x-enterprise") != "owner":
        audit.log("dashboard", "refused_post", str(request.url.path))
        raise HTTPException(403, "Not from the dashboard.")


@app.post("/api/approvals/{aid}")
async def api_decide(aid: int, request: Request):
    _owner(request)
    body = await request.json()
    try:
        return approvals.decide(aid, bool(body.get("grant")), "owner@dashboard", str(body.get("note", ""))[:500],
                                str(body.get("passphrase", "")))
    except guard.Refused as e:
        raise HTTPException(403, str(e))


@app.post("/api/stop")
async def api_stop(request: Request):
    _owner(request)
    guard.stop("owner@dashboard", str((await request.json()).get("reason", "stopped from the dashboard"))[:300])
    return {"stopped": True}


@app.post("/api/resume")
async def api_resume(request: Request):
    _owner(request)
    try:
        approvals.resume("owner@dashboard", str((await request.json()).get("passphrase", "")))
    except guard.Refused as e:
        raise HTTPException(403, str(e))
    return {"stopped": False}
