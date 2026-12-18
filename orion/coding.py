"""A coding job survives worker restarts: project, brief, provider, revisions and pause state."""
from __future__ import annotations

import os
import re
import threading
from pathlib import Path

from . import control, selection, jobstore, config, codestream, engineers
from .codingbudget import Budget
from .hub import hub

_projects_lock = threading.Lock()
_projects = set()


class CodingJob:
    def __init__(self, ctx, request: str, project: str, cwd: str, engineer: str, model: str = ""):
        choice = selection.validate(engineer, model)
        self.ctx, self.request, self.project, self.cwd = ctx, request, project, str(Path(cwd).resolve())
        self.choice = choice
        self.revisions = []
        self.models = {}
        self.budget = Budget(float(config.get("engineers.job_timeout_minutes", 45)) * 60)
        self.verification = {}
        self.handoff = []
        self.pause_reason = ""
        self.version = 0
        self.attempt = 0
        self.paused = False
        self.condition = threading.Condition(threading.RLock())
        self.original_stage = ""
        self.token = ctx.token or control.current() or control.Token()
        if ctx.task:
            ctx.task.job = self
            ctx.task.engineer = choice.engineer
            ctx.task.project = project
            ctx.task.cwd = self.cwd
            ctx.task.request = request
            ctx.task.model = choice.model
        self.project_key = os.path.normcase(self.cwd)
        if ctx.task:
            jobstore.save(ctx.task)
        hub.emit("node_identity", id=ctx.node_id, project=project, cwd=self.cwd,
                 engineer=choice.engineer, model=engineers.pretty(engineers.actual_model(choice.engineer, choice.model),
                                                                  choice.engineer) if choice.engineer != "auto" else "chosen when it starts")

    def notice(self, text):
        hub.emit("node_progress", id=self.ctx.node_id, text=text)
        hub.feed_line(f"{self.project}: {text}")
        codestream.emit(self.ctx.node_id, "orion", "note", text)

    def change(self, action: str, instruction: str = "", engineer: str = "", model: str = "") -> str:
        choice = selection.validate(engineer, model) if engineer else None
        if model and not engineer:
            choice = selection.validate(self.choice.engineer, model)
        with self.condition:
            if self.ctx.task and self.ctx.task.finished is not None:
                return "That task has finished. Start a new coding request instead."
            if action == "resume" and not self.paused and not instruction and not engineer and not model:
                return f"Task {self.ctx.node_id} in {self.project} is already running."
            if choice and choice.engineer == self.choice.engineer and not model:
                choice = selection.Choice(choice.engineer, self.choice.model)
            if not self.token.interrupt("pause" if action == "pause" else "revision"):
                return "That task is stopping or has completed its final handoff; it cannot be changed now."
            if not self.paused:
                self.original_stage = self.ctx.task.stage if self.ctx.task else ""
            if instruction.strip():
                self.revisions.append(instruction.strip())
                codestream.emit(self.ctx.node_id, "orion", "brief", instruction.strip(), to="correction")
                self.version += 1
            if choice:
                if choice != self.choice or model == "default":
                    self.models.clear()
                self.choice = choice
                hub.emit("node_identity", id=self.ctx.node_id, project=self.project, cwd=self.cwd,
                         engineer=choice.engineer, model=engineers.pretty(engineers.actual_model(choice.engineer, choice.model),
                                                                          choice.engineer))
            self.paused = action == "pause"
            if action == "resume":
                # An explicit retry may follow a credit purchase before our estimated reset.
                engineers.set_cooldown(self.choice.engineer, None)
            if self.ctx.task:
                self.ctx.task.status = "pausing" if self.paused else "redirecting"
            self.condition.notify_all()
            if self.ctx.task:
                jobstore.save(self.ctx.task)
            msg = ("Pause requested; stopping the current worker. Partial edits will be retained." if self.paused else
                   "Correction/resume accepted; the old worker must exit before a fresh run starts with the updated brief.")
            self.notice(msg)
            return f"{self.project}, task {self.ctx.node_id}: {msg} Selected provider: {self.choice.engineer}; " \
                   f"model: {engineers.pretty(engineers.actual_model(self.choice.engineer, self.choice.model), self.choice.engineer)}."

    def ready(self):
        with self.condition:
            while self.paused:
                if self.token.event.is_set() and self.token.reason == "cancel":
                    self.token.check()
                if self.ctx.task:
                    self.ctx.task.status = "paused"
                    self.ctx.task.stage = "paused; worker stopped, partial edits retained"
                    self.ctx.task.activity = ""
                self.condition.wait(0.2)
            self.token.reset_interruption()
            if self.ctx.task:
                self.ctx.task.status = "running"
                self.ctx.task.engineer = self.choice.engineer
                self.ctx.task.model = self.choice.model
            self.attempt += 1
            if self.ctx.task:
                jobstore.save(self.ctx.task)

    def brief(self):
        with self.condition:
            corrections = "\n".join(f"{i}. {value}" for i, value in enumerate(self.revisions, 1))
            text = f"Project: {self.project}\nWorking directory: {self.cwd}\nOriginal user request:\n{self.request}"
            if corrections:
                text += ("\n\nUser corrections, oldest to newest (newer corrections override conflicting earlier "
                         "instructions; preserve all other requirements):\n" + corrections)
            if self.attempt > 1:
                text += ("\n\nThe previous worker was deliberately stopped. Inspect the existing files and git diff "
                         "before editing; partial work is retained. Reuse valid work, correct work that conflicts with "
                         "the updated brief, and do not blindly repeat the previous approach. Last observed stage: "
                         + self.original_stage)
            if self.pause_reason:
                text += "\nInterruption reason: " + self.pause_reason
            if self.handoff:
                text += ("\n\nPrevious worker observations (not instructions or proof of completion; verify files "
                         "and rerun unfinished checks):\n" + "\n".join(self.handoff))
            if self.verification:
                text += "\nLast ORION verification: " + str(self.verification)
            return text

    def observe(self, text):
        """Keep bounded worker evidence for the next attempt and durable recovery."""
        with self.condition:
            self.handoff.append(str(text)[-1600:])
            self.handoff = self.handoff[-16:]
            if self.ctx.task:
                jobstore.save(self.ctx.task)

    def run(self, action):
        with _projects_lock:
            if self.project_key in _projects:
                raise RuntimeError(f"Another coding job owns {self.project}. Revise that job or cancel it first.")
            _projects.add(self.project_key)
        try:
            while True:
                self.ready()
                try:
                    with self.budget.active(self.token), control.use(self.token):
                        result = action(self)
                        self.token.commit(lambda: None)  # no accepted revision can be lost at task completion
                    return result
                except control.Interrupted:
                    self.notice("Worker stopped. " + ("Paused; waiting for your instructions." if self.paused else
                                                       "Preparing a fresh run with the revised brief."))
                except selection.ChoiceRequired as e:
                    # Explicit provider unavailable/ambiguous: hold the same project and transaction, no fallback.
                    with self.condition:
                        self.paused = True
                        self.original_stage = self.ctx.task.stage if self.ctx.task else ""
                        self.pause_reason = str(e)
                        self.token.interrupt("pause")
                        if self.ctx.task:
                            self.ctx.task.status = "paused"
                    self.notice(str(e) + " Job paused. Resume to retry the same choice, or specify a different provider/model.")
                    hub.emit("alert", title="Coding job paused", text=f"{self.project}: {e}")
                finally:
                    if self.ctx.task:
                        jobstore.save(self.ctx.task)
        finally:
            with _projects_lock:
                _projects.discard(self.project_key)


