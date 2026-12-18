"""Faceless video production on this PC, free: a script becomes an edited video ready to upload.

script -> shots (narration + picture) -> Kokoro narration, one sentence at a time (so every caption is timed to the
real speech) -> a FLUX picture per shot (a typographic card when the image server is unavailable) -> slow camera moves
on each picture, dissolves between shots, burned-in captions, an opening title, optional music ducked under the voice,
YouTube loudness (-14 LUFS) -> final.mp4, a thumbnail with the title on it, and a description with chapters.

Nothing is uploaded or published: the files are written to data/videos/<name>/ and the owner uploads them.
"""
from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config, control

log = logging.getLogger(__name__)

ROOT = config.DATA / "videos"
FPS = 30
DISSOLVE = 0.5                      # seconds two shots overlap
LEAD, TAIL = 0.30, 0.45             # silence before and after the words of a shot
SENTENCE_GAP = 0.16
MAX_SHOT_S = 14.0                   # a shot longer than this is split: one picture should not sit for half a minute
STYLE = ("cinematic documentary b-roll still, natural light, rich colour grade, shallow depth of field, "
         "photographic, no text, no letters, no numbers, no writing on any surface, no captions, no watermark")
FRAMINGS = ["wide establishing shot", "medium shot", "close-up detail", "overhead view", "low angle shot",
            "over-the-shoulder view"]
FONTS = [Path("C:/Windows/Fonts/arialbd.ttf"), Path("C:/Windows/Fonts/segoeuib.ttf")]
TITLE_FONTS = [Path("C:/Windows/Fonts/impact.ttf"), *FONTS]


@dataclass
class Shot:
    narration: str
    visual: str
    chapter: str = ""
    sentences: list = field(default_factory=list)     # [(text, seconds)]
    audio: object = None                              # numpy array of samples
    seconds: float = 0.0
    picture: str = ""
    card: bool = False
    figures: list = field(default_factory=list)       # numbers typeset on screen while the shot runs


# ---------------------------------------------------------------- the script

def slug(text: str) -> str:
    return (re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:60] or "video")


def _sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text).strip()
    parts = re.split(r"(?<=[.!?…])\s+(?=[A-Z0-9\"'(])", text)
    return [p.strip() for p in parts if re.search(r"\w", p)]


def _plain(text: str) -> str:
    """Markdown and stage directions out of a line that will be spoken."""
    text = re.sub(r"\[[^\]]*\]|\([^)]*(?:music|sfx|sound|pause|beat)[^)]*\)", " ", text, flags=re.I)
    text = re.sub(r"[*_`#>]+", "", text)
    return re.sub(r"\s+", " ", text).strip()


