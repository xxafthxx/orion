"""Personal 'Orion' wake word: a small classifier on openWakeWord embeddings, trained on this PC.

Training data
  positives  "Orion" from ~45 Kokoro voices at several speeds, plus the owner's own recordings (HUD voice training)
  negatives  ordinary and sound-alike speech ('onion', 'Ryan', 'Oregon', ORION's own voice), the owner's normal
             speech, background recordings (music, fans, people) and synthetic noise
  augmented  every clip is mixed with noise at random loudness, random gain and sometimes room echo
Held-out voices and recordings measure how often the word is caught and how many false wakes per hour the
negatives cause; the detection threshold is picked from those numbers, not guessed.

Run by hand: .venv\\Scripts\\python.exe -m orion.voice.wakeword  (or the TRAIN button in the voice training panel)
"""
from __future__ import annotations

import json
import logging
import time
from pathlib import Path

import numpy as np

from .. import config
from . import features as F

log = logging.getLogger(__name__)

POSITIVE_TEXTS = ["Orion.", "Orion!", "Orion?", "Orion,"]
NEGATIVE_TEXTS = [
    "Onion soup is on the menu tonight.", "Ryan called about the meeting.", "We drove through Oregon last summer.",
    "O'Brien will be late again.", "The horizon looks orange this evening.", "Orient the map to the north.",
    "Or I could do it tomorrow instead.", "Oh, right, I forgot about that.", "Aria, sit down.",
    "Open Chrome and play some music.", "What's on my marketing schedule today?", "Remind me at six to post the reel.",
    "Find clients, dentists in Leeds.", "The coffee is ready in the kitchen.", "Can you turn the volume down a bit?",
    "I'm going to the shop, do you need anything?", "That was a great match last night.", "Let me think about it.",
    "The project deadline moved to Friday.", "Send me the invoice when you can.", "Did you see the new episode?",
    "My phone battery is almost empty.", "We should paint the office blue.", "Is it raining outside right now?",
    "The website needs a better headline.", "Hold on, someone is at the door.", "Put it on the second monitor.",
    "Thanks, that will be all for now.", "Hmm, I'm not sure about that one.", "Yes, okay, let's do that.",
    "The orange cat is sleeping on the sofa.", "Origin of the problem is in the database.", "Arion was a poet.",
    "Original version is better than the remake.", "Orioles are singing in the garden.", "Olympus is a mountain.",
    "I am here, sir. How can I help you today?", "The task has finished and the tests passed.",
    "Your marketing queue has two drafts waiting for approval.", "It is currently sunny with a light breeze.",
]
OWN_VOICE = "bm_george"                     # ORION's speaking voice: it must never wake itself
HELD_OUT = {"af_bella", "am_michael", "bf_isabella", "bm_lewis", "ef_dora", "if_sara", "jm_kumo", "zf_xiaoxiao"}
SPEEDS = (0.85, 1.0, 1.2)


def data_dir() -> Path:
    return config.DATA / "voice"


def model_path() -> Path:
    return data_dir() / "wake.npz"


# ---------------------------------------------------------------- audio sources

def _kokoro():
    from kokoro_onnx import Kokoro
    return Kokoro(str(config.MODELS / "kokoro-v1.0.onnx"), str(config.MODELS / "voices-v1.0.bin"))


