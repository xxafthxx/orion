"""Offline CLAP listener, run with ACE-Step's Python (it has torch): how much each window of a track sounds like each
text prompt. ORION's side (`music_listen.py`) turns these numbers into scores; this file only measures."""
import json
import os
import sys

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

import numpy
import soundfile
import torch
from transformers import ClapModel, ClapProcessor

RATE = 48000
WINDOW = 10  # CLAP hears ten seconds at a time
TAIL_DB = -42  # a second quieter than this at the end is the fade, not music (music_package.TAIL_DB is the mix's cut)

request = json.load(sys.stdin)
device = request.get("device") or ("cuda" if torch.cuda.is_available() else "cpu")
model = ClapModel.from_pretrained(request["model"], local_files_only=True).to(device).eval()
processor = ClapProcessor.from_pretrained(request["model"], local_files_only=True)


def windows(path, most):
    """Up to `most` ten-second mono windows spread evenly over the track, at CLAP's 48 kHz."""
    audio, rate = soundfile.read(path, dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if rate != RATE:
        audio = numpy.interp(numpy.arange(0, len(audio), rate / RATE), numpy.arange(len(audio)), audio)
    size = WINDOW * RATE
    # Leave out the fade at the end: ACE-Step's last seconds are near silence, which CLAP heard as "a pop song with a
    # singer" in every take of a track (14 Dec 2026), and the mix cuts that tail anyway (music_package.music_ends).
    seconds = len(audio) // RATE
    if seconds:
        level = 20 * numpy.log10(numpy.sqrt((audio[:seconds * RATE].reshape(seconds, RATE) ** 2).mean(axis=1)) + 1e-9)
        playing = numpy.nonzero(level > TAIL_DB)[0]
        if len(playing):
            audio = audio[:min(len(audio), (playing[-1] + 1) * RATE)]
    if len(audio) <= size:
        return [audio], [0.0]
    starts = numpy.linspace(0, len(audio) - size, min(most, max(1, round(len(audio) / size)))).astype(int)
    return [audio[start:start + size] for start in starts], [round(start / RATE, 1) for start in starts]


with torch.no_grad():
    text = processor(text=request["prompts"], return_tensors="pt", padding=True).to(device)
    prompts = torch.nn.functional.normalize(model.get_text_features(**text), dim=-1)
    scale = float(model.logit_scale_a.exp()) if hasattr(model, "logit_scale_a") else 100.0
    results = []
    for path in request["files"]:
        try:
            clips, starts = windows(path, int(request.get("windows", 6)))
            inputs = processor(audios=clips, sampling_rate=RATE, return_tensors="pt").to(device)
            heard = torch.nn.functional.normalize(model.get_audio_features(**inputs), dim=-1)
            row = {"path": path, "starts": starts, "logits": (heard @ prompts.T * scale).tolist()}
            if request.get("embed"):  # the track's overall sound, to compare with the owner's best (music_listen)
                row["embedding"] = torch.nn.functional.normalize(heard.mean(dim=0), dim=-1).tolist()
            results.append(row)
        except Exception as error:  # one unreadable file must not lose the others' scores
            results.append({"path": path, "error": str(error)[:300]})
json.dump({"scale": scale, "results": results}, sys.stdout)
