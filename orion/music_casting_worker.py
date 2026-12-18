"""Offline inference entry point for separately provisioned Studio TTS environments."""
import json
import os
import sys

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

import soundfile
import torch

request = json.load(sys.stdin)
torch.manual_seed(request["seed"])
backend, text, device = (request[key] for key in ("backend", "text", "device"))
if backend.startswith("qwen_"):
    from qwen_tts import Qwen3TTSModel
    model = Qwen3TTSModel.from_pretrained(request["model"], device_map=device,
                                         dtype=torch.float32 if device == "cpu" else torch.bfloat16,
                                         local_files_only=True)
    if backend == "qwen_design":
        direction = f"{request['direction']} Act the line in a scene. Emotion: {request['emotion']}. " \
                    f"Intensity: {request['intensity']:.2f} out of one. No narration cadence."
        audio, hz = model.generate_voice_design(text=text, language="English", instruct=direction)
    else:
        audio, hz = model.generate_voice_clone(text=text, language="English", ref_audio=request["reference"],
                                               ref_text=request["transcript"])
    wave = audio[0]
else:
    if backend == "chatterbox_turbo":
        from chatterbox.tts_turbo import ChatterboxTurboTTS as Engine
        options = {}
    elif backend == "chatterbox":
        from chatterbox.tts import ChatterboxTTS as Engine
        # Lower cfg_weight slows the read and lets the reference's character through; exaggeration follows the
        # line's intensity, so a whisper stays a whisper and an accusation lands.
        options = {"exaggeration": .3 + request["intensity"] * .6, "cfg_weight": .35, "temperature": .8}
    else:
        raise ValueError("Unknown casting backend.")
    model = Engine.from_local(request["model"], device)
    wave = model.generate(text, audio_prompt_path=request["reference"], **options).squeeze().cpu().numpy()
    hz = model.sr
soundfile.write(request["output"], wave, hz)
