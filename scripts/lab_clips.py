"""A contact sheet of ORION's baked clips, for looking at each one on the body.

    .venv\\Scripts\\python.exe scripts\\lab_clips.py                -> data/lab/clips.jpg (every clip in ui/assets/clips, six moments each)
    .venv\\Scripts\\python.exe scripts\\lab_clips.py salute defeat  -> only those
    .venv\\Scripts\\python.exe scripts\\lab_clips.py --library [names]  -> the studio's library (ui/assets/clips/library), clips.jpg or library-N.jpg

Serves ui/ from a private port (never the running ORION), opens the Visual Lab in headless Chrome on the real GPU, plays
each clip once over the idle and takes six frames spread over its length. The body is stepped by hand (the lab's
?manual=1), so a clip is not waited for in real time and a long clip costs no more than a short one.
"""
from __future__ import annotations

import functools
import http.server
import io
import json
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config  # noqa: E402
from scripts.lab_shot import Quiet  # noqa: E402

OUT = ROOT / "data" / "lab"
MOMENTS = (0.12, 0.28, 0.44, 0.60, 0.76, 0.92)
if "--moments" in sys.argv:                       # --moments N: N frames spread over each clip (for judging motion, not poses)
    _n = int(sys.argv[sys.argv.index("--moments") + 1])
    MOMENTS = tuple(round((k + 0.5) / _n, 3) for k in range(_n))


def main() -> int:
    from PIL import Image, ImageDraw
    from playwright.sync_api import sync_playwright
    library = "--library" in sys.argv
    args = [a for i, a in enumerate(sys.argv[1:], 1) if not a.startswith("--") and sys.argv[i - 1] not in ("--out", "--moments")]
    folder = ROOT / "ui" / "assets" / "clips" / ("library" if library else "")
    names = args or [n for n in json.loads((folder / "index.json").read_text()) if n != "idle"]
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "ui")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    w, h = 330, 330
    sheet = Image.new("RGB", (w * len(MOMENTS), h * len(names)))
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(), args=["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"])
            page = browser.new_page(viewport={"width": 760, "height": 760})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}/lab.html?form=humanoid&bare=1&state=idle&tablet=1&manual=1" + ("&library=1" if library else ""))
            page.wait_for_function("window.lab !== undefined && lab.emb && lab.emb.motion === 'idle'", timeout=90000)
            page.evaluate("() => { for (let i = 0; i < 60; i++) lab.step(1 / 30); }")
            for row, name in enumerate(names):
                seconds = page.evaluate("n => { const c = lab.clipSeconds(n); lab.play(n); return c; }", name)
                if not seconds:
                    print("no such clip:", name)
                    continue
                done = 0.0
                for col, m in enumerate(MOMENTS):
                    page.evaluate("t => { for (let left = t; left > 1e-6; left -= 1 / 30) lab.step(Math.min(1 / 30, left)); return new Promise(requestAnimationFrame); }", seconds * m - done)
                    done = seconds * m
                    shot = Image.open(io.BytesIO(page.screenshot())).convert("RGB").crop((60, 40, 700, 680)).resize((w, h))
                    sheet.paste(shot, (col * w, row * h))
                ImageDraw.Draw(sheet).text((6, row * h + 4), f"{name} ({seconds:.1f} s)", fill=(255, 255, 255))
                page.evaluate("t => { for (let left = t; left > 1e-6; left -= 1 / 30) lab.step(Math.min(1 / 30, left)); }", seconds - done + 1.0)
            for e in errors:
                print("PAGE ERROR", e[:200])
            browser.close()
    finally:
        srv.shutdown()
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / (sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else "clips.jpg")
    sheet.save(out, quality=86)
    print("WROTE", out, f"({len(names)} clips)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
