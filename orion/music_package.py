"""Master approved tracks and prepare a local YouTube review package."""
from __future__ import annotations

import contextvars
import json
import shutil
import subprocess
import tempfile
import time
from threading import Lock
from pathlib import Path
import re
from pathlib import Path

import soundfile

from . import config, control, music, music_fingerprint, music_release_media, video

BRAND = "your music channel"
ORIGINAL_DIALOGUE = (
    "At midnight, the elevator stopped on every floor except ours. "
    "I asked the night porter about it. He said the building had learned to keep a confidence."
)
RENDER_LOCK = Lock()
ASSETS = {"album.flac", "video.mp4", "cover.png", "thumbnail.png", "thumbnail.jpg", "thumbnail-alt.jpg",
          "publishing.json", "description.txt", "dialogue.srt", "artwork-original.png", "quality.json"}


def folder(package_id):
    return music.job_dir(package_id) / "package"


def artwork(title, directory, width, height):
    from PIL import Image, ImageDraw, ImageFont

    def font(name, size):
        return ImageFont.truetype(f"C:/Windows/Fonts/{name}.ttf", max(12, int(size * height)))

    image = Image.new("RGB", (width, height), "#1b2022")
    draw = ImageDraw.Draw(image)
    gold, ivory = "#c3a46e", "#f0e5cd"
    cx, cy, unit = width // 2, int(height * .34), height / 14
    def box(x, y, w, h):
        return (cx + x * unit, cy + y * unit, cx + (x + w) * unit, cy + (y + h) * unit)

    draw.rectangle(box(-1.25, -1.65, 2.5, 1.1), fill=gold)
    draw.rounded_rectangle(box(-1.7, -.65, 3.4, .26), radius=int(unit / 8), fill=gold)
    draw.ellipse(box(-.65, -.18, 1.3, 1.3), outline=gold, width=max(2, int(unit / 14)))
    draw.line((cx, cy + .47 * unit, cx + .34 * unit, cy + .16 * unit), fill=gold, width=max(2, int(unit / 12)))
    draw.text((cx, height * .54), BRAND.upper(), font=font("arial", .026), fill=gold, anchor="mm")
    size = .085
    typeface = font("georgia", size)
    while typeface.getlength(title) > width * .83 and size > .018:
        size *= .9
        typeface = font("georgia", size)
    draw.text((cx, height * .65), title, font=typeface, fill=ivory, anchor="mm")
    draw.text((cx, height * .79), "Sound with Distinction.", font=font("georgiai", .035), fill=ivory, anchor="mm")
    image.save(directory)


def stamp(seconds):
    whole = int(seconds)
    return f"{whole // 3600}:{whole // 60 % 60:02}:{whole % 60:02}" if whole >= 3600 else f"{whole // 60:02}:{whole % 60:02}"


def ready(package_id):
    tracks = music.list_tracks()
    return sorted((track for track in tracks if (track["album"] or track["id"]) == package_id),
                  key=lambda track: track["sequence"])


# The album's mastering, after the voices are mixed in: a sub-sonic cut, a little less boxiness, a touch of air, and
# light glue compression so voice, room and band sound like one recording (owner, 7 Dec 2026: "I don't feel it's
# properly mixed and mastered"). Tracks are first matched at TRACK_LUFS; the master then gains to music.master_lufs.
TRACK_LUFS = -18.0
# The tone of each track is set by `tone_correction` (13 Dec 2026: "not crisp", the album measured 10-15 dB darker
# above 4 kHz than a normal recording and 8 dB heavy at 60-120 Hz); the master keeps the sub cut and the glue.
MASTER_TONE = ("highpass=f=28,"
               "acompressor=threshold=0.18:ratio=1.6:attack=30:release=300:knee=4:makeup=1")
TRUE_PEAK = -1.0          # dBTP ceiling of the master (streaming services ask for -1)
CROSSFADE = 4.0           # seconds neighbouring tracks overlap: no dead air, no cold starts (13 Dec 2026)
TAIL_DB = -42.0           # a track's music has ended once its level stays under this (dBFS, 100 ms RMS); a slow
                          # decay under it is replaced by the crossfade (-50 left two blends sagging to -55 dB)
