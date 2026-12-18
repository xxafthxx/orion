"""ORION's animator, measured: is the motion continuous and are frames on time?

    .venv\\Scripts\\python.exe -m scripts.check_motion_browser

Opens the Visual Lab (ui/ served from a private port, clips on) in headless Chrome on the real GPU and, frame by
frame, records how far every bone turned and how long the frame took, while the body is put through what the HUD does
to it: changes of state in quick succession (idle, listening, thinking, speaking), gestures started in the middle of
them, and mirror mode with a pose that jitters, loses an arm and contains wrong readings. Fails when

  * any bone jumps more than JUMP degrees between two frames, or turns faster than SPEED degrees a second
    (a snap, a restart or a flip);
  * the body keeps animating its clip while the camera moves it (hips or legs move under the mirror);
  * frames take too long (more than a few over 34 ms);
  * speaking gestures from the studio library, played back to back as a reply does, make a bone jump or move the
    feet (gestures are upper-body layers: the legs stay on the idle, so the feet move no more than under the idle);
  * the tablet in his hands leans more than 6 degrees to one side or away from its reading angle, moves faster than
    a held thing does (over 250 mm/s), is not held by both hands most of the time, or has a finger passing through
    its glass in more than 6% of frames, while he types and scrolls on it;
  * a nod does not dip the head gently and bring it back, or the eyes do not narrow and widen when asked.

The running ORION is not touched and no camera is used.
"""
from __future__ import annotations

import functools
import http.server
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config  # noqa: E402
from scripts.check_mirror_browser import made_up  # noqa: E402
from scripts.lab_shot import Quiet  # noqa: E402

JUMP, SPEED = 14.0, 1200.0       # the flick of the fingers in the dismissing clip is itself 950 degrees a second

RECORD = """() => {
  const B = lab.emb.bones, names = Object.keys(B), prev = names.map(n => B[n].quaternion.clone().normalize()), hips = B.hips.position.clone(), Q = prev[0].clone();
  const R = window.__rec = { frames: 0, long: 0, maxJump: 0, jumpBone: '', maxSpeed: 0, hipsMove: 0, legMove: 0, worst: [], t: performance.now(), stop: false, mark: '', markAt: performance.now() };
  const legs = names.filter(n => /^(thigh|shin|foot|toe)/.test(n));
  const step = () => {
    if (R.stop) return;
    const now = performance.now(), dt = (now - R.t) / 1000; R.t = now; R.frames++;
    if (dt > 0.034) R.long++;
    names.forEach((n, i) => {
      Q.copy(B[n].quaternion).normalize(); const a = 2 * Math.acos(Math.min(1, Math.abs(prev[i].dot(Q)))) * 180 / Math.PI;
      if (a > R.maxJump) { R.maxJump = a; R.jumpBone = n + ' @' + R.mark; }
      if (a > 6) R.worst.push(`${n} ${a.toFixed(0)} deg, ${((now - R.markAt) / 1000).toFixed(2)} s into ${R.mark}` + (a > 14 ? ` ${JSON.stringify(lab.emb.layers.parts)}` : ''));
      if (dt > 0 && a / Math.max(dt, 1 / 120) > R.maxSpeed) R.maxSpeed = a / Math.max(dt, 1 / 120);
      if (legs.includes(n)) { R.legMove = Math.max(R.legMove, a); if (a > 0.2 && R.mark === 'mirror') R.worst.push(`LEG ${n} ${a.toFixed(2)} deg, frame ${R.frames}, ${((now - R.markAt) / 1000).toFixed(2)} s into mirror, q ${B[n].quaternion.toArray().map(v => v.toFixed(4))} was ${prev[i].toArray().map(v => v.toFixed(4))}, layers ${JSON.stringify(lab.emb.layers)}`); }
      prev[i].copy(Q);
    });
    R.hipsMove = Math.max(R.hipsMove, hips.distanceTo(B.hips.position)); hips.copy(B.hips.position);
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
}"""
TAKE = """() => { const R = window.__rec; R.stop = true; return { frames: R.frames, long: R.long, maxJump: +R.maxJump.toFixed(1), jumpBone: R.jumpBone,
  maxSpeed: Math.round(R.maxSpeed), hipsMove: +(R.hipsMove * 1000).toFixed(2), legMove: +R.legMove.toFixed(2), motion: lab.emb.motion, worst: R.worst.filter(w => w.includes('{')).slice(0, 6).concat(R.worst.filter(w => !w.includes('{')).slice(0, 4)) }; }"""


