"""Command line: python -m agent <command>

  serve [--no-runner]          dashboard on localhost + background runner (what autostart uses)
  plan --brand SLUG [--start YYYY-MM-DD]   generate a week of draft posts
  login                        open the agent's Chrome profile to log in to Facebook once
  tick                         run one runner check now (posts anything due) and exit
  list [--brand SLUG]          print the queue
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date


def main() -> None:
    from .config import setup_logging
    from . import db

    ap = argparse.ArgumentParser(prog="agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve"); s.add_argument("--no-runner", action="store_true")
    p = sub.add_parser("plan"); p.add_argument("--brand", required=True); p.add_argument("--start")
    sub.add_parser("login")
    sub.add_parser("tick")
    sub.add_parser("stop", help="stop the running dashboard's background runner")
    li = sub.add_parser("list"); li.add_argument("--brand")
    v = sub.add_parser("visuals"); v.add_argument("--brand"); v.add_argument("--post", type=int)
    v.add_argument("--template"); v.add_argument("--theme")
    v.add_argument("--keep-text", action="store_true", help="re-render light+dark from the stored image text")
    sh = sub.add_parser("screenshot"); sh.add_argument("url"); sh.add_argument("--device", default="desktop")
    sh.add_argument("--full", action="store_true")
    args = ap.parse_args()

    if args.cmd == "stop":
        from .config import settings
        from urllib.request import Request, urlopen
        from urllib.error import URLError
        cfg = settings()["dashboard"]
        host = cfg["host"]
        if host in ("0.0.0.0", "::"):
            host = "127.0.0.1"
        if ":" in host:
            host = f"[{host}]"
        request = Request(f"http://{host}:{cfg['port']}/api/runner/stop", data=b"", method="POST")
        try:
            with urlopen(request, timeout=10) as response:
                print(json.load(response)["message"])
        except (URLError, TimeoutError, ValueError, KeyError) as exc:
            print(f"Could not stop the runner: {exc}. Check that the dashboard is running.", file=sys.stderr)
            sys.exit(1)
        return

    setup_logging()
    db.init()

    if args.cmd == "serve":
        from .config import settings
        from .dashboard.app import run
        cfg = settings()["dashboard"]
        print(f"Dashboard: http://{cfg['host']}:{cfg['port']}")
        run(with_runner=not args.no_runner)
    elif args.cmd == "plan":
        from .planner import plan_week
        ids = plan_week(args.brand, date.fromisoformat(args.start) if args.start else None)
        print(f"Created {len(ids)} draft posts: {ids}. Approve them in the dashboard.")
    elif args.cmd == "login":
        from .publishers.facebook_browser import login_session
        login_session()
    elif args.cmd == "tick":
        from .runner import tick
        tick()
    elif args.cmd == "visuals":
        from .planner import add_visual, rerender_variants
        queued = db.list_posts(brand=args.brand, statuses=["draft", "approved", "scheduled"])
        if args.post:
            targets = [args.post]
        elif args.keep_text:   # every queued post missing a light or dark version
            targets = [p["id"] for p in queued if p.get("template") and len(json.loads(p.get("variants") or "{}")) < 2]
        else:
            targets = [p["id"] for p in queued if not p.get("template")]
        for pid in targets:
            if args.keep_text:
                print(f"#{pid}: {rerender_variants(pid)}")
            else:
                print(f"#{pid}: {add_visual(pid, args.template, args.theme)}")
    elif args.cmd == "screenshot":
        from .visuals.camera import SHOTS, screenshot
        from datetime import datetime
        out = screenshot(args.url, args.device, args.full, out=SHOTS / f"{args.device}-{datetime.now():%Y%m%d-%H%M%S}.png")
        print(out)
    elif args.cmd == "list":
        for r in db.list_posts(brand=args.brand):
            print(f"#{r['id']:<4} {r['status']:<10} {r['scheduled_at'] or '-':<26} {r['brand']}/{r['channel']} "
                  f"{r['kind']:<9} {r['text'][:60].replace(chr(10), ' ')}")


if __name__ == "__main__":
    sys.exit(main())
