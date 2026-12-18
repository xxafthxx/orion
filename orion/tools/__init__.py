"""Tool registry. A tool is a Python function the LLM can call; each call shows up in the HUD as a
satellite core linked to the main core."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from ..hub import hub
from .. import control


@dataclass
class Tool:
    name: str
    description: str
    fn: Callable
    params: dict = field(default_factory=dict)
    required: list = field(default_factory=list)
    label: str = ""                 # short name shown on the satellite core
    background: bool = False        # long job: returns at once, announces when finished
    hidden: bool = False            # callable by name (goals, old plans, tests) but not offered to the model
    route: Callable | None = None   # a combined tool: route(args) -> (tool name, args) of the tool that does it
    absorbs: tuple = ()             # the tools a combined tool stands in for; they are hidden from the model

    def schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": {"type": "object", "properties": self.params, "required": self.required}}}


TOOLS: dict[str, Tool] = {}


def tool(name: str, description: str, params: dict | None = None, required: list | None = None,
         label: str = "", background: bool = False, hidden: bool = False):
    def deco(fn):
        TOOLS[name] = Tool(name, description, fn, params or {}, required or [], label or name.replace("_", " "),
                           background, hidden)
        return fn
    return deco


def combined(name: str, description: str, params: dict, required: list, routes: dict, label: str = ""):
    """One tool the model sees in place of several (12 Dec 2026: 98 tools were too many for a 12B model to choose
    from). `routes` maps each value of the `action` parameter to (tool name, function args -> that tool's args).
    The call is resolved to the original tool before anything else, so its own checks, confirmations, background
    running and goal rules apply exactly as before."""
    def route(args: dict) -> tuple[str, dict]:
        action = str(args.get("action") or params["action"].get("default", "")).strip().lower()
        if action not in routes:
            raise ValueError(f"action must be one of {sorted(routes)}")
        target, mapper = routes[action]
        given = {k: v for k, v in args.items() if k != "action" and v not in ("", None)}
        return target, {k: v for k, v in mapper(given).items() if v not in ("", None)}

    def fn(ctx, **args):
        target, mapped = route(args)
        return TOOLS[target].fn(ctx, **mapped)

    TOOLS[name] = Tool(name, description, fn, params, required, label or name.replace("_", " "),
                       route=route, absorbs=tuple(sorted({t for t, _ in routes.values()})))


def resolve(name: str, args: dict) -> tuple[str, dict]:
    """A combined tool's call as the call of the tool that really does it; any other call unchanged."""
    t = TOOLS.get(name)
    if t is None or t.route is None:
        return name, args
    return t.route(dict(args or {}))


def visible() -> list[Tool]:
    """The tools offered to the model: combined tools and every tool none of them stands in for."""
    absorbed = {a for t in TOOLS.values() for a in t.absorbs}
    return [t for t in TOOLS.values() if not t.hidden and t.name not in absorbed]


@dataclass
class Task:
    """One tool run as the user would ask about it: what it is, which stage it is in, and its latest steps."""
    id: str
    name: str
    label: str
    detail: str
    background: bool
    started: float = field(default_factory=time.time)
    stage: str = "starting"
    stage_since: float = field(default_factory=time.time)
    activity: str = ""                             # finer, changing detail inside the stage ('editing mouse.py')
    activity_since: float = field(default_factory=time.time)
    plan: list = field(default_factory=list)       # the stages a tool announced up front, for "stage 2 of 4"
    steps: list = field(default_factory=list)      # [(time, text)], newest last
    status: str = "running"                        # running | cancelling | cancelled | done | failed
    finished: float | None = None
    result: str = ""
    token: control.Token = field(default_factory=control.Token)
    engineer: str = ""
    model: str = ""                                # the model asked for ("" = the provider's default)
    model_shown: str = ""                          # the model really working, as the provider reported it
    project: str = ""
    cwd: str = ""
    request: str = ""
    job: object = None
    last_event: float = field(default_factory=time.time)


TASKS: dict[str, Task] = {}
_tasks_lock = threading.Lock()


def task_begin(node_id: str, t: Tool, detail: str) -> Task:
    task = Task(node_id, t.name, t.label, detail, t.background)
    with _tasks_lock:
        TASKS[node_id] = task
        done = sorted((x for x in TASKS.values() if x.finished is not None), key=lambda x: x.finished or 0)
        for old in done[:-15]:                     # keep the last 15 finished tasks for "how did it go?"
            TASKS.pop(old.id, None)
    return task


def task_end(node_id: str, ok: bool, result: str, cancelled: bool = False) -> None:
    task = TASKS.get(node_id)
    if task:
        task.status, task.finished, task.result = ("cancelled" if cancelled else "done" if ok else "failed"), time.time(), result[:600]
        task.stage, task.stage_since = task.status, time.time()
        if task.job:
            from .. import jobstore
            jobstore.save(task)


def cancel_tasks(target: str = "all", exclude: str = "") -> str:
    """Exact task IDs, provider names, or an unambiguous tool/name. Never cancel an unrelated task."""
    key = target.lower().strip().replace("_", " ")
    aliases = {"chatgpt": "codex", "claude code": "claude", "cloud code": "claude", "local model": "local"}
    key = aliases.get(key, key)
    coding = {"develop_orion", "ask_claude_code", "consult_expert", "run_self_test"}
    with _tasks_lock:
        active = [t for t in TASKS.values() if t.finished is None and t.id != exclude and t.name != "cancel_task"]
        if key in ("all", "everything", "current", ""):
            matches = active
        elif key in ("coding", "code", "development"):
            matches = [t for t in active if t.name in coding]
        elif key in ("claude", "codex", "local"):
            matches = [t for t in active if t.engineer == key]
        else:
            matches = [t for t in active if key == t.id or key in (t.name.replace("_", " "), t.label.lower())]
            if not matches:
                matches = [t for t in active if key in f"{t.label} {t.detail}".lower()]
            if len(matches) > 1:
                return "More than one task matches. Use a task ID: " + ", ".join(f"{t.id} ({t.label})" for t in matches)
        matches = [task for task in matches if task.token.cancel()]
        for task in matches:
            task.status = "cancelling"
            hub.emit("node_progress", id=task.id, text="Stopping; waiting for cleanup and any rollback…")
    if not matches:
        return f"No active task matches '{target}'."
    return "Cancellation requested for " + ", ".join(f"{t.label} ({t.id})" for t in matches) + ". Cleanup is still running."


class Ctx:
    """Handed to every tool so it can report progress to its satellite core and to task_status."""

    def __init__(self, node_id: str) -> None:
        self.node_id = node_id

    @property
    def token(self):
        return self.task.token if self.task else control.current()

    def check(self):
        control.check()

    @property
    def task(self) -> Task | None:
        return TASKS.get(self.node_id)

    def progress(self, text: str) -> None:
        """A detail line: shown on the satellite and kept as the task's latest step."""
        self.check()
        hub.emit("node_progress", id=self.node_id, text=text)
        hub.feed_line(text)
        t = self.task
        if t:
            from .. import codestream
            codestream.mirror(self.node_id, t.name, text)      # coding tasks: also a line in the Coding link window
            t.last_event = time.time()
            t.steps.append((time.time(), text))
            del t.steps[:-40]
            if t.job:
                from .. import jobstore
                jobstore.save(t, force=False)

    def plan(self, *stages: str) -> None:
        """Announce the stages this job goes through, so status can say 'stage 2 of 4'."""
        self.check()
        if self.task:
            self.task.plan = list(stages)
            if self.task.job:
                from .. import jobstore
                jobstore.save(self.task)

    def stage(self, name: str, detail: str = "") -> None:
        """Enter a named stage ('writing code', 'running tests'). Repeating the current stage only adds the detail."""
        self.check()
        t = self.task
        changed = t is None or t.stage != name
        if t and changed:
            t.stage, t.stage_since, t.activity = name, time.time(), ""
        if detail or changed:
            self.progress(detail or name[:1].upper() + name[1:])
        if t and t.job and changed:
            from .. import jobstore
            jobstore.save(t)

    def activity(self, name: str) -> None:
        """What the job is doing inside its stage right now (e.g. Claude Code 'reading code'); no HUD line."""
        self.check()
        t = self.task
        if t:
            t.last_event = time.time()
        if t and t.activity != name:
            t.activity, t.activity_since = name, time.time()
            if t.job:
                from .. import jobstore
                jobstore.save(t, force=False)


def schemas() -> list[dict]:
    return [t.schema() for t in visible()]


def load_all() -> None:
    """Import every module in this package, so a new tools file is picked up without being listed anywhere."""
    import importlib
    import pkgutil
    for mod in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        importlib.import_module(f"{__name__}.{mod.name}")
