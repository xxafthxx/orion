"""The owner's voiceprint: who is speaking, so other people, TV and ORION's own voice do not count as the owner.

Enrolment averages voiceprints of the owner's voice-training recordings. The acceptance threshold sits between
the owner's own held-out recordings (leave-one-out) and ~50 synthetic impostor voices, measured, not guessed.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from .. import config
from . import features as F


def profile_path() -> Path:
    return config.DATA / "voice" / "profile.npz"


def load() -> tuple[np.ndarray, float, dict] | None:
    if not profile_path().exists():
        return None
    z = np.load(profile_path())
    return z["embedding"], float(z["threshold"]), json.loads(str(z["stats"]))


def enroll(clips: list[np.ndarray], impostors: list[np.ndarray], progress=lambda text: None,
           orion_voice: list[np.ndarray] | None = None) -> dict | None:
    """Build the profile from the owner's clips; returns stats, or None if there is too little speech."""
    progress("Building your voiceprint")
    prints = [p for p in (F.voiceprint(F.speech_only(c)) for c in clips) if p is not None]
    if len(prints) < 3:
        return None
    prints = np.stack(prints)
    genuine = []
    for i in range(len(prints)):                                  # leave-one-out: honest own-voice scores
        rest = np.delete(prints, i, 0).mean(0)
        genuine.append(float(prints[i] @ (rest / np.linalg.norm(rest))))
    centre = prints.mean(0)
    centre /= np.linalg.norm(centre)
    imp = [p for p in (F.voiceprint(F.speech_only(c)) for c in impostors) if p is not None]
    impostor = [float(p @ centre) for p in imp]
    low = float(np.percentile(genuine, 10))
    high = float(np.percentile(impostor, 99)) if impostor else 0.3
    # ORION's own voice must never pass for the owner (barge-in hears it through the speakers).
    own_voice = [float(p @ centre) for p in (F.voiceprint(F.speech_only(c)) for c in (orion_voice or [])) if p is not None]
    floor = max(own_voice) + 0.1 if own_voice else 0.0
    threshold = float(np.clip(max((low + high) / 2, floor), 0.25, 0.65))
    if threshold >= low:
        progress("Warning: your voice and other voices are close; recognition of your voice may be unreliable")
    stats = {"enrolled": time.strftime("%Y-%m-%d %H:%M"), "clips": len(prints), "threshold": round(threshold, 3),
             "own_low_10pct": round(low, 3), "impostor_high_99pct": round(high, 3),
             "orion_voice_max": round(max(own_voice), 3) if own_voice else None,
             "own_accepted": round(float(np.mean([g >= threshold for g in genuine])), 3),
             "impostors_accepted": round(float(np.mean([s >= threshold for s in impostor])), 3) if impostor else None}
    profile_path().parent.mkdir(parents=True, exist_ok=True)
    tmp = profile_path().with_suffix(".tmp.npz")
    np.savez(tmp, embedding=centre.astype(np.float32), threshold=np.float32(threshold), stats=np.array(json.dumps(stats)))
    tmp.replace(profile_path())
    return stats


def judge(wav: bytes) -> dict | None:
    """Whose voice is a whole utterance? {'voice': owner|other|unknown, 'similarity'}; None without a voiceprint.

    The live listener judges short stretches; this judges everything that is about to be sent, so speech that
    arrives in short phrases (song lyrics, interjections) cannot slip through as 'not judged yet'.
    """
    import io

    import soundfile as sf
    profile = load()
    if profile is None:
        return None
    audio, sr = sf.read(io.BytesIO(wav), dtype="float32", always_2d=True)
    speech = F.speech_only(F.resample(audio.mean(axis=1), sr))
    if len(speech) < F.SR * 0.8:
        return {"voice": "unknown", "similarity": None}    # 'yes', 'stop': too short to judge, not rejected
    vp = F.voiceprint(speech)
    sim = float(vp @ profile[0])
    return {"voice": "owner" if sim >= profile[1] else "other", "similarity": round(sim, 3)}
