"""Opening scenes for your music channel: a few seconds of an old picture before the music takes over.

The owner asked for them quick and with weight (7 Dec 2026): one character's thought, a quick exchange of two to
four lines, or a line from an old book or play (`music_quotes`, public domain, credited in the description). The
local model writes it with acting notes, a place (`AMBIENCES`) and a title. `timeline` turns it into release cues,
each line recorded through the take cache in `music_release_media.take`, with the place's sound underneath.
The Scenes page records every scene with all three acting engines (`ENGINES`); the take the owner picks becomes
the acting new playlists use (`preferred_engine`).
"""
import json
from pathlib import Path
import random
import re
import secrets
import tempfile
import time
from urllib.parse import urlsplit

import soundfile

from . import config, llm, music, music_casting, music_director, music_quotes, music_release_media

SYSTEM = """You write the opening moment of a music video in the style of Hollywood pictures from the 1940s to
the 1960s. It is heard, not seen: over the sound of a place, a few seconds of a character, then the music takes over.
It must be SHORT (under fifteen seconds spoken), cinematic and carry weight: a thought that stays with the listener.
The request says which FORM to write:
- "thought": ONE character alone, one or two lines, said to nobody or to someone who does not answer. A confession,
  a realisation, a verdict on people, money, love or what he did. Specific and earned, the way the best lines of
  old crime novels sound: "Everybody in this town owes somebody. I just never thought it would be me." Together at
  most 35 words.
- "exchange": TWO characters, two to four quick lines, at most 12 words each. It cuts in mid-conversation and ends
  on the line that matters: "You came back." / "I left my hat." / "You never wore a hat."
- "quote": a character says one of the given quotes (choose its id; never retype or change it). If the quote has
  two lines, give each to a different character. You may add ONE short answer from another character after it,
  at most 10 words, if that makes it land harder; usually it is stronger alone.
The examples only show the style: never use their words, their objects or their situations.
Rules: no clichés about time, rain, fire, memories or the night ("time is a cruel jeweler"). No narration, stage
directions or sound words in the text, no addressing the audience, no talk about music or the channel, no real
people, films, brands or songs, no profanity. Use the characters' ids. emotion: two to five words of acting
direction (the actor reads it: "quiet, almost amused", "tired, final"). pause_after: seconds, mostly 0.2 to 0.5.
Return JSON only:
{"title": "...", "setting": "one sentence: where and when", "ambience": "<one of the given ambiences>",
 "lines": [{"voice": "<character id>", "text": "...", "emotion": "...", "pause_after": 0.4}]}
For "quote" return instead of "lines": "quote": "<quote id>", "voices": ["<character id per quote line>"],
"emotions": ["<one per quote line>"], "answer": null or {"voice": "...", "text": "...", "emotion": "..."}"""

FORMS = ("thought", "exchange", "quote")
FORM_WORDS = {
    "quote": r"quot|book|novel|poem|play\b|shakespeare|wilde|fitzgerald|gatsby|poe\b|dickens|thoreau|conrad",
    "thought": r"monolog|one person|one voice|alone|by (?:him|her)self|voice.?over|inner|thinking out loud",
    "exchange": r"conversation|dialog|exchange|argu|two of them|between",
}


def form_of(brief, recent=()):
    """The form the request asks for, else a varied pick: never the same form three times running."""
    for form, words in FORM_WORDS.items():
        if re.search(words, brief or "", re.I):
            return form
    recent = list(recent)[:2]
    options = [form for form in FORMS if not (len(recent) == 2 and recent[0] == recent[1] == form)]
    return random.choices(options, [{"thought": 3, "exchange": 4, "quote": 3}[form] for form in options])[0]


def root():
    return music.ROOT / "scenes"


def folder(ident):
    if not re.fullmatch(r"[a-f0-9]{12}", ident):
        raise ValueError("Invalid scene ID.")
    return root() / ident


def list_scenes():
    rows = []
    for path in sorted(root().glob("*/scene.json")):
        row = json.loads(path.read_text(encoding="utf-8"))
        row["preview"] = (path.parent / "preview.wav").is_file()
        row["takes"] = [take for take in ENGINES.values() if (path.parent / f"take-{take}.wav").is_file()]
        rows.append(row)
    return sorted(rows, key=lambda row: row.get("created", 0), reverse=True)


def save(scene):
    target = folder(scene["id"]) / "scene.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = target.with_suffix(".tmp")
    pending.write_text(json.dumps(scene, indent=2, ensure_ascii=False), encoding="utf-8")
    pending.replace(target)


def cast_for_scene(cast=None):
    """The characters a scene may use: the production cast, at most four, one voice per character."""
    rows, seen = [], set()
    pool = cast or music_casting.production_cast()
    actors = [row for row in pool if row["character"] != "The Host"]   # the radio host introduces, never acts
    for row in actors or pool:
        if row["character"] not in seen:
            seen.add(row["character"])
            rows.append(row)
    if not rows:
        raise ValueError("No voice is in the cast yet. Design voices first.")
    return rows[:4]