LAST_TAIL_DB = -55.0      # the album's last track keeps its natural decay
# Long-term balance a finished jazz record sits near: band level (dB per Hz) against 500 Hz-1 kHz. Roughly pink
# (-3 dB an octave) with a gentle extra roll-off above 2 kHz; acoustic jazz is warmer than pop, not dull.
TONE_TARGET = ((40, 11.0), (80, 10.0), (160, 7.0), (315, 3.5), (1250, -2.5), (2500, -6.5), (5000, -11.0),
               (10000, -16.0), (16000, -21.0))
TONE_SHARE = .85          # move 85% of the way to the target: fix the balance, keep the track's own colour
TONE_LIMITS = (-6.0, 6.0)  # largest cut and boost per band (a bigger lift of the top end raises the model's hiss)
# Largest boost at 4 kHz and up. +6 dB on the 10 kHz bell and again on the 16 kHz shelf lifted ACE-Step's hiss and
# ringing by up to ~12 dB (14 Dec 2026, the owner: "screeching ... like haunted"); cuts up there stay free.
TOP_BOOST = (4000, 2.5)


def classic():
    """True when the album is mastered as the reference playlist was (4 Dec 2026, the owner's best playlist; 14 Dec:
    "the first ever playlist we did was the best music quality"): each track keeps its own tone, nothing is added on
    the master, and the album sits at music.master_lufs (-16). The tone moves and the master shelf of 7-13 Dec
    ("bright") left the album 4 dB thinner in the bass and 5-8 dB brighter above 2 kHz than the reference playlist."""
    return config.get("music.master", "classic") != "bright"


