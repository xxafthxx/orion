"""Mirror mode in the browser: the pose model, the copying of a pose by ORION's body, and the camera path in the HUD.

    .venv\\Scripts\\python.exe -m scripts.check_mirror_browser

1. Lab page (ui/ served from a private port): the body and hand models load and the body is found in a still picture
   (design-reference/body-tpose-front.png, a T-pose); ORION copies it and its arms must come out level. Then made-up
   readings are given straight to the body, so the copying is tested whatever the models see: arm directions; each
   hand with its palm toward the viewer, away, up and down, and as a fist (measured from where the body's finger
   bones end up); a turned and a nodding head; and a close-up in which only head and shoulders are in the picture.
2. HUD (a private ORION copy on port 8792, real content security policy): Chrome is given a fake camera that shows
   the same still picture; MIRROR is clicked; the canvas must report mirror mode on and the body moved by 'mirror';
   a second click must switch it off. Screenshots go to data/mirror-check/.

Nothing here uses the real camera, and the running ORION is not touched.
"""
from __future__ import annotations

import base64
import functools
import http.server
import io
import math
import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config, security  # noqa: E402
from scripts.check_mindmap_browser import PORT, start_copy  # noqa: E402
from scripts.lab_shot import Quiet  # noqa: E402

SHOTS = ROOT / "data" / "mirror-check"
STILL = ROOT / "design-reference" / "body-tpose-front.png"
GPU = ["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"]

ARMS = """() => { const B = lab.emb.bones, V = B.hips.position.constructor, p = n => B[n].getWorldPosition(new V());
  const d = (a, b) => { const v = p(b).sub(p(a)).normalize(); return [+v.x.toFixed(2), +v.y.toFixed(2), +v.z.toFixed(2)]; };
  return { motion: lab.emb.motion, upperL: d('upperarm.L', 'forearm.L'), foreL: d('forearm.L', 'hand.L'), upperR: d('upperarm.R', 'forearm.R'), foreR: d('forearm.R', 'hand.R') }; }"""


