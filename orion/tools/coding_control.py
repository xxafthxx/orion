"""Model-facing controls use the same task identity and worker lifecycle as direct commands."""
from .. import coding, selection, changes
from . import Ctx, tool


@tool("control_coding_task", "Pause, resume or revise an existing coding/self-development job. Use for mid-task "
      "corrections such as make it blue instead, use Codex for that, pause that job, continue the marketing project. "
      "Do not start a second coding job for a correction. Match the existing task ID/project; if ambiguous ask. "
      "Pause stops the worker and keeps partial edits; revise stops it then starts fresh with the complete updated "
      "brief. Explicit provider/model choices are binding, with no fallback.",
      {"action": {"type": "string", "enum": ["pause", "resume", "revise"]},
       "task": {"type": "string", "description": "Task ID or project; omit only when exactly one job exists"},
       "instruction": {"type": "string", "description": "Full correction in the user's own words; retain all constraints"},
       "engineer": {"type": "string", "description": "Only if the user changes it: claude, codex, local or explicit auto"},
       "model": {"type": "string", "description": "Exact requested model; leave empty to keep the existing choice"}},
      ["action"], label="coding control")
def control_coding_task(ctx: Ctx, action: str, task: str = "", instruction: str = "", engineer: str = "", model: str = ""):
    if action not in ("pause", "resume", "revise"):
        return "Choose pause, resume or revise."
    if action == "revise" and not instruction.strip() and not engineer and not model:
        return "What should change in that coding task?"
    try:
        return coding.identify(task).change(action, instruction, engineer, model)
    except selection.ChoiceRequired as e:
        return str(e)


@tool("recent_changes", "Read ORION's shared CHANGES.md and actual Git history/uncommitted file list, including "
      "changes made through Codex or Claude outside ORION. Use for what changed recently or what did Claude change.",
      label="recent changes")
def recent_changes(ctx: Ctx):
    return changes.recent()
