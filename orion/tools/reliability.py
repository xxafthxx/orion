"""Read-only diagnostics for measured reliability and local inference configuration."""
from .. import reliability
from . import Ctx, tool


@tool("reliability_status", "Report measured tool failures, blocked false action claims, response latency and "
      "local model settings and recurring tool failures. Use for 'check your reliability', 'show your performance baseline', 'why did a task fail'.",
      {"focus": {"type": "string", "enum": ["overview", "failures"],
                 "description": "Use failures for recurring mistakes; overview includes model settings."}},
      [], label="reliability")
def reliability_status(ctx: Ctx, focus: str = "overview") -> dict:
    return reliability.summary() if focus == "failures" else reliability.baseline()


SELFTEST = [("reliability_status", {})]
