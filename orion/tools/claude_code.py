"""Claude Code: ORION's engineer.

Two tools:
  ask_claude_code   a question or task in any of your project folders (may edit files, may not run commands).
  develop_orion     ORION improves ITSELF: snapshot -> Claude Code writes and tests the change -> ORION runs its own
                    self-test -> restart to load it. If the tests fail, the change is rolled back automatically.
  undo_last_change  put ORION's code back to how it was before the last develop_orion run.

Claude Code runs headless through its command-line tool; what it does is mirrored on the satellite core.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path

from .. import config, store, control, coding, selection, changes, acceptance, isolation, codestream
from ..hub import hub
from . import Ctx, tool

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LOGIN_HELP = ("Claude Code is installed but not signed in. Run claude_login.bat in the ORION folder once, type /login, "
              "finish the sign-in in the browser, then ask me again.")
GIT = ["git", "-c", "user.name=ORION", "-c", "user.email=orion@localhost", "-c", "core.autocrlf=false"]
_dev_lock = threading.Lock()
log = logging.getLogger(__name__)

DEV_BRIEF = """You are working on ORION, a local voice assistant, in its own source folder. ORION itself sent you
this request on behalf of its owner, who is not at the keyboard: nobody can answer questions, so make sensible
decisions and finish the job. Read CHANGES.md, then CLAUDE.md, and inspect git status/diff first. Follow the project guide (it applies to every coding agent, not only Claude).

Definition of done:
1. The change is implemented (a new tool is a function with the @tool decorator in orion/tools/).
2. `.venv\\Scripts\\python.exe scripts\\selftest.py` passes.
3. You proved the change works through the real assistant with
   `.venv\\Scripts\\python.exe scripts\\selftest.py --live --ask "<a sentence the owner would say>"`
   and you read the output to confirm the right tool ran and the reply is correct. Fix and repeat until it does.
4. Your final message says, in plain words for a non-programmer, what ORION can do now and one example phrase
   to say. If something could not be done, say exactly what and why.

If you run in a sandbox, a few self-test checks (screen capture, window list) can fail for reasons that have
nothing to do with your change: run the self-test once BEFORE editing to see which, and do not try to fix those.
If you cannot run commands at all, finish the code carefully and say so; ORION runs the self-test itself
afterwards and sends you any failures.

Do not restart or stop the running ORION (port 8790): ORION restarts itself after you finish.

The request:
"""


def cli_path() -> str | None:
    """config claude.exe, else `claude` on PATH, else the newest copy shipped with the Claude desktop app."""
    p = config.get("claude.exe")
    if p and os.path.exists(p):
        return p
    found = shutil.which("claude")
    if found:
        return found
    base = Path(os.environ.get("LOCALAPPDATA", "")) / "Claude-Data"
    hits = sorted(base.glob("*/claude-code/*/*/claude.exe"), key=lambda f: f.stat().st_mtime)
    return str(hits[-1]) if hits else None


def projects() -> dict[str, str]:
    cfg = {str(k).lower(): str(v) for k, v in (config.get("claude.projects", {}) or {}).items()}
    cfg.setdefault("orion", str(config.ROOT))
    return cfg


def clean_env() -> dict:
    """Never pass another Claude session's variables on; the CLI must use its own sign-in."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC"))}


def _step(block: dict) -> str:
    """One line for the satellite label from a tool call Claude makes."""
    name, inp = block.get("name", "tool"), block.get("input") or {}
    target = str(inp.get("file_path") or inp.get("path") or inp.get("pattern") or inp.get("command")
                 or inp.get("description") or "")
    if name != "Bash" and ("/" in target or "\\" in target):
        target = Path(target).name or target
    return f"Claude: {name} {target[:70]}".strip()


def _activity(block: dict) -> str:
    """Plain-words description of what Claude Code is doing, from the tool it just called (for task_status)."""
    name, inp = block.get("name", ""), block.get("input") or {}
    f = Path(str(inp.get("file_path") or inp.get("path") or "")).name
    if name in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
        return f"writing code ({f})" if f else "writing code"
    if name in ("Read", "Grep", "Glob", "LS"):
        return f"reading code ({f})" if f else "reading the code"
    if name == "Bash":
        cmd = str(inp.get("command") or "").lower()
        if "selftest" in cmd or "pytest" in cmd or " test" in cmd:
            return "running tests" + (" with the real assistant" if "--live" in cmd else "")
        if "screenshot" in cmd:
            return "looking at the screen"
        return "running command: " + cmd[-160:]
    if name in ("WebSearch", "WebFetch"):
        return "researching online"
    if name in ("TodoWrite", "Task", "Agent"):
        return "planning the work"
    return f"using {name}" if name else "thinking"


