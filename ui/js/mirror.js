// Mirror mode: ORION watches the owner through the PC's camera and copies his upper body, his hands and his fingers.
//
// Everything happens in this browser tab. The camera picture goes to two models that run here (MediaPipe Pose
// Landmarker and Hand Landmarker, ui/vendor/mediapipe, WebAssembly, each on its own thread: ui/js/pose-worker.js); only
// the points they find are used, and only to pose ORION's figure. No picture or point is sent to the ORION service or
// anywhere else, and nothing is recorded.
//
// Speed. The two models work side by side on the same camera picture, so the body is found as often as the camera
// delivers pictures allow and the hands at their own pace; a model that is still busy skips the pictures in between
// instead of queuing them (a queue is delay). Every reading says when its picture was taken, and the delay from
// picture to reading is measured and reported.
//
// Steadiness. Raw points tremble. Each one goes through a "one euro" filter, which smooths a point heavily while it
// is still and hardly at all while it moves, so the figure stands still when the owner does and still keeps up when
// he moves fast. (What the animator then does with the readings is in ui/js/animator.js.)
//
// The points are handed on in ORION's own axes and already mirrored: when the owner raises his right hand, the figure
// facing him raises the hand on the same side of the screen, as a mirror would (that is ORION's left arm).

// MediaPipe's body point numbers. ORION's left side takes the person's right side and the reverse (see above).
const POINTS = {
  nose: 0, 'ear.L': 8, 'ear.R': 7, 'shoulder.L': 12, 'shoulder.R': 11, 'elbow.L': 14, 'elbow.R': 13, 'wrist.L': 16, 'wrist.R': 15,
  'pinky.L': 18, 'pinky.R': 17, 'index.L': 20, 'index.R': 19, 'thumb.L': 22, 'thumb.R': 21, 'hip.L': 24, 'hip.R': 23,
};
const WRIST = { L: 16, R: 15 };
const EDGE = 0.02;                                // a point this close to the picture's edge counts as outside it
const POSE_WIDTH = 480;                           // the body model is handed the picture at this width (it works at 256 itself)
const HAND_WIDTH = 640;                           // hands are small in the picture: they get all of it
const HAND_GAP = 0.3;                             // seconds a hand may be missing before its filter starts afresh
const HAND_HOLD = 0.3;                            // seconds a hand that is not found keeps its last reading (the hand model
//                                                   misses a hand for a picture or two all the time)

// One number through a "one euro" filter. cut = lowest cut-off in Hz (how hard a still point is smoothed), beta = how
// much a speed of one unit a second raises the cut-off (how quickly smoothing lets go of a moving point).
function euro(state, key, value, dt, cut, beta) {
  const s = state[key];
  if (!s) { state[key] = { x: value, dx: 0 }; return value; }
  const alpha = c => 1 / (1 + 1 / (2 * Math.PI * c * dt));
  s.dx += ((value - s.x) / dt - s.dx) * alpha(4);
  s.x += (value - s.x) * alpha(cut + beta * Math.abs(s.dx));
  return s.x;
}

const DELEGATE = (() => { try { return new URLSearchParams(location.search).get('pose') === 'gpu' ? 'GPU' : 'CPU'; } catch { return 'CPU'; } })();

/** A model worker ('pose' or 'hands') and a promise that it is ready (the models are read from this PC's own ORION folder). */
function startWorker(kind) {
  const worker = new Worker(`/js/pose-worker.js?kind=${kind}&delegate=${DELEGATE}`, { type: 'module' });
  const ready = new Promise((resolve, reject) => {
    const first = e => {
      if (e.data?.ready) { worker.removeEventListener('message', first); resolve(e.data); }
      else if (e.data?.fatal) reject(new Error(e.data.error));
    };
    worker.addEventListener('message', first);
    worker.addEventListener('error', e => reject(new Error(`The ${kind} model did not start: ${e.message || 'worker error'}`)));
  });
  return { worker, ready };
}

/**
 * The body model's answer -> pts (3D, metres, ORION's axes), img (in the picture: x toward ORION's left in units of the
 * picture's height, y up, both from its centre), vis (how sure the model is, 0..1), inside (is the point in the
 * picture; outside it the model only guesses). `state` carries the filters from one reading to the next.
 */
function toBody(d, state, dt) {
  const pts = {}, img = {}, vis = {}, inside = {};
  for (const [name, i] of Object.entries(POINTS)) {
    const p = d.world[i], q = d.image?.[i];
    pts[name] = [euro(state, name + 'x', -p[0], dt, 1.2, 16), euro(state, name + 'y', -p[1], dt, 1.2, 16), euro(state, name + 'z', -p[2], dt, 0.8, 10)];
    vis[name] = p[3]; inside[name] = !q || (q[0] > EDGE && q[0] < 1 - EDGE && q[1] > EDGE && q[1] < 1 - EDGE);
    img[name] = q ? [euro(state, name + 'u', -(q[0] - 0.5) * (d.aspect || 4 / 3), dt, 1.5, 10), euro(state, name + 'v', -(q[1] - 0.5), dt, 1.5, 10)] : null;
  }
  return { pts, img, vis, inside };
}

