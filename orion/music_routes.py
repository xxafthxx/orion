"""Music Studio HTTP endpoints, mounted under Orion's desktop session boundary."""
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import music

router = APIRouter()


class Track(BaseModel):
    title: str
    caption: str
    seconds: int = 240


class Action(BaseModel):
    command: str
    caption: str | None = None


@router.get("/music-studio")
def studio():
    return FileResponse(music.config.UI / "music.html")


@router.get("/api/music")
def status():
    return {"tracks": music.list_tracks(), "service": music.discover(), "resources": music.resources()}


@router.post("/api/music")
def create(track: Track):
    try:
        return music.enqueue(track.title, track.caption, track.seconds)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class Album(BaseModel):
    title: str
    captions: list[str]
    minutes: float
    auto_package: bool = False


@router.post("/api/music/albums")
def create_album(album: Album):
    try:
        return music.queue_album(album.title, album.captions, album.minutes, auto_package=album.auto_package)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/music/{track_id}/audio")
def audio(track_id: str):
    try:
        path = music.job_dir(track_id) / "original.flac"
    except ValueError as exc:
        raise HTTPException(404, "Track not found.") from exc
    if not path.is_file():
        raise HTTPException(404, "Audio is not available.")
    return FileResponse(path, media_type="audio/flac")

# Limit encoding to one package at a time on this workstation.
executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="music-package")
renders = {}
render_lock = Lock()


class DialogueCue(BaseModel):
    seconds: float
    text: str = Field(max_length=500)
    voice: str = "first-voice"
    emotion: str = Field(default="underplayed", max_length=160)
    processing: str = "vintage"


class Package(BaseModel):
    title: str = ""
    height: int = 1080
    fps: int = 24
    dialogue: bool = False
    artwork_id: str = Field(default="", max_length=32)
    artwork_prompt: str = Field(default="", max_length=6000)
    cues: list[DialogueCue] = Field(default_factory=list, max_length=24)
    description: str = Field(default="", max_length=1700)
    review_candidate: bool = False
    motion: bool = False


@router.post("/api/music/packages/{package_id}")
def package_start(package_id: str, setup: Package):
    from . import music_casting, music_package, music_release_media

    tracks = music_package.ready(package_id)
    if not tracks or any(row["state"] != "complete" or row["review"] == "rejected" for row in tracks):
        raise HTTPException(422, "All tracks must be complete and eligible for a review package.")
    if not setup.review_candidate and any(row["review"] != "approved" for row in tracks):
        raise HTTPException(422, "Approve all tracks or choose a review candidate.")
    if setup.artwork_id and setup.artwork_prompt.strip():
        raise HTTPException(422, "Choose supplied artwork or a generation prompt.")
    try:
        music_release_media.artwork_source(setup.artwork_id)
        cues = [music_release_media.Cue(**cue.model_dump()) for cue in setup.cues]
        for voice in ([cue.voice for cue in cues] or (["first-voice"] if setup.dialogue else [])):
            music_casting.approved(voice)
    except FileNotFoundError as exc:
        raise HTTPException(422, "Select a registered and owner-approved Studio voice.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    with render_lock:
        if any(not render.done() for render in renders.values()):
            raise HTTPException(409, "A music package is already rendering.")
        renders[package_id] = executor.submit(music_package.build, package_id, setup.title,
                                              height=setup.height, fps=setup.fps, dialogue=setup.dialogue,
                                              artwork_id=setup.artwork_id, artwork_prompt=setup.artwork_prompt,
                                              cues=cues, description=setup.description,
                                              review_candidate=setup.review_candidate, motion=setup.motion)
    return {"state": "rendering"}


@router.get("/api/music/packages/{package_id}")
def package_status(package_id: str):
    from . import music_package

    try:
        directory = music_package.folder(package_id)
    except ValueError as exc:
        raise HTTPException(404, "Package not found.") from exc
    with render_lock:
        render = renders.get(package_id)
    if render and not render.done():
        try:
            detail = (directory / "stage.txt").read_text(encoding="utf-8")
        except OSError:
            detail = ""
        return {"state": "rendering", "detail": detail}
    if render and render.exception():
        return {"state": "failed", "error": str(render.exception())[:500]}
    tracks = music_package.ready(package_id)
    if tracks and tracks[0].get("package_state") == "rendering":
        return {"state": "rendering"}
    manifest = directory / "publishing.json"
    if manifest.is_file():
        package = json.loads(manifest.read_text(encoding="utf-8"))
        assets = package.get("assets", music_package.ASSETS)
        description = (directory / "description.txt").read_text(encoding="utf-8") if "description.txt" in assets else ""
        streams = package.get("stream_timing") or {}
        return {"state": "complete",
                "assets": sorted(name for name in assets if name in music_package.ASSETS and (directory / name).is_file()),
                "edit": {"title": package.get("title", ""),
                         "description": description.split("\n\nChapters\n", 1)[0].split("\n\nTracklist\n", 1)[0][:1700],
                         "artwork": package.get("artwork", {}),
                         "height": streams.get("video", {}).get("height", 1080),
                         "cues": (package.get("dialogue") or {}).get("cues", [])}}
    if tracks and tracks[0].get("package_state") == "review required":
        return {"state": "review required", "error": tracks[0].get("package_error")}
    return {"state": "not built"}


@router.get("/api/music/packages/{package_id}/{asset}")
def package_asset(package_id: str, asset: str):
    from . import music_package

    if asset not in package_status(package_id).get("assets", []):
        raise HTTPException(404, "Package asset not found.")
    return FileResponse(music_package.folder(package_id) / asset)

class DialogueSearch(BaseModel):
    query: str


@router.get("/api/music/dialogue/candidates")
def dialogue_candidates():
    from . import music_rights

    return music_rights.list_candidates()


@router.post("/api/music/dialogue/search")
def dialogue_search(search: DialogueSearch):
    import httpx

    from . import music_rights

    try:
        return music_rights.discover(search.query)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, "The Library of Congress search is unavailable.") from exc

