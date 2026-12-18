"""ORION's video studio: ORION himself presents, in stop motion, beside animated on-screen elements (Remotion).

The pieces:
- POSES: ORION's real HUD body frozen in the owner's Mixamo clips (scripts/studio_poses.py renders them once).
- a script of beats: every beat is what ORION says, the pose he holds while he says it, and what is on screen.
- tidy(): the script made safe to render whoever wrote it: real poses, no pose held three beats running, text cut to
  what fits, long beats split. A small or careless writer cannot break the video.
- narration per beat (Kokoro, ORION's own voice), sentence by sentence, every word timed for the captions.
- studio/ (a Remotion project) renders it: the cut to a new pose on every beat is the stop motion.

Nothing is uploaded: the finished files go to data/videos/<title>/.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import config, control

log = logging.getLogger(__name__)

STUDIO = config.ROOT / "studio"
POSE_DIR = STUDIO / "public" / "orion"
JOBS = STUDIO / "public" / "jobs"
OUT = config.DATA / "videos"
FPS = 30
LEAD, TAIL, GAP = 0.12, 0.30, 0.14          # seconds of quiet before a beat, after it, between its sentences

# name -> (library clip, second in it, what the pose says). He gestures with his right hand: to the viewer's left,
# where the element is; he stands on the right of the frame.
POSES: dict[str, tuple[str, float, str]] = {
    "neutral": ("idle-standing", 1.2, "standing, listening; between points"),
    "talk": ("talking", 2.57, "talking, arms open"),
    "talk-2": ("talking", 4.62, "talking, one hand out"),
    "explain": ("explaining-weight-shift", 1.28, "explaining, one hand making the point"),
    "emphasis": ("explaining-emphasis", 0.43, "hands at the chest: this is the key point"),
    "present": ("present-to-side", 1.2, "arm raised toward what is on screen: here it is"),
    "present-low": ("present-to-side", 0.5, "open hand toward what is on screen"),
    "point": ("pointing", 2.0, "pointing at what is on screen"),
    "you": ("pointing-forward", 2.12, "pointing at the viewer: you"),
    "raise-hand": ("raising-hand", 1.2, "one hand raised: one thing, a rule, a question to the viewer"),
    "both-hands": ("present-both-hands", 0.78, "both hands forward: offering an idea"),
    "think": ("thinking", 1.9, "hand to chin: thinking, a puzzle"),
    "ask": ("talking-asking-two-hands", 0.98, "two hands out: asking a question"),
    "shrug": ("shrugging", 0.9, "shrug: nobody knows, it depends"),
    "no": ("indicating-no", 2.25, "no, that is wrong"),
    "surprised": ("surprised-finding", 1.0, "surprised: wait, really?"),
    "wave": ("greeting", 2.29, "a wave: hello or goodbye"),
    "behind": ("pointing-behind-thumb", 0.9, "thumb over the shoulder: look at this, earlier"),
    "reach": ("reaching-out", 2.6, "reaching toward the viewer"),
}
TALKING = ["talk", "explain", "talk-2", "emphasis"]          # what a repeated pose is varied with
KINDS = {"intro", "title", "statement", "bullets", "figure", "compare", "bars", "image", "quote", "end", "none"}

# ---------------------------------------------------------------- the script

WRITER = """You write a full script for a faceless YouTube video in which ORION, a holographic AI presenter, explains a
subject on camera. ORION stands on the right of the frame; on the left, animated elements show what he is talking about.
The video is cut in stop motion: on every beat ORION holds a new pose.

SUBJECT AND BRIEF: {subject}

CHANNEL: {channel}

LENGTH: {minutes} minutes: about {words} spoken words (150 a minute). Do not write less.

WHAT MAKES IT GOOD (follow all of it):
- A cold open: the first two beats state the surprising fact or the question, before any greeting or title.
- Then the promise: what the viewer will understand by the end, in one sentence.
- {chapters} chapters. Each one makes a single point, with one concrete example: real numbers, a real-life situation,
  a worked calculation, a short story. No vague claims, no padding, no "in today's video". Facts you are sure of only;
  where a number is illustrative, say so.
