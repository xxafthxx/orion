"""Mirror mode measured against the truth: does ORION's body copy a moving figure accurately and smoothly?

    .venv\\Scripts\\python.exe -m scripts.check_tracking_browser [room|desk ...] [--sheet]

assets-src/body/render_tracking_test.py renders a figure going through what a person does in front of a camera (a
wave, arms up, out and forward, palms down and up, fists, hands to the chest, head turns, a nod, a tilt, a lean of the
trunk), seen from two cameras ("room": standing back; "desk": a webcam at arm's length), and writes the figure's true
pose for every frame. Here every picture goes through the real camera models (body and hands, the files mirror mode
uses), their readings through mirror.js's steadying and into ORION's body on the Visual Lab page, one camera frame at a
time (the body is stepped by hand, so a slow PC changes nothing). After each frame ORION's own pose is measured from
where its bones are and compared with the figure's, mirrored: the figure's right arm is ORION's left.

Reported per view:
  * how far each part is from the truth, in degrees: typically (median) and at worst (95th percentile), over the
    frames in which the camera had that part;
  * how many frames behind the figure ORION is (the delay that makes the difference smallest);
  * how smooth it moves: the largest change of any arm bone's speed from one drawn frame to the next;
  * how much of the time the camera had each arm and each hand.
--sheet also writes data/tracking-test/sheet-<view>.jpg: the figure (flipped, as a mirror shows it) beside ORION at
every pose, for looking at.

The running ORION is not touched and no camera is used.
"""
from __future__ import annotations

import functools
import http.server
import json
import math
import statistics
import sys
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config  # noqa: E402
from scripts.lab_shot import Quiet  # noqa: E402

DATA = ROOT / "data" / "tracking-test"
GPU = ["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"]
# How far ORION may be from the truth and still pass (degrees: typically = median, at worst = 95th percentile). These
# are not wishes: they are what the camera models allow on this footage, with a margin, as measured on 25 Nov 2026
# (upper arm 8 / 30 and 8 / 45, forearm 6 / 26 and 11 / 44, hand 9 / 40 and 25 / 42, index finger 8 / 69 and 15 / 53,
# chest 5 / 10 and 4 / 9 in the room and desk views). They catch the solver getting worse. Two things are reported
# but not judged: which way a palm faces at worst (the hand model reads a hand seen edge-on upside down, on its own
# points in one reading out of seven), and the head (the test figure has no face for the body model to find).
LIMITS = {"upper": (12, 50), "fore": (15, 50), "fingers": (30, 55), "palm": (42, None), "index": (25, 78), "head": (None, None), "chest": (8, 16)}
WORDS = {"upper": "upper arm", "fore": "forearm", "fingers": "hand (where the fingers point)", "palm": "palm (which way it faces)", "index": "index finger", "head": "head", "chest": "chest"}

SETUP = """async () => {
  const m = (await import('/js/mirror.js')).forChecks, pose = m.startWorker('pose'), hand = m.startWorker('hands');
  await pose.ready; await hand.ready;
  const B = lab.emb.bones, V = B.hips.position.constructor, Q = B.hips.quaternion.constructor;
  const at = n => B[n].getWorldPosition(new V());
  const dir = (a, b) => at(b).sub(at(a)).normalize().toArray().map(x => +x.toFixed(4));
  const turned = (n, v) => new V(...v).applyQuaternion(B[n].getWorldQuaternion(new Q())).toArray().map(x => +x.toFixed(4));
  const arms = Object.keys(B).filter(n => /^(upperarm|forearm|hand)\\./.test(n));
  const prev = arms.map(n => B[n].quaternion.clone()), speed = arms.map(() => 0);
  const S = { t: 0, body: {}, hands: { L: {}, R: {}, seen: { L: -9, R: -9 } }, reading: { pts: null, hands: { L: null, R: null } } };
  for (let i = 0; i < 40; i++) lab.step(1 / 60);                       // the idle, standing
  arms.forEach((n, i) => prev[i].copy(B[n].quaternion));
  window.__trk = async (url, dt) => {
    const img = new Image(); img.src = url; await img.decode();
    const body = await m.ask(pose.worker, await createImageBitmap(img), S.t * 1000);
    const hres = await m.ask(hand.worker, await createImageBitmap(img), S.t * 1000);
    if (body.world) Object.assign(S.reading, m.toBody(body, S.body, dt));
    const by = m.takeHands(S.reading, S.hands, hres.hands, body.world ? body : null, S.t, dt);
    if (body.world) lab.emb.mirror = S.reading;
    let jerk = 0, step = 0, which = '';
    for (let k = 0; k < 2; k++) {                                       // the screen is drawn twice per camera frame
      lab.step(dt / 2);
      arms.forEach((n, i) => { const a = 2 * Math.acos(Math.min(1, Math.abs(prev[i].dot(B[n].quaternion)))) * 180 / Math.PI;
        jerk = Math.max(jerk, Math.abs(a - speed[i])); if (a > step) { step = a; which = n; } speed[i] = a; prev[i].copy(B[n].quaternion); });
    }
    S.t += dt;
    await new Promise(requestAnimationFrame);
    const out = { found: !!body.world, hands: { L: !!S.reading.hands.L, R: !!S.reading.hands.R }, source: Object.fromEntries(Object.entries(lab.emb.layers.parts).map(([k, v]) => [k, v.source === 'camera' && v.settled >= 1])),
      jerk: +jerk.toFixed(3), step: +step.toFixed(3), which, head: turned('head', [0, 0, 1]), headUp: turned('head', [0, 1, 0]), chest: turned('chest', [0, 0, 1]), chestUp: turned('chest', [0, 1, 0]) };
    for (const s of ['L', 'R']) out[s] = { upper: dir('upperarm.' + s, 'forearm.' + s), fore: dir('forearm.' + s, 'hand.' + s), fingers: dir('hand.' + s, 'middle1.' + s),
      thumbSide: dir('pinky1.' + s, 'index1.' + s), index1: dir('index1.' + s, 'index2.' + s), index2: dir('index2.' + s, 'index3.' + s) };
    if (window.__raw && body.world) out.raw = { pts: S.reading.pts, img: S.reading.img, vis: S.reading.vis, hands: S.reading.hands };      // --raw: the steadied readings, for study
    return out;
  };
}"""