def main() -> int:
    from playwright.sync_api import sync_playwright
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=str(ROOT / "ui")))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    results: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(),
                                         args=["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"])
            page = browser.new_page(viewport={"width": 1100, "height": 900})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("console", lambda m: m.type == "error" and errors.append(m.text))
            page.goto(f"http://127.0.0.1:{srv.server_address[1]}/lab.html?form=humanoid&bare=1&state=idle")
            page.wait_for_function("window.lab !== undefined && lab.emb && lab.emb.motion === 'idle'", timeout=30000)
            time.sleep(3)
            mark = lambda m: page.evaluate("m => { window.__rec.mark = m; window.__rec.markAt = performance.now(); }", m)
            detail = lambda r: [results.append(f"     {w}") for w in r["worst"]]

            # ---- 1. states and gestures, as a conversation does them ----
            page.evaluate(RECORD)
            # what the HUD's director does to the body: gestures played once over the idle, one cut short by another, the
            # looping clip changed to the texting clip (tablet out) and back, a gesture in the middle of that
            script = [("play:salute", 1.6), ("play:thoughtful-head-shake", 3.4), ("base:texting-while-standing", 5.0), ("play:dismissing-gesture", 3.8),
                      ("base:idle", 1.5), ("play:defeat", 2.5), ("play:arm-stretching", 3.0), ("base:texting-while-standing", 0.4), ("base:idle", 2.5)]
            for what, wait in script:
                mark(what)
                kind, name = what.split(":")
                page.evaluate("([k, n]) => { if (k === 'play') lab.emb.play(n); else lab.emb.base = n; }", [kind, name])
                time.sleep(wait)
            a = page.evaluate(TAKE)
            ok = a["maxJump"] <= JUMP and a["maxSpeed"] <= SPEED
            results.append(f"{'PASS' if ok else 'FAIL'} gestures, one cut short by another, and the tablet out and away: largest step {a['maxJump']} deg ({a['jumpBone']}), fastest {a['maxSpeed']} deg/s "
                           f"over {a['frames']} frames")
            detail(a)
            results.append(f"{'PASS' if a['long'] <= max(3, a['frames'] // 100) else 'FAIL'} frames on time: {a['long']} of {a['frames']} took longer than 34 ms")

            # ---- 1b. speaking gestures back to back, each cut short by the next as a quick reply does ----
            from orion.gestures import CUES
            vocab = sorted({c for c in CUES.values() if c} - set(page.evaluate("() => lab.emb.clips")))
            page.evaluate("""async names => { for (const n of names) { const r = await fetch(`/assets/clips/library/${n}.json`); if (r.ok) lab.emb.addClip(await r.json()); } }""", vocab)
            info = page.evaluate("names => names.map(n => [n, lab.emb.clipInfo(n)])", sorted({c for c in CUES.values() if c}))
            results.append("INFO gesture clips (seconds / exit time): " + ", ".join(
                f"{n} {i['seconds']:.1f}/{i['exit']:.1f}" for n, i in info if i))
            FEET = """() => { const B = lab.emb.bones, R = window.__feet = { lo: {}, hi: {}, stop: false };
              const step = () => { if (R.stop) return; for (const n of ['foot.L', 'foot.R']) { const e = B[n].matrixWorld.elements, v = [e[12], e[13], e[14]];
                const lo = R.lo[n] ||= v.slice(), hi = R.hi[n] ||= v.slice(); for (let k = 0; k < 3; k++) { lo[k] = Math.min(lo[k], v[k]); hi[k] = Math.max(hi[k], v[k]); } }
                requestAnimationFrame(step); }; requestAnimationFrame(step); }"""
            SPAN = "() => { const R = window.__feet; R.stop = true; return Math.max(...['foot.L', 'foot.R'].map(n => Math.hypot(...R.hi[n].map((h, k) => h - R.lo[n][k])))) * 1000; }"
            time.sleep(1.5)
            page.evaluate(FEET); time.sleep(8.0); idle_feet = page.evaluate(SPAN)
            page.evaluate(RECORD); page.evaluate(FEET)
            talk = [("greeting", 1.4), ("present-to-side", 1.1), ("talking-asking", 0.9), ("pointing", 1.6), ("present-both-hands", 0.7),
                    ("thoughtful-head-nod", 1.0), ("shrugging", 0.8), ("pointing-gesture-2", 1.2), ("talking-asking-one-hand", 0.5),
                    ("talking-asking-one-hand", 2.0), ("thankful", 3.5)]
            for name, wait in talk:
                mark("talk:" + name)
                page.evaluate("n => lab.emb.play(n)", name)
                time.sleep(wait)
            t = page.evaluate(TAKE); talk_feet = page.evaluate(SPAN)
            ok = t["maxJump"] <= JUMP and t["maxSpeed"] <= SPEED
            results.append(f"{'PASS' if ok else 'FAIL'} speaking gestures back to back, each cut short by the next: largest step {t['maxJump']} deg ({t['jumpBone']}), "
                           f"fastest {t['maxSpeed']} deg/s over {t['frames']} frames")
            detail(t)
            results.append(f"{'PASS' if talk_feet <= idle_feet + 5 else 'FAIL'} the feet stay planted under gestures: they moved {talk_feet:.1f} mm "
                           f"(under the idle alone {idle_feet:.1f} mm)")

            # ---- 1c. the tablet: level, at one reading angle, moving only as a held thing does ----
            time.sleep(1.0)
            page.evaluate("() => { lab.emb.tablet = 1; lab.emb.base = 'texting-while-standing'; }")
            page.wait_for_function("lab.emb.tabletShown > 0.98", timeout=15000)
            page.evaluate("""() => { const R = window.__tab = { roll: 0, lo: 99, hi: -99, speed: 0, n: 0, both: 0, through: 0, let: 0, p: null, t: performance.now(), stop: false };
              const B = lab.emb.bones, FING = ['thumb', 'index', 'middle', 'ring', 'pinky'];
              // world -> the tablet's own space (metres): e is its world matrix, column by column
              const into = e => { const s2 = e[0] * e[0] + e[1] * e[1] + e[2] * e[2]; return p => [0, 1, 2].map(k => ((p[0] - e[12]) * e[k * 4] + (p[1] - e[13]) * e[k * 4 + 1] + (p[2] - e[14]) * e[k * 4 + 2]) / Math.sqrt(s2)); };
              const step = () => { if (R.stop) return; const now = performance.now(), dt = (now - R.t) / 1000; R.t = now;
                if (lab.emb.tabletShown > 0.98) { const [roll, pitch] = lab.emb.tabletTilt, p = lab.emb.tabletAt, h = lab.emb.tabletHands, box = lab.emb.tabletBox; R.n++;
                  R.roll = Math.max(R.roll, Math.abs(roll)); R.lo = Math.min(R.lo, pitch); R.hi = Math.max(R.hi, pitch);
                  if (h.L.hold > 0.9 && h.R.hold > 0.9) R.both++; if (h.L.hold < 0.2 || h.R.hold < 0.2) R.let++;
                  if (R.p && dt > 0.004) R.speed = Math.max(R.speed, Math.hypot(p[0] - R.p[0], p[1] - R.p[1], p[2] - R.p[2]) / dt); R.p = p;
                  // a finger passes through the glass when two neighbouring points of it are on opposite faces, inside its outline
                  const to = into(box.matrix), [W, H, D] = box.half; let hit = false;
                  for (const s of ['L', 'R']) for (const f of FING) {
                    const pts = [1, 2, 3].map(k => B[`${f}${k}.${s}`]).filter(Boolean).map(b => { const e = b.matrixWorld.elements; return to([e[12], e[13], e[14]]); });
                    if (pts.length > 1) pts.push(pts.at(-1).map((v, k) => v * 1.8 - pts.at(-2)[k] * 0.8));
                    for (let k = 0; k + 1 < pts.length; k++) { const a = pts[k], b = pts[k + 1];
                      if ((a[2] > D && b[2] < -D) || (a[2] < -D && b[2] > D)) { const t = a[2] / (a[2] - b[2]); if (Math.abs(a[0] + (b[0] - a[0]) * t) < W && Math.abs(a[1] + (b[1] - a[1]) * t) < H) hit = true; } }
                  }
                  if (hit) R.through++;
                } else R.p = null;
                requestAnimationFrame(step); }; requestAnimationFrame(step); }""")
            time.sleep(13.0)                               # past the broad scroll with one hand
            tab = page.evaluate("() => { const R = window.__tab; R.stop = true; return R; }")
            page.evaluate("() => { lab.emb.base = 'idle'; lab.emb.tablet = 0; }")
            n = max(1, tab["n"])
            ok = tab["n"] > 300 and tab["roll"] < 6 and 17 < tab["lo"] and tab["hi"] < 31 and tab["speed"] < 0.25
            results.append(f"{'PASS' if ok else 'FAIL'} the tablet is held near level and steady: leans at most {tab['roll']:.1f} deg to a side, reading angle {tab['lo']:.1f} to {tab['hi']:.1f} deg, "
                           f"fastest {tab['speed'] * 1000:.0f} mm/s over {tab['n']} frames")
            ok = tab["both"] / n > 0.75 and tab["let"] > 0 and tab["through"] / n < 0.06
            results.append(f"{'PASS' if ok else 'FAIL'} his hands hold it: both in {100 * tab['both'] / n:.0f}% of frames, one lets go for the broad scroll ({tab['let']} frames), "
                           f"a finger through the glass in {100 * tab['through'] / n:.1f}% of frames")
            time.sleep(1.5)

            # ---- 1d. a nod, and the eyes ----
            page.evaluate("""() => { const B = lab.emb.bones, R = window.__nod = { rest: null, dip: 0, end: 0, stop: false }, q0 = B.head.quaternion.clone();
              const turn = () => 2 * Math.acos(Math.min(1, Math.abs(q0.dot(B.head.quaternion)))) * 180 / Math.PI;
              lab.emb.nod(1, 1); const t0 = performance.now(); let was = 0, wasT = 0; R.fast = 0; R.at = 0;
              const step = () => { const t = (performance.now() - t0) / 1000, a = turn(); if (t - wasT > 0.004) { R.fast = Math.max(R.fast, Math.abs(a - was) / (t - wasT)); was = a; wasT = t; }
                if (a > R.dip) { R.dip = a; R.at = t; } if (t > 1.9) { R.end = a; R.stop = true; return; } requestAnimationFrame(step); }; requestAnimationFrame(step); }""")
            time.sleep(2.4)
            nod = page.evaluate("() => window.__nod")
            # (the idle turns the head a few degrees in two seconds by itself, so "back" is within 4 degrees)
            ok = 4 < nod["dip"] < 13 and 0.25 < nod["at"] < 0.7 and nod["fast"] < 70 and nod["end"] < 4
            results.append(f"{'PASS' if ok else 'FAIL'} a nod dips the head gently: {nod['dip']:.1f} deg, lowest after {nod['at']:.2f} s, never faster than {nod['fast']:.0f} deg/s, "
                           f"back to {nod['end']:.1f} deg from where it was after 1.9 s")
            page.evaluate("() => lab.emb.look('narrow', 1.0)"); time.sleep(0.7); narrow = page.evaluate("() => lab.emb.eyes")
            page.evaluate("() => lab.emb.look('wide', 1.0)"); time.sleep(0.7); wide = page.evaluate("() => lab.emb.eyes")
            page.evaluate("() => lab.emb.look(1, 3.0)"); time.sleep(0.9); rest = page.evaluate("() => lab.emb.eyes")
            ok = narrow < 0.68 and wide > 1.22 and abs(rest - 1) < 0.06
            results.append(f"{'PASS' if ok else 'FAIL'} the eyes narrow and widen: squinting {narrow:.2f}, wide {wide:.2f}, at rest {rest:.2f} of their opening")

            # ---- 2. mirror: a jittering pose, a lost arm, wrong readings; the clip must stand still underneath ----
            time.sleep(1.0)
            # Arm directions (upper arm and forearm, ORION's left then right). The feed turns each direction from one
            # pose to the next the way an arm does (round an axis, through the front when the two are opposite), then
            # adds what a camera adds: jitter on every point, an arm out of view for a while, a wrong reading now and then.
            poses = {"down": [(0, -1, 0), (0, -1, 0), (0, -1, 0), (0, -1, 0)], "up": [(0.3, 0.95, 0), (0, 1, 0), (-0.3, 0.95, 0), (0, 1, 0)],
                     "wave": [(0.9, 0.3, 0.1), (0.1, 1, 0.2), (0, -1, 0), (0, -1, 0)], "cross": [(-0.5, -0.5, 0.7), (-0.9, 0.3, 0.3), (0.5, -0.5, 0.7), (0.9, 0.3, 0.3)],
                     "glitch": [(-1, 0, 0), (-1, 0, 0), (1, 0, 0), (1, 0, 0)]}
            page.evaluate("""poses => { let t0 = performance.now(), seed = 7; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
              const order = ['down', 'up', 'wave', 'cross', 'down'];
              const unit = v => { const n = Math.hypot(...v) || 1; return v.map(x => x / n); }, cross = (a, b) => [a[1]*b[2]-a[2]*b[1], a[2]*b[0]-a[0]*b[2], a[0]*b[1]-a[1]*b[0]], dot = (a, b) => a[0]*b[0]+a[1]*b[1]+a[2]*b[2];
              const axisOf = (a, b) => { let ax = cross(unit(a), unit(b)); return Math.hypot(...ax) < 0.05 ? null : unit(ax); };
              const turn = (a, b, t, ax) => { a = unit(a); b = unit(b); const ang = Math.acos(Math.max(-1, Math.min(1, dot(a, b))));
                const c = Math.cos(ang * t), s = Math.sin(ang * t), k = cross(ax, a), d = dot(ax, a) * (1 - c); return [0, 1, 2].map(i => a[i] * c + k[i] * s + ax[i] * d); };
              const build = dirs => { const add = (a, b, k) => a.map((v, i) => v + b[i] * k);
                const p = { 'shoulder.L': [0.2, 1.45, 0], 'shoulder.R': [-0.2, 1.45, 0], 'hip.L': [0.12, 0.95, 0], 'hip.R': [-0.12, 0.95, 0], 'ear.L': [0.08, 1.68, 0], 'ear.R': [-0.08, 1.68, 0], nose: [0, 1.655, 0.1] };
                [['L', dirs[0], dirs[1]], ['R', dirs[2], dirs[3]]].forEach(([s, u, f]) => { p['elbow.' + s] = add(p['shoulder.' + s], u, 0.3); p['wrist.' + s] = add(p['elbow.' + s], f, 0.27);
                  for (const n of ['index', 'pinky', 'thumb']) p[n + '.' + s] = add(p['wrist.' + s], f, 0.08); }); return p; };
              window.__feed = setInterval(() => {
                const t = (performance.now() - t0) / 1000, i = Math.min(order.length - 2, Math.floor(t / 1.4)), u = Math.min(1, (t - i * 1.4) / 1.0);
                const a = poses[order[i]], b = poses[order[i + 1]], wrong = rnd() < 0.04;
                // the two bones of an arm turn about the same axis (the upper arm's; the front-to-back line when that has none), as one limb
                const dirs = a.map((d, n) => { const m = n - n % 2, ax = axisOf(a[m], b[m]) || axisOf(d, b[n]) || [0, 0, n < 2 ? 1 : -1]; return turn(d, b[n], u, axisOf(d, b[n]) && dot(axisOf(d, b[n]), ax) > 0.5 ? axisOf(d, b[n]) : ax); });
                const pts = build(wrong ? poses.glitch : dirs), p = { pts: {}, vis: {}, img: {} };
                for (const k in pts) { p.pts[k] = pts[k].map(v => v + (rnd() - 0.5) * 0.03); p.vis[k] = 1; p.img[k] = [p.pts[k][0], p.pts[k][1]]; }
                if (t > 3.2 && t < 4.0) for (const k of ['elbow.R', 'wrist.R', 'index.R', 'pinky.R']) p.vis[k] = 0.1;      // one arm out of view
                lab.emb.mirror = p;
              }, 33); }""", poses)
            time.sleep(1.0)                                # the fade into mirror mode
            page.evaluate(RECORD); mark("mirror")
            time.sleep(6.0)
            m = page.evaluate(TAKE)
            page.evaluate("() => clearInterval(window.__feed)")
            ok = m["motion"] == "mirror" and m["maxJump"] <= JUMP and m["maxSpeed"] <= SPEED
            results.append(f"{'PASS' if ok else 'FAIL'} mirror with jitter, a lost arm and wrong readings: largest step {m['maxJump']} deg ({m['jumpBone']}), "
                           f"fastest {m['maxSpeed']} deg/s over {m['frames']} frames")
            detail(m)
            still = m["hipsMove"] < 0.5 and m["legMove"] < 0.2
            results.append(f"{'PASS' if still else 'FAIL'} the clip stands still under the mirror: hips moved {m['hipsMove']} mm, legs turned {m['legMove']} deg between frames")
            results.append(f"{'PASS' if m['long'] <= max(3, m['frames'] // 100) else 'FAIL'} frames on time while mirroring: {m['long']} of {m['frames']} took longer than 34 ms")
            time.sleep(1.6)
            page.evaluate(RECORD); mark("back")
            time.sleep(1.5)
            b = page.evaluate(TAKE)
            results.append(f"{'PASS' if b['motion'] != 'mirror' and b['maxJump'] <= JUMP else 'FAIL'} back to the clip without a jump: {b['motion']}, largest step {b['maxJump']} deg")

            # ---- 3. the camera path with its filter: how still, and how far behind ----
            # Raw readings as the body model gives them (its own axes and point numbers, 30 a second, every point
            # trembling by up to 8 mm) go through mirror.js's steadying and into the body. First the owner holds still
            # with one arm raised: how much does the figure tremble? Then his forearm swings up through 90 degrees at
            # 300 degrees a second and stops: how many milliseconds behind is the figure's forearm half way, and does
            # it swing past the end?
            time.sleep(1.5)
            r = page.evaluate("""async () => {
              const m = (await import('/js/mirror.js')).forChecks, B = lab.emb.bones, V = B.hips.position.constructor;
              let seed = 11; const rnd = () => (seed = (seed * 16807) % 2147483647) / 2147483647;
              const state = {}, t0 = performance.now(), deg = 180 / Math.PI;
              const angleOf = () => { const a = B['forearm.L'].getWorldPosition(new V()), b = B['hand.L'].getWorldPosition(new V()).sub(a).normalize(); return Math.atan2(b.y, b.x) * deg; };
              const want = t => t < 3 ? 0 : Math.min(90, (t - 3) * 300);                  // the forearm's angle above level, degrees
              let last = performance.now();
              const feed = setInterval(() => {
                const now = performance.now(), t = (now - t0) / 1000, a = want(t) / deg, add = (p, d, k) => p.map((v, i) => v + d[i] * k);
                const P = { 'shoulder.L': [0.2, 1.45, 0], 'shoulder.R': [-0.2, 1.45, 0], 'hip.L': [0.12, 0.95, 0], 'hip.R': [-0.12, 0.95, 0], 'ear.L': [0.08, 1.68, 0], 'ear.R': [-0.08, 1.68, 0], nose: [0, 1.655, 0.1] };
                P['elbow.L'] = add(P['shoulder.L'], [1, 0, 0], 0.3); P['wrist.L'] = add(P['elbow.L'], [Math.cos(a), Math.sin(a), 0.05], 0.27);
                P['elbow.R'] = add(P['shoulder.R'], [0, -1, 0], 0.3); P['wrist.R'] = add(P['elbow.R'], [0, -1, 0], 0.27);
                for (const s of ['L', 'R']) for (const n of ['index', 'pinky', 'thumb']) P[n + '.' + s] = P['wrist.' + s];
                const world = Array.from({ length: 33 }, () => [0, 0, 0, 0]), image = Array.from({ length: 33 }, () => [0.5, 0.5]);
                for (const [name, i] of Object.entries(m.POINTS)) { const q = P[name].map(v => v + (rnd() - 0.5) * 0.016);
                  world[i] = [-q[0], -q[1], -q[2], 1]; image[i] = [0.5 - q[0] * 0.45, 0.5 - (q[1] - 1.5) * 0.6]; }
                lab.emb.mirror = { ...m.toBody({ world, image, aspect: 4 / 3 }, state, Math.max(0.004, (now - last) / 1000)), hands: { L: null, R: null } }; last = now;
              }, 33);
              const still = [], track = []; let prev = null;
              await new Promise(done => { const step = () => { const t = (performance.now() - t0) / 1000, a = angleOf();
                if (t > 1.2 && t < 3) { if (prev !== null) still.push(Math.abs(a - prev)); }
                if (t >= 3) track.push([t - 3, a]);
                prev = a; if (t < 5) requestAnimationFrame(step); else done(); }; requestAnimationFrame(step); });
              clearInterval(feed); lab.emb.mirror = null;
              const half = track.find(x => x[1] >= 45), end = track.filter(x => x[0] > 0.9).map(x => x[1]);
              return { tremble: Math.max(...still), trembleMean: still.reduce((x, y) => x + y, 0) / still.length, frames: still.length,
                behind: half ? (half[0] - 45 / 300) * 1000 : null, past: Math.max(...track.map(x => x[1])) - 90, rest: end.reduce((x, y) => x + y, 0) / end.length }; }""")
            ok = r["tremble"] < 0.5 and r["behind"] is not None and r["behind"] < 120 and r["past"] < 6 and abs(r["rest"] - 90) < 8
            results.append(f"{'PASS' if ok else 'FAIL'} camera path: holding still, the forearm trembles by at most {r['tremble']:.2f} deg a frame (mean {r['trembleMean']:.3f}) "
                           f"on readings that tremble 8 mm; swinging at 300 deg/s it is {r['behind']:.0f} ms behind half way, goes {max(0, r['past']):.1f} deg past the end "
                           f"and rests at {r['rest']:.1f} deg (90 shown)")
            results.extend(f"FAIL page error: {e[:200]}" for e in errors)
            browser.close()
    finally:
        srv.shutdown()
    for r in results:
        print(r)
    bad = [r for r in results if r.startswith("FAIL")]
    print("ALL MOTION CHECKS PASSED" if not bad else f"{len(bad)} MOTION CHECK(S) FAILED")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
