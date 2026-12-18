"""FastAPI app: serves the HUD, the WebSocket event stream, speech-to-text and audio files."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import re
import threading
import time
import secrets

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import brain, config, llm, scheduler, security, store, tools, images, awareness, mobile, codestream
from . import settings, engineers, music, music_routes
from .config import DATA, TTS_DIR, UI
from .hub import hub
from .marketing import live as mk_live
from .voice import stt, tts

log = logging.getLogger(__name__)
app = FastAPI(title="ORION")
app.include_router(music_routes.router)
BOOT = str(time.time())      # changes on every service start; the HUD reloads itself when it sees a new one


@app.on_event("startup")
async def startup() -> None:
    config.ensure_dirs()
    security.access_key()   # fail closed before any control tools start
    (DATA / "leads").mkdir(exist_ok=True)
    store.init()
    tools.load_all()
    hub.bind(asyncio.get_running_loop())
    tts.start()
    brain.get()
    if config.TEST:                 # private test copy: no gauges, no reminders, nothing spoken on its own
        return
    scheduler.start()
    music.start()
    from . import music_production
    music_production.start()
    from .tools import selfcare
    selfcare.announce_if_restarted()
    from .tools import claude_code
    claude_code.sweep_copies()      # old isolated copies of ORION left in the temp folder by jobs and tests
    threading.Thread(target=stt.warm, daemon=True).start()
    threading.Thread(target=brain.prewarm, daemon=True, name="orion-prewarm").start()
    threading.Thread(target=tts._engine, daemon=True).start()


def _open(target: str) -> None:
    from .tools import Ctx, web
    try:
        hub.feed_line(web.open_url(Ctx("hud"), target), "ok")
    except Exception as e:  # noqa: BLE001
        log.exception("open failed")
        hub.feed_line(f"Could not open {target[:60]}: {e}", "error")


def _hud_csp() -> str:
    # Hash the sole inline importmap so all other inline script is refused.
    page = (UI / "index.html").read_text(encoding="utf-8")
    match = re.search(r'<script type="importmap">(.*?)</script>', page, re.S)
    digest = base64.b64encode(hashlib.sha256((match.group(1) if match else "").encode()).digest()).decode()
    # 'wasm-unsafe-eval' lets the page compile WebAssembly from this server only (the pose model of mirror mode,
    # ui/vendor/mediapipe); it does not allow eval or any script from elsewhere.
    return (f"default-src 'self'; script-src 'self' 'sha256-{digest}' 'wasm-unsafe-eval'; "
            f"connect-src 'self' ws://{security.expected_host()} "
            + (f"wss://{security.remote_host()} " if security.remote_host() else "") + "; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "font-src 'self' data:; media-src 'self' blob:; worker-src 'self' blob:; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")


@app.middleware("http")
async def secure_http(request: Request, call_next):
    """Reject DNS rebinding, non-local callers and cross-origin state changes."""
    host = request.headers.get("host")
    if not security.host_ok(host) or not security.client_ok(request.client.host if request.client else None):
        return JSONResponse({"error": "Forbidden host"}, status_code=403)
    if request.method not in ("GET", "HEAD", "OPTIONS") and not security.request_origin_ok(host, request.headers.get("origin")):
        return JSONResponse({"error": "Forbidden origin"}, status_code=403)
    if request.url.path.startswith(("/tts/", "/data/leads/", "/api/images", "/api/marketing", "/api/settings")):
        if not security.authorized_session(request.cookies.get(security.COOKIE_NAME)):
            return JSONResponse({"error": "Authentication required"}, status_code=401)
    pages = request.url.path in ("/marketing", "/enterprise") or request.url.path.startswith(("/marketing/", "/enterprise/"))
    studio = request.url.path in ("/music-studio", "/music.html") or request.url.path.startswith("/api/music")
    if pages or studio:
        # Approval lives on these pages (posts; business decisions): only the desktop HUD's own session may use
        # them (never a paired phone).
        cookie = request.cookies.get(security.COOKIE_NAME) or ""
        if not secrets.compare_digest(cookie, security.session_value()) or security.remote_request(host, request.headers.get("origin")):
            return JSONResponse({"error": "Open these pages from ORION on this PC."}, status_code=401)
        if request.url.path == "/enterprise" or request.url.path.startswith("/enterprise/"):
            request.scope["orion.desktop_session"] = True   # tells the mounted Enterprise app this gate has passed
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["Content-Security-Policy"] = _hud_csp()
    if studio:
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Cache-Control"] = "no-store"
    if pages:                          # server-rendered pages shown in a HUD window (same origin only)
        resp.headers["X-Frame-Options"] = "SAMEORIGIN"
        resp.headers["Cache-Control"] = "no-store"
        # With "no-referrer" a browser sends "Origin: null" on an HTML form POST, and the origin check above then
        # refuses every Approve / Reject / Save click. "same-origin" still sends nothing to any other site.
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline' https://unpkg.com; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; media-src 'self' blob:; form-action 'self'; frame-ancestors 'self'; "
            "base-uri 'none'; object-src 'none'")
    resp.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if request.url.path.startswith(("/js/", "/css/")):
        resp.headers["Cache-Control"] = "no-cache"
    if request.url.path.startswith(("/api/", "/tts/", "/data/leads/")):
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.get("/")
def index():
    return FileResponse(UI / "index.html", headers={"Cache-Control": "no-store"})


@app.post("/api/images")
async def upload_image(request: Request):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > images.MAX_BYTES:
            return JSONResponse({"error":"Image exceeds 12 MB."}, status_code=413)
    try:
        result = await asyncio.to_thread(images.save, bytes(body), request.headers.get("x-image-name", "image"))
        return JSONResponse(result, status_code=201)
    except ValueError as exc:
        return JSONResponse({"error":str(exc)}, status_code=400)


@app.get("/api/images/{image_id}")
def image_file(image_id: str):
    try:
        return FileResponse(images.path(image_id), media_type="image/png")
    except ValueError:
        return JSONResponse({"error":"Image not found."}, status_code=404)


@app.get("/api/marketing/studio")
async def marketing_studio():
    """Posts, calendar and counts for the HUD's Marketing studio window (read-only; session checked above)."""
    from .tools import marketing
    return await asyncio.to_thread(marketing.studio)