def mirrored(v):
    """A direction of the figure (Blender's axes: +X its left, -Y its front, +Z up) as ORION facing it shows it."""
    return (-v[0], v[2], -v[1])


def angle(a, b) -> float:
    d = sum(x * y for x, y in zip(a, b)) / (math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(x * x for x in b)) or 1)
    return math.degrees(math.acos(max(-1.0, min(1.0, d))))


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def errors(truth, got, lag: int):
    """Per quantity, the list of differences in degrees, ORION's frame i against the figure's frame i - lag."""
    out: dict[str, list[float]] = {k: [] for k in LIMITS}
    for i, g in enumerate(got):
        if i - lag < 0 or not g["found"]:
            continue
        t = truth[i - lag]
        if g["source"]["head"]:
            out["head"].append(max(angle(g["head"], mirrored(t["head"]["front"])), angle(g["headUp"], mirrored(t["head"]["up"]))))      # where it faces, and its tilt
        if g["source"]["trunk"]:
            out["chest"].append(max(angle(g["chest"], mirrored(t["chest"]["front"])), angle(g["chestUp"], mirrored(t["chest"]["up"]))))
        for side, s in (("Left", "R"), ("Right", "L")):                 # the figure's left arm is ORION's right
            if g["source"][f"arm.{s}"]:
                out["upper"].append(angle(g[s]["upper"], mirrored(t[side]["upper"])))
                out["fore"].append(angle(g[s]["fore"], mirrored(t[side]["fore"])))
            if g["source"][f"arm.{s}"] and g["hands"][s]:
                out["fingers"].append(angle(g[s]["fingers"], mirrored(t[side]["fingers"])))
                # the palm's facing: fingers x thumb side (the mirror turns a cross product over, hence the minus)
                palm_t = tuple(-c for c in mirrored(cross(t[side]["fingers"], t[side]["thumbSide"])))
                out["palm"].append(angle(cross(g[s]["fingers"], g[s]["thumbSide"]), palm_t))
            if g["source"][f"fingers.{s}"] and g["hands"][s]:
                out["index"].append(angle(g[s]["index1"], mirrored(t[side]["index1"])))
    return out


def pct(values, q):
    v = sorted(values)
    return v[min(len(v) - 1, int(len(v) * q))] if v else float("nan")


