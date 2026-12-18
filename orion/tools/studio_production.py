"""Conversational tools for durable Studio production and casting auditions."""
import json

from . import Ctx, tool
from .. import music_casting, music_production


@tool("produce_playlist", "Produce a complete music-channel playlist video locally: music, cinematic "
      "opening scene, artwork, render. Genres: noir jazz (default), lo-fi jazz hop, bossa nova lounge; keep the "
      "genre words in the brief. Use for 'make a music-channel playlist', 'a lo-fi episode for the music "
      "channel'.", {
    "brief": {"type": "string"}, "count": {"type": "integer"}, "minutes": {"type": "number"},
}, ["brief"], label="Studio playlist")
def produce_playlist(ctx: Ctx, brief: str, count: int = 0, minutes: float = 0):
    job = music_production.submit(brief, count, minutes)
    return (f"Saved Studio playlist {job['id']}. I'll cast cinematic character voices, make it, and prepare it "
            "for local review. Music Studio shows its progress.")


@tool("studio_scene", "Write a short old-movie opening for the music channel (a thought, a quick exchange or a "
      "line from an old book) and record it with the cast in three actings to hear in Music Studio Scenes. Use for "
      "'write a scene', 'make a movie scene intro'.",
      {"brief": {"type": "string", "description": "What happens, or the mood; optional"}}, [],
      label="Studio scene", background=True)
def studio_scene(ctx: Ctx, brief: str = ""):
    import time
    from .. import music_voices
    job = music_voices.submit_scene(brief or "Surprise me.")
    ctx.progress("Writing and recording the scene")
    while True:
        row = next(item for item in music_voices.jobs() if item["id"] == job["id"])
        if row["state"] in {"done", "failed"}:
            break
        time.sleep(3)
    if row["state"] == "failed":
        raise RuntimeError(row["error"])
    from .. import music_scene
    scene = json.loads((music_scene.folder(row["scene"]) / "scene.json").read_text(encoding="utf-8"))
    return {"title": scene["title"], "setting": scene["setting"], "seconds": scene.get("seconds"),
            "quote_from": scene.get("credit", ""), "takes": "locked voice, Chatterbox and VoiceDesign; the owner "
            "picks one on the page", "where": "Music Studio, Scenes",
            "script": [f"{line['character']}: {line['text']}" for line in scene["lines"]]}


@tool("studio_production_status", "List playlist production stages and casting approvals.", {}, [], label="Studio status")
def studio_production_status(ctx: Ctx):
    return {"playlists": [{key: row.get(key) for key in ("id", "state", "detail")}
                          for row in music_production.list_jobs()[-8:]],
            "cast": [{key: row[key] for key in ("id", "character", "backend", "status")}
                     for row in music_casting.list_voices()]}


@tool("studio_audition", "Create a cinematic character voice for the music channel and audition it over jazz; "
      "it joins the cast. Old-movie presets like The Gentleman, The Lady, The Detective, The Dame, The Tough Guy. "
      "Use for 'make a new voice for the music channel', 'a femme fatale voice'.", {
          "character": {"type": "string"},
          "text": {"type": "string", "description": "Short in-scene line, optional"},
          "voice": {"type": "string", "description": "Age, gender, pitch, texture, accent; optional for presets"},
          "voice_id": {"type": "string", "description": "Re-audition this casting ID instead"},
      }, ["character"], label="Studio audition", background=True)