@app.get("/api/marketing/media/{post_id}")
def marketing_media(post_id: int):
    from .tools import marketing
    f = marketing.media_file(post_id)
    if not f:
        return JSONResponse({"error": "No picture for this post."}, status_code=404)
    return FileResponse(f, media_type=marketing.MEDIA_TYPES[f.suffix.lower()])


@app.get("/api/marketing/shot/{post_id}")
def marketing_shot(post_id: int):
    from .tools import marketing
    f = marketing.shot_file(post_id)
    if not f:
        return JSONResponse({"error": "No screenshot for this post."}, status_code=404)
    return FileResponse(f, media_type="image/png")


@app.get("/api/health")
def health(challenge: str = ""):
    """Identifies the service to the desktop launcher (no private status exposed)."""
    try:
        proof = security.health_proof(challenge)
    except ValueError:
        return JSONResponse({"error": "Invalid challenge"}, status_code=400)
    return {"orion": True, "proof": proof}


@app.get("/api/system-status")
async def system_status(request: Request):
    if not security.authorized_session(request.cookies.get(security.COOKIE_NAME)):
        return JSONResponse({"error":"Authentication required"}, status_code=401)
    return await asyncio.to_thread(awareness.status)


@app.get("/api/session/status")
def session_status(request: Request):
    if not security.authorized_session(request.cookies.get(security.COOKIE_NAME)):
        return JSONResponse({"error": "Authentication required"}, status_code=401)
    return {"authenticated": True}