def parse_script(text: str) -> tuple[str, str, list[dict]]:
    """(title, thumbnail idea, scenes [{chapter, narration, visual}]) from what an engineer or the owner wrote.

    Understands JSON ({"title", "thumbnail", "scenes": [{"chapter", "narration", "visual"}]}) and the usual Markdown
    script: headings or bold lines start a chapter, '>' quotes are narration, *italic* lines are what to show. With no
    quotes at all, every plain paragraph is narration."""
    text = text.strip()
    if text.startswith("{"):
        data = json.loads(text)
        scenes = [{"chapter": str(s.get("chapter", "")), "narration": _plain(str(s.get("narration", ""))),
                   "visual": str(s.get("visual", "")),
                   "figures": [str(f) for f in (s.get("figures") or []) if str(f).strip()][:4]}
                  for s in data.get("scenes", []) if s.get("narration")]
        return str(data.get("title", "")), str(data.get("thumbnail", "")), scenes
    title, thumb, scenes = "", "", []
    chapter, visual, words, plain, figures = "", "", [], [], []
    quoted = bool(re.search(r"^\s*>", text, re.M))

    def close():
        nonlocal visual, words, plain, figures
        said = " ".join(words if quoted else plain).strip()
        if said:
            scenes.append({"chapter": chapter, "narration": _plain(said), "visual": visual, "figures": figures[:4]})
        visual, words, plain, figures = "", [], [], []

    for line in text.splitlines():
        s = line.strip()
        if not s or re.fullmatch(r"[-*_]{3,}", s):
            if not quoted and plain:
                close()
            continue
        head = re.match(r"^(#{1,6})\s+(.*)", s)
        bold = re.fullmatch(r"\*\*(.+?)\*\*:?", s)
        if head or bold:
            name = _plain((head.group(2) if head else bold.group(1)))
            first = head and not title and not scenes and not words and not plain and not chapter
            if first or head and len(head.group(1)) == 1 or re.match(r"(?i)episode\b|title\b", name):
                title = title or re.sub(r"(?i)^(episode\s*\d+\s*[—:-]\s*|title:\s*)", "", name).strip()
                continue
            if re.match(r"(?i)thumbnail|narration and visuals|description|tags|notes?\b", name):
                continue
            close()
            # "0:25–1:05 · The receipt only tells you half the story" -> the words after the timing
            chapter = re.sub(r"^[\d:\s–-]+[·|:-]?\s*", "", name).strip() or name
            continue
        if re.match(r"(?i)^\**thumbnail\**\s*[—:-]", s):
            thumb = _plain(re.sub(r"(?i)^\**thumbnail\**\s*[—:-]\s*", "", s))
            continue
        if s.startswith(">"):
            words.append(s.lstrip("> ").strip())
            continue
        italic = re.fullmatch(r"\*([^*].*?)\*|_(.+?)_", s)
        if italic:
            visual = (visual + " " + (italic.group(1) or italic.group(2))).strip()
            continue
        if re.match(r"(?i)^(figures?|on[- ]screen(?: text)?|graphic|text on screen)\s*:", s):
            figures += [_plain(f) for f in re.split(r"\s*[;|]\s*", s.split(":", 1)[1]) if _plain(f)]
            continue
        if re.match(r"(?i)^(visual|b-roll|show)\s*:", s):
            visual = (visual + " " + s.split(":", 1)[1]).strip()
            continue
        if re.match(r"(?i)^(narration|voice ?over|vo)\s*:", s):
            words.append(s.split(":", 1)[1].strip())
            continue
        plain.append(s)
    close()
    return title, thumb, scenes


def shots_from(scenes: list[dict]) -> list[Shot]:
    """Scenes cut into shots of a few sentences, each with its own picture."""
    shots: list[Shot] = []
    for scene in scenes:
        sentences = _sentences(scene["narration"])
        group: list[str] = []
        first = len(shots)
        for i, s in enumerate(sentences):
            group.append(s)
            # about 2.6 words a second when spoken
            if sum(len(g.split()) for g in group) / 2.6 >= MAX_SHOT_S * 0.75 or i == len(sentences) - 1:
                shots.append(Shot(" ".join(group), scene.get("visual", ""), scene.get("chapter", "") if not
                                  any(x.chapter == scene.get("chapter") for x in shots) else ""))
                group = []
        if len(shots) > first:     # the scene's numbers go on screen with its first shot
            shots[first].figures = list(scene.get("figures") or figures_in(scene.get("visual", "")))
    return shots


FIGURE = re.compile(
    r"[$€£]\s?\d[\d.,]*(?:\s?(?:per|/)\s?\d*\s?[a-zA-Z]+)?|"
    r"\d[\d.,]*\s?(?:%|percent|g\b|kg\b|ml\b|grams?|servings?|bowls?|years?|months?|days?|hours?|people|"
    r"million|billion|times)(?:\s?(?:per|/)\s?\d*\s?[a-zA-Z]+)?", re.I)


def figures_in(direction: str) -> list[str]:
    """The numbers a picture direction wanted shown ('Show $1.00 and $1.11 per 100 grams' -> '$1.00 per 100 grams',
    '$1.11 per 100 grams'). They are typeset on screen instead of being left for FLUX to misspell."""
    found = [re.sub(r"\s+", " ", m.group(0)).strip() for m in FIGURE.finditer(re.sub(r"[*_`]+", "", direction))]
    per = next((re.search(r"(?:per|/)\s?\d*\s?[a-zA-Z]+$", f) for f in reversed(found)
                if re.search(r"(?:per|/)\s?\d*\s?[a-zA-Z]+$", f)), None)
    if per:          # "$1.00 and $1.11 per 100 grams": the unit belongs to both prices
        found = [f if re.search(r"(?:per|/)", f) or not f[:1] in "$€£" else f"{f} {per.group(0)}" for f in found]
    out = []
    for f in found:
        if f not in out:
            out.append(f)
    return out[:4]


