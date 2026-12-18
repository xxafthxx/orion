"""The Music Studio library: everything made, seen as releases, plus a Trash for what the owner deletes.

Deleting never destroys at once: the files move to `data/music/trash/<entry>/` with a note of where they came
from, so Restore puts them back exactly. Only "Delete forever" (the owner's click, confirmed in the page) or
"Empty trash" removes files from disk. Nothing in ORION deletes on its own.

Kinds: a playlist or album (its tracks, its rendered package and its production record), a single track, a scene,
and a dropped voice. Things that are still being made are refused: cancel them first.
"""
import json
from pathlib import Path
import re
import secrets
import shutil
import threading
import time

import numpy as np
import soundfile

from . import music

LOCK = threading.Lock()
KINDS = ("release", "track", "scene", "voice")
PROTECTED_VOICES = {"first-voice"}          # rebuilt from the first package if missing; never trashed


def trash_root():
    return music.ROOT / "trash"


def _entry_dir(entry):
    if not re.fullmatch(r"[a-f0-9]{16}", entry or ""):
        raise ValueError("Invalid trash entry.")
    return trash_root() / entry


# ---------- what exists ----------

def _package_info(group_id):
    from . import music_package
    directory = music_package.folder(group_id)
    manifest = directory / "publishing.json"
    if not manifest.is_file():
        return None
    data = json.loads(manifest.read_text(encoding="utf-8"))
    return {"title": data.get("title", ""), "duration": data.get("duration_seconds", 0),
            "chapters": data.get("chapters", []), "label": (data.get("tags") or [""])[0] if data.get("tags") else "",
            "rendered": manifest.stat().st_mtime,
            "video": (directory / "video.mp4").is_file(),
            "thumbnail": next((name for name in ("thumbnail.jpg", "thumbnail.png", "cover.png")
                               if (directory / name).is_file()), ""),
            "album_audio": (directory / "album.flac").is_file()}


def releases():
    """Every album or playlist with its tracks, production stage and rendered package, newest first."""
    from . import music_production
    groups: dict[str, list] = {}
    for track in music.list_tracks():
        groups.setdefault(track.get("album") or track["id"], []).append(track)
    productions = {job["id"]: job for job in music_production.list_jobs()}
    rows = []
    for ident in {*groups, *productions}:
        tracks = sorted(groups.get(ident, []), key=lambda row: row.get("sequence", 0))
        job = productions.get(ident)
        try:
            package = _package_info(ident)
        except (OSError, ValueError):
            package = None
        title = ((package or {}).get("title") or (job or {}).get("release", {}).get("title")
                 or (tracks[0].get("album_title") if tracks else "")
                 or (re.sub(r" · \d+$", "", tracks[0]["title"]) if tracks else "") or "Untitled")
        created = min([row["created"] for row in tracks] + ([job["created"]] if job else []) or [0])
        rows.append({
            "id": ident, "title": title, "created": created, "package": package,
            "production": {key: job.get(key) for key in ("state", "detail", "genre", "brief", "count", "seconds",
                                                          "feedback", "resume_stage")} if job else None,
            "tracks": [{key: row.get(key) for key in ("id", "title", "state", "review", "seconds", "sequence",
                                                      "error", "caption", "after_generation", "resource_wait",
                                                      "listened", "listen_note")}
                       | {"attempts": len(row.get("attempts_heard") or [])}
                       | {"length": (row.get("analysis") or {}).get("duration_seconds")} for row in tracks],
        })
    return sorted(rows, key=lambda row: row["created"], reverse=True)


# ---------- waveforms ----------

