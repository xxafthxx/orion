"""Local audio features for the listener: speech probability, wake-word embeddings and voiceprints.

All models are small ONNX files run on the CPU (the GPU stays free for the language model):
  silero_vad_v6.onnx     bundled with faster-whisper: is this 32 ms frame human speech?
  melspectrogram.onnx +  openWakeWord's pretrained front end (Apache-2.0): one 96-number embedding per 80 ms that
  embedding_model.onnx   a tiny personal classifier (wakeword.py) turns into 'was that "Orion"?'
  wespeaker_en_voxceleb_resnet34_LM.onnx   a 256-number voiceprint per utterance, compared by cosine similarity

Offline training and live listening call the same functions on the same sample windows, so a model trained on
recordings behaves the same on the microphone stream.
"""
from __future__ import annotations

import os
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

from .. import config

SR = 16000
FRAME = 512                       # 32 ms: one speech-probability frame
WAKE_STEP = 1280                  # 80 ms: one wake-word embedding
WAKE_WINDOW = 12560               # raw samples behind one embedding (76 mel frames)
WAKE_EMBEDDINGS = 16              # embeddings the classifier sees (~2 s of audio)
_lock = threading.Lock()


def voice_dir() -> Path:
    return config.MODELS / "voice"


def available() -> dict:
    d = voice_dir()
    return {"vad": _silero_path().exists(),
            "wake_features": (d / "melspectrogram.onnx").exists() and (d / "embedding_model.onnx").exists(),
            "voiceprint": (d / "wespeaker_en_voxceleb_resnet34_LM.onnx").exists()}


def _silero_path() -> Path:
    import faster_whisper
    return Path(os.path.dirname(faster_whisper.__file__)) / "assets" / "silero_vad_v6.onnx"


@lru_cache(maxsize=None)
def _session(path: str):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1          # many tiny calls: threads only add overhead
    opts.inter_op_num_threads = 1
    return ort.InferenceSession(path, opts, providers=["CPUExecutionProvider"])


# ---------------------------------------------------------------- resampling and mixing

