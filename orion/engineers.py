"""The engineers ORION can hand work to, and the switchboard that picks one.

ORION's own brain is a small local model. For real coding (and hard questions) it delegates to an agent:

  claude   Claude Code (Anthropic subscription)            strongest for changing ORION
  codex    Codex CLI, signed in with the ChatGPT account   separate, larger limits
  local    native Ollama or OpenCode worker               local planning, editing and managed checks

Each has its own usage limits. An explicit provider/model choice by the owner is binding: a limit or an
unavailable provider pauses that job for clarification. When the owner names nobody (or says auto), ORION chooses:
`router.plan` orders the engineers by job size, their record, remaining usage and priority, and a failure or an
exhausted plan hands the job to the next one. A contradictory choice ("Claude or Codex") still gets a question.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from . import config, store, control, selection, codestream
from .hub import hub

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
LIMIT = re.compile(r"usage limit|rate limit|limit reached|hit your (usage )?limit|hour limit|weekly limit|quota|"
                   r"too many requests|\b429\b|out of (credits|usage)|credit balance|insufficient_quota", re.I)
SIGNIN = re.compile(r"not logged in|/login|not signed in|unauthorized|\b401\b|sign in again|login required", re.I)
LABELS = {"claude": "Claude Code", "codex": "Codex (ChatGPT)", "local": "the local coding model"}
ALIASES = {"claude code": "claude", "cloud": "claude", "cloud code": "claude", "anthropic": "claude",
           "chatgpt": "codex", "chat gpt": "codex", "openai": "codex", "gpt": "codex", "codecs": "codex",
           "ollama": "local", "offline": "local", "qwen": "local", "": "auto", "any": "auto", "best": "auto"}
HANDOFF = ("\n\nNote: another engineer started this task and could not finish it. Run `git status` and "
           "`git diff` first: the working tree may contain its unfinished work. Review it and continue from there "
           "instead of starting over.")


class Limit(Exception):
    """The engineer's usage limit is exhausted until `until`."""

    def __init__(self, message: str, until: datetime) -> None:
        super().__init__(message)
        self.until = until


class Unavailable(Exception):
    """Not installed or not signed in."""


