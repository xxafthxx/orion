"""The words of a playlist, written as one piece: what the owner asked for (a story, an opening, dialogue, or none).

13 Dec 2026, the owner: "the dialogue doesn't really make sense, there has to be a bottom line, or some sort of
setting"; "if I tell it one story make it one story, if I tell it only opening lines or dialogues also"; "the
option for no dialogue as well"; "figure out the connection between the emotions". Before, the opening scene and the
lines between tracks were written by two calls that never saw each other, nobody said where we were, nothing ended,
and his "one introductory line from a man" became a three-line exchange led by a woman.

So one writer writes everything a playlist says at once, from a premise and a bottom line, with each line's feeling
answering the line before (`intensity` goes to the acting engine as it is); an editor reads it back as a listener
and the writer revises once; the code checks what is hard (his line count, who speaks, words per line, the ending).

14 Dec 2026, the owner: the first playlist, the reference playlist, is the best; only its second voice (Kokoro
bm_george, ORION's own) and the line "I still owe the night a page" were wrong. So "dialogue", the default, is its
form: a few two-line exchanges, the same two people, one asks and one answers, said plainly with the music under them
(`EXCHANGES`, `check_exchanges`, `exchange_cast`); the answers plain and dry, never poetic.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from urllib.parse import urlsplit

from . import config, music_casting, music_director, music_release_media, music_scene

MODES = ("story", "opening", "dialogue", "none")
MAX_WORDS = 14            # one spoken line between tracks, and in an opening
MAX_BEAT_LINES = 3        # lines at one track change
MAX_OPENING_LINES = 4

# What his words ask for. Checked in this order: "no dialogue" wins over everything.
MODE_WORDS = (
    ("none", r"\b(?:no|without(?: any)?|zero)\s+(?:dialog(?:ue)?s?|voices?|talking|speech|spoken (?:words|lines)|"
             r"lines|scenes?|intro(?:duction)?s?|narration|story)\b|\b(?:instrumental|music) only\b|"
             r"\bjust (?:the )?music\b|\bonly (?:the )?music\b"),
    ("story", r"\b(?:story|storyline|narrative|plot|tale)\b"),
    ("opening", r"\b(?:only|just)\s+(?:an?\s+|one\s+|the\s+)?(?:opening|intro(?:duction|ductory)?)\b|"
                r"\b(?:opening|intro(?:ductory)?) (?:line|scene|words?|sentence|monologue)s?\b|"
                r"\b(?:one|a single|single) (?:line|sentence)\b"),
    ("dialogue", r"\b(?:dialog(?:ue)?s?|conversations?|exchanges?|banter|lines between|between the tracks)\b"),
)
COUNT_WORDS = {"one": 1, "a single": 1, "single": 1, "an": 1, "a": 1, "two": 2, "three": 3, "four": 4}


def mode_of(brief):
    """'story', 'opening', 'dialogue' or 'none' from his words; else the configured default."""
    for mode, words in MODE_WORDS:
        if re.search(words, brief or "", re.I):
            return mode
    default = config.get("music.dialogue_default", "story")
    return default if default in MODES else "story"


def limits_of(brief):
    """Hard requirements in his words: how many opening lines and who says them."""
    text = brief or ""
    found = {}
    count = re.search(r"\b(one|a single|single|two|three|four|an|a)\s+(?:\w+\s+){0,3}?(?:lines?|sentences?)\b",
                      text, re.I)
    if count and re.search(r"intro|open|start|begin|line|sentence", text, re.I):
        found["opening_lines"] = COUNT_WORDS[count[1].lower()]
    speaker = re.search(r"\b(?:by|from|of)\s+(?:an?\s+|the\s+)?(?:\w+[\s-]+){0,4}?"
                        r"(man|male|guy|gentleman|woman|female|lady|narrator)\b|"
                        r"\b(man|male|woman|female|narrator)(?:'s)? voice\b|"
                        r"\b(?:spoken|said|read|narrated|voiced)\s+by\s+(?:an?\s+|the\s+)?(?:\w+[\s-]+){0,4}?"
                        r"(man|male|guy|woman|female|lady|narrator)\b", text, re.I)
    if speaker:
        word = next(group for group in speaker.groups() if group).lower()
        found["speaker"] = ("narrator" if word == "narrator" else
                            "woman" if word in {"woman", "female", "lady"} else "man")
    return found


def gender(row):
    """'man' or 'woman' from how the voice was designed; '' when nothing says."""
    designed = str((row.get("provenance") or {}).get("designed_from", ""))
    said = re.search(r"\b(man|woman|gentleman|lady|girl|boy|male|female)\b", designed, re.I)   # "A tired man in..."
    if said:
        return "woman" if said[1].lower() in {"woman", "lady", "girl", "female"} else "man"
    name = str(row.get("character", ""))
    if re.search(r"\b(lady|dame|widow|heiress|woman)\b", name, re.I):
        return "woman"
    if re.search(r"\b(detective|gentleman|host|chairman|bartender|tough guy|man)\b", name, re.I):
        return "man"
    return ""


def slots(count, mode):
    """The tracks where words may be heard after the opening (track 1): a story ends on the last track."""
    if mode in ("none", "opening") or count < 2:
        return []
    if mode == "dialogue":
        # the reference playlist: an exchange at the start, a third of the way in and three quarters in (tracks 5 and 10 of 12).
        return sorted({int(count * share) + 1 for share in (1 / 3, 3 / 4)} - {1})
    if mode == "story":
        # Up to three steps between the opening and the ending, spread over the playlist, the ending on the last.
        steps = min(count - 2, 3)
        picks = {round(1 + j * (count - 1) / (steps + 1)) for j in range(1, steps + 1)}
        return sorted(pick for pick in picks if 2 <= pick < count) + [count]
    return list(range(2, count + 1))[:3]


SYSTEM = """You write what is heard in a playlist video of {genre} music, like an old picture overheard: \
{mood}. Characters speak at the start of the playlist (the OPENING) and at the start of some later tracks (BEATS); \
in between, only music plays for minutes. A listener hears each beat once, so every line must be clear on its own \
and in what came before.

