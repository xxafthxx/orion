"""What went wrong lately, and how ORION chooses who codes: read-only reports the model can speak."""
from __future__ import annotations

from .. import incidents, router
from . import Ctx, tool


@tool("what_went_wrong",
      "List ORION's recent recorded problems: failed turns, failed tools, answers it had to throw away, failed coding "
      "jobs, each with its error and a self-test result. Use for 'what went wrong', 'why did that fail', 'what "
      "happened just now', 'show me the errors', 'any problems lately'. To repair one, the user says 'fix that "
      "error' or 'fix incident <id>'.",
      {"count": {"type": "integer", "description": "How many, newest first, default 3"}}, [], label="incidents")
def what_went_wrong(ctx: Ctx, count: int = 3) -> str | list:
    rows = incidents.recent(count or 3)
    if not rows:
        return "Nothing has gone wrong that I recorded."
    return [{"id": r["id"], "when": r["when"].replace("T", " "), "what": r["summary"],
             "self_test": r.get("selftest", "not run for this one"),
             "status": "fixed" if r.get("fixed") else "open: say 'fix incident " + r["id"] + "' to repair it",
             "error": r.get("detail", "")[-500:]} for r in rows]


@tool("coding_choice",
      "Explain which engineer ORION would give a coding job to and why, without starting anything: job size, each "
      "engineer's success record, usage left on Claude Code and Codex, and the hand-over order. Use for 'who would "
      "you use for this', 'which model would you pick', 'how do you choose the coder', 'how much usage is left for "
      "coding'.",
      {"request": {"type": "string", "description": "The coding job being considered; empty for a general answer"},
       "priority": {"type": "string", "description": "high, normal or low; default normal"}}, [], label="coding choice")
def coding_choice(ctx: Ctx, request: str = "", priority: str = "") -> dict:
    from .. import config, engineers
    ctx.progress("Weighing the engineers")
    router.refresh_usage()
    route = router.plan("develop", request or "a medium change to ORION", config.ROOT, priority)
    rows = router.history()
    return {"decision": route.detail(), "job_size": route.size, "priority": route.priority,
            "engineers": [{"name": engineers.LABELS[n], "usage": "no limit" if n == "local" else engineers.usage_line(n),
                           "expected_cost_of_this_job": "none" if n == "local" else
                           f"about {router.cost(n, route.size, '5-hour', rows):.0f}% of the 5-hour limit",
                           "chance_to_finish": f"{router.ability(n, route.size, route.visual, rows):.0%}",
                           "past_jobs": sum(1 for r in rows if r.get("engineer") == n)}
                          for n in ("local", "codex", "claude")]}


SELFTEST = [("what_went_wrong", {"count": 2})]
