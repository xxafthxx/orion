"""Durable local production workflow for your music channel."""
import json
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

from . import config, music, music_casting

LOCK = threading.RLock()
WAKE = threading.Event()
worker = None
CANCELLED: set[str] = set()   # cancelled this session: a stage still running must not write the job back

PROFILE = {
    "brand": "your music channel", "tagline": "Sound with Distinction",
    "reference": "the reference playlist",
    "direction": "Executive noir jazz, understated club playing, restrained cinematic acting, rain-lit interiors, "
                 "warm brass against midnight blue. Original fictional characters and dialogue only.",
    "constraints": ["Distinct instrumental tracks", "Cinematic character voices, never ORION's own voice",
                    "Original artwork and dialogue", "Local review package only", "No external publishing"],
}


WORDS = {word: n for n, word in enumerate(("two three four five six seven eight nine ten eleven twelve").split(), 2)}


def root():
    return music.ROOT / "productions"


def file(ident):
    music.job_dir(ident)
    return root() / f"{ident}.json"


def put(row):
    with LOCK:
        if row["id"] in CANCELLED and row.get("state") != "blocked":
            return                          # a stage that was running when the owner cancelled
        path = file(row["id"])
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(row, indent=2, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)


def list_jobs():
    with LOCK:
        return sorted((json.loads(path.read_text(encoding="utf-8")) for path in root().glob("*.json")),
                      key=lambda row: row.get("created", 0))


def feedback(ident, decision, notes):
    if decision not in {"approved", "rejected"} or not 1 <= len(notes.strip()) <= 1000:
        raise ValueError("Provide approval or rejection and a short artistic note.")
    with LOCK:
        job = json.loads(file(ident).read_text(encoding="utf-8"))
        if job["state"] != "review":
            raise ValueError("This production is not ready for artistic review.")
        job["feedback"] = [*job.get("feedback", [])[-9:], {"decision": decision, "notes": notes.strip(), "at": time.time()}]
        put(job)
    return job


ACTIVE = {"casting", "plan", "music", "artwork", "render"}
EXTRA_SECONDS = 10      # per track: covers the crossfade overlap and the silent tail cut at render


def _stop_tracks(ident):
    """Cancel this playlist's music that has not finished; one generating now stops when ACE-Step returns."""
    for row in music.list_tracks():
        if row.get("album") == ident and row["state"] in {"queued", "paused", "generating"}:
            try:
                music.action(row["id"], "cancel")
            except ValueError:
                pass


def cancel(ident):
    """Stop a playlist at its current stage. Resume carries on from the same stage."""
    with LOCK:
        job = json.loads(file(ident).read_text(encoding="utf-8"))
        if job["state"] not in ACTIVE:
            raise ValueError("This playlist is not running.")
        CANCELLED.add(ident)
        job.update(state="blocked", resume_stage=job["state"], cancelled_at=time.time(),
                   detail="Cancelled by the owner. Resume carries on from here.")
        put(job)
    _stop_tracks(ident)
    return job


def resume(ident):
    """Carry on from the stage where the playlist stopped, retrying its music that did not finish."""
    with LOCK:
        job = json.loads(file(ident).read_text(encoding="utf-8"))
        if job["state"] != "blocked":
            raise ValueError("Only a stopped playlist can be resumed.")
        stage = job.get("resume_stage") or ("music" if job.get("plan") else "casting")
        CANCELLED.discard(ident)
        job.update(state=stage if stage in ACTIVE else "casting", attempts={},
                   detail="Resumed by the owner")
        job.pop("resume_stage", None)
        put(job)
    for row in music.list_tracks():
        if row.get("album") == ident and row["state"] in {"failed", "cancelled", "interrupted", "paused"}:
            music.action(row["id"], "retry" if row["state"] != "paused" else "resume")
    start()
    WAKE.set()
    return job


def matches(text):
    text = re.sub(r"\b(?:do not|don[’']t|never) (?:publish|upload)\b", "", text, flags=re.I)
    return bool(re.search(r"\b(music[- ]channel|music studio|studio)\b", text, re.I) and re.search(r"\bplaylist\b", text, re.I)
                and re.search(r"\b(create|make|produce|build|generate)\b", text, re.I)
                and not re.search(r"\b(stop|cancel|delete|publish|upload|don[’']t|do not)\b", text, re.I))


def submit(brief, count=0, minutes=0):
    if not count:
        # "12 tracks", "12-track", "twelve original jazz tracks": up to three words may sit between.
        digits = re.search(r"\b(\d{1,2}|%s)(?:[ -]+[a-z]+){0,3}?[ -]+tracks?\b" % "|".join(WORDS), brief, re.I)
        if digits:
            token = digits[1].lower()
            count = WORDS.get(token, int(token) if token.isdigit() else 0)
        else:
            count = 2 if re.search(r"\b(short|test)\b", brief, re.I) else 6
    if not minutes:
        duration = re.search(r"\b(\d+(?:\.\d+)?)[ -]+(minutes?|seconds?)\b", brief, re.I)
        minutes = (float(duration[1]) / (60 if duration[2].lower().startswith("second") else 1)
                   if duration else count * (.5 if re.search(r"\b(short|test)\b", brief, re.I) else 5))
    seconds = round(minutes * 60)
    if not brief.strip() or not 2 <= count <= 24 or not count * 20 <= seconds <= count * 360:
        raise ValueError("Use 2–24 tracks, with 20 seconds to six minutes of music per track.")
    job = {"id": secrets.token_hex(12), "brief": brief[:3000], "count": count, "seconds": seconds,
           "state": "casting", "attempts": {}, "created": time.time(), "detail": "Casting cinematic character voices"}
    put(job)
    start()
    WAKE.set()
    return job