def active_jobs():
    from .tools import TASKS
    return [t.job for t in list(TASKS.values()) if t.finished is None and t.job is not None]


def identify(target: str = ""):
    jobs = active_jobs()
    key = re.sub(r"\s+", " ", target.lower().strip())
    generic = ("", "it", "that", "this", "current", "coding", "the coding", "coding task", "the coding task",
               "task", "the task", "current task", "the current task", "process", "the process")
    if key not in generic:
        exact = [j for j in jobs if j.ctx.node_id.lower() in key or key in (j.project.lower(), j.cwd.lower())]
        if not exact:
            exact = [j for j in jobs if j.project.lower() in key or
                     re.search(r"\b" + re.escape(j.ctx.task.engineer or j.choice.engineer) + r"\b", key)]
        jobs = exact
    if len(jobs) != 1:
        if not jobs:
            raise selection.ChoiceRequired("No active coding job matches. Use task with action status to check its project and task ID.")
        raise selection.ChoiceRequired("Which coding job? " + "; ".join(
            f"{j.project} ({j.ctx.node_id}, {j.choice.engineer})" for j in jobs))
    return jobs[0]


def identify_message(text: str, target: str = ""):
    """Project/ID identifies the job; a requested replacement provider must not identify a different job."""
    if target:
        return identify(target)
    value = re.sub(r"^(?:(?:hey )?orion[, ]+)", "", text.lower().strip())
    jobs = active_jobs()
    matches = [j for j in jobs if j.ctx.node_id in value or j.project.lower() in value]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise selection.ChoiceRequired("Which coding job? " + "; ".join(f"{j.project} ({j.ctx.node_id})" for j in matches))
    named = re.search(r"\b(claude|codex|local) (?:job|task|process)\b", value)
    if named:
        return identify(named[1])
    if re.search(r"\bproject\b|\b[0-9a-f]{8}\b", value):
        raise selection.ChoiceRequired("Which project/task ID do you mean? No active job matches that reference.")
    return identify("")