class Research(BaseModel):
    query: str
    region: str = "US"


@router.post("/api/music/research/search")
def music_research(search: Research):
    from . import music_research

    try:
        return music_research.opportunity(search.query, search.region)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc


@router.get("/api/music/analytics/latest")
def analytics_latest():
    from . import music_analytics

    return music_analytics.latest()


@router.post("/api/music/analytics/import")
async def analytics_import(request: Request, period: str = ""):
    from starlette.concurrency import run_in_threadpool
    from . import music_analytics

    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > music_analytics.MAX_BYTES:
            raise HTTPException(413, "Analytics CSV exceeds 2 MB.")
    try:
        return await run_in_threadpool(music_analytics.snapshot, bytes(body), period)
    except (ValueError, UnicodeError) as exc:
        raise HTTPException(422, str(exc)) from exc

class RightsReview(BaseModel):
    status: str
    fields: dict[str, str] = Field(default_factory=dict)
    evidence_urls: list[str] = Field(default_factory=list, max_length=8)
    owner_attests: bool = False


@router.get("/api/music/dialogue/evidence/{candidate_id}")
def dialogue_evidence(candidate_id: str):
    from . import music_rights

    try:
        return music_rights.archival_evidence(candidate_id)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(404, "Archived catalogue evidence not found.") from exc


@router.post("/api/music/dialogue/review/{candidate_id}")
def dialogue_review(candidate_id: str, decision: RightsReview):
    from . import music_rights

    try:
        return music_rights.record_review(candidate_id, decision.status, decision.fields,
                                        decision.evidence_urls, decision.owner_attests)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Candidate not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc

class CastingDecision(BaseModel):
    status: str


@router.get("/api/music/casting")
def casting_list():
    from . import music_casting
    music_casting.recover()
    rows = []
    for row in music_casting.list_voices():
        folder = music_casting.directory(row["id"])
        provenance = row.get("provenance", {})
        rows.append({"id": row["id"], "character": row["character"], "backend": row["backend"],
                     "status": row["status"], "direction": row["direction"], "stock": row.get("stock"),
                     "performance": row.get("audition"), "transcript": row.get("transcript"),
                     "feedback": provenance.get("owner_feedback"), "line_text": (row.get("line") or {}).get("text"),
                     "designed_from": provenance.get("designed_from"), "variation": provenance.get("variation"),
                     "cast_by": row.get("cast_by"), "created": row.get("created") or (folder / "voice.json").stat().st_mtime,
                     **{asset: (folder / f"{asset}.wav").is_file() for asset in CASTING_ASSETS}})
    return rows


CASTING_ASSETS = ("reference", "audition", "jazz-preview", "line", "line-jazz")


@router.get("/api/music/casting/{voice_id}/{asset}")
def casting_audio(voice_id: str, asset: str):
    from . import music_casting
    if asset.removesuffix(".wav") not in CASTING_ASSETS or not asset.endswith(".wav"):
        raise HTTPException(404)
    try:
        path = music_casting.directory(voice_id) / asset
    except ValueError as exc:
        raise HTTPException(404) from exc
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="audio/wav")