The request says which MODE:
- "story": ONE story told across the whole playlist. First decide the premise (who wants what, what stands in \
the way) and the bottom line (what the ending lands: a reversal, a confession, a price paid). The OPENING makes \
the setting and the stakes clear within its lines, so a listener knows where we are and what this is about; it \
may start with ONE line by the narrator (place and time, plainly: "Nineteen forty-eight. A hotel above the \
docks."). Each BEAT moves the same story one step (a reveal, a turn, a choice), by the same characters. The LAST \
beat is the ending: it says the bottom line, so the opening makes sense in hindsight.
- "opening": only the OPENING, no beats. It must make sense alone and land a point.
- "dialogue": an OPENING and BEATS that are each a small complete moment (a question and its answer, a line and \
its sting), all in the same place and evening, no plot needed, but none may be a vague mood line.

Emotions: plan them as a chain. Each line's emotion is a reaction to the line before it (a calm question met with \
a guarded answer, a threat met with a smile); a character's feeling changes only because of what was said. In a \
story the intensity rises toward the turn and the ending lands it (quiet or hard, never flat). Give every line \
"emotion" (two to five words the actor reads, like "guarded, a little amused") and "intensity" (0.1 whisper to \
0.9 shout; most lines 0.3 to 0.7).

Rules: at most {words} words per line; at most {opening} lines in the OPENING and {beat} per BEAT. Plain speech \
people would say; specific nouns (a ledger, a key, a name), no fog. No clichés about time, rain, fire, memories or \
the night, no talk about music, no narration of actions, no sound words, no addressing the audience, no real \
people, brands, films or songs, no profanity. Use only the given voice ids. pause_after: seconds, 0.2 to 0.6.
Return JSON only:
{{"title": "...", "premise": "one sentence", "bottom_line": "one sentence", "setting": "one sentence: where and \
when", "ambience": "<one of the ambiences>", "opening": [LINE, ...], "beats": [{{"track": <a given track>, \
"lines": [LINE, ...]}}]}}
LINE = {{"voice": "<id>", "text": "...", "emotion": "...", "intensity": 0.5, "pause_after": 0.4}}"""

EDITOR = """You are the editor of a radio drama. Read the script as a listener who hears it once, with minutes of \
music between the parts. Check: (1) is it clear where we are and what is at stake by the end of the opening; \
(2) does every beat follow from what came before; (3) in a story, does the last beat land the bottom line so the \
opening makes sense; (4) does each line's emotion answer the line before it; (5) is any line vague or a cliché. \
Return JSON only: {"ok": true or false, "problems": ["one short sentence per problem, naming the line"]}"""


