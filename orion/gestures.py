"""Gestures in ORION's spoken replies: the body acts at the moment the words are said.

The model marks a gesture with a short tag in square brackets right before the words it goes with:

    "[wave] Good evening, sir. Today I want to show you [present] how a rainbow forms. [count] First, ..."

The tags are never shown or spoken. When a sentence goes to speech, each tag in it becomes a cue: the clip to play and
where in the sentence it fell (0..1 of the spoken characters). The HUD times the clip to that point of the sentence's
audio, a little early so the motion lands on the word (ui/js/core3d.js `cueAt`).

Small models also write stage directions such as "*Salutes*" or "*Types on tablet*" however they are told; those are
read the same way, by keyword, and removed, so they are never read out either.
"""
from __future__ import annotations

import re

# tag -> clip (ui/assets/clips or ui/assets/clips/library). Clips that carry him across the stage are left out, and so
# are clips that look wrong on a presenter, each checked frame by frame (26 Nov 2026): "excited" pumps both arms like
# running in place, "explaining-emphasis" shakes the fists at the waist, "counting-to-five" hunches far forward,
# "pointing-gesture" crouches with both hands at the face, "thumbs-up" and "lets-go" lunge, "reaching-out" ends with a
# raised fist, "laughing", "telling-secret" and "disappointed" are long, big pieces of acting. Their tags are still
# understood (the model may use them from earlier replies): mapped to a calmer clip, or "" to drop the gesture.
CUES = {
    "wave": "greeting", "hello": "greeting", "bow": "bow-informal",
    "present": "present-to-side", "offer": "present-both-hands", "here": "present-happy-hand",
    "point": "pointing-gesture-2", "you": "pointing-forward", "behind": "pointing-behind-thumb",
    "count": "present-happy-hand", "explain": "talking-asking", "emphasis": "talking-asking-one-hand",
    "ask": "talking-asking-one-hand", "question": "talking-asking-two-hands", "think": "thinking",
    "nod": "thoughtful-head-nod", "yes": "agreeing", "no": "shaking-head-no", "shrug": "shrugging",
    "more or less": "head-side-to-side", "fair point": "acknowledging", "one more thing": "pointing",
    "dismiss": "dismissing-back-hand", "whatever": "whatever", "surprised": "surprised-finding",
    "relief": "relieved-sigh", "thanks": "thankful", "clap": "clapping", "cheer": "cheering",
    "salute": "salute", "stretch": "arm-stretching",
    # retired: understood, played calmer or not at all
    "excited": "present-happy-hand", "thumbs up": "agreeing", "reach": "present-both-hands",
    "laugh": "", "disappointed": "", "lets go": "", "secret": "",
}
# Stage directions in prose ("*Stretches arms*", "(nods)"): the first keyword found decides. Order matters.
KEYWORDS = [
    (r"salut", "salute"), (r"stretch", "stretch"), (r"\bbow", "bow"), (r"wav|greet|hello", "wave"),
    (r"thumbs?.?up", "thumbs up"), (r"clap|applau", "clap"), (r"cheer|fist", "cheer"), (r"laugh|chuckl", "laugh"),
    (r"shrug", "shrug"), (r"nod", "nod"), (r"shak\w* (?:his |my )?head|head ?shake", "no"), (r"count", "count"),
    (r"behind|over (?:his |my )?shoulder", "behind"), (r"point", "point"), (r"present|gestur|sweep|indicat", "present"),
    (r"offer|open (?:his |my )?(?:hands|palms)|spread", "offer"), (r"think|ponder|chin", "think"),
    (r"excit", "excited"), (r"surpris", "surprised"), (r"sigh|relie", "relief"), (r"thank", "thanks"),
    (r"dismiss|wave (?:it )?(?:off|away)", "dismiss"), (r"lean|explain|hands? mov", "explain"),
]
_NORM = re.compile(r"[^a-z ]+")
_TAG = re.compile(r"\[([^\[\]\n]{1,32})\]")
_STAGE = re.compile(r"(?<![\w*])\*([^*\n]{2,60})\*(?![\w*])|\((?:[A-Za-z][a-z]*s)(?: [^()\n]{0,40})?\)")


def _clip_of(words: str) -> str | None:
    """The clip a tag or stage direction asks for; "" for a known gesture that plays nothing; None when unknown."""
    w = " ".join(_NORM.sub(" ", words.lower().replace("'", "")).split())
    if w in CUES:
        return CUES[w]
    for pattern, cue in KEYWORDS:
        if re.search(pattern, w):
            return CUES[cue]
    return None


def split(text: str) -> tuple[str, list[tuple[int, str]]]:
    """Text without its gesture tags and stage directions, and the cues: (position in the returned text, clip, the tag
    as written).

    A tag that names no known gesture is removed too when it looks like one (one or two plain words), and so is a
    stage direction in asterisks; anything else in brackets is kept as it was written."""
    out, cues, last = [], [], 0
    marks = sorted([(m.start(), m.end(), m.group(1), "tag") for m in _TAG.finditer(text)]
                   + [(m.start(), m.end(), m.group(1) or m.group(0)[1:-1], "star" if m.group(1) else "paren")
                      for m in _STAGE.finditer(text)])
    for start, end, inner, kind in marks:
        if start < last:
            continue
        clip = _clip_of(inner)
        plain = bool(re.fullmatch(r"[A-Za-z' -]{1,32}", inner)) and len(inner.split()) <= 2
        # Without a gesture of its own: a stage direction in asterisks goes (asterisks are never read out anyway), a
        # one- or two-word tag goes (it was meant as a gesture), anything else stays: "(Mars)", "[the first item]".
        if clip is None and not (kind == "star" or (kind == "tag" and plain)):
            continue
        out.append(text[last:start])
        if clip:
            cues.append((sum(len(p) for p in out), clip, inner))
        last = end
    out.append(text[last:])
    clean = "".join(out)
    # removing a tag leaves doubled spaces or a space before punctuation
    fixed, shift, cut = [], 0, []
    tidy = re.sub(r"[ \t]{2,}", " ", clean)
    tidy = re.sub(r" +([,.!?;:])", r"\1", tidy).strip()
    if tidy != clean:
        # map each cue position into the tidied text by matching the text before it
        moved = []
        for pos, clip, tag in cues:
            before = re.sub(r" +([,.!?;:])", r"\1", re.sub(r"[ \t]{2,}", " ", clean[:pos])).lstrip()
            moved.append((min(len(before), len(tidy)), clip, tag))
        cues = moved
    return tidy, cues


def strip(text: str) -> str:
    """The text as it is shown and stored: no gesture tags, no stage directions."""
    return split(text)[0]


def for_speech(piece: str, clean_for_speech) -> tuple[str, list[dict]]:
    """A sentence about to be spoken: (the words to synthesise, cues as {at: 0..1 of the spoken characters, clip, tag})."""
    text, cues = split(piece)
    speech = clean_for_speech(text)
    total = max(1, len(speech))
    out, seen = [], set()
    for pos, clip, tag in cues:
        at = round(min(1.0, len(clean_for_speech(text[:pos])) / total), 3)
        if (at, clip) not in seen:
            seen.add((at, clip)); out.append({"at": at, "clip": clip, "tag": tag.strip()[:40]})
    return speech, out