def studio_audition(ctx: Ctx, character: str, text: str = "", direction: str = "", voice_id: str = "",
                    emotion: str = "underplayed", intensity: float = .45, jazz_track_id: str = "",
                    processing: str = "cinematic", voice: str = ""):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    import soundfile
    from .. import music, music_package, music_release_media

    text = text.strip() or music_casting.PRINT_LINE
    music_release_media.Cue(0, text, voice_id or "probe", emotion, processing)
    created = not voice_id
    if created:
        voice_id = music_casting.design(character, voice, direction, progress=ctx.progress)["id"]
    directory = music_casting.directory(voice_id)
    if not jazz_track_id:
        beds = [row for row in music.list_tracks() if row["state"] == "complete" and row["review"] != "rejected"
                and (music.job_dir(row["id"]) / "original.flac").is_file()]
        jazz_track_id = beds[-1]["id"] if beds else ""
    if jazz_track_id:
        track = music.load(jazz_track_id)
        audio = music.job_dir(jazz_track_id) / "original.flac"
        if track["state"] != "complete" or track["review"] == "rejected" or not audio.is_file():
            raise ValueError("Choose a completed, non-rejected library track for the jazz audition.")
    with TemporaryDirectory(dir=directory) as work:  # no registry lock while the model records
        row = music_casting.read(voice_id)
        if row["status"] == "approved" and not created and not music_casting.designed(row):
            raise ValueError("Audition a new casting candidate to change an approved performance.")
        folder = Path(work) / "mix"
        folder.mkdir()
        dry = folder / "audition.wav"
        preview = folder / "jazz-preview.wav"
        ctx.progress(f"Recording {row['character']}")
        music_casting.synth(voice_id, text, dry, emotion=emotion, intensity=intensity, audition=True)
        if jazz_track_id:
            duration = soundfile.info(dry).duration
            music_package.run(["-nostdin", "-i", str(audio), "-t", str(min(15, duration + 2.5)),
                               "-ar", "48000", "-ac", "2", "bed.flac"], folder, "preparing jazz audition")
            music_release_media.mix_segment("bed.flac", preview.name, [
                {"stem": dry.name, "offset": .5, "processing": processing}], 0, folder, music_package.run)
        dry.replace(directory / dry.name)
        target = directory / preview.name
        if preview.exists():
            preview.replace(target)
        else:
            target.unlink(missing_ok=True)
        with music_casting.LOCK:
            row = music_casting.read(voice_id)
            row.update(audition={"text": text, "emotion": emotion, "intensity": intensity,
                                 "jazz_track_id": jazz_track_id, "processing": processing})
            if not music_casting.designed(row):
                row["status"] = "pending"
            music_casting.save(row)
    if music_casting.designed(row):
        return (f"Done: {row['character']} is in the cast ({voice_id}), with an audition over jazz in Music Studio "
                "casting. Nothing more is needed. (Undo, only if he asks later: Reject in Music Studio.)")
    return f"Audition ready in Music Studio casting: {voice_id}. It needs your approval there."


@tool("studio_cast_voice", "Keep or drop a designed voice in the music channel cast ('drop the Lady voice').",
      {"voice_id": {"type": "string"}, "keep": {"type": "boolean"}}, ["voice_id", "keep"], label="Studio cast")
def studio_cast_voice(ctx: Ctx, voice_id: str, keep: bool):
    row = music_casting.read(voice_id)
    if not music_casting.designed(row):
        raise ValueError("That voice comes from a recording; only the owner approves it in Music Studio casting.")
    row = music_casting.decision(voice_id, "approved" if keep else "rejected")
    music_production.WAKE.set()
    return f"{row['character']} ({voice_id}) is {'in the cast' if keep else 'out of the cast; keep it to undo'}."


@tool("studio_revise_dialogue", "Rewrite one original dialogue beat and re-render a Studio review draft without new music.",
      {"production_id": {"type": "string"}, "beat": {"type": "integer"}, "text": {"type": "string"},
       "emotion": {"type": "string"}}, ["production_id", "beat", "text"], label="Studio dialogue")
def studio_revise_dialogue(ctx: Ctx, production_id: str, beat: int, text: str, emotion: str = "underplayed"):
    import json
    from ..music_release_media import Cue
    with music_production.LOCK:
        job = json.loads(music_production.file(production_id).read_text(encoding="utf-8"))
        if job["state"] != "review" or not 1 <= beat <= len(job["release"]["dialogue"]):
            raise ValueError("Choose a dialogue beat in a completed Studio draft.")
        line = job["release"]["dialogue"][beat - 1]
        Cue(0, text, line["voice"], emotion)
        if len(text.split()) > 12:
            raise ValueError("Keep the acting line within twelve words.")
        line.update(text=text, emotion=emotion)
        job.update(state="render", detail="Revising one dialogue cue")
        job["attempts"].pop("render", None)
        music_production.put(job)
    music_production.start()
    music_production.WAKE.set()
    return "Dialogue revision queued. Saved music and artwork will be reused."


@tool("compare_studio_voices", "Audition the first voice, Qwen3-TTS Reference and VoiceDesign, Chatterbox and Turbo "
      "with the same fictional scene and jazz bed. Also previews a locked-camera rain shot when requested.",
      {"brief": {"type": "string"}, "track_id": {"type": "string"}}, ["brief"],
      label="Studio casting comparison", background=True)
def compare_studio_voices(ctx: Ctx, brief: str, track_id: str = ""):
    from .. import music, music_audition_suite
    report = music_audition_suite.run(brief, ctx.progress, track_id)
    count = sum("file" in take for take in report["takes"].values())
    return f"Studio audition {report['id']}: {count} of {len(report['takes'])} takes ready for owner review."



@tool("studio_replace_zoom", "Make a separate fixed-camera cut of a finished Music Studio playlist, "
      "with rain confined to its window and the original soundtrack copied unchanged.",
      {"package_id": {"type": "string"}}, ["package_id"], label="Studio locked-camera cut", background=True)
def studio_replace_zoom(ctx: Ctx, package_id: str):
    from .. import music_audition_suite
    ctx.progress("Keeping the original soundtrack and locking the camera")
    motion, seconds = music_audition_suite.revised_picture(package_id)
    return f"Local alternate cut of {seconds:.0f} seconds is ready: {motion}."

