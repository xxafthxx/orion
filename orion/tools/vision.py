"""Eyes: ORION can look at the monitors and say what is actually on them.

A screenshot of each monitor goes to the local vision model (the same Ollama model that runs ORION), together
with the real window list, so the answer is grounded in what is on screen rather than in what ORION assumes.
Nothing leaves the PC. The last captures are kept in data/screens/ for checking by hand.
"""
from __future__ import annotations

import io

from .. import config, llm
from ..config import DATA
from . import Ctx, tool, windows

MAX_WIDTH = 1344


def capture(monitor: dict, max_width: int = MAX_WIDTH) -> bytes:
    """JPEG of one monitor as the user sees it (work area)."""
    from PIL import ImageGrab
    img = ImageGrab.grab(bbox=tuple(monitor["work"]), all_screens=True).convert("RGB")
    if img.width > max_width:
        img = img.resize((max_width, round(img.height * max_width / img.width)))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=82)
    try:
        (DATA / "screens").mkdir(exist_ok=True)
        (DATA / "screens" / f"monitor{monitor['index']}.jpg").write_bytes(buf.getvalue())
    except OSError:
        pass
    return buf.getvalue()


def window_report() -> str:
    lines = []
    for w in windows.describe()[:14]:
        seen = "fully visible" if w["visible"] else "minimised" if w["state"] == "minimized" else \
            "covered by " + ", ".join(c[:30] for c in w["covered_by"][:2])
        lines.append(f"- {w['title'][:70]}{' (ORION, the assistant itself)' if w['is_orion'] else ''}: "
                     f"monitor {w['monitor']}, {w['state']}, {seen}")
    return "\n".join(lines)


@tool("look_at_screen",
      "Look at the user's monitors (a real screenshot) and answer a question about what is visible: which windows "
      "and pages are showing, whether something opened correctly, what a page or error says. Use it when the user "
      "asks what you see, asks you to check or verify something on screen, or says something does not look right.",
      {"question": {"type": "string", "description": "What to check or describe"},
       "monitor": {"type": "string", "description": "1, 2, ... or 'all' (default)"}},
      ["question"], label="looking at the screen")
def look_at_screen(ctx: Ctx, question: str, monitor: str = "all") -> str:
    mons = windows.monitors()
    digits = "".join(ch for ch in str(monitor) if ch.isdigit())
    if digits and 1 <= int(digits) <= len(mons):
        mons = [mons[int(digits) - 1]]
    ctx.progress("Capturing " + ", ".join(f"monitor {m['index']}" for m in mons))
    shots = [capture(m) for m in mons]
    order = "; ".join(f"image {i} is monitor {m['index']}{' (primary)' if m['primary'] else ''}" for i, m in enumerate(mons, 1))
    ctx.progress("Reading the screen")
    r = llm.chat(
        model=config.get("vision.model") or llm.model(), think=False, keep_alive=config.get("llm.keep_alive", "30m"),
        options=llm.options(temperature=0.1),
        messages=[
            {"role": "system", "content":
                "You are the eyes of a desktop assistant. You get screenshots of the user's monitors and the operating "
                "system's own list of windows. Answer the question from what is actually visible in the images. Be "
                "specific and brief (at most five sentences): name the windows and pages you can see and where. If the "
                "images do not show what was asked, say so plainly. Never guess."},
            {"role": "user", "images": shots, "content":
                f"Screenshots: {order}.\nWindows reported by the system, front to back:\n{window_report()}\n\n"
                f"Question: {question}"}])
    return (r.message.content or "").strip() or "I could not read the screen."