def still_jpeg(size=(640, 480)) -> bytes:
    """The still picture on a mid-grey ground at camera size, as JPEG bytes."""
    from PIL import Image
    im = Image.open(STILL).convert("RGBA")
    im.thumbnail((size[0], size[1]))
    ground = Image.new("RGBA", size, (96, 100, 108, 255))
    ground.alpha_composite(im, ((size[0] - im.width) // 2, (size[1] - im.height) // 2))
    out = io.BytesIO()
    ground.convert("RGB").save(out, "JPEG", quality=90)
    return out.getvalue()


def _add(a, b, k=1.0):
    return [a[i] + b[i] * k for i in range(3)]


def _unit(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def hand_points(side, fingers, thumb_side, curl=0.0):
    """The 21 points of a hand as the hand model numbers them, in ORION's axes: fingers pointing along `fingers`, the
    thumb's side of the palm toward `thumb_side`, every finger joint bent by about `curl` radians toward the palm."""
    sx = 1 if side == "L" else -1
    g = _unit(fingers)
    t = _unit(_add(thumb_side, g, -sum(x * y for x, y in zip(thumb_side, g))))
    palm = _cross(_add([0, 0, 0], g, sx), t)                 # the palm's side: opposite the back of the hand
    pts = [[0.0, 0.0, 0.0] for _ in range(21)]

    def finger(base, at, bend):
        p, a = base, 0.0
        pts[at] = p
        for k, length in enumerate((0.04, 0.025, 0.02)):
            a += bend * (1.0, 1.1, 0.7)[k]
            p = _add(p, _add(_add([0, 0, 0], g, math.cos(a)), palm, math.sin(a)), length)
            pts[at + k + 1] = p

    for at, along, aside in ((5, 0.09, 0.03), (9, 0.095, 0.008), (13, 0.09, -0.014), (17, 0.08, -0.034)):
        finger(_add(_add([0, 0, 0], g, along), t, aside), at, curl)
    td, p = _unit(_add(_add([0, 0, 0], t, 0.8), g, 0.6)), _add(_add([0, 0, 0], g, 0.02), t, 0.03)
    pts[1] = p
    for k, length in enumerate((0.04, 0.03, 0.025)):
        p = _add(p, td, length)
        pts[2 + k] = p
    return pts


def made_up(arm_l, fore_l, arm_r, fore_r, hands=None, nose=(0.0, 0.0), close_up=False):
    """A reading in ORION's axes from four directions (upper arm and forearm, ORION's left then right). `hands` =
    {"L": points, "R": points}; `nose` moves the nose in the picture (a turned or nodding head); `close_up` puts
    everything below the shoulders outside the picture, as a webcam on a desk does."""
    pts = {"shoulder.L": [0.2, 1.45, 0], "shoulder.R": [-0.2, 1.45, 0], "hip.L": [0.12, 0.95, 0], "hip.R": [-0.12, 0.95, 0],
           "ear.L": [0.08, 1.68, 0], "ear.R": [-0.08, 1.68, 0], "nose": [0, 1.655, 0.1]}
    for s, up, fo in (("L", arm_l, fore_l), ("R", arm_r, fore_r)):
        pts[f"elbow.{s}"] = _add(pts[f"shoulder.{s}"], up, 0.3)
        pts[f"wrist.{s}"] = _add(pts[f"elbow.{s}"], fo, 0.27)
        for f in ("index", "pinky", "thumb"):
            pts[f"{f}.{s}"] = _add(pts[f"wrist.{s}"], fo, 0.08)
    # in the picture: seen straight on, x and y as they are (only ratios and angles are read from it)
    img = {k: [v[0], v[1]] for k, v in pts.items()}
    img["nose"] = [nose[0], 1.655 + nose[1]]
    seen = lambda k: not close_up or k.split(".")[0] in ("shoulder", "ear", "nose")
    return {"pts": pts, "img": img, "vis": {k: 1 if seen(k) else 0.05 for k in pts}, "inside": {k: seen(k) for k in pts},
            "hands": {"L": (hands or {}).get("L"), "R": (hands or {}).get("R")}}


def near(got, want, tol=0.25) -> bool:
    return all(abs(g - w) <= tol for g, w in zip(got, want))


# What a hand of the body really shows, measured from where its bones are (not from the numbers that posed it):
# the way its fingers point, the way the thumb's side of the palm faces, and the first two segments of the index finger.
HAND = """s => { const B = lab.emb.bones, V = B.hips.position.constructor, p = n => B[n + '.' + s].getWorldPosition(new V());
  const d = (a, b) => { const v = p(b).sub(p(a)).normalize(); return [+v.x.toFixed(2), +v.y.toFixed(2), +v.z.toFixed(2)]; };
  return { fingers: d('hand', 'middle1'), thumbSide: d('pinky1', 'index1'), index1: d('index1', 'index2'), index2: d('index2', 'index3') }; }"""
FACE = """() => { const B = lab.emb.bones, v = new B.hips.position.constructor(0, 0, 1).applyQuaternion(B.head.getWorldQuaternion(B.head.quaternion.clone()));
  return [+v.x.toFixed(2), +v.y.toFixed(2), +v.z.toFixed(2)]; }"""


def lab_part(pw, results: list[str]) -> None:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "ui")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(), args=GPU)
        page = browser.new_page(viewport={"width": 900, "height": 760})
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and not m.text.startswith("INFO:") and errors.append(m.text))      # the model logs its start-up as INFO: at error level
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/lab.html?form=humanoid&bare=1&state=idle")
        page.wait_for_function("window.lab !== undefined && lab.emb && lab.emb.motion === 'idle'", timeout=30000)
        time.sleep(2)

        def hold(pose, name, read=ARMS, arg=None, seconds=1.6):
            page.evaluate("p => { clearInterval(window.__keep); window.__keep = setInterval(() => { lab.emb.mirror = p; }, 40); }", pose)
            time.sleep(seconds)
            got = page.evaluate(read, arg) if arg is not None else page.evaluate(read)
            page.screenshot(path=str(SHOTS / f"{name}.png"))
            return got

        # the models on a still picture
        url = "data:image/jpeg;base64," + base64.b64encode(still_jpeg()).decode()
        t0 = time.time()
        pose = page.evaluate("""async url => { const m = await import('/js/mirror.js'); const im = new Image(); im.src = url; await im.decode();
            return m.poseOfImage(im, { hands: true }); }""", url)
        results.append(f"body and hand models loaded and ran in {time.time() - t0:.1f} s, each on its own thread; figure found in the still: {bool(pose)}"
                       + (f"; body {pose['ms']:.0f} ms, hands {pose['handMs']:.0f} ms for the first picture ({pose['found']} hands found in it)" if pose else ""))
        if pose:
            a = hold(pose, "1-still-tpose")
            ok = a["motion"] == "mirror" and a["upperL"][0] > 0.8 and a["upperR"][0] < -0.8
            results.append(f"{'PASS' if ok else 'FAIL'} still T-pose copied: {a}")
        cases = {"2-arms-up": ((0, 1, 0), (0, 1, 0), (0, 1, 0), (0, 1, 0)), "3-arms-down": ((0, -1, 0), (0, -1, 0), (0, -1, 0), (0, -1, 0)),
                 "4-left-forward": ((0, 0, 1), (0, 0, 1), (0, -1, 0), (0, -1, 0))}
        for name, (ul, fl, ur, fr) in cases.items():
            a = hold(made_up(ul, fl, ur, fr), name)
            ok = a["motion"] == "mirror" and near(a["upperL"], ul) and near(a["foreL"], fl) and near(a["upperR"], ur) and near(a["foreR"], fr)
            results.append(f"{'PASS' if ok else 'FAIL'} {name}: {a}")

        # hands: which way the palm faces, where the fingers point, and how far they are bent. One hand at a time is
        # raised beside its shoulder (or held out), the other arm hangs.
        raised, out, hang = ((0.3, -0.9, 0.3), (0, 1, 0)), ((0, -1, 0), (0, 0, 1)), ((0, -1, 0), (0, -1, 0))
        for s, sx in (("L", 1), ("R", -1)):
            flip = lambda v: tuple(c * sx if i == 0 else c for i, c in enumerate(v))
            # (name, arm, fingers, thumb side, bend of the fingers); directions given for ORION's left, mirrored for the right
            shapes = [("palm-to-viewer", raised, (0, 1, 0), (-1, 0, 0), 0.0), ("back-of-hand-to-viewer", raised, (0, 1, 0), (1, 0, 0), 0.0),
                      ("palm-up", out, (0, 0, 1), (1, 0, 0), 0.0), ("palm-down", out, (0, 0, 1), (-1, 0, 0), 0.0), ("fist", raised, (0, 1, 0), (-1, 0, 0), 1.25)]
            for name, arm, g, t, curl in shapes:
                g, t, arm = flip(g), flip(t), (flip(arm[0]), flip(arm[1]))
                l_arm, r_arm = (arm, hang) if s == "L" else (hang, arm)
                pts = hand_points(s, g, t, curl)
                h = hold(made_up(l_arm[0], l_arm[1], r_arm[0], r_arm[1], hands={s: pts}), f"5-hand-{s}-{name}", HAND, s)
                seg = lambda a, b: _unit(_add(pts[b], pts[a], -1))
                palm_want, palm_got = _cross(_add([0, 0, 0], g, sx), t), _cross(_add([0, 0, 0], h["fingers"], sx), h["thumbSide"])
                ok = near(h["fingers"], g, 0.35) and near(h["thumbSide"], t, 0.4) and near(palm_got, palm_want, 0.4) \
                    and near(h["index1"], seg(5, 6), 0.35) and near(h["index2"], seg(6, 7), 0.4)
                results.append(f"{'PASS' if ok else 'FAIL'} {s} hand {name}: fingers {h['fingers']} (shown {list(g)}), thumb side {h['thumbSide']} (shown {list(t)}), "
                               f"palm faces {[round(c, 2) for c in palm_got]} (shown {[round(c, 2) for c in palm_want]}), index finger {h['index1']} then {h['index2']} "
                               f"(shown {[round(c, 2) for c in seg(5, 6)]} then {[round(c, 2) for c in seg(6, 7)]})")

        # head: the nose to one side of the ears' middle is a turned head, lower than usual a nod
        for name, nose, want in (("turned-to-its-left", (0.05, 0), lambda f: f[0] > 0.3), ("turned-to-its-right", (-0.05, 0), lambda f: f[0] < -0.3),
                                 ("nodding", (0, -0.05), lambda f: f[1] < -0.2), ("straight", (0, 0), lambda f: abs(f[0]) < 0.12 and abs(f[1]) < 0.15)):
            f = hold(made_up(*hang, *hang, nose=nose), f"6-head-{name}", FACE)
            results.append(f"{'PASS' if want(f) else 'FAIL'} head {name}: the face points {f}")

        # a webcam on a desk: head and shoulders only. Head and trunk follow; the arms, which are only guessed, hang.
        f = hold(made_up((1, 0, 0), (1, 0, 0), (-1, 0, 0), (-1, 0, 0), nose=(0.05, 0), close_up=True), "7-close-up", FACE)
        a = page.evaluate(ARMS)
        layers = page.evaluate("() => lab.emb.layers.parts")
        ok = a["motion"] == "mirror" and f[0] > 0.3 and a["upperL"][1] < -0.8 and a["upperR"][1] < -0.8
        results.append(f"{'PASS' if ok else 'FAIL'} close-up (elbows and wrists outside the picture): head follows {f}, arms hang {a['upperL']} {a['upperR']}; "
                       f"sources {dict((k, v['source']) for k, v in layers.items())}")
        page.evaluate("() => clearInterval(window.__keep)")
        time.sleep(1.6)
        back = page.evaluate("() => lab.emb.motion")
        results.append(f"{'PASS' if back != 'mirror' else 'FAIL'} body returns to its clip when the pose stops: {back}")
        results.extend(f"FAIL page error: {e[:200]}" for e in errors)
        browser.close()
    finally:
        srv.shutdown()