def run_claude(ctx: Ctx, task: str, cwd: str, session_key: str, new_conversation: bool, extra: list[str],
               on_limits=None) -> tuple[str, list[str]]:
    """Run Claude Code to completion. Returns (its final answer, names of files it edited). Raises on failure.
    on_limits receives Claude's rate_limit_info (plan usage per window) whenever the CLI reports it."""
    exe = cli_path()
    if not exe:
        raise RuntimeError("Claude Code's command-line tool is not installed. Install it with: npm install -g "
                           "@anthropic-ai/claude-code, then run claude_login.bat in the ORION folder.")
    args = [exe, "-p", "--output-format", "stream-json", "--verbose", *extra]
    session = None if new_conversation else store.kv_get(session_key)
    from ..engineers import worker_timeout

    def run(argv: list[str]) -> tuple[str, bool, str | None, list[str]]:
        with control.process(argv, cwd=cwd, env=clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                creationflags=NO_WINDOW, timeout=worker_timeout(ctx)) as proc:
            proc.stdin.write(task)
            proc.stdin.close()
            result, is_error, sid, touched, tail = "", False, None, [], []
            commands = set()                                  # ids of Bash calls: only their output is mirrored
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    ev = json.loads(line)
                except ValueError:
                    tail.append(line[:200])
                    continue
                sid = ev.get("session_id") or sid
                if ev.get("type") == "system" and ev.get("model") and ctx.task:
                    from .. import engineers
                    ctx.task.model_shown = str(ev["model"])          # what Claude Code says it is running
                    hub.emit("node_identity", id=ctx.node_id, project=ctx.task.project or ctx.task.label,
                             cwd=ctx.task.cwd, engineer="Claude Code", model=engineers.shown(ctx.task))
                    ctx.progress(f"Claude Code is running {engineers.shown(ctx.task)}")
                if ev.get("type") == "user":
                    ctx.activity("tool finished; awaiting the next agent report")
                    content = (ev.get("message") or {}).get("content")
                    for b in content if isinstance(content, list) else []:
                        if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id") in commands:
                            codestream.emit(ctx.node_id, "engineer", "output",
                                            codestream.result_text(b.get("content"))[-1500:], ok=not b.get("is_error"))
                if ev.get("type") == "assistant":
                    for b in (ev.get("message") or {}).get("content") or []:
                        if b.get("type") == "tool_use":
                            ctx.activity(_activity(b))
                            ctx.progress(_step(b))
                            codestream.tool_events(ctx.node_id, str(b.get("name") or "tool"), b.get("input") or {})
                            if b.get("name") == "Bash":
                                commands.add(b.get("id"))
                            f = (b.get("input") or {}).get("file_path")
                            if f and b.get("name") in ("Edit", "Write", "NotebookEdit") and Path(f).name not in touched:
                                touched.append(Path(f).name)
                        elif b.get("type") == "text" and b.get("text", "").strip():
                            ctx.activity("thinking and explaining")
                            ctx.progress("Claude: " + b["text"].strip().splitlines()[0][:90])
                            codestream.emit(ctx.node_id, "engineer", "say", b["text"].strip())
                elif ev.get("type") == "rate_limit_event" and on_limits:
                    on_limits(ev.get("rate_limit_info") or {})
                elif ev.get("type") == "result":
                    result, is_error = str(ev.get("result") or ""), bool(ev.get("is_error"))
            proc.wait(timeout=30)
            if not result:
                result, is_error = " ".join(tail[-3:]) or f"Claude Code exited with code {proc.returncode}.", True
            return result, is_error, sid, touched

    try:
        result, is_error, sid, touched = run(args + (["--resume", session] if session else []))
    except control.Cancelled:
        store.kv_set(session_key, "")  # do not resume a half-executed conversation on the next request
        raise
    if is_error and session:                                  # the saved conversation is gone: start a new one
        ctx.progress("Previous Claude conversation unavailable; starting a new one")
        result, is_error, sid, touched = run(args)
    if "not logged in" in result.lower() or "/login" in result.lower():
        raise RuntimeError(LOGIN_HELP)
    if is_error:
        raise RuntimeError(f"Claude Code reported a problem: {result[:400]}")
    if sid:
        store.kv_set(session_key, sid)
    return result.strip(), touched


def _show(name: str, text: str) -> None:
    """Put Claude's full answer in the conversation; ORION speaks a short version."""
    store.add_chat("orion", f"{name}: {text}")
    hub.emit("reply", id=uuid.uuid4().hex[:8], text=f"{name}: {text}", final=True, quiet=True)


# ---------------------------------------------------------------- snapshots (git, local only)

