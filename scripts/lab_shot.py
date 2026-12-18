"""Screenshots (and frame sequences) of the Visual Lab, for comparing the embodiment against the design reference.

Serves ui/ from a private port (never the running ORION), opens /lab.html in headless Chrome on the real GPU and
writes PNGs to data/lab/. Examples:

    python scripts/lab_shot.py humanoid "form=humanoid&state=greet&at=1.6&bare=1"
    python scripts/lab_shot.py morph "bare=1" --frames 24 --every 0.12 --eval "lab.setForm('humanoid', 2.6)"
"""
from __future__ import annotations

import argparse
import functools
import http.server
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config  # noqa: E402

OUT = ROOT / "data" / "lab"


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):  # noqa: D102
        pass


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("name"); ap.add_argument("query", nargs="?", default="bare=1")
    ap.add_argument("--size", default="1672x941"); ap.add_argument("--wait", type=float, default=2.5)
    ap.add_argument("--frames", type=int, default=1); ap.add_argument("--every", type=float, default=0.1)
    ap.add_argument("--eval", default="")
    a = ap.parse_args()
    from playwright.sync_api import sync_playwright

    OUT.mkdir(parents=True, exist_ok=True)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "ui")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    w, h = (int(v) for v in a.size.split("x"))
    problems: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(),
                                         args=["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"])
            page = browser.new_page(viewport={"width": w, "height": h})
            page.on("console", lambda m: problems.append(m.text) if m.type in ("error", "warning") else None)
            page.on("pageerror", lambda e: problems.append(str(e)))
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}/lab.html?{a.query}")
            page.wait_for_function("window.lab !== undefined", timeout=20000)
            time.sleep(a.wait)
            if a.eval:
                page.evaluate(a.eval)
            for i in range(a.frames):
                f = OUT / (f"{a.name}.png" if a.frames == 1 else f"{a.name}-{i:03d}.png")
                page.screenshot(path=str(f))
                if a.frames > 1:
                    time.sleep(a.every)
            info = page.evaluate("({fps: lab.fps, gl: lab.renderer.getContext().getParameter(lab.renderer.getContext()"
                                 ".getExtension('WEBGL_debug_renderer_info')?.UNMASKED_RENDERER_WEBGL || 0x1F01),"
                                 " note: document.getElementById('note').textContent})")
            print("INFO", info)
            browser.close()
    finally:
        srv.shutdown()
    for p in problems[:12]:
        print("PAGE:", p[:400])
    print("WROTE", OUT / a.name)
    return 1 if any("rror" in p for p in problems) else 0


if __name__ == "__main__":
    sys.exit(main())