def run(pw, view: str, sheet: bool, results: list[str]) -> None:
    truth = json.loads((DATA / "truth.json").read_text())
    frames = truth["frames"]
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "ui")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(), args=GPU)
        page = browser.new_page(viewport={"width": 760, "height": 760})
        errs: list[str] = []
        page.on("pageerror", lambda e: errs.append(str(e)))
        page.on("console", lambda m: m.type == "error" and not m.text.startswith("INFO:") and errs.append(m.text))
        page.route("**/tracking-test/**", lambda route: route.fulfill(path=str(DATA / route.request.url.split("/tracking-test/")[1]), content_type="image/jpeg"))
        page.goto(f"http://127.0.0.1:{srv.server_address[1]}/lab.html?form=humanoid&bare=1&manual=1&state=idle")
        page.wait_for_function("window.lab !== undefined && lab.emb && lab.emb.motion === 'idle'", timeout=30000)
        page.evaluate(SETUP)
        if "--raw" in sys.argv:
            page.evaluate("() => { window.__raw = true; }")
        got, shots = [], []
        for i, fr in enumerate(frames):
            got.append(page.evaluate("([u, dt]) => window.__trk(u, dt)", [f"/tracking-test/{view}/{fr['file']}", 1 / truth["fps"]]))
            if sheet and fr["frame"] in truth["keys"]:
                shots.append((fr, page.screenshot()))
        browser.close()
    finally:
        srv.shutdown()

    # the delay: the shift that makes the arms fit best
    def arm_error(lag):
        e = errors(frames, got, lag)
        both = e["upper"] + e["fore"]
        return statistics.mean(both) if both else 999
    lag = min(range(0, 9), key=arm_error)
    e = errors(frames, got, lag)
    n = len(got)
    seen = lambda key: sum(1 for g in got if g["source"][key]) * 100 // n
    results.append(f"INFO {view}: {n} frames; figure found in {sum(g['found'] for g in got) * 100 // n}% of them; the camera had ORION's left arm {seen('arm.L')}% and right arm {seen('arm.R')}% "
                   f"of the time, left fingers {seen('fingers.L')}%, right fingers {seen('fingers.R')}%; ORION is {lag} camera frames ({lag * 1000 // truth['fps']} ms) behind the figure, "
                   f"not counting the time the models themselves take")
    for key, (mid, worst) in LIMITS.items():
        if not e[key]:
            results.append(f"INFO {view} {key}: never seen by the camera in this view")
            continue
        m, w = statistics.median(e[key]), pct(e[key], 0.95)
        ok = (mid is None or m <= mid) and (worst is None or w <= worst)
        results.append(f"{'INFO' if mid is None and worst is None else 'PASS' if ok else 'FAIL'} {view} {WORDS[key]}: {m:.1f} degrees from the truth typically, {w:.1f} at worst (95th percentile), "
                       f"over {len(e[key])} readings (allowed {mid if mid is not None else 'not judged'} and {worst if worst is not None else 'not judged'})")
    moving = got[truth["fps"]:]                                        # after the first second, in which the camera takes the body over
    jerk = pct([g["jerk"] for g in moving], 0.99)
    results.append(f"{'PASS' if jerk < 5.5 else 'FAIL'} {view} smoothness: an arm bone's speed changes by at most {jerk:.2f} degrees per drawn frame from one frame to the next (99th percentile); "
                   f"largest single step {max(g['step'] for g in moving):.1f} degrees")
    results.extend(f"FAIL {view} page error: {x[:200]}" for x in errs)
    if sheet and shots:
        import io
        from PIL import Image, ImageOps
        w, h = 300, 225
        out = Image.new("RGB", (w * 2 * 4, h * ((len(shots) + 3) // 4)))
        for k, (fr, png) in enumerate(shots):
            src = ImageOps.mirror(Image.open(DATA / view / fr["file"])).resize((w, h))
            ours = Image.open(io.BytesIO(png)).convert("RGB").crop((80, 90, 680, 540)).resize((w, h))
            out.paste(src, ((k % 4) * 2 * w, (k // 4) * h)); out.paste(ours, ((k % 4) * 2 * w + w, (k // 4) * h))
        out.save(DATA / f"sheet-{view}.jpg", quality=86)
        results.append(f"INFO {view}: pictures of every pose, the figure (as in a mirror) beside ORION: {DATA / f'sheet-{view}.jpg'}")
    (DATA / f"result-{view}.json").write_text(json.dumps(got))


def main() -> int:
    from playwright.sync_api import sync_playwright
    if not (DATA / "truth.json").exists():
        print("No test footage. Render it first: blender -b --factory-startup -P assets-src/body/render_tracking_test.py")
        return 2
    views = [a for a in sys.argv[1:] if not a.startswith("--")] or ["room", "desk"]
    results: list[str] = []
    with sync_playwright() as pw:
        for view in views:
            run(pw, view, "--sheet" in sys.argv, results)
    for r in results:
        print(r)
    bad = [r for r in results if r.startswith("FAIL")]
    print("ALL TRACKING CHECKS PASSED" if not bad else f"{len(bad)} TRACKING CHECK(S) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