@router.post("/api/music/casting/{voice_id}/decision")
def casting_decision(voice_id: str, decision: CastingDecision):
    from . import music_casting, music_production
    try:
        voice = music_casting.decision(voice_id, decision.status)
    except FileNotFoundError as exc:
        raise HTTPException(404) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    music_production.WAKE.set()
    return {"id": voice_id, "status": voice["status"]}


@router.post("/api/music/casting-import")
async def casting_import(request: Request, character: str, backend: str, direction: str,
                         transcript: str = "", authorization: str = "", attested: bool = False):
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from . import music_casting
    if not attested or not authorization.strip():
        raise HTTPException(422, "Confirm permission for synthetic performance before importing a reference.")
    with TemporaryDirectory() as temporary:
        path = Path(temporary) / "reference.wav"
        with path.open("wb") as stream:
            async for chunk in request.stream():
                stream.write(chunk)
                if stream.tell() > 16 * 1024**2:
                    raise HTTPException(413, "Reference exceeds 16 MiB.")
        try:
            row = music_casting.draft(character, backend, direction, reference=path, transcript=transcript,
                                      authorization=authorization)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
    return {"id": row["id"], "status": row["status"]}


@router.get("/api/music/productions")
def studio_productions():
    from . import music_production
    return music_production.list_jobs()


class ProductionFeedback(BaseModel):
    decision: str
    notes: str


@router.post("/api/music/productions/{job_id}/feedback")
def production_feedback(job_id: str, review: ProductionFeedback):
    from . import music_production
    try:
        return music_production.feedback(job_id, review.decision, review.notes)
    except FileNotFoundError as exc:
        raise HTTPException(404) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc




class CastingDraft(BaseModel):
    character: str
    backend: str
    direction: str = Field(min_length=1, max_length=1000)
    stock: str | None = None


class AuditionSetup(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    emotion: str = Field(default="underplayed", max_length=160)
    intensity: float = Field(default=.45, ge=0, le=1)
    jazz_track_id: str = ""
    processing: str = "vintage"


audition_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="studio-audition")
auditions = {}
audition_lock = Lock()