def peaks(path: Path, bins=800):
    """Loudness outline of an audio file for the page's waveform, cached beside it (`<name>.peaks.json`)."""
    cache = path.with_name(path.name + ".peaks.json")
    try:
        if cache.is_file() and cache.stat().st_mtime >= path.stat().st_mtime:
            return json.loads(cache.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    info = soundfile.info(str(path))
    block = max(1, info.frames // bins)
    values = []
    for chunk in soundfile.blocks(str(path), blocksize=block, dtype="float32", always_2d=True):
        values.append(float(np.abs(chunk).max()) if len(chunk) else 0.0)
    top = max(values or [1.0]) or 1.0
    result = {"duration": info.duration, "peaks": [round(v / top, 3) for v in values[:bins + 1]]}
    try:
        cache.write_text(json.dumps(result), encoding="utf-8")
    except OSError:
        pass
    return result


# ---------- trash ----------

def _busy_tracks(tracks):
    return [row["title"] for row in tracks if row["state"] == "generating" or row.get("package_state") == "rendering"]


def _paths(kind, ident):
    """(title, [paths]) of what deleting this would move. Raises ValueError when it may not be deleted now."""
    from . import music_casting, music_production, music_scene
    if kind == "track":
        track = music.load(ident)
        if _busy_tracks([track]):
            raise ValueError("This track is being made right now. Cancel it first.")
        return track["title"], [music.job_dir(ident)]
    if kind == "release":
        music.job_dir(ident)                                        # validates the id
        tracks = [row for row in music.list_tracks() if (row.get("album") or row["id"]) == ident]
        busy = _busy_tracks(tracks)
        if busy:
            raise ValueError(f"{busy[0]} is being made right now. Cancel the playlist first.")
        paths, title = [], ""
        production = music_production.file(ident)
        if production.is_file():
            job = json.loads(production.read_text(encoding="utf-8"))
            if job["state"] in music_production.ACTIVE:
                raise ValueError("This playlist is still being made. Cancel it first.")
            title = job.get("release", {}).get("title", "")
            paths.append(production)
        paths += [music.job_dir(row["id"]) for row in tracks]
        if music.job_dir(ident).is_dir() and music.job_dir(ident) not in paths:
            paths.append(music.job_dir(ident))                       # the rendered package
        if not paths:
            raise FileNotFoundError(ident)
        info = _package_info(ident) if (music.job_dir(ident) / "package").is_dir() else None
        return (info or {}).get("title") or title or (tracks[0]["title"] if tracks else "Playlist"), paths
    if kind == "scene":
        directory = music_scene.folder(ident)
        scene = json.loads((directory / "scene.json").read_text(encoding="utf-8"))
        return scene.get("title", "Scene"), [directory]
    if kind == "voice":
        if ident in PROTECTED_VOICES:
            raise ValueError("This is the channel's first voice; it cannot be deleted.")
        row = music_casting.read(ident)
        if row["status"] != "rejected":
            raise ValueError("Drop the voice from the cast before deleting it.")
        return row["character"], [music_casting.directory(ident)]
    raise ValueError("Unknown kind.")


def delete(kind, ident):
    """Move it to the Trash. Returns the trash entry (Restore puts everything back)."""
    from . import music_casting, music_production
    if kind not in KINDS:
        raise ValueError("Unknown kind.")
    locks = {"track": music.LOCK, "release": music.LOCK, "voice": music_casting.LOCK}
    with LOCK, locks.get(kind, threading.Lock()), music_production.LOCK:
        title, paths = _paths(kind, ident)
        entry = secrets.token_hex(8)
        target = _entry_dir(entry)
        (target / "files").mkdir(parents=True)
        moved = []
        try:
            for i, path in enumerate(paths):
                name = f"{i:02d}-{path.name}"
                shutil.move(str(path), str(target / "files" / name))
                moved.append({"from": path.relative_to(music.ROOT).as_posix(), "name": name})
        except OSError as exc:                       # put back what moved; a half-deleted item helps nobody
            for item in moved:
                shutil.move(str(target / "files" / item["name"]), str(music.ROOT / item["from"]))
            shutil.rmtree(target, ignore_errors=True)
            raise RuntimeError(f"Could not move it to the Trash: {exc}") from exc
        record = {"id": entry, "kind": kind, "item": ident, "title": title, "deleted": time.time(),
                  "items": moved, "size": sum(_size(target / "files" / item["name"]) for item in moved)}
        (target / "entry.json").write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return record


def _size(path: Path):
    if path.is_file():
        return path.stat().st_size
    return sum(item.stat().st_size for item in path.rglob("*") if item.is_file())


def trash():
    rows = []
    for path in sorted(trash_root().glob("*/entry.json")):
        try:
            rows.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return sorted(rows, key=lambda row: row["deleted"], reverse=True)


def restore(entry):
    """Put a trashed item back where it was. Refused if something new took its place."""
    from . import music_casting, music_production
    with LOCK, music.LOCK, music_casting.LOCK, music_production.LOCK:
        directory = _entry_dir(entry)
        record = json.loads((directory / "entry.json").read_text(encoding="utf-8"))
        for item in record["items"]:
            if (music.ROOT / item["from"]).exists():
                raise ValueError(f"Something new is already at {item['from']}; it was not overwritten.")
        for item in record["items"]:
            destination = music.ROOT / item["from"]
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(directory / "files" / item["name"]), str(destination))
        shutil.rmtree(directory)
    return record


def purge(entry):
    """Delete one trashed item from disk for good (the owner's confirmed click)."""
    with LOCK:
        directory = _entry_dir(entry)
        record = json.loads((directory / "entry.json").read_text(encoding="utf-8"))
        shutil.rmtree(directory)
    return record


def empty():
    """Delete everything in the Trash from disk for good (the owner's confirmed click)."""
    removed = [purge(row["id"]) for row in trash()]
    return {"removed": len(removed), "bytes": sum(row.get("size", 0) for row in removed)}
