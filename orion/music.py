"""Durable, sequential music generation for your music channel."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import numpy as np
import psutil
import soundfile

from . import config, video
from .hub import hub

ROOT = config.DATA / "music"
INSTALL = Path(config.get("music.install", "ACE-Step-1.5"))
PORTS = (7860, 8001, 7870, 7880)   # 7860 is Gradio's default and other local apps take it too
LOCK = threading.RLock()
WAKE = threading.Event()
worker = None
service = None
log = logging.getLogger(__name__)


class MemoryPressure(RuntimeError):
    """A safe delay before any ACE-Step submission."""


def owned_service():
    """Recover ownership across ORION restarts; never adopt by port or PID alone."""
    try:
        identity = json.loads((ROOT / "ace-step-owner.json").read_text(encoding="utf-8"))
        process = psutil.Process(identity["pid"])
        if process.create_time() == identity["created"] and process.is_running():
            return process
    except (OSError, ValueError, KeyError, psutil.Error):
        pass
    return None


def resources():
    ram = psutil.virtual_memory()
    result = {"ram_available_mib": ram.available // 2**20, "gpu_free_mib": None}
    try:
        reading = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            text=True, timeout=4, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        result["gpu_free_mib"] = int(reading.splitlines()[0])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        pass
    return result


def unload_ollama(wait=12.0):
    """Unload the local Ollama models (the 12B brain is ~6 GB of VRAM and RAM) so a big local model can start.

    The brain reloads on its next request; that costs a few seconds, never a lost answer. Returns how many models
    were unloaded. Used before ACE-Step starts (`generate`) and before each voice model (`music_casting`)."""
    host = config.get("llm.host", "http://localhost:11434")
    if urlsplit(host).hostname not in {"localhost", "127.0.0.1", "::1"}:
        return 0
    try:
        models = httpx.get(f"{host}/api/ps", timeout=5).json().get("models", [])
        for model in models:
            httpx.post(f"{host}/api/generate", json={"model": model["name"], "keep_alive": 0}, timeout=30)
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:          # the runner frees its memory a moment after the request
            if not httpx.get(f"{host}/api/ps", timeout=5).json().get("models"):
                time.sleep(1)
                break
            time.sleep(.5)
        return len(models)
    except (httpx.HTTPError, ValueError):
        return 0                                    # a busy or absent Ollama only costs the chance to free memory


def client(port, timeout=8):
    key = config.secret("ORION_ACE_STEP_API_KEY")
    transport = httpx.HTTPTransport(retries=2)
    return httpx.Client(transport=transport, base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=timeout,
                        headers={"Authorization": f"Bearer {key}"} if key else {})


def request(conn, method, path, **kwargs):
    response = conn.request(method, path, **kwargs)
    response.raise_for_status()
    envelope = response.json()
    if envelope.get("code") != 200:
        raise RuntimeError(str(envelope.get("error") or "ACE-Step rejected the request")[:250])
    return envelope["data"]


def discover():
    for port in PORTS:
        try:
            with client(port, 1) as conn:
                health = request(conn, "GET", "/health")
                if health.get("status") == "ok" and "ACE-Step" in health.get("service", ""):
                    return {"port": port, "service": health["service"],
                            **request(conn, "GET", "/v1/models")}
        except (httpx.HTTPError, ValueError, RuntimeError, KeyError):
            continue
    return None


def connect():
    global service
    found = discover()
    if found:
        return found
    if service is None or service.poll() is not None:
        # Another program on a port (7 Dec 2026: a Gradio app on 7860) is not ACE-Step: start on a free one.
        free = []
        for port in PORTS:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.settimeout(1)
                if probe.connect_ex(("127.0.0.1", port)) != 0:
                    free.append(port)
        if not free:
            raise RuntimeError(f"Ports {', '.join(map(str, PORTS))} are all in use by other programs; "
                               "free one of them to start ACE-Step.")
        python = INSTALL / ".venv" / "Scripts" / "python.exe"
        if not python.is_file():
            raise RuntimeError("ACE-Step's existing Python environment was not found.")
        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        key = config.secret("ORION_ACE_STEP_API_KEY")
        # The boot file gives the Gradio route the generation defaults it does not forward (see its docstring).
        env.update(ORION_ACE_SHIFT=str(float(config.get("music.shift", 3))),
                   ORION_ACE_INFER_METHOD=str(config.get("music.infer_method", "ode")),
                   ORION_ACE_COT_CAPTION="1" if config.get("music.cot_caption", False) else "0")
        args = [str(Path(__file__).with_name("music_ace_boot.py")), "--port", str(free[0]),
                "--server-name", "127.0.0.1", "--enable-api", "--init_service", "true",
                "--config_path", model(), "--init_llm", "true" if config.get("music.planner", True) else "false",
                "--lm_model_path", str(config.get("music.lm_model", "acestep-5Hz-lm-0.6B")), "--backend", "vllm",
                "--offload_to_cpu", "true", "--quantization", str(config.get("music.quantization", "int8_weight_only")),
                "--use_flash_attention", "true"]
        if key:
            env["ORION_MUSIC_CHILD_API_KEY"] = key  # the boot file moves it into the arguments, out of sight
        with (ROOT / "ace-step.log").open("ab") as output:
            service = subprocess.Popen([str(python), *args], cwd=INSTALL, env=env, stdout=output,
                                       stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        identity = ROOT / "ace-step-owner.json"
        temporary = identity.with_suffix(".tmp")
        temporary.write_text(json.dumps({"pid": service.pid,
                                         "created": psutil.Process(service.pid).create_time()}),
                             encoding="utf-8")
        temporary.replace(identity)
    for _ in range(150):
        if service.poll() is not None:
            raise RuntimeError("ACE-Step exited during startup. See data/music/ace-step.log.")
        time.sleep(2)
        found = discover()
        if found:
            return found
    raise RuntimeError("Timed out waiting for ACE-Step. See data/music/ace-step.log.")


def model():
    """The ACE-Step DiT ORION starts (music.model): acestep-v15-turbo (2B) or acestep-v15-xl-turbo (4B, 14 Dec 2026)."""
    return str(config.get("music.model", "acestep-v15-turbo"))


def recycle_owned_service():
    """Recycle only this Studio's engine, with no outstanding requests on it."""
    global service
    if not config.get("music.recycle_owned_service_on_low_ram", True):
        return False
    with LOCK:
        process = owned_service()
        if process is None:
            return False
        started = process.create_time()
        for row in list_tracks():
            directory = job_dir(row["id"])
            if not (row.get("submitting") or row.get("remote")):
                continue
            if (directory / "original.flac").is_file() or row["state"] == "complete":
                continue
            if (directory / "track.json").stat().st_mtime >= started:
                return False
        try:
            descendants = process.children(recursive=True)
            for child in [*reversed(descendants), process]:
                try:
                    child.terminate()
                except psutil.NoSuchProcess:
                    pass
            _, pending = psutil.wait_procs([*descendants, process], timeout=8)
            if pending:
                log.warning("ACE-Step did not stop cleanly; will recheck on the next queue pass")
                return False
        except psutil.Error:
            log.exception("Unable to recycle the owned ACE-Step process")
            return False
        service = None
        return True


