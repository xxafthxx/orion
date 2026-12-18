"""ORION looking after itself: restart to load new code."""
from __future__ import annotations

import os
import asyncio
import json
import subprocess
import sys
import threading
import time
import uuid

from .. import config, store, control
from ..hub import hub
from . import Ctx, tool

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
DETACHED = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
FLAG = "restart:pending"
ALIVE = "restart:alive"                     # time of ORION's last heartbeat
RECENT_SECONDS = 10 * 60                    # alive this recently: this start is a restart, not a fresh start

# Waits for the old service to release its port, then starts a fresh one without opening a second HUD window.
RELAUNCH = r"""
import socket, subprocess, sys, time
host, port, root = sys.argv[1], int(sys.argv[2]), sys.argv[3]
for _ in range(80):
    with socket.socket() as s:
        s.settimeout(0.3)
        if s.connect_ex((host, port)) != 0:
            break
    time.sleep(0.25)
subprocess.Popen([sys.executable, "-m", "orion", "--no-window"], cwd=root)
"""


def _clean_env() -> dict:
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC"))}


def preflight() -> str | None:
    """Import the whole app in a separate process. Returns the error text if the code on disk is broken."""
    py = os.path.join(os.path.dirname(sys.executable), "python.exe")
    r = control.run([py if os.path.exists(py) else sys.executable, "-c",
                        "import orion.server, orion.tools as t; t.load_all(); print('ok', len(t.TOOLS))"],
                       cwd=str(config.ROOT), capture_output=True, text=True, timeout=120, env=_clean_env(),
                       creationflags=NO_WINDOW)
    if r.returncode == 0 and "ok" in r.stdout:
        return None
    lines = (r.stderr or r.stdout).strip().splitlines()
    return " | ".join(lines[-3:])[:400] or "unknown error"


def restart_report() -> str:
    """A saved task report, never an unrelated tail of the shared journal."""
    try:
        task = json.loads(store.kv_get("dev:last") or "{}")
    except (ValueError, TypeError):
        task = {}
    return task.get("report") or "No current development change report is available. This restarts the existing code."


def _present_report(report: str, ctx: Ctx | None) -> None:
    """Deliver the complete fixed report before starting the restart countdown."""
    text = "Before I restart, here are the changes from this development task:\n\n" + report
    text += "\n\nI will restart automatically after this report."
    store.add_chat("orion", text)
    rid = uuid.uuid4().hex[:8]

    async def deliver():
        await hub._send({"type": "reply", "id": rid, "text": text, "final": True, "quiet": True})
        return bool(hub.clients)

    if ctx:
        ctx.stage("reporting changes", "Waiting for the dashboard to receive the change report")
    while True:
        if ctx:
            ctx.check()
        if hub.loop and hub.clients:
            sent = asyncio.run_coroutine_threadsafe(deliver(), hub.loop).result(timeout=15)
            if sent:
                break
        control.sleep(0.5)
    from ..voice import tts
    tts.speak(text, rid)


def restart(delay: float = 6.0, ctx: Ctx | None = None, report: str | None = None) -> None:
    """Start a replacement service and exit this one. The HUD reconnects and reloads itself."""
    if config.TEST:
        return  # Private live tests must never launch a replacement or terminate the test service.
    try:
        _present_report(report if report is not None else restart_report(), ctx)
    except control.Cancelled:
        store.kv_set(FLAG, "")
        raise
    store.kv_set(FLAG, store.kv_get(FLAG) or "The existing code is loaded.")
    if ctx is not None:
        ctx.stage("waiting to restart", f"Tests passed; restarting in {delay:g} seconds. You can still cancel.")
        try:
            control.sleep(delay)
            ctx.check()
        except control.Cancelled:
            store.kv_set(FLAG, "")
            raise
        delay = 0
    def go() -> None:
        time.sleep(delay)                                   # let the goodbye sentence be spoken
        try:
            from ..browser import research
            research.close()
        except Exception:  # noqa: BLE001
            pass
        host, port = str(config.get("server.host", "127.0.0.1")), str(config.get("server.port", 8790))
        pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        subprocess.Popen([pyw if os.path.exists(pyw) else sys.executable, "-c", RELAUNCH, host, port, str(config.ROOT)],
                         cwd=str(config.ROOT), env=_clean_env(), creationflags=DETACHED, close_fds=True)
        time.sleep(0.3)
        os._exit(0)
    launch = lambda: threading.Thread(target=go, daemon=True, name="orion-restart").start()
    if ctx is not None and ctx.token is not None:
        ctx.token.commit(launch)
    else:
        launch()