def git(*args: str, check: bool = True) -> str:
    r = subprocess.run([*GIT, *args], cwd=str(config.ROOT), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", creationflags=NO_WINDOW, timeout=120)
    if check and r.returncode:
        raise RuntimeError(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()[:200]}")
    return r.stdout.strip()


def snapshot(message: str) -> str:
    """Commit the current state of ORION's code and return the commit id (secrets and data are git-ignored)."""
    if not (config.ROOT / ".git").exists():
        git("init", "-q")
    git("add", "-A")
    if git("status", "--porcelain") or not git("rev-parse", "--verify", "-q", "HEAD", check=False):
        git("commit", "-q", "--allow-empty", "-m", message)
    return git("rev-parse", "HEAD")


def rollback(commit: str) -> None:
    git("reset", "-q", "--hard", commit)
    git("clean", "-q", "-fd")                                 # removes new files; ignored ones (data, .env) are kept


def selftest(asks: list[str] | None = None, live: bool = True, cwd=None) -> dict:
    """Run scripts/selftest.py in a fresh process (so it sees the code on disk, not the code in memory)."""
    py = os.path.join(os.path.dirname(sys.executable), "python.exe")
    argv = [py if os.path.exists(py) else sys.executable, "scripts/selftest.py", "--json"]
    if live:
        argv.append("--live")
    for a in asks or []:
        argv += ["--ask", a]
    r = control.run(argv, cwd=str(cwd or config.ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
                       env={**clean_env(), "PYTHONIOENCODING": "utf-8", "ORION_MODELS_DIR": str(config.MODELS)}, creationflags=NO_WINDOW, timeout=900)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        err = (r.stderr or r.stdout).strip().splitlines()[-3:]
        return {"ok": False, "passed": 0, "failed": 1, "checks": [{"name": "self-test runs", "ok": False, "detail": " | ".join(err)[:400]}]}


def failures(res: dict) -> str:
    return "; ".join(f"{c['name']}: {c['detail'][:160]}" for c in res["checks"] if not c["ok"]) or "none"


# ---------------------------------------------------------------- tools

# The brain fills engineer and model from his own words before the call runs (selection.explicit), so the model
# only needs to know to leave them alone.
ENGINEER_PARAM = {"type": "string", "description": "Leave empty unless he names claude, codex or local"}
MODEL_PARAM = {"type": "string", "description": "Leave empty unless he names an exact model"}
PRIORITY_PARAM = {"type": "string", "description": "high (broken or urgent), normal, or low (no rush)"}


def _tell(text: str) -> None:
    """Say a routing decision aloud; silent when no brain is running (tests, direct calls)."""
    try:
        from .. import brain
        if brain.brain is not None:
            brain.brain.say(text)
    except Exception:  # noqa: BLE001
        pass


def _route(ctx: Ctx, job, kind: str, cwd, priority: str = "") -> None:
    """Size the job always (for the record); choose the engineers only when the owner named nobody."""
    from .. import router
    size, visual, _ = router.size_of(job.request, cwd)
    job.sizing = {"kind": kind, "size": size, "visual": visual}
    job.route = None
    if job.choice.engineer != "auto":
        return
    ctx.stage("choosing the engineer", "Checking usage left, job size and past results")
    router.refresh_usage()
    job.route = router.plan(kind, job.request, cwd, priority)
    job.notice(job.route.detail())
    _tell(job.route.say())


def _outcome(job, engineer: str, ok: bool, reason: str = "") -> None:
    """Write one engineer's result into the routing record, with what it cost in plan usage."""
    from .. import engineers, router
    try:
        before, started = getattr(job, "usage_start", {}).pop(engineer, ({}, datetime.now()))
        sizing = getattr(job, "sizing", {"kind": "task", "size": "medium", "visual": False})
        router.record(engineer, sizing["kind"], sizing["size"], ok, (datetime.now() - started).total_seconds(),
                      before, router.usage_snapshot(engineer), reason, sizing["visual"])
    except Exception:  # noqa: BLE001  bookkeeping must not fail a job
        log.exception("Could not record the coding outcome")


def _hand_over(job, engineer: str, strikes: dict, why: str) -> str:
    """After two failed rounds by an engineer ORION chose, move the job down the ladder. Returns a prompt note."""
    from .. import engineers
    strikes[engineer] = strikes.get(engineer, 0) + 1
    route = getattr(job, "route", None)
    if not route or strikes[engineer] < 2 or job.choice.engineer != "auto":
        return ""
    _outcome(job, engineer, False, why)
    if not route.demote(engineer, why):
        return ""
    text = (f"{engineers.LABELS[engineer]} failed the checks twice; handing the job to "
            f"{engineers.LABELS[route.order[0]]} with the work so far.")
    job.notice(text)
    _tell(text)
    return ("\nAnother engineer's unfinished attempt is in this folder and failed the checks below. Inspect "
            "`git status` / `git diff`, keep what is right, and fix or replace what is not.")


def hud_check(ctx: Ctx, cwd, files: list[str]) -> str:
    """A change under ui/ is checked in a real (headless) browser against a private copy: the self-test alone
    cannot see the HUD. Returns evidence, or raises with the failing assertion."""
    if not any(f.replace("\\", "/").startswith("ui/") for f in files) or not config.get("engineers.hud_checks", True):
        return ""
    scripts = ["check_windows_browser"]
    if any("mindmap" in f.lower() or "memorymap" in f.lower() or "notegraph" in f.lower() for f in files):
        scripts.append("check_mindmap_browser")
    py = os.path.join(os.path.dirname(sys.executable), "python.exe")
    passed = []
    for name in scripts:
        if not (Path(cwd) / "scripts" / f"{name}.py").exists():
            continue
        ctx.stage("checking the HUD in a browser", name)
        r = control.run([py if os.path.exists(py) else sys.executable, "-m", f"scripts.{name}"], cwd=str(cwd),
                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                        env={**clean_env(), "PYTHONIOENCODING": "utf-8", "ORION_MODELS_DIR": str(config.MODELS)},
                        creationflags=NO_WINDOW)
        if r.returncode:
            tail = "\n".join((r.stdout + "\n" + r.stderr).strip().splitlines()[-12:])
            raise RuntimeError(f"HUD browser check {name} failed:\n{tail[-2500:]}")
        passed.append(name)
    return ("HUD browser checks passed: " + ", ".join(passed) + ".") if passed else ""


def needed_copies(now: float | None = None) -> set[str]:
    """Isolated copies that must not be swept: running jobs, the last applied change (undo and the update report
    refer to it), and failed or cancelled jobs young enough that 'recover task' may still want their work."""
    import time
    from .. import jobstore
    from . import TASKS
    now = time.time() if now is None else now
    days = float(config.get("engineers.keep_failed_copies_days", 7))
    keep = {getattr(t.job, "workspace", "") for t in list(TASKS.values()) if t.finished is None and t.job is not None}
    try:
        keep.add(json.loads(store.kv_get("dev:last") or "{}").get("checkout", ""))
    except (ValueError, AttributeError):
        pass
    for row in jobstore.list_saved():
        if row.get("workspace") and row.get("status") not in ("done", "recovered") \
                and now - float(row.get("updated", 0)) < days * 86400:
            keep.add(row["workspace"])
    return {p for p in keep if p}


def sweep_copies() -> None:
    """Remove old isolated copies in the background. Only the real running ORION does this: a unit test's fake
    store cannot say which copies are still needed. Never raises."""
    from .. import router
    if not router.live() or not config.get("engineers.clean_old_copies", True):
        return

    def work():
        try:
            deleted, kept = isolation.cleanup(needed_copies(), float(config.get("engineers.copy_min_age_hours", 6)))
            if deleted:
                log.info("Removed %d old isolated copies, kept %d", deleted, kept)
        except Exception:  # noqa: BLE001
            log.exception("Could not clean old isolated copies")
    threading.Thread(target=work, daemon=True, name="sweep-copies").start()


REVIEW = """You are reviewing a change that a SMALL LOCAL MODEL made to ORION's source in this folder. Do not edit
anything. Run `git status` and `git diff` to see the whole change (new files included), then judge it against the
owner's request below.

Reject when: a requirement of the request is missing or wrong; something was changed that the request did not ask
for (small models often "fix" similar-looking code elsewhere); there is a real bug; or a hard rule in CLAUDE.md is
broken. Do not reject for style, naming or missing extras.

Your FIRST line must be exactly APPROVE or REJECT. After REJECT give a short numbered list: what is wrong, in which
file, and what the correct state is (for an unrequested change: "revert it").

The owner's request:
"""


def independent_review(ctx: Ctx, job, cwd, request: str) -> str:
    """A change by the local model is read by a stronger engineer before it lands. Tests cannot see a wrong but
    harmless-looking edit (a real trial renamed four buttons when asked for one, and passed every test).
    Returns evidence text; raises RuntimeError with the reviewer's objections on REJECT."""
    from .. import engineers, router
    route = getattr(job, "route", None)
    if not config.get("engineers.review_local_changes", True):
        return "Independent review is switched off."
    if route is None:
        return "Not independently reviewed: you chose the local model yourself, so no other provider was used."
    # Either cloud model can read a small diff: use the plan with the most room left.
    reviewers = [n for n in sorted(router.CLOUD, key=lambda n: max(router.usage_snapshot(n).values(), default=0))
                 if n in engineers.RUNNERS and not engineers.cooldown(n) and router.headroom(n, "small", 0)[0]]
    for name in reviewers:
        ctx.stage("independent review", f"{engineers.LABELS[name]} reads the local model's change")
        try:
            verdict = engineers.RUNNERS[name](ctx, REVIEW + router.core_request(request)[:4000], str(cwd), "read",
                                              f"review:{ctx.node_id}", True)[0].strip()
        except control.Cancelled:
            raise
        except engineers.Limit as e:
            engineers.set_cooldown(name, e.until)
            continue
        except Exception as e:  # noqa: BLE001  an unreachable reviewer must not block the job; say so instead
            log.warning("Independent review by %s failed: %s", name, e)
            continue
        first = verdict.splitlines()[0].upper() if verdict else ""
        if "REJECT" in first:
            raise RuntimeError(f"Independent review by {engineers.LABELS[name]} rejected the change:\n{verdict[:3000]}")
        if "APPROVE" in first:
            return f"Independently reviewed and approved by {engineers.LABELS[name]}."
    return "Not independently reviewed: no cloud engineer was reachable or had usage left."


@tool("ask_claude_code",
      "A coding job or code question in one of his OTHER projects: marketing agent, site audit, or local development "
      "(new apps, sites and scripts on the Desktop: 'build me a new app', 'start a new project'). Claude Code "
      "(heard as 'cloud code'), Codex / ChatGPT or the local model does it; ORION picks unless he names one. For "
      "changes to ORION itself use develop_orion. Pass his request in full. Background.",
      {"task": {"type": "string", "description": "The complete instruction for the agent"},
       "project": {"type": "string", "description": "Which project folder: orion (default), marketing agent, site "
                                                    "audit, local development (new projects)"},
       "engineer": ENGINEER_PARAM,
       "model": MODEL_PARAM,
       "checks": acceptance.PARAM,
       "priority": PRIORITY_PARAM},
      ["task"], label="coding agent", background=True)
def ask_claude_code(ctx: Ctx, task: str, project: str = "orion", engineer: str = "", new_conversation: bool = False,
                    model: str = "", checks: list | None = None, priority: str = "") -> str:
    from .. import engineers
    engineer = engineer or "auto"
    selection.validate(engineer, model)
    checks = acceptance.validate(checks)
    projs = projects()
    key = project.lower().replace("_", " ").strip()
    hits = [key] if key in projs else [k for k in projs if key and (key in k or k in key)]
    if Path(project).is_absolute():
        hits = [k for k, folder in projs.items() if Path(folder).resolve() == Path(project).resolve()]
    if len(hits) != 1:
        raise RuntimeError("Which project should I code in? Choose: " + ", ".join(projs))
    name, cwd = hits[0], projs[hits[0]]
    if not os.path.isdir(cwd):
        raise RuntimeError(f"The project folder {cwd} does not exist.")
    if Path(cwd).resolve() == config.ROOT.resolve():
        return develop_orion(ctx, task, engineer=engineer, model=model, checks=checks, priority=priority)
    return project_task(ctx, task, name, cwd, engineer, model, checks, priority)


def project_task(ctx: Ctx, task: str, name: str, cwd: str, engineer: str = "auto", model: str = "",
                 checks: list | None = None, priority: str = "", access: str = "edit", follow_up=None) -> str:
    """Run one coding job in a project folder, with ORION's checks and hand-over. Used by ask_claude_code and by
    the client website builds (orion/tools/leads.py), which pass a folder of their own.

    follow_up: called once the work passes its checks; if it returns a task, a fresh worker does that too, and it
    is asked again, up to three times, until it returns nothing (the website builds use it to show the agent
    screenshots of what it built; a 3D build gets two looks)."""
    from .. import engineers
    checks = checks or []
    job = coding.CodingJob(ctx, task, name, cwd, engineer, model)
    job.checks = checks
    _route(ctx, job, "task", cwd, priority)

    def attempt(job):
        from .. import localcoding
        before = localcoding.inventory(Path(cwd).resolve())
        prompt = job.brief() + acceptance.brief(checks)
        strikes = {}
        rounds = 3 if not job.route else 2 * len(job.route.order) + 1
        for repair in range(rounds):
            text, touched, who = engineers.run(ctx, prompt, cwd, access, "task", job.choice.engineer,
                                               f"coding:{ctx.node_id}", True)
            who_name = engineers.name_of(who)
            ctx.stage("checking acceptance", "Checking required artifacts and supported project tests")
            try:
                evidence = acceptance.verify(cwd, checks)
                if who_name != "local":
                    after = localcoding.inventory(Path(cwd).resolve())
                    changed = {n for n in before.keys() | after.keys() if before.get(n) != after.get(n)}
                    evidence += " " + "; ".join(localcoding.verify(ctx, Path(cwd).resolve(), changed))
                job.verification = {"artifacts": evidence}
                _outcome(job, who_name, True)
                break
            except (RuntimeError, ValueError, OSError) as exc:
                job.verification = {"failed": str(exc)[-1000:]}
                if isinstance(exc, control.ProcessCleanupError) or repair == rounds - 1:
                    _outcome(job, who_name, False, str(exc))
                    raise
                note = _hand_over(job, who_name, strikes, str(exc))
                prompt = (job.brief() + acceptance.brief(checks) + note +
                          "\nRepair this failed acceptance check, preserving other work: " + str(exc)[-6000:])
        for n in range(3):
            more = follow_up() if follow_up else ""
            if not more:
                break
            ctx.stage("reviewing the result", f"Review pass {n + 1}, on what was built")
            second, _, who = engineers.run(ctx, more, cwd, access, "task", job.choice.engineer, f"coding:{ctx.node_id}", True)
            evidence = acceptance.verify(cwd, checks)
            text = f"{text}\n\nReview pass {n + 1}: {second}"
        _show(f"{who}, {name}", text)
        return f"Worker ({who}) finished in project '{name}'. {evidence}\nWorker report (not independent proof): {text[:1500]}"
    return job.run(attempt)



@tool("develop_orion",
      "Change or extend ORION itself: a new ability or tool, a fix, a change in how it looks or behaves ('add the "
      "ability to ...', 'learn to ...', 'fix yourself', 'change your ...'), anything no tool can do yet, or repairing "
      "a recorded problem ('fix that error', incident 'last'). An engineer writes and tests the change, ORION "
      "self-tests and restarts; failed tests undo it. Describe the request in full. Background, several minutes.",
      {"request": {"type": "string", "description": "What ORION should be able to do, in full"},
       "test_phrase": {"type": "string", "description": "A safe sentence he would say to use it"},
       "engineer": ENGINEER_PARAM, "model": MODEL_PARAM, "checks": acceptance.PARAM, "priority": PRIORITY_PARAM,
       "incident": {"type": "string", "description": "To repair a recorded problem: its id or 'last'"}},
      ["request"], label="self-development", background=True)
def develop_orion(ctx: Ctx, request: str, test_phrase: str = "", engineer: str = "", model: str = "",
                  checks: list | None = None, priority: str = "", incident: str = "") -> str:
    engineer = engineer or "auto"
    selection.validate(engineer, model)
    checks = acceptance.validate(checks)
    from .. import incidents, playbooks
    fault = None
    if str(incident or "").strip():
        fault = incidents.get(incident)
        if not fault:
            raise RuntimeError("I have no recorded incident matching that. Ask me what went wrong to list them.")
        request += incidents.brief(fault)
    if not _dev_lock.acquire(blocking=False):
        raise RuntimeError("A self-development task already owns this project. Revise/resume that task first.")
    sweep_copies()
    from .. import engineers
    from . import selfcare
    before, checkout, job = None, None, None
    previous = {key: store.kv_get(key) or "" for key in ("dev:undo", "dev:last", selfcare.FLAG)}
    asks = [test_phrase] if test_phrase.strip() else None
    root = str(config.ROOT)
    try:
        job = coding.CodingJob(ctx, request, "orion", root, engineer, model)
        job.checks = checks
        job.test_phrase = test_phrase
        with control.use(None):
            ctx.stage("preparing isolated checkout", "Saving baseline; production source will not be edited by the worker")
            before = snapshot(f"Before: {request[:60]}")
            checkout = isolation.Checkout(config.ROOT, before)
            job.workspace = str(checkout.path)
        _route(ctx, job, "develop", root, priority)
        def attempt(job):
            # A revision during the restart countdown must first undo only our promoted files.
            with control.use(None):
                checkout.undo()
            ctx.plan("writing isolated code", "checking acceptance", "running isolated tests", "applying validated changes")
            prompt = (DEV_BRIEF + job.brief().replace(root, str(checkout.path)) + acceptance.brief(checks) +
                      f"\nISOLATION: work ONLY in {checkout.path}. Production source is off limits. "
                      f"Use {sys.executable} for Python tests; there is no copied virtualenv. "
                      "Do not change existing regression tests; add new tests instead. ORION runs verification.")
            strikes = {}
            rounds = 3 if not job.route else 2 * len(job.route.order) + 1
            for repair in range(rounds):
                ctx.stage("writing isolated code", f"{job.choice.engineer}; checkout: {checkout.path}")
                try:
                    text, _, who = engineers.run(ctx, prompt, str(checkout.path), "full", "develop",
                                                 job.choice.engineer, f"develop:{ctx.node_id}", True)
                except TimeoutError as exc:
                    # A worker stopped at its time limit has usually done the work and was still testing. Its
                    # edits are in the copy: judge them with ORION's own checks instead of throwing them away.
                    with control.use(None):
                        partial = checkout.changed()
                    if not partial:
                        raise
                    who = engineers.LABELS.get(getattr(ctx.task, "engineer", ""), "the engineer") if ctx.task else "the engineer"
                    text = (f"{who} was stopped at its time limit before its final report ({exc}). "
                            f"It had changed {len(partial)} files; ORION's own checks decide whether that work is complete.")
                    job.notice(text)
                    job.observe(text)
                    prompt += ("\nThe previous worker was stopped at its time limit. Its edits are in this folder: "
                               "inspect `git status` / `git diff`, do not start over, finish only what is missing.")
                who_name = engineers.name_of(who)
                ctx.stage("checking acceptance", "Verifying artifacts before testing or applying")
                try:
                    evidence = acceptance.verify(checkout.path, checks)
                    files = checkout.changed()
                    if not files:
                        return "Worker made no source changes. " + evidence
                    ctx.stage("running isolated tests", str(checkout.path))
                    res = selftest(asks, cwd=checkout.path)
                    job.verification = {"artifacts": evidence, "tests_passed": res.get("passed", 0), "tests_ok": res["ok"]}
                    if not res["ok"]:
                        raise RuntimeError(failures(res))
                    seen = hud_check(ctx, checkout.path, files)
                    if seen:
                        evidence += " " + seen
                        job.verification["hud"] = seen
                    if who_name == "local":
                        reviewed = independent_review(ctx, job, checkout.path, request)
                        evidence += " " + reviewed
                        job.verification["review"] = reviewed
                    break
                except (RuntimeError, ValueError, OSError) as exc:
                    job.verification = {"failed": str(exc)[-1000:]}
                    if isinstance(exc, control.ProcessCleanupError) or repair == rounds - 1:
                        _outcome(job, who_name, False, str(exc))
                        raise
                    prompt += _hand_over(job, who_name, strikes, str(exc))
                    prompt += "\nRepair actual acceptance/test failure without weakening existing tests: " + str(exc)[-6000:]
            _outcome(job, who_name, True)
            playbooks.record(request, who, files, checkout.path, text)
            changes.record(who, ctx.node_id, files, res["passed"], root=checkout.path)
            report = changes.task_report(checkout.path, before, files)
            ctx.stage("applying validated changes", "Checking production for concurrent edits")
            checkout.apply()
            ctx.check()
            after = snapshot(f"{request[:70]}\n[{who}] isolated revision {job.version}")
            store.kv_set("dev:undo", before)
            store.kv_set("dev:last", json.dumps({"request": request, "before": before, "after": after,
                "files": files, "report": report, "engineer": who, "revision": job.version, "checkout": str(checkout.path),
                "when": datetime.now().isoformat(timespec="minutes")}))
            store.kv_set(selfcare.FLAG, f"The source passed {res['passed']} checks and restart was requested.")
            if fault:
                incidents.update(fault["id"], fixed=True, fixed_by=who)
            while any(other is not job for other in coding.active_jobs()):
                control.sleep(0.2)
            selfcare.restart(delay=22, ctx=ctx, report=report)
            return (f"Source applied by {who} after {res['passed']} isolated test checks. {evidence} "
                    f"Restart handoff begun. {text[:1000]}")
        return job.run(attempt)
    except control.ProcessCleanupError:
        # Never touch files while an owned worker may still be alive; retain the checkout.
        raise
    except Exception as exc:
        with control.use(None):
            if checkout:
                ctx.stage("rolling back", "Restoring only this job's promoted files; isolated edits retained for inspection")
                checkout.undo()
            for key, value in previous.items():
                store.kv_set(key, value)
        note = " Self-development changes rolled back; production edits by others are preserved."
        if isinstance(exc, control.Cancelled):
            raise control.Cancelled(str(exc) + note) from exc
        failed = getattr(getattr(job, "route", None), "failed", {})
        if failed:
            note += " Engineers tried: " + "; ".join(f"{n} ({why[:80]})" for n, why in failed.items()) + "."
        incidents.record("coding_job", f"Self-development failed: {str(exc)[:200]}", str(exc),
                         said=request[:300], check=False)
        raise RuntimeError(str(exc) + note) from exc
    finally:
        _dev_lock.release()



@tool("consult_expert",
      "A better answer from a large cloud model, for hard questions, careful or long writing, planning, analysis, or "
      "'ask ChatGPT', 'ask Claude', 'think harder', 'second opinion'. It only answers; it changes nothing. Pass the "
      "full question with its context. Background.",
      {"question": {"type": "string", "description": "The complete question or writing task, with context"},
       "engineer": ENGINEER_PARAM, "model": MODEL_PARAM},
      ["question"], label="cloud expert", background=True)
def consult_expert(ctx: Ctx, question: str, engineer: str = "", model: str = "") -> str:
    choice = selection.validate(engineer, model)
    if ctx.task:
        ctx.task.model = choice.model
    from .. import engineers
    scratch = config.DATA / "consult"
    scratch.mkdir(parents=True, exist_ok=True)
    ctx.plan("choosing a model", "thinking", "finishing")
    ctx.stage("choosing a model")
    ctx.stage("thinking")
    text, _, who = engineers.run(
        ctx, "Answer the following for a person who will hear it read aloud and see the full text on screen. Be "
             "direct and complete; do not ask questions back; do not create or change any files.\n\n" + question,
        str(scratch), "read", "consult", engineer, "consult", True)
    ctx.stage("finishing")
    store.kv_set("expert:last_report", text[:32000])
    _show(who, text)
    return (f"{who} answered. The full answer is on screen; give the user the gist in a few sentences."
            f"{engineers.heads_up()} Answer: {text[:2500]}")


@tool("engineer_status",
      "Which coding agents and cloud models you have (Claude Code, Codex / ChatGPT, the local model), which model "
      "each uses, how much of each usage limit is used and when it resets. Use for 'how much Claude have I used', "
      "'check my limits', 'how much usage is left', 'which model are you using', 'is Claude available', 'are you out "
      "of usage'. This reports provider availability and limits only. To check whether Codex is working on a task, "
      "or whether a job has finished, use task_status.",
      {"refresh": {"type": "boolean", "description": "true to measure Claude's usage fresh (costs a tiny bit of "
                                                     "usage); default false uses the last known numbers"}},
      label="usage and limits")
def engineer_status(ctx: Ctx, refresh: bool = False) -> str:
    from .. import engineers
    ctx.progress("Checking usage")
    engineers.codex_usage()
    u = engineers.usage("claude")
    if refresh:
        ctx.progress("Measuring Claude usage")
        engineers.refresh_claude_usage()
    lines = []
    for e in engineers.status():
        state = "not installed" if not e["installed"] else \
            f"out of usage until {e['limited_until']}" if e["limited_until"] else "ready"
        lines.append(f"{e['label']}: {state}, model {e['model']}, {e['usage']}")
    _show("Usage", "\n".join(lines))
    first = next((e["label"] for n in engineers.order("develop") for e in engineers.status()
                  if e["name"] == n and e["ready"]), "nobody")
    return "; ".join(lines) + ". Coding requires your explicit provider choice; automatic fallback is opt-in."


@tool("set_engineer_model",
      "Choose which model a coding agent uses from now on. Claude Code: opus (strongest, uses the limit fastest), "
      "fable, sonnet or haiku (lightest). Codex / ChatGPT: a model name such as gpt-6-astra. 'default' goes back to "
      "the app's own choice. Use for 'switch Claude to Opus', 'use Fable for coding', 'use a cheaper model'.",
      {"engineer": {"type": "string", "description": "claude or codex (also for 'ChatGPT')"},
       "model": {"type": "string", "description": "opus, fable, sonnet, haiku, a Codex model name, or default"}},
      ["engineer", "model"], label="choose model")
def set_engineer_model(ctx: Ctx, engineer: str, model: str) -> str:
    from .. import engineers
    name = engineers.resolve(engineer)
    if name not in ("claude", "codex"):
        raise RuntimeError("I can choose the model for Claude Code or Codex. Say which one.")
    value = engineers.set_model(name, model)
    return f"{engineers.LABELS[name]} now uses {value or 'its default model'} for my coding and questions."


SELFTEST = [("engineer_status", {})]             # read-only


@tool("undo_last_change",
      "Undo your last self-development change: put your own code back to how it was before the last develop_orion "
      "run, then restart. Use for 'undo that', 'revert the last change', 'go back to how you were'.",
      label="undo change")
def undo_last_change(ctx: Ctx) -> str:
    if not _dev_lock.acquire(blocking=False):
        return "Self-development is still running. Cancel it first and wait for rollback."
    try:
        return _undo_last_change(ctx)
    finally:
        _dev_lock.release()


def _undo_last_change(ctx: Ctx) -> str:
    from . import selfcare
    before = store.kv_get("dev:undo")
    if not before:
        return "There is no self-development change to undo."
    if git("rev-parse", "HEAD") == before and not git("status", "--porcelain"):
        return "My code is already at that earlier state."
    ctx.progress("Saving the current state first")
    snapshot("Before undo")
    ctx.progress("Restoring the earlier code")
    git("checkout", "-q", before, "--", ".")
    snapshot("Undo the last self-development change")
    err = selfcare.preflight()
    if err:
        raise RuntimeError(f"The earlier code does not load either: {err}")
    store.kv_set("dev:undo", "")
    store.kv_set(selfcare.FLAG, "I am back to how I was before the last change.")
    selfcare.restart(delay=10, ctx=ctx, report="Restored the source to the snapshot before the last development task.")
    return "The earlier code is restored. You restart in about ten seconds; tell the user that."