@router.post("/api/music/casting-drafts")
def casting_draft(setup: CastingDraft):
    from . import music_casting
    try:
        return music_casting.draft(**setup.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/music/casting/{voice_id}/auditions")
def audition_start(voice_id: str, setup: AuditionSetup):
    from . import music_casting, music_release_media
    from .tools import Ctx
    from .tools.studio_production import studio_audition

    with audition_lock:
        if any(not task.done() for task in auditions.values()):
            raise HTTPException(409, "A casting audition is already running.")
        try:
            row = music_casting.read(voice_id)
            music_release_media.Cue(0, setup.text, voice_id, setup.emotion, setup.processing)
            if row["status"] == "approved":
                raise ValueError("Create a new candidate to audition a different performance.")
        except FileNotFoundError as exc:
            raise HTTPException(404, "Voice not found.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        auditions[voice_id] = audition_executor.submit(studio_audition, Ctx(f"manual-{voice_id}"),
                                                       row["character"], voice_id=voice_id,
                                                       **setup.model_dump())
    return {"state": "running"}


@router.get("/api/music/casting-auditions/{voice_id}")
def audition_status(voice_id: str):
    with audition_lock:
        task = auditions.get(voice_id)
    if task is None:
        return {"state": "idle"}
    if not task.done():
        return {"state": "running"}
    if task.exception():
        return {"state": "failed", "error": str(task.exception())[:500]}
    return {"state": "complete"}


class VoiceDesign(BaseModel):
    character: str = Field(min_length=2, max_length=40)
    voice: str = Field(default="", max_length=600)
    direction: str = Field(default="", max_length=400)
    variants: int = Field(default=3, ge=1, le=4)


class VoiceLine(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    processing: str = "cinematic"


@router.get("/api/music/voices/presets")
def voice_presets():
    from . import music_voices
    return music_voices.presets()


@router.get("/api/music/voices/jobs")
def voice_jobs():
    from . import music_voices
    return music_voices.jobs()


@router.post("/api/music/voices/designs")
def voice_design(setup: VoiceDesign):
    from . import music_voices
    try:
        return music_voices.submit_design(**setup.model_dump())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/music/casting/{voice_id}/lines")
def voice_line(voice_id: str, setup: VoiceLine):
    from . import music_voices
    try:
        return music_voices.submit_line(voice_id, setup.text, setup.processing)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Voice not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


class SceneRequest(BaseModel):
    brief: str = Field(min_length=3, max_length=1500)
    genre: str = ""
    engine: str | None = None
    form: str = ""


class SceneTake(BaseModel):
    engine: str = ""


@router.get("/api/music/scenes")
def scenes():
    from . import music_director, music_scene
    return {"scenes": music_scene.list_scenes(), "acting": music_scene.preferred_engine(),
            "forms": list(music_scene.FORMS),
            "genres": [{"id": key, "label": row["label"]} for key, row in music_director.GENRES.items()]}


@router.post("/api/music/scenes")
def scene_create(setup: SceneRequest):
    from . import music_voices
    try:
        return music_voices.submit_scene(setup.brief, setup.genre, setup.engine, setup.form)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/music/scenes/{scene_id}/take")
def scene_take(scene_id: str, choice: SceneTake):
    from . import music_scene
    try:
        return music_scene.choose(scene_id, choice.engine)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Scene not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/music/scenes/{scene_id}/{name}.wav")
def scene_audio(scene_id: str, name: str):
    from . import music_scene
    if name not in {"preview", *(f"take-{take}" for take in music_scene.ENGINES.values())}:
        raise HTTPException(404)
    try:
        path = music_scene.folder(scene_id) / f"{name}.wav"
    except ValueError as exc:
        raise HTTPException(404) from exc
    if not path.is_file():
        raise HTTPException(404)
    return FileResponse(path, media_type="audio/wav")


# ---------- library: releases, waveforms, cancel/resume, Trash ----------

class LibraryDelete(BaseModel):
    kind: str
    id: str = Field(min_length=1, max_length=48)


def _library_call(work, *args):
    try:
        return work(*args)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/api/music/library")
def library():
    from . import music_library
    with render_lock:
        rendering = [key for key, render in renders.items() if not render.done()]
    return {"releases": music_library.releases(), "rendering": rendering, "trash": len(music_library.trash())}


@router.get("/api/music/library/{group_id}/peaks")
def library_peaks(group_id: str):
    from . import music_library, music_package
    path = _library_call(music_package.folder, group_id) / "album.flac"
    if not path.is_file():
        raise HTTPException(404, "No rendered album audio.")
    return music_library.peaks(path)


@router.get("/api/music/{track_id}/peaks")
def track_peaks(track_id: str):
    from . import music_library
    path = _library_call(music.job_dir, track_id) / "original.flac"
    if not path.is_file():
        raise HTTPException(404, "Audio is not available.")
    return music_library.peaks(path)


@router.get("/api/music/scenes/{scene_id}/{name}.peaks")
def scene_peaks(scene_id: str, name: str):
    from . import music_library, music_scene
    if name not in {"preview", *(f"take-{take}" for take in music_scene.ENGINES.values())}:
        raise HTTPException(404)
    path = _library_call(music_scene.folder, scene_id) / f"{name}.wav"
    if not path.is_file():
        raise HTTPException(404)
    return music_library.peaks(path, bins=300)


@router.post("/api/music/library/delete")
def library_delete(item: LibraryDelete):
    from . import music_library
    with render_lock:
        if item.kind == "release" and item.id in renders and not renders[item.id].done():
            raise HTTPException(409, "This release is rendering right now. Wait for it to finish.")
    return _library_call(music_library.delete, item.kind, item.id)


@router.get("/api/music/trash")
def trash_list():
    from . import music_library
    return music_library.trash()


@router.post("/api/music/trash/empty")
def trash_empty():
    from . import music_library
    return _library_call(music_library.empty)


@router.post("/api/music/trash/{entry}/restore")
def trash_restore(entry: str):
    from . import music_library
    return _library_call(music_library.restore, entry)


@router.post("/api/music/trash/{entry}/purge")
def trash_purge(entry: str):
    from . import music_library
    return _library_call(music_library.purge, entry)


@router.post("/api/music/productions/{job_id}/cancel")
def production_cancel(job_id: str):
    from . import music_production
    return _library_call(music_production.cancel, job_id)


@router.post("/api/music/productions/{job_id}/resume")
def production_resume(job_id: str):
    from . import music_production
    return _library_call(music_production.resume, job_id)


@router.post("/api/music/{track_id}")
def update(track_id: str, action: Action):
    try:
        return music.action(track_id, action.command, action.caption)
    except FileNotFoundError as exc:
        raise HTTPException(404, "Track not found.") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