# Words in a request that name one of the old-movie types. The channel's own name never counts.
CHARACTER_WORDS = {
    "The Detective": r"detective|private eye|gumshoe|investigator|inspector|cop|sleuth",
    "The Lady": r"lady|femme fatale|widow|heiress|woman",
    "The Dame": r"dame|showgirl|screwball|chorus girl",
    "The Tough Guy": r"gangster|tough guy|mobster|hoodlum|thug|racketeer",
    "The Bartender": r"bartender|barman|barkeep",
    "The Chairman": r"chairman|tycoon|banker|mogul|the boss",
    "The Stranger": r"stranger|spy|agent",
    "The Old Friend": r"old friend|old pal|old man",
    "The Gentleman": r"gentleman|leading man",
}


def named_characters(brief):
    """The preset characters a request asks for, in the order it names them."""
    text = re.sub(r"gentleman[’']?s stereo", " ", brief or "", flags=re.I)
    found = []
    for name, words in CHARACTER_WORDS.items():
        match = re.search(rf"\b(?:{words})s?\b", text, re.I)
        if match:
            found.append((match.start(), name))
    return [name for _, name in sorted(found)]


def scene_cast(brief, progress=lambda text: None):
    """The actors for a scene about `brief`. A character the request names but nobody plays yet is designed now
    and joins the cast (the owner's request is the permission; Remove from cast undoes it). Named characters
    play; if fewer than two are named, the rest of the cast fills in."""
    cast = list(music_casting.production_cast())
    playing = {row["character"] for row in cast}
    named = named_characters(brief)
    for name in named:
        if name not in playing:
            progress(f"Casting {name}: designing the voice")
            cast.append(music_casting.design(name))
            playing.add(name)
    chosen = [row for name in named for row in cast if row["character"] == name][:4]
    pool = cast_for_scene(cast)
    for row in pool:
        if len({item["character"] for item in chosen}) >= 2:
            break
        if row["character"] not in {item["character"] for item in chosen}:
            chosen.append(row)
    return cast_for_scene(chosen or pool)


NUMBERS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "           "seventeen eighteen nineteen".split()
TENS = {2: "twenty", 3: "thirty", 4: "forty", 5: "fifty"}