def job_dir(job_id):
    if len(job_id) != 24 or any(c not in "0123456789abcdef" for c in job_id):
        raise ValueError("Invalid track ID.")
    return ROOT / job_id


def load(job_id):
    return json.loads((job_dir(job_id) / "track.json").read_text(encoding="utf-8"))


def save(job):
    path = job_dir(job["id"]) / "track.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(job, indent=2, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


def list_tracks():
    with LOCK:
        return sorted((load(path.parent.name) for path in ROOT.glob("*/track.json")),
                      key=lambda job: job["created"], reverse=True)


# What a small jazz band is not: ACE-Step's planning model (thinking) steers away from it.
NOT_JAZZ = ("orchestra, symphonic strings, violins, cello, choir, vocals, singing, cinematic film score, epic, "
            "synthesizer, electronic, EDM, rock guitar, distorted guitar, heavy drums")


def enqueue(title, caption, seconds=240, *, album="", sequence=0, bpm=None, key="", lyrics="[Instrumental]",
            time_signature="", genre=""):
    """Queue one track. A channel `genre` (music_director.GENRES) makes ORION listen to the result and remake it
    when it does not sound like that genre's band (`listen_gate`)."""
    title, caption = title.strip(), caption.strip()
    if not 1 <= len(title) <= 120 or not 1 <= len(caption) <= 2000 or not 10 <= seconds <= 360:
        raise ValueError("Use a title of 1–120 characters, a caption of 1–2000 characters and 10–360 seconds.")
    with LOCK:
        job = {"id": secrets.token_hex(12), "title": title, "caption": caption, "seconds": seconds,
               "state": "queued", "created": time.time(), "album": album, "sequence": sequence, "review": "",
               "params": {"prompt": f"Instrumental music only. {caption}", "lyrics": lyrics or "[Instrumental]",
                          "audio_duration": seconds, "audio_format": "flac", "batch_size": 1, "thinking": False,
                          "inference_steps": int(config.get("music.inference_steps", 8)),
                          "use_random_seed": False,
                          "seed": secrets.randbelow(2**31 - 1) + 1}}
        if bpm:
            job["params"]["bpm"] = bpm
        if key:
            job["params"]["keyscale"] = key
        if time_signature:
            job["params"]["time_signature"] = time_signature
        if genre:
            job["genre"] = genre
        if config.get("music.thinking", False):
            # The 5 Hz planning model writes the music's outline first; the negative prompt keeps it a small band.
            job["params"].update(thinking=True, lm_negative_prompt=NOT_JAZZ)
        job_dir(job["id"]).mkdir(parents=True)
        save(job)
        start()
        WAKE.set()
        return job



