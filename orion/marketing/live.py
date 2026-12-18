"""The marketing engine at work, shown live in the HUD's Production window (ui/js/production.js).

The planner and the video renderer call back into this module; every step becomes a `mk_gen` hub event with a plain
sentence describing it (`say`). With narration on, ORION also speaks the main steps. A short history is kept so a
HUD that connects mid-job can catch up (sent in `hello`). Display only: a failure here never stops the job.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import re
import threading
import time
import uuid

from .. import store
from ..hub import hub

log = logging.getLogger(__name__)
NARRATE_KEY = "marketing:narrate"
SPOKEN = {"plan", "topics", "visual_start", "done", "error"}      # plus the first channel's write_start
CHANNEL_NAMES = {"facebook_page": "Facebook", "linkedin": "LinkedIn", "instagram": "Instagram", "youtube": "YouTube"}
_lock = threading.Lock()
_job = threading.Lock()
_state: dict = {"running": False, "events": [], "delta": None, "frame": None}
_TEXT = re.compile(r'"text"\s*:\s*"((?:[^"\\]|\\.)*)')


def channel_name(channel: str) -> str:
    return CHANNEL_NAMES.get(channel, channel.replace("_", " "))


def narrating() -> bool:
    try:
        return store.kv_get(NARRATE_KEY) == "1"
    except Exception:  # noqa: BLE001  (the HUD's hello must never fail over a display preference)
        return False


def set_narration(on: bool) -> None:
    store.kv_set(NARRATE_KEY, "1" if on else "0")
    hub.emit("mk_gen", ev="narrate", on=bool(on))


def describe(ev: str, d: dict) -> str:
    """One plain sentence for what is happening now (shown as a caption, spoken when narration is on)."""
    if ev == "plan":
        names = " and ".join(channel_name(c) for c in d.get("channels", []))
        return (f"Planning {len(d.get('slots', []))} posts for {d.get('name')}, week {d.get('week')}. "
                f"Each one is written separately for {names}.")
    if ev == "topics_start":
        return "Choosing this week's topics and keeping clear of recent ones."
    if ev == "topics":
        return "Topics chosen. Writing begins."
    if ev == "write_start":
        return f"Writing the {d.get('kind')} post for {channel_name(d.get('channel', ''))}: {d.get('topic') or 'my choice of topic'}"
    if ev == "written":
        return f"Text finished, {d.get('words', 0)} words. It is saved as a draft."
    if ev == "visual_start":
        if d.get("video"):
            return (f"Drawing the {d.get('label')} frame by frame in the brand's colours, then adding music and "
                    "sound effects.")
        return f"Rendering the {d.get('label')} in the brand's light and dark themes."
    if ev == "visual_done":
        return "The visual is ready."
    if ev == "visual_failed":
        return "The visual failed, so a fallback picture was attached."
    if ev == "done":
        n = d.get("count", 0)
        return f"The week is ready: {n} draft{'s' if n != 1 else ''} waiting for your approval."
    if ev == "error":
        return f"Generation stopped: {d.get('message', 'unknown problem')}"
    return ""


def emit(ev: str, **data) -> None:
    try:
        msg = {"ev": ev, "ts": time.strftime("%H:%M:%S"), **data}
        line = describe(ev, data)
        if line:
            msg["say"] = line
        with _lock:
            if ev == "plan":
                _state.update(running=True, events=[], delta=None, frame=None)
            if ev in ("delta", "frame"):
                _state[ev] = msg                       # only the latest of these is worth replaying
            else:
                _state["events"].append(msg)
                del _state["events"][:-200]
            if ev in ("done", "error"):
                _state["running"] = False
        hub.emit("mk_gen", **msg)
        if line and (ev in SPOKEN and (ev != "visual_start" or data.get("video")) or (ev == "write_start" and data.get("first"))):
            _speak(line)
    except Exception:  # noqa: BLE001
        log.exception("live event")


def _speak(line: str) -> None:
    from .. import brain
    from ..voice import tts
    if narrating() and hub.clients and not brain.get().busy:
        tts.speak(line, uuid.uuid4().hex[:8])


def snapshot() -> dict:
    with _lock:
        tail = [m for m in (_state["delta"], _state["frame"]) if m and _state["running"]]
        return {"running": _state["running"], "events": list(_state["events"]) + tail, "narrate": narrating()}


def writer(slot: int, channel: str):
    """Callback for the language model's stream: shows the post's text growing, a few times a second."""
    last = [0.0]

    def on_delta(content: str) -> None:
        if time.monotonic() - last[0] < 0.12:
            return
        m = _TEXT.search(content)
        if not m:
            return
        raw = m.group(1)
        try:
            text = json.loads('"' + raw.rstrip("\\") + '"')
        except ValueError:
            return
        last[0] = time.monotonic()
        emit("delta", i=slot, channel=channel, text=text)
    return on_delta


def on_frame(i: int, total: int, jpg) -> None:
    """A small copy of the frame just drawn, so the HUD shows the video taking shape."""
    img = ""
    try:
        from PIL import Image
        with Image.open(jpg) as im:
            im.thumbnail((270, 480))
            buf = io.BytesIO()
            im.convert("RGB").save(buf, "JPEG", quality=60)
        img = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:  # noqa: BLE001
        pass
    emit("frame", i=i, n=total, img=img)


def install() -> None:
    import importlib
    from . import planner
    planner.PROGRESS = emit
    planner.WRITER = writer
    # The module, not the function of the same name that the visuals package also exports.
    importlib.import_module(".visuals.render", __package__).PROGRESS = on_frame


def generate(slug: str, start=None) -> str:
    """Start writing a week of drafts in the background. One job at a time."""
    from . import db, planner
    from .notify import notify
    if not _job.acquire(blocking=False):
        return "A week is already being generated; watch it in the Production window."
    jid = db.start_job("plan", slug)

    def work() -> None:
        try:
            ids = planner.plan_week(slug, start)
            db.finish_job(jid, "done", f"Created {len(ids)} draft posts.")
        except Exception as e:  # noqa: BLE001
            log.exception("planning failed")
            db.finish_job(jid, "failed", str(e))
            emit("error", message=str(e)[:300])
            notify("Planning failed", f"{slug}: {e}")
        finally:
            _job.release()

    threading.Thread(target=work, name="marketing-plan", daemon=True).start()
    return "started"