EXCHANGES = """You write what two people say in a playlist video of {genre} music: {mood}. It is heard like a \
scene overheard from the next room: one short exchange at the start (the OPENING) and one at each of the given tracks \
(BEATS: exactly one entry per track in tracks_for_beats, none for track 1, which is the OPENING), with minutes of \
music between them.

Every exchange is exactly two lines: first {asker} says something (a question, an offer, a small report), then \
{answerer} answers. Both are in one place on one evening. Decide where and who they are (an office after hours and \
the man who drives the car; a hotel suite and its night porter; a closed club and its owner's oldest friend) and \
keep it. Each exchange is a small complete moment a listener understands at once from the words alone. Together \
they make one quiet thread with a bottom line: the last answer lands it (a small confession, a kindness, what he \
was really waiting for), so the first exchange makes sense in hindsight.

The answers are plain, dry and understated, a little wry: what a tired, decent man would really say. Never poetic: \
no metaphors or riddles (nobody "owes the night a page"), no clichés about time, rain, the night, the city, \
memories, shadows or fire, no talk about music, no sound words, no narration of actions, no addressing the \
audience, no real people, brands, films or songs, no profanity. At most {words} words a line; specific nouns (a \
car, a letter, a key, a name). Use only the two given voice ids. Give each line "emotion" (two to five words the \
actor reads) and "intensity" (0.2 to 0.5: they never raise their voices). pause_after: 0.4.
Return JSON only:
{{"title": "...", "setting": "one sentence: where, when, who the two are", "bottom_line": "one sentence", \
"opening": [LINE, LINE], "beats": [{{"track": <a given track>, "lines": [LINE, LINE]}}]}}
LINE = {{"voice": "<id>", "text": "...", "emotion": "...", "intensity": 0.3, "pause_after": 0.4}}"""

EXCHANGE_EDITOR = """You are the editor of a radio drama. Read these exchanges as a listener who hears each once, \
with minutes of music between them. Check: (1) each exchange is clear on its own: what is said and what the answer \
means; (2) they are the same two people in one place; (3) the last answer lands a bottom line that makes the first \
exchange make sense; (4) no line is poetic, a metaphor, a riddle or a cliché (time, rain, the night, memories). \
Return JSON only: {"ok": true or false, "problems": ["one short sentence per problem, naming the line"]}"""


def exchange_cast():
    """The two voices of the dialogue form: music.exchange.asker, then music.exchange.answerer (approved voices)."""
    ids = [config.get("music.exchange.asker", "first-voice"), config.get("music.exchange.answerer", "")]
    if not all(ids) or ids[0] == ids[1]:
        raise RuntimeError("Set two different voices in config.yaml: music.exchange.asker and answerer.")
    return [music_casting.approved(ident) for ident in ids]


def check_exchanges(script, tracks, cast):
    """The exchanges as the code requires them (each two lines, asker then answerer; one at every given track),
    or ValueError naming what is wrong (sent back to the writer)."""
    ids = {row["id"]: row for row in cast}
    order = [row["id"] for row in cast]

    def exchange(lines, where):
        checked = [_line(line, ids) for line in lines or []]
        if [line["voice"] for line in checked] != order:
            raise ValueError(f"{where} is exactly two lines: {order[0]} says something, then {order[1]} answers")
        return checked

    opening = exchange(script.get("opening"), "the opening")
    given = [beat for beat in script.get("beats") or [] if isinstance(beat, dict)]
    if len(given) < len(tracks):
        raise ValueError(f"one exchange at each of these tracks: {tracks}")
    if sorted(str(beat.get("track")) for beat in given) != [str(track) for track in tracks]:
        # The code places the exchanges. A writer that numbered them its own way (14 Dec 2026: an extra one at
        # track 1, beside the opening) keeps its order; the last ones are kept, so the ending stays the ending.
        given = given[-len(tracks):]
    else:
        given = sorted(given, key=lambda beat: int(beat["track"]))
    beats = [{"track": track, "lines": exchange(beat.get("lines"), f"the exchange at track {track}")}
             for track, beat in zip(tracks, given)]
    if not str(script.get("bottom_line") or "").strip():
        raise ValueError("say the bottom line")
    return opening, beats