/**
 * Which of ORION's hands each found hand is. A hand belongs to the wrist of the body it sits on, so it is matched to
 * the nearer of the body's two wrists in the picture. Only when the body's wrists are not known does the hand model's
 * own word decide: it names the person's own hand (checked on rendered footage, where the figure's right hand came
 * back as "Right"), and the owner's right hand is ORION's left.
 */
function sides(hands, body) {
  const gap = (h, i) => body?.image && body.world[i][3] > 0.3 ? Math.hypot((h.image[0][0] - body.image[i][0]) * (body.aspect || 4 / 3), h.image[0][1] - body.image[i][1]) : null;
  const found = hands.filter(h => h.world?.length === 21 && h.image?.length === 21).map(h => {
    const l = gap(h, WRIST.L), r = gap(h, WRIST.R);
    const side = l !== null && r !== null ? (l <= r ? 'L' : 'R') : l !== null && l < 0.15 ? 'L' : r !== null && r < 0.15 ? 'R' : h.label === 'Right' ? 'L' : 'R';
    return { h, side, l: l ?? 9, r: r ?? 9 };
  });
  if (found.length === 2 && found[0].side === found[1].side) {       // two hands are never the same hand: the worse fit is the other one
    const s = found[0].side, key = s === 'L' ? 'l' : 'r', other = s === 'L' ? 'R' : 'L';
    found[found[0][key] > found[1][key] ? 0 : 1].side = other;
  }
  const out = { L: null, R: null };
  for (const f of found) out[f.side] = f.h;
  return out;
}

/** A found hand -> its 21 points in ORION's axes (mirrored like the body), steadied. */
function toHand(h, side, state, dt) {
  return h.world.map((p, i) => [euro(state, `${side}${i}x`, -p[0], dt, 1.5, 40), euro(state, `${side}${i}y`, -p[1], dt, 1.5, 40), euro(state, `${side}${i}z`, -p[2], dt, 1.2, 30)]);
}

/**
 * One answer of the hand model into a reading. `state` = { L: {}, R: {}, seen: { L, R } } carries the filters and when
 * each hand was last found; `now` is in seconds. A hand that is missing keeps its last reading for HAND_HOLD seconds.
 */
function takeHands(reading, state, hands, body, now, dt) {
  const by = sides(hands, body);
  for (const s of ['L', 'R']) {
    if (by[s]) {
      if (now - state.seen[s] > HAND_GAP) state[s] = {};                 // back after a gap: do not glide in from where it was
      state.seen[s] = now; reading.hands[s] = toHand(by[s], s, state[s], dt);
    } else if (now - state.seen[s] > HAND_HOLD) reading.hands[s] = null;
  }
  return by;
}

/** One picture through one worker. */
const ask = (worker, frame, time) => new Promise((resolve, reject) => {
  worker.onmessage = e => (e.data.error ? reject(new Error(e.data.error)) : resolve(e.data));
  worker.postMessage({ frame, time }, [frame]);
});

/**
 * Read a still picture (an <img> or canvas) as the camera would: the body, and the hands when `hands` is true. For the
 * checks. Null when nobody is seen. Also gives the time each model took (ms, handMs) and what the hand model called
 * each hand (labels).
 */
export async function poseOfImage(image, { hands = false } = {}) {
  const pose = startWorker('pose'), hand = hands ? startWorker('hands') : null;
  try {
    await pose.ready; if (hand) await hand.ready;
    const body = await ask(pose.worker, await createImageBitmap(image), performance.now());
    if (!body.world) return null;
    const out = { ...toBody(body, {}, 1 / 30), hands: { L: null, R: null }, ms: body.ms };
    if (hand) {
      const res = await ask(hand.worker, await createImageBitmap(image), performance.now()), by = sides(res.hands, body);
      for (const s of ['L', 'R']) if (by[s]) out.hands[s] = toHand(by[s], s, {}, 1 / 30);
      out.handMs = res.ms; out.labels = { L: by.L?.label || null, R: by.R?.label || null }; out.found = res.hands.length;
    }
    return out;
  } finally { pose.worker.terminate(); hand?.worker.terminate(); }
}

/**
 * Start the camera and report the owner as he moves: onPose(reading) whenever either model has something new
 * (reading = { pts, img, vis, inside, hands: { L, R } }), onPose(null) when nobody is in view. `video` is a <video>
 * element to show the camera picture in (optional). onStats({ ms, fps, handMs, handFps, lag, delegate }) reports once a
 * second: the time each model takes per picture, how many pictures a second each handles, and the delay in ms from a
 * picture being taken to its reading arriving here. Returns stop().
 */
