"""Soundtracks for the videos: a music bed plus sound effects timed to the animation.

Music: a random track from brands/<slug>/music/ (your own royalty-free tracks) if there are any,
otherwise a calm bed generated here from scratch (no licensing questions).
Effects (also generated here): a whoosh for the wipe, soft pops when list items appear,
a gentle swell at scene changes, and a chime for the end card.
"""
from __future__ import annotations

import logging
import random
import subprocess
import wave
from pathlib import Path

import numpy as np

from .render import ffmpeg_exe

log = logging.getLogger(__name__)
SR = 44100
MUSIC_EXT = (".mp3", ".wav", ".m4a", ".ogg", ".flac")


def midi(n: float) -> float:
    return 440.0 * 2 ** ((n - 69) / 12)


def _env(n: int, attack: float, release: float) -> np.ndarray:
    a, r = max(1, int(attack * SR)), max(1, int(release * SR))
    e = np.ones(n)
    e[:min(a, n)] = np.linspace(0, 1, min(a, n))
    if r < n:
        e[-r:] *= np.linspace(1, 0, r)
    return e


def _reverb(x: np.ndarray, seconds: float = 2.2, wet: float = 0.28, seed: int = 1) -> np.ndarray:
    """Convolution with a decaying-noise impulse response (stereo, fast via FFT)."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    out = np.zeros((x.shape[0] + n - 1, 2))
    for ch in range(2):
        ir = rng.standard_normal(n) * np.exp(-t * 3.2)
        ir = np.convolve(ir, np.ones(8) / 8, mode="same")       # darker tail
        ir /= np.sqrt(np.sum(ir ** 2))
        size = 1 << int(np.ceil(np.log2(x.shape[0] + n)))
        y = np.fft.irfft(np.fft.rfft(x[:, ch], size) * np.fft.rfft(ir, size), size)[: x.shape[0] + n - 1]
        out[:, ch] = y
    dry = np.zeros_like(out)
    dry[: x.shape[0]] = x
    return (dry * (1 - wet) + out * wet)[: x.shape[0]]


def _lowpass(x: np.ndarray, cutoff: float) -> np.ndarray:
    size = 1 << int(np.ceil(np.log2(len(x))))
    f = np.fft.rfftfreq(size, 1 / SR)
    h = 1 / np.sqrt(1 + (f / cutoff) ** 4)
    return np.fft.irfft(np.fft.rfft(x, size) * h, size)[: len(x)]


# ---- generated music bed --------------------------------------------------------------

PROGRESSIONS = [
    # (root notes in MIDI for each bar, chord tones as intervals) - soft major / lydian moods
    [(48, [0, 7, 11, 16]), (45, [0, 7, 10, 15]), (41, [0, 7, 11, 16]), (43, [0, 7, 9, 14])],   # Cmaj7 Am7 Fmaj7 G6/9
    [(41, [0, 7, 11, 16]), (43, [0, 7, 10, 14]), (45, [0, 7, 10, 15]), (40, [0, 7, 10, 15])],  # Fmaj7 G9 Am7 Em7
    [(50, [0, 7, 10, 15]), (46, [0, 7, 11, 16]), (41, [0, 7, 11, 16]), (48, [0, 7, 9, 14])],   # Dm7 Bbmaj7 Fmaj7 C6/9
]


def music_bed(duration: float, seed: int = 0, bpm: float = 92) -> np.ndarray:
    rng = random.Random(seed)
    prog = PROGRESSIONS[seed % len(PROGRESSIONS)]
    n = int(duration * SR) + SR
    out = np.zeros((n, 2))
    beat = 60 / bpm
    bar = beat * 4
    t_all = np.arange(n) / SR
    bars = int(np.ceil(duration / bar)) + 1
    for b in range(bars):
        root, ivs = prog[b % len(prog)]
        start = int(b * bar * SR)
        length = int((bar + 0.9) * SR)
        if start >= n:
            break
        length = min(length, n - start)
        tt = np.arange(length) / SR
        # pad: detuned soft tones, slow attack
        pad = np.zeros(length)
        for iv in ivs:
            f = midi(root + 12 + iv)
            for det in (-0.004, 0.0, 0.0045):
                ph = rng.random() * 6.28
                pad += np.sin(2 * np.pi * f * (1 + det) * tt + ph) + 0.18 * np.sin(4 * np.pi * f * (1 + det) * tt + ph)
        pad *= _env(length, 0.9, 1.1) * 0.035
        # sub bass on beats 1 and 3
        bass = np.zeros(length)
        for k in (0, 2):
            s = int(k * beat * SR)
            if s < length:
                seg = np.arange(length - s) / SR
                bass[s:] += np.sin(2 * np.pi * midi(root) * seg) * np.exp(-seg * 2.2) * 0.16
        # pluck arpeggio in eighths
        arp = np.zeros(length)
        notes = [root + 24 + iv for iv in ivs] + [root + 36 + ivs[1]]
        for k in range(8):
            s = int(k * beat / 2 * SR)
            if s >= length or rng.random() < 0.18:
                continue
            f = midi(notes[(k * 3 + b) % len(notes)])
            seg = np.arange(min(length - s, int(1.2 * SR))) / SR
            tone = (np.sin(2 * np.pi * f * seg) + 0.25 * np.sin(4 * np.pi * f * seg)) * np.exp(-seg * 5.5)
            arp[s:s + len(seg)] += tone * (0.04 + 0.015 * rng.random())
        mono_l = pad + bass + arp * 0.8
        mono_r = pad + bass * 0.95 + arp * 1.15
        out[start:start + length, 0] += mono_l
        out[start:start + length, 1] += mono_r
    # soft shaker on off-beats for a little movement
    noise = np.random.default_rng(seed).standard_normal(n)
    hat = np.zeros(n)
    for k in range(int(duration / (beat / 2)) + 2):
        if k % 2 == 1:
            s = int(k * beat / 2 * SR)
            seg = min(n - s, int(0.08 * SR))
            if seg > 0:
                hat[s:s + seg] += noise[s:s + seg] * np.exp(-np.arange(seg) / SR * 60) * 0.012
    hat = hat - _lowpass(hat, 5000)                   # keep only the airy top
    out[:, 0] += hat * 0.8
    out[:, 1] += hat
    out[:, 0] = _lowpass(out[:, 0], 6000)
    out[:, 1] = _lowpass(out[:, 1], 6000)
    out = _reverb(out, seed=seed)
    return out[: int(duration * SR)]


# ---- sound effects --------------------------------------------------------------------

def _pan(mono: np.ndarray, pan: np.ndarray | float) -> np.ndarray:
    """pan -1 (left) .. 1 (right), constant power."""
    p = (np.asarray(pan) + 1) * np.pi / 4
    return np.stack([mono * np.cos(p), mono * np.sin(p)], axis=1)


def sfx_whoosh(length: float = 1.2, pan_from: float = 0.7, pan_to: float = -0.7, level: float = 0.5) -> np.ndarray:
    n = int(length * SR)
    t = np.linspace(0, 1, n)
    noise = np.random.default_rng(7).standard_normal(n)
    # sweep a band of noise up then down (sum of filtered bands crossfaded over time)
    lo, mid, hi = _lowpass(noise, 500), _lowpass(noise, 1600), _lowpass(noise, 4200)
    shape = np.sin(np.pi * t) ** 1.6
    bright = np.sin(np.pi * np.clip(t * 1.1, 0, 1))
    mono = (lo * (1 - bright) + mid * bright * 0.8 + (hi - mid) * bright ** 3 * 0.35) * shape
    mono /= np.max(np.abs(mono)) + 1e-9
    return _pan(mono * level, pan_from + (pan_to - pan_from) * t)


def sfx_pop(freq: float = 1250, level: float = 0.42) -> np.ndarray:
    n = int(0.18 * SR)
    t = np.arange(n) / SR
    f = freq * (1 + 0.5 * np.exp(-t * 60))            # quick downward blip
    phase = 2 * np.pi * np.cumsum(f) / SR
    mono = (np.sin(phase) + 0.2 * np.sin(2 * phase)) * np.exp(-t * 28) * _env(n, 0.003, 0.02)
    return _pan(mono * level, 0.0)


def sfx_swell(length: float = 0.9, level: float = 0.16) -> np.ndarray:
    n = int(length * SR)
    t = np.linspace(0, 1, n)
    noise = _lowpass(np.random.default_rng(3).standard_normal(n), 900)
    mono = noise / (np.max(np.abs(noise)) + 1e-9) * np.sin(np.pi * t) ** 2
    return _pan(mono * level, 0.0)


def sfx_chime(level: float = 0.22) -> np.ndarray:
    n = int(2.4 * SR)
    t = np.arange(n) / SR
    mono = np.zeros(n)
    for delay, note in ((0.0, 84), (0.12, 91)):          # C6 then G6
        s = int(delay * SR)
        tt = t[: n - s]
        f = midi(note)
        bell = sum(a * np.sin(2 * np.pi * f * m * tt) * np.exp(-tt * d)
                   for m, a, d in ((1, 1.0, 2.2), (2.76, 0.35, 4.5), (5.4, 0.12, 8)))
        mono[s:] += bell
    mono /= np.max(np.abs(mono)) + 1e-9
    return _pan(mono * level, 0.0)


SFX = {"whoosh": sfx_whoosh, "pop": sfx_pop, "swell": sfx_swell, "chime": sfx_chime}


def _place(track: np.ndarray, clip: np.ndarray, at: float) -> None:
    s = int(at * SR)
    if s >= track.shape[0]:
        return
    e = min(track.shape[0], s + clip.shape[0])
    track[s:e] += clip[: e - s]


def effects_track(duration: float, events: list[dict]) -> np.ndarray:
    track = np.zeros((int(duration * SR), 2))
    for i, ev in enumerate(events):
        kind = ev["sfx"]
        if kind == "pop":
            clip = sfx_pop(freq=ev.get("freq", 1180 + 90 * (i % 4)))
        elif kind == "whoosh":
            clip = sfx_whoosh(length=ev.get("length", 1.2), pan_from=ev.get("pan_from", 0.7), pan_to=ev.get("pan_to", -0.7))
        else:
            clip = SFX[kind]()
        _place(track, clip, max(0.0, ev["t"] - ev.get("lead", 0.0)))
    return track


# ---- mixing ----
# Final loudness: about -15 LUFS integrated, -1.5 dB true peak (social video standard).-----------------------------------------------------------------------

def _write_wav(path: Path, x: np.ndarray) -> None:
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def pick_track(music_dir: Path | None, seed: int) -> Path | None:
    if not music_dir or not music_dir.is_dir():
        return None
    tracks = sorted(p for p in music_dir.iterdir() if p.suffix.lower() in MUSIC_EXT)
    return tracks[seed % len(tracks)] if tracks else None


def add_soundtrack(video: Path, duration: float, events: list[dict], cfg: dict, music_dir: Path | None,
                   seed: int = 0) -> Path:
    """Mix music + effects and put them into the MP4 (video stream is copied, not re-encoded)."""
    work = video.with_suffix(".audio.wav")
    fx = effects_track(duration, events) if cfg.get("effects", True) else np.zeros((int(duration * SR), 2))
    track = pick_track(music_dir, seed) if cfg.get("music", "auto") != "generated" else None
    music_vol = float(cfg.get("music_volume", 0.55))
    out = video.with_suffix(".tmp.mp4")
    fade_out = max(0.0, duration - 1.6)
    if track is None and cfg.get("music", "auto") != "none":
        bed = music_bed(duration, seed=seed) * music_vol
        mix = bed + fx
        mix *= _env(mix.shape[0], 0.6, 1.6)[:, None]
        _write_wav(work, np.tanh(mix * 1.4) / 1.4)
        cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(video), "-i", str(work),
               "-map", "0:v", "-map", "1:a", "-af", "loudnorm=I=-15:TP=-1.5:LRA=11", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest",
               "-movflags", "+faststart", str(out)]
        source = "generated music"
    else:
        _write_wav(work, np.tanh(fx * 1.4) / 1.4)
        if track is None:   # effects only
            cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(video), "-i", str(work),
                   "-map", "0:v", "-map", "1:a", "-af", "loudnorm=I=-15:TP=-1.5:LRA=11", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest",
                   "-movflags", "+faststart", str(out)]
            source = "effects only"
        else:
            fc = (f"[2:a]aformat=sample_rates={SR}:channel_layouts=stereo,atrim=0:{duration:.2f},"
                  f"afade=t=in:d=0.6,afade=t=out:st={fade_out:.2f}:d=1.6,volume={music_vol}[m];"
                  f"[1:a]aformat=sample_rates={SR}:channel_layouts=stereo[f];"
                  f"[m][f]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-15:TP=-1.5:LRA=11[a]")
            cmd = [ffmpeg_exe(), "-y", "-loglevel", "error", "-i", str(video), "-i", str(work), "-i", str(track),
                   "-filter_complex", fc, "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac",
                   "-b:a", "192k", "-ar", "48000", "-t", f"{duration:.2f}", "-movflags", "+faststart", str(out)]
            source = f"music: {track.name}"
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    work.unlink(missing_ok=True)
    if r.returncode != 0:
        out.unlink(missing_ok=True)
        raise RuntimeError(f"Adding sound failed: {r.stderr[-400:]}")
    out.replace(video)
    log.info("Soundtrack added to %s (%s, %d effects)", video.name, source, len(events))
    return video