def figure_line(figures: list[str]) -> str:
    """Two figures read as a before and after; more are listed."""
    figures = [f.strip() for f in figures if f and f.strip()][:4]
    if any("→" in f for f in figures):
        return "   ·   ".join(figures)                   # written out by the script: kept as it is

    def kind(f: str) -> str:
        return "money" if f[:1] in "$€£" else re.sub(r"[\d.,\s]+", "", f).lower()[:8]
    groups: dict[str, list[str]] = {}
    for f in figures:                                    # like with like: 500 g -> 450 g, $5 -> $5.56
        groups.setdefault(kind(f), []).append(f)
    def solid(f: str) -> str:                          # a figure never breaks across two lines
        return f.replace(" ", " ")

    def pair(g: list[str]) -> str:
        if len(g) != 2:
            return "   ".join(solid(f) for f in g)
        unit = re.search(r"\s(?:per|/)\s?.*$", g[0])
        if unit and g[1].endswith(unit.group(0)):      # "$1.00 → $1.11 per 100 g": the shared unit once
            return f"{solid(g[0][:unit.start()])}  →  {solid(g[1])}"
        return f"{solid(g[0])}  →  {solid(g[1])}"
    return "   ·   ".join(pair(g) for g in groups.values())


def picture_prompt(shot: Shot, index: int, topic: str) -> str:
    """What FLUX is asked for. The scene's own direction when it has one, otherwise the narration itself, with a
    different framing per shot so consecutive pictures do not look alike."""
    # 29 Nov 2026: a script put an editing note in "visual" ("use the recorded narration to time captions") and the
    # picture was a city skyline; and "two boxes side by side", its numbers gone, came out as a pasta box. A note is
    # not a picture, and a short direction is anchored to what the video is about.
    visual = " ".join(c for c in re.split(r"(?<=[.;!?])\s+", shot.visual or "") if not EDIT_NOTE.search(c))
    subject = without_lettering(visual)[:420] if visual.strip() else ""
    if not subject:                  # nothing to picture in the direction: the subject itself, else the words spoken
        subject = topic or without_lettering(shot.narration)[:420]
    elif topic and len(subject.split(", minimalist")[0].split()) < 12 and topic.lower() not in subject.lower():
        subject = f"{subject}, featuring {topic}"
    subject = plain_packaging(subject.replace(PACKAGING, ""))
    return f"{FRAMINGS[index % len(FRAMINGS)]}: {subject}. {STYLE}"


EDIT_NOTE = re.compile(r"\b(?:narration|captions?|chapters?|timing|time the|editorial|episode|voice ?over|cut list|"
                       r"throughout the|section times|on-screen text|match[- ]cut|locked[- ]camera|transition|"
                       r"camera move)\b", re.I)


def subject_of(idea: str, title: str) -> str:
    """What every picture is about, from the thumbnail idea (or the title), with nothing in it to spell."""
    for text in (idea, title):
        words = re.sub(r",\s*minimalist packaging.*$", "", without_lettering(text or "")).strip(" ,.")
        words = re.sub(r"^(?:two|three|a|an|the|one|nearly|identical|\s)+", "", words, flags=re.I)
        if 1 <= len(words.split()) <= 8:
            return words
    return ""


LETTERING = re.compile(
    r"[\"“”][^\"“”]{1,60}[\"“”]|[$€£]|\d|\b(?:marked|labell?ed|reading|reads|says|words?|text|captions?|titles?|"
    r"headlines?|logos?|tags?|labels?|signs?|numbers?|figures?|on-screen|on screen|graphics?|charts?|receipts?|"
    r"display|printed|weight|prices?|percent)\b", re.I)


INSTRUCTION = r"(?:keep|use|make sure|ensure|hold|treat|avoid|let|time|reveal|mark|label|display)\b"   # to an editor