def tone_correction(path):
    """EQ moves that bring a track's long-term spectrum toward TONE_TARGET: [(centre Hz, dB)]. The level change
    this causes is undone by the loudness match that follows."""
    import numpy as np

    audio, rate = soundfile.read(path, dtype="float32", always_2d=True)
    mono, size = audio.mean(1), 1 << 14
    if len(mono) < size * 4:
        return []
    window, power = np.hanning(size), np.zeros(size // 2 + 1)
    for at in range(0, len(mono) - size, size * 2):
        power += np.abs(np.fft.rfft(mono[at:at + size] * window)) ** 2
    freqs = np.fft.rfftfreq(size, 1 / rate)

    def level(low, high):
        part = power[(freqs >= low) & (freqs < high)]
        return 10 * np.log10(part.mean() + 1e-20)

    reference = level(500, 1000)
    moves = [(centre, TONE_SHARE * (target - (level(centre / 2 ** .5, centre * 2 ** .5) - reference)))
             for centre, target in TONE_TARGET if centre * 2 ** .5 < rate / 2]
    return [(centre, round(max(TONE_LIMITS[0], min(TOP_BOOST[1] if centre >= TOP_BOOST[0] else TONE_LIMITS[1], move)), 1))
            for centre, move in moves]


def tone_filters(moves):
    """The moves as FFmpeg filters: shelves at the ends, octave-wide bells between."""
    parts = []
    for n, (centre, gain) in enumerate(moves):
        if abs(gain) < .3:
            continue
        if n == 0:
            parts.append(f"lowshelf=f={centre * 1.4:.0f}:t=q:w=0.7:g={gain}")
        elif n == len(moves) - 1:
            parts.append(f"highshelf=f={centre / 1.4:.0f}:t=q:w=0.7:g={gain}")
        else:
            parts.append(f"equalizer=f={centre}:t=o:w=1:g={gain}")
    return ",".join(parts)


def music_ends(path, floor=TAIL_DB):
    """Seconds into the file where the music has died away (ACE-Step often leaves 5-11 s of silence at the end)."""
    import numpy as np

    audio, rate = soundfile.read(path, dtype="float32", always_2d=True)
    mono, step = audio.mean(1), rate // 10
    usable = len(mono) // step * step
    rms = np.sqrt((mono[:usable].reshape(-1, step) ** 2).mean(1))
    loud = np.nonzero(rms > 10 ** (floor / 20))[0]
    return len(mono) / rate if not len(loud) else min(len(mono) / rate, (loud[-1] + 1) * step / rate + 1.0)


def prepare_track(path, index, count, directory):
    """One album track: cut its dead tail, balance its tone, match its loudness, and shape its ends for the
    crossfade (the first fades in, the last fades out; the others are blended by `crossfade_graph`)."""
    end = music_ends(path, LAST_TAIL_DB if index == count - 1 else TAIL_DB)
    if end < CROSSFADE * 3:
        raise ValueError(f"{Path(path).name} has under {CROSSFADE * 3:.0f} seconds of music.")
    toned = f"toned-{index}.flac"
    eq = "" if classic() else tone_filters(tone_correction(path))
    run(["-nostdin", "-i", str(path), "-af", f"aresample=48000,atrim=end={end:.3f}" + (f",{eq}" if eq else ""),
         "-ac", "2", toned], directory, "balancing album track")
    # Every track meets the album at the same loudness before mastering, so no track jumps out or sinks.
    level = max(-12.0, min(12.0, TRACK_LUFS - loudness(Path(directory) / toned)))
    fade_in = 1.35 if index == 0 else .02
    fade_out = min(4.0, end / 4) if index == count - 1 else 1.0
    segment = f"segment-{index}.flac"
    run(["-nostdin", "-i", toned, "-af", f"volume={level:.2f}dB,afade=d={fade_in},"
         f"afade=t=out:st={end - fade_out:.3f}:d={fade_out}", "-ac", "2", segment], directory,
        "preparing album track")
    (Path(directory) / toned).unlink(missing_ok=True)
    return segment


def joined(lengths):
    """Where each track starts on the released album, and its total length, with CROSSFADE overlaps."""
    starts, at = [], 0.0
    for length in lengths:
        starts.append(at)
        at += length - CROSSFADE
    return starts, at + CROSSFADE


def crossfade_graph(count):
    """FFmpeg graph that blends input i into i+1 over CROSSFADE seconds (equal power); ends at [mix]."""
    if count == 1:
        return "[0:a]aformat=sample_rates=48000:channel_layouts=stereo,anull"
    parts, previous = [], "[0:a]"
    for i in range(1, count):
        parts.append(f"{previous}[{i}:a]acrossfade=d={CROSSFADE}:c1=qsin:c2=qsin"
                     + ("" if i == count - 1 else f"[x{i}]"))
        previous = f"[x{i}]"
    return ";".join(parts)


def loudness(path):
    """Integrated loudness (LUFS) of a file, measured by FFmpeg's EBU R128 meter."""
    result = subprocess.run([video.ffmpeg(), "-hide_banner", "-nostdin", "-i", str(path), "-af", "ebur128=framelog=quiet",
                             "-f", "null", "-"], capture_output=True, text=True, check=True,
                            timeout=int(config.get("music.render_timeout_seconds", 7200)),
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    summary = result.stderr[result.stderr.rfind("Summary:"):]
    match = re.search(r"I:\s*(-?[0-9.]+|-inf) LUFS", summary)
    if not match or match.group(1) == "-inf":
        raise RuntimeError(f"{Path(path).name} has no measurable loudness.")
    return float(match.group(1))


def run(args, directory, stage):
    (directory.parent / "stage.txt").write_text(stage, encoding="utf-8")
    # Drain diagnostics to a file; FFmpeg can fill a Windows pipe before it exits.
    with tempfile.TemporaryFile() as logs:
        process = subprocess.Popen([video.ffmpeg(), "-hide_banner", "-loglevel", "error", "-y", *args],
                                   cwd=directory, stdout=subprocess.DEVNULL, stderr=logs,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + int(config.get("music.render_timeout_seconds", 7200))
        try:
            while process.poll() is None:
                if time.monotonic() >= deadline:
                    raise RuntimeError(f"FFmpeg timed out while {stage}.")
                control.sleep(.2)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
        if process.returncode:
            logs.seek(max(0, logs.tell() - 1500))
            raise RuntimeError(f"FFmpeg failed while {stage}: {logs.read().decode('utf-8', 'replace').strip()}")


def encode_artwork(directory, fps, *, rain=False):
    from . import music_motion

    inputs, motion = music_motion.shot_args(directory, fps, rain)
    run(["-nostdin", *inputs, "-t", "4", "-an", "-c:v", "libx264", "-threads", "4",
         "-preset", "medium", "-tune", "stillimage", "-pix_fmt", "yuv420p",
         "-g", str(fps * 2), "-bf", "0", "still.mp4"], directory, "encoding artwork")
    return motion


def verify_timing(path, expected, fps):
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    response = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "stream=codec_type,codec_name,start_time,duration,width,height,avg_frame_rate,nb_frames,sample_rate,channels",
         "-of", "json", str(path)], capture_output=True, text=True, check=True, timeout=30,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    streams = {stream["codec_type"]: stream for stream in json.loads(response.stdout)["streams"]}
    tolerance = max(.15, 3 / fps)
    for name in ("audio", "video"):
        stream = streams[name]
        if abs(float(stream["start_time"])) > tolerance or abs(float(stream["duration"]) - expected) > tolerance:
            raise RuntimeError(f"The exported {name} timing does not match the master.")
    return streams


# The release's genre as it reads on artwork and in the listing ("Lo-fi Jazz Hop"); set per build.
LABEL = contextvars.ContextVar("music_label", default="Executive Noir Jazz")


def build(package_id, title="", *, height=1080, fps=24, dialogue=False, automatic=False,
          artwork_id="", artwork_prompt="", cues=(), description="", review_candidate=False, motion=False,
          label="Executive Noir Jazz"):
    LABEL.set(label or "Executive Noir Jazz")
    with RENDER_LOCK:
        destination = folder(package_id)
        destination.mkdir(parents=True, exist_ok=True)
        stage = destination / "stage.txt"
        try:
            with tempfile.TemporaryDirectory(prefix="render-", dir=destination) as staging:
                directory = Path(staging)
                result = _build(package_id, title, height, fps, dialogue, automatic, artwork_id, artwork_prompt,
                                tuple(cues), description, review_candidate, directory, motion)
                if result["dialogue"]:
                    from . import music_casting
                    for cue in result["dialogue"]["cues"]:
                        if cue.get("voice"):            # ambience beds have no voice
                            music_casting.approved(cue["voice"])
                names = sorted(name for name in ASSETS - {"publishing.json"} if (directory / name).is_file())
                result["assets"] = sorted([*names, "publishing.json"])
                manifest = directory / "publishing.json"
                manifest.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
                for name in [*names, *(cue["stem"] for cue in ((result["dialogue"] or {}).get("cues") or []))]:
                    (directory / name).replace(destination / name)
                manifest.replace(destination / manifest.name)
                return result
        finally:
            stage.unlink(missing_ok=True)


def _build(package_id, title, height, fps, dialogue, automatic, artwork_id, artwork_prompt, cues, description,
           review_candidate, directory, motion):
    tracks = ready(package_id)
    if not tracks or any(row["state"] != "complete" for row in tracks):
        raise ValueError("All tracks must be complete before packaging.")
    if automatic:
        if any(not row.get("auto_package") or row["review"] == "rejected" or row["analysis"].get("flags")
               or abs(row["analysis"].get("duration_seconds", 0) - row["seconds"]) > 3 for row in tracks):
            raise ValueError("Automatic technical checks require audition before this album can be packaged.")
    elif review_candidate:
        if any(row["review"] == "rejected" for row in tracks):
            raise ValueError("A rejected track cannot enter a review candidate.")
    elif any(row["review"] != "approved" for row in tracks):
        raise ValueError("Approve all tracks in this album before packaging.")
    if height not in {1080, 2160} or fps not in {24, 25, 30}:
        raise ValueError("Choose 1080p or 2160p and a frame rate of 24, 25 or 30.")
    title = " ".join((title.strip() or (tracks[0].get("album_title") or tracks[0]["title"].rsplit(" · ", 1)[0])).split())[:100]
    if len(cues) > 24 or len(description) > 1700:
        raise ValueError("Use up to 24 short dialogue cues and a description of at most 1700 characters.")
    if artwork_id and artwork_prompt.strip():
        raise ValueError("Choose supplied artwork or a generation prompt.")
    if artwork_prompt.strip():
        from . import comfyui
        from .tools import Ctx

        (directory.parent / "stage.txt").write_text("generating original artwork", encoding="utf-8")
        generated = comfyui.generate(Ctx(f"music-art-{package_id}"), artwork_prompt.strip(), 1024, 576)
        artwork_id = generated["id"]
    source_art = music_release_media.artwork_source(artwork_id)
    master = directory / "album.flac"
    # `seconds` counts the album as the tracks were generated (dialogue cues are placed on that clock); the
    # released album is shorter: dead tails are cut and neighbours overlap by CROSSFADE (see `joined`).
    seconds, hashes, segments, originals = 0.0, set(), [], []
    for i, track in enumerate(tracks):
        if track["sha256"] in hashes:
            raise ValueError("This album has byte-identical tracks.")
        hashes.add(track["sha256"])
        path = music.job_dir(track["id"]) / "original.flac"
        originals.append((track["title"], path))
        duration = soundfile.info(path).duration
        if not duration or not track["analysis"] or track["analysis"]["integrated_lufs"] == "-inf":
            raise ValueError(f"{track['title']} failed technical checks.")
        segment = prepare_track(path, i, len(tracks), directory)
        segments.append((segment, seconds, seconds + soundfile.info(directory / segment).duration))
        seconds += duration
    (directory.parent / "stage.txt").write_text("comparing audio fingerprints", encoding="utf-8")
    quality = music_fingerprint.screen(originals)
    if automatic and quality["review_flags"]:
        raise ValueError("Possible track duplication requires audition before automatic packaging.")
    (directory / "quality.json").write_text(json.dumps(quality, indent=2, ensure_ascii=False), encoding="utf-8")
    if dialogue and not cues:
        cues = (music_release_media.Cue(1.2, ORIGINAL_DIALOGUE, "first-voice"),)
    if cues:
        (directory.parent / "stage.txt").write_text("synthesizing original dialogue", encoding="utf-8")
    recorded = music_release_media.produce_dialogue(cues, directory, seconds) if cues else []
    sequence = []
    for i, (segment, start, end) in enumerate(segments):
        assigned = [cue for cue in recorded if start <= cue["offset"] < end]
        if any(cue["offset"] + cue["duration"] + .10 > end for cue in assigned):
            raise ValueError("A dialogue cue crosses a track boundary. Move the cue earlier or into the next track.")
        if assigned:
            mixed = f"mixed-{i}.flac"
            music_release_media.mix_segment(segment, mixed, assigned, start, directory, run)
            segment = mixed
        sequence.append(segment)
    lengths = []
    for i, segment in enumerate(sequence):
        actual = soundfile.info(directory / segment).duration
        expected = segments[i][2] - segments[i][1]
        if abs(actual - expected) > .05:
            raise RuntimeError(f"Track {i + 1} changed duration during dialogue mixing: {actual:.3f}s versus "
                               f"{expected:.3f}s.")
        lengths.append(actual)
    starts, seconds = joined(lengths)
    chapters = [{"start": round(starts[i] + (CROSSFADE / 2 if i else 0), 3), "title": track["title"]}
                for i, track in enumerate(tracks)]
    for cue in recorded:                     # the generation clock -> the released album's clock
        i = next((i for i, (_, start, end) in enumerate(segments) if start <= cue["offset"] < end), None)
        if i is None:
            raise ValueError("A dialogue cue falls in a track's silent tail. Move it earlier in the track.")
        cue["offset"] = round(cue["offset"] - segments[i][1] + starts[i], 3)
    run(["-nostdin", *[arg for segment in sequence for arg in ("-i", segment)], "-filter_complex",
         crossfade_graph(len(sequence)) + f",{'anull' if classic() else MASTER_TONE}[out]", "-map", "[out]",
         "-ar", "48000", "-ac", "2", "album.pre.flac"], directory, "joining and mastering album")
    # One fixed gain to the release loudness, then a limiter run at four times the sample rate so it also catches
    # the peaks between samples (true peak; the 48 kHz limiter let -0.5 dBTP through on 13 Dec 2026), set 0.4 dB under
    # TRUE_PEAK for what resampling back to 48 kHz adds (measured -1.2 dBTP with it, -0.8 without). Nothing rides
    # the level up and down (the one-pass loudnorm used before did, under the scene and between tracks).
    gain = float(config.get("music.master_lufs", -16)) - loudness(directory / "album.pre.flac")
    run(["-nostdin", "-i", "album.pre.flac", "-af",
         f"volume={max(-20.0, min(20.0, gain)):.2f}dB,aresample=192000,"
         f"alimiter=limit={10 ** ((TRUE_PEAK - .4) / 20):.4f}:attack=5:release=80:level=disabled,aresample=48000",
         "-ar", "48000", "-ac", "2", "album.tmp.flac"], directory, "limiting the album master")
    (directory / "album.pre.flac").unlink(missing_ok=True)
    master_info = soundfile.info(directory / "album.tmp.flac")
    if abs(master_info.duration - seconds) > .05 or master_info.channels != 2:
        raise RuntimeError(f"Master verification expected {seconds:.3f}s of stereo audio, "
                           f"received {master_info.duration:.3f}s across {master_info.channels} channels.")
    (directory / "album.tmp.flac").replace(master)
    width = height * 16 // 9
    art = music_release_media.image_derivatives(source_art, title, directory, width, height, artwork, LABEL.get())
    if artwork_prompt.strip():
        art["prompt"] = artwork_prompt.strip()
    art["motion"] = encode_artwork(directory, fps, rain=motion)
    run(["-nostdin", "-stream_loop", "-1", "-i", "still.mp4", "-i", master.name, "-map", "0:v:0", "-map", "1:a:0",
         "-t", f"{master_info.duration:.6f}", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
         "-movflags", "+faststart", "video.tmp.mp4"], directory, "rendering album video")
    run(["-nostdin", "-xerror", "-i", "video.tmp.mp4", "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
              directory, "decoding album video for verification")
    timing = verify_timing(directory / "video.tmp.mp4", master_info.duration, fps)
    if timing:
        picture, sound = timing["video"], timing["audio"]
        expected_frames = round(master_info.duration * fps)
        if ((picture["width"], picture["height"]) != (width, height) or
                abs(int(picture["nb_frames"]) - expected_frames) > 2 or
                sound["sample_rate"] != "48000" or sound["channels"] != 2):
            raise RuntimeError("The export resolution, frame count or audio format failed verification.")
    (directory / "video.tmp.mp4").replace(directory / "video.mp4")
    return finish_manifest(directory, title, chapters, tracks, master_info, timing, recorded, art, quality,
                           description, automatic, review_candidate)


def finish_manifest(directory, title, chapters, tracks, master_info, timing, recorded, art, quality,
                    description, automatic, review_candidate):
    master = directory / "album.flac"
    seconds = master_info.duration
    tracklist = "\n".join(f"{stamp(chapter['start'])} {chapter['title']}" for chapter in chapters)
    chapters_supported = len(chapters) >= 3 and all(
        later - first >= 10 for first, later in zip([row["start"] for row in chapters],
                                                   [row["start"] for row in chapters[1:]] + [seconds])
    )
    credits = "Music generated with ACE-Step. "
    if recorded:
        credits += "Original fictional dialogue performed with local Studio voices; no archival samples. "
    credits += "Artwork produced for this release.\n"
    introduction = description.strip() or f"{title} · {BRAND}\nSound with Distinction."
    listing_label = "Chapters" if chapters_supported else "Tracklist"
    (directory / "description.txt").write_text(
        f"{introduction}\n\n{listing_label}\n{tracklist}\n\n{credits}", encoding="utf-8"
    )
    if recorded:
        def subtitle_stamp(seconds):
            ms = round(seconds * 1000)
            return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"

        subtitles = [
            f"{i}\n{subtitle_stamp(cue['offset'])} --> {subtitle_stamp(cue['offset'] + cue['duration'])}\n{cue['text']}"
            for i, cue in enumerate((cue for cue in recorded if cue.get("text")), 1)
        ]
        (directory / "dialogue.srt").write_text("\n\n".join(subtitles) + "\n", encoding="utf-8")
    label = LABEL.get()
    options = [title, f"{title} | {BRAND}"[:100], f"{title} · {label}"[:100]]
    if abs(master_info.duration - 3600) < 1:
        options.insert(0, f"{title} | 1 Hour of {label}"[:100])
    result = {
        "title": title, "title_options": list(dict.fromkeys(options)),
        "category": "Music", "tags": list(dict.fromkeys([label.lower(), "cinematic noir jazz", "instrumental jazz",
                                                          "late night jazz", "jazz for deep focus", BRAND])),
        "playlist_suggestion": label, "visibility_suggestion": "Private",
        "ai_disclosure": True, "ai_use_setting": "Yes", "publication": "local review only",
        "review": "owner audition pending" if review_candidate else
                  "technical screening only" if automatic else "track decisions recorded",
        "chapters": chapters, "youtube_chapters_supported": chapters_supported,
        "duration_seconds": master_info.duration, "master_analysis": music.analyse(master), "stream_timing": timing,
        "music": [{key: track.get(key) for key in ("id", "title", "caption", "sha256", "model",
                                                   "params", "analysis", "result", "generation_seconds",
                                                   "effective_shift", "sequence")} for track in tracks],
        "dialogue": {"source": "original fictional dialogue",
                     "cues": recorded} if recorded else None,
        "external_samples": [], "artwork": art, "fingerprint_screen": quality,
    }
    return result