def _local():
    endpoint = urlsplit(config.get("llm.host", "http://localhost:11434"))
    if endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError("The story writer requires the local Ollama model.")


def _ask(system, payload, temperature, predict=1400):
    from . import llm
    answer = llm.chat(model=llm.model(), think=False, format="json", keep_alive="30s",
                      messages=[{"role": "system", "content": system},
                                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)}],
                      options=llm.options(temperature=temperature, num_predict=predict, num_ctx=8192))
    return json.loads(answer.message.content or "{}")


def _line(line, ids):
    checked = music_scene._line(line, ids, MAX_WORDS)
    try:
        intensity = float(line.get("intensity"))
    except (TypeError, ValueError):
        intensity = music_scene.intensity_of(checked["emotion"])
    checked["intensity"] = round(min(.95, max(.05, intensity)), 2)
    checked["pause_after"] = min(.8, checked["pause_after"])
    return checked


def check(script, mode, tracks, limits, cast, narrator):
    """The script as the code requires it, or ValueError naming what is wrong (sent back to the writer)."""
    ids = {row["id"]: row for row in cast}
    if narrator:
        ids[narrator["id"]] = narrator
    opening = [_line(line, ids) for line in script.get("opening") or []]
    if not 1 <= len(opening) <= MAX_OPENING_LINES:
        raise ValueError(f"the opening has 1 to {MAX_OPENING_LINES} lines")
    if limits.get("opening_lines") and len(opening) != limits["opening_lines"]:
        raise ValueError(f"the owner asked for exactly {limits['opening_lines']} opening line(s)")
    speaker = limits.get("speaker")
    if speaker:
        wanted = {narrator["id"]} if speaker == "narrator" and narrator else \
            {row["id"] for row in ids.values() if gender(row) == speaker}
        if wanted and any(line["voice"] not in wanted for line in opening):
            raise ValueError(f"the owner asked for the opening to be spoken by a {speaker}: use only {sorted(wanted)}")
    narration = [line for line in opening if narrator and line["voice"] == narrator["id"]]
    if len(narration) > 1 or (narration and opening[0]["voice"] != narrator["id"]):
        raise ValueError("at most one narrator line, and only as the first line of the opening")
    beats, seen = [], set()
    for beat in script.get("beats") or []:
        track = beat.get("track") if isinstance(beat, dict) else None
        if track not in tracks or track in seen:
            raise ValueError(f"beats go at these tracks, once each: {tracks}")
        seen.add(track)
        lines = [_line(line, ids) for line in beat.get("lines") or []]
        if not 1 <= len(lines) <= MAX_BEAT_LINES or any(narrator and line["voice"] == narrator["id"]
                                                        for line in lines):
            raise ValueError(f"a beat has 1 to {MAX_BEAT_LINES} lines by the characters (no narrator)")
        beats.append({"track": track, "lines": lines})
    beats.sort(key=lambda beat: beat["track"])
    if mode == "story" and (not beats or beats[-1]["track"] != tracks[-1]):
        raise ValueError(f"a story ends with a beat at track {tracks[-1]} that lands the bottom line")
    if mode == "story" and len(beats) < min(2, len(tracks)):
        raise ValueError("a story needs at least one beat between the opening and the ending")
    if mode == "story" and not str(script.get("bottom_line") or "").strip():
        raise ValueError("say the bottom line")
    if mode == "opening":
        beats = []
    every = opening + [line for beat in beats for line in beat["lines"]]
    if len(every) > 2 and len({line["intensity"] for line in every}) == 1:
        raise ValueError("every line has the same intensity: let the feelings answer each other")
    return opening, beats


