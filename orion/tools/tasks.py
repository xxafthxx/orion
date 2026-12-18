"""Live diagnostics: what every running (and recently finished) task is doing right now.

Every tool run is tracked in tools.TASKS by the brain: its stage (set with ctx.stage, e.g. 'writing code',
'running tests', 'finalizing'), how long it has been in that stage, and its latest progress lines. This tool reads
that, so ORION can answer 'how is it going?' with the real stage instead of 'it has started'.
"""
from __future__ import annotations

import time
import re

from . import TASKS, Ctx, Task, tool, cancel_tasks

RECENT = 30 * 60          # finished tasks are still reported for half an hour


def _ago(seconds: float) -> str:
    s = int(max(0, seconds))
    if s < 60:
        return f"{s} seconds"
    m, s = divmod(s, 60)
    if m < 60:
        return f"{m} min {s} s" if s else f"{m} min"
    h, m = divmod(m, 60)
    return f"{h} h {m} min"


def describe(t: Task, now: float, steps: int = 3) -> str:
    what = f"{t.label} [task {t.id}" + (f", {t.engineer}" if t.engineer else "") + "]" + (f" ({t.detail[:80]})" if t.detail else "")
    if t.project:
        from .. import engineers
        what += f" Project: {t.project}; directory: {t.cwd}; model: {engineers.shown(t) or 'not started yet'}."
    if t.finished is not None:
        verdict = "cancelled" if t.status == "cancelled" else "finished successfully" if t.status == "done" else "failed"
        end = t.finished or now
        return f"{what}: {verdict} {_ago(now - end)} ago, after {_ago(end - t.started)}. Result: {t.result[:300]}"
    stage = "cancelling; waiting for cleanup" if t.status == "cancelling" else t.status if t.status in ("pausing", "paused", "redirecting") else t.stage
    if stage == "starting" and t.steps:                     # tools that only report progress lines
        stage = t.steps[-1][1]
    of = ""
    if t.plan and t.stage in t.plan:
        of = f"stage {t.plan.index(t.stage) + 1} of {len(t.plan)}, "
    out = f"{what}: running for {_ago(now - t.started)}. Current stage: {of}{stage} (for {_ago(now - t.stage_since)})."
    if t.activity:
        out += f" Last reported activity: {t.activity}. Latest agent/progress event was {_ago(now - t.last_event)} ago."
    if t.job:
        out += f" Brief revision {t.job.version}; worker attempt {t.job.attempt}."
        if getattr(t.job, "budget", None):
            budget = t.job.budget.snapshot()
            out += f" Active coding budget remaining: {_ago(budget['remaining_seconds'])}."
        if t.job.revisions:
            out += f" Latest correction: {t.job.revisions[-1][:300]}."
    if t.steps:
        when, text = t.steps[-1]
        if text != stage:
            out += f" Latest step, {_ago(now - when)} ago: {text}."
        earlier = [x for _, x in t.steps[-1 - steps:-1]]
        if earlier:
            out += " Before that: " + "; ".join(earlier) + "."
    if t.status == "running" and t.plan and t.stage in t.plan and t.plan.index(t.stage) + 1 < len(t.plan):
        out += " Still to come: " + ", ".join(t.plan[t.plan.index(t.stage) + 1:]) + "."
    return out


@tool("task_status",
      "Live status of background tasks and tools that are running or just finished (self-development, Claude Code, "
      "finding clients, any job you started): the current stage (for example writing code, running tests, "
      "finalizing), how long it has taken, and the latest step. Use for 'how is it going', 'what stage is it at', "
      "'what are you doing right now', 'is the update done yet', 'status of the task'.",
      {"task": {"type": "string", "description": "Optional: which task, e.g. 'self-development', 'claude code'. "
                                                 "Empty = all of them"}},
      label="task status")
