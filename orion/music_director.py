"""Develop a release plan using Orion's existing local model."""
import json
import math
import re

from . import llm, music

# The channel's genres. ACE-Step follows its caption literally and "conflicting words degrade the output" (its own
# guide), so each genre has a fixed band and style: the director only picks a lead, a feel and a mood, and code
# writes the caption (`caption_for`). `music` is the summary the director reads, `scene` the mood of the spoken
# opening, `label` how the release reads on artwork and in the listing. (Owner, 7 Dec 2026: the first playlists
# "sound almost like an orchestra" with "strange instruments": the director had written "cinematic", "brass
# ensemble" and "dialogue overlay" into the captions.) The style asks for a modern hi-fi recording: "1950s", "warm
# vintage analog" were heard as old-record tone, dull and boxy (measured, 7 Dec 2026; lo-fi keeps its dust on purpose).
GENRES = {
    "noir": {"label": "Executive Noir Jazz",
             "music": "Late-night small-combo jazz: piano, upright bass, brushed drums and one horn, slow swing and "
                      "ballads, restrained and deliberate.",
             "style": "jazz, cool jazz, small combo jazz, acoustic jazz quartet, modern high fidelity studio "
                      "recording, crisp and clear, detailed ride cymbal and brushes, intimate",
             "band": ["upright bass", "brushed jazz drums", "jazz piano"],
             "intro": "jazz piano", "second": ("Piano Solo", "Bass Solo"),
             "leads": {"muted trumpet": "Muted Trumpet Solo", "tenor saxophone": "Saxophone Solo",
                       "alto saxophone": "Saxophone Solo", "piano": "Piano Solo"},
             "feels": ["slow jazz ballad", "medium slow swing", "laid-back walking bass swing", "slow minor blues"],
             "bpm": (56, 112),
             "scene": "a 1940s film noir: rain-lit offices, hotel bars, secrets, money and loyalty"},
    "lofi": {"label": "Lo-fi Jazz Hop",
             "music": "Lo-fi jazz hop: dusty boom-bap drums, Rhodes and piano jazz chords, mellow bass, a short horn "
                      "or guitar motif, vinyl and tape warmth, loopable.",
             "style": "lo-fi hip hop, jazzhop, chillhop, instrumental hip hop beat, jazzy chords, dusty vinyl "
                      "crackle, tape saturation, mellow, relaxed",
             "band": ["boom bap drums", "Rhodes electric piano", "warm mellow bass"],
             "intro": "Rhodes electric piano", "second": ("Keyboard Solo", "Breakdown"),
             "leads": {"muted trumpet": "Trumpet Solo", "tenor saxophone": "Saxophone Solo",
                       "jazz guitar": "Guitar Solo", "Rhodes": "Keyboard Solo", "piano": "Piano Solo"},
             "feels": ["lazy swung beat", "head-nodding boom bap groove", "slow late-night beat"],
             "bpm": (70, 90),
             "scene": "an old black-and-white movie overheard late at night: a quiet diner, a radio studio after "
                      "hours, a train platform, two people saying less than they mean"},
    "lounge": {"label": "Bossa Nova Lounge",
               "music": "Bossa nova and cocktail lounge: nylon-string guitar, upright bass, soft bossa drums, a "
                        "flute, vibraphone or saxophone melody, 1960s hotel-lounge elegance.",
               "style": "bossa nova, lounge jazz, Brazilian jazz, soft and elegant, modern high fidelity studio "
                        "recording, crisp and clear, detailed percussion",
               "band": ["nylon-string acoustic guitar", "upright bass", "soft brushed bossa nova drums"],
               "intro": "nylon-string acoustic guitar", "second": ("Guitar Solo", "Piano Solo"),
               "leads": {"flute": "Flute Solo", "vibraphone": "Vibraphone Solo", "tenor saxophone": "Saxophone Solo",
                         "piano": "Piano Solo"},
               "feels": ["gentle bossa nova", "slow bossa ballad", "light samba jazz"],
               "bpm": (100, 140),
               "scene": "a 1960s jet-set picture: a seaside hotel terrace at dusk, cocktails, a chance meeting, "
                        "charm with a hint of danger"},
}

# Words that pull ACE-Step away from a small band: never let them into a caption.
OFF_STYLE = re.compile(r"\b(?:cinematic\w*|orchestra\w*|symphon\w*|strings?|violins?|violas?|cellos?|contrabass|"
                       r"harps?|choir|choral|vocals?|voices?|singing|ensembles?|sections?|epic|film|movie|score|"
                       r"soundtrack|dialogue|conversation|overlay|spoken|synth\w*|pads?|edm|dubstep|"
                       r"build\w*|intensity|crescendo|swell\w*|dramatic|trailer|sound effects?)\b", re.I)


