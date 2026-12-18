"""ORION's look in the HUD: its holographic body (the humanoid) or the plain plexus core (ui/js/core3d.js), the gestures
the body performs on request, and mirror mode.

The clips are the owner's own choice from Mixamo (assets-src/third-party/mixamo, baked to ui/assets/clips). When the
body plays which of them by itself is decided in the HUD (ui/js/director.js); the tool here is for asking by name."""
from __future__ import annotations

from .. import config
from ..hub import hub
from . import Ctx, tool

SAID = {"humanoid": "My body is forming out of the core.", "core": "Back to the core: my body went into the sphere.",
        "toggle": "Switched between my body and the core."}


@tool("hud_form",
      "Switch how ORION appears in the HUD: its holographic body (humanoid) or the plain glowing core sphere. "
      "Use for 'show your body', 'take your human form', 'become the humanoid', 'switch to the core', "
      "'go back to the sphere', 'hide your body', 'switch your form'. humanoid = the body, core = the sphere, "
      "toggle = the other one. Not for the side panels (hud_layout) or the mind map (mind_map).",
      {"action": {"type": "string", "enum": list(SAID), "description": "Default toggle."}}, [], label="form")
def hud_form(ctx: Ctx, action: str = "toggle") -> str:
    action = (action or "toggle").strip().lower()
    if action not in SAID:
        raise RuntimeError("Choose humanoid, core or toggle.")
    if not hub.clients and not config.TEST:
        raise RuntimeError("The HUD window is not open, so there is no body or core to show.")
    ctx.progress(f"Form: {action}")
    hub.emit("form", action=action)
    return SAID[action]


# The word the model uses -> (the HUD's cue, the clip that must exist, what it is, what to say).
GESTURES = {
    "salute": ("salute", "salute", "a salute", "Saluting."),
    "stretch": ("stretch", "arm-stretching", "stretching the arms", "Stretching."),
    "shake_head": ("no", "thoughtful-head-shake", "a slow shake of the head, a no", "Shaking my head."),
    "dismiss": ("dismiss", "dismissing-gesture", "waving something away with one hand", "Waving it away."),
    "defeat": ("defeat", "defeat", "hands to the head, as when something has gone wrong", "That one hurt."),
    "tablet": ("texting-while-standing", "texting-while-standing", "taking out the tablet and typing on it", "Checking my tablet."),
}
CLIPS = config.ROOT / "ui" / "assets" / "clips"


@tool("hud_gesture",
      "Make ORION's holographic body perform one gesture, once: salute; stretch (stretch its arms); shake_head (a slow "
      "no); dismiss (wave something away); defeat (hands to its head); tablet (take out its tablet and type). Use for "
      "'salute', 'stretch', 'shake your head', 'wave it off', 'check your tablet', 'do a gesture', and for 'what "
      "gestures can you do', 'what animations do you have' (gesture = list). Not for copying his movements (hud_mirror) "
      "or switching between the body and the core (hud_form).",
      {"gesture": {"type": "string", "enum": ["list", *GESTURES], "description": "Which gesture. Default list."}}, [],
      label="gesture")
def hud_gesture(ctx: Ctx, gesture: str = "list") -> str:
    gesture = (gesture or "list").strip().lower().replace(" ", "_")
    if gesture == "list":
        return ("On request: " + "; ".join(f"{n} ({v[2]})" for n, v in GESTURES.items()) + ". By myself I take out my tablet "
                "while I work, shake my head with a no, salute when I take an order, put my hands to my head when a task "
                "fails, wave away what is cancelled, and stretch my arms now and then.")
    if gesture not in GESTURES:
        raise RuntimeError("I do not have that gesture. I can do: " + ", ".join(GESTURES) + ".")
    cue, clip, what, said = GESTURES[gesture]
    if not (CLIPS / f"{clip}.json").exists():
        raise RuntimeError(f"The animation for that ({clip}) is not installed.")
    if not hub.clients and not config.TEST:
        raise RuntimeError("The HUD window is not open, so nobody would see the gesture.")
    ctx.progress(f"Gesture: {gesture}")
    hub.emit("gesture", gesture=cue, name=gesture)
    return f"{said} (Sent to the HUD: {what}. It shows while my body is formed, not in core form or mirror mode.)"


MIRROR = {"on": "Mirror mode is starting: the HUD is switching the camera on and my body will copy your movements. "
                "The camera picture stays in the HUD window on this PC; nothing is recorded or sent anywhere.",
          "off": "Mirror mode is off and the camera is switched off.",
          "toggle": "Switched mirror mode."}


@tool("hud_mirror",
      "Mirror mode: ORION watches the owner through the PC's camera and its holographic body copies his movements "
      "(head, arms, hands and fingers). Use for 'mirror me', 'copy my movements', 'imitate me', 'do what I do', 'track "
      "my movements', 'look at me through the camera', 'turn the camera on', and for 'stop mirroring', 'stop copying "
      "me', 'turn the camera off' (action = off). The camera picture never leaves the HUD window.",
      {"action": {"type": "string", "enum": list(MIRROR), "description": "on, off or toggle. Default on."}}, [],
      label="mirror")
def hud_mirror(ctx: Ctx, action: str = "on") -> str:
    action = (action or "on").strip().lower()
    if action not in MIRROR:
        raise RuntimeError("Choose on, off or toggle.")
    if not hub.clients and not config.TEST:
        raise RuntimeError("The HUD window is not open, so there is no camera view and no body to mirror with.")
    ctx.progress(f"Mirror: {action}")
    hub.emit("mirror", action=action)
    return MIRROR[action]


SELFTEST = [("hud_gesture", {"gesture": "list"})]
