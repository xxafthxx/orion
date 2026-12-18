"""Music Studio casting. Conversation TTS has no access to this registry."""
import hashlib
import json
from pathlib import Path
import re
import secrets
import shutil
import threading

import soundfile

from . import config, music, control

# Each preset is a fictional character: `voice` is the timbre Qwen3-TTS VoiceDesign builds once,
# `direction` is how the character acts. Stock Kokoro voices (ORION's own George family) are never auto-cast.
OLD = ("Recorded like a 1940s Hollywood picture: trained stage diction, the clipped mid-Atlantic accent of "
       "classic films, close to a ribbon microphone.")
PERSONAS = {
    "The Gentleman": {"role": "Leading man of a 1946 noir",
        "voice": "A man in his forties with a rich, warm baritone, unhurried and slightly smoky, quietly amused, "
                 "confident without effort. " + OLD,
        "direction": "Warm low-mid voice, intimate delivery, private amusement held back."},
    "The Lady": {"role": "Femme fatale",
        "voice": "A woman in her thirties with a low, velvety alto, composed and faintly husky, every consonant "
                 "precise, slow and certain of her effect on people. " + OLD,
        "direction": "Composed alto, close and unsentimental. Quiet precision with unhurried phrasing."},
    "The Detective": {"role": "Hard-boiled private eye",
        "voice": "A tired man in his forties with a dry, gravelly mid-low American voice, clipped and sardonic, "
                 "speaking quietly late at night after too many cigarettes. " + OLD,
        "direction": "Tired, observant and dry. Subtext in the pause, with no announcer emphasis."},
    "The Chairman": {"role": "Old-money power broker",
        "voice": "A man in his sixties with a deep, measured bass voice, refined patrician accent, very calm and "
                 "cold, every word placed like a chess piece. " + OLD,
        "direction": "Measured low register. Minimal movement; speaks to one person across a table."},
    "The Stranger": {"role": "Spy-film stranger",
        "voice": "A man in his thirties with a soft, slightly breathy tenor and a faint Central European accent, "
                 "polite, guarded and hard to read. " + OLD,
        "direction": "Distant, attentive and reserved. Quiet urgency under a controlled delivery."},
    "The Old Friend": {"role": "Veteran character actor",
        "voice": "A man in his sixties with a weathered, gentle, slightly raspy voice, warm and knowing, the old "
                 "pal who has seen it all before. " + OLD,
        "direction": "Familiar warmth and lightly weathered texture. Speak as if sharing a confidence."},
    "The Host": {"role": "Late-night radio host",
        "voice": "A man in his fifties with a velvet-smooth, deep radio voice, refined British accent, warm and "
                 "confiding, like a 1950s late-night broadcast. " + OLD,
        "direction": "Late-night lounge host. Unhurried, confiding, a smile you can hear."},
    "The Dame": {"role": "Fast-talking screwball heroine",
        "voice": "A woman in her twenties with a bright, quick, witty voice, a sharp New York edge, rapid-fire "
                 "delivery and a laugh hiding under every line, like a 1930s screwball comedy. " + OLD,
        "direction": "Quick, teasing, never sentimental; wins every exchange."},
    "The Tough Guy": {"role": "1930s gangster",
        "voice": "A man in his thirties with a hard, nasal, fast-talking East Coast voice, tough and impatient, "
                 "menace under a grin, like a 1930s gangster picture. " + OLD,
        "direction": "Clipped and cocky; threats said lightly."},
    "The Bartender": {"role": "Barman who hears everything",
        "voice": "A heavyset man in his fifties with a low, gravelly, kindly voice, slow and patient, the "
                 "bartender of a hotel bar in an old movie. " + OLD,
        "direction": "Slow, dry, kind; says more by saying little."},
}
DIRECTIONS = {name: persona["direction"] for name, persona in PERSONAS.items()}
# The cast ORION designs for your music channel when no designed voice is cast yet.
DEFAULT_CAST = ("The Gentleman", "The Lady")
# A neutral but characterful line every designed voice speaks once; its recording becomes the locked identity.
PRINT_LINE = ("Rain again tonight. I kept your table by the window, and the band is playing slow, "
              "the way you always liked it.")
CHARACTERS = tuple(DIRECTIONS)
BACKENDS = ("kokoro", "qwen_design", "qwen_reference", "chatterbox", "chatterbox_turbo")
# Kokoro voices the Studio may cast. Lewis and George made the reference playlist; Daniel, Fable and Onyx were added
# 14 Dec 2026 as candidates for George's part (George is ORION's own voice).
STOCK = ("bm_lewis", "bm_george", "bm_daniel", "bm_fable", "am_michael", "am_onyx")
LOCK = threading.RLock()        # the registry files; never held while a model runs
GPU = threading.Lock()          # one voice model on the 12 GB card at a time
# Nudges that make variants of one description audibly different people rather than near-copies.
VARIATIONS = ("", "A little deeper and slower, with more weight.", "Brighter and a touch younger, crisper diction.",
              "More gravel and breath in the voice, slightly rougher.", "Smoother and more polished, softer attack.",
              "Lighter and quicker, with a dry, wry edge.")