def synthetic_corpus(progress=lambda text: None) -> dict:
    """Kokoro clips, cached in data/voice/synthetic.npz: {'pos': [(voice, audio)], 'neg': [(voice, audio)]}."""
    path = data_dir() / "synthetic.npz"
    if path.exists():
        z = np.load(path)
        out = {"pos": [], "neg": []}
        for kind in out:
            audio, offsets, voices = z[f"{kind}_audio"], z[f"{kind}_offsets"], z[f"{kind}_voices"]
            out[kind] = [(str(voices[i]), audio[offsets[i]:offsets[i + 1]]) for i in range(len(voices))]
        return out
    k = _kokoro()
    voices = [v for v in k.get_voices()]
    rng = np.random.default_rng(7)
    out = {"pos": [], "neg": []}
    total = len(voices) * len(SPEEDS) + len(NEGATIVE_TEXTS) * 6
    done = 0
    for voice in voices:
        lang = "en-gb" if voice[:1] == "b" else "en-us"
        for speed in SPEEDS:
            text = POSITIVE_TEXTS[int(rng.integers(len(POSITIVE_TEXTS)))]
            s, sr = k.create(text, voice=voice, speed=speed, lang=lang)
            out["pos"].append((voice, F.resample(s, sr)))
            done += 1
            if done % 25 == 0:
                progress(f"Synthesising training voices {done}/{total}")
    for text in NEGATIVE_TEXTS:
        for voice in list(rng.choice(voices, 5, replace=False)) + [OWN_VOICE]:
            lang = "en-gb" if voice[:1] == "b" else "en-us"
            s, sr = k.create(text, voice=voice, speed=float(rng.choice(SPEEDS)), lang=lang)
            out["neg"].append((str(voice), F.resample(s, sr)))
            done += 1
            if done % 25 == 0:
                progress(f"Synthesising training voices {done}/{total}")
    data_dir().mkdir(parents=True, exist_ok=True)
    arrays = {}
    for kind, clips in out.items():
        lengths = [len(a) for _, a in clips]
        arrays[f"{kind}_audio"] = np.concatenate([a for _, a in clips]).astype(np.float32)
        arrays[f"{kind}_offsets"] = np.concatenate([[0], np.cumsum(lengths)]).astype(np.int64)
        arrays[f"{kind}_voices"] = np.array([v for v, _ in clips])
    np.savez_compressed(path, **arrays)
    return out


def _read(path: Path) -> np.ndarray:
    import soundfile as sf
    audio, sr = sf.read(str(path), dtype="float32", always_2d=True)
    return F.resample(audio.mean(axis=1), sr)


def recordings() -> dict:
    """The owner's voice-training recordings: {'wake': [...], 'speech': [...], 'background': [...]}."""
    base = data_dir() / "samples"
    return {kind: [_read(p) for p in sorted((base / kind).glob("*.wav"))] for kind in ("wake", "speech", "background")}


def synthetic_noise(rng: np.random.Generator, seconds: float = 20) -> list[np.ndarray]:
    n = int(F.SR * seconds)
    white = rng.standard_normal(n).astype(np.float32)
    spec = np.fft.rfft(white)
    f = np.arange(len(spec)) + 1
    pink = np.fft.irfft(spec / np.sqrt(f), n).astype(np.float32)
    brown = np.fft.irfft(spec / f, n).astype(np.float32)
    t = np.arange(n) / F.SR
    hum = (np.sin(2 * np.pi * 100 * t) + 0.5 * np.sin(2 * np.pi * 200 * t) + 0.1 * white).astype(np.float32)
    return [x / (np.abs(x).max() + 1e-9) for x in (white, pink, brown, hum)]


