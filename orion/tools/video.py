"""Making videos: a script (his, the last expert answer, or one written now) becomes a finished, edited video."""
from __future__ import annotations

import json
from pathlib import Path

from .. import config, store, video
from . import Ctx, tool

SCRIPT_BRIEF = (
    "Write a complete narration script for a faceless YouTube video. Return JSON only, no commentary: "
    '{"title": "...", "thumbnail": "one picture idea for the thumbnail", "scenes": [{"chapter": "short chapter name", '
    '"narration": "the exact words the narrator says", "visual": "what the picture shows: concrete, filmable, no '
    'numbers, labels or writing in it", "figures": ["at most 4 short on-screen figures, e.g. 500 g → 450 g, or none"]}'
    ']}. Every number the viewer must see goes in figures (they are typeset), never in visual (pictures cannot '
    'spell).Open with a hook in the first two sentences, then 4 to 7 chapters, end with one question '
    "to the viewer. Narration is plain spoken English: no stage directions, no markdown. Length: about {minutes} "
    "minutes of speech at 150 words a minute. Facts must be ones you are sure of; no invented numbers.\n\nSubject: ")


def _script_text(ctx: Ctx, script: str, minutes: int) -> str:
    """The words to film: a file path, 'last' (the last expert answer), a full script, or a subject to write about."""
    s = (script or "").strip()
    if s.lower() in ("", "last", "latest", "that", "the last script", "the script"):
        s = store.kv_get("expert:last_report") or ""
        if not s.strip():
            raise RuntimeError("There is no recent script to make a video from. Give me a subject or a script file.")
        return s
    p = Path(s.strip('"'))
    if len(s) < 300 and p.suffix.lower() in (".md", ".txt", ".json") and p.is_file():
        if p.stat().st_size > 1_000_000:
            raise RuntimeError("That script file is larger than 1 MB.")
        return p.read_text(encoding="utf-8", errors="replace")
    if len(s.split()) >= 60:
        return s                                         # already a script
    # A subject: have the script written (the expert writes better than the 12B model; the choice is the router's).
    from .. import engineers
    ctx.stage("writing the script", f"About {minutes} minutes on: {s[:80]}")
    scratch = config.DATA / "consult"
    scratch.mkdir(parents=True, exist_ok=True)
    text, _, who = engineers.run(ctx, SCRIPT_BRIEF.replace("{minutes}", str(minutes)) + s, str(scratch), "read",
                                 "consult", "auto", "video-script", True)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise RuntimeError(f"{who} did not return a script I could read.")
    json.loads(text[start:end + 1])                      # it must be valid before minutes of rendering
    return text[start:end + 1]


def _studio_script(ctx: Ctx, script: str, title: str, minutes: int) -> dict:
    """What ORION will present. A finished studio script is used as it is; anything else (a subject, a short or older
    script, a file of notes) goes to the writer and the editor as the brief, so the episode is full length."""
    from .. import studio
    s = (script or "").strip()
    source = ""
    if s.lower() in ("", "last", "latest", "that", "the last script", "the script"):
        source = store.kv_get("expert:last_report") or ""
        if not source.strip():
            raise RuntimeError("There is no recent script to make a video from. Give me a subject or a script file.")
    else:
        p = Path(s.strip('"'))
        if len(s) < 300 and p.suffix.lower() in (".md", ".txt", ".json") and p.is_file():
            if p.stat().st_size > 1_000_000:
                raise RuntimeError("That script file is larger than 1 MB.")
            source = p.read_text(encoding="utf-8", errors="replace")
        elif len(s.split()) >= 60:
            source = s
    if source.lstrip().startswith("{"):
        try:
            data = json.loads(source)
            done = data.get("beats") and not data.get("chapters")     # the studio's own script.json
            if done or data.get("chapters") and studio.spoken_words(data) >= minutes * 150 * 0.7:
                return data                               # a full studio script: render it as written
        except ValueError:
            pass
    # 30 Nov 2026: "last" was the channel's profile, not a script. Earlier material is background: the title or the
    # subject decides what the episode is about; a script in it lends its facts and best lines.
    topic = title or (s if source == "" else "")
    subject = (f"{topic}\n" if topic else "") + (
        f"Earlier material (use what is relevant: a script's facts and best lines, a channel's tone):\n{source[:14000]}"
        if source else "")
    return studio.write_script(ctx, subject, minutes, str(config.get("video.channel", "")))


@tool("make_video",
      "Make a finished YouTube video in which ORION presents on camera (stop motion, his real body) beside animated "
      "figures, charts and pictures: 'make the video', 'make an episode about X', 'make the video from the script "
      "Codex wrote' (script 'last'). Writes and edits a full-length script itself. Free on this PC; nothing uploaded.",
      {"script": {"type": "string", "description": "Subject, full script, path to a script file, or 'last'"},
       "title": {"type": "string", "description": "Video title, if he gave one"},
       "minutes": {"type": "integer", "description": "Length in minutes, default 10"},
       "shape": {"type": "string", "enum": ["landscape", "short"], "description": "landscape (default) or short"}},
      ["script"], label="video studio", background=True)
def make_video(ctx: Ctx, script: str, title: str = "", minutes: int = 10, shape: str = "landscape") -> dict:
    from .. import studio
    minutes = max(1, min(int(minutes or 10), 20))
    if shape == "short" or studio.available():
        # vertical shorts, or a PC without the studio: the ffmpeg editor (orion/video.py)
        text = _script_text(ctx, script, 1 if shape == "short" and minutes == 10 else minutes)
        result = video.produce(ctx, text, title, shape)
        if studio.available() and shape != "short":
            result["note"] = "Made without the studio: " + studio.available()
        return result
    return studio.produce(ctx, _studio_script(ctx, script, title, minutes), str(config.get("video.channel", "")))


SELFTEST = []        # rendering takes minutes and loads the GPU: tested by scripts/test_video.py instead
