"""End-to-end hands-free check: the real HUD in Chrome, a fake microphone, a private ORION copy (port 8791).

A  no voiceprint: "Orion, what time is it?", then loud music; the music must not extend the turn.
B  voiceprint enrolled: another voice starts 0.6 s after the request (shorter than the end-of-turn pause).
C  voiceprint enrolled: another voice starts while the request is being transcribed.
D  voiceprint enrolled: the OWNER continues after a pause; that stays one request (a pause never splits it).
E  voiceprint enrolled, mic clicked: another person talks in short phrases (lyrics, interjections): nothing sent.
F  voiceprint enrolled, mic clicked: the owner's short answer "Yes, please." is still sent.
G  voiceprint enrolled: talking back. "Orion, what time is it?", ORION answers aloud (real model, real speech in the
   page), then a second question with NO wake word; both must arrive. Its timing depends on how fast the local
   model answers, so the exact moments (a quick answer right as ORION stops) are tested in scripts/test_talkback.mjs.
Each of A to F passes only when exactly one request reaches ORION with the expected words and nothing of the other voice.
Needs a trained wake-word model on this PC (data/voice/wake.npz).

    .venv\\Scripts\\python.exe scripts\\check_voice_browser.py
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
import soundfile as sf

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config, security  # noqa: E402
from orion.voice import features as F  # noqa: E402
from scripts.test_listener import fan, say  # noqa: E402

PORT = 8791


def music(seconds: float) -> np.ndarray:
    """Chords, a bass line and a kick drum: loud, tonal and rhythmic, but not speech."""
    t = np.arange(int(F.SR * seconds)) / F.SR
    out = np.zeros_like(t)
    roots = (220.0, 196.0, 174.6, 196.0)
    for i, root in enumerate(roots * int(seconds)):
        seg = (t >= i * 0.5) & (t < (i + 1) * 0.5)
        for ratio in (1, 1.26, 1.5, 2):
            out[seg] += np.sin(2 * np.pi * root * ratio * t[seg]) * 0.15
        out[seg] += np.sin(2 * np.pi * root / 2 * t[seg]) * 0.25
    kick = np.sin(2 * np.pi * 60 * t) * np.exp(-((t % 0.5) * 18))
    return (out + kick * 0.6).astype(np.float32) / 1.6


def noisy(x, seed):
    return (x + fan(len(x) / F.SR + 0.1, 0.02, seed)[:len(x)]).astype(np.float32)


def scenario(name: str, audio: np.ndarray, owner_clips: list | None, want=("time",),
             banned=("news", "weather", "cloudy", "rain"), button="#handsfree", expect=1, listen_s=10) -> bool:
    work = Path(tempfile.mkdtemp(prefix="orion-voice-check-"))
    voice = work / "data" / "voice"
    voice.mkdir(parents=True)
    shutil.copy(config.DATA / "voice" / "wake.npz", voice / "wake.npz")
    if owner_clips:
        from unittest.mock import patch
        from orion.voice import speaker
        with patch.object(config, "DATA", work / "data"):
            speaker.enroll(owner_clips, [say("Someone else is talking here.", v) for v in ("bf_emma", "af_heart")])
    mic = work / "mic.wav"
    sf.write(str(mic), audio, F.SR, subtype="PCM_16")
    env = {**os.environ, "ORION_PORT": str(PORT), "ORION_TEST": "1", "ORION_DATA_DIR": str(work / "data"),
           "ORION_MODELS_DIR": str(config.MODELS), "PYTHONIOENCODING": "utf-8"}
    log = open(work / "instance.log", "w", encoding="utf-8")
    proc = subprocess.Popen([sys.executable, "-m", "orion", "--no-window"], cwd=str(ROOT), env=env, stdout=log,
                            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        for _ in range(120):
            try:
                socket.create_connection(("127.0.0.1", PORT), 0.5).close()
                break
            except OSError:
                time.sleep(0.5)
        key = security.read_access_key(work / "data" / security.KEY_FILE)
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(),
                                         args=["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                               f"--use-file-for-fake-audio-capture={mic}%noloop",
                                               "--autoplay-policy=no-user-gesture-required"])
            # 1600 px wide: at Playwright's default 1280 the floating Conversation window covers the mic button
            page = browser.new_context(permissions=["microphone"], viewport={"width": 1600, "height": 950}).new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{PORT}/#orion-key={key}")
            page.wait_for_selector("#chip-tools.ok", timeout=30000)
            # Production loads Whisper at startup; the private copy does not, so warm it like production.
            page.evaluate("""async () => { const n = 16000, b = new ArrayBuffer(44 + n * 2), v = new DataView(b);
                const s = (o, t) => [...t].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
                s(0,'RIFF'); v.setUint32(4,36+n*2,true); s(8,'WAVEfmt '); v.setUint32(16,16,true); v.setUint16(20,1,true);
                v.setUint16(22,1,true); v.setUint32(24,16000,true); v.setUint32(28,32000,true); v.setUint16(32,2,true);
                v.setUint16(34,16,true); s(36,'data'); v.setUint32(40,n*2,true);
                await fetch('/api/stt', {method:'POST', headers:{'Content-Type':'audio/wav'}, body:b}); }""")
            page.reload()
            page.wait_for_selector("#chip-tools.ok", timeout=30000)
            started = time.time()
            page.click(button)
            try:
                page.wait_for_selector(".msg.user", timeout=40000 if expect else 15000)
            except Exception:
                if expect:
                    raise
            first = time.time() - started
            time.sleep(listen_s)                             # the other voice and the noise keep playing
            users = page.locator(".msg.user").all_inner_texts()
            browser.close()
        text = " ".join(users).lower()
        ok = (len(users) == expect and all(w in text for w in want) and not any(w in text for w in banned)
              and not errors)
        print(f"{name}: {'PASS' if ok else 'FAIL'} user messages={users} first after {first:.1f}s errors={errors}")
        return ok
    finally:
        proc.terminate()
        proc.wait(15)
        log.close()
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    if not (config.DATA / "voice" / "wake.npz").exists():
        print("SKIP: no trained wake-word model yet")
        return 0
    me = say("Orion, what time is it?", "am_adam")
    other = say("And in other news, the weather tomorrow will be cloudy with some rain in the afternoon.", "bf_emma")
    head = [fan(4, 0.02), noisy(me, 2)]
    a = np.concatenate(head + [fan(0.4, 0.02, 3), music(12) * 0.5, fan(20, 0.02, 5)])
    b = np.concatenate(head + [fan(0.6, 0.02, 3), noisy(other * 0.6, 4), fan(25, 0.02, 5)])
    c = np.concatenate(head + [fan(1.9, 0.02, 3), noisy(other * 0.6, 4), fan(25, 0.02, 5)])
    first = say("Orion, play some music", "am_adam")
    rest = say("by Hans Zimmer from the Interstellar soundtrack.", "am_adam")
    d = np.concatenate([fan(4, 0.02), noisy(first, 2), fan(1.6, 0.02, 3), noisy(rest, 4), fan(25, 0.02, 5)])
    chatter = []
    for t in ("Look at me.", "Look at me.", "Okay.", "It's on the roof.", "Don't listen to him."):
        chatter += [noisy(say(t, "bf_emma"), 6), fan(0.4, 0.02, 7)]
    e = np.concatenate([fan(1.5, 0.02)] + chatter + [fan(25, 0.02, 5)])
    f = np.concatenate([fan(1.5, 0.02), noisy(say("Yes, please.", "am_adam"), 2), fan(25, 0.02, 5)])
    owner = [say(t, "am_adam") for t in ("I need to finish the website by Friday.", "Remind me to call the bank.",
                                         "The weather looks good today.", "Play some relaxing music please.")]
    # G: the second question starts 26 s in: after ORION's spoken answer to the first (which ends about 6 s in),
    # inside the 25 s it keeps listening in hands-free.
    again = say("And what is the date tomorrow?", "am_adam")
    g = np.concatenate([fan(4, 0.02), noisy(me, 2), fan(20, 0.02, 3), noisy(again, 4), fan(30, 0.02, 5)])
    results = [scenario("A music after the request, no voiceprint", a, None),
               scenario("B other voice 0.6 s after", b, owner),
               scenario("C other voice during transcription", c, owner),
               scenario("D owner continues after a pause", d, owner, want=("music", "zimmer"), banned=()),
               scenario("E other voice in short phrases, mic clicked", e, owner, want=(), banned=(), button="#mic",
                        expect=0),
               scenario("F owner's short answer, mic clicked", f, owner, want=("yes",), banned=(), button="#mic"),
               scenario("G talking back without the wake word", g, owner, want=("time", "tomorrow"), banned=(),
                        expect=2, listen_s=40)]
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