def caption_for(genre, lead, feel, mood):
    """The ACE-Step caption: the genre's style, the feel, the lead, the band, the mood. Nothing else gets in."""
    spec = GENRES[genre]
    words = [word.strip() for word in re.split(r"[,;/]+", str(mood or "")) if word.strip()]
    mood = ", ".join(word for word in words if not OFF_STYLE.search(word) and len(word) <= 30)[:120]
    return ", ".join(part for part in (spec["style"], feel, f"{lead} melody", *spec["band"], lead, mood,
                                       "instrumental") if part)


# The owner's best playlist so far, "the reference playlist" (approved 7 Dec 2026), was made from captions like
# these: one small combo, a groove, a concrete structure and an ending, in plain sentences. The director writes its
# arrangements the same way; these are its examples (ORION's own captions, not anyone's composition).
EXAMPLES = [
    "Vibraphone, acoustic piano and bowed then plucked upright bass. Restrained minor jazz waltz with brush sweeps "
    "and soft mallet attacks. Eight-bar piano prelude, wide-register vibes melody, then a short bowed bass interlude "
    "and a quiet reprise.",
    "Baritone saxophone, upright bass, dry piano and drummer on brushes. Deliberate minor blues with spare chromatic "
    "passing tones and room between sax phrases. A bass break shifts the texture toward sparse drums and piano before "
    "the final head.",
    "Tenor saxophone and vibraphone in a humid minor bossa nova. Thumbed hollow-body guitar, upright bass, rim clicks "
    "and whispers of brushed cymbal. Rhythmic tension comes from staggered sax entries and vibraphone anticipation. "
    "End on an unforced add-nine chord.",
]
# Colours a small combo may add beside its band and lead (the reference playlist used every one of these).
COLOURS = {"noir": ["flugelhorn", "bass clarinet", "baritone saxophone", "soprano saxophone", "vibraphone",
                    "hollow-body jazz guitar", "nylon-string guitar", "accordion", "Harmon-muted trumpet"],
           "lounge": ["flute", "vibraphone", "tenor saxophone", "flugelhorn", "acoustic piano", "hollow-body guitar"],
           "lofi": []}
SOUND = {"noir": "Small acoustic jazz combo, close-miked, clear acoustic detail.",
         "lounge": "Small acoustic bossa nova combo, close-miked, clear acoustic detail."}
CLOSING = "Original, instrumental only, no singing or spoken parts."


def arrangement_of(text):
    """The director's arrangement, sentence by sentence, without anything that pulls toward an orchestra, a film
    score or a singer. Empty when too little is left to be worth using."""
    sentences = [part.strip() for part in re.split(r"(?<=[.!?])\s+", " ".join(str(text or "").split())) if part.strip()]
    kept = " ".join(sentence for sentence in sentences if not OFF_STYLE.search(sentence))[:480].strip()
    return kept if len(kept) >= 60 else ""


def caption_from(genre, arrangement):
    """A the reference playlist caption: the arrangement and the closing rule, nothing more. The combo-sound sentence (SOUND, added
    7 Dec 2026) was never in the reference playlist's captions. ACE-Step reads the caption as written (with bpm, key and length
    given it skips its own rewording).
    SOUND still names the genres whose tracks get a written arrangement."""
    return f"{arrangement} {CLOSING}"


def lyrics_for(genre, lead):
    """Structure tags for an instrumental: the head, one solo, the head again. They name only the band's own
    instruments, so the arrangement cannot wander to anything else."""
    spec = GENRES[genre]
    solo = spec["leads"][lead]
    second = spec["second"][0] if spec["second"][0] != solo else spec["second"][1]
    return (f"[Intro - {spec['intro']}]\n\n[Instrumental - {lead} melody]\n\n[{solo}]\n\n[{second}]\n\n"
            f"[Instrumental - {lead} melody]\n\n[Outro - fade out]")


def genre_of(text):
    """Pick the genre a request names; noir is the channel's default."""
    if re.search(r"lo-?fi|jazz ?hop|chill ?hop|study beats?", text or "", re.I):
        return "lofi"
    if re.search(r"bossa|lounge|cocktail|samba|latin", text or "", re.I):
        return "lounge"
    return "noir"


SYSTEM = """You direct original instrumental albums for your music channel.
Sound with Distinction. The genre, its band and what you may choose are given in the request; follow them exactly.
Return JSON only, an object with concept, listening_occasion, visual_direction and tracks.
Each track has: title (original), lead (exactly one of the given leads), feel (exactly one of the given feels),
mood (two to four plain adjectives, e.g. "melancholic, smoky, unhurried"), bpm (integer inside the given range),
key (such as C minor or F# major), and arrangement.
The arrangement is two to four plain sentences in the manner of the given examples: the combo (the band, the lead,
at most one of the given colours), the groove, a concrete structure (what opens, who answers, a break or interlude,
how the theme returns) and how it ends. Only those instruments: never strings, an orchestra, a choir, singing,
synthesizers, film music or anything cinematic or epic.
Vary lead, colour, feel, key, bpm and structure across the album so every track is distinct. Do not copy artists,
compositions or the examples' own words."""