def hud_part(pw, results: list[str]) -> None:
    work = Path(tempfile.mkdtemp(prefix="orion-mirror-check-"))
    cam = work / "camera.mjpeg"
    # Chrome's fake camera plays a file of JPEG frames: the moving test figure when it has been rendered
    # (assets-src/body/render_tracking_test.py, the "desk" view), else the still picture
    moving = sorted((ROOT / "data" / "tracking-test" / "desk").glob("frame-*.jpg"))
    cam.write_bytes(b"".join(f.read_bytes() for f in moving[:420]) if moving else still_jpeg() * 30)
    proc = start_copy(work, 12)
    try:
        key = security.read_access_key(work / "data" / security.KEY_FILE)
        browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(),
                                     args=GPU + ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream",
                                                 f"--use-file-for-fake-video-capture={cam}"])
        page = browser.new_context(viewport={"width": 1600, "height": 950}).new_page()
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and "401" not in m.text and not m.text.startswith("INFO:") and errors.append(m.text))
        page.goto(f"http://127.0.0.1:{PORT}/{'?pose=gpu' if '--gpu' in sys.argv else ''}#orion-key={key}")      # --gpu: the models on the graphics card
        page.wait_for_selector("#chip-link.ok", timeout=30000)
        data = lambda k: page.evaluate("k => document.querySelector('#core').dataset[k]", k)
        for _ in range(120):
            if data("figure") == "idle":
                break
            time.sleep(0.5)
        page.locator("#mirror").click()
        for _ in range(80):
            if data("mirror") == "on":
                break
            time.sleep(0.5)
        results.append(f"{'PASS' if data('mirror') == 'on' else 'FAIL'} HUD: MIRROR switches the camera on under the real security policy: {data('mirror')}")
        time.sleep(3)
        results.append(f"{'PASS' if data('motion') == 'mirror' else 'FAIL'} HUD: the body is moved by the camera's pose: {data('motion')}")
        time.sleep(6)
        results.append(f"INFO HUD while mirroring: {data('fps')} frames a second drawn, {data('stalls')} stalls since load; body found {data('poseFps')} times a second "
                       f"({data('poseMs')} ms each), hands looked for {data('handFps')} times a second ({data('handMs')} ms each), "
                       f"{data('poseLag')} ms from a camera picture to its reading, models on the {data('poseOn')}")
        results.append(f"{'PASS' if page.locator('.mirror-view video').count() == 1 else 'FAIL'} HUD: the camera picture is shown")
        page.locator("#stage").screenshot(path=str(SHOTS / "5-hud-mirror.png"))
        page.locator("#mirror").click()
        time.sleep(2.5)
        off = data("mirror") == "off" and page.locator(".mirror-view").count() == 0 and data("motion") != "mirror"
        results.append(f"{'PASS' if off else 'FAIL'} HUD: a second click switches it off: mirror={data('mirror')}, motion={data('motion')}")
        results.extend(f"FAIL HUD page error: {e[:200]}" for e in errors)
        browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(10)
        except Exception:
            proc.kill()
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    from playwright.sync_api import sync_playwright
    SHOTS.mkdir(parents=True, exist_ok=True)
    results: list[str] = []
    with sync_playwright() as pw:
        if "--hud-only" not in sys.argv:
            lab_part(pw, results)
        hud_part(pw, results)
    for r in results:
        print(r)
    bad = [r for r in results if r.startswith("FAIL")]
    print("ALL MIRROR CHECKS PASSED" if not bad else f"{len(bad)} MIRROR CHECK(S) FAILED", "| screenshots:", SHOTS)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