def queue_album(title, captions, minutes, *, auto_package=False):
    title = title.strip()
    if not title or not 1 / 6 <= minutes <= 180 or not 1 <= len(captions) <= 60:
        raise ValueError("Provide a title, 10 seconds to 180 minutes and one to 60 captions.")
    captions = [caption.strip() for caption in captions]
    if any(not 1 <= len(caption) <= 2000 for caption in captions):
        raise ValueError("Each track needs a caption of 1–2000 characters.")
    if len(set(caption.casefold() for caption in captions)) != len(captions):
        raise ValueError("Supply a distinct caption for every composition.")
    length, remainder = divmod(round(minutes * 60), len(captions))
    if length < 10 or length + bool(remainder) > 360:
        raise ValueError("Provide enough distinct captions for tracks between 10 seconds and six minutes.")
    album = secrets.token_hex(12) if len(captions) > 1 else ""
    with LOCK:
        jobs = [enqueue(title[:120] if not album else f"{title[:108]} · {i + 1}", caption,
                        length + (i < remainder), album=album, sequence=i + 1)
                for i, caption in enumerate(captions)]
        if auto_package:
            jobs = [checkpoint(row["id"], auto_package=True) for row in jobs]
        return jobs


def action(job_id, command, caption=None):
    with LOCK:
        job = load(job_id)
        state = job["state"]
        if command in {"pause", "cancel"} and state in {"queued", "paused", "generating"}:
            if state == "generating":
                job["after_generation"] = "paused" if command == "pause" else "cancelled"
            else:
                job["state"] = "paused" if command == "pause" else "cancelled"
        elif command in {"resume", "retry"} and state in {"paused", "failed", "cancelled", "interrupted"}:
            job.update(state="queued", after_generation="", error="", retry_after=0, resource_wait="")
        elif command in {"approve", "reject"} and state == "complete":
            job["review"] = "approved" if command == "approve" else "rejected"
        elif command == "edit" and state in {"queued", "paused", "failed"} and not job.get("remote"):
            caption = (caption or "").strip()
            if not 1 <= len(caption) <= 2000:
                raise ValueError("Use a caption of 1–2000 characters.")
            job["caption"] = caption
            job["params"]["prompt"] = f"Instrumental music only. {caption}"
        else:
            raise ValueError(f"{command.title()} is unavailable while the track is {state}.")
        save(job)
        WAKE.set()
        return job


def checkpoint(job_id, **fields):
    with LOCK:
        job = load(job_id)
        job.update(fields)
        save(job)
        return job


def fetch(conn, item, destination):
    locator = item.get("url") or item.get("file", "")
    parsed = urlsplit(locator)
    file_path = parse_qs(parsed.query).get("path", [None])[0] if parsed.path == "/v1/audio" else locator
    if not file_path:
        raise RuntimeError("ACE-Step did not return an audio file.")
    scratch = destination.with_suffix(".part")
    size = 0
    digest = hashlib.sha256()
    with conn.stream("GET", "/v1/audio", params={"path": file_path}) as response:
        response.raise_for_status()
        with scratch.open("wb") as stream:
            for chunk in response.iter_bytes():
                size += len(chunk)
                if size > 200 * 1024**2:
                    raise RuntimeError("ACE-Step returned a file larger than 200 MiB.")
                digest.update(chunk)
                stream.write(chunk)
    with scratch.open("rb") as stream:
        if stream.read(4) != b"fLaC":
            raise RuntimeError("ACE-Step returned an invalid FLAC header.")
    scratch.replace(destination)
    return digest.hexdigest()