def clean_env() -> dict:
    """Never pass another agent session's variables on; each CLI must use its own sign-in."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith(("CLAUDE", "ANTHROPIC", "CODEX"))}


def reset_time(text: str) -> datetime:
    """When a 'limit reached' message says the limit resets; half an hour from now if it does not say."""
    now = datetime.now()
    m = re.search(r"\|(\d{10})\b", text)                                   # Claude: "...limit reached|1763323800"
    if m:
        return datetime.fromtimestamp(int(m.group(1)))
    m = re.search(r"resets?\s*(?:at\s*)?(\d{1,2})(?::(\d\d))?\s*(am|pm)", text, re.I)
    if m:
        hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
        t = now.replace(hour=hour, minute=int(m.group(2) or 0), second=0, microsecond=0)
        return t if t > now else t + timedelta(days=1)
    m = re.search(r"(?:try again|resets?|available)\s*in\s*([^.\n]{1,60})", text, re.I)
    if m:
        d = sum(int(n) * {"d": 86400, "h": 3600, "m": 60, "s": 1}[u[0].lower()]
                for n, u in re.findall(r"(\d+)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", m.group(1), re.I))
        if d:
            return now + timedelta(seconds=d + 60)
    return now + timedelta(minutes=30)


def cooldown(name: str) -> datetime | None:
    v = store.kv_get(f"eng:cooldown:{name}")
    try:
        t = datetime.fromisoformat(v) if v else None
    except ValueError:
        t = None
    return t if t and t > datetime.now() else None


def set_cooldown(name: str, until: datetime | None) -> None:
    store.kv_set(f"eng:cooldown:{name}", until.isoformat(timespec="seconds") if until else "")


def when(t: datetime) -> str:
    return t.strftime("%H:%M") if t.date() == datetime.now().date() else t.strftime("%a %H:%M")


# ---------------------------------------------------------------- models and plan usage

# Names a person says for Claude models -> what `claude --model` accepts. Bigger models use the plan up faster:
# opus most, then fable and sonnet, haiku least.
CLAUDE_MODELS = {"opus": "opus", "fable": "claude-fable-5-2", "sonnet": "sonnet", "haiku": "haiku"}
DEFAULT_WORDS = {"", "default", "auto", "automatic", "reset", "normal", "app"}


def model(name: str) -> str:
    """The model an engineer runs: chosen by voice (set_engineer_model), else config.yaml, else '' = the CLI's own
    default (Claude Code's settings / the model picked in the Codex app)."""
    return str(store.kv_get(f"eng:model:{name}") or config.get(f"{name}.model") or "").strip()


def codex_default() -> str:
    """The model the Codex CLI runs when ORION names none: the one picked in the Codex app (its config.toml)."""
    path = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    try:
        found = re.search(r'^\s*model\s*=\s*"([^"]+)"', path.read_text(encoding="utf-8"), re.M)
    except OSError:
        return ""
    return found.group(1) if found else ""


def claude_default() -> str:
    """Claude Code's own default when it has one in its settings; otherwise Claude reports it when it starts."""
    try:
        return str(json.loads((Path.home() / ".claude" / "settings.json").read_text(encoding="utf-8")).get("model") or "")
    except (OSError, ValueError):
        return ""


def actual_model(name: str, chosen: str = "") -> str:
    """The model really doing the work: the one chosen, else the provider's own default read from its settings."""
    if chosen:
        return chosen
    if name == "local":
        return str(config.get("engineers.local_model", "gemma4:12b"))
    return codex_default() if name == "codex" else claude_default() if name == "claude" else ""


def pretty(model_id: str, name: str = "") -> str:
    """A model's name as he says it: claude-opus-5-5 -> Opus 5.5, gpt-6.2-sol -> GPT-6.2 Sol, opus -> Opus."""
    m = (model_id or "").strip()
    if not m:
        return "Claude Code's default (named once it starts)" if name == "claude" else "default model"
    claude = re.fullmatch(r"claude-([a-z]+)-(\d+)-(\d+)(?:-\d{8})?", m, re.I)
    if claude:
        return f"{claude[1].title()} {claude[2]}.{claude[3]}"
    gpt = re.fullmatch(r"gpt-([\d.]+)(?:-(.+))?", m, re.I)
    if gpt:
        return f"GPT-{gpt[1]}" + (" " + " ".join(p.title() for p in gpt[2].split("-")) if gpt[2] else "")
    return m.title() if m.isalpha() else m


def shown(task) -> str:
    """The model working on a task, by name (Opus 5.5, GPT-6.2 Sol): what the provider reported, else what it will run."""
    if task is None:
        return ""
    exact = task.model_shown or actual_model(task.engineer, task.model)
    name = pretty(exact, task.engineer)
    return f"{name} ({exact})" if exact and name.lower() != exact.lower() else name


def set_model(name: str, wanted: str) -> str:
    """Remember the model for an engineer; returns what was stored ('' = back to the default)."""
    w = re.sub(r"\s+", " ", str(wanted or "").lower().strip())
    if w in DEFAULT_WORDS:
        value = ""
    elif name == "claude":
        value = next((v for k, v in CLAUDE_MODELS.items() if k in w), "")
        if not value:
            raise RuntimeError(f"I don't know a Claude model called '{wanted}'. Choose opus, fable, sonnet or haiku.")
    else:
        value = w.replace(" ", "-")
    store.kv_set(f"eng:model:{name}", value)
    return value


def _save_usage(name: str, windows: dict, plan: str = "") -> None:
    store.kv_set(f"eng:usage:{name}", json.dumps({"windows": windows, "plan": plan,
                                                  "checked": datetime.now().isoformat(timespec="seconds")}))


def save_claude_usage(info: dict) -> None:
    """Claude Code's rate_limit_event: utilization 0..1 per window, resetsAt as a Unix time."""
    names = {"five_hour": "5-hour", "seven_day": "weekly", "seven_day_opus": "weekly Opus",
             "seven_day_sonnet": "weekly Sonnet"}
    wins = {}
    for k, w in (info.get("unifiedWindows") or {}).items():
        if isinstance(w, dict) and w.get("utilization") is not None:
            wins[names.get(k, k.replace("_", " "))] = {"pct": round(float(w["utilization"]) * 100),
                                                       "resets": int(w.get("resetsAt") or 0)}
    if wins:
        _save_usage("claude", wins)


def codex_usage() -> None:
    """Codex writes its plan usage into each session log (~/.codex/sessions); read the newest. This also counts
    what you use in the Codex app, and costs nothing."""
    base = Path.home() / ".codex" / "sessions"
    files = sorted(base.rglob("rollout-*.jsonl"), key=lambda f: f.stat().st_mtime, reverse=True)[:5] \
        if base.is_dir() else []
    for f in files:
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in reversed(lines):
            if '"rate_limits"' not in line:
                continue
            try:
                rl = (json.loads(line).get("payload") or {}).get("rate_limits") or {}
            except ValueError:
                continue
            wins = {}
            for k in ("primary", "secondary"):
                w = rl.get(k) or {}
                if w.get("used_percent") is not None:
                    mins = int(w.get("window_minutes") or 0)
                    label = "weekly" if mins >= 10000 else f"{mins // 60}-hour" if mins else k
                    wins[label] = {"pct": round(float(w["used_percent"])), "resets": int(w.get("resets_at") or 0)}
            if wins:
                _save_usage("codex", wins, str(rl.get("plan_type") or ""))
                return


def refresh_claude_usage() -> None:
    """Claude only reports its usage during a run, so make the smallest possible one (Haiku, one word)."""
    from .tools import claude_code as cc
    exe = cc.cli_path()
    if not exe:
        return
    scratch = config.DATA / "consult"
    scratch.mkdir(parents=True, exist_ok=True)
    try:
        r = control.run([exe, "-p", "--output-format", "stream-json", "--verbose", "--model", "haiku",
                            "--max-turns", "1"], input="Reply with just: ok", capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=clean_env(), cwd=str(scratch), timeout=90,
                           creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return
    for line in r.stdout.splitlines():
        if '"rate_limit_event"' in line:
            try:
                save_claude_usage(json.loads(line).get("rate_limit_info") or {})
            except ValueError:
                pass


def usage(name: str) -> dict | None:
    v = store.kv_get(f"eng:usage:{name}")
    try:
        return json.loads(v) if v else None
    except ValueError:
        return None


def _resets(ts: int) -> str:
    return f", resets {when(datetime.fromtimestamp(ts))}" if ts else ""


def usage_line(name: str) -> str:
    u = usage(name)
    if not u or not u.get("windows"):
        return "usage not known yet"
    now = datetime.now().timestamp()
    parts = [f"{label} limit {0 if w['resets'] and w['resets'] < now else w['pct']}% used"
             f"{_resets(w['resets']) if not w['resets'] or w['resets'] > now else ''}"
             for label, w in u["windows"].items()]
    checked = datetime.fromisoformat(u["checked"])
    return "; ".join(parts) + (f" ({u['plan']} plan)" if u.get("plan") else "") + f", as of {when(checked)}"


def heads_up() -> str:
    """A one-time warning per limit window once an engineer passes engineers.warn_percent (default 80)."""
    threshold = float(config.get("engineers.warn_percent", 80))
    now = datetime.now().timestamp()
    notes = []
    for name in ("claude", "codex"):
        for label, w in ((usage(name) or {}).get("windows") or {}).items():
            if w["pct"] < threshold or (w["resets"] and w["resets"] < now):
                continue
            key = f"eng:warned:{name}:{label}"
            if store.kv_get(key) == str(w["resets"]):
                continue
            store.kv_set(key, str(w["resets"]))
            notes.append(f"{LABELS[name]} has used {w['pct']}% of its {label} limit{_resets(w['resets'])}")
    return (" Warn the user: " + "; ".join(notes) + ".") if notes else ""


# ---------------------------------------------------------------- Claude Code

def selected_model(ctx, name):
    job = getattr(ctx.task, "job", None)
    if job is not None:
        with job.condition:
            if name not in job.models:
                job.models[name] = job.choice.model or (str(config.get("engineers.local_model", "gemma4:12b"))
                                                        if name == "local" else model(name))
            return job.models[name]
    return getattr(ctx.task, "model", "") or (str(config.get("engineers.local_model", "gemma4:12b"))
                                             if name == "local" else model(name))


def _claude(ctx, task: str, cwd: str, access: str, key: str, fresh: bool) -> tuple[str, list[str]]:
    from .tools import claude_code as cc
    if not cc.cli_path():
        raise Unavailable("Claude Code's command-line tool is not installed")
    mode = {"read": "dontAsk", "edit": str(config.get("claude.permission_mode", "acceptEdits")),
            "full": str(config.get("claude.develop_permission_mode", "auto"))}[access]
    extra = ["--permission-mode", mode] + (["--model", selected_model(ctx, "claude")] if selected_model(ctx, "claude") else [])
    try:
        return cc.run_claude(ctx, task, cwd, f"claude:session:{key}", fresh, extra)
    except RuntimeError as e:
        msg = str(e)
        if SIGNIN.search(msg):
            raise Unavailable("Claude Code is not signed in (run claude_login.bat)") from e
        if LIMIT.search(msg):
            raise Limit(msg, reset_time(msg)) from e
        raise


# ---------------------------------------------------------------- Codex CLI (ChatGPT account, or a local model)

_codex_exe: list[str | None] = []


def codex_path() -> str | None:
    """config codex.exe, else `codex` on PATH, else the copy inside the Codex desktop app."""
    if _codex_exe:
        return _codex_exe[0]
    p = config.get("codex.exe")
    found = p if p and os.path.exists(p) else shutil.which("codex")
    if not found:
        try:
            loc = control.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                  "(Get-AppxPackage -Name OpenAI.Codex).InstallLocation"], capture_output=True,
                                 text=True, timeout=20, creationflags=NO_WINDOW).stdout.strip()
            cand = Path(loc) / "app" / "resources" / "codex.exe" if loc else None
            found = str(cand) if cand and cand.exists() else None
        except Exception:  # noqa: BLE001
            found = None
    _codex_exe.append(found)
    return found