kokoro = None                   # the stock Kokoro engine, loaded on first use


def root():
    return music.ROOT / "casting"


def directory(ident):
    if not re.fullmatch(r"[a-z0-9-]{1,48}", ident):
        raise ValueError("Invalid casting ID.")
    return root() / ident


def read(ident):
    return json.loads((directory(ident) / "voice.json").read_text(encoding="utf-8"))


def save(row):
    target = directory(row["id"]) / "voice.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    pending = target.with_suffix(".tmp")
    pending.write_text(json.dumps(row, indent=2, ensure_ascii=False), encoding="utf-8")
    pending.replace(target)


def list_voices():
    with LOCK:
        return [read(path.parent.name) for path in sorted(root().glob("*/voice.json"))]


def recover():
    """Preserve the first established studio take, without assuming owner approval."""
    with LOCK:
        if (directory("first-voice") / "voice.json").is_file():
            return
        origin = music.ROOT / "60a1b0000000000000000001" / "package"
        if not (origin / "publishing.json").is_file():
            return
        cues = json.loads((origin / "publishing.json").read_text(encoding="utf-8"))["dialogue"]["cues"]
        cue = cues[0]
        if cue.get("voice") != "bm_lewis" or cue.get("stem") != "dialogue-01.wav":
            raise ValueError("First-voice casting provenance did not match the saved first cue.")
        draft("The Old Friend", "kokoro", "Quiet mid-century supporting actor. Underplay; intimate and dry.",
              ident="first-voice", stock="bm_lewis", reference=origin / cue["stem"],
              transcript=cue["text"], authorization="Original ORION synthetic take from the first draft",
              provenance={"release": "the reference playlist", "offset": cue["offset"], "speed": .91})


def valid_character(name):
    """A listed preset or an original character name the owner gave ORION."""
    return name in CHARACTERS or bool(re.fullmatch(r"[A-Za-z][A-Za-z .'’-]{1,39}", name or ""))


def draft(character, backend, direction, *, ident=None, stock=None, reference=None, transcript="",
          authorization="", provenance=None):
    if not valid_character(character) or backend not in BACKENDS or not 1 <= len(direction.strip()) <= 1000:
        raise ValueError("Choose a character name and backend and provide acting direction.")
    if backend == "kokoro" and stock not in STOCK:
        raise ValueError("Choose an explicit Studio stock voice.")
    if backend in ("qwen_reference", "chatterbox", "chatterbox_turbo") and reference is None:
        raise ValueError("This backend requires an authorized reference.")
    if backend == "qwen_reference" and not transcript.strip():
        raise ValueError("Qwen reference synthesis requires the exact reference transcript.")
    if reference is not None and not authorization.strip():
        raise ValueError("Record explicit permission for reference synthesis.")
    ident = ident or secrets.token_hex(10)
    path = directory(ident)
    row = {"id": ident, "character": character, "backend": backend, "direction": direction.strip(),
           "status": "pending", "stock": stock, "transcript": transcript, "authorization": authorization,
           "provenance": provenance or {}, "seed": secrets.randbelow(2**31 - 1)}
    with LOCK:
        if reference is not None:
            reference = Path(reference)
            info = soundfile.info(reference)
            if info.format != "WAV" or not 1 <= info.duration <= 30 or reference.stat().st_size > 16 * 1024**2:
                raise ValueError("Use a WAV reference between one and thirty seconds, up to 16 MiB.")
            path.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(reference, path / "reference.wav")
            row["reference_sha256"] = hashlib.sha256((path / "reference.wav").read_bytes()).hexdigest()
        save(row)
    return row


def designed(row):
    """True for an original voice ORION designed from words: no real person's recording is involved."""
    return bool(row.get("provenance", {}).get("designed_from"))


def production_cast():
    """Approved voices fit for the channel: designed or owner-imported characters, never a stock Kokoro voice."""
    return [row for row in list_voices() if row["status"] == "approved" and row["backend"] != "kokoro"]


def _free_llm():
    """Unload Ollama's models before a voice model starts: the 12B brain (~6 GB) and a voice model (~4 GB) do not
    fit on a 12 GB card together, and the overflow runs in shared memory many times slower. The brain reloads on
    its next request. Off with music.casting.unload_llm: false."""
    if config.get("music.casting.unload_llm", True):
        music.unload_ollama()


def _worker(backend, request):
    python = config.get(f"music.casting.{backend}.python")
    model = config.get(f"music.casting.{backend}.model")
    if not python or not model or not Path(python).is_file() or not Path(model).is_dir():
        raise RuntimeError(f"Configure the local {backend} Python and model paths in music.casting.")
    request = {**request, "backend": backend, "model": model,
               "device": config.get(f"music.casting.{backend}.device", "cuda:0")}
    with GPU:
        _free_llm()
        result = control.run([str(python), str(Path(__file__).with_name("music_casting_worker.py"))],
                             input=json.dumps(request).encode(),
                             timeout=int(config.get("music.casting.timeout_seconds", 480)), capture_output=True)
    if result.returncode:
        raise RuntimeError(f"{backend} failed: {result.stderr.decode(errors='replace')[-600:]}")