def normalize_key(value):
    match = re.fullmatch(r"([A-Ga-g])([#b♯♭]?)[ ]*(.*)", str(value).strip())
    if not match:
        return ""
    root, accidental, mode = match.groups()
    mode = mode.lower()
    if mode.startswith(("minor", "min")) or re.fullmatch(r"m[0-9]*(?:add[0-9]+)?", mode):
        scale = "minor"
    elif mode in {"", "major", "maj"} or mode.startswith("maj"):
        scale = "major"
    else:
        return ""
    return f"{root.upper()}{accidental.replace('♭', 'b').replace('♯', '#')} {scale}"


def plan(brief, minutes, *, count=None, genre="noir"):
    if not math.isfinite(minutes) or not 1 / 6 <= minutes <= 180:
        raise ValueError("Choose 10 seconds to 180 minutes.")
    spec = GENRES[genre]
    count = count or max(1, math.ceil(minutes / 5))
    tracks = []
    direction = {}
    while len(tracks) < count:
        batch_size = min(7, count - len(tracks))
        request = {"genre": spec["label"], "genre_sound": spec["music"], "band": spec["band"],
                   "leads": list(spec["leads"]), "colours": COLOURS[genre], "feels": spec["feels"],
                   "bpm_range": spec["bpm"], "examples": EXAMPLES if genre in SOUND else [],
                   "brief": brief[:3000], "total_minutes": minutes, "total_tracks": count,
                   "first_track_number": len(tracks) + 1, "tracks_in_this_batch": batch_size,
                   "prior_direction": direction,
                   "prior_tracks": [{key: track[key] for key in ("title", "lead", "feel", "key")} for track in tracks]}
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": json.dumps(request, ensure_ascii=False)}]
        response = llm.chat(model=llm.model(), think=False, format="json", messages=messages,
                            keep_alive="15s" if len(tracks) + batch_size == count else "2m",
                            options=llm.options(temperature=.6, num_predict=3200,
                                                num_ctx=min(8192, int(music.config.get("llm.num_ctx", 8192)))))
        plan = json.loads(response.message.content or "{}")
        batch = plan.pop("tracks")
        if not isinstance(batch, list) or len(batch) != batch_size:
            raise ValueError(f"The local music director must supply {batch_size} tracks in this planning batch.")
        if not direction:
            direction = {field: str(plan.get(field, ""))[:500]
                         for field in ("concept", "listening_occasion", "visual_direction")}
        for i, track in enumerate(batch):
            title = str(track.get("title") or "").strip()
            # A lead or feel outside the band is replaced, never passed on: the band is the point.
            lead = next((name for name in spec["leads"] if name.lower() == str(track.get("lead", "")).strip().lower()),
                        list(spec["leads"])[(len(tracks) + i) % len(spec["leads"])])
            feel = next((name for name in spec["feels"] if name.lower() == str(track.get("feel", "")).strip().lower()),
                        spec["feels"][(len(tracks) + i) % len(spec["feels"])])
            try:
                bpm = min(spec["bpm"][1], max(spec["bpm"][0], int(track.get("bpm") or 0)))
            except (TypeError, ValueError):
                bpm = sum(spec["bpm"]) // 2
            if not title:
                raise ValueError("The local music director returned a track without a title.")
            arrangement = arrangement_of(track.get("arrangement")) if genre in SOUND else ""
            tracks.append({"title": title[:120], "lead": lead, "feel": feel, "bpm": bpm,
                           "key": normalize_key(track.get("key", "")), "time_signature": "4",
                           "arrangement": arrangement,
                           # A written arrangement carries the structure, as on the reference playlist; tags are the fallback.
                           "caption": caption_from(genre, arrangement) if arrangement
                           else caption_for(genre, lead, feel, track.get("mood")),
                           "lyrics": "[Instrumental]" if arrangement else lyrics_for(genre, lead)})
    if len({track["title"].casefold() for track in tracks}) != len(tracks):
        raise ValueError("The local director repeated track titles.")
    return direction, tracks


def queue(brief, title, minutes, *, auto_package=False):
    title = title.strip()[:120]
    if not title or not brief.strip():
        raise ValueError("An album title and musical concept are required.")
    genre = genre_of(brief + " " + title)
    direction, tracks = plan(brief, minutes, genre=genre)
    if len({track["title"].casefold() for track in tracks}) != len(tracks):
        raise ValueError("The music director returned repeated track titles. Revise the concept and try again.")
    seconds, remainder = divmod(round(minutes * 60), len(tracks))
    album = music.secrets.token_hex(12)
    with music.LOCK:
        jobs = []
        for i, track in enumerate(tracks):
            job = music.enqueue(track["title"], track["caption"], seconds + (i < remainder), album=album,
                                sequence=i + 1, bpm=track["bpm"], key=track["key"], lyrics=track["lyrics"],
                                time_signature=track["time_signature"], genre=genre)
            jobs.append(music.checkpoint(job["id"], album_title=title, direction=direction, auto_package=auto_package))
    return jobs