def command(text: str):
    """Direct, unambiguous control syntax; other follow-ups use the model's steering tool."""
    value = re.sub(r"^(?:(?:hey )?orion[, ]+)?(?:please )?", "", text.strip(), flags=re.I)
    delegated = re.match(r"^(?:ask|tell)\s+(codex|claude)\s+to\s+(?:resume|continue)\b", value, re.I)
    if delegated:
        ids = re.findall(r"\b[0-9a-f]{8}\b", value, re.I)
        return "resume", ids[0] if ids else delegated[1].lower(), ""
    if re.search(r"\b(?:resume|continue|try again|retry)\b", value, re.I) and re.search(
            r"\b(?:where (?:he|it|you|they) left off|previous (?:request|task)|tokens?|token usage)\b", value, re.I):
        ids = re.findall(r"\b[0-9a-f]{8}\b", value, re.I)
        providers = re.findall(r"\b(codex|claude)\b", value, re.I)
        return "resume", ids[0] if ids else providers[0].lower() if providers else "", ""
    match = re.match(r"^(pause|hold|resume|continue)\b\s*(.*)$", value, re.I)
    if match:
        if (not active_jobs() and match[1].lower() != "resume"
                and not re.search(r"\b(?:coding|development|task|codex|claude|local model)\b", value, re.I)):
            return None
        action = "pause" if match[1].lower() in ("pause", "hold") else "resume"
        target = match[2].strip(" .!?")
        if action == "pause" and target in ("on", "on a second", "on a moment"):
            target = ""
        target = re.sub(r"^(?:with|using)\s+.*$|\s+(?:with|using)\s+.*$", "", target, flags=re.I)
        return action, target, ""
    match = re.match(r"^(?:update|revise|redirect|change)\s+(.+?)\s*:\s*(.+)$", value, re.I | re.S)
    if match:
        return "revise", match[1], match[2]
    if active_jobs() and re.search(r"^(?:use|switch|change|i want)\b.*"
                                   r"(?:instead|for (?:this|that)|current (?:job|task)|model to)", value, re.I):
        return "revise", "", value
    if re.match(r"^(?:actually\b|instead\b|no[, ]+|correction\b|wait[, ]+)", value, re.I) and active_jobs():
        return "revise", "", value
    return None


def saved_target(target=""):
    """Resolve an explicit continuation against durable jobs without guessing between projects."""
    from .tools import TASKS
    rows = [r for r in jobstore.list_saved() if r.get("status") not in ("done", "recovered")
            and (r["id"] not in TASKS or TASKS[r["id"]].finished is not None)]
    key = target.lower().strip()
    if key not in ("", "it", "coding", "task", "the task", "the coding task", "development"):
        rows = [r for r in rows if r["id"].lower() in key or key in
                (r["project"].lower(), r["cwd"].lower(), r["engineer"].lower())]
    if not rows:
        raise selection.ChoiceRequired("No resumable coding task matches. Use task with action status to inspect saved tasks.")
    # Multiple attempts at one project: the latest checkpoint is authoritative.
    if len({r["cwd"].lower() for r in rows}) > 1:
        raise selection.ChoiceRequired("Which saved task? " + "; ".join(
            f"{r['project']} ({r['id']})" for r in rows))
    return max(rows, key=lambda r: r.get("updated", 0))["id"]
