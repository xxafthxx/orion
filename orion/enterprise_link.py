"""ORION's side of ORION Enterprise (the business research engine in `enterprise/`).

ORION keeps the engine's night shift running whenever ORION itself is, reads out what it finds, serves its
dashboard at /enterprise, and can be asked about it (tools/business.py). The dependency runs one way: this module
imports `enterprise`; nothing in `enterprise` imports ORION.

What ORION may NOT do here is the same as for marketing posts: it cannot grant an approval. Grants, denials and
lifting the stop switch happen on the dashboard, by the owner.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import threading
import time
import unicodedata
from datetime import datetime
from pathlib import Path

from . import brain, config
from .hub import hub

log = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent.parent
_proc: subprocess.Popen | None = None
_started_at = 0.0


def available() -> bool:
    """The engine's code is present and switched on (an isolated test copy of ORION may not carry it)."""
    if not config.get("enterprise.enabled", True) or not (ROOT / "enterprise" / "__init__.py").exists():
        return False
    try:
        import enterprise  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def dashboard_url() -> str:
    from . import security
    return f"http://{security.expected_host()}/enterprise/"


def ensure_worker() -> bool:
    """Start the night shift if none is alive. It exits by itself when this ORION process goes."""
    global _proc, _started_at
    from enterprise import worker
    if worker.alive():
        return True
    if _proc is not None and _proc.poll() is None and time.time() - _started_at < 180:
        return True                                   # just started: give it time to write its first heartbeat
    if config.TEST or not config.get("enterprise.night_shift", True):
        return False
    python = Path(sys.executable).with_name("python.exe")
    logfile = config.DATA / "enterprise" / "worker.log"
    logfile.parent.mkdir(parents=True, exist_ok=True)
    _proc = subprocess.Popen([str(python if python.exists() else sys.executable), "-m", "enterprise", "work",
                              "--parent", str(os.getpid())], cwd=str(ROOT), stdout=open(logfile, "a", encoding="utf-8"),
                             stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    _started_at = time.time()
    log.info("Enterprise night shift started (pid %s)", _proc.pid)
    return True


def speaking_hours(hour: int | None = None) -> bool:
    """The night shift works at night; it does not talk at night."""
    start, end = config.get("enterprise.speak_hours", [8, 22]) or [8, 22]
    hour = datetime.now().hour if hour is None else hour
    return start <= hour < end


def _announce() -> None:
    """Put new findings in the feed; say the ones that matter in the daytime, when someone can hear and nobody is
    talking. A finding made at night waits for the morning (at most 18 hours, then it goes to the feed unsaid)."""
    from enterprise import db
    wanted = config.get("enterprise.announce", True)
    can_speak = wanted and bool(hub.clients) and not brain.get().busy and speaking_hours()
    said: list[dict] = []
    for e in db.rows("SELECT * FROM events WHERE announced=0 ORDER BY id LIMIT 12"):
        age_h = (datetime.utcnow() - datetime.strptime(e["ts"], "%Y-%m-%dT%H:%M:%SZ")).total_seconds() / 3600
        if e["speak"] and wanted and age_h < 18 and not can_speak:
            continue
        hub.feed_line(f"Business: {e['text']}", {"warn": "warn", "error": "error"}.get(e["level"], "info"))
        if e["speak"] and can_speak and age_h < 18:
            said.append(e)
        with db.conn() as c:
            c.execute("UPDATE events SET announced=1 WHERE id=?", (e["id"],))
    if said:
        text = spoken_digest(said)
        hub.emit("alert", title="Business", text=text)
        brain.get().say(text)


def _speakable(text: str) -> str:
    """A quoted video title in a script the voice cannot read (Hindi, Telugu...) becomes a plain description."""
    def swap(m: re.Match) -> str:
        letters = [ch for ch in m.group(1) if ch.isalpha() or unicodedata.category(ch).startswith("M")]
        latin = sum(1 for ch in letters if ch.isascii())
        return m.group(0) if not letters or latin / len(letters) >= 0.6 else "a video in another language"
    return re.sub(r'"([^"]{3,200})"', swap, text)


def spoken_digest(events: list[dict]) -> str:
    """What waited (usually the night's work) is said as ONE short line, not read out item by item: the
    propositions in full if there are any (they want a yes or no), else the first finding; the rest are in the feed.
    """
    if len(events) == 1:
        return _speakable(events[0]["text"])
    main = next((e for e in events if e["kind"] == "propositions"), events[0])
    first = main["text"] if main["kind"] == "propositions" else re.split(r"(?<=[.!?])\s", main["text"], 1)[0]
    rest = len(events) - 1
    return (_speakable(first) + f" {rest} more business update{'s are' if rest != 1 else ' is'} in the feed.")


_night = {"last": 0.0, "failures": 0, "date": ""}


def night_hours(hour: int | None = None) -> bool:
    start, end = (config.get("enterprise.night_research.hours", [1, 7]) or [1, 7])
    hour = datetime.now().hour if hour is None else hour
    return start <= hour < end


def _night_research() -> None:
    """ORION's own initiative, at night only: ask a cloud engineer to research the next idea, or to challenge one.

    At most `per_night` calls, twenty minutes apart, never while someone is talking to ORION, never while the engine
    is stopped. They run on the owner's subscriptions through the usual router (which keeps its reserve); no paid API.
    Two failures in a row end the night. What was done is said in the morning.
    """
    opt = config.get("enterprise.night_research", {}) or {}
    if not opt.get("enabled", True) or config.TEST or not night_hours() or brain.get().busy:
        return
    from enterprise import guard, research, worker
    today = datetime.now().strftime("%Y-%m-%d")
    if _night["date"] != today:
        _night.update(date=today, failures=0)
    if guard.stopped() or _night["failures"] >= 2 or time.time() - _night["last"] < 20 * 60:
        return
    done = research.nightly_count()
    if done >= int(opt.get("per_night", 2)):
        return
    from .tools import Ctx, business
    _night["last"] = time.time()
    ctx = Ctx("enterprise-night")
    try:
        # What the owner said yes to comes first: one step of a pursuit, if one is active.
        steps = business.pursue(ctx, 1)
        if steps:
            step = steps[0]
            research.nightly_count(1)
            if step["now"] != "active":
                worker.event("research", f"About {step['idea']}: {step['next']}", "warn" if step["now"] == "waiting_owner" else "info", speak=True)
            return
        # Otherwise research first; every second call of a night goes to a challenge when one is owed.
        out = business._challenge(ctx) if done % 2 else business._research(ctx)
        if not out.get("done"):
            out = business._research(ctx) if done % 2 else business._challenge(ctx)
        if not out.get("done"):
            if not out.get("retry"):                  # "no sources yet" is tried again later in the night
                _night["failures"] = 2                # nothing to do tonight
            return
        research.nightly_count(1)
        _night["failures"] = 0
        if "verdict" in out and "points" in out:
            text = (f"Overnight I had {out['by']} challenge {out['opportunity']}. The verdict is {out['verdict']}. "
                    f"First point: {out['points'][0][:220]}")
        else:
            text = (f"Overnight I had {out['by']} research {out['opportunity']} from {out['sources_fetched']} web sources. "
                    + (f"It is knocked out on {', '.join(out['knocked_out'])} grounds. " if out.get("knocked_out") else "")
                    + (f"It was rejected: {out['reason'][:200]} " if out.get("stage") == "rejected" else
                       f"It now ranks {out.get('ranked')}. The cheapest test: {out.get('cheapest_test', '')[:200]}"))
        worker.event("research", text, speak=True)
    except Exception as e:  # noqa: BLE001  (out of usage, a CLI missing, an answer that cannot be read)
        _night["failures"] += 1
        log.warning("night research: %s", e)


_update = {"date": "", "sent": 0, "last": 0.0}


def _settle_abilities() -> None:
    """Find out what became of an ability that was sent to be built (also after the restart a success causes)."""
    import json as _json
    from enterprise import abilities, db
    from . import store
    from . import tools as _tools
    building = db.rows("SELECT * FROM abilities WHERE status='building'") if db.one(
        "SELECT name FROM sqlite_master WHERE name='abilities'") else []
    if not building:
        return
    try:
        last = _json.loads(store.kv_get("dev:last") or "{}")
    except (ValueError, TypeError):
        last = {}
    from enterprise import worker
    for a in building:
        mark = abilities.marker(a["id"])
        task = next((t for t in _tools.TASKS.values() if t.name == "develop_orion" and mark in (t.request or t.detail or "")), None)
        if mark in str(last.get("request", "")):
            abilities.mark(a["id"], "built", f"Built by {last.get('engineer', 'an engineer')}: {str(last.get('report', ''))[:400]}", "orion")
            worker.event("ability", f"I have a new ability, built overnight by {last.get('engineer', 'an engineer')}: {a['what'][:200]}",
                         speak=True, once=f"ability-built-{a['id']}")
        elif task is not None and task.status in ("failed", "cancelled"):
            again = a["attempts"] < 2
            abilities.mark(a["id"], "queued" if again else "failed", f"The build did not pass: {task.result[:400]}", "orion")
            if not again:
                worker.event("ability", f"I could not build an ability I need, after two tries: {a['what'][:160]}. "
                             "It is on the business dashboard.", "warn", speak=True, once=f"ability-failed-{a['id']}")
        elif task is None and time.time() - _update["last"] > 4 * 3600 and mark not in str(last.get("request", "")):
            again = a["attempts"] < 2                 # no trace of it after hours: the build never finished
            abilities.mark(a["id"], "queued" if again else "failed", "No finished build was recorded for it.", "orion")


def _night_self_update() -> None:
    """ORION's own initiative: have a coding engineer build ONE ability the engine is missing, through ORION's own
    self-development (isolated copy, the whole self-test including the engine's boundary tests, undo on failure,
    restart on success). Only abilities the engine queued itself; anything touching the owner's boundaries is never
    queued (enterprise/abilities.py). At most `per_night`, in the night hours, never while someone is talking.
    """
    opt = config.get("enterprise.self_update", {}) or {}
    if not opt.get("enabled", True) or config.TEST or brain.get().busy:
        return
    _settle_abilities()
    start, end = opt.get("hours", [1, 7]) or [1, 7]
    if not (start <= datetime.now().hour < end):
        return
    from enterprise import abilities, guard
    today = datetime.now().strftime("%Y-%m-%d")
    if _update["date"] != today:
        _update.update(date=today, sent=0)
    if guard.stopped() or _update["sent"] >= int(opt.get("per_night", 1)):
        return
    from .coding import active_jobs
    if active_jobs():
        return                                        # never beside another coding job
    a = abilities.next_queued()
    if not a:
        return
    try:
        request = abilities.brief(a)                  # refuses again if the wording touches a boundary
    except Exception as e:  # noqa: BLE001
        abilities.mark(a["id"], "needs_owner", str(e), "orion")
        return
    abilities.mark(a["id"], "building", "Sent to ORION's self-development.", "orion")
    _update.update(sent=_update["sent"] + 1, last=time.time())
    result = brain.get()._run_tool("develop_orion", {"request": request})
    log.info("Enterprise self-update %s: %s", a["id"], str(result)[:160])
    if "Started in the background" not in str(result):
        abilities.mark(a["id"], "queued", f"ORION did not start the build: {str(result)[:300]}", "orion")


def _loop() -> None:
    time.sleep(25)
    while True:
        try:
            if available():
                ensure_worker()
                _announce()
                _night_research()
                _night_self_update()
        except Exception:  # noqa: BLE001
            log.exception("enterprise link")
        time.sleep(60)


def start() -> None:
    threading.Thread(target=_loop, daemon=True, name="orion-enterprise").start()


def summary() -> dict:
    """The state of the businesses in a size the local model can read aloud from."""
    from enterprise import dashboard
    st = dashboard.state()
    live = [o for o in st["opportunities"] if o["stage"] not in ("rejected", "shutdown")]
    money = st["money"]
    return {
        "propositions_to_read_out_by_number": [{"number": i, "title": p["title"], "why": p["why"][:160]}
                                               for i, p in enumerate(st["propositions"], 1)],
        "how_he_answers": "He says yes or no to a proposition by its number or its name; call business_work with answer.",
        "stopped": st["stopped"],
        "night_shift": "working" if st["worker"]["alive"] else "not running",
        "ranking_for_reference_not_propositions": [{"title": o["title"], "department": o["department"], "stage": o["stage"],
                               "ranked_score": o["ranked"], "finding": (o.get("finding") or o["decision"] or "")[:180]}
                              for o in live[:4]],
        "rejected": [o["title"] for o in st["opportunities"] if o["stage"] == "rejected"][:6],
        "experiments_running": [e["title"] for e in st["experiments"] if e["status"] == "running"],
        "actual_money_eur": {"revenue": money["actual_total"]["revenue"], "net_profit": money["actual_total"]["net_profit"],
                             "spent_this_month": money["month"]["spent_actual_eur"], "month_ceiling": money["month"]["ceiling_eur"]},
        "simulated_result_eur_not_earnings": money["simulated_total"]["net_profit"],
        "waiting_for_owner_approval": [f"#{a['id']} {a['summary']}" for a in st["approvals_waiting"]],
        "latest_findings": [e["text"] for e in st["events"][:4]],
        "ideas_being_carried_through": [{"title": p["title"], "state": p["state"], "where": p["note"][:160]} for p in st["pursuits"][:4]],
        "next_for_owner": [a["what"][:220] for a in st["next_actions"] if a["who"] == "owner"][:3],
        "note": "Approvals are given by the owner on the business dashboard, never by you.",
    }
