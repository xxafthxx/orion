"""Text to speech with Kokoro (local, ONNX, CPU). Sentences are synthesised in order on a worker thread and
sent to the HUD as audio URLs, so ORION starts talking before the whole answer is written."""
from __future__ import annotations

import logging
import queue
import threading
import time
import uuid

from .. import config
from ..config import MODELS, TTS_DIR
from ..hub import hub

log = logging.getLogger(__name__)

_q: queue.Queue = queue.Queue()
_gen = [0]                 # bumped on cancel so queued sentences from an interrupted reply are dropped
_kokoro = None
_lock = threading.Lock()
available = True
_working = [False]         # the worker is synthesising a sentence right now


def pending() -> int:
    """Sentences not yet sent to the HUD. With it the HUD knows when ORION has really finished talking and can
    open the microphone at once, instead of waiting to see whether another sentence turns up."""
    return _q.qsize() + int(_working[0])


def _engine():
    global _kokoro, available
    with _lock:
        if _kokoro is None and available:
            model, voices = MODELS / "kokoro-v1.0.onnx", MODELS / "voices-v1.0.bin"
            if not model.exists() or not voices.exists():
                available = False
                log.warning("Kokoro model files missing in %s; the HUD falls back to the browser voice.", MODELS)
                return None
            from kokoro_onnx import Kokoro
            _kokoro = Kokoro(str(model), str(voices))
    return _kokoro


def synth(text: str, *, voice: str | None = None, speed: float | None = None) -> str | None:
    """Text -> wav file in data/tts; returns the file name."""
    k = _engine()
    if k is None:
        return None
    import soundfile as sf
    voice = voice or config.get("voice.tts.voice", "bm_george")
    speed = float(config.get("voice.tts.speed", 1.05)) if speed is None else speed
    lang = "en-gb" if voice[:1] == "b" else "en-us"
    samples, sr = k.create(text, voice=voice, speed=speed, lang=lang)
    name = f"{uuid.uuid4().hex[:12]}.wav"
    sf.write(str(TTS_DIR / name), samples, sr)
    return name


def speak(text: str, reply_id: str = "", cues: list | None = None) -> None:
    """Queue a sentence. cues = gestures timed in it ({at: 0..1 of the spoken text, clip}, orion/gestures.py); a
    piece with cues and no words (a tag at the very end of a reply) is still sent, so its gesture plays."""
    if (text and any(ch.isalnum() for ch in text)) or cues:
        _q.put((_gen[0], text if any(ch.isalnum() for ch in text or "") else "", reply_id, cues or []))


def cancel() -> None:
    _gen[0] += 1


def _worker() -> None:
    while True:
        gen, text, rid, cues = _q.get()
        if gen != _gen[0]:
            continue
        _working[0] = True
        try:
            started = time.monotonic()
            name = synth(text) if text else None
        except Exception:  # noqa: BLE001
            log.exception("TTS failed")
            name = None
        finally:
            _working[0] = False
        from .. import reliability
        if text:
            reliability.record("speech_synthesis", elapsed=time.monotonic() - started,
                               status="ok" if name else "browser_fallback")
        if gen != _gen[0]:
            continue
        more = _q.qsize()                                   # sentences still to come after this one
        if name:
            hub.emit("speak", url=f"/tts/{name}", text=text, id=rid, cues=cues, more=more)
        else:
            hub.emit("speak", url="", text=text, id=rid, cues=cues, more=more)   # HUD uses the browser voice instead


def start() -> None:
    TTS_DIR.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - 3600
    for f in TTS_DIR.glob("*.wav"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass
    threading.Thread(target=_worker, daemon=True, name="orion-tts").start()