@app.get("/api/mind-map")
def mind_map_graph(request: Request):
    if not security.authorized_session(request.cookies.get(security.COOKIE_NAME)):
        return JSONResponse({"error": "Authentication required; open the map through ORION."}, status_code=401)
    from . import notegraph
    try:
        return notegraph.current_graph()
    except (RuntimeError, OSError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/session")
def create_session(request: Request):
    if security.remote_request(request.headers.get("host"), request.headers.get("origin")):
        return JSONResponse({"error": "Use a one-time desktop pairing code"}, status_code=403)
    # Bootstrap key arrives in a request header, never in a URL, log line or cookie.
    if not security.authorized_key(request.headers.get("x-orion-setup")):
        return JSONResponse({"error": "Authentication failed"}, status_code=401)
    response = Response(status_code=204)
    response.set_cookie(security.COOKIE_NAME, security.session_value(), httponly=True,
                        secure=False, samesite="strict", max_age=604800, path="/")
    return response


SETTINGS_ONLY_HERE = "Settings can be changed in the ORION window on this PC only."
MAX_SETTINGS_BYTES = 16 * 1024


async def _settings_body(request: Request) -> dict:
    """A small JSON object from the settings panel; ValueError otherwise. The body is never logged."""
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_SETTINGS_BYTES:
            raise ValueError("Too much data for a settings change.")
    try:
        data = json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ValueError("The settings change could not be read.") from None
    if not isinstance(data, dict):
        raise ValueError("The settings change could not be read.")
    return data


@app.get("/api/settings")
async def settings_read(request: Request):
    """What the settings panel shows. Desktop window only; secrets appear as set / not set, never by value."""
    if not _desktop(request):
        return JSONResponse({"error": SETTINGS_ONLY_HERE}, status_code=403)
    return await asyncio.to_thread(settings.snapshot)


@app.post("/api/settings")
async def settings_write(request: Request):
    if not _desktop(request):
        return JSONResponse({"error": SETTINGS_ONLY_HERE}, status_code=403)
    try:
        data = await _settings_body(request)
        return await asyncio.to_thread(settings.save, data.get("changes"))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except (RuntimeError, OSError) as exc:
        log.warning("Settings were not saved: %s", exc)
        return JSONResponse({"error": str(exc)}, status_code=500)


@app.post("/api/settings/secret")
async def settings_secret(request: Request):
    """Set, replace or remove one key in .env. The answer says only whether it is now set."""
    if not _desktop(request):
        return JSONResponse({"error": SETTINGS_ONLY_HERE}, status_code=403)
    try:
        data = await _settings_body(request)
        value = None if data.get("clear") is True else data.get("value")
        if value is None and data.get("clear") is not True:
            raise ValueError("Type the new value first.")
        result = await asyncio.to_thread(settings.set_secret, str(data.get("name", ""))[:64], value)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except (RuntimeError, OSError) as exc:
        # The message names the problem, never the value. No traceback: its locals would hold the secret.
        log.warning("A key in .env was not changed: %s", type(exc).__name__)
        reason = str(exc) if isinstance(exc, RuntimeError) else ".env could not be written."
        return JSONResponse({"error": reason}, status_code=500)
    hub.feed_line(f"{settings.SECRETS[result['name']][0]}: {'saved' if result['set'] else 'removed'}", "ok")
    return result


@app.get("/mobile")
def mobile_page():
    return FileResponse(UI / "mobile.html", headers={"Cache-Control": "no-store"})


@app.post("/api/mobile/code")
def mobile_code(request: Request):
    if (security.remote_request(request.headers.get("host"), request.headers.get("origin"))
            or not secrets.compare_digest(request.cookies.get(security.COOKIE_NAME, ""), security.session_value())):
        return JSONResponse({"error": "Generate the code in the authenticated desktop window"}, status_code=403)
    return {"code": mobile.issue_code(), "expires_seconds": 300}


@app.post("/api/mobile/pair")
def mobile_pair(request: Request):
    if not security.remote_request(request.headers.get("host"), request.headers.get("origin")):
        return JSONResponse({"error": "Phone pairing requires the configured HTTPS address"}, status_code=403)
    token = mobile.redeem_code(request.headers.get("x-orion-pair", "")[:100])
    if not token:
        return JSONResponse({"error": "Invalid or expired code; generate a new code on the PC"}, status_code=401)
    response = Response(status_code=204)
    response.set_cookie(security.COOKIE_NAME, token, httponly=True, secure=True,
                        samesite="strict", max_age=604800, path="/")
    return response


MAX_AUDIO_BYTES = 2 * 1024 * 1024
STT_WAIT_S = 8
_STT_SLOTS = asyncio.Semaphore(2)  # avoid concurrent audio jobs monopolizing the CPU
MAX_COMMAND_BYTES = 64 * 1024
MAX_SAMPLE_BYTES = 2_200_000       # 65 s of 16 kHz 16-bit mono plus header
_audio_sockets: set = set()
VOICE_OUTCOMES = {"sent", "empty", "other_voice", "no_wake_word", "too_short", "closer", "stt_failed", "interrupted",
                  "mic_fallback"}
VOICE_MODES = {"wake", "follow", "click", "hold", "barge"}


def _desktop(request: Request) -> bool:
    """The launcher-authenticated desktop window, not a paired phone (voice training uses the PC microphone)."""
    return (not security.remote_request(request.headers.get("host"), request.headers.get("origin"))
            and secrets.compare_digest(request.cookies.get(security.COOKIE_NAME, ""), security.session_value()))


@app.get("/api/voice/status")
async def voice_status(request: Request):
    if not security.authorized_session(request.cookies.get(security.COOKIE_NAME)):
        return JSONResponse({"error": "Authentication required"}, status_code=401)
    from .voice import training
    return await asyncio.to_thread(training.status)


@app.post("/api/voice/sample")
async def voice_sample(request: Request, kind: str = ""):
    if not _desktop(request):
        return JSONResponse({"error": "Voice training is available in the desktop window only"}, status_code=403)
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > MAX_SAMPLE_BYTES:
            return JSONResponse({"error": "Recording too long"}, status_code=413)
    from .voice import training
    try:
        return await asyncio.to_thread(training.save, kind, bytes(body))
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.post("/api/voice/train")
async def voice_train(request: Request):
    if not _desktop(request):
        return JSONResponse({"error": "Voice training is available in the desktop window only"}, status_code=403)
    from .voice import training
    try:
        return {"text": await asyncio.to_thread(training.start)}
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.websocket("/ws/audio")
async def ws_audio(sock: WebSocket):
    """Raw microphone audio in, per-frame speech / owner / wake verdicts out. Never runs commands."""
    if (not security.host_ok(sock.headers.get("host"))
            or not security.client_ok(sock.client.host if sock.client else None)
            or not security.request_origin_ok(sock.headers.get("host"), sock.headers.get("origin"))
            or not security.authorized_session(sock.cookies.get(security.COOKIE_NAME))):
        await sock.close(code=1008)
        return
    if len(_audio_sockets) >= 2:
        await sock.close(code=1013)
        return
    await sock.accept()
    _audio_sockets.add(sock)
    from .voice import listener
    try:
        ear = await asyncio.to_thread(listener.Listener)
        await sock.send_json({"type": "ready", "marks": True, **listener.capabilities()})
        window, count = time.monotonic(), 0
        while True:
            message = await sock.receive()
            if message["type"] == "websocket.disconnect":
                break
            if message.get("text") is not None:
                # The one thing the HUD may say here: ORION's own speech has just ended, so the voice heard until
                # now was not the owner's (orion/voice/listener.py forget_voice).
                if message["text"] != "orion-stopped":
                    await sock.close(code=1008)
                    break
                ear.forget_voice()
                continue
            data = message.get("bytes") or b""
            now = time.monotonic()
            if now - window >= 1:
                window, count = now, 0
            count += 1
            # About 8 chunks per second are expected; anything far beyond that is not a microphone.
            if len(data) > 8192 or len(data) % 2 or count > 40:
                await sock.close(code=1008)
                break
            await sock.send_json(await asyncio.to_thread(ear.feed, data))
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        log.exception("Audio listener failed; the HUD falls back to its loudness check")
        try:
            await sock.close(code=1011)
        except Exception:  # noqa: BLE001
            pass
    finally:
        _audio_sockets.discard(sock)


@app.post("/api/stt")
async def api_stt(request: Request):
    if not security.authorized_session(request.cookies.get(security.COOKIE_NAME)):
        return JSONResponse({"error": "Authentication required"}, status_code=401)
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() not in ("audio/wav", "audio/x-wav"):
        return JSONResponse({"error": "WAV audio required"}, status_code=415)
    try:
        declared_length = int(request.headers.get("content-length", "0") or "0")
    except ValueError:
        return JSONResponse({"error": "Invalid content length"}, status_code=400)
    if declared_length < 0 or declared_length > MAX_AUDIO_BYTES:
        return JSONResponse({"error": "Audio exceeds 2 MiB"}, status_code=413)
    parts, size = [], 0
    async for part in request.stream():
        size += len(part)
        if size > MAX_AUDIO_BYTES:
            return JSONResponse({"error": "Audio exceeds 2 MiB"}, status_code=413)
        parts.append(part)
    audio = b"".join(parts)
    if len(audio) < 2000:
        return {"text": ""}
    if not audio.startswith(b"RIFF") or audio[8:12] != b"WAVE":
        return JSONResponse({"error": "Invalid WAV header"}, status_code=400)
    # Two at a time; a third waits a few seconds for its turn. Refusing at once threw away what the owner had said
    # whenever an earlier transcription was slow.
    try:
        await asyncio.wait_for(_STT_SLOTS.acquire(), timeout=STT_WAIT_S)
    except asyncio.TimeoutError:
        return JSONResponse({"error": "Speech recognition busy; retry"}, status_code=429)
    try:
        if await request.is_disconnected():           # the HUD gave up on this one (you went on talking)
            return {"text": ""}
        text = await asyncio.to_thread(stt.transcribe, audio, request.query_params.get("answer") == "1")
    finally:
        _STT_SLOTS.release()
    result = {"text": text}
    if text and request.query_params.get("verify") == "1":
        # Whose voice was this whole utterance? Lets the HUD drop speech that is not the owner's.
        from .voice import speaker
        try:
            verdict = await asyncio.to_thread(speaker.judge, audio)
        except Exception:  # noqa: BLE001  (a failed check must not lose the owner's words)
            log.exception("Voice check failed; transcript kept")
            verdict = None
        if verdict:
            result.update(verdict)
    return result


@app.websocket("/ws")
async def ws(sock: WebSocket):
    if (not security.host_ok(sock.headers.get("host"))
            or not security.client_ok(sock.client.host if sock.client else None)
            or not security.request_origin_ok(sock.headers.get("host"), sock.headers.get("origin"))
            or not security.authorized_session(sock.cookies.get(security.COOKIE_NAME))):
        await sock.close(code=1008)
        return
    if len(hub.clients) >= 6:
        await sock.close(code=1013)  # avoid unlimited authenticated HUD sockets
        return
    await sock.accept()
    from .tools import leads, marketing
    (ok, msg), snap = await asyncio.gather(asyncio.to_thread(llm.check), asyncio.to_thread(marketing.snapshot))
    hello = {
        "type": "hello", "owner": config.get("owner.name"), "wake_word": config.get("voice.wake_word", "orion"),
        "end_of_turn": config.get("voice.end_of_turn", {}) or {}, "voice": settings.voice_settings(),
        "llm_ok": ok, "llm": msg, "tts": tts.available, "chat": store.recent_chat(30), "feed": list(hub.feed),
        "reminders": store.list_reminders(), "leads": [leads._card(x) for x in store.list_leads(limit=30)],
        "marketing": snap, "marketing_url": marketing.dashboard_url(), "tools": len(tools.TOOLS), "boot": BOOT,
        "tasks": [{"id": t.id, "name": t.name, "label": t.label, "detail": t.detail, "background": t.background,
                   "project": t.project, "cwd": t.cwd, "engineer": t.engineer,
                   "model": engineers.shown(t) if t.engineer else "", "text": f"{t.status}: {t.stage}"}
                  for t in list(tools.TASKS.values()) if t.finished is None],
        "code_streams": codestream.snapshot(), "mk_gen": mk_live.snapshot()}
    await sock.send_text(json.dumps(hello, default=str))
    hub.clients.add(sock)          # hello is always the first message a client sees
    remote = (security.remote_request(sock.headers.get("host"), sock.headers.get("origin"))
              or sock.cookies.get(security.COOKIE_NAME) != security.session_value())
    pending = None
    window_start, command_count = time.monotonic(), 0
    try:
        while True:
            raw = await sock.receive_text()
            if len(raw.encode("utf-8")) > MAX_COMMAND_BYTES:
                await sock.close(code=1009)
                break
            now = time.monotonic()
            if now - window_start >= 10:
                window_start, command_count = now, 0
            command_count += 1
            if command_count > 60:
                await sock.close(code=1008)
                break
            try:
                m = json.loads(raw)
                if not isinstance(m, dict):
                    continue
                t = m.get("type")
                if not isinstance(t, str):
                    continue
                if remote:
                    if not security.authorized_session(sock.cookies.get(security.COOKIE_NAME)):
                        await sock.close(code=1008)
                        break
                    if t == "confirm_remote":
                        if not pending or time.monotonic() > pending[2] or m.get("token") != pending[0]:
                            continue
                        m, pending = pending[1], None
                        t = m["type"]
                    elif t in ("user_text", "coding_control", "cancel_task", "open", "lead_status", "reminder_done"):
                        token = secrets.token_urlsafe(24)
                        pending = (token, m, time.monotonic() + 60)
                        review = "\n".join(str(m[k]) for k in ("text", "action", "task", "instruction", "target", "status")
                                           if k in m) or t
                        await sock.send_json({"type": "remote_confirmation", "token": token,
                                              "text": review[:32000]})
                        continue
                # Apply field bounds before any tools are invoked.
                lengths = {"text": 16000, "source": 16, "action": 16,
                           "instruction": 32000, "task": 200, "target": 500, "status": 20}
                if any(k in m and (not isinstance(m[k], str) or len(m[k]) > limit)
                       for k, limit in lengths.items()):
                    continue
                if t == "lead_status" and (m.get("status") not in ("contacted", "dismissed")
                                           or type(m.get("id")) is not int or not 0 < m["id"] < 2**31):
                    continue
                if t == "reminder_done" and (type(m.get("id")) is not int or not 0 < m["id"] < 2**31):
                    continue
            except (ValueError, TypeError):
                continue
            if t in ("user_text", "marketing_confirm") and not remote:
                # A waiting delete / approve / post is carried out only by the owner's own word or click, here in
                # code. The language model never sees this turn, so it cannot confirm on the owner's behalf.
                from .marketing import actions as mk_actions
                said = str(m.get("text", ""))
                verdict = (("confirm" if m.get("ok") else "cancel") if t == "marketing_confirm"
                           else mk_actions.spoken(said) if not m.get("images") else "")
                if verdict:
                    def settle(verdict=verdict, token=str(m.get("id", "")), said=said, typed=t == "user_text"):
                        if typed:
                            store.add_chat("user", said)
                            hub.emit("user", text=said, source="voice" if m.get("source") == "voice" else "text")
                        result = mk_actions.confirm(token) if verdict == "confirm" else mk_actions.cancel()
                        from .tools import marketing as mk_tools
                        hub.emit("marketing", **mk_tools.snapshot())
                        brain.get().say(result)
                    threading.Thread(target=settle, daemon=True).start()
                    continue
            if t == "marketing_confirm":
                continue
            if t == "user_text":
                try:
                    ids = m.get("images", [])
                    images.validate_ids(ids)
                    if ids:
                        brain.get().ask(str(m.get("text", "")), "text", image_ids=ids)
                    else:
                        brain.get().ask(str(m.get("text", "")), "voice" if m.get("source") == "voice" else "text")
                except ValueError as exc:
                    await sock.send_json({"type":"alert", "title":"Image", "text":str(exc)})
            elif t == "stop":
                result = brain.get().stop()
                hub.feed_line(result, "info")
            elif t == "interrupt":
                brain.get().stop("response")
            elif t == "coding_control":
                from . import coding, selection
                try:
                    action = str(m.get("action", ""))
                    if action not in ("pause", "resume", "revise"):
                        raise selection.ChoiceRequired("Choose pause, resume or revise.")
                    instruction = str(m.get("instruction", ""))
                    job = coding.identify(str(m.get("task", "")))
                    try:
                        choice = selection.explicit(instruction)
                    except selection.ChoiceRequired:
                        job.change("pause")
                        raise
                    brain.get().interrupt_response()
                    result = job.change(action, instruction, choice.engineer if choice else "", choice.model if choice else "")
                except selection.ChoiceRequired as e:
                    result = str(e)
                hub.emit("alert", title="Coding control", text=result)
            elif t == "cancel_task":
                result = tools.cancel_tasks(str(m.get("task", "")))
                hub.feed_line(result, "info")
            elif t == "voice_event":
                # What became of something the microphone heard (sent, ignored and why): counts only, no words, so
                # "ORION did not pick up" can be diagnosed afterwards from data/reliability.db.
                outcome, ms = m.get("outcome"), m.get("ms")
                if outcome in VOICE_OUTCOMES and type(ms) is int and 0 <= ms <= 120000 and not remote:
                    from . import reliability
                    await asyncio.to_thread(reliability.record, "voice_capture", status=outcome, ms=ms,
                                            mode=m.get("mode") if m.get("mode") in VOICE_MODES else "")
            elif t == "narrate":
                mk_live.set_narration(bool(m.get("on")))
            elif t == "marketing_generate":
                from .tools import marketing as mk_tools
                slugs = list(mk_tools.brands())
                slug = str(m.get("brand") or "")
                if slugs and not config.TEST:
                    answer = mk_live.generate(slug if slug in slugs else slugs[0])
                    if answer != "started":
                        hub.emit("alert", title="Marketing", text=answer)
            elif t == "open":
                # Lead cards, search results and panel buttons: open in the user's own Chrome, tiled beside ORION.
                target = str(m.get("target", "")).strip()[:500]
                if target:
                    threading.Thread(target=_open, args=(target,), daemon=True).start()
            elif t == "lead_status":
                store.update_lead(m["id"], status=m["status"])
                leads.push_leads()
            elif t == "reminder_done":
                store.update_reminder(m["id"], done=1)
                hub.emit("reminders", items=store.list_reminders())
    except WebSocketDisconnect:
        pass
    finally:
        hub.clients.discard(sock)


app.mount("/tts", StaticFiles(directory=str(TTS_DIR), check_dir=False), name="tts")
app.mount("/data/leads", StaticFiles(directory=str(DATA / "leads"), check_dir=False), name="leadshots")
from .marketing.dashboard.app import app as marketing_pages  # noqa: E402

app.mount("/marketing", marketing_pages, name="marketing")
try:                                       # ORION Enterprise's dashboard (business research), same desktop-only gate
    from enterprise.dashboard import app as enterprise_pages  # noqa: E402
    app.mount("/enterprise", enterprise_pages, name="enterprise")
except Exception:  # noqa: BLE001  (an isolated copy of ORION may not carry the engine)
    log.info("ORION Enterprise is not mounted")
app.mount("/", StaticFiles(directory=str(UI)), name="ui")
