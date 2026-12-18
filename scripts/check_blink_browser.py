"""Does the 3D view ever blink? Every drawn frame is read back and its brightness compared with the frames around it.

    .venv\\Scripts\\python.exe -m scripts.check_blink_browser [seconds per clip, default 6]

The Visual Lab page (ui/lab.html, the same body, shaders and bloom as the HUD) is opened in headless Chrome on the
graphics card. The body goes through every state and into the core and back while a second animation-frame callback,
which runs right after the page's own, reads the finished picture back from the canvas. A frame whose brightness is
less than half or more than twice the median of the frames around it is a blink (the body or the whole view gone for
a frame, or a flash). The frame's number, the clip playing and the two numbers are printed; a picture of the first
few is saved to data/blink-check/.

Nothing here touches the running ORION.
"""
from __future__ import annotations

import functools
import http.server
import statistics
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config  # noqa: E402
from scripts.lab_shot import Quiet  # noqa: E402

SHOTS = ROOT / "data" / "blink-check"
GPU = ["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"]

# Runs after the page's own frame each time (callbacks run in the order they were asked for, and this one is always
# asked for after the page's): the picture just drawn is still in the canvas and can be read.
PROBE = """() => {
  const c = document.querySelector('canvas'), gl = c.getContext('webgl2');
  window.__blink = { lum: [], body: [], tag: [], label: '', shots: [], want: 0 };
  let buf = null;
  const tick = () => {
    requestAnimationFrame(tick);
    const w = gl.drawingBufferWidth, h = gl.drawingBufferHeight;
    if (!buf || buf.length !== w * h * 4) buf = new Uint8Array(w * h * 4);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null); gl.readPixels(0, 0, w, h, gl.RGBA, gl.UNSIGNED_BYTE, buf);
    let all = 0, n = 0, body = 0, m = 0;
    for (let y = 0; y < h; y += 5) for (let x = 0; x < w; x += 5) {
      const i = (y * w + x) * 4, v = buf[i] + buf[i + 1] + buf[i + 2]; all += v; n++;
      if (x > w * 0.3 && x < w * 0.7 && y > h * 0.25 && y < h * 0.95) { body += v; m++; }      // the middle, where the figure stands
    }
    const B = window.__blink; B.lum.push(all / n); B.body.push(body / m); B.tag.push(B.label);
    // keep a picture of a frame much darker or brighter than the one before it (the first few only)
    const k = B.body.length, prev = k > 1 ? B.body[k - 2] : body / m;
    if (B.shots.length < 4 && k > 30 && (body / m < prev * 0.5 || body / m > prev * 2 + 6)) B.shots.push([k - 1, c.toDataURL('image/png')]);
  };
  requestAnimationFrame(tick);
}"""


def blinks(values: list[float], span: int = 6) -> list[tuple[int, float, float]]:
    """Frames far from the median of their neighbours: (frame, value, median)."""
    out = []
    for i, v in enumerate(values):
        around = values[max(0, i - span):i] + values[i + 1:i + 1 + span]
        if len(around) < span:
            continue
        med = statistics.median(around)
        if v < med * 0.5 or v > med * 2 + 6:
            out.append((i, v, med))
    return out


def main() -> int:
    from playwright.sync_api import sync_playwright
    per = float(sys.argv[1]) if len(sys.argv) > 1 else 6.0
    SHOTS.mkdir(parents=True, exist_ok=True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "ui")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    bad = 0
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(), args=GPU)
            page = browser.new_page(viewport={"width": 1100, "height": 900})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}/lab.html?form=humanoid&bare=1&state=idle")
            page.wait_for_function("window.lab !== undefined && !!lab.emb", timeout=30000)
            time.sleep(1.5)
            page.evaluate(PROBE)
            label = lambda s: page.evaluate("s => { window.__blink.label = s; }", s)
            for state in ("idle", "thinking", "speaking", "listening", "warning", "idle"):
                label(f"state {state}")
                page.evaluate("s => lab.setState(s)", state)
                time.sleep(per)
            # the body leaving for the core and coming back
            for form in ("core", "humanoid"):
                label(f"form {form}")
                page.evaluate("f => lab.setForm(f, 2.4)", form)
                time.sleep(4)
            data = page.evaluate("() => window.__blink")
            browser.close()
        frames = len(data["body"])
        print(f"{frames} frames read back")
        for name in ("body", "lum"):
            # the change of form is a real change of brightness; it is looked at for single-frame drops only
            found = blinks(data[name])
            for i, v, med in found[:40]:
                print(f"BLINK ({name}) frame {i} during '{data['tag'][i]}': {v:.1f} against {med:.1f} around it")
            bad += len(found)
        import base64
        for i, url in data["shots"]:
            (SHOTS / f"frame-{i}.png").write_bytes(base64.b64decode(url.split(",", 1)[1]))
            print(f"saved the picture of frame {i} ('{data['tag'][i]}') to {SHOTS / f'frame-{i}.png'}")
        for e in errors:
            print("PAGE ERROR", e[:200])
    finally:
        srv.shutdown()
    print("NO BLINK IN ANY FRAME" if not bad else f"{bad} BLINKING FRAME(S)")
    return 1 if bad or errors else 0


if __name__ == "__main__":
    sys.exit(main())
