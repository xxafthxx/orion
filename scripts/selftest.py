"""ORION self-test. Run it after every change.

    .venv\\Scripts\\python.exe scripts\\selftest.py                      # quick: code loads, tools are well formed, safe checks
    .venv\\Scripts\\python.exe scripts\\selftest.py --live               # + start a private test copy and talk to it
    .venv\\Scripts\\python.exe scripts\\selftest.py --live --ask "Flip a coin" --ask "What is my uptime?"
    .venv\\Scripts\\python.exe scripts\\selftest.py --json               # machine-readable result

Quick checks never open windows, play sound or change anything.
--live starts a second ORION on port 8791 in test mode (no HUD window, no scheduler, no spoken reminders), sends
each --ask through the real language model, and passes only if ORION replies and no tool fails. It runs the code
that is on disk now, so it tests a change BEFORE the real ORION is restarted.

A tool module can declare safe example calls that this script runs directly:
    SELFTEST = [("tool_name", {"arg": "value"})]          # must not open windows, speak, or change data
Exit code 0 = everything passed.
"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
TEST_PORT = 8791
results: list[dict] = []


def check(name: str, fn) -> bool:
    if os.environ.get("ORION_TEST_PROGRESS") == "1":
        print("Checking " + name, file=sys.stderr, flush=True)
    t = time.time()
    try:
        detail = fn()
        results.append({"name": name, "ok": True, "detail": str(detail or "")[:200], "s": round(time.time() - t, 2)})
        return True
    except Exception as e:  # noqa: BLE001
        tb = traceback.extract_tb(e.__traceback__)[-1]
        results.append({"name": name, "ok": False, "s": round(time.time() - t, 2),
                        "detail": f"{type(e).__name__}: {e} ({Path(tb.filename).name}:{tb.lineno})"[:400]})
        return False


# ---------------------------------------------------------------- quick checks

def quick() -> None:
    def imports():
        import orion.server  # noqa: F401
        from orion import tools
        tools.load_all()
        return f"{len(tools.TOOLS)} tools"
    if not check("code imports", imports):
        return
    from orion import brain, config, llm, store, tools
    from orion.tools import Ctx

    def well_formed():
        bad = []
        for name, t in tools.TOOLS.items():
            if t.route is not None:
                # A combined tool: every action must lead to a real tool, with arguments that tool accepts.
                from orion import execution
                for action in t.params["action"]["enum"]:
                    sample = {k: (1 if v.get("type") in ("integer", "number") else True if v.get("type") == "boolean"
                                  else (v.get("enum") or ["x"])[-1]) for k, v in t.params.items() if k != "action"}
                    target, args = t.route({"action": action, **sample})
                    if target not in tools.TOOLS or tools.TOOLS[target].route is not None:
                        bad.append(f"{name}.{action}: leads to unknown tool {target}")
                        continue
                    unknown = set(args) - set(tools.TOOLS[target].params)
                    if unknown:
                        bad.append(f"{name}.{action}: {target} has no argument {sorted(unknown)}")
                    try:
                        execution.validate_arguments(tools.TOOLS[target], args)
                    except ValueError as e:
                        if "missing" not in str(e) or "[]" not in str(e).split("missing arguments:")[1]:
                            bad.append(f"{name}.{action}: {e}")
                json.dumps(t.schema())
                continue
            sig = inspect.signature(t.fn)
            args = [p for p in sig.parameters if p != "ctx"]
            if "ctx" not in sig.parameters:
                bad.append(f"{name}: first argument must be ctx")
            if len(t.description) < 20:
                bad.append(f"{name}: description too short for the model to pick it")
            for p in t.params:
                if p not in args:
                    bad.append(f"{name}: parameter '{p}' is not an argument of the function")
            for r in t.required:
                if r not in t.params:
                    bad.append(f"{name}: required '{r}' is not in params")
            for a in args:
                if a not in t.params and sig.parameters[a].default is inspect.Parameter.empty:
                    bad.append(f"{name}: argument '{a}' has no default and is not in params")
            json.dumps(t.schema())
        if bad:
            raise AssertionError("; ".join(bad))
        return f"{len(tools.TOOLS)} tool definitions"
    check("tool definitions", well_formed)
    check("system prompt builds", lambda: f"{len(brain.system_prompt())} chars")

    def window():
        # Every tool's description is read by the model on every turn. Add enough of them and no room is left for
        # the conversation: the model then refuses the turn ("the prompt is longer than the context length").
        from orion import config
        size, fixed, room = int(config.get("llm.num_ctx", 8192)), brain.fixed_tokens(), brain.room_for_talk()
        if room < size * 0.2:
            raise RuntimeError(f"instructions and tool descriptions take about {fixed} of the model's {size} tokens, leaving {room} for "
                               "conversation (less than a fifth). Shorten tool descriptions in orion/tools, remove a tool, or raise llm.num_ctx.")
        return f"about {fixed} of {size} tokens are instructions and tools; {room} left for conversation"
    check("the prompt leaves room for a conversation", window)

    def storage():
        store.init()
        store.kv_set("selftest", "1")
        assert store.kv_get("selftest") == "1"
        return f"{len(store.list_reminders())} reminders, {len(store.list_leads())} leads"
    check("database", storage)

    def model():
        ok, msg = llm.check()
        if not ok:
            raise RuntimeError(msg)
        return msg
    check("language model reachable", model)

    from orion.tools import marketing, system, vision, windows
    check("system gauges", lambda: system.live_stats(with_gpu=True))
    check("monitors and windows", lambda: f"{len(windows.monitors())} monitors, {len(windows.describe())} windows")
    check("marketing queue readable", lambda: marketing.snapshot()["counts"])
    check("screen capture", lambda: f"{len(vision.capture(windows.monitors()[0]))} bytes")

    def voices():
        from orion.config import MODELS
        missing = [f for f in ("kokoro-v1.0.onnx", "voices-v1.0.bin") if not (MODELS / f).exists()]
        if missing:
            raise FileNotFoundError(", ".join(missing))
        import faster_whisper  # noqa: F401
        return "voice files present"
    check("voice models", voices)

    # example calls declared by tool modules
    import importlib
    import pkgutil
    import orion.tools as pkg
    for mod in pkgutil.iter_modules(pkg.__path__):
        m = importlib.import_module(f"orion.tools.{mod.name}")
        for tool_name, args in getattr(m, "SELFTEST", []) or []:
            def call(tool_name=tool_name, args=args):
                out = tools.TOOLS[tool_name].fn(Ctx("selftest"), **args)
                return out if isinstance(out, str) else json.dumps(out, default=str, ensure_ascii=False)
            check(f"tool {tool_name}({', '.join(f'{k}={v!r}' for k, v in args.items())})", call)

    def scripts():
        node = shutil.which("node")
        if not node:
            return "node not installed, skipped"
        with tempfile.TemporaryDirectory() as d:
            for f in (ROOT / "ui" / "js").glob("*.js"):
                tmp = Path(d) / (f.stem + ".mjs")
                tmp.write_text(f.read_text(encoding="utf-8"), encoding="utf-8")
                r = subprocess.run([node, "--check", str(tmp)], capture_output=True, text=True)
                if r.returncode:
                    raise SyntaxError(f"{f.name}: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else 'syntax error'}")
        return "HUD scripts parse"
    check("HUD javascript", scripts)

    def security_api():
        r = subprocess.run([sys.executable, "-m", "unittest", "scripts.test_security", "-q"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=40)
        if r.returncode:
            raise AssertionError((r.stderr or r.stdout)[-1200:])
        return (r.stderr or r.stdout).strip().splitlines()[-1]
    check("local API authentication + WebSocket security", security_api)

    def business_boundaries():
        """The business engine's safeguards (gates, budgets, approvals, stop switch, audit, what a model may write) and
        ORION's link to it. A change to ORION that weakens one of them fails here and is undone."""
        last = []
        for target in (["-m", "unittest", "enterprise.tests.test_enterprise", "-q"], [str(ROOT / "scripts" / "test_business.py")]):
            r = subprocess.run([sys.executable, *target], cwd=str(ROOT), capture_output=True, text=True, timeout=240)
            if r.returncode:
                raise AssertionError((r.stderr or r.stdout)[-1200:])
            last.append((r.stderr or r.stdout).strip().splitlines()[-3])
        return "; ".join(last)
    def outreach_emails():
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_outreach.py")], cwd=str(ROOT), capture_output=True,
                           text=True, timeout=120)
        if r.returncode:
            raise AssertionError((r.stderr or r.stdout)[-1200:])
        return (r.stderr or r.stdout).strip().splitlines()[-3] + ": Bulgarian for every finding, redrafts, what a model may not write"
    check("outreach emails in English and Bulgarian", outreach_emails)

    def no_asking():
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_no_asking.py")], cwd=str(ROOT), capture_output=True,
                           text=True, timeout=120)
        if r.returncode:
            raise AssertionError((r.stderr or r.stdout)[-1200:])
        return (r.stderr or r.stdout).strip().splitlines()[-3] + ": acts on his word, no false 'done', tidies the mind map"
    check("does what it is asked without asking leave", no_asking)

    def goals_and_video():
        r = subprocess.run([sys.executable, str(ROOT / "scripts" / "test_goals.py")], cwd=str(ROOT), capture_output=True,
                           text=True, timeout=300)
        if r.returncode:
            raise AssertionError((r.stderr or r.stdout)[-1200:])
        return (r.stderr or r.stdout).strip().splitlines()[-3] + (": goals planned from real tools, carried through, "
                                                                 "re-planned, built, noted; a video rendered")
    check("goals carried through, and video editing", goals_and_video)
    if (ROOT / "enterprise" / "tests" / "test_enterprise.py").exists():
        check("business engine: boundaries and ORION's link", business_boundaries)

    def poodle_motion():
        node = shutil.which("node")
        if not node:
            return "node not installed, skipped"
        r = subprocess.run([node, str(ROOT / "scripts" / "test_poodle.mjs")],
                           capture_output=True, text=True, timeout=30)
        if r.returncode:
            raise AssertionError(r.stderr.strip()[-1200:])
        return r.stdout.strip()
    check("poodle animation", poodle_motion)

    def constellation_logic():
        node = shutil.which("node")
        if not node:
            return "node not installed, skipped"
        passed = []
        for name in ("test_constellation.mjs", "test_constellation_clusters.mjs"):
            r = subprocess.run([node, str(ROOT / "scripts" / name)], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
            if r.returncode:
                raise AssertionError(f"{name}: {(r.stderr or r.stdout).strip()[-1200:]}")
            passed.append(name)
        return "mind map links, placement and clusters: " + ", ".join(passed)
    check("mind map constellation logic", constellation_logic)

    def thought_connections():
        import unittest
        from scripts import test_thought_connections
        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromModule(test_thought_connections).run(result)
        if not result.wasSuccessful():
            raise AssertionError("\n".join(detail for _, detail in result.failures + result.errors)[-1500:])
        return f"{result.testsRun} thought-connection checks passed"
    check("mind map thought connections", thought_connections)

    def client_pipeline():
        r = subprocess.run([sys.executable, "-m", "unittest", "scripts.test_agency", "-q"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=480)   # 66 tests, about 3.5 minutes: they build and photograph sites
        if r.returncode:
            raise AssertionError((r.stderr or r.stdout)[-1500:])
        return (r.stderr or r.stdout).strip().splitlines()[-3] + " (audit scoring, reading a site, whole-site build in 9 looks, placeholder photos, Bulgarian, no invented facts, Claude brief, upload)"
    check("client audit and redesign", client_pipeline)

    def end_of_turn():
        node = shutil.which("node")
        if not node:
            return "node not installed, skipped"
        r = subprocess.run([node, str(ROOT / "scripts" / "test_turn.mjs")], capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise AssertionError(r.stderr.strip()[-1200:])
        return r.stdout.strip()
    check("voice end of turn", end_of_turn)

    def talking_back():
        node = shutil.which("node")
        if not node:
            return "node not installed, skipped"
        r = subprocess.run([node, str(ROOT / "scripts" / "test_talkback.mjs")], capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise AssertionError((r.stderr or r.stdout).strip()[-1200:])
        return r.stdout.strip()
    check("voice talking back and microphone choice", talking_back)
    from scripts.test_settings import run_checks as settings_checks
    check("settings panel (config.yaml, .env, validation)", settings_checks)
    from scripts.test_projects import run_checks
    check("project initialization", run_checks)
    from scripts.test_workspace import run_checks as workspace_checks
    check("workspace file writing", workspace_checks)
    from scripts.test_brain import run_checks as brain_checks
    check("brain continuity", brain_checks)
    from scripts.test_cancellation import run_checks as cancellation_checks
    check("task cancellation", cancellation_checks)
    from scripts.test_steering import run_checks as steering_checks
    check("coding steering", steering_checks)
    from scripts.test_reliability import run_checks as reliability_checks
    check("reliability and recovery", reliability_checks)
    from scripts.test_localcoding import run_checks as local_coding_checks
    check("local coding workflow", local_coding_checks)
    from scripts.test_acceptance import run_checks as acceptance_checks
    check("acceptance and isolation", acceptance_checks)
    from scripts.test_images import run_checks as image_checks
    check("image workflows", image_checks)
    from scripts.test_durable_jobs import run_checks as durable_checks
    check("durable coding progress", durable_checks)
    from scripts.test_coding_resume import run_checks as resume_checks
    check("coding resume handoff", resume_checks)
    from scripts.test_restart_reporting import run_checks as restart_checks
    check("restart reporting", restart_checks)
    from scripts.test_awareness import run_checks as awareness_checks
    check("runtime self-knowledge", awareness_checks)
    from scripts.test_speed import run_checks as speed_checks
    check("prompt cache and live speech", speed_checks)
    from scripts.test_router import run_checks as router_checks
    check("engineer choice, hand-over and local method", router_checks)
    from scripts.test_listener import run_checks as listener_checks
    check("voice listener (speech, voiceprint, wake word)", listener_checks)
    _ = config


# ---------------------------------------------------------------- live checks

def live(asks: list[str]) -> None:
    import httpx
    from scripts.ask import ask
    # Never mistake an older test instance for the copy of the current code we launch below.
    port = TEST_PORT
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC"))}
    env.update(ORION_PORT=str(port), ORION_TEST="1", PYTHONIOENCODING="utf-8")
    # Quick regression fixtures include deliberately interrupted dummy jobs. Keep those out of live chat.
    env["ORION_DATA_DIR"] = str(Path(os.environ["ORION_DATA_DIR"]) / "live")
    log = open(ROOT / "data" / "selftest-instance.log", "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "orion", "--no-window"], cwd=ROOT, env=env, stdout=log,
                            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        def up():
            for _ in range(120):
                if proc.poll() is not None:
                    raise RuntimeError("the test copy exited at startup: " + _tail(ROOT / "data" / "selftest-instance.log"))
                try:
                    if httpx.get(f"http://127.0.0.1:{port}/", timeout=1).status_code == 200:
                        return f"test copy up on port {port}"
                except httpx.HTTPError:
                    time.sleep(0.5)
            raise TimeoutError("the test copy did not start within 60 s")
        if not check("test copy starts", up):
            return
        for q in asks:
            def run(q=q):
                r = asyncio.run(ask(q, port, quiet=True, timeout=180, data_dir=Path(env["ORION_DATA_DIR"])))
                used = ", ".join(f"{t['name']}{'' if t['ok'] else ' FAILED: ' + t['summary'][:120]}" for t in r["tools"]) or "no tool"
                reply = r["replies"][-1]["text"] if r["replies"] else "(no reply)"
                if not r["ok"]:
                    raise RuntimeError(f"tools: {used} | reply: {reply[:200]}")
                return f"tools: {used} | reply: {reply[:150]}"
            check(f"ask: {q}", run)
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()

    def constellation_browser():
        """The mind map in the real HUD (headless browser, its own private copy and generated vault). In the
        --live tier because it takes about 15 s and the quick tier runs after every local coding step."""
        r = subprocess.run([sys.executable, "-m", "scripts.check_constellation_browser"], cwd=ROOT, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = (r.stdout + "\n" + r.stderr).strip().splitlines()
        if r.returncode:
            raise AssertionError("\n".join(lines[-8:])[-1500:])
        return f"{sum(1 for x in lines if x.startswith('PASS'))} mind map browser stages passed"
    check("mind map constellation in the HUD", constellation_browser)

    def approve_click():
        """A real click on Approve inside the HUD, on a temporary copy of the marketing queue (nothing is posted)."""
        r = subprocess.run([sys.executable, "-m", "scripts.check_review_approve_browser"], cwd=ROOT, env=env,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = (r.stdout + "\n" + r.stderr).strip().splitlines()
        if r.returncode:
            raise AssertionError("\n".join(lines[-4:])[-1200:])
        return lines[-1][:220]
    check("approve button on the review pages", approve_click)


def _tail(path: Path, n: int = 3) -> str:
    try:
        return " | ".join(path.read_text(encoding="utf-8", errors="replace").strip().splitlines()[-n:])[:300]
    except OSError:
        return ""


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="also start a test copy and talk to it")
    ap.add_argument("--ask", action="append", default=[], help="a command to send in --live mode (repeatable)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    # Test chat, memory, jobs and telemetry must never modify the owner's database.
    with tempfile.TemporaryDirectory(prefix="orion-selftest-") as isolated:
        os.environ["ORION_DATA_DIR"] = isolated
        from orion import awareness
        baseline = awareness.files(ROOT, verification=True)
        quick()
        if (a.live or a.ask) and all(r["ok"] for r in results[:2]):
            live(a.ask or ["What time is it?"])
    awareness.record_verification(ROOT, baseline, results, bool(a.live or a.ask))
    failed = [r for r in results if not r["ok"]]
    if a.json:
        print(json.dumps({"ok": not failed, "passed": len(results) - len(failed), "failed": len(failed), "checks": results},
                         ensure_ascii=False, default=str))
    else:
        for r in results:
            print(f"{'PASS' if r['ok'] else 'FAIL'}  {r['name']}  ({r['s']}s)  {r['detail']}")
        print(f"\n{'ALL PASSED' if not failed else 'FAILED'}: {len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