- A change every 20 to 40 seconds: a new element, a question to the viewer, a surprise, a comparison.
- Spoken English for the ear: short sentences, plain words, contractions. Write numbers as they are said
  ("four hundred and fifty grams"); figures on screen are written normally ("450 g").
- The end: a recap of the chapter points in three beats, then one question to the viewer to answer in the comments.

BEATS: every beat is one to three sentences (at most 40 words) that ORION says while holding ONE pose, with what is on
screen. Poses (use the one that fits the words; never the same one three beats in a row):
{poses}

On screen ("show"), one of:
- {{"kind": "intro", "text": "video title", "sub": "channel name"}}  first beat only
- {{"kind": "title", "text": "chapter name", "number": 1}}  the first beat of every chapter
- {{"kind": "statement", "text": "the key sentence, at most 14 words"}}
- {{"kind": "bullets", "title": "short heading", "items": ["at most 6 items", "each at most 6 words"]}}  then "next" on
  the following beats reveals one more item each
- {{"kind": "figure", "value": "450 g", "from": "500 g", "label": "what it measures"}}  ("from" optional)
- {{"kind": "compare", "left": {{"title": "...", "value": "...", "items": ["..."]}}, "right": {{...}}}}
- {{"kind": "bars", "title": "...", "items": [{{"label": "...", "value": 1.0, "display": "$1.00"}}]}}  2 to 6 bars
- {{"kind": "image", "picture": "what the picture shows: objects, place, light; never text or numbers", "caption": "..."}}
- {{"kind": "quote", "text": "...", "by": "..."}}
- {{"kind": "end", "text": "the question to the viewer", "sub": "SUBSCRIBE"}}  last beat only
- "same": keep what is on screen.   "next": reveal the next bullet.
Use every kind of element across the video; at least one image per chapter; a figure, bars or compare wherever there
are numbers. Point at an element ("present", "point", "present-low") on the beat it appears.

Reply with JSON only:
{{"title": "...", "description": "two sentences for YouTube", "thumbnail": {{"words": ["TWO OR THREE", "SHORT LINES"],
"pose": "a pose name"}}, "chapters": [{{"title": "...", "beats": [{{"say": "...", "pose": "...", "show": {{...}}}}]}}]}}"""

EDITOR = """You are the editor of a YouTube channel. Below is a script for a video in which ORION, a holographic AI
presenter, explains a subject; it is JSON in the format described after it. Make it better, then return the whole
improved script in the same JSON format, nothing else.

Fix, in this order: a weak cold open (the first ten seconds must make the viewer need the answer); anything vague,
padded, repeated or untrue; chapters without a concrete example or number; long stretches with nothing new on screen;
sentences that are hard to say aloud; a length under {words} spoken words (add substance, not filler); poses that do
not match the words; elements that are too wordy (statements at most 14 words, bullets at most 6 words).

THE FORMAT:
{format}

