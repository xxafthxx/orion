"""A run of gestures as a reply plays them, filmed frame by frame: for judging the handovers between clips by eye.

    .venv\\Scripts\\python.exe -m scripts.lab_sequence [clip@seconds ...] [--every 0.2] [--length 6] [--out sequence.jpg]
                                                     [--view "look=0,1.2,0&dist=0.8&yaw=30"] [--full]

Opens the Visual Lab with the body stepped by hand (?manual=1), plays each clip at its moment over the idle (a name
starting with "base:" changes the looping clip instead, as the director does for the tablet; "nod:2" nods twice,
"look:wide" / "look:narrow" move the eyes) and writes a sheet of
frames, ten to a row, to data/lab/. Each frame is labelled with its time and what the animator is mixing then.
"""
from __future__ import annotations

import functools
import http.server
import io
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config  # noqa: E402
from scripts.lab_shot import Quiet  # noqa: E402

DEFAULT = ["greeting@0", "present-to-side@1.2", "talking-asking@2.3", "pointing@3.4"]


def _opt(name: str, default: str) -> str:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main() -> int:
    from PIL import Image, ImageDraw
    from playwright.sync_api import sync_playwright
    every, length, out_name = float(_opt("--every", "0.2")), float(_opt("--length", "6")), _opt("--out", "sequence.jpg")
    args = [a for i, a in enumerate(sys.argv[1:], 1) if "@" in a and sys.argv[i - 1] not in ("--every", "--length", "--out", "--view", "--tile")]
    plan = sorted(((float(a.rsplit("@", 1)[1]), a.rsplit("@", 1)[0]) for a in (args or DEFAULT)))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "ui")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    n = int(length / every) + 1
    w = h = int(_opt("--tile", "240"))
    sheet = Image.new("RGB", (w * 10, h * ((n + 9) // 10)))
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(), args=["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"])
            page = browser.new_page(viewport={"width": 760, "height": 760})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}/lab.html?form=humanoid&bare=1&state=idle&tablet=1&manual=1" + ("&" + _opt("--view", "") if "--view" in sys.argv else ""))
            page.wait_for_function("window.lab !== undefined && lab.emb && lab.emb.motion === 'idle'", timeout=90000)
            names = sorted({c.removeprefix("base:") for _, c in plan if not c.startswith(("nod:", "look:"))} - set(page.evaluate("() => lab.emb.clips")))
            page.evaluate("""async names => { for (const n of names) { const r = await fetch(`/assets/clips/library/${n}.json`); if (r.ok) lab.emb.addClip(await r.json()); } }""", names)
            page.evaluate("() => { for (let i = 0; i < 60; i++) lab.step(1 / 30); }")
            t, k = 0.0, 0
            for i in range(n):
                at = i * every
                while k < len(plan) and plan[k][0] <= at + 1e-6:
                    page.evaluate("c => c.startsWith('base:') ? (lab.emb.base = c.slice(5)) : c.startsWith('nod:') ? lab.emb.nod(+c.slice(4), 1) : c.startsWith('look:') ? lab.emb.look(c.slice(5), 1.5) : lab.emb.play(c)", plan[k][1])
                    k += 1
                page.evaluate("t => { for (let left = t; left > 1e-6; left -= 1 / 60) lab.step(Math.min(1 / 60, left)); return new Promise(requestAnimationFrame); }", at - t)
                t = at
                layers = page.evaluate("() => lab.emb.layers")
                shot = Image.open(io.BytesIO(page.screenshot())).convert("RGB").crop((0, 0, 760, 760) if "--full" in sys.argv else (60, 40, 700, 680)).resize((w, h))
                x, y = (i % 10) * w, (i // 10) * h
                sheet.paste(shot, (x, y))
                d = ImageDraw.Draw(sheet)
                d.text((x + 4, y + 3), f"{at:.1f} s", fill=(255, 255, 255))
                for j, g in enumerate(layers["gestures"]):
                    d.text((x + 4, y + 16 + 12 * j), g, fill=(150, 220, 255))
            for e in errors:
                print("PAGE ERROR", e[:200])
            browser.close()
    finally:
        srv.shutdown()
    out = ROOT / "data" / "lab" / out_name
    out.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out, quality=86)
    print("WROTE", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