def signal_metrics(path):
    clipping, energy, samples, loud_edges, hf_peaks = 0, 0.0, 0, [], 0
    peak = 0.0
    channel_energy = None
    with soundfile.SoundFile(path) as audio:
        size = min(audio.samplerate, 48000)
        for i, block in enumerate(audio.blocks(blocksize=size, dtype="float32", always_2d=True)):
            magnitude = np.abs(block)
            peak = max(peak, float(magnitude.max()))
            clipping += int(np.count_nonzero(magnitude >= .999))
            block_energy = np.square(block).sum(axis=0, dtype=np.float64)
            energy += float(block_energy.sum())
            channel_energy = block_energy if channel_energy is None else channel_energy + block_energy
            samples += block.size
            loud_edges.append(float(np.sqrt(block_energy.sum() / block.size)))
            if i % 3 == 0 and audio.samplerate >= 32000 and loud_edges[-1] > .01:
                window = np.hanning(len(block))[:, None]
                spectrum = np.abs(np.fft.rfft(block * window, axis=0)) ** 2
                freqs = np.fft.rfftfreq(len(block), 1 / audio.samplerate)
                high_energy = spectrum[freqs >= 8000].sum()
                if high_energy > .35 * spectrum.sum():
                    hf_peaks += 1
    rms = (energy / samples) ** .5 if samples else 0
    stereo_difference = None
    if channel_energy is not None and len(channel_energy) == 2 and np.all(channel_energy > 0):
        stereo_difference = round(float(10 * np.log10(channel_energy[0] / channel_energy[1])), 2)
    return {"sample_peak": round(peak, 6), "near_full_scale_samples": clipping,
            "rms": round(rms, 6), "left_right_energy_difference_db": stereo_difference,
            "high_frequency_heavy_windows": hf_peaks,
            "ending_rms": round(loud_edges[-1], 6) if loud_edges else 0.0}