def advance(job):
    from . import llm, music_director, music_package
    from .music_release_media import Cue

    ident, stage = job["id"], job["state"]
    if stage == "casting":
        music_casting.recover()
        cast = music_casting.production_cast()
        # A scene needs two people. ORION designs the channel's own characters rather than waiting or falling back
        # to a stock assistant voice. Remove from cast in Music Studio takes any of them out again.
        for character in music_casting.DEFAULT_CAST:
            if len({row["character"] for row in cast}) >= 2:
                break
            if character not in {row["character"] for row in cast}:
                job["detail"] = f"Designing the voice of {character}"
                put(job)
                cast.append(music_casting.design(character))
        job.update(state="plan", cast=[row["id"] for row in cast], detail="Developing the playlist locally")
    elif stage == "plan":
        endpoint = urlsplit(config.get("llm.host", "http://localhost:11434"))
        if endpoint.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise RuntimeError("Studio production requires a local Ollama endpoint.")
        cast = [music_casting.approved(voice) for voice in job["cast"]]
        notes = sorted((item for old in list_jobs() for item in old.get("feedback", [])),
                       key=lambda item: item.get("at", 0))[-12:]
        brief = json.dumps({"request": job["brief"], "channel": PROFILE, "owner_feedback": notes}, ensure_ascii=False)
        genre = job.setdefault("genre", music_director.genre_of(job["brief"]))
        direction, tracks = music_director.plan(brief, job["seconds"] / 60, count=job["count"], genre=genre)
        prompt = {"request": job["brief"], "direction": direction, "tracks": [row["title"] for row in tracks],
                  "cast": [{"id": item["id"], "character": item["character"], "acting": item["direction"]}
                           for item in cast],
                  "genre": music_director.GENRES[genre]["label"], "channel": PROFILE, "owner_feedback": notes}
        response = llm.chat(model=llm.model(), think=False, format="json", keep_alive="1s",
                            messages=[{"role": "system", "content": "Plan a local review release. Return JSON with "
                                       "title, artwork and description. Artwork must be an original cinematic "
                                       "still, no words or real likeness. No external material."},
                                      {"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}],
                            options=llm.options(temperature=.5, num_predict=1200))
        release = json.loads(response.message.content)
        # Everything the playlist says is written as one piece by the story writer, in the form he asked for (one
        # story, an opening, dialogue, or none) - 13 Dec 2026; the director no longer writes lines of its own.
        from . import music_scene, music_story
        mode = job.setdefault("dialogue_mode", music_story.mode_of(job["brief"]))
        release["scene"], release["dialogue"] = None, []
        if mode != "none":
            job["detail"] = "Writing the playlist's words"
            put(job)
            actors = (music_story.exchange_cast() if mode == "dialogue" else
                      music_scene.scene_cast(job["brief"], progress=lambda text: job.update(detail=text)))
            words = music_story.write(job["brief"], count=job["count"], genre=genre, cast=actors, mode=mode,
                                      progress=lambda text: job.update(detail=text))
            if mode != "dialogue":       # the exchanges are no opening scene: nothing for the Scenes page
                music_scene.save(words["scene"])
            release["scene"], release["dialogue"] = words["scene"], words["dialogue"]
        if not all(isinstance(release.get(key), str) and release[key].strip() for key in ("title", "artwork", "description")):
            raise ValueError("The release direction needs title, artwork and description.")
        job.update(state="music", plan=tracks, release=release, detail="Producing instrumental tracks")
    elif stage == "music":
        rows = {row["sequence"]: row for row in music_package.ready(ident)}
        length, remainder = divmod(job["seconds"], job["count"])
        with music.LOCK:
            for i, track in enumerate(job["plan"], 1):
                if i not in rows:
                    # Longer than its share: the dead tail is cut and neighbours overlap (music_package.CROSSFADE)
                    rows[i] = music.enqueue(track["title"], track["caption"],
                                            min(360, length + (i <= remainder) + EXTRA_SECONDS),
                                            album=ident, sequence=i, bpm=track["bpm"], key=track["key"],
                                            lyrics=track.get("lyrics", ""),
                                            time_signature=track.get("time_signature", ""),
                                            genre=job.get("genre", "noir"))
                    music.checkpoint(rows[i]["id"], album_title=job["release"]["title"][:100])
        music.start()
        for row in rows.values():
            if row["state"] in {"failed", "interrupted"}:
                if row.get("submitting") or row["state"] == "interrupted":
                    job.update(state="blocked", detail=f"Check uncertain ACE-Step submission for {row['title']}.")
                    return
                key = row["id"]
                if job["attempts"].get(key, 0) >= 1:
                    job.update(state="blocked", detail=f"{row['title']}: {row.get('error', '')}")
                    return
                job["attempts"][key] = 1
                put(job)
                music.action(key, "retry")
        if all(row["state"] == "complete" for row in rows.values()):
            job.update(state="artwork", detail="Generating original local artwork")
    elif stage == "artwork":
        from . import comfyui
        from .tools import Ctx
        art = comfyui.generate(Ctx(f"studio-{ident}"), job["release"]["artwork"][:2000], 1024, 576)
        job.update(state="render", artwork=art["id"], detail="Editing, mixing and verifying the local package")
    elif stage == "render":
        release = job["release"]
        tracks = music_package.ready(ident)
        offset, starts = 0.0, []
        for track in tracks:
            if track["analysis"].get("flags") or abs(track["analysis"]["duration_seconds"] - track["seconds"]) > 1:
                job.update(state="blocked", detail=f"Technical screening requires track review: {track['title']}.")
                return
            starts.append(offset)
            offset += track["analysis"]["duration_seconds"]
        treatment = job.get("processing") or config.get("music.dialogue_processing", "cinematic")
        # The lines at a track change start just after the blend from the track before, where only this track
        # plays under them and ducks for them (inside the blend the fading track would not), said back to back
        # at the intensity the writer gave each. Drafts from before 13 Dec 2026 have one line per track and no
        # track number: line i opens track i + 2 (track 1 holds the scene).
        from . import music_scene
        engine = config.get("music.dialogue_engine", "chatterbox")
        by_track = {}
        for i, line in enumerate(release.get("dialogue") or []):
            by_track.setdefault(line.get("track") or (i + 2 if release.get("scene") else i + 1), []).append(line)
        cues = []
        if job.get("dialogue_mode") == "dialogue":
            # the reference playlist (4 Dec 2026): the first exchange 1.5 s in, the others just after their track has come in;
            # each said plainly by its voice's own engine, the answer a few seconds after the question.
            exchanges = ([(1, release["scene"]["lines"])] if release.get("scene") else []) + sorted(by_track.items())
            for track, lines in exchanges:
                if 1 <= track <= len(tracks):
                    begin = starts[track - 1] + (music_package.CROSSFADE + 1.0 if track > 1 else 1.5)
                    end = starts[track - 1] + tracks[track - 1]["analysis"]["duration_seconds"] - 15
                    cues += music_scene.exchange(lines, begin, gap=4.5 if track == 1 else 6.5, limit=end)
            by_track = {}
        for track, lines in sorted(by_track.items()):
            if not 1 <= track <= len(tracks):
                continue
            begin = starts[track - 1] + (music_package.CROSSFADE + .5 if track > 1 else 1.0)
            said, _ = music_scene.spoken(lines, begin, processing=treatment, engine=engine,
                                         limit=starts[track - 1] + tracks[track - 1]["analysis"]["duration_seconds"] - 15)
            cues += said
        if release.get("scene") and job.get("dialogue_mode") != "dialogue":
            scene_cues, _ = music_scene.timeline(release["scene"], start=.6,
                                                 limit=tracks[0]["analysis"]["duration_seconds"])
            cues = scene_cues + cues
        from .music_director import GENRES
        description = release["description"].strip()
        if (release.get("scene") or {}).get("credit"):    # a quoted line is credited to its author
            credit = f"\n\nOpening words: {release['scene']['credit']}."
            description = description[:1700 - len(credit)] + credit
        result = music_package.build(ident, release["title"], artwork_id=job["artwork"], cues=cues,
                                     description=description[:1700], review_candidate=True, motion=True,
                                     label=GENRES[job.get("genre", "noir")]["label"])
        if not result["stream_timing"] or len(result["chapters"]) != job["count"] or result["fingerprint_screen"]["review_flags"]:
            raise RuntimeError("The rendered package did not pass playlist verification.")
        job.update(state="review", detail="Verified package awaits owner review", assets=result["assets"])


def loop():
    while True:
        WAKE.clear()
        for job in list_jobs():
            if job["state"] in {"review", "blocked"}:
                continue
            before = json.dumps(job, sort_keys=True)
            stage = job["state"]
            try:
                advance(job)
            except Exception as exc:
                count = job["attempts"].get(stage, 0) + 1
                job["attempts"][stage] = count
                job.update(detail=str(exc)[:350])
                if count >= 2:
                    job.update(state="blocked", resume_stage=stage)
            if job["id"] in CANCELLED:
                _stop_tracks(job["id"])         # music the stage queued while it was being cancelled
                continue
            if before != json.dumps(job, sort_keys=True):
                put(job)
        WAKE.wait(12)


def start():
    global worker
    with LOCK:
        if worker is None or not worker.is_alive():
            worker = threading.Thread(target=loop, name="studio-productions", daemon=True)
            worker.start()
