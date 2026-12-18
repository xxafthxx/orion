"""The night shift: one long-running process that keeps measuring, and says so when something changes.

`python -m enterprise work` (ORION starts and watches it; see orion/enterprise_link.py). It does only what the
rest of this package can do: read public data, simulate, score, write to the registry. It cannot approve, spend,
publish or trade, because nothing here can. It obeys the stop switch (it idles, it does not exit) and leaves a
heartbeat so a second copy refuses to start.

Jobs and how often they run are in config.yaml under `work:`. Each job is a plain function; a job that fails is
logged as a failed task and tried again at its next turn. Anything worth the owner's attention becomes an *event*,
which ORION reads out and the dashboard lists.
"""
from __future__ import annotations

import json
import os
import re
import statistics
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

from . import abilities, audit, db, guard, llm, pursuit, registry
from .connectors import exchanges
from .departments import media, quant
from .settings import cfg

ACTOR = "night-shift"
BEAT = 30            # seconds between heartbeats and job checks


def kv_get(key: str, default=None):
    row = db.one("SELECT v FROM kv WHERE k=?", key)
    return json.loads(row["v"]) if row else default


def kv_set(key: str, value) -> None:
    with db.conn() as c:
        c.execute("INSERT INTO kv (k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                  (key, json.dumps(value, ensure_ascii=False, default=str)))


def event(kind: str, text: str, level: str = "info", speak: bool = False, once: str = "") -> bool:
    """Something the owner should hear about. `once` makes it a one-time event under that key."""
    if once:
        if kv_get("event:" + once):
            return False
        kv_set("event:" + once, db.now())
    with db.conn() as c:
        c.execute("INSERT INTO events (ts, kind, text, level, speak) VALUES (?,?,?,?,?)",
                  (db.now(), kind, text, level, int(speak)))
    return True


# ------------------------------------------------------------------------------------------------- the jobs

def job_books(pool: ThreadPoolExecutor) -> str:
    """One reading of every order book. The cycle number is the clock, so two collectors can never collide."""
    bases, quote, sizes = cfg("quant.bases"), cfg("quant.quote", "USDT"), cfg("quant.sizes_usd")
    cycle, rows = int(time.time()), []
    for base in bases:
        t = time.time()
        got = pool.map(lambda v: quant._one_quote(v, base, quote, sizes), list(exchanges.VENUES))
        rows += [[cycle, *r] for r in got if r]
        time.sleep(max(0.0, 1.05 - (time.time() - t)))
    with db.conn(quant.MARKET_DB) as c:
        c.executescript(quant.SCHEMA)
        c.executemany("INSERT INTO quotes VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    return f"{len(rows)} quotes"


def job_books_daily(_pool) -> str:
    """Replay the last 24 hours, keep the summary, tell the owner only if a gap would actually have paid."""
    since = time.time() - 86400
    r = quant.simulate_cross_exchange(since=since)
    if not r.get("cycles"):
        return "no readings"
    mid = next((s for s in r["sizes"] if s["size_usd"] == 2000), r["sizes"][0])
    day = {"day": db.now()[:10], "readings": r["cycles"], "hours": r["hours"],
           "max_gross_pct": max(s["max_best_gross_pct"] for s in r["sizes"]),
           "persistent_2000": mid["of_which_persistent"], "usd_persistent_2000": mid["sum_net_profit_usd_persistent_only"]}
    days = [d for d in kv_get("quant:days", []) if d["day"] != day["day"]] + [day]
    kv_set("quant:days", days[-120:])
    with db.conn(quant.MARKET_DB) as c:                       # raw quotes are kept a week, the summaries for good
        c.execute("DELETE FROM quotes WHERE ts < ?", (time.time() - 86400 * int(cfg("work.keep_quote_days", 7)),))
    slug = "quant-cross-exchange-spot-arbitrage"
    if mid["of_which_persistent"] >= 10 and db.one("SELECT id FROM opportunities WHERE slug=?", slug):
        registry.add_evidence(slug, "measurement", "A", "ORION Enterprise order-book collector",
                              f"{day['day']}: {mid['of_which_persistent']} persistent net-positive moments at 2,000 USD "
                              f"in {r['hours']} h, {mid['sum_net_profit_usd_persistent_only']} USD in total after "
                              "assumed fees. Routes: " + ", ".join(list(mid["routes_with_profit"])[:4]), ACTOR, data=r)
        event("quant", f"Arbitrage gaps that would have paid appeared yesterday: {mid['of_which_persistent']} lasting "
              f"moments worth about {mid['sum_net_profit_usd_persistent_only']:.0f} dollars in simulation. It is in the "
              "registry as evidence; nothing was traded.", "warn", speak=True)
    return json.dumps(day)


def job_funding(_pool) -> str:
    """Trailing 90-day funding on the majors, as a yearly rate. The carry idea re-opens only above the line."""
    line, out = float(cfg("work.funding_reopen_pct", 12)), {}
    for base in ("BTC", "ETH"):
        hist = exchanges.funding_history("binance", base, 90)
        if len(hist) > 30:
            days = (hist[-1][0] - hist[0][0]) / 86_400_000
            out[base] = round(sum(r for _, r in hist) * 100 * 365 / days, 2)
    kv_set("quant:funding90", {"at": db.now(), **out})
    if out and min(out.values()) >= line:
        event("quant", f"Funding on Bitcoin and Ether has run above {line:.0f} percent a year for ninety days "
              f"({out}). That is the line set for looking at the carry trade again. Simulation only.", "warn",
              speak=True, once=f"funding-{db.now()[:7]}")
    return json.dumps(out)


def job_media(_pool) -> str:
    """Scan the channels, remember every video's views (so growth can be measured later), flag new big outliers."""
    niches = media.scan()
    big = float(cfg("work.media_event_multiple", 10))
    with db.conn() as c:
        for n in niches.values():
            for r in n["all"]:
                vid = r["url"].rsplit("=", 1)[-1]
                c.execute("INSERT INTO video_views (video_id, ts, views) VALUES (?,?,?)", (vid, db.now(), r["views"]))
                c.execute("INSERT INTO videos (video_id, niche, channel, title, first_seen) VALUES (?,?,?,?,?) "
                          "ON CONFLICT(video_id) DO UPDATE SET title=excluded.title",
                          (vid, r["niche"], r["channel"], r["title"], db.now()))
    known = db.one("SELECT COUNT(*) n FROM videos WHERE first_seen < ?", db.now()[:10])["n"]
    # One summary a scan, however many there are: with 150 channels a scan can turn up dozens, and a channel whose
    # usual video has a few hundred views makes any modest success look like a thousandfold one.
    floor = int(cfg("work.media_event_min_median", 3000))
    fresh = []
    for n in niches.values():
        for r in n["outliers"]:
            key = "event:outlier-" + r["url"][-11:]
            if r["multiple"] >= big and r["age_days"] <= 30 and r["channel_median"] >= floor and not kv_get(key):
                kv_set(key, db.now())
                fresh.append(r)
    if fresh and known:
        fresh.sort(key=lambda r: -r["views"])
        top = fresh[0]
        size = f", a channel of {top['subs']:,} subscribers," if top.get("small_channel") else ""
        more = f" and {len(fresh) - 1} more like it" if len(fresh) > 1 else ""
        event("media", f"The channel scan found a new outlier{more}. The strongest: \"{top['title']}\" by "
              f"{top['channel']}{size} has {top['views']:,} views, {top['multiple']:.0f} times that channel's usual.",
              speak=any(r.get("small_channel") for r in fresh[:3]))
    last = kv_get("media:evidence_at", "")
    if db.now()[:10] >= _plus_days(last, 7):                  # one dated measurement a week, not one per scan
        media.register(niches, ACTOR)
        kv_set("media:evidence_at", db.now()[:10])
    return f"{sum(n['videos'] for n in niches.values())} videos, {sum(len(n['outliers']) for n in niches.values())} outliers"


def job_media_discover(_pool) -> str:
    """Weekly: search for channels the scout does not know yet. Nothing to do without the YouTube key."""
    from .connectors import sources
    if not sources.youtube_key():
        return "no YouTube key: only the seeded channels are read"
    found = media.discover()
    kept = sum(v["kept"] for v in found.values())
    if kept:
        event("media", f"The scout met {kept} channels it did not know, all under "
              f"{int(cfg('media.discover.max_subs')):,} subscribers. They are in the next scan.", once=f"discover-{db.now()[:10]}")
    return json.dumps({k: v["kept"] for k, v in found.items()})


def _plus_days(day: str, n: int) -> str:
    if not day:
        return "0000-00-00"
    from datetime import date, timedelta
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()


# A fixed list, so the same topic always lands in the same bucket and the counts mean something.
SUBJECTS = ["ai industry and its economics", "ai model releases", "ai tools and tutorials", "chips and hardware",
            "a country's economy", "geopolitics", "housing and cost of living", "jobs and labour", "finance and markets",
            "money and banking", "crypto", "company stories", "business failures and scandals", "trade and supply chains",
            "megaprojects and infrastructure", "transport and aviation", "energy", "military and security", "space",
            "science explained", "software and programming", "consumer technology", "history", "cities and urbanism",
            "other"]
SUBJECT_PROMPT = (
    "You sort YouTube video titles for a researcher. For each numbered title choose the ONE subject from this list "
    "that fits best, copied exactly: " + "; ".join(SUBJECTS) + ". "
    'Reply with JSON only: {"1": "subject", "2": "subject", ...}')


def job_subjects(_pool) -> str:
    """The local model names each new title's subject; plain counting then finds subjects that beat the average.

    Runs only in the quiet hours, so the assistant's own answers never wait behind it. The model only labels: the
    outlier rates are arithmetic on YouTube's numbers, and a subject becomes a discovery by a fixed rule.
    """
    todo = db.rows("SELECT video_id, title FROM videos WHERE subject IS NULL ORDER BY first_seen LIMIT ?",
                   int(cfg("work.subjects_per_run", 100)))
    done = 0
    for i in range(0, len(todo), 20):
        guard.check()
        batch = todo[i:i + 20]
        listing = "\n".join(f"{n + 1}. {v['title'][:140]}" for n, v in enumerate(batch))
        try:
            got = llm.ask_json(SUBJECT_PROMPT, guard.untrusted(listing, 4000))
        except Exception:  # noqa: BLE001  the model being busy or absent is not a failure of the job
            break
        with db.conn() as c:
            for n, v in enumerate(batch):
                label = str(got.get(str(n + 1), "")).lower().strip()
                label = label if label in SUBJECTS else "other" if label else ""
                if label:
                    c.execute("UPDATE videos SET subject=? WHERE video_id=?", (label, v["video_id"]))
                    done += 1
    found = discover_subjects()
    return f"{done} titles labelled, {found} new subject(s) registered"


def discover_subjects() -> int:
    """Rule: 10+ videos on 3+ channels, an outlier rate at least twice the overall rate, and outliers on at least
    two channels (one channel's good run is the channel, not the subject) becomes a discovery."""
    from .settings import data_dir
    scans = sorted((data_dir() / "media").glob("scan-*.json"))
    if not scans:
        return 0
    rows = [r for n in json.loads(scans[-1].read_text(encoding="utf-8")).values() for r in n["all"]]
    subject = {v["video_id"]: v["subject"] for v in db.rows("SELECT video_id, subject FROM videos WHERE subject IS NOT NULL")}
    groups: dict[str, list[dict]] = {}
    for r in rows:
        s = subject.get(r["url"].rsplit("=", 1)[-1])
        if s:
            groups.setdefault(s, []).append(r)
    if not rows:
        return 0
    overall = sum(r["multiple"] >= 3 for r in rows) / len(rows)
    made = 0
    for s, g in groups.items():
        channels = {r["channel"] for r in g}
        rate = sum(r["multiple"] >= 3 for r in g) / len(g)
        if s == "other" or len(g) < 10 or len(channels) < 3 or rate < 2 * overall \
                or len({r["channel"] for r in g if r["multiple"] >= 3}) < 2:
            continue
        slug = "media-subject-" + re.sub(r"[^a-z0-9]+", "-", s).strip("-")
        if db.one("SELECT id FROM opportunities WHERE slug=?", slug):
            continue
        opp = registry.create(f"Video subject: {s}", "media",
                              f"Videos about {s} beat their own channel's usual views at least twice as often as "
                              "videos in general, on several channels, so an original video on it starts with an audience.",
                              ACTOR, slug=slug)
        top = sorted(g, key=lambda r: -r["multiple"])[:5]
        eid = registry.add_evidence(
            opp["id"], "measurement", "B", "YouTube RSS view counts, subjects labelled by the local model",
            f"{len(g)} videos on {len(channels)} channels: {rate:.0%} are 3x outliers against {overall:.1%} overall "
            f"(median multiple {statistics.median(r['multiple'] for r in g):.2f}). Strongest: "
            + "; ".join(f"{r['multiple']}x {r['channel']}: {r['title'][:60]}" for r in top)
            + ". The view counts are YouTube's; which videos belong to the subject was decided by a 12B model.",
            ACTOR, data={"videos": top, "channels": sorted(channels)})
        registry.set_scores(opp["id"], {"demand": {"score": min(5.0, 2 + rate / max(overall, 1e-9) / 2), "evidence": [eid],
                                                   "why": f"Outlier rate {rate:.0%} against {overall:.1%} overall."}}, ACTOR)
        event("media", f"A subject worth a look: videos about {s} are outliers {rate:.0%} of the time against "
              f"{overall:.0%} in general, across {len(channels)} channels. It is in the registry as a discovery.",
              speak=True, once="subject-" + slug)
        made += 1
    return made


def job_housekeeping(_pool) -> str:
    """Expire stale approval requests, check the audit chain, note experiments that have overrun."""
    v = audit.verify()
    if not v["ok"]:
        event("audit", f"The audit trail no longer verifies: entry {v['broken_at']} was altered. Look at it before "
              "trusting anything in the registry.", "error", speak=True, once=f"audit-{v['broken_at']}")
    hours = int(cfg("approvals.expire_hours", 168))
    with db.conn() as c:
        n = c.execute("UPDATE approvals SET status='expired', decided_at=?, decided_via='night-shift' WHERE "
                      "status='pending' AND julianday('now') - julianday(requested_at) > ?", (db.now(), hours / 24)).rowcount
    for e in db.rows("SELECT id, title, max_days, started_at FROM experiments WHERE status='running'"):
        age = (datetime.utcnow() - datetime.strptime(e["started_at"], "%Y-%m-%dT%H:%M:%SZ")).days
        if age > e["max_days"]:
            event("experiment", f"Experiment {e['id']}, {e['title']}, has run {age} days against a limit of "
                  f"{e['max_days']}. It needs a conclusion.", "warn", once=f"overrun-{e['id']}")
    if not quiet_now() and datetime.now().hour >= int((cfg("work.quiet_hours", [1, 7]) or [1, 7])[1]):
        day = datetime.now().strftime("%Y-%m-%d")
        if not kv_get("event:morning-" + day):          # once a day, after the night: what I propose
            props = pursuit.refresh()
            waiting_owner = [p for p in pursuit.listing() if p["state"] == "waiting_owner"]
            # The same unanswered list read out every day is noise (13 Dec 2026): say it when it changed, and
            # otherwise once a week as a reminder. ORION's own start-up greeting says hello, so no "Good morning".
            sig = sorted([f"p{p['id']}" for p in props] + [f"{p['title']}|{p['note']}" for p in waiting_owner])
            last = kv_get("morning:last", {}) or {}
            stale = (datetime.utcnow() - datetime.strptime(last.get("at", "2000-01-01T00:00:00Z"),
                                                           "%Y-%m-%dT%H:%M:%SZ")).days >= 7
            if (props or waiting_owner) and (sig != last.get("sig") or stale):
                said = ((f"I have {len(props)} proposition{'s' if len(props) != 1 else ''}: "
                         + "; ".join(f"{i}, {p['title']}" for i, p in enumerate(props, 1)) + ". Say yes or no to each by number. "
                         if props else "")
                        + (f"{len(waiting_owner)} idea{'s need' if len(waiting_owner) != 1 else ' needs'} you: "
                           + "; ".join(f"{p['title']}: {p['note'][:140]}" for p in waiting_owner[:2]) if waiting_owner else ""))
                if sig == last.get("sig"):
                    said = "A reminder, still unanswered: " + said
                event("propositions", said, speak=True, once="morning-" + day)
                kv_set("morning:last", {"sig": sig, "at": db.now()})
            else:
                kv_set("event:morning-" + day, db.now())
    waiting = db.one("SELECT COUNT(*) n FROM approvals WHERE status='pending'")["n"]
    if waiting:
        event("approval", f"{waiting} business decision{'s are' if waiting != 1 else ' is'} waiting for you on the "
              "business dashboard.", "warn", speak=True, once=f"waiting-{db.now()[:10]}-{waiting}")
    return f"audit {'ok' if v['ok'] else 'BROKEN'}, {n} approval(s) expired, {waiting} waiting"


JOBS = {"books": job_books, "books_daily": job_books_daily, "funding": job_funding, "media": job_media,
        "media_discover": job_media_discover,
        "subjects": job_subjects, "housekeeping": job_housekeeping}
QUIET_ONLY = {"subjects"}


def quiet_now() -> bool:
    start, end = cfg("work.quiet_hours", [1, 7])
    h = datetime.now().hour
    return start <= h < end if start <= end else (h >= start or h < end)


def due(now: float | None = None) -> list[str]:
    """Jobs whose interval has passed, in config order."""
    now = now or time.time()
    last = kv_get("work:last", {})
    out = []
    for name, minutes in (cfg("work.every_minutes", {}) or {}).items():
        if name in JOBS and minutes and now - last.get(name, 0) >= minutes * 60:
            if name in QUIET_ONLY and not quiet_now():
                continue
            out.append(name)
    return out


def run_job(name: str, pool: ThreadPoolExecutor) -> None:
    last = kv_get("work:last", {})
    last[name] = time.time()
    kv_set("work:last", last)                       # stamped first: a job that crashes waits its turn like any other
    quiet = name == "books"                         # a row a minute would bury the task list
    tid = None
    if not quiet:
        with db.conn() as c:
            tid = c.execute("INSERT INTO tasks (department, name, status, started_at) VALUES (?,?,?,?)",
                            ("night-shift", name, "running", db.now())).lastrowid
    status, detail = "done", ""
    try:
        detail = JOBS[name](pool) or ""
    except guard.Stopped:
        status, detail = "stopped", "stop switch"
    except Exception as e:  # noqa: BLE001
        status, detail = "failed", f"{e}"[:200]
        fails = kv_get("work:fails", {})
        fails[name] = fails.get(name, 0) + 1
        kv_set("work:fails", fails)
        if fails[name] == 3:                      # it cannot do its job: ask for the job to be repaired
            try:
                abilities.request(f"Repair the night-shift job '{name}' in enterprise/worker.py, which has failed three times in a row",
                                  f"Its last error was: {detail[:300]}", ACTOR)
            except Exception:  # noqa: BLE001
                pass
        if fails[name] in (3, 20):
            event("night-shift", f"The {name} job has failed {fails[name]} times in a row: {detail[:120]}", "error",
                  once=f"fail-{name}-{fails[name]}-{db.now()[:10]}")
        traceback.print_exc()
    else:
        fails = kv_get("work:fails", {})
        if fails.get(name):
            fails[name] = 0
            kv_set("work:fails", fails)
    if tid:
        with db.conn() as c:
            c.execute("UPDATE tasks SET status=?, detail=?, ended_at=? WHERE id=?", (status, detail[:300], db.now(), tid))
    stats = kv_get("work:stats", {})
    stats[name] = {"at": db.now(), "status": status, "detail": detail[:200], "runs": stats.get(name, {}).get("runs", 0) + 1}
    kv_set("work:stats", stats)


def alive(max_age: int = 150) -> bool:
    """Is a worker running (anywhere)? Judged by its heartbeat."""
    hb = kv_get("work:heartbeat")
    return bool(hb) and time.time() - hb["t"] < max_age


def main(parent: int = 0, once: bool = False) -> int:
    """Run until stopped. `parent`: exit when that process is gone (ORION passes its own id)."""
    if alive() and (kv_get("work:heartbeat") or {}).get("pid") != os.getpid():
        print("Another night shift is already running.")
        return 3
    audit.log(ACTOR, "worker_started", "engine", pid=os.getpid(), parent=parent)
    with ThreadPoolExecutor(max_workers=len(exchanges.VENUES)) as pool:
        while True:
            kv_set("work:heartbeat", {"t": time.time(), "pid": os.getpid(), "stopped": guard.stopped()})
            if parent and not _pid_alive(parent):
                audit.log(ACTOR, "worker_exit", "engine", reason="parent gone")
                return 0
            if not guard.stopped():
                for name in due():
                    run_job(name, pool)
                    kv_set("work:heartbeat", {"t": time.time(), "pid": os.getpid(), "stopped": guard.stopped()})
            if once:
                return 0
            time.sleep(BEAT)


def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(pid)
    except Exception:  # noqa: BLE001
        return True
