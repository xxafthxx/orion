// The camera models of mirror mode, each on its own thread (module workers started by mirror.js).
//
// Two of these run side by side: one finds the body (33 points), one the hands (21 points each). They are separate
// threads so that neither waits for the other: the body is found about as often as the camera delivers pictures, and
// the hands as often as their own model manages, instead of both at the pace of their sum. Neither runs on the page's
// own thread, where a pause of tens of milliseconds would land in the middle of ORION's animation.
//
// Which model: the worker's address says so (?kind=pose | hands, &delegate=CPU | GPU).
// In:  { frame: ImageBitmap, time } (the bitmap is handed over, not copied; time = when the picture was taken).
// Out: pose   { kind, world: [[x, y, z, sureness] x 33] | null, image: [[x, y] x 33] | null, aspect, ms, time }
//      hands  { kind, hands: [{ world: [[x, y, z] x 21], image: [[x, y] x 21], label, score }], aspect, ms, time }
//      once   { ready: true, kind, delegate };  on failure { error, fatal? }.
import { FilesetResolver, HandLandmarker, PoseLandmarker } from '/vendor/mediapipe/vision_bundle.mjs';

const BASE = '/vendor/mediapipe', ARGS = new URL(self.location.href).searchParams;
const KIND = ARGS.get('kind') === 'hands' ? 'hands' : 'pose', WANT = ARGS.get('delegate') === 'GPU' ? 'GPU' : 'CPU';
let model = null, delegate = WANT;

async function build(files, how) {
  const baseOptions = { modelAssetPath: `${BASE}/${KIND === 'hands' ? 'hand_landmarker' : 'pose_landmarker_full'}.task`, delegate: how };
  if (KIND === 'hands')
    return HandLandmarker.createFromOptions(files, { baseOptions, runningMode: 'VIDEO', numHands: 2,
      minHandDetectionConfidence: 0.5, minHandPresenceConfidence: 0.5, minTrackingConfidence: 0.5 });
  return PoseLandmarker.createFromOptions(files, { baseOptions, runningMode: 'VIDEO', numPoses: 1,
    minPoseDetectionConfidence: 0.5, minPosePresenceConfidence: 0.5, minTrackingConfidence: 0.5 });
}
const ready = (async () => {
  const files = await FilesetResolver.forVisionTasks(`${BASE}/wasm`, true);      // true: the build for module workers
  try { model = await build(files, WANT); }
  catch (e) { if (WANT === 'CPU') throw e; delegate = 'CPU'; model = await build(files, 'CPU'); }      // no graphics card for it: the processor
})();
ready.then(() => postMessage({ ready: true, kind: KIND, delegate }),
  e => postMessage({ error: `The ${KIND} model did not load: ${e?.message || e}`, fatal: true }));

let last = 0;
self.onmessage = async e => {
  const { frame, time } = e.data;
  try {
    await ready;
    const t0 = performance.now(), stamp = Math.max(time, last + 1);      // the model wants times that only go up
    last = stamp;
    const aspect = frame.width / frame.height, res = model.detectForVideo(frame, stamp), ms = () => performance.now() - t0;
    if (KIND === 'hands') {
      const hands = (res.worldLandmarks || []).map((w, i) => ({ world: w.map(p => [p.x, p.y, p.z]), image: (res.landmarks?.[i] || []).map(p => [p.x, p.y]),
        label: (res.handedness || res.handednesses)?.[i]?.[0]?.categoryName || '', score: (res.handedness || res.handednesses)?.[i]?.[0]?.score ?? 0 }));
      postMessage({ kind: KIND, hands, aspect, ms: ms(), time });
    } else {
      const w = res.worldLandmarks?.[0], im = res.landmarks?.[0];
      // world: metres about the hips (a 3D estimate); image: where each point is in the picture, 0..1 across and down
      postMessage({ kind: KIND, world: w ? w.map(p => [p.x, p.y, p.z, p.visibility ?? 1]) : null, image: w && im ? im.map(p => [p.x, p.y]) : null, aspect, ms: ms(), time });
    }
  } catch (err) {
    postMessage({ kind: KIND, error: String(err?.message || err), world: null, hands: [], ms: 0, time });
  } finally { frame?.close?.(); }
};
