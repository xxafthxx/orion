"""Speech to text with faster-whisper (local). The HUD records an utterance and posts it here."""
from __future__ import annotations

import io
import logging
import re
import threading
import time

from .. import config

log = logging.getLogger(__name__)

_model = None
_lock = threading.Lock()

# Whisper tends to invent these on silence or noise.
HALLUCINATIONS = re.compile(
    r"^\W*(thank you( very much)?|thanks( for watching)?|you|bye|okay|ok|so|\.+|subtitles by.*|"
    r"please subscribe.*|i'?m sorry)\W*$", re.I)
# ...but "Okay.", "Thank you." and "Bye." are also what a person really says back to ORION. In a conversation
# (the HUD heard speech and is waiting for an answer) only the phrases nobody says to an assistant are dropped.
CAPTIONS = re.compile(r"^\W*(thanks for watching.*|you|\.+|subtitles by.*|please subscribe.*)\W*$", re.I)


def clean(text: str, answer: bool = False) -> str:
    """The transcript, or '' when it is one of Whisper's inventions. answer = an answer to ORION is expected."""
    text = (text or "").strip()
    return "" if (CAPTIONS if answer else HALLUCINATIONS).match(text) else text


def _get():
    global _model
    with _lock:
        if _model is None:
            from faster_whisper import WhisperModel
            name = config.get("voice.stt.model", "base")
            _model = WhisperModel(name, device=config.get("voice.stt.device", "cpu"),
                                  compute_type=config.get("voice.stt.compute_type", "int8"))
            log.info("Whisper model '%s' loaded", name)
    return _model


def warm() -> None:
    try:
        _get()
    except Exception:  # noqa: BLE001
        log.exception("Could not load the Whisper model")


def transcribe(audio: bytes, answer: bool = False) -> str:
    started = time.monotonic()
    model = _get()
    wake = config.get("voice.wake_word", "orion").capitalize()
    with _lock:
        segments, _ = model.transcribe(
            io.BytesIO(audio), language=config.get("voice.stt.language", "en") or None, beam_size=5,
            vad_filter=True, condition_on_previous_text=False,
            initial_prompt=f"{wake}, open Chrome. {wake}, play some music. {wake}, check the marketing agent. "
                           f"{wake}, ask Claude Code to fix this. Move {wake} to the second monitor.")
        text = " ".join(s.text.strip() for s in segments if s.no_speech_prob < 0.6).strip()
    from .. import reliability
    reliability.record("speech_recognition", elapsed=time.monotonic() - started)
    return clean(text, answer)