def write(brief, *, count, genre="noir", cast=None, mode=None, progress=lambda text: None):
    """The playlist's words: {"mode", "scene" (the opening, or None), "dialogue" (lines with their track)}."""
    mode = mode or mode_of(brief)
    if mode == "none":
        return {"mode": "none", "scene": None, "dialogue": []}
    _local()
    limits = limits_of(brief)
    tracks = slots(count, mode)
    spec = music_director.GENRES[genre]
    if mode == "dialogue":           # the reference playlist's form: the two voices of the exchanges, no narrator, no ambience
        cast, narrator, limits = list(cast or exchange_cast())[:2], None, {}
        rules = EXCHANGES.format(genre=spec["label"], mood=spec["scene"], words=MAX_WORDS,
                                 asker=cast[0]["id"], answerer=cast[1]["id"])
    else:
        cast = music_scene.cast_for_scene(cast)
        host = [row for row in music_casting.production_cast() if row["character"] == "The Host"]
        # The host narrates: in a story, one line that sets the place; otherwise only when he asks for a narrator.
        narrator = host[0] if host and (mode == "story" or limits.get("speaker") == "narrator") else None
        rules = SYSTEM.format(genre=spec["label"], mood=spec["scene"], words=MAX_WORDS, opening=MAX_OPENING_LINES,
                              beat=MAX_BEAT_LINES)
    request = {"mode": mode, "request": brief[:1500], "tracks_for_beats": tracks, "playlist_tracks": count,
               "characters": [{"id": row["id"], "name": row["character"], "voice": gender(row) or "unknown",
                               "acting": row["direction"]} for row in cast],
               "narrator": {"id": narrator["id"], "use": "at most one line, first in the opening"} if narrator else None,
               "ambiences": [] if mode == "dialogue" else list(music_release_media.AMBIENCES),
               "owner_requirements": {**limits, "note": "these are exact; never add lines he did not ask for"}
               if limits else {}}
    problem, best = "", None
    for attempt in range(4):
        progress("Writing the playlist's words" if not attempt else "Revising the playlist's words")
        try:
            script = _ask(rules, {**request, **({"rejected_because": problem} if problem else {}),
                                  **({"previous": best["script"]} if best and problem else {})}, .8)
            opening, beats = (check_exchanges(script, tracks, cast) if mode == "dialogue"
                              else check(script, mode, tracks, limits, cast, narrator))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            problem = f"Your previous answer was rejected: {exc}. Follow every rule and return the JSON again."
            continue
        best = {"script": script, "opening": opening, "beats": beats}
        if attempt >= 2:
            break
        progress("Reading the words back as a listener")
        try:
            editor = EXCHANGE_EDITOR if mode == "dialogue" else EDITOR
            review = _ask(editor, {"mode": mode, "request": brief[:600], "script": {
                "premise": script.get("premise"), "bottom_line": script.get("bottom_line"),
                "setting": script.get("setting"), "opening": opening, "beats": beats}}, .2, 500)
        except (ValueError, TypeError):
            break
        if review.get("ok") is True or not review.get("problems"):
            break
        problem = "An editor heard it and found: " + " ".join(str(item) for item in review["problems"][:5])[:900]
    if not best:
        raise RuntimeError(f"The local writer did not produce usable words after four tries ({problem[:200]}).")
    script, opening, beats = best["script"], best["opening"], best["beats"]
    names = {row["id"]: row["character"] for row in [*cast, *([narrator] if narrator else [])]}
    ambience = ("" if mode == "dialogue" else
                script.get("ambience") if script.get("ambience") in music_release_media.AMBIENCES else "rain")
    scene = {"id": secrets.token_hex(6), "title": str(script.get("title") or "Untitled")[:80],
             "setting": str(script.get("setting") or "")[:240], "ambience": ambience, "genre": genre,
             "form": "exchange" if len({line["voice"] for line in opening}) > 1 else "thought",
             "brief": brief[:600], "created": time.time(), "mode": mode,
             "premise": str(script.get("premise") or "")[:300], "bottom_line": str(script.get("bottom_line") or "")[:300],
             "lines": [{**line, "character": names[line["voice"]]} for line in opening]}
    dialogue = [{**line, "track": beat["track"], "character": names[line["voice"]]}
                for beat in beats for line in beat["lines"]]
    return {"mode": mode, "scene": scene, "dialogue": dialogue}