def _codex(ctx, task: str, cwd: str, access: str, key: str, fresh: bool) -> tuple[str, list[str]]:
    exe = codex_path()
    if not exe:
        raise Unavailable("the Codex command-line tool is not installed")
    who = "Codex"
    job = getattr(ctx.task, "job", None) if ctx.task else None
    def observe(text):
        if job:
            job.observe(text)
    # "full" stays inside Codex's sandbox with automatic review. The sandbox must be able to read the Python
    # install the venv points at, or it cannot start Python to run ORION's tests.
    full = config.get("codex.develop_args") or ["--approve-for-me", "--add-dir", sys.base_prefix]
    sandbox = {"read": ["-s", "read-only"], "edit": ["-s", "workspace-write"], "full": [str(a) for a in full]}[access]
    args = [exe, "exec", "--json", "--skip-git-repo-check", "--color", "never", "-C", cwd, *sandbox]
    if selected_model(ctx, "codex"):
        args += ["-m", selected_model(ctx, "codex")]
    if re.search(r"\bhigh[- ]effort\b", task, re.I):
        args += ["-c", 'model_reasoning_effort="high"']
    with control.process([*args, "-"], cwd=cwd, env=clean_env(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                            creationflags=NO_WINDOW, timeout=worker_timeout(ctx)) as proc:
        proc.stdin.write(task)
        proc.stdin.close()
        answer, error, touched, tail = "", "", [], []
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except ValueError:
                tail.append(line[:300])
                continue
            kind, item = ev.get("type", ""), ev.get("item") or {}
            if kind in ("error", "turn.failed"):
                error = str(ev.get("message") or (ev.get("error") or {}).get("message") or ev)[:600]
                observe("Worker error: " + error)
            elif kind == "item.started" and item.get("type") == "command_execution":
                cmd = str(item.get("command") or "")
                ctx.activity(("running tests: " if "selftest" in cmd or "pytest" in cmd else "running command: ") + cmd[-180:])
                ctx.progress(f"{who}: run {cmd[-180:]}")
                codestream.emit(ctx.node_id, "engineer", "tool", "Run " + cmd[-300:])
            elif kind == "item.completed":
                typ = item.get("type")
                if typ == "agent_message" and str(item.get("text") or "").strip():
                    answer = item["text"].strip()
                    observe("Worker report: " + answer)
                    ctx.activity("thinking and explaining")
                    ctx.progress(f"{who}: " + answer.splitlines()[0][:90])
                    codestream.emit(ctx.node_id, "engineer", "say", answer)
                elif typ == "command_execution":
                    output = str(item.get("aggregated_output") or "")
                    observe("Command: " + str(item.get("command", ""))[-400:] +
                            f"\nExit: {item.get('exit_code')}\n" + output[-1000:])
                    if (item.get("exit_code") != 0 and LIMIT.search(output)
                            and re.search(r"approval review|usage limit|insufficient_quota", output, re.I)):
                        error = output[-1600:]
                    ctx.activity("command finished; awaiting the next agent report")
                    ctx.progress(f"{who}: command finished (exit {item.get('exit_code', 'not reported')})")
                    codestream.emit(ctx.node_id, "engineer", "output", output[-1500:], ok=item.get("exit_code") == 0)
                elif typ == "file_change":
                    for ch in item.get("changes") or []:
                        name = Path(str(ch.get("path") or "")).name
                        if name and name not in touched:
                            touched.append(name)
                        ctx.activity(f"file change reported: {name}")
                        ctx.progress(f"{who}: {ch.get('kind', 'edit')} {name}")
                        codestream.emit(ctx.node_id, "engineer", "edit", "", file=str(ch.get("path") or name),
                                        removed="", added="", new=ch.get("kind") == "add")
                elif typ == "error":
                    error = str(item.get("message") or item)[:600]
        proc.wait(timeout=60)
        problem = error or ("" if answer and proc.returncode == 0 else
                            " ".join(tail[-3:]) or f"exited with code {proc.returncode}")
        if problem and (error or proc.returncode or not answer):
            if LIMIT.search(problem):
                raise Limit(problem, reset_time(problem))
            if SIGNIN.search(problem):
                raise Unavailable("Codex is not signed in (open the Codex app and sign in with ChatGPT)")
            raise RuntimeError(f"{who} reported a problem: {problem[:400]}")
        return answer, touched


# ---------------------------------------------------------------- local model (opencode + Ollama)

def opencode_path() -> str | None:
    """The real opencode.exe (the npm .cmd shim would mangle a long multi-line prompt)."""
    shim = shutil.which("opencode")
    if not shim:
        return None
    exe = Path(shim).parent / "node_modules" / "opencode-ai" / "bin" / "opencode.exe"
    return str(exe) if exe.exists() else shim


def _local(ctx, task: str, cwd: str, access: str, key: str, fresh: bool) -> tuple[str, list[str]]:
    from . import localcoding, localworker
    worker = localworker.run if config.get("engineers.local_backend", "opencode") == "native" else _local_worker
    if access == "read":
        return worker(ctx, task, cwd, access, key, fresh)
    route = getattr(getattr(ctx.task, "job", None), "route", None) if ctx.task else None
    planner = None
    if route is not None and route.planner in RUNNERS and not cooldown(route.planner):
        helper = route.planner

        def planner(prompt: str) -> str:
            """Delegation: the stronger engineer only writes the plan (read-only); the local model does the edits."""
            ctx.progress(f"{LABELS[helper]} is writing the plan; the local model will do the edits")
            try:
                return RUNNERS[helper](ctx, prompt, cwd, "read", key + ":plan", True)[0]
            except Limit as e:
                set_cooldown(helper, e.until)
                raise
    return localcoding.run(ctx, task, cwd, access, key, fresh, worker, planner)


def _local_worker(ctx, task: str, cwd: str, access: str, key: str, fresh: bool) -> tuple[str, list[str]]:
    """A local Ollama model as the agent. It may read and (if allowed) edit files but never run commands: ORION
    runs the tests itself and sends back any failures. Needs a model that really calls tools (gemma4 does;
    qwen2.5-coder only prints the call as text)."""
    from . import localcoding
    exe = opencode_path()
    if not exe:
        raise Unavailable("opencode is not installed (npm install -g opencode-ai)")
    model = selected_model(ctx, "local")
    home = config.DATA / "local-engineer"
    home.mkdir(parents=True, exist_ok=True)
    cfg = home / f"opencode-{access}-{uuid.uuid4().hex}.json"
    cfg.write_text(json.dumps({
        "$schema": "https://opencode.ai/config.json",
        "model": f"ollama/{model}", "small_model": f"ollama/{model}",
        "enabled_providers": ["ollama"],
        "agent": {"build": {"temperature": 0.2, "steps": 12,
                             "prompt": "You are ORION's local coding worker. Follow the supplied work unit and project "
                                       "AGENTS.md/CLAUDE.md. Use read/glob/grep/write/edit tools within the selected "
                                       "project. Preserve unrelated work. No shell, subagents or external providers. "
                                       "ORION runs installs and tests after your edits. Return a concise factual handoff "
                                       "when this work unit is complete; do not claim unrun tests or ask to continue."}},
        "compaction": {"auto": False},
        "provider": {"ollama": {"npm": "@ai-sdk/openai-compatible", "name": "Ollama (local)",
                                "options": {"baseURL": str(config.get("llm.host", "http://localhost:11434")).rstrip("/") + "/v1"},
                                "models": {model: {"name": model, "limit": {"context": int(config.get("llm.num_ctx", 16384)),
                                                                          "output": 4096}}}}},
        "permission": {"edit": "deny" if access == "read" else "allow", "bash": "deny", "webfetch": "deny",
                       "task": "deny", "question": "deny"},
    }, indent=2), encoding="utf-8")
    try:
        with control.process([exe, "run", "--format", "json", "--dir", cwd, "-m", f"ollama/{model}", task],
                                cwd=cwd, env={**clean_env(), "OPENCODE_CONFIG": str(cfg)}, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=NO_WINDOW, timeout=localcoding.remaining(float(config.get("engineers.local_timeout_minutes", 20)) * 60)) as proc:
            answer, error, touched, tail = "", "", [], []
            for line in proc.stdout:
                line = line.strip()
                start = line.find("{")
                try:
                    ev = json.loads(line[start:]) if start >= 0 else None
                except ValueError:
                    ev = None
                if not isinstance(ev, dict):
                    if line:
                        tail.append(line[:300])
                    continue
                part = ev.get("part") or {}
                if ev.get("type") == "tool_use":
                    inp = (part.get("state") or {}).get("input") or {}
                    name = Path(str(inp.get("filePath") or inp.get("path") or inp.get("pattern") or "")).name
                    tool_name = str(part.get("tool") or "tool")
                    if (part.get("state") or {}).get("status") == "error":
                        tail.append(str((part.get("state") or {}).get("error") or "Tool failed")[:1500])
                    if (part.get("state") or {}).get("status") == "completed" and tool_name in ("edit", "write", "patch", "multiedit") and name and name not in touched:
                        touched.append(name)
                    ctx.activity(f"{tool_name}: {name} ({(part.get('state') or {}).get('status', 'reported')})")
                    ctx.progress(f"Local model: {tool_name} {name}".strip())
                elif ev.get("type") == "text" and str(part.get("text") or "").strip():
                    answer = part["text"].strip()
                    ctx.progress("Local model: " + answer.splitlines()[0][:90])
                elif ev.get("type") == "error":
                    error = json.dumps(ev.get("error") or ev, default=str)[:500]
            proc.wait(timeout=60)
            if proc.returncode or error or not answer:
                raise RuntimeError(f"The local model reported a problem: {(error or ' '.join(tail[-3:]) or f'no answer / exit {proc.returncode}')[:400]}")
            return answer, touched
    finally:
        cfg.unlink(missing_ok=True)



RUNNERS = {"claude": _claude, "codex": _codex, "local": _local}
DEFAULT_ORDER = {"develop": ["claude", "codex", "local"], "task": ["claude", "codex", "local"], "consult": ["codex", "claude"]}


# ---------------------------------------------------------------- the switchboard

def resolve(name: str) -> str:
    key = re.sub(r"\s+", " ", str(name or "").lower().strip())
    key = ALIASES.get(key, key)
    return selection.validate(key).engineer


def order(kind: str, prefer: str = "auto") -> list[str]:
    names = [n for n in (config.get(f"engineers.{kind}") or DEFAULT_ORDER[kind]) if n in RUNNERS]
    prefer = resolve(prefer)
    return [prefer] if prefer != "auto" else names


def status() -> list[dict]:
    from .tools import claude_code as cc
    out = []
    for name in RUNNERS:
        installed = bool(cc.cli_path() if name == "claude" else codex_path() if name == "codex" else (config.get("engineers.local_backend", "opencode") == "native" or opencode_path()))
        cd = cooldown(name)
        m = str(config.get("engineers.local_model", "gemma4:12b")) if name == "local" else model(name)
        out.append({"name": name, "label": LABELS[name], "installed": installed,
                    "limited_until": when(cd) if cd else None, "ready": installed and not cd,
                    "model": pretty(actual_model(name, m), name), "usage": "no limits" if name == "local" else usage_line(name)})
    return out


def run(ctx, task: str, cwd: str, access: str = "edit", kind: str = "task", prefer: str = "",
        key: str = "default", fresh: bool = False) -> tuple[str, list[str], str]:
    """Use the explicit provider, or in auto mode walk the job's route (router.plan) with handover on failure.

    access: read (answers only) | edit (may change files) | full (may also run commands, for self-development).
    Returns (answer, names of files edited, the engineer's label)."""
    from . import router
    choice = selection.validate(prefer)
    job = getattr(ctx.task, "job", None) if ctx.task else None
    route = getattr(job, "route", None) if choice.engineer == "auto" else None
    skipped, handed_over = [], False
    for name in (list(route.order) if route else order(kind, prefer)):
        ctx.check()
        cd = cooldown(name)
        if cd:
            skipped.append(f"{LABELS[name]} is out of usage until {when(cd)}")
            continue
        if route and name in router.CLOUD and access != "read":
            # The plan may have been used up since the route was made (other jobs, the owner's own sessions).
            fits, note = router.headroom(name, route.size, 0)
            if not fits:
                skipped.append(f"{LABELS[name]}: {note}")
                ctx.progress(f"{LABELS[name]} skipped: {note}")
                continue
        ctx.check()
        if ctx.task:
            ctx.task.engineer = name
            ctx.task.model = selected_model(ctx, name)
            if ctx.task.job:
                from . import jobstore
                jobstore.save(ctx.task)
            ctx.task.model_shown = actual_model(name, ctx.task.model)
            hub.emit("node_identity", id=ctx.node_id, project=ctx.task.project or ctx.task.label, cwd=ctx.task.cwd,
                     engineer=LABELS[name], model=shown(ctx.task))
        ctx.activity(f"working with {LABELS[name]}")
        ctx.progress(f"Engineer: {LABELS[name]}, model {shown(ctx.task) if ctx.task else pretty(actual_model(name), name)}")
        codestream.emit(ctx.node_id, "orion", "brief", task, to=LABELS[name])
        started = datetime.now()
        if job is not None and access != "read":
            starts = job.__dict__.setdefault("usage_start", {})
            starts.setdefault(name, (router.usage_snapshot(name), started))
        try:
            text, touched = RUNNERS[name](ctx, task + (HANDOFF if handed_over and access != "read" else ""),
                                          cwd, access, key, fresh)
            ctx.check()
            if name == "codex":
                codex_usage()
            return text, touched, LABELS[name]
        except Limit as e:
            ctx.check()
            set_cooldown(name, e.until)
            skipped.append(f"{LABELS[name]} hit its usage limit (back at {when(e.until)})")
            if choice.engineer != "auto":
                raise selection.ChoiceRequired(f"{LABELS[name]} hit its limit until {when(e.until)}. "
                                               "Partial work is retained. Say resume coding after usage refreshes; "
                                               "the selected provider/model will be kept.") from e
            ctx.progress(f"{LABELS[name]} hit its usage limit until {when(e.until)}; switching engineer")
            handed_over = True
        except Unavailable as e:
            ctx.check()
            skipped.append(str(e))
            if choice.engineer != "auto":
                raise selection.ChoiceRequired(f"{LABELS[name]} is unavailable: {e}. Which provider should I use instead?") from e
            ctx.progress(f"{LABELS[name]} unavailable: {e}")
        except RuntimeError as e:
            if re.search(r"(?:model.*(?:not found|unavailable|not available|unsupported|not supported|does not exist|invalid)|unknown model)", str(e), re.I):
                raise selection.ChoiceRequired(f"The requested model could not run: {e}. Specify a different model.") from e
            if route is None or access == "read" or isinstance(e, control.ProcessCleanupError):
                raise
            # ORION chose this engineer, so ORION may replace it: record the failure and hand the work over.
            ctx.check()
            router.record(name, route.kind, route.size, False, (datetime.now() - started).total_seconds(),
                          reason=str(e), visual=route.visual)
            if not route.demote(name, str(e)):
                raise
            skipped.append(f"{LABELS[name]} could not finish: {str(e)[:160]}")
            ctx.progress(f"{LABELS[name]} could not finish; handing over to {LABELS[route.order[0]]}")
            job.observe(f"{LABELS[name]} stopped with: {str(e)[:600]}")
            handed_over = True
    raise selection.ChoiceRequired("No selected engineer could take the task. " + "; ".join(skipped) + ".")


def worker_timeout(ctx) -> float:
    """Seconds one cloud worker may run. Inside a coding job it is the job's own remaining time budget (capped by
    engineers.worker_timeout_minutes), not a fixed 20 minutes: on 24 Nov 2026 a fixed limit killed a finished
    redesign during its last test while the job still had 92 minutes. Outside a job (a consultation) 20 minutes."""
    job = getattr(ctx.task, "job", None) if getattr(ctx, "task", None) else None
    budget = getattr(job, "budget", None)
    if budget is None:
        return 1200.0
    cap = float(config.get("engineers.worker_timeout_minutes", 90)) * 60
    return max(60.0, min(cap, float(budget.snapshot()["remaining_seconds"])))


def name_of(label: str) -> str:
    """'Codex (ChatGPT)' -> 'codex'."""
    return next((n for n, text in LABELS.items() if text == label), label)
