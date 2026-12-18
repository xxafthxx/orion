"""Render ORION's presenter poses for the video studio: the real HUD body (ui/lab.html), frozen in one of the owner's
Mixamo clips at the moment the gesture reads best, on pure black (the studio lays them over a scene with a screen
blend, so black disappears and the hologram's light stays).

    .venv\\Scripts\\python.exe scripts\\studio_poses.py            # every pose missing from studio/public/orion
    .venv\\Scripts\\python.exe scripts\\studio_poses.py --all      # render them all again

Needs ORION running on 127.0.0.1:8790 (it serves the HUD files) and Chrome. Reads nothing but the HUD's own pages.
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from orion.studio import POSES, POSE_DIR  # noqa: E402

VIEW = {"width": 1350, "height": 1350}    # waist-up (the body dissolves below the hips), wide enough for an arm held out
URL = ("http://127.0.0.1:{port}/lab.html?form=humanoid&bare=1&library=1&stage=0&bg=000000"
       "&base={clip}&at={at}&look=0,1.25,0&dist=2.9")


def light_to_alpha(png: bytes, out: Path) -> None:
    """A hologram on black becomes light on transparency: alpha is how bright a pixel is, its colour that light at
    full strength. Laid over any scene it then looks as if it was projected there (no blend mode needed)."""
    import io
    import numpy as np
    from PIL import Image
    rgb = np.asarray(Image.open(io.BytesIO(png)).convert("RGB")).astype(np.float32) / 255.0
    alpha = rgb.max(axis=2)
    alpha = np.clip((alpha - 0.012) / 0.988, 0, 1)                    # the last trace of grey in the black goes
    colour = np.where(alpha[..., None] > 0, rgb / np.maximum(rgb.max(axis=2, keepdims=True), 1e-4), 0)
    rgba = np.dstack([colour, alpha])
    Image.fromarray((rgba * 255 + 0.5).astype(np.uint8), "RGBA").save(out, optimize=True)


def main() -> None:
    from playwright.sync_api import sync_playwright
    redo = "--all" in sys.argv
    port = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--port=")), "8790")
    POSE_DIR.mkdir(parents=True, exist_ok=True)
    todo = {n: p for n, p in POSES.items() if redo or not (POSE_DIR / f"{n}.png").is_file()}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", args=["--use-angle=d3d11", "--enable-gpu",
                                                              "--ignore-gpu-blocklist"])
        ctx = browser.new_context(bypass_csp=True, viewport=VIEW)
        for name, (clip, at, _) in todo.items():
            page = ctx.new_page()
            page.goto(URL.format(port=port, clip=clip, at=at))
            page.wait_for_function("window.lab && window.lab.emb && window.lab.emb.morph > 0.99", timeout=60000)
            page.wait_for_timeout(1200)                     # the glow and the dust settle
            got = page.evaluate("window.lab.emb.motion")
            if got != clip:
                raise SystemExit(f"{name}: the body played {got!r}, not {clip!r}")
            raw = page.screenshot()
            page.close()
            light_to_alpha(raw, POSE_DIR / f"{name}.png")
            print("pose", name)
        browser.close()
    (POSE_DIR / "poses.json").write_text(json.dumps({n: {"clip": c, "at": a, "use": u} for n, (c, a, u)
                                                     in POSES.items()}, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