def _words(n):
    return NUMBERS[n] if n < 20 else TENS[n // 10] + ("" if n % 10 == 0 else "-" + NUMBERS[n % 10])


def speakable(text):
    """Clock times as an actor says them ("twelve-oh-five"): voice models read "12:05" as a number."""
    def clock(match):
        hours, minutes = int(match[1]), int(match[2])
        if not 0 <= hours <= 23 or not 0 <= minutes <= 59:
            return match[0]
        spoken = _words(hours % 12 or 12)
        return spoken + (" o'clock" if minutes == 0 else f"-oh-{_words(minutes)}" if minutes < 10
                         else f" {_words(minutes)}")
    return re.sub(r"(?<![\d:])(\d{1,2}):(\d{2})(?![\d:])", clock, text)


def _clean(text):
    return speakable(" ".join(str(text).replace("*", "").split()))


def _line(line, ids, most):
    """One written line, checked: a known voice and at most `most` words."""
    if not isinstance(line, dict) or line.get("voice") not in ids:
        raise ValueError(f"a line for a voice that is not in the scene: {str(line)[:60]}")
    text = _clean(line.get("text", ""))
    if not 1 <= len(text.split()) <= most:
        raise ValueError(f"lines here have 1 to {most} words: {text[:60]}")
    return {"voice": line["voice"], "text": text, "emotion": str(line.get("emotion") or "underplayed")[:80],
            "pause_after": min(1.2, max(.15, float(line.get("pause_after") or .4)))}


def _lines(scene, form, ids):
    """The scene's lines in the form asked for, or ValueError saying what is wrong."""
    if form == "quote":
        if scene.get("quote") not in music_quotes.BY_ID:
            raise ValueError("choose one of the offered quote ids")
        quote = music_quotes.get(scene["quote"])
        voices, emotions = list(scene.get("voices") or []), list(scene.get("emotions") or [])
        if len(voices) < len(quote["lines"]) or any(voice not in ids for voice in voices):
            raise ValueError(f"give every line of the quote a character id ({len(quote['lines'])} needed)")
        if len(quote["lines"]) > 1 and len(set(voices[:2])) < 2 and len(ids) > 1:
            raise ValueError("a two-line quote is said by two different characters")
        lines = [{"voice": voices[i], "text": speakable(text), "pause_after": .45,
                  "emotion": str((emotions[i:i + 1] or ["quiet, certain"])[0] or "quiet, certain")[:80]}
                 for i, text in enumerate(quote["lines"])]
        if scene.get("answer"):
            lines.append(_line(scene["answer"], ids, 10))
        return lines
    lines = [_line(line, ids, 30 if form == "thought" else 12) for line in scene.get("lines") or []]
    speakers = {line["voice"] for line in lines}
    if form == "thought" and not (1 <= len(lines) <= 2 and len(speakers) == 1
                                  and sum(len(line["text"].split()) for line in lines) <= 35):
        raise ValueError("a thought is one character, one or two lines, at most 35 words")
    if form == "exchange" and not (2 <= len(lines) <= 4 and (len(speakers) == 2 or len(ids) == 1)):
        raise ValueError("an exchange is two characters and two to four lines")
    return lines


def write(brief, *, genre="noir", cast=None, form=""):
    """Write a short opening: one character's thought, a quick exchange, or a quote from an old book or play."""
    endpoint = urlsplit(config.get("llm.host", "http://localhost:11434"))
    if endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError("The scene writer requires the local Ollama model.")
    cast = cast_for_scene(cast)
    ids = {row["id"]: row for row in cast}
    earlier = list_scenes()[:30]
    form = form if form in FORMS else form_of(brief, [row.get("form") for row in earlier])
    request = {"form": form, "request": brief[:1500], "mood": music_director.GENRES[genre]["scene"],
               "characters": [{"id": row["id"], "name": row["character"], "acting": row["direction"]} for row in cast],
               "ambiences": list(music_release_media.AMBIENCES),
               "avoid_titles": [row["title"] for row in earlier[:12]]}
    if form == "quote":
        offered = music_quotes.choices([row.get("quote") for row in earlier])
        request["quotes"] = [{"id": row["id"], "lines": row["lines"], "by": row["author"], "mood": row["mood"]}
                             for row in offered]
    problem = ""
    for _ in range(3):
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": json.dumps(request, ensure_ascii=False) + problem}]
        answer = llm.chat(model=llm.model(), think=False, format="json", keep_alive="30s", messages=messages,
                          options=llm.options(temperature=.85, num_predict=700, num_ctx=6144))
        try:
            scene = json.loads(answer.message.content or "{}")
            lines = _lines(scene, form, ids)
            if form == "quote" and scene["quote"] not in {row["id"] for row in offered}:
                raise ValueError("choose one of the offered quote ids")
            if scene.get("ambience") not in music_release_media.AMBIENCES:
                scene["ambience"] = "rain"
            result = {"id": secrets.token_hex(6), "title": str(scene.get("title") or "Untitled")[:80],
                      "setting": str(scene.get("setting") or "")[:240], "ambience": scene["ambience"],
                      "genre": genre, "form": form, "brief": brief[:600], "created": time.time(),
                      "lines": [{**line, "character": ids[line["voice"]]["character"]} for line in lines]}
            if form == "quote":
                result.update(quote=scene["quote"], credit=music_quotes.credit(scene["quote"]))
            return result
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            problem = f"\nYour previous answer was rejected ({exc}). Follow every rule and return the JSON again."
    raise RuntimeError("The local writer did not produce a usable scene after three tries.")


SOFT = r"whisper|quiet|soft|gentle|tender|tired|weary|hushed|barely|sad|resigned|wistful|intimate|low"
HARD = r"angry|sharp|bitter|cold|urgent|accus|threat|snap|furious|cutting|tense|harsh|desperate|mocking|sarcas"


def intensity_of(emotion):
    """How hard to play a line, read from its acting note."""
    if re.search(HARD, emotion or "", re.I):
        return .75
    if re.search(SOFT, emotion or "", re.I):
        return .3
    return .5


ENGINES = {"": "locked", "chatterbox": "chatterbox", "design": "design"}   # acting engine -> take name


def _choice_file():
    return root() / "acting.json"


def preferred_engine():
    """The acting engine of the take the owner last picked on the Scenes page, else the configured one."""
    try:
        engine = json.loads(_choice_file().read_text(encoding="utf-8"))["engine"]
        if engine in ENGINES:
            return engine
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return config.get("music.scene_engine", "")


def choose(ident, engine):
    """The owner picked this take: the scene keeps it and new playlists act the same way."""
    if engine not in ENGINES:
        raise ValueError("Unknown acting engine.")
    path = folder(ident) / "scene.json"
    scene = json.loads(path.read_text(encoding="utf-8"))
    if not (folder(ident) / f"take-{ENGINES[engine]}.wav").is_file():
        raise ValueError("That take has not been recorded.")
    scene["engine"] = engine
    save(scene)
    root().mkdir(parents=True, exist_ok=True)
    _choice_file().write_text(json.dumps({"engine": engine, "scene": ident, "at": time.time()}), encoding="utf-8")
    return scene


def spoken(lines, t, *, processing, engine, limit=None):
    """Cues for lines said back to back from `t` seconds, each played at its own intensity (the writer's, else
    read from its acting note). Lines that would end after `limit` are left out. Returns (cues, time after)."""
    cues, previous = [], None
    for line in lines:
        intensity = line.get("intensity")
        cue = music_release_media.Cue(t, line["text"], line["voice"], line["emotion"], processing, engine=engine,
                                      intensity=float(intensity) if intensity is not None
                                      else intensity_of(line["emotion"]))
        length = soundfile.info(music_release_media.take(cue)[0]).duration
        if limit and t + length > limit:
            break
        cues.append(cue)
        # Takes carry their own lead-in and tail of silence, so the written pause is mostly already there.
        gap = min(line["pause_after"], 1.2) * .6 if line["voice"] != previous else .16
        t += length + max(.16, gap)          # the mixer needs .15 s between lines
        previous = line["voice"]
    return cues, t


def exchange(lines, t, *, gap, processing="classic", limit=None):
    """Cues for one exchange of the dialogue form from `t` seconds: each line said plainly by its voice's own engine,
    the next `gap` seconds after it ends (the reference playlist, 4 Dec 2026: 4.6 to 7.3 s between a question and its answer).
    Lines that would end after `limit` are left out."""
    cues = []
    for line in lines:
        cue = music_release_media.Cue(t, line["text"], line["voice"], line["emotion"], processing,
                                      intensity=float(line.get("intensity") or .4))
        length = soundfile.info(music_release_media.take(cue)[0]).duration
        if limit and t + length > limit:
            break
        cues.append(cue)
        t += length + gap
    return cues


def timeline(scene, start=0.6, *, limit=None, processing=None, engine=None):
    """Cues for a scene starting at `start` seconds: lines back to back with their pauses, ambience underneath.

    Lines that would run past `limit` are left out (a short first track). Returns (cues, end)."""
    processing = processing or config.get("music.scene_processing", "film")
    if engine is None:
        engine = scene["engine"] if scene.get("engine") in ENGINES else preferred_engine()
    cues, t = spoken(scene["lines"], start + 1.2, processing=processing, engine=engine,   # the room comes first
                     limit=limit and limit - 2.5)
    if not cues:
        raise ValueError("The scene does not fit in the first track.")
    end = t + 1.0
    bed = end - start + 2.5             # the place lingers as the music comes up
    if limit:
        bed = min(bed, limit - start - .3)
    cues.append(music_release_media.Cue(start, "", "scene", ambience=scene["ambience"], length=round(bed, 2)))
    return cues, end


def preview(scene, engine=None, name="preview.wav"):
    """Record the scene with one acting engine and lay it over a jazz bed that swells in as the scene ends."""
    from . import music_package, music_voices
    cues, end = timeline(scene, start=.3, engine=engine)
    bed = music_voices.jazz_bed()
    directory = folder(scene["id"])
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as work:
        work = Path(work)
        length = end + 9
        recorded = music_release_media.produce_dialogue(cues, work, length + 1)
        if bed:
            # The music waits under the scene and comes up as it ends, the way a picture cuts to its titles.
            music_package.run(["-nostdin", "-i", str(bed), "-t", f"{length:.2f}", "-af",
                               f"loudnorm=I=-20:LRA=14:TP=-2,volume='if(lt(t,{end - .5:.2f}),0.4,"
                               f"min(1,0.4+(t-{end - .5:.2f})/2.5))':eval=frame,"
                               f"afade=t=out:st={length - 2:.2f}:d=2", "-ar", "48000", "-ac", "2", "bed.wav"],
                              work, "preparing the music under the scene")
        else:
            music_package.run(["-nostdin", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", f"{length:.2f}",
                               "bed.wav"], work, "preparing silence under the scene")
        music_release_media.mix_segment("bed.wav", "mix.wav", recorded, 0, work, music_package.run)
        (work / "mix.wav").replace(directory / name)
    (directory / "stage.txt").unlink(missing_ok=True)
    scene.setdefault("seconds", round(end, 1))
    save(scene)
    return scene


def record_takes(scene, progress=lambda text: None):
    """Record the scene with every acting engine, steadiest first, so the owner can hear them side by side."""
    labels = {"": "the locked voice", "chatterbox": "Chatterbox", "design": "VoiceDesign"}
    failed = {}
    for engine, take in ENGINES.items():
        progress(f"Recording “{scene['title']}” with {labels[engine]}")
        try:
            preview(scene, engine=engine, name=f"take-{take}.wav")
        except Exception as exc:   # one engine failing still leaves the others to hear
            failed[take] = str(exc)[:200]
    scene["failed_takes"] = failed
    save(scene)
    if len(failed) == len(ENGINES):
        raise RuntimeError("No take could be recorded: " + "; ".join(failed.values()))
    return scene