export async function startMirror({ onPose, onStats, video = null } = {}) {
  if (!navigator.mediaDevices?.getUserMedia) throw new Error('This window cannot use a camera.');
  const pose = startWorker('pose'), hand = startWorker('hands');
  const stopWorkers = () => { pose.worker.terminate(); hand.worker.terminate(); };
  let stream, info, handsReady = false;
  try {
    info = await pose.ready;
    // the body model is what mirror mode needs; if the hand model fails, the body is still copied, with still fingers
    hand.ready.then(() => { handsReady = true; }, e => console.warn('hand tracking is off:', e.message));
    stream = await navigator.mediaDevices.getUserMedia({ video: { width: { ideal: 640 }, height: { ideal: 480 }, frameRate: { ideal: 60 } }, audio: false });
  } catch (e) {
    stopWorkers();
    throw new Error(e.name === 'NotAllowedError' ? 'The camera was not allowed for ORION.' : e.name === 'NotFoundError' ? 'No camera was found on this PC.'
      : e.name === 'NotReadableError' ? 'The camera is in use by another program.' : e.message || 'The camera did not start.');
  }
  const el = video || document.createElement('video');
  el.muted = true; el.playsInline = true; el.srcObject = stream;
  await el.play();

  let alive = true, lost = 0, statAt = performance.now(), body = null, frameAt = performance.now();
  const reading = { pts: null, img: null, vis: null, inside: null, hands: { L: null, R: null } };
  const bodyState = { f: {}, last: performance.now() }, handState = { L: {}, R: {}, last: performance.now(), seen: { L: -9, R: -9 } };
  const busy = { pose: false, hands: false }, sent = { pose: -1, hands: -1 }, n = { pose: 0, hands: 0 }, sum = { pose: 0, hands: 0, lag: 0 };
  const since = (state, now) => { const dt = Math.min(0.25, Math.max(0.004, (now - state.last) / 1000)); state.last = now; return dt; };
  const tell = () => { if (reading.pts) onPose?.(reading); };

  // One picture at a time per model, and always the newest: a model that is free takes the camera's current picture
  // at once (when it finishes just after a picture arrived it does not wait for the next one, which would halve its
  // pace), and pictures that arrive while it is busy are skipped, never queued (a queue is delay).
  const workers = { pose: pose.worker, hands: hand.worker }, widths = { pose: POSE_WIDTH, hands: HAND_WIDTH };
  async function pump(kind) {
    if (!alive || busy[kind] || (kind === 'hands' && !handsReady) || el.readyState < 2 || !el.videoWidth || el.currentTime === sent[kind]) return;
    sent[kind] = el.currentTime; busy[kind] = true;
    const time = frameAt, width = Math.min(widths[kind], el.videoWidth);
    try {
      const frame = await createImageBitmap(el, { resizeWidth: width, resizeHeight: Math.round(width * el.videoHeight / el.videoWidth), resizeQuality: 'low' });
      if (alive) workers[kind].postMessage({ frame, time }, [frame]); else frame.close();
    } catch { busy[kind] = false; }
  }

  pose.worker.onmessage = e => {
    busy.pose = false;
    if (!alive) return;
    const now = performance.now(), d = e.data;
    if (d.error) console.warn('pose model:', d.error);
    if (d.world) { lost = 0; body = d; Object.assign(reading, toBody(d, bodyState.f, since(bodyState, now))); tell(); }
    else if (++lost === 8) { bodyState.f = {}; body = null; reading.pts = null; reading.hands.L = reading.hands.R = null; onPose?.(null); }       // nobody for about a third of a second
    n.pose++; sum.pose += d.ms || 0; sum.lag += now - (d.time ?? now);
    pump('pose');
  };
  hand.worker.onmessage = e => {
    busy.hands = false;
    if (!alive || !e.data.hands) return;
    const now = performance.now(), d = e.data;
    if (d.error) console.warn('hand model:', d.error);
    takeHands(reading, handState, d.hands, body, now / 1000, since(handState, now));
    n.hands++; sum.hands += d.ms || 0; tell();
    pump('hands');
  };

  const next = cb => (el.requestVideoFrameCallback ? el.requestVideoFrameCallback(cb) : requestAnimationFrame(cb));
  const tick = () => {
    if (!alive) return;
    const now = performance.now();
    frameAt = now;                                  // a new camera picture is on the <video> element from this moment
    pump('pose'); pump('hands');
    if (now - statAt >= 1000) {
      const sec = (now - statAt) / 1000;
      onStats?.({ ms: n.pose ? sum.pose / n.pose : 0, fps: n.pose / sec, handMs: n.hands ? sum.hands / n.hands : 0, handFps: n.hands / sec,
        lag: n.pose ? sum.lag / n.pose : 0, delegate: info?.delegate || 'CPU' });
      n.pose = n.hands = 0; sum.pose = sum.hands = sum.lag = 0; statAt = now;
    }
    next(tick);
  };
  next(tick);
  return () => { alive = false; stopWorkers(); for (const t of stream.getTracks()) t.stop(); el.srcObject = null; onPose?.(null); };
}

/** For the checks (scripts/check_tracking_browser.py, check_motion_browser.py): the models and the steadying, without a camera. */
export const forChecks = { toBody, toHand, takeHands, sides, startWorker, ask, POINTS };