THE SCRIPT:
{script}"""


def pose_list() -> str:
    return "\n".join(f"  {n}: {u}" for n, (_, _, u) in POSES.items())


def write_script(ctx, subject: str, minutes: int = 10, channel: str = "", engineer: str = "auto") -> dict:
    """Two passes by a cloud engineer (the router's choice): the writer, then an editor who rewrites it better."""
    from . import engineers
    words = minutes * 150
    chapters = max(3, min(8, round(minutes / 1.6)))
    scratch = config.DATA / "consult"
    scratch.mkdir(parents=True, exist_ok=True)
    brief = WRITER.format(subject=subject, channel=channel or "the channel", minutes=minutes, words=words,
                          chapters=chapters, poses=pose_list())
    ctx.stage("writing the script", f"About {minutes} minutes, {chapters} chapters")
    text, _, who = engineers.run(ctx, brief, str(scratch), "read", "consult", engineer, "studio-write", True)
    script = parse_json(text)
    ctx.stage("editing the script", f"{who} wrote {spoken_words(script)} words; an editor goes over it")
    format_part = brief[brief.index("BEATS:"):]
    edited, _, who2 = engineers.run(ctx, EDITOR.format(words=words, format=format_part,
                                                       script=json.dumps(script, ensure_ascii=False)),
                                    str(scratch), "read", "consult", engineer, "studio-edit", True)
    try:
        better = parse_json(edited)
        if spoken_words(better) >= 0.8 * spoken_words(script):     # an editor who cut it in half did not improve it
            script = better
    except ValueError:
        log.info("the editor's version was not JSON; keeping the writer's")
    script.setdefault("written_by", f"{who}, edited by {who2}")
    return script


def parse_json(text: str) -> dict:
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("no JSON in the script")
    return json.loads(text[start:end + 1])


def spoken_words(script: dict) -> int:
    beats = [b for c in script.get("chapters", []) for b in c.get("beats", [])] or script.get("beats", [])
    return sum(len(str(b.get("say", "")).split()) for b in beats)


def from_scenes(title: str, scenes: list[dict]) -> dict:
    """An older script (scenes of narration, visual, figures: orion/video.py) as studio beats, so nothing is lost."""
    from .video import _sentences, figures_in, without_lettering
    chapters = []
    for n, sc in enumerate(scenes, 1):
        sentences = _sentences(sc.get("narration", ""))
        beats, group = [], []
        for s in sentences:
            group.append(s)
            if len(" ".join(group).split()) >= 22 or s is sentences[-1]:
                beats.append({"say": " ".join(group)})
                group = []
        if not beats:
            continue
        beats[0]["show"] = {"kind": "title", "text": sc.get("chapter") or f"Part {n}", "number": n}
        figures = sc.get("figures") or figures_in(sc.get("visual", ""))
        if len(beats) > 1:
            beats[1]["show"] = ({"kind": "figure", "value": figures[1], "from": figures[0]} if len(figures) >= 2 else
                                {"kind": "figure", "value": figures[0]} if figures else
                                {"kind": "image", "picture": without_lettering(sc.get("visual", "")) or sc.get("chapter", "")})
        chapters.append({"title": sc.get("chapter") or f"Part {n}", "beats": beats})
    return {"title": title, "chapters": chapters}


def _whole(value, chars: int) -> str:
    """A value on screen is never cut inside a number or a word (30 Nov 2026: "$1.11 per 100 g" became
    "About $1.11 pe", and a bar "About $1.1"). A long one loses whole words from the end; the studio shrinks it to fit."""
    words, out = str(value or "").split(), []
    for w in words:
        if out and len(" ".join(out + [w])) > chars:
            break
        out.append(w)
    return " ".join(out)


def _cut(text: str, words: int) -> str:
    w = str(text or "").split()
    return " ".join(w[:words]) + ("…" if len(w) > words else "")


def tidy(script: dict, channel: str = "") -> dict:
    """Make any script renderable: known poses and kinds, varied poses, text that fits, beats of a speakable size."""
    if script.get("beats") and not script.get("chapters"):
        # a script the studio already tidied (its script.json): its beats, grouped back into their chapters
        chapters: list[dict] = []
        for b in script["beats"]:
            if not chapters or chapters[-1]["title"] != b.get("chapter", ""):
                chapters.append({"title": b.get("chapter", ""), "beats": []})
            chapters[-1]["beats"].append({k: b[k] for k in ("say", "pose", "show") if k in b})
        script = {**script, "chapters": chapters}
    chapters = [c for c in script.get("chapters", []) if c.get("beats")]
    if not chapters:
        raise RuntimeError("The script has no beats: nothing for ORION to say.")
    title = str(script.get("title") or chapters[0].get("title") or "Untitled").strip()[:90]
    beats: list[dict] = []
    for n, ch in enumerate(chapters, 1):
        for k, b in enumerate(ch["beats"]):
            say = re.sub(r"\s+", " ", str(b.get("say", ""))).strip()
            if not say:
                continue
            show = b.get("show", "same" if k else {"kind": "title", "text": ch.get("title", ""), "number": n})
            pose = str(b.get("pose", "")).strip().lower()
            # a beat longer than ORION can say in one held pose becomes two
            parts, cur = [], []
            for s in re.split(r"(?<=[.!?])\s+", say):
                if cur and len(" ".join(cur + [s]).split()) > 42:
                    parts.append(" ".join(cur))
                    cur = []
                cur.append(s)
            parts.append(" ".join(cur))
            for i, part in enumerate(parts):
                beats.append({"say": part, "pose": pose, "show": show if i == 0 else "same", "chapter": ch.get("title", "")})
    for b in beats:
        if b["pose"] not in POSES:
            b["pose"] = next((p for p in POSES if p in b["pose"] or b["pose"] in p), "")
    # elements: known kinds, text cut to fit
    for b in beats:
        s = b["show"]
        if isinstance(s, str):
            b["show"] = s if s in ("same", "next") else "same"
            continue
        if not isinstance(s, dict) or s.get("kind") not in KINDS:
            b["show"] = "same"
            continue
        kind = s["kind"]
        if kind in ("statement", "quote"):
            s["text"] = _cut(s.get("text"), 16 if kind == "statement" else 30)
        elif kind == "bullets":
            s["items"] = [_cut(x, 7) for x in (s.get("items") or [])][:6] or ["—"]
            s["title"] = _cut(s.get("title", ""), 6)
        elif kind == "figure":
            s["value"] = _whole(s.get("value", ""), 24)
            if s.get("from"):
                s["from"] = _whole(s["from"], 24)
            s["label"] = _cut(s.get("label", ""), 14)
        elif kind == "bars":
            items = []
            for it in (s.get("items") or [])[:6]:
                try:
                    items.append({"label": _cut(it.get("label"), 7), "value": float(it.get("value")),
                                  "display": _whole(it.get("display") or it.get("value"), 16)})
                except (TypeError, ValueError, AttributeError):
                    continue
            if len(items) < 2:
                b["show"] = {"kind": "statement", "text": _cut(s.get("title") or b["say"], 14)}
                continue
            s["items"], s["title"] = items, _cut(s.get("title", ""), 7)
        elif kind == "compare":
            for side in ("left", "right"):
                v = s.get(side) if isinstance(s.get(side), dict) else {"title": str(s.get(side, ""))}
                s[side] = {"title": _cut(v.get("title"), 5), "value": _whole(v.get("value") or "", 24),
                           "items": [_cut(x, 8) for x in (v.get("items") or [])][:4]}
        elif kind in ("title", "intro", "end"):
            s["text"] = _cut(s.get("text"), 12 if kind != "end" else 22)
            s["sub"] = _cut(s.get("sub", ""), 6)
    first = beats[0]
    if not (isinstance(first["show"], dict) and first["show"].get("kind") == "intro"):
        if len(beats) > 1 and beats[1]["show"] == "same":
            beats[1]["show"] = first["show"]           # the cold open's element moves one beat on
        first["show"] = {"kind": "intro", "text": title, "sub": channel}
    choose_poses(beats)
    thumb = script.get("thumbnail") or {}
    words = [str(w).upper()[:14] for w in (thumb.get("words") or [])][:3] or _thumb_words(title)
    return {"title": title, "channel": channel, "description": str(script.get("description", ""))[:900],
            "thumbnail": {"words": words, "pose": thumb.get("pose") if thumb.get("pose") in POSES else "surprised"},
            "beats": beats, "written_by": script.get("written_by", "")}


PRESENTING = ["present", "point", "present-low", "behind"]
CUES = [  # what the words say -> the poses that fit them, first match wins
    (r"\?\s*$", ["ask", "think", "shrug"]),
    (r"^(?:but|wait|actually|except|here's the (?:catch|twist))\b", ["surprised", "raise-hand", "no"]),
    (r"\b(?:no|not|never|wrong|myth|isn't|doesn't|don't)\b", ["no", "shrug"]),
    (r"\b(?:you|your)\b.*\b(?:can|should|could|might|will)\b", ["you", "reach"]),
    (r"^(?:first|second|third|one|two|three|finally|next)\b", ["raise-hand", "emphasis"]),
    (r"\b(?:imagine|picture|say you|suppose)\b", ["both-hands", "think"]),
    (r"\b(?:that's|this is|the key|the point|so)\b", ["emphasis", "explain"]),
    (r"\d|\b(?:percent|dollars?|cents|grams?|hundred|thousand|million)\b", ["explain", "emphasis", "talk-2"]),
]
EVERYDAY = ["talk", "explain", "talk-2", "emphasis", "both-hands", "think"]


def choose_poses(beats: list[dict]) -> None:
    """Stop motion lives on change: ORION presents an element on the beat it appears, and otherwise moves with what he
    says. A writer's pose is kept when it fits that and is not one he held in the last three beats.

    30 Nov 2026: the first full episode held "present" on nearly every beat (5 poses in 55 beats): he looked frozen."""
    recent: list[str] = []
    used: dict[str, int] = {}

    def least_used(names: list[str]) -> list[str]:
        return sorted(names, key=lambda p: used.get(p, 0))      # stable: equal counts keep their order

    for b in beats:
        appears = isinstance(b["show"], dict) and b["show"].get("kind") in ("figure", "bars", "compare", "image",
                                                                          "bullets", "quote")
        nxt = b["show"] == "next"
        if (appears or nxt) and not (recent and recent[-1] in PRESENTING):     # never presenting twice running
            wanted = least_used(PRESENTING)         # writers pick one presenting pose for everything
        else:
            text = b["say"].strip()
            cue = next((poses for pat, poses in CUES if re.search(pat, text, re.I)), [])
            mine = [b["pose"]] if b["pose"] and b["pose"] not in PRESENTING else []
            wanted = mine + cue + least_used(EVERYDAY)
        b["pose"] = next((p for p in wanted if p in POSES and p not in recent[-3:]), wanted[0] if wanted else "talk")
        recent.append(b["pose"])
        used[b["pose"]] = used.get(b["pose"], 0) + 1


def _thumb_words(title: str) -> list[str]:
    words = re.sub(r"[^\w\s'’$%-]", "", re.split(r"(?<=[.!?:])\s", title)[0]).upper().split()[:5]
    half = max(1, len(words) // 2)
    return [" ".join(words[:half]), " ".join(words[half:])] if len(words) > 2 else [" ".join(words)]


# ---------------------------------------------------------------- sound

def narrate(beats: list[dict], folder: Path, ctx) -> None:
    """Every beat spoken in ORION's voice; every word's moment kept (frames from the beat's start)."""
    import numpy as np
    import soundfile as sf
    from .voice import tts
    k = tts._engine()
    if k is None:
        raise RuntimeError("The Kokoro voice files are missing (data/models), so ORION cannot speak the video.")
    voice = str(config.get("video.voice", config.get("voice.tts.voice", "bm_george")))
    speed = float(config.get("video.speed", 1.0))
    lang = "en-gb" if voice[:1] == "b" else "en-us"
    for i, b in enumerate(beats):
        ctx.progress(f"ORION says beat {i + 1} of {len(beats)}")
        pieces, words, t, rate = [], [], LEAD, 24000
        pieces.append(np.zeros(int(rate * LEAD), dtype=np.float32))
        for sentence in re.split(r"(?<=[.!?…])\s+", b["say"]):
            if not re.search(r"\w", sentence):
                continue
            control.check()
            samples, sr = k.create(sentence, voice=voice, speed=speed, lang=lang)
            samples, rate = np.asarray(samples, dtype=np.float32), int(sr)
            spoken = len(samples) / rate
            ws = sentence.split()
            weight = [len(re.sub(r"\W", "", w)) + 2 for w in ws]
            at = t
            for w, wt in zip(ws, weight):
                words.append({"text": w, "at": at})
                at += spoken * wt / sum(weight)
            pieces += [samples, np.zeros(int(rate * GAP), dtype=np.float32)]
            t += spoken + GAP
        pieces.append(np.zeros(int(rate * TAIL), dtype=np.float32))
        audio = np.concatenate(pieces)
        name = f"b{i:03d}.wav"
        sf.write(str(folder / name), audio, rate)
        b["audio"], b["seconds"], b["words"] = name, len(audio) / rate, words


# ---------------------------------------------------------------- pictures

def pictures(beats: list[dict], folder: Path, topic: str, ctx) -> int:
    """FLUX pictures for the image elements (nothing in them to spell); a statement where the image server is down."""
    from .video import STYLE, plain_packaging, without_lettering
    made = 0
    for i, b in enumerate(beats):
        s = b["show"]
        if not (isinstance(s, dict) and s["kind"] == "image"):
            continue
        target = folder / f"img{i:03d}.png"
        if not target.is_file():
            try:
                from . import comfyui
                from PIL import Image
                ctx.progress(f"Picture for beat {i + 1}")
                # never the title or a caption in the prompt: FLUX paints whatever words it is given
                scene = without_lettering(s.get("picture") or "") or topic
                prompt = f"{plain_packaging(scene)}. {STYLE}"
                got = comfyui.generate(ctx, prompt[:1800], 1024, 576)
                with Image.open(got["path"]) as im:
                    im.convert("RGB").save(target)
            except control.Cancelled:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("no picture for beat %s: %s", i, e)
                b["show"] = {"kind": "statement", "text": _cut(s.get("caption") or b["say"], 14)}
                continue
        s["src"] = f"jobs/{folder.name}/{target.name}"
        made += 1
    return made


# ---------------------------------------------------------------- the timeline Remotion draws

def timeline(script: dict, job: str) -> dict:
    beats, panels, lines, chapters = [], [], [], []
    frame, panel, last_chapter = 0, None, None
    for b in script["beats"]:
        dur = max(int(math.ceil(b["seconds"] * FPS)), 18)
        beats.append({"from": frame, "dur": dur, "pose": b["pose"], "audio": f"jobs/{job}/{b['audio']}"})
        if b["chapter"] != last_chapter:
            chapters.append({"from": frame, "title": b["chapter"]})
            last_chapter = b["chapter"]
        show = b["show"]
        if isinstance(show, dict) or panel is None:
            el = show if isinstance(show, dict) else {"kind": "none"}
            panel = {"from": frame, "dur": dur, "el": {k: v for k, v in el.items() if k != "picture"}, "reveal": [6]}
            panels.append(panel)
        else:
            panel["dur"] += dur
            if show == "next" and panel["el"].get("kind") == "bullets":
                panel["reveal"].append(frame - panel["from"] + 4)
        # captions: lines of up to seven words, never across a sentence end
        cur: list[dict] = []
        for w in b["words"]:
            cur.append({"text": w["text"], "at": frame + int(w["at"] * FPS)})
            if len(cur) >= 7 or re.search(r"[.!?…]$", w["text"]):
                lines.append(cur)
                cur = []
        if cur:
            lines.append(cur)
        frame += dur
    # bullets nobody revealed by "next" appear one after another
    for p in panels:
        if p["el"].get("kind") == "bullets":
            n = len(p["el"].get("items", []))
            if len(p["reveal"]) < n:
                step = max(8, min(30, (p["dur"] - 20) // max(n, 1)))
                p["reveal"] += [p["reveal"][-1] + step * (k + 1) for k in range(n - len(p["reveal"]))]
    out_lines = []
    for k, ws in enumerate(lines):
        start = ws[0]["at"]
        end = lines[k + 1][0]["at"] if k + 1 < len(lines) else frame
        out_lines.append({"from": start, "dur": max(6, min(end - start, ws[-1]["at"] - start + 40)), "words": ws})
    return {"title": script["title"], "channel": script["channel"], "total": frame, "beats": beats,
            "panels": panels, "lines": out_lines, "chapters": chapters}


# ---------------------------------------------------------------- rendering

def available() -> str:
    """'' when the studio can render; otherwise why not."""
    if not (STUDIO / "node_modules" / "@remotion" / "cli").is_dir():
        return "Remotion is not installed in studio/ (npm install there)."
    if not shutil.which("npx") and not shutil.which("npx.cmd"):
        return "Node.js (npx) is not installed."
    if not config.chrome_path():
        return "Chrome is not installed."
    missing = [p for p in POSES if not (POSE_DIR / f"{p}.png").is_file()]
    if missing:
        return f"ORION's pose pictures are missing ({', '.join(missing[:4])}): run scripts/studio_poses.py."
    return ""


def remotion(args: list[str], ctx, what: str, total: int = 0) -> None:
    """Run the Remotion CLI in studio/, stoppable, its progress shown on the satellite."""
    npx = shutil.which("npx.cmd") or shutil.which("npx") or "npx"
    cmd = [npx, "remotion", *args, f"--browser-executable={config.chrome_path()}", "--log=info"]
    proc = subprocess.Popen(cmd, cwd=str(STUDIO), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    tail: list[str] = []
    shown = 0.0
    try:
        for line in proc.stdout:
            control.check()
            tail = (tail + [line.rstrip()])[-25:]
            m = re.search(r"Rendered (\d+)/(\d+)", line)
            if m and time.monotonic() - shown > 5:
                shown = time.monotonic()
                ctx.progress(f"{what}: frame {m[1]} of {m[2]}")
        proc.wait()
    except BaseException:
        proc.kill()
        raise
    if proc.returncode:
        raise RuntimeError(f"Remotion failed while {what}: " + " | ".join(t for t in tail if t.strip())[-700:])


def loudness(src: Path, dst: Path) -> None:
    """YouTube plays at -14 LUFS: the voice is brought to it; the picture is copied untouched."""
    from .video import run
    run(["-i", str(src), "-c:v", "copy", "-af", "loudnorm=I=-14:TP=-1.5:LRA=11", "-c:a", "aac", "-b:a", "192k",
         "-ar", "48000", "-movflags", "+faststart", str(dst)], dst.parent, "setting the loudness")


def review_sheet(video: Path, props: dict, out: Path) -> None:
    """A page of frames, one from the middle of every panel (up to 24): to see the whole video at a glance."""
    from PIL import Image
    from .video import ffmpeg
    panels = props["panels"][:: max(1, len(props["panels"]) // 24)][:24]
    tiles = []
    for k, p in enumerate(panels):
        at = (p["from"] + min(p["dur"] - 1, 45)) / FPS
        f = out.parent / f"_review{k:02d}.png"
        subprocess.run([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{at:.2f}", "-i", str(video),
                        "-frames:v", "1", "-vf", "scale=480:-2", str(f)], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if f.is_file():
            tiles.append(Image.open(f).convert("RGB"))
            f.unlink()
    if not tiles:
        return
    cols = 4
    rows = math.ceil(len(tiles) / cols)
    sheet = Image.new("RGB", (cols * 486, rows * 276), "black")
    for k, t in enumerate(tiles):
        sheet.paste(t, ((k % cols) * 486, (k // cols) * 276))
    sheet.save(out)


def produce(ctx, script: dict, channel: str = "") -> dict:
    """The whole episode: tidy the script, narrate it, make its pictures, render it, check it. Returns facts read back
    from the finished files."""
    why = available()
    if why:
        raise RuntimeError(why)
    from .video import probe, slug, subject_of
    t0 = time.monotonic()
    ctx.plan("narrating", "pictures", "rendering", "finishing")
    original = script
    script = tidy(script, channel or str(config.get("video.channel", "")))
    name = slug(script["title"])
    job = JOBS / name
    if job.exists():
        shutil.rmtree(job, ignore_errors=True)
    job.mkdir(parents=True)
    out = OUT / name
    out.mkdir(parents=True, exist_ok=True)
    (out / "script.json").write_text(json.dumps(script, indent=1, ensure_ascii=False), encoding="utf-8")
    # what the writer sent, untouched: a later render or a better tidy starts from it, never from a cut copy
    # (30 Nov 2026: a re-render from script.json kept numbers the old rules had cut)
    if not (out / "script-original.json").is_file() or original.get("chapters"):
        (out / "script-original.json").write_text(json.dumps(original, indent=1, ensure_ascii=False), encoding="utf-8")
    try:
        ctx.stage("narrating", f"{len(script['beats'])} beats in ORION's voice")
        narrate(script["beats"], job, ctx)
        ctx.stage("pictures", "FLUX pictures for the image elements")
        made = pictures(script["beats"], job, subject_of("", script["title"]) or script["title"], ctx)
        props = timeline(script, name)
        music = _music(job)
        if music:
            props["music"], props["musicVolume"] = f"jobs/{name}/{music}", float(config.get("video.music_volume", 0.07))
        (job / "props.json").write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
        ctx.stage("rendering", f"{props['total'] / FPS / 60:.1f} minutes, {len(props['panels'])} elements")
        raw = job / "raw.mp4"
        conc = max(2, min(8, (os.cpu_count() or 4) // 2))
        remotion(["render", "src/index.ts", "Episode", str(raw), f"--props={job / 'props.json'}",
                  f"--concurrency={conc}", "--codec=h264", "--crf=18"], ctx, "rendering", props["total"])
        ctx.stage("finishing", "Loudness, thumbnail, chapters, review sheet")
        final = out / "final.mp4"
        loudness(raw, final)
        thumb = script["thumbnail"]
        (job / "thumb.json").write_text(json.dumps({"title": script["title"], "words": thumb["words"],
                                                    "pose": thumb["pose"]}), encoding="utf-8")
        remotion(["still", "src/index.ts", "Thumbnail", str(out / "thumbnail.png"), f"--props={job / 'thumb.json'}"],
                 ctx, "thumbnail")
        length = probe(final)
        marks = [(c["from"] / FPS, c["title"]) for c in props["chapters"] if c["title"]]
        marks = [m for k, m in enumerate(marks) if k == 0 or m[0] - marks[k - 1][0] >= 10]
        chapters = [f"{int(t // 60)}:{int(t % 60):02d} {n}" for t, n in ([(0.0, marks[0][1])] + marks[1:])] \
            if len(marks) >= 3 else []
        (out / "description.txt").write_text("\n".join([script["title"], "", script["description"], "",
                                                        *chapters, "", "Presented by ORION, an AI. Voice synthetic."]),
                                             encoding="utf-8")
        review_sheet(final, props, out / "review.png")
    finally:
        shutil.rmtree(job, ignore_errors=True)          # the job's copies; the finished files are in data/videos
    words = sum(len(b["say"].split()) for b in script["beats"])
    result = {"video": str(final), "length": f"{int(length // 60)} min {int(length % 60)} s", "seconds": round(length, 1),
              "beats": len(script["beats"]), "words": words, "chapters": len(chapters), "pictures": made,
              "poses": len({b['pose'] for b in script['beats']}), "thumbnail": str(out / "thumbnail.png"),
              "review": str(out / "review.png"), "folder": str(out), "script_by": script.get("written_by", ""),
              "took": f"{int((time.monotonic() - t0) // 60)} min"}
    (out / "made.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def _music(job: Path) -> str:
    from .video import music_file
    m = music_file()
    if not m:
        return ""
    shutil.copyfile(m, job / ("music" + m.suffix.lower()))
    return "music" + m.suffix.lower()
