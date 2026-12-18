"""Fair, local auditions. Each take uses one saved scene and the same jazz bed."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import threading
import time
from urllib.parse import urlsplit

from . import config, llm, music, music_casting, music_package, music_release_media

ENGINES = ("kokoro", "qwen_reference", "qwen_design", "chatterbox", "chatterbox_turbo")
LABELS = {"kokoro": "First voice (Kokoro)", "qwen_reference": "Qwen3-TTS Reference",
          "qwen_design": "Qwen3-TTS VoiceDesign", "chatterbox": "Chatterbox",
          "chatterbox_turbo": "Chatterbox Turbo"}
LOCK = threading.Lock()
DIRECTION = ("An original, low-key older character in a mid-century jazz noir scene. Close to the listener. "
             "Speak to one person across a table with quiet familiarity and guarded concern. Avoid announcement cadence.")
EMOTION = "Quiet familiarity masking concern"


def root():
    return music.ROOT / "comparisons"


def save(directory, report):
    pending = directory / "comparison.tmp"
    pending.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    pending.replace(directory / "comparison.json")


def write_scene(brief):
    endpoint = urlsplit(config.get("llm.host", "http://localhost:11434"))
    if endpoint.hostname not in {"127.0.0.1", "localhost", "::1"}:
        raise RuntimeError("The scene writer requires local Ollama.")
    answer = llm.chat(model=llm.model(), think=False, format="json", keep_alive="1s",
                      messages=[{"role": "system", "content": "Write an original mid-century noir audition scene. "
                                 "One character speaking to another across a table, 18 to 28 words, two brief "
                                 "sentences, no brackets, dialogue only. Return JSON with field text. Never imitate a real person."},
                                {"role": "user", "content": brief[:1200]}],
                      options=llm.options(temperature=.5, num_predict=300, num_ctx=4096))
    text = " ".join(json.loads(answer.message.content)["text"].split())
    if not 14 <= len(text.split()) <= 32 or "[" in text or len(text) > 400:
        raise RuntimeError("The local director did not return a usable short audition scene.")
    return text


def run(brief, progress, track_id=""):
    with LOCK:
        return audition_suite(brief, progress, track_id)


def wait_for_checkpoint(backend, progress):
    if backend == "kokoro":
        return
    required = {
        "qwen_design": ("model.safetensors", "speech_tokenizer/model.safetensors", "config.json"),
        "qwen_reference": ("model.safetensors", "speech_tokenizer/model.safetensors", "config.json"),
        "chatterbox": ("ve.safetensors", "t3_cfg.safetensors", "s3gen.safetensors", "tokenizer.json"),
        "chatterbox_turbo": ("ve.safetensors", "t3_turbo_v1.safetensors", "s3gen_meanflow.safetensors",
                            "tokenizer_config.json"),
    }
    location = config.get(f"music.casting.{backend}.model")
    if not location:
        raise ValueError(f"{LABELS[backend]} has no configured local checkpoint.")
    model = Path(location)
    deadline = time.monotonic() + 420
    announced = False
    while not all((model / part).is_file() for part in required[backend]):
        if not announced:
            progress(f"Waiting for local {LABELS[backend]} checkpoint files")
            announced = True
        if time.monotonic() >= deadline:
            raise TimeoutError(f"{LABELS[backend]} checkpoint did not finish installing.")
        from . import control
        control.sleep(10)


def audition_suite(brief, progress, track_id):
    music_casting.recover()
    baseline = music_casting.read("first-voice")
    candidates = [row for row in music.list_tracks() if row["state"] == "complete" and row["review"] != "rejected"
                  and row["analysis"]["duration_seconds"] >= 18]
    tracks = [row for row in candidates if not track_id or row["id"] == track_id]
    if not tracks:
        raise ValueError("Choose a completed non-rejected jazz track of at least 18 seconds.")
    track = tracks[0]
    ident = hashlib.sha256((brief + "\0" + track["id"]).encode()).hexdigest()[:20]
    directory = root() / ident
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / "comparison.json"
    if file.exists():
        report = json.loads(file.read_text(encoding="utf-8"))
    else:
        progress("Writing one short scene locally")
        report = {"id": ident, "scene": write_scene(brief), "track": track["title"], "track_id": track["id"],
                  "takes": {}, "notes": "Same fictional scene, 18-second jazz bed and mix treatment. New voices pending."}
        save(directory, report)
    if "rain" in brief.lower() and not report.get("rain_preview"):
        progress("Rendering a locked-camera rain preview")
        try:
            path = preview_rain(track["album"] or track["id"])
            report["rain_preview"] = str(path)
        except Exception as exc:
            report["rain_error"] = str(exc)[:700]
        save(directory, report)

    with tempfile.TemporaryDirectory(prefix="mix-", dir=directory) as work:
        scratch = Path(work)
        audio = music.job_dir(track["id"]) / "original.flac"
        mix = music_package.run
        mix(["-nostdin", "-i", str(audio), "-t", "18", "-af",
             "loudnorm=I=-29:LRA=14:TP=-3,afade=d=0.5,afade=t=out:st=16.5:d=1.5",
             "-ar", "48000", "-ac", "2", "bed.flac"], scratch, "preparing shared jazz bed")
        for backend in ENGINES:
            previous = report["takes"].get(backend, {})
            if previous.get("file") and (directory / previous["file"]).is_file():
                continue
            progress(f"Auditioning {LABELS[backend]}")
            voice_id = baseline["id"] if backend == "kokoro" else f"{ident}-{backend.replace('_', '-')}"
            try:
                wait_for_checkpoint(backend, progress)
                dry = directory / f"{backend}-dry.wav"
                if backend != "kokoro" and not (music_casting.directory(voice_id) / "voice.json").is_file():
                    reference = directory / "kokoro-dry.wav" if backend != "qwen_design" else None
                    if reference is not None and not reference.is_file():
                        raise RuntimeError("The shared synthetic baseline reference did not finish.")
                    music_casting.draft(baseline["character"], backend, DIRECTION, ident=voice_id,
                                        reference=reference, transcript=report["scene"] if reference else "",
                                        authorization="Owner-requested audition using ORION's original synthetic first voice",
                                        provenance={"comparison": ident, "source_voice": baseline["id"]})
                if not dry.is_file():
                    scratch_dry = scratch / f"{backend}-dry.wav"
                    music_casting.synth(voice_id, report["scene"], scratch_dry, emotion=EMOTION, audition=True)
                    scratch_dry.replace(dry)
                mix(["-nostdin", "-i", str(dry), "-af", "loudnorm=I=-19:LRA=14:TP=-2",
                     "-ar", "48000", "-ac", "2", "voice.wav"], scratch, "matching speech loudness")
                preview = f"{backend}.wav"
                music_release_media.mix_segment("bed.flac", "mix.wav", [{"stem": "voice.wav", "offset": 1.7}],
                                                0, scratch, mix)
                shutil.copyfile(scratch / "mix.wav", directory / preview)
                if backend != "kokoro":
                    candidate = music_casting.directory(voice_id)
                    shutil.copyfile(dry, candidate / "audition.wav")
                    shutil.copyfile(directory / preview, candidate / "jazz-preview.wav")
                    record = music_casting.read(voice_id)
                    record["audition"] = {"text": report["scene"], "emotion": EMOTION, "intensity": .45,
                                          "jazz_track_id": track["id"]}
                    music_casting.save(record)
                report["takes"][backend] = {"title": LABELS[backend], "file": preview, "voice_id": voice_id}
            except Exception as exc:
                report["takes"][backend] = {"title": LABELS[backend], "error": str(exc)[:700]}
            save(directory, report)
    return report


def preview_rain(package_id):
    directory = music_package.folder(package_id)
    manifest = json.loads((directory / "publishing.json").read_text(encoding="utf-8"))
    source = directory / "artwork-original.png"
    if not source.is_file():
        raise ValueError("A finished package with original artwork is required.")
    target = root() / f"rain-{package_id}"
    target.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rain-work-", dir=target) as work:
        scratch = Path(work)
        music_release_media.branding(manifest["title"], source, scratch / "background.png", (1280, 720))
        motion = music_package.encode_artwork(scratch, 24, rain=True)
        if "rain" not in motion:
            raise ValueError("The artwork has no suitable cool window area for this rain effect.")
        music_package.run(["-nostdin", "-stream_loop", "2", "-i", "still.mp4", "-c", "copy", "preview.mp4"],
                          scratch, "assembling the rain preview")
        (scratch / "preview.mp4").replace(target / "rain-preview.mp4")
    return target / "rain-preview.mp4"

def revised_picture(package_id):
    """Make a parallel fixed-camera cut using the original video audio stream."""
    directory = music_package.folder(package_id)
    manifest = json.loads((directory / "publishing.json").read_text(encoding="utf-8"))
    source = directory / "artwork-original.png"
    previous = directory / "video.mp4"
    if not source.is_file() or not previous.is_file():
        raise ValueError("This cut requires an existing package with original artwork and video.")
    metadata = manifest["stream_timing"]["video"]
    fps = int(metadata["avg_frame_rate"].split("/")[0])
    size = int(metadata["width"]), int(metadata["height"])
    duration = float(manifest["duration_seconds"])
    root_dir = root() / f"rain-{package_id}"
    root_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="locked-cut-", dir=root_dir) as work:
        scratch = Path(work)
        music_release_media.branding(manifest["title"], source, scratch / "background.png", size)
        motion = music_package.encode_artwork(scratch, fps, rain=True)
        music_package.run(["-nostdin", "-stream_loop", "-1", "-i", "still.mp4", "-i", str(previous),
                           "-map", "0:v:0", "-map", "1:a:0", "-c", "copy", "-t", f"{duration:.6f}",
                           "-movflags", "+faststart", "locked-cut.mp4"], scratch, "replacing zoom with window rain")
        music_package.run(["-nostdin", "-xerror", "-i", "locked-cut.mp4", "-f", "null", "-"],
                          scratch, "verifying locked-camera cut")
        timing = music_package.verify_timing(scratch / "locked-cut.mp4", duration, fps)
        if not timing or timing["video"]["height"] != size[1] or timing["video"]["width"] != size[0]:
            raise RuntimeError("The replacement cut did not retain the expected frame size.")
        (scratch / "locked-cut.mp4").replace(root_dir / "locked-cut.mp4")
    return motion, duration

