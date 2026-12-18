"""Voice training from the HUD: store the owner's recordings, then train the wake word and the voiceprint.

Recordings stay on this PC in data/voice/samples/<kind>/. Training runs in the background and reports progress
to the HUD as 'voice_training' events; the live listener picks up the new models within a few seconds.
"""
from __future__ import annotations

import io
import logging
import threading
import time
import uuid

import numpy as np

from .. import config
from ..hub import hub

log = logging.getLogger(__name__)
KINDS = ("wake", "speech", "background")
MAX_SECONDS = {"wake": 6, "speech": 15, "background": 65}
_job = {"running": False, "text": "", "stats": None, "error": None}
_lock = threading.Lock()


def samples_dir():
    return config.DATA / "voice" / "samples"


def counts() -> dict:
    return {k: len(list((samples_dir() / k).glob("*.wav"))) for k in KINDS}


def save(kind: str, wav: bytes) -> dict:
    """Validate a 16 kHz mono WAV from the HUD and store it; returns the new counts."""
    import soundfile as sf
    if kind not in KINDS:
        raise ValueError("Unknown sample kind.")
    try:
        audio, sr = sf.read(io.BytesIO(wav), dtype="float32", always_2d=True)
    except Exception as exc:  # noqa: BLE001
        raise ValueError("Not a readable WAV recording.") from exc
    seconds = len(audio) / sr
    if sr != 16000 or audio.shape[1] != 1 or not 0.3 <= seconds <= MAX_SECONDS[kind]:
        raise ValueError(f"Expected 16 kHz mono audio of 0.3 to {MAX_SECONDS[kind]} seconds.")
    if kind != "background" and float(np.abs(audio).max()) < 0.01:
        raise ValueError("That recording is silent; check the microphone and try again.")
    folder = samples_dir() / kind
    folder.mkdir(parents=True, exist_ok=True)
    sf.write(str(folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}.wav"), audio, sr,
             subtype="PCM_16")
    return counts()


def status() -> dict:
    from . import listener
    with _lock:
        job = dict(_job)
    return {"samples": counts(), "job": job, **listener.capabilities()}


def start() -> str:
    c = counts()
    if c["wake"] < 10 or c["background"] < 1:
        raise ValueError("Record at least 10 wake words and one background sample first.")
    with _lock:
        if _job["running"]:
            return "Voice training is already running."
        _job.update(running=True, text="Starting", stats=None, error=None)
    threading.Thread(target=_run, daemon=True, name="orion-voice-training").start()
    return "Voice training started."


def _progress(text: str) -> None:
    with _lock:
        _job["text"] = text
    hub.emit("voice_training", text=text, running=True)
    hub.feed_line("Voice training: " + text)


def enroll_profile(mine: dict, corpus: dict, progress=None) -> dict | None:
    """Voiceprint from the owner's recordings, kept clear of synthetic impostors and ORION's own speaking voice."""
    from . import speaker
    own = config.get("voice.tts.voice", "bm_george")
    impostors = [a for v, a in corpus["neg"] if v != own][:60]
    orion = [a for v, a in corpus["neg"] if v == own][:12]
    return speaker.enroll(mine["speech"] + mine["wake"], impostors, progress=progress or _progress, orion_voice=orion)


def _run() -> None:
    from . import speaker, wakeword
    try:
        stats = {"wake": wakeword.train(progress=_progress)}
        mine = wakeword.recordings()
        corpus = wakeword.synthetic_corpus()
        stats["voice"] = enroll_profile(mine, corpus)
        with _lock:
            _job.update(running=False, text="Done", stats=stats)
        hub.emit("voice_training", text="Done", running=False, stats=stats)
        hub.feed_line("Voice training finished", "ok")
    except Exception as exc:  # noqa: BLE001
        log.exception("Voice training failed")
        with _lock:
            _job.update(running=False, text="Failed", error=str(exc)[:300])
        hub.emit("voice_training", text="Failed: " + str(exc)[:200], running=False, error=True)
        hub.feed_line("Voice training failed: " + str(exc)[:160], "error")
