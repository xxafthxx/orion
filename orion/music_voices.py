"""Voice library jobs behind the Music Studio Voices page: design variants and record test lines.

Every model run goes through `music_casting` (one model on the GPU at a time). Jobs live in memory: a restart
forgets the queue, never a finished voice, because each voice is saved the moment its print is recorded.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import secrets
import shutil
import tempfile
import threading
import time

import soundfile

from . import music, music_casting

LOCK = threading.Lock()
EXECUTOR = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-voices")
JOBS: dict[str, dict] = {}


def presets():
    return [{"name": name, **persona} for name, persona in music_casting.PERSONAS.items()]


def jobs():
    with LOCK:
        return sorted((dict(job) for job in JOBS.values()), key=lambda job: job["created"])[-20:]


def _job(kind, **fields):
    job = {"id": secrets.token_hex(6), "kind": kind, "state": "queued", "detail": "Waiting for the voice engine",
           "done": 0, "voices": [], "error": "", "created": time.time(), **fields}
    with LOCK:
        for old in [key for key, row in JOBS.items() if row["state"] in {"done", "failed"}
                    and time.time() - row["created"] > 3600]:
            JOBS.pop(old)
        JOBS[job["id"]] = job
    return job


def _update(job, **fields):
    with LOCK:
        job.update(fields)


def _run(job, work):
    _update(job, state="running")
    try:
        work()
        _update(job, state="done", detail="Ready")
    except Exception as exc:  # shown on the page; the job never takes the service down
        _update(job, state="failed", error=str(exc)[:400], detail="Failed")


def jazz_bed():
    """The newest finished, non-rejected track: the bed every preview is heard against."""
    beds = [row for row in music.list_tracks() if row["state"] == "complete" and row.get("review") != "rejected"
            and (music.job_dir(row["id"]) / "original.flac").is_file()]
    return music.job_dir(beds[-1]["id"]) / "original.flac" if beds else None


def over_jazz(voice_file: Path, destination: Path, processing="cinematic"):
    """Mix a dry take over a few seconds of jazz, ducked the way a release mixes it. Skipped with no tracks."""
    from . import music_package, music_release_media
    bed = jazz_bed()
    if bed is None:
        return False
    length = soundfile.info(voice_file).duration
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        folder = Path(work)
        shutil.copyfile(voice_file, folder / "voice.wav")
        music_package.run(["-nostdin", "-i", str(bed), "-t", f"{length + 3:.2f}", "-af",
                           f"loudnorm=I=-27:LRA=14:TP=-3,afade=d=0.6,afade=t=out:st={length + 1.6:.2f}:d=1.4",
                           "-ar", "48000", "-ac", "2", "bed.flac"], folder, "preparing a jazz bed")
        music_release_media.mix_segment("bed.flac", "mix.wav", [
            {"stem": "voice.wav", "offset": .8, "processing": processing}], 0, folder, music_package.run)
        (folder / "mix.wav").replace(destination)
    (destination.parent / "stage.txt").unlink(missing_ok=True)   # FFmpeg's progress note, not needed here
    return True


def submit_design(character, voice="", direction="", variants=3):
    """Design `variants` different voices for one character; each joins the library as a candidate."""
    if not music_casting.valid_character(character) or not 1 <= variants <= 4:
        raise ValueError("Name the character and choose one to four variants.")
    persona = music_casting.PERSONAS.get(character, {})
    if not 10 <= len((voice or persona.get("voice") or "").strip()) <= 600:
        raise ValueError("Describe the voice: age, gender, pitch, texture, accent, pace.")
    job = _job("design", character=character, total=variants, detail=f"Designing {character}")

    def work():
        for i in range(variants):
            _update(job, detail=f"Designing {character} · voice {i + 1} of {variants}")
            row = music_casting.design(character, voice, direction, cast=False,
                                       variation=music_casting.VARIATIONS[i % len(music_casting.VARIATIONS)])
            folder = music_casting.directory(row["id"])
            over_jazz(folder / "reference.wav", folder / "jazz-preview.wav")
            _update(job, done=i + 1, voices=[*job["voices"], row["id"]])

    EXECUTOR.submit(_run, job, work)
    return job


def submit_line(voice_id, text, processing="cinematic"):
    """Record the owner's own line in one voice, dry and over jazz, as that card's 'Your line' sample."""
    from . import music_release_media
    text = " ".join(text.split())
    music_release_media.Cue(0, text, voice_id, "in character", processing)
    row = music_casting.read(voice_id)
    job = _job("line", voice_id=voice_id, character=row["character"], total=1,
               detail=f"Recording {row['character']}")

    def work():
        folder = music_casting.directory(voice_id)
        with tempfile.TemporaryDirectory(dir=folder) as work_dir:
            take = Path(work_dir) / "line.wav"
            music_casting.synth(voice_id, text, take, emotion="in character", audition=True)
            mixed = Path(work_dir) / "line-jazz.wav"
            has_bed = over_jazz(take, mixed, processing)
            take.replace(folder / "line.wav")
            if has_bed:
                mixed.replace(folder / "line-jazz.wav")
        with music_casting.LOCK:
            current = music_casting.read(voice_id)
            current["line"] = {"text": text, "processing": processing, "at": time.time()}
            music_casting.save(current)
        _update(job, done=1, voices=[voice_id])

    EXECUTOR.submit(_run, job, work)
    return job


def submit_scene(brief, genre="", engine=None, form=""):
    """Write a short opening with the cast and record it with every acting engine, over jazz.

    `engine` is accepted from older callers and ignored: every take is recorded so the owner can pick by ear."""
    from . import music_director, music_scene
    genre = genre if genre in music_director.GENRES else music_director.genre_of(brief)
    if form not in ("", *music_scene.FORMS):
        raise ValueError("Choose a thought, an exchange, a quote, or leave it to ORION.")
    if not 3 <= len(brief.strip()) <= 1500:
        raise ValueError("Say in a few words what the scene should be about, or leave it to ORION.")
    if not music_scene.named_characters(brief):
        music_scene.cast_for_scene()     # nobody named and nobody cast: say so at once
    job = _job("scene", character="Scene", total=1 + len(music_scene.ENGINES), detail="Writing the scene")

    def work():
        cast = music_scene.scene_cast(brief, progress=lambda text: _update(job, detail=text))
        _update(job, detail="Writing the scene")
        scene = music_scene.write(brief, genre=genre, cast=cast, form=form)
        music_scene.save(scene)
        _update(job, done=1, scene=scene["id"], detail=f"Recording “{scene['title']}”")
        music_scene.record_takes(scene, progress=lambda text: _update(job, detail=text, done=job["done"] + 1))
        _update(job, done=job["total"])

    EXECUTOR.submit(_run, job, work)
    return job