def analyse(path):
    command = [video.ffmpeg(), "-hide_banner", "-nostdin", "-i", str(path), "-af",
               "silencedetect=n=-55dB:d=2,loudnorm=I=-16:LRA=11:TP=-1.5:print_format=json", "-f", "null", "-"]
    info = soundfile.info(path)
    run = subprocess.run(command, capture_output=True, text=True, timeout=max(180, 90 + info.duration / 8), check=True,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    data = json.loads(run.stderr[run.stderr.rfind("{"):run.stderr.rfind("}") + 1])
    signal = signal_metrics(path)
    return {"integrated_lufs": data["input_i"], "true_peak_dbtp": data["input_tp"],
            "loudness_range_lu": data["input_lra"], "duration_seconds": info.duration,
            "sample_rate_hz": info.samplerate, "channels": info.channels, "signal": signal,
            "flags": [flag for flag, present in [
                ("Possible clipping", float(data["input_tp"]) >= 0 or signal["near_full_scale_samples"] > 8),
                ("High-frequency-heavy passages", signal["high_frequency_heavy_windows"] >= 2),
                ("No measurable signal", data["input_i"] == "-inf"),
            ] if present],
            "silence": [line.split("silence_start: ", 1)[-1] for line in run.stderr.splitlines()
                        if "silence_start: " in line]}


def generate(job):
    job_id = job["id"]
    directory = job_dir(job_id)
    audio = directory / "original.flac"
    if audio.exists() and job.get("result"):
        with audio.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        checkpoint(job_id, analysis=analyse(audio), sha256=digest)
        return
    remote = job.get("remote")
    found = discover()
    if found and not remote and found.get("default_model") not in (None, model()) and recycle_owned_service():
        # The engine ORION started runs another model than music.model (the setting changed): start it again.
        found = None
    stats = resources()
    cold_floor = int(config.get("music.min_ram_mib", 4096))
    gpu_floor = int(config.get("music.min_start_gpu_mib", 6000))
    short = stats["ram_available_mib"] < cold_floor or (stats["gpu_free_mib"] is not None
                                                        and stats["gpu_free_mib"] < gpu_floor)
    if not found and short and config.get("music.unload_llm", True) and unload_ollama():
        # A playlist plans with the 12B brain just before its music: that model still holds ~6 GB of the card
        # ACE-Step needs to start (7 Dec 2026, "Insufficient free GPU memory"). Free it; it reloads on demand.
        stats = resources()
        hub.feed_line("Music Studio: unloaded the language model to make room for ACE-Step")
    if not remote:
        warm_floor = min(cold_floor, int(config.get("music.min_warm_ram_mib", 2048)))
        if found and stats["ram_available_mib"] < warm_floor and recycle_owned_service():
            found = None
            stats = resources()
            hub.feed_line("Music Studio: recycled idle ACE-Step to free RAM")
        if stats["ram_available_mib"] < (warm_floor if found else cold_floor):
            raise MemoryPressure("Waiting for enough free RAM to run ACE-Step")
        with LOCK:
            if load(job_id).get("after_generation"):
                return
    if remote and not found:
        raise RuntimeError("The ACE-Step service holding the saved task is unavailable.")
    if not found and stats["gpu_free_mib"] is not None and stats["gpu_free_mib"] < gpu_floor:
        raise RuntimeError("Insufficient free GPU memory to start ACE-Step. Release it and retry.")
    found = found or connect()
    if remote and remote["port"] != found["port"]:
        raise RuntimeError("The saved ACE-Step task belongs to another instance.")
    started = time.monotonic()
    with client(found["port"], timeout=1200) as conn:
        if not remote:
            params = job["params"].copy()
            if "Gradio" in found["service"]:
                params.pop("shift", None)
                # Gradio does not forward shift; the instance ORION started has it set by music_ace_boot.py.
                effective_shift = float(config.get("music.shift", 3)) if owned_service() else 1.0
            else:
                effective_shift = float(config.get("music.shift", 3))
                params["shift"] = effective_shift
            checkpoint(job_id, submitting=True, model=found.get("default_model"), resources=stats,
                       effective_shift=effective_shift)
            try:
                result = request(conn, "POST", "/release_task", json=params)
            except httpx.HTTPStatusError:
                checkpoint(job_id, submitting=False)
                raise
            remote = {"port": found["port"], "id": result["task_id"]}
            checkpoint(job_id, remote=remote, submitting=False)
        for _ in range(600):
            rows = request(conn, "POST", "/query_result", json={"task_id_list": [remote["id"]]})
            if rows and rows[0]["status"] == 2:
                checkpoint(job_id, remote=None)
                raise RuntimeError("ACE-Step reported that generation failed.")
            if rows and rows[0]["status"] == 1:
                result = rows[0]["result"]
                item = (json.loads(result) if isinstance(result, str) else result)[0]
                checkpoint(job_id, result={k: v for k, v in item.items() if k not in {"file", "url"}})
                digest = fetch(conn, item, audio)
                checkpoint(job_id, sha256=digest, analysis=analyse(audio),
                           generation_seconds=round(time.monotonic() - started, 1))
                return
            time.sleep(2)
    raise RuntimeError("Timed out waiting for the saved ACE-Step task.")


def listen_gate(job_id):
    """Listen to a finished channel track (music_listen.py). One that sounds off-style somewhere or poor overall is
    set aside as `rejected-N.flac` and made again with a new seed, up to `music.listen.remakes` times; after that the
    best attempt is kept and marked. True when the track was set aside to be remade."""
    job = load(job_id)
    if not job.get("genre") or not config.get("music.listen.enabled", True):
        return False
    from . import music_listen
    directory = job_dir(job_id)
    audio = directory / "original.flac"
    scores = music_listen.listen([audio], job["genre"])[str(audio)]
    if "error" in scores:
        checkpoint(job_id, listened=scores)
        return False
    attempts = [*job.get("attempts_heard", []), {"seed": job["params"].get("seed"), **scores}]
    if music_listen.passes(scores):
        checkpoint(job_id, listened=scores, attempts_heard=attempts, listen_note="")
        return False
    if len(attempts) > int(config.get("music.listen.remakes", 2)):
        best = max(range(len(attempts)), key=lambda i: (music_listen.passes(attempts[i]),
                                                       attempts[i]["style_worst"] + attempts[i]["style"]
                                                       + attempts[i]["quality"]))
        if best != len(attempts) - 1:
            audio.replace(directory / f"rejected-{len(attempts)}.flac")
            (directory / f"rejected-{best + 1}.flac").replace(audio)
            audio.with_name(audio.name + ".peaks.json").unlink(missing_ok=True)
            with audio.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            checkpoint(job_id, sha256=digest, analysis=analyse(audio))
        checkpoint(job_id, listened=attempts[best], attempts_heard=attempts,
                   listen_note=f"Best of {len(attempts)} attempts; still below the listening gate.")
        return False
    audio.replace(directory / f"rejected-{len(attempts)}.flac")
    audio.with_name(audio.name + ".peaks.json").unlink(missing_ok=True)
    # remote=None: the finished task's id stays saved, and generate() would fetch that same take again (14 Dec 2026:
    # three "attempts" of one track were byte-identical, the first seed's audio each time).
    checkpoint(job_id, attempts_heard=attempts, result=None, sha256=None, analysis=None, remote=None,
               params={**job["params"], "seed": secrets.randbelow(2**31 - 1) + 1},
               listen_note=f"Attempt {len(attempts)} {music_listen.reason(scores)}; remaking.")
    return True


def auto_package_completed():
    from . import music_package

    tracks = list_tracks()
    checked = set()
    for track in tracks:
        group_id = track["album"] or track["id"]
        if group_id in checked or not track.get("auto_package"):
            continue
        checked.add(group_id)
        group = [row for row in tracks if (row["album"] or row["id"]) == group_id]
        if any(row["state"] != "complete" for row in group):
            continue
        leader = min(group, key=lambda row: row["sequence"])
        state = leader.get("package_state")
        if state in {"complete", "review required"}:
            continue
        checkpoint(leader["id"], package_state="rendering", package_error="")
        try:
            music_package.build(group_id, automatic=True)
            checkpoint(leader["id"], package_state="complete", package_error="")
            hub.feed_line(f"Music Studio: local review package ready for {leader['title']}")
        except Exception as exc:
            checkpoint(leader["id"], package_state="review required", package_error=str(exc)[:500])
            hub.feed_line(f"Music Studio: audition or manual export required for {leader['title']}")


def loop():
    while True:
        WAKE.clear()
        with LOCK:
            now = time.time()
            pending = [job for job in reversed(list_tracks())
                       if job["state"] == "queued" and job.get("retry_after", 0) <= now]
            job = checkpoint(pending[0]["id"], state="generating", retry_after=0,
                             resource_wait="") if pending else None
        if not job:
            auto_package_completed()
            WAKE.wait(15)
            continue
        job_id = job["id"]
        hub.feed_line(f"Music Studio: generating {job['title']}")
        error = ""
        try:
            generate(job)
        except MemoryPressure as exc:
            with LOCK:
                current = load(job_id)
                state = current.get("after_generation") or "queued"
                checkpoint(job_id, state=state, error="", after_generation="",
                           resource_wait=str(exc) if state == "queued" else "",
                           retry_after=time.time() + 30 if state == "queued" else 0)
            continue
        except Exception as exc:
            log.exception("Music generation failed for %s", job_id)
            error = str(exc)[:500]
        if not error:
            try:
                remake = listen_gate(job_id)
            except Exception:  # the listener is a check, never a reason to lose a finished track
                log.exception("Listening to %s failed", job_id)
                remake = False
            with LOCK:
                if remake and not load(job_id).get("after_generation"):
                    checkpoint(job_id, state="queued", error="")
                    hub.feed_line(f"Music Studio: {job['title']} did not sound right; making it again")
                    continue
        with LOCK:
            current = load(job_id)
            state = current.get("after_generation") or ("interrupted" if error and current.get("submitting")
                                                        else "failed" if error else "complete")
            checkpoint(job_id, state=state, error=error, after_generation="")
        hub.feed_line(f"Music Studio: {job['title']} is {state}")


def start():
    global worker
    with LOCK:
        if worker and worker.is_alive():
            return
        ROOT.mkdir(parents=True, exist_ok=True)
        for job in list_tracks():
            if job["state"] == "generating":
                resumable = job.get("remote") or not job.get("submitting")
                checkpoint(job["id"], state="queued" if resumable else "interrupted",
                           error="" if resumable else "Submission outcome unknown. Check ACE-Step before retrying.")
        worker = threading.Thread(target=loop, name="orion-music", daemon=True)
        worker.start()
