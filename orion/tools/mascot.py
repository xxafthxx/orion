"""The HUD mascot: Aria, a white plexus poodle that wanders the floor of the core view (ui/js/poodle.js)."""
from __future__ import annotations

from ..hub import hub
from . import Ctx, tool

SAID = {"sit": "Aria is sitting and looking at you.", "lie": "Aria is lying down.",
        "walk": "Aria is walking around again.", "play": "Aria did a play bow and is running around.",
        "hop": "Aria hopped.", "hide": "Aria is hidden; say 'show the poodle' to bring her back.",
        "show": "Aria is back on screen.",
        "hope": "Aria is sitting with her front paws raised, looking upward with a warm glow and a hopeful tail wag."}


@tool("poodle",
      "Control ARIA (Poodle Warrior), the white poodle mascot in the HUD: sit, lie (lie down), walk, "
      "play (play bow and run around), hop (jump), hope (sit with raised paws, look upward and glow warmly), "
      "hide, show. Use for 'ARIA, sit', 'Aria, lie down', 'let the dog walk', 'Aria, play', 'poodle, jump', "
      "'ARIA, hope', 'hide the poodle', 'bring the dog back'. Hope is a mascot action, distinct from hop.",
      {"action": {"type": "string", "enum": list(SAID)}}, ["action"], label="poodle")
def poodle(ctx: Ctx, action: str) -> str:
    if action not in SAID:
        raise RuntimeError(f"The poodle knows: {', '.join(SAID)}.")
    if not hub.clients:
        raise RuntimeError("The HUD window is not open, so the poodle cannot be seen right now.")
    ctx.progress(f"Poodle: {action}")
    hub.emit("poodle", action=action)
    return SAID[action]