def design(character, voice="", direction="", *, cast=True, variation="", progress=lambda text: None):
    """Design an original character voice once with VoiceDesign, then lock it as a clone of that recording.

    VoiceDesign invents a slightly different person on every call, so lines in one release would not sound like
    one actor. The print is spoken once; every later line is cloned from it (Qwen3-TTS Base, ICL), which keeps
    the identity while the text changes. `cast=True` puts the voice straight into the production cast: the
    owner's request is the permission, and Reject in Music Studio takes it out again.
    """
    persona = PERSONAS.get(character, {})
    voice = (voice or persona.get("voice") or "").strip()
    direction = (direction or persona.get("direction") or "Restrained cinematic acting, close to the listener.").strip()
    if not valid_character(character) or not 10 <= len(voice) <= 600:
        raise ValueError("Name the character and describe the voice: age, gender, pitch, texture, accent, pace.")
    from tempfile import TemporaryDirectory
    import time
    root().mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root()) as work:
        take = Path(work) / "print.wav"
        seed = secrets.randbelow(2**31 - 1)
        progress(f"Designing the voice of {character}")
        _worker("qwen_design", {"seed": seed, "text": PRINT_LINE, "output": str(take), "intensity": .4,
                                "emotion": "calm, intimate, in character",
                                "direction": f"{voice} {variation} Speaking in character in a quiet scene: "
                                             f"{direction}".replace("  ", " ")})
        length = soundfile.info(take).duration
        if not 2 <= length <= 30:
            raise RuntimeError(f"The designed voice print was {length:.1f} seconds; expected 2 to 30.")
        row = draft(character, "qwen_reference", direction, reference=take, transcript=PRINT_LINE,
                    ident=f"{re.sub(r'[^a-z0-9]+', '-', character.lower()).strip('-')[:24]}-{secrets.token_hex(4)}",
                    authorization="Original synthetic voice designed by ORION from a written description. "
                                  "No real person's recording.",
                    provenance={"designed_from": voice, "variation": variation, "design_seed": seed})
    row["created"] = time.time()
    if cast:
        row.update(status="approved", cast_by="ORION on the owner's request")
    with LOCK:
        save(row)
    return row


def decision(ident, status):
    if status not in {"approved", "rejected"}:
        raise ValueError("Choose approved or rejected.")
    with LOCK:
        row = read(ident)
        base = directory(ident)
        if status == "approved" and not ((base / "audition.wav").is_file() or (base / "line.wav").is_file() or
                                         ((ident == "first-voice" or designed(row)) and
                                          (base / "reference.wav").is_file())):
            raise ValueError("Record a line with this voice before adding it to the cast.")
        row["status"] = status
        save(row)
        return row


def approved(ident):
    row = read(ident)
    if row["status"] != "approved":
        raise ValueError(f"{row['character']} is awaiting owner casting approval.")
    return row


def synth(ident, text, destination, *, emotion="underplayed", intensity=.45, audition=False, engine=""):
    """Record one line. The model runs outside the registry lock, so the casting page never waits on it.

    `engine` performs the line differently from the voice's own backend: "chatterbox" clones the voice print
    and plays the emotion harder or softer; "design" has VoiceDesign act the line from the character's written
    voice plus the emotion (most expressive, the timbre may drift a little between lines)."""
    global kokoro
    with LOCK:
        row = read(ident) if audition else approved(ident)
    if not 1 <= len(text.strip()) <= 500 or not 0 <= intensity <= 1 or len(emotion) > 160:
        raise ValueError("Use a short line, brief emotion, and intensity from 0 to 1.")
    reference = directory(ident) / "reference.wav"
    if reference.is_file() and hashlib.sha256(reference.read_bytes()).hexdigest() != row["reference_sha256"]:
        raise ValueError("Casting reference changed since registration.")
    if engine == "chatterbox" and reference.is_file():
        _worker("chatterbox", {**row, "text": text, "emotion": emotion, "intensity": intensity,
                               "reference": str(reference), "output": str(destination)})
    elif engine == "design" and designed(row):
        voice = f"{row['provenance']['designed_from']} {row['provenance'].get('variation', '')}".strip()
        _worker("qwen_design", {**row, "text": text, "emotion": emotion, "intensity": intensity,
                                "output": str(destination),
                                "direction": f"{voice} Character: {row['direction']}"})
    elif row["backend"] == "kokoro":
        with GPU:
            if kokoro is None:
                from kokoro_onnx import Kokoro
                kokoro = Kokoro(str(config.MODELS / "kokoro-v1.0.onnx"), str(config.MODELS / "voices-v1.0.bin"))
            stock = row["stock"]
            samples, hz = kokoro.create(text, voice=stock, speed=.91, lang="en-gb" if stock.startswith("b") else "en-us")
        soundfile.write(destination, samples, hz)
    else:
        _worker(row["backend"], {**row, "text": text, "emotion": emotion, "intensity": intensity,
                                 "reference": str(reference), "output": str(destination)})
    if soundfile.info(destination).duration <= 0:
        raise RuntimeError("The casting backend returned empty audio.")
