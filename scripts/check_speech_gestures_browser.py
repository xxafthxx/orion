"""Gestures timed to ORION's speech, end to end: language model -> tags -> speech cues -> the HUD's body.

    .venv\\Scripts\\python.exe -m scripts.check_speech_gestures_browser ["sentence to ask"]

A private ORION copy (port 8792, test mode, its own data folder) is started and its HUD opened in headless Chrome
(audio allowed to play without a click). A request that invites gestures goes through the real language model. The
check then compares, for every gesture cue that arrived with a sentence, the moment that sentence's audio started
plus the cue's place in it, with the moment the body really started that clip (the canvas reports what moves it).

Passes when every cue was played on its word (within LATE seconds after it, or a lead's worth before), or waited for
the gesture before it to finish (gestures never cut each other short: ui/js/director.js; one whose turn would come
more than 2.5 s late is dropped, which is reported and allowed), at least half of them on their word; the reply as
shown and spoken contains no tag; and the page logged no error. The running ORION is not touched.
"""
from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config, security  # noqa: E402
from scripts.ask import ask  # noqa: E402
from scripts.check_mindmap_browser import PORT, start_copy  # noqa: E402

ASK = "Say hello to the viewers of my new YouTube channel, present what the channel is about and use your body while you talk."
EARLY, LATE = 1.1, 0.6          # seconds: a clip may start up to its lead before its word, and must not be later than this

WATCH = """() => {
  const canvas = document.querySelector('#core'), R = window.__g = { audio: [], motion: [], t0: performance.now() };
  const start = AudioBufferSourceNode.prototype.start;
  AudioBufferSourceNode.prototype.start = function (...a) { R.audio.push({ t: performance.now(), d: this.buffer ? this.buffer.duration : 0 }); return start.apply(this, a); };
  let last = '';
  const tick = () => { const m = canvas.dataset.motion || ''; if (m !== last) { R.motion.push({ t: performance.now(), m }); last = m; } requestAnimationFrame(tick); };
  requestAnimationFrame(tick);
}"""


def main() -> int:
    from playwright.sync_api import sync_playwright
    text = sys.argv[1] if len(sys.argv) > 1 else ASK
    work = Path(tempfile.mkdtemp(prefix="orion-gestures-check-"))
    proc = start_copy(work, 12)
    results: list[str] = []
    try:
        key = security.read_access_key(work / "data" / security.KEY_FILE)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(),
                                         args=["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist", "--autoplay-policy=no-user-gesture-required"])
            page = browser.new_context(viewport={"width": 1400, "height": 900}).new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and "401" not in m.text and errors.append(m.text))
            page.goto(f"http://127.0.0.1:{PORT}/#orion-key={key}")
            page.wait_for_selector("#chip-link.ok", timeout=30000)
            for _ in range(120):
                if page.evaluate("() => document.querySelector('#core').dataset.figure") == "idle":
                    break
                time.sleep(0.5)
            time.sleep(6)                                           # the greeting salute when the body first stands
            page.evaluate(WATCH)
            # the request goes in from a thread of its own: Playwright keeps an event loop running in this one
            box: dict = {}
            th = threading.Thread(target=lambda: box.update(r=asyncio.run(ask(text, port=PORT, wait=10, timeout=180, quiet=True, data_dir=work / "data"))))
            th.start()
            while th.is_alive():
                page.wait_for_timeout(250)
            r = box["r"]
            # let the last sentence finish playing and its gestures run
            for _ in range(60):
                time.sleep(0.5)
                g = page.evaluate("() => ({ n: window.__g.audio.length, last: window.__g.audio.at(-1) })")
                if g["n"] >= len(r["speech"]) and g["last"] and page.evaluate("t => performance.now() > t", g["last"]["t"] + g["last"]["d"] * 1000 + 1500):
                    break
            g = page.evaluate("() => window.__g")
            page.screenshot(path=str(ROOT / "data" / "lab" / "speech-gestures.png"))
            browser.close()
        reply = " ".join(x["text"] for x in r["replies"])
        spoken = [s for s in r["speech"] if s["text"]]
        results.append(f"INFO reply: {reply}")
        tagged = any(ch in reply for ch in "[]*") or any(ch in s["text"] for s in r["speech"] for ch in "[]*")
        results.append(f"{'PASS' if not tagged else 'FAIL'} no gesture tag or stage direction is shown or spoken")
        cues = [(i, c) for i, s in enumerate(r["speech"]) for c in s["cues"]]
        results.append(f"{'PASS' if cues else 'FAIL'} the model placed gestures: {len(cues)} in {len(r['speech'])} sentences")
        audio = g["audio"]
        starts = [m for m in g["motion"] if m["m"] not in ("idle", "texting-while-standing", "rest", "mirror", "")]
        used, on_word = set(), 0
        for i, c in cues:
            # the sentences with words are played in order; a piece without words plays right after the one before it
            words_before = sum(1 for s in r["speech"][:i + 1] if s["text"])
            if not r["speech"][i]["text"]:
                a = audio[words_before - 1] if 0 < words_before <= len(audio) else None
                want = a["t"] + a["d"] * 1000 if a else None
            else:
                a = audio[words_before - 1] if words_before - 1 < len(audio) else None
                want = a["t"] + c["at"] * a["d"] * 1000 if a else None
            got = next((m for k, m in enumerate(starts) if k not in used and m["m"] == c["clip"] and want is not None
                        and want - EARLY * 1000 <= m["t"] <= want + LATE * 1000), None)
            # the same gesture already playing at its word carries on (it is not started over): that counts as played
            during = None
            if not got and want is not None:
                before = [m for m in g["motion"] if m["t"] <= want]
                during = before[-1] if before and before[-1]["m"] == c["clip"] else None
            # ... and one that found another gesture under way waits for it (up to 2.5 s past its word, plus that
            # gesture's own fade), or is dropped
            waited = None
            if not got and not during and want is not None:
                waited = next((m for k, m in enumerate(starts) if k not in used and m["m"] == c["clip"] and want + LATE * 1000 < m["t"] <= want + 3600), None)
                if waited:
                    used.add(starts.index(waited))
            busy = bool(want is not None and [m for m in g["motion"] if m["t"] <= want] and [m for m in g["motion"] if m["t"] <= want][-1]["m"] not in ("idle", "texting-while-standing", "rest", ""))
            if got:
                used.add(starts.index(got)); on_word += 1
            off = (f"{(got['t'] - want) / 1000:+.2f} s against its word" if got else "still playing from before, carried on" if during
                   else f"waited for the gesture before it, {(waited['t'] - want) / 1000:+.2f} s" if waited
                   else "no audio for its sentence" if want is None else "dropped: the gesture before it was still under way" if busy else "not played in time")
            fine = got or during or waited or busy
            results.append(f"{'PASS' if fine else 'FAIL'} [{c.get('tag', '?')}] -> {c['clip']} at {c['at']:.2f} of \"{r['speech'][i]['text'][:60]}\": {off}")
        if cues:
            results.append(f"{'PASS' if on_word * 2 >= len(cues) else 'FAIL'} gestures on their word: {on_word} of {len(cues)}")
        results.extend(f"FAIL page error: {e[:200]}" for e in errors)
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:  # noqa: BLE001
            proc.kill()
        shutil.rmtree(work, ignore_errors=True)
    for line in results:
        print(line)
    bad = [x for x in results if x.startswith("FAIL")]
    print("ALL SPEECH GESTURE CHECKS PASSED" if not bad else f"{len(bad)} SPEECH GESTURE CHECK(S) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
