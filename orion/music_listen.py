"""ORION listens to its own music before anyone else does.

A local CLAP model (LAION `clap-htsat-unfused`, run by `music_listen_worker.py` in ACE-Step's Python) says how much
each ten-second window sounds like a small jazz band rather than an orchestra, synths or a choir (`style`), and like
a clean studio recording rather than a muddy, distorted or glitchy one (`quality`). The worst window counts as much
as the average: the owner's complaint (7 Dec 2026) was "strange instruments that sometimes play", which an average
hides. The model was downloaded with his go-ahead the same day."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import soundfile

from . import config, control, music

MODEL = config.DATA / "models" / "clap-htsat-unfused"

# What each genre should sound like, in the words CLAP was trained on. Off-style is shared by all genres.
ON_STYLE = {
    "noir": ["a small acoustic jazz combo with piano, upright bass, brushed drums and a saxophone or trumpet",
             "a slow cool jazz ballad from the 1950s"],
    "lofi": ["a lo-fi hip hop beat with jazzy Rhodes piano chords", "a mellow chillhop instrumental with dusty drums"],
    "lounge": ["bossa nova with nylon string guitar, upright bass and soft percussion", "relaxed 1960s lounge jazz"],
}
OFF_STYLE = ["a symphony orchestra with a string section", "an epic cinematic film score",
             "electronic synthesizer music", "a rock band with distorted electric guitars", "a choir singing",
             "a pop song with a singer"]
GOOD = ["a high quality professional studio recording", "clear, warm and well mixed music"]
BAD = ["a low quality muffled recording", "distorted, noisy, clipping audio", "glitchy, artificial sounding music"]


def _softmax(row):
    top = max(row)
    exps = [math.exp(value - top) for value in row]
    total = sum(exps)
    return [value / total for value in exps]


def score(logits, genre):
    """Turn the worker's numbers for one file into the scores ORION keeps (0..1, higher is better)."""
    on = len(ON_STYLE[genre])
    style, quality, off = [], [], []
    for row in logits:
        style_row = _softmax(row[:on + len(OFF_STYLE)])
        style.append(sum(style_row[:on]))
        off.append(max(range(len(OFF_STYLE)), key=lambda i: style_row[on + i]))
        quality_row = _softmax(row[on + len(OFF_STYLE):])
        quality.append(sum(quality_row[:len(GOOD)]))
    worst = min(range(len(style)), key=style.__getitem__)  # "sounds_like" names the worst window's nearest style
    return {"style": round(sum(style) / len(style), 3), "style_worst": round(style[worst], 3),
            "quality": round(sum(quality) / len(quality), 3), "quality_worst": round(min(quality), 3),
            "sounds_like": OFF_STYLE[off[worst]] if style[worst] < .5 else ON_STYLE[genre][0]}


def _dull(scores, gate):
    """Below the gate's optional treble floor. Off by default since 14 Dec 2026: with ACE-Step the extra 8-16 kHz
    is mostly hiss, and the owner's approved album sits at -46 to -55 dB, so a floor picked the noisy takes."""
    floor = gate.get("treble_db")
    return floor is not None and scores.get("treble_db") is not None and scores["treble_db"] < float(floor)


def passes(scores):
    """The gate: a track that sounds off-style anywhere, or poor on the whole, is made again."""
    gate = config.get("music.listen.gate", {}) or {}
    return (scores["style"] >= float(gate.get("style", .6)) and scores["style_worst"] >= float(gate.get("style_worst", .3))
            and scores["quality"] >= float(gate.get("quality", .5)) and not _dull(scores, gate))


def tone(path):
    """How much high end a track has: the 8-16 kHz band against 0.5-1 kHz, in dB per Hz. Commercial recordings sit
    near -20 dB; ACE-Step's dull, boxy takes (7 Dec 2026) measured about -29. CLAP cannot hear this, so it is
    measured directly."""
    size = 8192
    total = np.zeros(size // 2 + 1)
    with soundfile.SoundFile(str(path)) as audio:
        rate = audio.samplerate
        for block in audio.blocks(blocksize=size, dtype="float32", always_2d=True):
            if len(block) == size:
                total += np.abs(np.fft.rfft(block.mean(axis=1) * np.hanning(size))) ** 2
    freqs = np.fft.rfftfreq(size, 1 / rate)
    middle = total[(freqs >= 500) & (freqs < 1000)].mean()
    high = total[(freqs >= 8000) & (freqs < 16000)].mean()
    return round(float(10 * np.log10((high + 1e-20) / (middle + 1e-20))), 1) if middle > 0 else None


def reason(scores):
    """Why a take failed the gate, in words for the track card."""
    gate = config.get("music.listen.gate", {}) or {}
    if scores["style"] < float(gate.get("style", .6)) or scores["style_worst"] < float(gate.get("style_worst", .3)):
        return f"sounded like {scores['sounds_like']} in places"
    if _dull(scores, gate):
        return f"sounded dull ({scores['treble_db']} dB of high end)"
    return "sounded like a poor recording"


def listen(paths, genre="noir", *, windows=6, timeout=300):
    """Score audio files. Returns {path: scores} (or {"error": ...} for a file the worker could not read)."""
    if genre not in ON_STYLE:
        raise ValueError(f"Unknown genre {genre!r}.")
    python = music.INSTALL / ".venv" / "Scripts" / "python.exe"
    if not python.is_file() or not (MODEL / "config.json").is_file():
        raise RuntimeError("The local listener needs ACE-Step's Python and data/models/clap-htsat-unfused.")
    prompts = ON_STYLE[genre] + OFF_STYLE + GOOD + BAD
    request = {"model": str(MODEL), "prompts": prompts, "files": [str(Path(path)) for path in paths],
               "windows": windows, "device": config.get("music.listen.device", "")}
    result = control.run([str(python), str(Path(__file__).with_name("music_listen_worker.py"))],
                         input=json.dumps(request).encode(), timeout=timeout, capture_output=True)
    if result.returncode:
        raise RuntimeError(f"The listener failed: {result.stderr.decode(errors='replace')[-600:]}")
    heard = json.loads(result.stdout)
    return {item["path"]: ({"error": item["error"]} if "error" in item
                           else {**score(item["logits"], genre), "treble_db": tone(item["path"])})
            for item in heard["results"]}