def without_lettering(text: str) -> str:
    """A picture direction with every clause FLUX would try to spell taken out (29 Nov 2026: 'show $1.00 and $1.11
    per 100 grams' came out as garbled labels fighting the captions). Figures belong in the narration and captions;
    the picture keeps only the scene: objects, place, light."""
    text = re.sub(r"[*_`]+", "", text)
    clauses = [c.strip() for c in re.split(r"(?<=[.;!?])\s+|,\s+|\s+(?:with|and|while|then)\s+", text) if c.strip()]
    kept = [c for c in clauses if not LETTERING.search(c)
            and not re.match(INSTRUCTION, c, re.I)]
    if not kept:                # every clause had lettering: the first one that describes a scene, figures removed
        scenes = [c for c in clauses if not re.match(INSTRUCTION, c, re.I)]
        kept = [LETTERING.sub(" ", re.sub(r"[$€£]?\d[\d.,]*\s*\w{0,7}|\"[^\"]*\"", " ", scenes[0]))] if scenes else []
        if not " ".join(kept).strip():
            return ""
    scene = " ".join(re.sub(r"^(?:then\s+)?(?:show|showing|zoom in on|cut to|match-cut to|close on)\s+", "", c,
                            flags=re.I)
                     for c in kept)
    scene = re.sub(r"\s+", " ", scene).strip(" ,.;:")
    # Only where there is packaging, and only its print: on every shot it turned cereal on a supermarket shelf into
    # brown mailing boxes in a living room.
    return plain_packaging(scene)


PACKAGING = ", minimalist packaging in solid colour blocks with a photo of the food and no lettering at all"


def plain_packaging(scene: str) -> str:
    """Where there is packaging, it is drawn without print (FLUX misspells every brand it invents); applied last, so a
    subject added afterwards ('featuring generic cereal boxes') gets it too."""
    if PACKAGING not in scene and re.search(r"\b(?:box|boxes|packag\w*|product\w*|bottles?|jars?|cans?|bags?|"
                                            r"cartons?|cereal|shelf|shelves|grocery|supermarket|store|shop)\b",
                                            scene, re.I):
        scene = scene.replace(PACKAGING, "") + PACKAGING
    return scene


# ---------------------------------------------------------------- sound

def narrate(shot: Shot, voice: str, speed: float) -> None:
    """Speak the shot one sentence at a time: each sentence's length is known, so captions fall on the words."""
    import numpy as np
    from .voice import tts
    k = tts._engine()
    if k is None:
        raise RuntimeError("The Kokoro voice files are missing (data/models), so I cannot narrate.")
    lang = "en-gb" if voice[:1] == "b" else "en-us"
    pieces, rate = [], 24000
    for sentence in _sentences(shot.narration) or [shot.narration]:
        control.check()
        samples, sr = k.create(sentence, voice=voice, speed=speed, lang=lang)
        samples, rate = np.asarray(samples, dtype=np.float32), int(sr)
        gap = np.zeros(int(sr * SENTENCE_GAP), dtype=np.float32)
        shot.sentences.append((sentence, len(samples) / sr + SENTENCE_GAP))
        pieces += [samples, gap]
    shot.audio = np.concatenate(pieces) if pieces else np.zeros(1, dtype=np.float32)
    shot.seconds = LEAD + len(shot.audio) / rate + TAIL
    shot.seconds = max(shot.seconds, 2.5) + DISSOLVE


def timeline(shots: list[Shot]) -> list[float]:
    """Where each shot starts in the finished video (shots overlap by the dissolve)."""
    starts, t = [], 0.0
    for s in shots:
        starts.append(t)
        t += s.seconds - DISSOLVE
    return starts


def mix_narration(shots: list[Shot], out: Path, sr: int = 24000) -> float:
    import numpy as np
    import soundfile as sf
    starts = timeline(shots)
    total = starts[-1] + shots[-1].seconds
    track = np.zeros(int(total * sr) + sr, dtype=np.float32)
    for s, start in zip(shots, starts):
        at = int((start + LEAD) * sr)
        track[at:at + len(s.audio)] += s.audio
    peak = float(np.max(np.abs(track))) or 1.0
    sf.write(str(out), track / max(peak, 1.0), sr)
    return total


def music_file() -> Path | None:
    """Background music the owner put in the configured folder (none by default: no music is better than bad)."""
    folder = config.get("video.music_folder", "")
    if not folder:
        return None
    files = sorted(p for p in Path(folder).glob("*") if p.suffix.lower() in (".mp3", ".wav", ".m4a", ".ogg"))
    return files[int(time.time()) % len(files)] if files else None


# ---------------------------------------------------------------- pictures