def _reverb(x: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    taps = int(F.SR * rng.uniform(0.08, 0.3))
    rir = rng.standard_normal(taps).astype(np.float32) * np.exp(-np.arange(taps) / (taps / 5)).astype(np.float32)
    rir[0] = 1.0
    y = np.convolve(x, rir)[:len(x)]
    return (y / (np.abs(y).max() + 1e-9) * np.abs(x).max()).astype(np.float32)


def augment(x: np.ndarray, noises: list[np.ndarray], rng: np.random.Generator, clean: bool = False,
            mark: int | None = None):
    """A noisy, re-pitched copy with silence before it. With mark (a sample index in x), also returns where that
    sample ended up, so a word end stays exactly labelled."""
    factor = 1.0
    if not clean:
        rate = int(F.SR * rng.uniform(0.88, 1.12))                   # speed and pitch, like a different voice
        factor = rate / F.SR
        x = F.resample(x, F.SR, rate)
    lead = np.zeros(int(F.SR * rng.uniform(0.3, 1.0)), np.float32)
    tail = np.zeros(int(F.SR * 0.5), np.float32)
    y = np.concatenate([lead, x * rng.uniform(0.3, 1.2), tail]).astype(np.float32)
    if not clean:
        if rng.random() < 0.3:
            y = _reverb(y, rng)
        y = F.mix(y, noises[int(rng.integers(len(noises)))], float(rng.uniform(3, 25)), rng)
    return y if mark is None else (y, len(lead) + int(mark * factor))


def word_span(x: np.ndarray) -> tuple[int, int] | None:
    """First and last speech sample of a clip (by the speech detector)."""
    p = F.speech_probs(x)
    idx = np.flatnonzero(p >= 0.5)
    return (int(idx[0] * F.FRAME), int((idx[-1] + 1) * F.FRAME)) if len(idx) else None


def labelled(x: np.ndarray, positive: bool, end: int | None) -> tuple[np.ndarray, np.ndarray]:
    """Classifier inputs and labels for every 80 ms step of a clip (end: the wake word's last sample).

    Steps just after the word are positive, steps before it negative, the rest (the word still inside the
    window) is left out as ambiguous."""
    rows = F.stacks(F.clip_embeddings(x)[1:])
    ends = (np.arange(len(rows)) + 1) * F.WAKE_STEP
    if not positive:
        return rows, np.zeros(len(rows), np.float32)
    if end is None:
        return rows[:0], np.zeros(0, np.float32)
    pos = (ends >= end) & (ends <= end + int(0.32 * F.SR))
    neg = ends < end - int(0.25 * F.SR)
    keep = pos | neg
    return rows[keep], pos[keep].astype(np.float32)


# ---------------------------------------------------------------- the classifier (numpy MLP)

class Classifier:
    def __init__(self, mean, std, w1, b1, w2, b2, threshold=0.5):
        self.mean, self.std, self.w1, self.b1, self.w2, self.b2 = mean, std, w1, b1, w2, b2
        self.threshold = float(threshold)

    def __call__(self, rows: np.ndarray) -> np.ndarray:
        h = np.maximum(0, ((rows - self.mean) / self.std) @ self.w1 + self.b1)
        return 1 / (1 + np.exp(-np.clip((h @ self.w2 + self.b2).reshape(-1), -30, 30)))

    def save(self, path: Path, stats: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp.npz")
        np.savez(tmp, mean=self.mean, std=self.std, w1=self.w1, b1=self.b1, w2=self.w2, b2=self.b2,
                 threshold=np.float32(self.threshold), stats=np.array(json.dumps(stats)))
        tmp.replace(path)


def load() -> tuple[Classifier, dict] | None:
    if not model_path().exists():
        return None
    z = np.load(model_path())
    return (Classifier(z["mean"], z["std"], z["w1"], z["b1"], z["w2"], z["b2"], float(z["threshold"])),
            json.loads(str(z["stats"])))


def fit(x: np.ndarray, y: np.ndarray, w: np.ndarray, epochs: int = 40, hidden: int = 64, seed: int = 0) -> Classifier:
    rng = np.random.default_rng(seed)
    mean, std = x.mean(0), x.std(0) + 1e-3
    xs = ((x - mean) / std).astype(np.float32)
    w1 = (rng.standard_normal((x.shape[1], hidden)) * np.sqrt(2 / x.shape[1])).astype(np.float32)
    b1 = np.zeros(hidden, np.float32)
    w2 = (rng.standard_normal((hidden, 1)) * np.sqrt(1 / hidden)).astype(np.float32)
    b2 = np.zeros(1, np.float32)
    params = [w1, b1, w2, b2]
    m = [np.zeros_like(p) for p in params]
    v = [np.zeros_like(p) for p in params]
    lr, step, decay = 1e-3, 0, 1e-3
    for _ in range(epochs):
        order = rng.permutation(len(xs))
        for i in range(0, len(order), 256):
            b = order[i:i + 256]
            xb, yb, wb = xs[b], y[b], w[b]
            mask = (rng.random((len(b), hidden)) > 0.2) / 0.8          # dropout
            h_pre = xb @ w1 + b1
            h = np.maximum(0, h_pre) * mask
            p = 1 / (1 + np.exp(-np.clip((h @ w2 + b2).reshape(-1), -30, 30)))
            g = ((p - yb) * wb / wb.sum())[:, None]
            gw2, gb2 = h.T @ g, g.sum(0)
            gh = (g @ w2.T) * mask * (h_pre > 0)
            gw1, gb1 = xb.T @ gh, gh.sum(0)
            step += 1
            for j, (p_, g_) in enumerate(zip(params, (gw1 + decay * w1, gb1, gw2 + decay * w2, gb2))):
                m[j] = 0.9 * m[j] + 0.1 * g_
                v[j] = 0.999 * v[j] + 0.001 * g_ * g_
                p_ -= lr * (m[j] / (1 - 0.9 ** step)) / (np.sqrt(v[j] / (1 - 0.999 ** step)) + 1e-8)
    return Classifier(mean, std, w1, b1, w2, b2)


# ---------------------------------------------------------------- evaluation

def detections(scores: np.ndarray, threshold: float, refractory_steps: int = 19) -> int:
    count, wait = 0, 0
    for s in scores:
        if wait:
            wait -= 1
        elif s >= threshold:
            count, wait = count + 1, refractory_steps
    return count


def evaluate(model: Classifier, positives: list[np.ndarray], stream: np.ndarray) -> dict:
    """Per-clip best scores for positives; a continuous negative stream for false wakes per hour."""
    best = [float(model(F.stacks(F.clip_embeddings(x))).max()) for x in positives]
    stream_scores = model(F.stacks(F.clip_embeddings(stream))) if len(stream) else np.zeros(0)
    hours = len(stream) / F.SR / 3600
    table = []
    for thr in np.arange(0.3, 0.99, 0.02):
        recall = float(np.mean([b >= thr for b in best])) if best else 0.0
        fa = detections(stream_scores, thr) / hours if hours else 0.0
        table.append({"threshold": round(float(thr), 2), "recall": round(recall, 3), "false_per_hour": round(fa, 2)})
    return {"table": table, "hours_negative": round(hours, 3), "positives": len(best)}


def pick_threshold(table: list[dict], max_false_per_hour: float = 0.5) -> dict:
    ok = [r for r in table if r["false_per_hour"] <= max_false_per_hour]
    return max(ok, key=lambda r: (r["recall"], -r["threshold"])) if ok else table[-1]


# ---------------------------------------------------------------- training

def train(progress=lambda text: None, seed: int = 0) -> dict:
    started = time.time()
    rng = np.random.default_rng(seed)
    progress("Preparing synthetic voices")
    corpus = synthetic_corpus(progress)
    mine = recordings()
    noises = synthetic_noise(rng) + [b for b in mine["background"] if len(b) > F.SR]
    # Background speech (babble): several synthetic speakers at once.
    babble_src = [a for v, a in corpus["neg"] if v not in HELD_OUT]
    for _ in range(3):
        parts = [babble_src[int(i)] for i in rng.choice(len(babble_src), 4, replace=False)]
        n = max(len(p) for p in parts)
        noises.append(sum(np.pad(p, (0, n - len(p))) for p in parts).astype(np.float32))

    own_split = int(len(mine["wake"]) * 0.8)
    own_train, own_test = mine["wake"][:own_split], mine["wake"][own_split:]
    xs, ys, ws = [], [], []

    commands = [a for v, a in corpus["neg"] if v not in HELD_OUT]

    def add(clip, positive, weight, copies, clean_first=True):
        span = word_span(clip) if positive else None
        for c in range(copies):
            clean = clean_first and c == 0
            if not positive:
                x, y = labelled(augment(clip, noises, rng, clean=clean), False, None)
            elif span is None:
                continue
            else:
                # Real use is 'Orion, open Chrome': usually the command follows within a fraction of a second.
                word = clip[:span[1]]
                if rng.random() < 0.65:
                    gap = np.zeros(int(F.SR * rng.uniform(0.0, 0.3)), np.float32)
                    cmd = commands[int(rng.integers(len(commands)))]
                    cmd = cmd * (np.abs(word).max() / (np.abs(cmd).max() + 1e-9))
                    word = np.concatenate([word, gap, cmd]).astype(np.float32)
                audio, end = augment(word, noises, rng, clean=clean, mark=span[1])
                x, y = labelled(audio, True, end)
            xs.append(x), ys.append(y), ws.append(np.full(len(y), weight, np.float32))

    progress("Computing features")
    for v, a in corpus["pos"]:
        if v not in HELD_OUT:
            add(a, True, 1.0, 8)
    for v, a in corpus["neg"]:
        if v not in HELD_OUT:
            add(a, False, 1.0, 4)
    # Run-on speech: several sentences back to back, as in a real conversation or a video.
    train_neg = [a for v, a in corpus["neg"] if v not in HELD_OUT]
    for _ in range(60):
        parts = [train_neg[int(i)] for i in rng.choice(len(train_neg), 3, replace=False)]
        add(np.concatenate(parts), False, 1.0, 1, clean_first=False)
    for a in own_train:
        add(a, True, 3.0, 12)                      # the owner's voice matters most
    for a in mine["speech"]:
        add(a, False, 2.0, 4)
    for b in mine["background"]:
        for i in range(0, max(1, len(b) - 4 * F.SR), 4 * F.SR):
            x, y = labelled(b[i:i + 4 * F.SR], False, None)
            xs.append(x), ys.append(y), ws.append(np.full(len(y), 2.0, np.float32))
    for noise in noises[:4]:
        x, y = labelled(noise[:8 * F.SR] * 0.3, False, None)
        xs.append(x), ys.append(y), ws.append(np.ones(len(y), np.float32))
    x, y, w = np.concatenate(xs), np.concatenate(ys), np.concatenate(ws)
    pos_w = (y == 0).sum() / max(1, (y == 1).sum())
    w = w * np.where(y == 1, pos_w * 0.5, 1.0)
    x = x.astype(np.float32)
    progress(f"Training on {len(y)} windows ({int(y.sum())} positive)")
    model = fit(x, y, w.astype(np.float32), seed=seed)
    # Second round: the negatives the first model found most 'Orion'-like count five times as much.
    hard = (y == 0) & (model(x) > 0.2)
    progress(f"Retraining with {int(hard.sum())} hard negatives")
    model = fit(x, y, np.where(hard, w * 5, w).astype(np.float32), seed=seed + 1)

    progress("Measuring on held-out voices and recordings")
    held_cmds = [a for v, a in corpus["neg"] if v in HELD_OUT]

    def with_command(a):
        span = word_span(a)
        if span is None or not held_cmds:
            return a
        cmd = held_cmds[int(rng.integers(len(held_cmds)))]
        gap = np.zeros(int(F.SR * rng.uniform(0.0, 0.3)), np.float32)
        return np.concatenate([a[:span[1]], gap, cmd * (np.abs(a).max() / (np.abs(cmd).max() + 1e-9))]).astype(np.float32)
    held_pos = [augment(a, noises, rng) for v, a in corpus["pos"] if v in HELD_OUT]
    held_pos += [augment(with_command(a), noises, rng) for v, a in corpus["pos"] if v in HELD_OUT]
    held_pos += [augment(a, noises, rng) for a in own_test for _ in range(2)]
    held_pos += [augment(with_command(a), noises, rng) for a in own_test for _ in range(2)]
    neg_parts = [augment(a, noises, rng) for v, a in corpus["neg"] if v in HELD_OUT for _ in range(4)]
    neg_parts += [b for b in mine["background"]] + [n[:10 * F.SR] * 0.3 for n in noises[:4]]
    stream = np.concatenate(neg_parts).astype(np.float32) if neg_parts else np.zeros(0, np.float32)
    report = evaluate(model, held_pos, stream)
    chosen = pick_threshold(report["table"])
    progress("Threshold table: " + "; ".join(f"{r['threshold']}: {r['recall']:.0%} / {r['false_per_hour']}/h"
                                             for r in report["table"][::5]))
    model.threshold = chosen["threshold"]
    own_eval = evaluate(model, [augment(a, noises, rng) for a in own_test for _ in range(4)], np.zeros(0)) \
        if own_test else None
    own_recall = next((r["recall"] for r in own_eval["table"] if r["threshold"] == chosen["threshold"]), None) \
        if own_eval else None
    stats = {"trained": time.strftime("%Y-%m-%d %H:%M"), "seconds": round(time.time() - started, 1),
             "threshold": chosen["threshold"], "recall_held_out": chosen["recall"],
             "false_wakes_per_hour": chosen["false_per_hour"], "negative_hours": report["hours_negative"],
             "own_recordings": {k: len(v) for k, v in mine.items()}, "own_recall": own_recall,
             "windows": int(len(y))}
    model.save(model_path(), stats)
    progress("Wake word ready: catches {:.0%} of held-out 'Orion's at {} false wakes per hour".format(
        stats["recall_held_out"], stats["false_wakes_per_hour"]))
    return stats


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(json.dumps(train(progress=print), indent=1))
