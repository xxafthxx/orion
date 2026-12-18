"""Goals by voice: 'make the YouTube channel and do everything'. The work itself is in orion/goals.py."""
from __future__ import annotations

from .. import goals
from . import TASKS, Ctx, tool


def _running() -> list:
    return [t for t in list(TASKS.values()) if t.name == "pursue_goal" and t.finished is None]


@tool("pursue_goal",
      "Carry out a goal that takes several steps or abilities you may not have yet: plan it with Codex or Claude, "
      "use your tools, have missing tools built, keep notes, and say what only he can do. Use for 'make the YouTube "
      "channel', 'set up the whole thing', 'make it happen', 'do everything we need', 'just start doing it', and to "
      "carry on with a goal ('continue the channel'). Runs in the background.",
      {"goal": {"type": "string", "description": "The goal in his words, or the goal to continue"},
       "action": {"type": "string", "enum": ["start", "continue"], "description": "start (default) or continue"}},
      ["goal"], label="goal", background=True)
def pursue_goal(ctx: Ctx, goal: str, action: str = "start", engineer: str = "") -> dict:
    others = [t for t in _running() if t.id != ctx.node_id]
    if others:
        raise RuntimeError(f"I am already working on a goal (task {others[0].id}): {others[0].stage}. "
                           "Ask how the goal is going, or stop it first.")
    existing = goals.find(goal) if action == "continue" else None
    if action == "continue":
        if not existing:
            raise RuntimeError("I have no goal to continue.")
        return goals.summary(goals.resume(ctx, existing))
    from .. import brain, selection
    b = brain.get()
    if not engineer:
        try:                                     # "use Codex for it": a named engineer is binding (CLAUDE.md)
            choice = selection.explicit(b.last_user or "")
            engineer = choice.engineer if choice and choice.engineer != "auto" else ""
        except selection.ChoiceRequired:
            engineer = ""
    # His words with the conversation around them: "just start doing it" means nothing on its own.
    asked = b._development_brief(b.last_user or goal) + "\nORION's reading of the goal: " + goal
    return goals.summary(goals.start(ctx, asked, engineer))


@tool("goal_status",
      "How a goal ORION is carrying out stands: steps done, what is running, what waits on him, where its files and "
      "notes are. Use for 'how is the channel going', 'where are we with the goal', 'what do you need from me'.",
      {"goal": {"type": "string", "description": "Words from the goal, empty for the latest"}}, [],
      label="goal status")
def goal_status(ctx: Ctx, goal: str = "") -> dict:
    g = goals.find(goal)
    if not g:
        return {"goals": "none yet"}
    out = goals.summary(g)
    running = _running()
    if running:
        out["running_now"] = f"task {running[0].id}: {running[0].stage}; latest: " + \
            (running[0].steps[-1][1] if running[0].steps else "")
    return out


SELFTEST = [("goal_status", {})]