def _font(paths: list[Path], size: int):
    from PIL import ImageFont
    for p in paths:
        if p.is_file():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def card(text: str, out: Path, size: tuple[int, int]) -> None:
    """A clean typographic picture: used when the image server cannot make one."""
    from PIL import Image, ImageDraw
    w, h = size
    im = Image.new("RGB", size, (12, 16, 24))
    d = ImageDraw.Draw(im)
    for y in range(h):                                   # a soft vertical gradient
        c = int(12 + 26 * y / h)
        d.line([(0, y), (w, y)], fill=(c, c + 6, c + 18))
    words = re.sub(r"\s+", " ", text).split()[:14]
    font = _font(FONTS, max(28, w // 22))
    lines, line = [], ""
    for word in words:
        trial = (line + " " + word).strip()
        if d.textlength(trial, font=font) > w * 0.78 and line:
            lines.append(line)
            line = word
        else:
            line = trial
    lines.append(line)
    y = h / 2 - len(lines) * font.size * 0.62
    for ln in lines:
        d.text(((w - d.textlength(ln, font=font)) / 2, y), ln, font=font, fill=(235, 240, 248))
        y += font.size * 1.25
    d.rectangle([w * 0.42, y + 20, w * 0.58, y + 26], fill=(80, 170, 255))
    im.save(out)


def picture(ctx, shot: Shot, index: int, topic: str, folder: Path, size: tuple[int, int], images_ok: list,
            name: str = "") -> None:
    """A FLUX picture for the shot, kept on disk so a rerun does not make it again."""
    target = folder / (name or f"shot{index:03d}.png")
    shot.picture = str(target)
    if target.is_file():
        return
    if images_ok[0]:
        try:
            from . import comfyui
            from PIL import Image
            made = comfyui.generate(ctx, picture_prompt(shot, index, topic), *size)
            with Image.open(made["path"]) as im:
                im.convert("RGB").save(target)
            return
        except control.Cancelled:
            raise
        except Exception as e:  # noqa: BLE001  (one failure means the server is down: stop asking it)
            log.warning("image generation failed; using cards from now on: %s", e)
            images_ok[0] = False
            images_ok.append(str(e)[:200])
    # the chapter name, or the first words spoken: never the stage direction, which is not for viewers
    card(shot.chapter or " ".join(_sentences(shot.narration)[:1]) or topic, target, (size[0] * 2, size[1] * 2))
    shot.card = True


# ---------------------------------------------------------------- captions

def _ass_time(t: float) -> str:
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def _ass_text(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def captions(shots: list[Shot], title: str, out: Path, size: tuple[int, int]) -> None:
    """Burned-in captions, a few words at a time, timed to each sentence's real length; and the opening title."""
    w, h = size
    tall = h > w
    big = int(h * (0.045 if tall else 0.058))
    head = [
        "[Script Info]", "ScriptType: v4.00+", f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 0", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
        "MarginR, MarginV, Encoding",
        f"Style: Cap,Arial,{big},&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,"
        f"{max(3, big // 14)},1,2,{w // 10},{w // 10},{int(h * (0.30 if tall else 0.085))},1",
        f"Style: Title,Impact,{int(big * 1.9)},&H00FFFFFF,&H00FFFFFF,&H00101010,&H64000000,0,0,0,0,100,100,1,0,1,"
        f"{max(4, big // 10)},2,5,{w // 12},{w // 12},0,1",
        # figures: large, set in a dark box at the top (captions are at the bottom), typeset not painted
        f"Style: Fig,Arial,{int(big * (1.15 if tall else 1.25))},&H00FFFFFF,&H00FFFFFF,&HC0141414,&H00000000,"
        f"-1,0,0,0,100,100,1,0,3,{max(14, big // 3)},0,8,{w // 14},{w // 14},{int(h * (0.12 if tall else 0.07))},1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    lines = []
    for shot, start in zip(shots, timeline(shots)):
        if shot.figures:
            begin = start + LEAD + (3.8 if start < 1 else 0.3)          # after the opening title
            end = start + shot.seconds - DISSOLVE
            if end - begin > 1.2:
                lines.append(f"Dialogue: 2,{_ass_time(begin)},{_ass_time(end)},Fig,,0,0,0,,"
                             f"{{\\fad(300,300)}}{_ass_text(figure_line(shot.figures))}")
    if title:
        lines.append(f"Dialogue: 1,{_ass_time(0.4)},{_ass_time(3.6)},Title,,0,0,0,,"
                     f"{{\\fad(400,500)}}{_ass_text(title.upper())}")
    for shot, start in zip(shots, timeline(shots)):
        t = start + LEAD
        for sentence, seconds in shot.sentences:
            words = sentence.split()
            chunks = [" ".join(words[i:i + (5 if tall else 7)]) for i in range(0, len(words), 5 if tall else 7)]
            spoken = seconds - SENTENCE_GAP
            letters = sum(len(c) for c in chunks) or 1
            for c in chunks:
                d = spoken * len(c) / letters
                lines.append(f"Dialogue: 0,{_ass_time(t)},{_ass_time(t + d - 0.02)},Cap,,0,0,0,,{_ass_text(c)}")
                t += d
            t += SENTENCE_GAP
    out.write_text("\n".join(head + lines) + "\n", encoding="utf-8")


def chapters(shots: list[Shot]) -> list[tuple[str, str]]:
    """YouTube chapters: the first at 0:00, at least three, each at least ten seconds long; else none."""
    marks = [(start, s.chapter) for s, start in zip(shots, timeline(shots)) if s.chapter]
    if not marks:
        return []
    marks[0] = (0.0, marks[0][1])
    kept = [m for i, m in enumerate(marks) if i == 0 or m[0] - marks[i - 1][0] >= 10]
    if len(kept) < 3:
        return []
    return [(f"{int(t // 60)}:{int(t % 60):02d}", name) for t, name in kept]


# ---------------------------------------------------------------- ffmpeg

def ffmpeg() -> str:
    found = shutil.which("ffmpeg")
    if found:
        return found
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def run(args: list[str], cwd: Path, what: str) -> None:
    """Run ffmpeg, stoppable by cancel; its own error text on failure."""
    proc = subprocess.Popen([ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args], cwd=str(cwd),
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        while proc.poll() is None:
            control.sleep(0.3)
    except BaseException:
        proc.kill()
        raise
    err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed while {what}: {err.strip()[-600:]}")


MOVES = [  # slow camera moves over a still picture (zoompan expressions)
    ("min(zoom+0.0007,1.15)", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),                   # push in
    ("if(eq(on,0),1.15,max(zoom-0.0007,1.0))", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"),  # pull out
    ("1.12", "(iw-iw/zoom)*on/{n}", "ih/2-(ih/zoom/2)"),                                  # pan right
    ("1.12", "(iw-iw/zoom)*(1-on/{n})", "ih/2-(ih/zoom/2)"),                              # pan left
    ("min(zoom+0.0006,1.14)", "iw/2-(iw/zoom/2)", "(ih-ih/zoom)*0.35"),                   # push in, upper third
]


def render_shot(shot: Shot, index: int, folder: Path, size: tuple[int, int]) -> str:
    w, h = size
    frames = int(round(shot.seconds * FPS))
    z, x, y = MOVES[index % len(MOVES)]
    vf = (f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase:flags=lanczos,crop={w * 2}:{h * 2},"
          f"zoompan=z='{z}':x='{x.format(n=frames)}':y='{y}':d={frames}:s={w}x{h}:fps={FPS},"
          f"format=yuv420p")
    out = f"shot{index:03d}.mp4"
    run(["-i", Path(shot.picture).name, "-vf", vf, "-frames:v", str(frames), "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "18", "-r", str(FPS), out], folder, f"moving picture {index + 1}")
    return out


def join_shots(names: list[str], shots: list[Shot], folder: Path) -> str:
    """Dissolve each shot into the next. Done in groups so one ffmpeg graph never holds dozens of inputs."""
    def chain(group: list[str], lengths: list[float], out: str) -> float:
        if len(group) == 1:
            shutil.copyfile(folder / group[0], folder / out)
            return lengths[0]
        parts, last, offset = [], "[0:v]", 0.0
        for i in range(1, len(group)):
            offset += lengths[i - 1] - DISSOLVE
            tag = f"[v{i}]"
            parts.append(f"{last}[{i}:v]xfade=transition=fade:duration={DISSOLVE}:offset={offset:.3f}{tag}")
            last = tag
        args = [a for n in group for a in ("-i", n)]
        run([*args, "-filter_complex", ";".join(parts), "-map", last, "-c:v", "libx264", "-preset", "veryfast",
             "-crf", "18", "-pix_fmt", "yuv420p", out], folder, "joining shots")
        return offset + lengths[-1]
    lengths = [s.seconds for s in shots]
    names, size = list(names), 12
    round_no = 0
    while len(names) > 1:
        round_no += 1
        merged, merged_len = [], []
        for i in range(0, len(names), size):
            out = f"join{round_no}_{i // size:03d}.mp4"
            merged_len.append(chain(names[i:i + size], lengths[i:i + size], out))
            merged.append(out)
        names, lengths = merged, merged_len
    return names[0]


def finish(video: str, folder: Path, music: Path | None, out: str) -> None:
    """Captions burned in, narration (and ducked music) mixed and brought to YouTube loudness."""
    args = ["-i", video, "-i", "narration.wav"]
    if music:
        args += ["-stream_loop", "-1", "-i", str(music)]
        audio = ("[1:a]asplit=2[vo][key];[2:a]volume=0.22[bed];[bed][key]sidechaincompress=threshold=0.02:ratio=10:"
                 "attack=15:release=450[duck];[vo][duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
                 "loudnorm=I=-14:TP=-1.5:LRA=11[a]")
    else:
        audio = "[1:a]loudnorm=I=-14:TP=-1.5:LRA=11[a]"
    run([*args, "-filter_complex", f"[0:v]ass=captions.ass[v];{audio}", "-map", "[v]", "-map", "[a]",
         "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k",
         "-ar", "48000", "-movflags", "+faststart", "-shortest", out], folder, "adding captions and sound")


def probe(path: Path) -> float:
    """The real length of what was written, read back by decoding it (not trusted from the plan)."""
    proc = subprocess.run([ffmpeg(), "-hide_banner", "-i", str(path)], capture_output=True, text=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", proc.stderr)
    if not m or "Video:" not in proc.stderr or "Audio:" not in proc.stderr:
        raise RuntimeError(f"The finished file {path.name} is not a playable video with sound.")
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])


def thumbnail(ctx, title: str, idea: str, topic: str, folder: Path, tall: bool, images_ok: list) -> Path:
    """1280x720 (or 1080x1920 for a short): a picture with three to five big words of the title on it."""
    from PIL import Image, ImageDraw, ImageFilter
    w, h = (1080, 1920) if tall else (1280, 720)
    base = folder / "thumb_base.png"
    # never the title in the picture: FLUX paints it ("The Box Got Smalre"); the words are set over it below
    fake = Shot(idea or topic, idea or f"{topic or 'one clear subject'}, striking and simple, high contrast")
    picture(ctx, fake, 0, topic, folder, (576, 1024) if tall else (1024, 576), images_ok, base.name)
    with Image.open(base) as src:
        im = src.convert("RGB")
    scale = max(w / im.width, h / im.height)
    im = im.resize((int(im.width * scale) + 1, int(im.height * scale) + 1), Image.LANCZOS)
    im = im.crop(((im.width - w) // 2, (im.height - h) // 2, (im.width - w) // 2 + w, (im.height - h) // 2 + h))
    shade = Image.new("L", (w, h))
    sd = ImageDraw.Draw(shade)
    for x in range(w):                                    # darker on the side the words go
        sd.line([(x, 0), (x, h)], fill=int(170 * max(0.0, 1 - x / (w * 0.75))))
    im = Image.composite(Image.new("RGB", (w, h), (0, 0, 0)), im, shade.filter(ImageFilter.GaussianBlur(8)))
    words = re.sub(r"[^\w\s'’$%-]", "", title).upper().split()
    first = re.split(r"(?<=[.!?:])\s", title.strip())[0]          # "The Box Got Smaller." not "... SMALLER THE"
    words = re.sub(r"[^\w\s'’$%-]", "", first).upper().split() or words
    short = words if len(words) <= 6 else words[:5]
    d = ImageDraw.Draw(im)
    font = _font(TITLE_FONTS, int(h * (0.075 if tall else 0.15)))
    lines, line = [], ""
    for word in short:
        trial = (line + " " + word).strip()
        if d.textlength(trial, font=font) > w * 0.62 and line:
            lines.append(line)
            line = word
        else:
            line = trial
    lines.append(line)
    y = h * 0.5 - len(lines) * font.size * 0.55
    for i, ln in enumerate(lines):
        d.text((w * 0.05, y), ln, font=font, fill=(255, 214, 10) if i == len(lines) - 1 else (255, 255, 255),
               stroke_width=max(4, font.size // 14), stroke_fill=(0, 0, 0))
        y += font.size * 1.08
    out = folder / "thumbnail.png"
    im.save(out)
    return out


# ---------------------------------------------------------------- the whole job

def produce(ctx, script: str, title: str = "", shape: str = "landscape", max_pictures: int = 40) -> dict:
    """Make the video. Returns what was made and where, read back from the files themselves."""
    control.check()
    t0 = time.monotonic()
    found_title, idea, scenes = parse_script(script)
    title = (title or found_title or "Untitled").strip()[:100]
    anchor = subject_of(idea, title)                       # what every picture is about
    if not scenes:
        raise RuntimeError("I found no narration in that script. Give me the words to be spoken.")
    tall = shape == "short"
    size = (576, 1024) if tall else (1024, 576)           # what FLUX makes (multiples of 64)
    frame = (1080, 1920) if tall else (1920, 1080)
    folder = ROOT / slug(title)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "script.txt").write_text(script, encoding="utf-8")
    shots = shots_from(scenes)
    ctx.plan("narrating", "making pictures", "moving pictures", "editing", "thumbnail and description")

    ctx.stage("narrating", f"{len(shots)} shots in {len(scenes)} scenes")
    voice = str(config.get("video.voice", config.get("voice.tts.voice", "bm_george")))
    speed = float(config.get("video.speed", 1.0))
    for i, s in enumerate(shots):
        ctx.progress(f"Narrating shot {i + 1} of {len(shots)}")
        narrate(s, voice, speed)
    total = mix_narration(shots, folder / "narration.wav")

    ctx.stage("making pictures", "FLUX on this PC, one picture per shot")
    images_ok: list = [bool(config.get("video.generate_pictures", True))]
    for i, s in enumerate(shots):
        if i >= max_pictures:                            # past the limit, pictures are reused in turn
            s.picture = shots[i % max_pictures].picture
            continue
        ctx.progress(f"Picture {i + 1} of {min(len(shots), max_pictures)}")
        picture(ctx, s, i, anchor, folder, size, images_ok)

    ctx.stage("moving pictures", "Slow camera moves on every picture")
    names = []
    for i, s in enumerate(shots):
        ctx.progress(f"Shot {i + 1} of {len(shots)}")
        if i >= max_pictures:
            # reused picture: copy it under this shot's name so its move and length are its own
            own = folder / f"shot{i:03d}.png"
            if not own.is_file():
                shutil.copyfile(s.picture, own)
            s.picture = str(own)
        names.append(render_shot(s, i, folder, frame))

    ctx.stage("editing", "Dissolves, captions, title, sound at YouTube loudness")
    joined = join_shots(names, shots, folder)
    captions(shots, title, folder / "captions.ass", frame)
    music = music_file()
    final = folder / ("short.mp4" if tall else "final.mp4")
    finish(joined, folder, music, final.name)
    length = probe(final)
    for p in folder.glob("join*.mp4"):
        p.unlink(missing_ok=True)

    ctx.stage("thumbnail and description")
    thumb = thumbnail(ctx, title, idea, anchor, folder, tall, images_ok)   # the subject, never the title: FLUX paints words
    marks = chapters(shots)
    first = _sentences(scenes[0]["narration"])
    description = "\n".join([
        title, "",
        " ".join(first[:2]), "",
        *([*(f"{t} {name}" for t, name in marks), ""] if marks else []),
        "Narrated with a synthetic voice. Pictures are AI-generated illustrations.",
    ])
    (folder / "description.txt").write_text(description, encoding="utf-8")
    cards = sum(1 for s in shots[:max_pictures] if s.card)
    result = {
        "video": str(final), "length": f"{int(length // 60)} min {int(length % 60)} s", "seconds": round(length, 1),
        "planned_seconds": round(total, 1), "shots": len(shots), "chapters": len(marks), "thumbnail": str(thumb),
        "description": str(folder / "description.txt"), "folder": str(folder), "music": music.name if music else "none",
        "took": f"{int((time.monotonic() - t0) // 60)} min",
    }
    if cards:
        result["note"] = (f"{cards} of {min(len(shots), max_pictures)} pictures are text cards because the image "
                          f"server was unavailable ({images_ok[-1] if len(images_ok) > 1 else 'switched off'}).")
    (folder / "made.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
