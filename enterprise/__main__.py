"""Command line: `python -m enterprise <command>`. Run `python -m enterprise -h` for the list.

There is deliberately no command that grants an approval or lifts the stop switch: those are the owner's, in the
dashboard.
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from contextlib import contextmanager

from . import approvals, audit, db, guard, ledger, registry
from .settings import cfg

# What an agent session may do through `apply`. Approvals and the stop switch are not on this list.
OPS = {
    "create": registry.create, "add_evidence": registry.add_evidence, "set_record": registry.set_record,
    "set_scores": registry.set_scores, "challenge": registry.challenge, "propose_experiment": registry.propose_experiment,
    "start_experiment": registry.start_experiment, "finish_experiment": registry.finish_experiment,
    "advance": registry.advance, "lesson": registry.lesson, "ledger": ledger.record, "block": registry.block,
    "correct_experiment": registry.correct_experiment,
    "request_approval": approvals.request,
}


@contextmanager
def task(department: str, name: str):
    """Show a run on the dashboard while it lasts, and how it ended."""
    with db.conn() as c:
        tid = c.execute("INSERT INTO tasks (department, name, status, started_at) VALUES (?,?,?,?)",
                        (department, name, "running", db.now())).lastrowid
    status, detail = "done", ""
    try:
        yield
    except guard.Stopped as e:
        status, detail = "stopped", str(e)
        raise
    except Exception as e:  # noqa: BLE001
        status, detail = "failed", str(e)[:300]
        raise
    finally:
        with db.conn() as c:
            c.execute("UPDATE tasks SET status=?, detail=?, ended_at=? WHERE id=?", (status, detail, db.now(), tid))


def out(x) -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(x if isinstance(x, str) else json.dumps(x, ensure_ascii=False, indent=1, default=str))


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="enterprise", description="ORION Enterprise: discovery, research, experiments.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", help="stages, money, approvals waiting, audit check")
    sub.add_parser("rank", help="opportunities by ranked score")
    s = sub.add_parser("show", help="one opportunity in full")
    s.add_argument("ref")
    s = sub.add_parser("quant", help="collect | cross | funding")
    s.add_argument("what", choices=["collect", "cross", "funding"])
    s.add_argument("--minutes", type=float, default=30)
    s = sub.add_parser("media", help="scan the seeded channels for outliers")
    s.add_argument("--register", action="store_true", help="also write the result into the registry")
    s = sub.add_parser("ventures", help="collect public statements of pain")
    s.add_argument("--llm", action="store_true", help="have the local model name each problem")
    s = sub.add_parser("apply", help="run registry operations from a JSON file (the agents' way in)")
    s.add_argument("file")
    s.add_argument("--actor", required=True)
    s = sub.add_parser("stop", help="stop everything now")
    s.add_argument("reason")
    sub.add_parser("audit", help="verify the audit chain")
    sub.add_parser("owner-passphrase", help="set the passphrase the dashboard asks for before a grant")
    s = sub.add_parser("work", help="the night shift: keep measuring until stopped")
    s.add_argument("--parent", type=int, default=0, help="exit when this process id is gone")
    s.add_argument("--once", action="store_true", help="run whatever is due, then exit")
    s = sub.add_parser("dashboard", help=f"serve the dashboard on 127.0.0.1:{cfg('server.port')} (prints its sign-in address)")
    s.add_argument("--no-browser", action="store_true", help="print the sign-in address but do not open a browser")
    a = p.parse_args(argv)

    try:
        if a.cmd == "status":
            from .dashboard import state
            st = state()
            out({k: st[k] for k in ("stopped", "stages", "money", "approvals_waiting", "next_actions", "audit")})
        elif a.cmd == "rank":
            for r in registry.ranking():
                out(f"{r['ranked']:>5}  score {r['score']:>5} conf {r['confidence']:.2f}  {r['stage']:<13} "
                    f"{r['department']:<9} {r['slug']}")
        elif a.cmd == "show":
            o = registry.get(int(a.ref) if a.ref.isdigit() else a.ref)
            out({**o, "evidence": registry.evidence(o["id"]), "experiments": registry.experiments(o["id"]),
                 "challenges": db.rows("SELECT * FROM challenges WHERE opportunity_id=?", o["id"])})
        elif a.cmd == "quant":
            from .departments import quant
            with task("quant", f"quant {a.what}"):
                out(quant.collect(a.minutes) if a.what == "collect" else
                    quant.simulate_cross_exchange() if a.what == "cross" else quant.simulate_funding_carry())
        elif a.cmd == "media":
            from .departments import media
            with task("media", "outlier scan"):
                n = media.scan()
                out({k: {"channels": v["channels_read"], "videos": v["videos"], "outliers": len(v["outliers"]),
                         "top": [(r["multiple"], r["channel"], r["title"]) for r in v["top"][:8]]} for k, v in n.items()})
                if a.register:
                    out(media.register(n))
        elif a.cmd == "ventures":
            from .departments import ventures
            with task("ventures", "pain-statement scan"):
                out(ventures.scan(a.llm))
        elif a.cmd == "apply":
            ops = json.loads(open(a.file, encoding="utf-8").read())
            for i, op in enumerate(ops):
                name = op.pop("op")
                if name not in OPS:
                    raise guard.Refused(f"operation {name!r} is not available to agents")
                res = OPS[name](**op, actor=a.actor) if name != "challenge" else OPS[name](**op, author=a.actor)
                out(f"[{i}] {name}: {json.dumps(res, default=str, ensure_ascii=False)[:200]}")
        elif a.cmd == "stop":
            guard.stop("cli", a.reason)
            out("Stopped. Resume from the dashboard.")
        elif a.cmd == "audit":
            out(audit.verify())
        elif a.cmd == "owner-passphrase":
            if not sys.stdin.isatty():
                raise guard.Refused("The passphrase is typed by the owner at a terminal, never passed by a program.")
            one, two = getpass.getpass("New passphrase: "), getpass.getpass("Again: ")
            if one != two or len(one) < 8:
                raise guard.Refused("The two entries differ, or it is shorter than 8 characters.")
            approvals.set_passphrase(one)
            out("Set. The dashboard now asks for it before any grant or resume.")
        elif a.cmd == "work":
            from . import worker
            return worker.main(a.parent, a.once)
        elif a.cmd == "dashboard":
            import uvicorn
            from . import auth
            host = auth.bind_host()                       # refuses anything but a loopback address
            url = auth.dashboard_url(auth.rotate_key())   # a fresh key for every run of the server
            out(f"Enterprise dashboard: {url}")
            out("Anyone with this address can use the dashboard until the server stops: do not share it.")
            if not a.no_browser:
                import threading
                import webbrowser
                threading.Timer(1.0, webbrowser.open, (url,)).start()
            uvicorn.run("enterprise.dashboard:app", host=host, port=auth.port(), log_level="warning")
    except (guard.Refused, guard.Stopped, LookupError, ValueError) as e:
        out(f"REFUSED: {e}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