def resample(x: np.ndarray, sr: int, target: int = SR) -> np.ndarray:
    """Band-limited FFT resampling (offline use: synthetic speech and uploaded recordings)."""
    x = np.asarray(x, dtype=np.float32).reshape(-1)
    if sr == target or not len(x):
        return x
    n = int(round(len(x) * target / sr))
    spec = np.fft.rfft(x)
    keep = min(len(spec), n // 2 + 1)
    out = np.fft.irfft(spec[:keep], n) * (n / len(x))
    return out.astype(np.float32)


def mix(speech: np.ndarray, noise: np.ndarray, snr_db: float, rng: np.random.Generator) -> np.ndarray:
    """Speech plus a random stretch of noise at the given speech-to-noise ratio."""
    if not len(noise):
        return speech
    if len(noise) < len(speech):
        noise = np.tile(noise, int(np.ceil(len(speech) / len(noise))))
    start = int(rng.integers(0, len(noise) - len(speech) + 1))
    n = noise[start:start + len(speech)]
    ps, pn = float(np.mean(speech ** 2)) + 1e-10, float(np.mean(n ** 2)) + 1e-10
    return (speech + n * np.sqrt(ps / (pn * 10 ** (snr_db / 10)))).astype(np.float32)


# ---------------------------------------------------------------- speech probability (Silero)

class SpeechDetector:
    """Streaming Silero VAD: feed 512-sample frames in order, get a speech probability per frame."""

    def __init__(self) -> None:
        self.session = _session(str(_silero_path()))
        self.reset()

    def reset(self) -> None:
        self.h = np.zeros((1, 1, 128), np.float32)
        self.c = np.zeros((1, 1, 128), np.float32)
        self.context = np.zeros(64, np.float32)

    def __call__(self, frame: np.ndarray) -> float:
        x = np.concatenate([self.context, frame.astype(np.float32)])[None, :]
        p, self.h, self.c = self.session.run(None, {"input": x, "h": self.h, "c": self.c})
        self.context = frame[-64:].astype(np.float32)
        return float(np.asarray(p).reshape(-1)[0])


def speech_probs(audio: np.ndarray) -> np.ndarray:
    det = SpeechDetector()
    n = len(audio) // FRAME
    return np.array([det(audio[i * FRAME:(i + 1) * FRAME]) for i in range(n)], np.float32)


# ---------------------------------------------------------------- wake-word embeddings (openWakeWord front end)

def wake_embeddings(windows: np.ndarray) -> np.ndarray:
    """[N, 12560] float audio in -1..1 -> [N, 96] embeddings (batched)."""
    d = voice_dir()
    mel = _session(str(d / "melspectrogram.onnx"))
    emb = _session(str(d / "embedding_model.onnx"))
    out = []
    for i in range(0, len(windows), 64):
        x = (windows[i:i + 64] * 32767.0).astype(np.float32)       # the model expects 16-bit sample values
        # One window per mel call: the mel model clips relative to the loudest value in the whole call, so a
        # batch would make each window depend on its neighbours (and differ from the live, one-at-a-time path).
        spec = np.concatenate([mel.run(None, {"input": w[None]})[0][:, 0] for w in x]) / 10.0 + 2.0
        out.append(emb.run(None, {"input_1": spec[..., None].astype(np.float32)})[0].reshape(len(x), 96))
    return np.concatenate(out) if out else np.zeros((0, 96), np.float32)


def clip_embeddings(audio: np.ndarray) -> np.ndarray:
    """One embedding per 80 ms step of a clip, each over the 12560 samples ending at that step."""
    audio = np.concatenate([np.zeros(WAKE_WINDOW, np.float32), audio.astype(np.float32)])
    ends = range(WAKE_WINDOW, len(audio) + 1, WAKE_STEP)
    if not len(ends):
        return np.zeros((0, 96), np.float32)
    return wake_embeddings(np.stack([audio[e - WAKE_WINDOW:e] for e in ends]))


def stacks(emb: np.ndarray) -> np.ndarray:
    """Sliding classifier inputs: [steps, 16*96] from [steps, 96]; row i ends at step i (first 15 are padded)."""
    padded = np.concatenate([np.repeat(emb[:1], WAKE_EMBEDDINGS - 1, 0), emb]) if len(emb) else emb
    return np.stack([padded[i:i + WAKE_EMBEDDINGS].reshape(-1) for i in range(len(emb))]) if len(emb) else \
        np.zeros((0, WAKE_EMBEDDINGS * 96), np.float32)


# ---------------------------------------------------------------- voiceprints (WeSpeaker ResNet34)

@lru_cache(maxsize=1)
def _mel_bank() -> np.ndarray:
    """Kaldi-style triangular mel filters: 80 bins, 20 Hz to 8 kHz, 512-point FFT."""
    def mel(f):
        return 1127.0 * np.log(1.0 + f / 700.0)
    lo, hi = mel(20.0), mel(SR / 2)
    centers = np.linspace(lo, hi, 82)
    freqs = mel(np.arange(257) * SR / 512)
    bank = np.zeros((80, 257), np.float32)
    for m in range(80):
        left, center, right = centers[m], centers[m + 1], centers[m + 2]
        up = (freqs - left) / (center - left)
        down = (right - freqs) / (right - center)
        bank[m] = np.maximum(0, np.minimum(up, down))
    return bank


def fbank(audio: np.ndarray) -> np.ndarray:
    """80-dim log mel filterbank, 25 ms / 10 ms, Povey window, pre-emphasis; mean-normalised (WeSpeaker input)."""
    x = audio.astype(np.float64) * 32768.0
    if len(x) < 400:
        x = np.pad(x, (0, 400 - len(x)))
    n = 1 + (len(x) - 400) // 160
    idx = np.arange(400)[None, :] + 160 * np.arange(n)[:, None]
    frames = x[idx]
    frames = frames - frames.mean(axis=1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * (1 - 0.97), frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1)
    frames *= (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(400) / 399)) ** 0.85
    power = np.abs(np.fft.rfft(frames, 512)) ** 2
    feats = np.log(np.maximum(power @ _mel_bank().T, np.finfo(np.float32).eps))
    return (feats - feats.mean(axis=0, keepdims=True)).astype(np.float32)


def voiceprint(audio: np.ndarray) -> np.ndarray | None:
    """Unit-length 256-number voiceprint of at least ~0.6 s of speech, or None if too short."""
    if len(audio) < SR * 0.6:
        return None
    sess = _session(str(voice_dir() / "wespeaker_en_voxceleb_resnet34_LM.onnx"))
    with _lock:
        e = sess.run(None, {"feats": fbank(audio)[None]})[0][0]
    return (e / (np.linalg.norm(e) + 1e-9)).astype(np.float32)


def speech_only(audio: np.ndarray, threshold: float = 0.5) -> np.ndarray:
    """The frames of a recording that are speech (for voiceprints of clips with leading/trailing silence)."""
    p = speech_probs(audio)
    keep = [audio[i * FRAME:(i + 1) * FRAME] for i, v in enumerate(p) if v >= threshold]
    return np.concatenate(keep) if keep else np.zeros(0, np.float32)