def _heartbeat() -> None:
    """Note every minute that ORION is running, so the next start can tell a restart from a fresh start."""
    def beat() -> None:
        while True:
            store.kv_set(ALIVE, str(time.time()))
            time.sleep(60)
    threading.Thread(target=beat, daemon=True, name="orion-alive").start()


def announce_if_restarted() -> None:
    """Called at startup: once the HUD is connected, say "restart complete" if this start was a self-restart (the
    flag `restart_orion` and self-development set) or after a restart from outside (ORION was alive a few minutes ago),
    and only a short greeting after an ordinary start (PC boot, ORION off for a while): saying "restart complete" on
    every start made it the same speech each day (13 Dec 2026)."""
    note = store.kv_get(FLAG)
    try:
        recent = time.time() - float(store.kv_get(ALIVE) or 0) < RECENT_SECONDS
    except ValueError:
        recent = False
    _heartbeat()
    if note or recent:
        line = "Okay, restart complete. " + ("The new code is loaded." if note == "1" else note or "ORION is ready.")
    else:
        hour = time.localtime().tm_hour
        line = "Good morning." if 5 <= hour < 12 else "Good afternoon." if 12 <= hour < 18 else "Good evening."

    def later() -> None:
        while True:
            while not hub.clients:
                time.sleep(0.5)
            time.sleep(2.5)  # Allow the dashboard's boot-change reload to reconnect.
            if hub.clients:
                break
        from .. import brain
        brain.get().say(line)
        store.kv_set(FLAG, "")
        brain.get().resume_request()        # what he asked for that this update was built to do, if anything
        from .. import goals
        for gid in goals.after_restart():    # a goal that waited for an ability to be built carries on by itself
            brain.get()._run_tool("pursue_goal", {"goal": gid, "action": "continue"})
    threading.Thread(target=later, daemon=True).start()


@tool("run_self_test",
      "Test yourself: check that your code loads, every tool is well formed, the model, database, screen capture and "
      "voice files work, then start a private test copy of yourself and send it a command. Use for 'test yourself', "
      "'run a self test', 'are you working properly', 'check yourself'. Optionally give a sentence to try.",
      {"phrase": {"type": "string", "description": "A command to try on the test copy; must be safe to really run"}},
      label="self-test", background=True)
def run_self_test(ctx: Ctx, phrase: str = "") -> str:
    from .claude_code import failures, selftest
    ctx.progress("Checking code, tools, model, database, screen and voice")
    res = selftest([phrase] if phrase.strip() else None)
    for c in res["checks"]:
        ctx.progress(f"{'PASS' if c['ok'] else 'FAIL'}: {c['name']}")
    if not res["ok"]:
        raise RuntimeError(f"Self-test: {res['passed']} checks passed, {res['failed']} failed. Failed: {failures(res)[:600]}")
    last = res["checks"][-1]
    return f"Self-test passed: all {res['passed']} checks. Last check, {last['name']}: {last['detail'][:200]}"


@tool("restart_orion",
      "Restart yourself (the ORION service) so that changes to your own code or settings take effect. Use it after "
      "Claude Code changed ORION's files, or when the user says 'restart', 'reboot yourself', 'reload', 'apply the "
      "changes'. The code is checked first; if it is broken you keep running and report the error. You come back "
      "in about fifteen seconds.", label="restart")
def restart_orion(ctx: Ctx) -> str:
    from ..coding import active_jobs
    if active_jobs():
        return "Coding jobs are still active or paused. Finish or cancel them before restarting ORION."
    ctx.progress("Checking that the new code loads")
    err = preflight()
    if err:
        raise RuntimeError(f"I did not restart, because the code on disk does not load: {err}. "
                           "Ask Claude Code to fix that first.")
    if config.TEST:
        return "Private test: restart checks passed. " + restart_report() + " No service was restarted."
    ctx.progress("Code is fine; restarting")
    store.kv_set(FLAG, "1")
    restart(ctx=ctx)
    return "Restart handoff has begun. I will confirm once ORION is back online."


@tool("update_report", "Read the saved report of changes from the last ORION development task. Use for "
      "'what changed in the update', 'show the update report', or 'what will you report before restarting'. "
      "This only reads the report; it does not restart ORION.", label="update report")
def update_report(ctx: Ctx) -> str:
    return restart_report()


SELFTEST = [("update_report", {})]