def task_status(ctx: Ctx, task: str = "") -> str:
    from .. import jobstore
    saved = jobstore.interrupted()
    saved = [r for r in saved if not task.strip() or task.lower() in
             f"{r['id']} {r['project']} {r['engineer']}".lower()]
    recovery = "\n" + "\n".join(f"Interrupted saved task {r['id']} ({r['project']}, {r['engineer']}); "
                                "not running. Say recover task followed by its ID to inspect and continue "
                                "from existing files in a new transaction." for r in saved[-5:]) if saved else ""
    history = jobstore.recent_saved(task)
    if history:
        recovery += "\n" + "\n".join(f"Saved task {r['id']} ({r['project']}) is {r['status']}, not running. "
                       f"Last result: {r.get('result') or 'No final report saved.'}" +
                       (f" To explicitly retry, say recover task {r['id']}." if r['status'] != 'done' else "")
                       for r in history)
    if saved:
        recovery += "\n" + "\n".join(f"Checkpoint for {r['id']}: {r.get('stage','unknown')}; "
                      f"{r.get('activity','')}. Verification: {r.get('verification') or 'not recorded'}." for r in saved[-5:])
    now = time.time()
    me = ctx.node_id
    tasks = [t for t in list(TASKS.values()) if t.id != me and t.name != "task_status"
             and (t.finished is None or now - (t.finished or now) < RECENT)]
    # quick foreground tools finish within the same sentence; only background jobs are worth reporting when done
    tasks = [t for t in tasks if t.background or t.finished is None]
    if task.strip():
        key = task.lower().replace("-", " ").strip()
        hits = [t for t in tasks if key in f"{t.id} {t.project} {t.engineer} {t.model} {t.label} {t.name} {t.detail}".lower().replace("-", " ").replace("_", " ")]
        tasks = hits
        if not tasks:
            return f"No task matches '{task}' in the live registry. Use a task ID or project name." + recovery
    if not tasks:
        return "No tasks are running right now, and none finished in the last half hour." + recovery
    running = sorted((t for t in tasks if t.finished is None), key=lambda t: t.started)
    done = sorted((t for t in tasks if t.finished is not None), key=lambda t: -(t.finished or 0))
    lines = [describe(t, now) for t in running] + [describe(t, now, 0) for t in done[:3]]
    head = f"{len(running)} task(s) running." if running else "Nothing is running now."
    return head + "\n" + "\n".join(lines) + recovery


SELFTEST = [("task_status", {})]                 # read-only


def stop_target(text: str) -> str | None:
    """Recognise direct stop instructions without asking the model that is being stopped."""
    value = text.lower().strip(" .!?")
    value = re.sub(r"^(?:(?:hey )?orion[, ]+)?(?:please )?(?:(?:can|could|would) you )?", "", value)
    match = re.match(r"^(?:stop|cancel|abort|halt)(?:\s+(.*))?$", value)
    if not match:
        return None
    rest = (match.group(1) or "").strip(" ,.!?")
    rest = re.sub(r"^(?:the |that |this |your )", "", rest)
    task_id = re.fullmatch(r"(?:task )?([0-9a-f]{8})", rest)
    if task_id:
        return task_id[1]
    if not rest or re.match(r"^(?:everything|all(?: tasks| tools| jobs| processes| work)?|current task|task|working)(?:$|[ ,.!])", rest):
        return "all"
    provider = re.match(r"^(claude(?: code)?|cloud code|codex|chatgpt|local(?: coding)? model)(?:$|[ ,.!])", rest)
    if provider:
        return {"claude code": "claude", "cloud code": "claude", "chatgpt": "codex",
                "local model": "local", "local coding model": "local"}.get(provider[1], provider[1])
    if re.match(r"^(?:coding|code|development|self[- ](?:coding|development)|writing code|coding task)(?:$|[ ,.!])", rest):
        return "coding"
    if re.match(r"^(?:talking|speaking|answering|response)(?:$|[ ,.!])", rest):
        return "response"
    aliases = {"finding clients": "client finder", "client search": "client finder", "self test": "self-test"}
    key = aliases.get(rest, rest)
    active = [t for t in list(TASKS.values()) if t.finished is None]
    if any(key == t.label.lower() or key == t.name.replace("_", " ") for t in active):
        return key
    return None


@tool("cancel_task", "Stop a running tool, coding job or self-development task. Cancels Claude, Codex or local "
      "workers; cancelled self-development is rolled back before completion. Never retry a cancelled task. "
      "Use for stop coding, cancel that task, abort the update. Completed external actions are not undone.",
      {"task": {"type": "string", "description": "Task ID, tool name, claude/codex/local, coding, or all"}},
      label="cancel task")
def cancel_task(ctx: Ctx, task: str = "all") -> str:
    return cancel_tasks(task, exclude=ctx.node_id)
