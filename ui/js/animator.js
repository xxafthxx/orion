// How ORION's body moves: its idle clip, and the owner seen through the camera (mirror mode).
//
// The clips are mixed the way game engines mix them (a layered blend tree with crossfades):
//   base layer     one clip loops (the idle; the texting clip while ORION works). A new base clip CROSSFADES in over
//                  BASE_FADE seconds while the old one keeps playing underneath, so both are in motion as one gives way.
//   gesture layer  clips played once over the base (a salute, a gesture timed to a word). A gesture fades in over
//                  GESTURE_IN, and fades out over GESTURE_OUT ending where the clip has really finished moving (its
//                  "exit time", found from the clip itself: Mixamo clips stand still for a while at the end), so the
//                  base's own motion is back before the clip runs out. A gesture cut short by another keeps playing
//                  while it fades (GESTURE_CUT): two gestures overlap for a moment instead of one jumping to the next.
//                  Gestures are UPPER BODY ONLY (a bone mask): hips and legs stay on the base clip, as in a game where
//                  the character waves while its legs keep their stance. Every Mixamo clip stands in its own stance,
//                  and taking the legs from each in turn is what made the feet and hips shuffle between clips. The
//                  first spine bone is blended in the body's space, not against the hips, so the chest leans and turns
//                  as the gesture has it whatever the hips are doing (a bow still bows). Only a clip marked
//                  "full" in its file takes the legs too.
//   nod            the head's nod, ADDED over whatever the layers above give (an additive layer, as engines build
//                  them: a clip's difference from its own first frame). The movement is a recorded one: the spine,
//                  neck and head of Mixamo's "Hard Head Nod", scaled down. A real nod goes down in about 0.4 s and
//                  takes up to a second to come back, with the neck and head a little out of step; the hand-written
//                  dip this replaces (26 Nov 2026) went down in 0.19 s and back in 0.3, and looked like a peck.
// The camera: every part of the body (legs, trunk, head, each arm, each hand's fingers) has one SOURCE, the clips or the
// camera. When a part's source changes the difference between where the part IS and where the new source wants it is
// measured once and let go smoothly (inertialization), so taking a part over or giving it back never makes it jump.
//
// The camera (ui/js/mirror.js) gives points: the body's joints in 3D and in the picture, and 21 points for each
// hand. From every reading the rotation of each bone it can speak for is worked out here (readCamera):
//   trunk    its turn from which shoulder is nearer, its tilt from the line of the shoulders;
//   head     turn, nod and tilt from where the nose sits against the ears;
//   arms     upper arm and forearm lie along shoulder-elbow and elbow-wrist (their direction across the picture
//            taken from the picture, only their lean toward or away from the camera from the 3D estimate); the
//            upper arm's twist is whatever puts
//            the elbow's crease on the side the forearm bends to, as in a real arm; the collarbone rises with a
//            raised arm;
//   hands    the whole orientation of the palm from the hand's own points, three quarters of its turn given to the
//            forearm (as the two bones of a real forearm do), the rest to the wrist;
//   fingers  each bone along its own segment of the finger.
// Readings arrive 20 to 30 times a second and the screen is drawn 60 or more, so each bone follows its newest
// reading through a critically damped spring: it moves without the small steps in speed that make copied motion
// look mechanical, and it cannot overshoot. While the camera has the owner in view the clip underneath stands still.
import * as THREE from 'three';

const LOOP_LEAD = 0.35;                    // seconds at a clip's end that lead back into its first frame
const BASE_FADE = 0.8;                     // seconds for one looping clip to crossfade into another (hands coming down from the tablet)
const GESTURE_IN = 0.35, GESTURE_OUT = 0.55;  // seconds for a gesture to fade in over the base, and out of it at its exit time
const GESTURE_CUT = 0.5;                   // seconds for a gesture to take over from one cut short (the two poses can be far
//                                            apart, an arm up against an arm down), and for one cut short to fade out
export const NOD_CLIP = 'hard-head-nod';   // the recorded nod (ui/assets/clips/library): the head goes 32 degrees down in it
const NOD_SHARE = 0.3, NOD_GAP = 0.62;     // how much of that a full nod of ORION's takes (10 degrees), and seconds between two nods
const NOD_BONES = ['spine', 'spine1', 'chest', 'neck', 'head'];
const SETTLED = 0.07;                      // radians (4 degrees): a clip is done moving once no upper-body bone is further than
//                                            this from its last frame; its exit time is then, plus a little
const TAKE = 0.45, GIVE_BACK = 0.7;        // seconds for a part to settle after the camera takes it / gives it back
const SPRING = 0.04, SPRING_HAND = 0.09;   // seconds: half-life of the spring between a reading and the bone (hands and fingers: the
//                                            hand model trembles more than the body model, and a hand reads fine a little later)
const HAND_IN = 0.25, HAND_OUT = 0.4;      // seconds for a hand's own reading to take hold of the wrist, and to let go of it
const HAND_TURN = 7;                       // radians a second (400 degrees): the fastest a hand's reading may turn the wrist or the forearm.
//                                            A hand really flipped over takes a third of a second; anything faster is the hand model
//                                            changing its mind, and is followed at this pace instead of thrown
const STALE = 0.5;                         // no reading for this long: the camera has lost the owner
const SEEN = 0.1, LOST = 0.45;             // a part must be in clear view this long to be taken over, out of it this long to be let go
const WRIST = { bend: 1.5, side: 1.0, twist: 0.9 };       // a real wrist is being copied: only the impossible is refused
const WRIST_SHARE = 0.65;                  // how much of the bend the two models report at the wrist is shown. The forearm comes from the
//                                            body model and the hand from the hand model, each a little wrong, and their difference shows
//                                            up as a bent wrist: measured, 30 to 40 degrees of bend on a figure whose wrists were straight
const HEAD_NOSE = -0.17;                   // looking straight, the nose sits this far below the ears' line (in ear distances)
const COLLAR = 0.4;                        // radians the collarbone rises for an arm straight up
const SKIP = 0.9;                           // radians (52 degrees): a reading that asks a bone for a bigger jump than this since the last
//                                            reading is passed over once (no limb moves 1,500 degrees a second); if the next one agrees, it is taken
const CREASE_TURN = 5;                     // radians a second: the fastest the elbow's crease (the upper arm's twist) follows the camera

const PARTS = [['legs', /^(hips|thigh|shin|foot|toe)/], ['trunk', /^(spine|chest)/], ['head', /^(neck|head)/],
  ['arm.L', /^(clavicle|upperarm|forearm|hand)\.L$/], ['arm.R', /^(clavicle|upperarm|forearm|hand)\.R$/],
  ['fingers.L', /^(thumb|index|middle|ring|pinky)\d\.L$/], ['fingers.R', /^(thumb|index|middle|ring|pinky)\d\.R$/]];
// MediaPipe's hand points: wrist 0, then four per finger from the knuckle out
const FINGERS = { thumb: 1, index: 5, middle: 9, ring: 13, pinky: 17 };

const clamp = THREE.MathUtils.clamp, smoothstep = THREE.MathUtils.smoothstep;
const X = new THREE.Vector3(1, 0, 0), Y = new THREE.Vector3(0, 1, 0), Z = new THREE.Vector3(0, 0, 1), ID = new THREE.Quaternion();
const _q = new THREE.Quaternion(), _qa = new THREE.Quaternion(), _qb = new THREE.Quaternion(), _m4 = new THREE.Matrix4();
const _v = new THREE.Vector3(), _ax = new THREE.Vector3(), _j0 = new THREE.Vector3(), _j1 = new THREE.Vector3();
const V3 = a => new THREE.Vector3(a[0], a[1], a[2]);
/** A rotation from axis-angle pairs, applied right to left (the last pair turns first). */
const rot = (...r) => { const q = new THREE.Quaternion(); for (let i = 0; i < r.length; i += 2) q.multiply(_q.setFromAxisAngle(r[i], r[i + 1])); return q; };
const basis = (x, y, z) => new THREE.Quaternion().setFromRotationMatrix(_m4.makeBasis(x, y, z));
/** v with its part along `axis` taken out, unit length; `fallback` (treated the same way) when nothing is left. */
const across = (v, axis, fallback) => {
  const o = v.clone().addScaledVector(axis, -v.dot(axis));
  if (o.lengthSq() > 1e-6) return o.normalize();
  const f = fallback.clone().addScaledVector(axis, -fallback.dot(axis));
  return f.lengthSq() > 1e-6 ? f.normalize() : new THREE.Vector3(axis.y, axis.z, axis.x).cross(axis).normalize();
};
const capped = (q, max) => { const a = 2 * Math.acos(clamp(Math.abs(q.w), 0, 1)); return a > max ? new THREE.Quaternion().slerp(q, max / a) : q; };
const ease = x => { x = clamp(x, 0, 1); return x * x * x * (x * (6 * x - 15) + 10); };

/**
 * q moved toward `goal` by a critically damped spring of the given half-life; w is q's turning speed (a vector along
 * the axis it turns about, radians a second), carried from frame to frame.
 */
function spring(q, w, goal, halflife, dt) {
  const y = 2 * Math.LN2 / halflife;
  _q.copy(goal).invert().premultiply(q);                              // what is left to turn: q against the goal
  if (_q.w < 0) _q.set(-_q.x, -_q.y, -_q.z, -_q.w);
  const s = Math.hypot(_q.x, _q.y, _q.z), a = 2 * Math.atan2(s, _q.w), k = s > 1e-9 ? a / s : 2;
  _j0.set(_q.x * k, _q.y * k, _q.z * k); _j1.copy(w).addScaledVector(_j0, y);
  const e = Math.exp(-y * dt);
  _v.copy(_j0).addScaledVector(_j1, dt).multiplyScalar(e);
  const ang = _v.length();
  if (ang > 1e-9) q.setFromAxisAngle(_ax.copy(_v).multiplyScalar(1 / ang), ang).multiply(goal); else q.copy(goal);
  w.addScaledVector(_j1, -y * dt).multiplyScalar(e);
}

/**
 * The animator of one body. `data` is the humanoid asset (bones in parent-first order, each resting unturned in the
 * T-pose; frames = how each arm and finger bone rests against the textbook stance: X along the bone, Z to the front,
 * the right side mirrored), B maps bone names to the THREE.Bone objects it writes.
 */
export function createAnimator(data, B) {
  const names = data.bones.map(b => b.name), N = names.length, bone = names.map(n => B[n]);
  const parent = data.bones.map(b => b.parent), slot = Object.fromEntries(names.map((n, i) => [n, i]));
  const hipsRest = bone[slot.hips].position.clone();
  const FR = {};
  for (const [name, f] of Object.entries(data.frames || {})) {
    const q = basis(V3(f.x), V3(f.y), V3(f.z));
    FR[name] = { L: q, R: new THREE.Quaternion(q.x, -q.y, -q.z, q.w) };       // the right arm is the mirror image
  }
  const frame = names.map(full => { const [n, s] = full.split('.'); return FR[n] ? FR[n][s] : ID; }), frameInv = frame.map(q => q.clone().invert());
  const part = names.map(n => PARTS.findIndex(([, re]) => re.test(n)));       // every bone belongs to one part
  const handy = names.map(n => /^(hand|thumb|index|middle|ring|pinky)/.test(n));
  if (part.includes(-1)) throw new Error(`animator: no body part for bone ${names[part.indexOf(-1)]}`);
  const newPose = () => ({ q: names.map(() => new THREE.Quaternion()), hips: new THREE.Vector3() });
  const quats = () => names.map(() => new THREE.Quaternion());
  /** The turn of every bone against the world, from a pose's turns against each parent. */
  const worldOf = (q, out) => { for (let i = 0; i < N; i++) { if (parent[i] < 0) out[i].copy(q[i]); else out[i].copy(out[parent[i]]).multiply(q[i]); } return out; };

  // ---- the clips ----
  // Baked clips, each sampled on its own; how they are layered and faded is in "the frame" below.
  const clips = {};
  let played = 0;
  // the layers: base states crossfading (oldest first, the last is the one asked for), gestures over them (oldest first)
  const bases = [], gestures = [];
  const UPPER = names.map((n, i) => (PARTS[part[i]][0] === 'legs' ? 0 : 1));     // the gesture mask
  const SPINE = slot.spine;                    // the first upper-body bone: blended in the body's space (see the top)
  function sampleClip(c, t, loop, out) {
    const span = c.frames - 1, ft = Math.min(span, Math.max(0, t * c.fps)), f0 = Math.min(span - 1, Math.floor(ft)), u = ft - f0, A = c.quat[f0], Bq = c.quat[f0 + 1];
    // looping, the last stretch before the loop's end leads back into its first frame (Mixamo's last frame is not
    // quite its first; and a clip may loop over its middle only, see loop())
    const first = Math.round(c.from * c.fps), Z0 = c.quat[first], back = loop ? smoothstep(t, c.to - c.lead, c.to) : 0;
    for (const q of out.q) q.identity();
    for (let i = 0; i < c.slot.length; i++) if (c.slot[i] >= 0) {
      _qa.set(A[i * 4], A[i * 4 + 1], A[i * 4 + 2], A[i * 4 + 3]); _qb.set(Bq[i * 4], Bq[i * 4 + 1], Bq[i * 4 + 2], Bq[i * 4 + 3]);
      const q = out.q[c.slot[i]].copy(_qa).slerp(_qb, u);
      if (back) q.slerp(_qb.set(Z0[i * 4], Z0[i * 4 + 1], Z0[i * 4 + 2], Z0[i * 4 + 3]), back);
      q.normalize();                                 // the baked numbers are rounded to four places
    }
    const h0 = c.hips[f0], h1 = c.hips[f0 + 1], z = c.hips[first];
    out.hips.set(h0[0] + (h1[0] - h0[0]) * u, h0[1] + (h1[1] - h0[1]) * u, h0[2] + (h1[2] - h0[2]) * u);
    if (back) out.hips.lerp(_v.set(z[0], z[1], z[2]), back);
  }

  // ---- the camera ----
  // A reading is { pts, img, vis, inside, hands: { L, R } } (mirror.js). pts are 3D points in ORION's own axes
  // (x toward ORION's left, y up, z toward the viewer), already mirrored: the owner's right side is ORION's left, as in
  // a mirror. Only directions are taken from them. img is where each point is in the picture, vis how sure the model
  // is, inside whether the point is in the picture. hands.L / hands.R are the 21 points of each hand in the same axes,
  // or null while that hand is not seen.
  const ARM = Object.fromEntries(['L', 'R'].map(s => [s, { sx: s === 'L' ? 1 : -1, cl: slot[`clavicle.${s}`], up: slot[`upperarm.${s}`], fo: slot[`forearm.${s}`], ha: slot[`hand.${s}`] }]));
  for (const s of ['L', 'R']) { const a = ARM[s]; a.ok = a.up !== undefined && a.fo !== undefined && a.ha !== undefined; }
  let cap = null, capAge = 9, capNew = false, capDt = 1 / 30;
  const camT = quats(), camQ = quats(), camW = names.map(() => new THREE.Vector3());      // newest reading, the bone following it, its turning speed
  const clear = {}, since = {}, has = {};            // per part: in clear view now, for how long, and taken over
  const crease = { L: null, R: null }, creaseU = { L: new THREE.Vector3(), R: new THREE.Vector3() }, roll = { L: null, R: null };
  const handW = { L: 0, R: 0 }, wrist = { L: new THREE.Quaternion(), R: new THREE.Quaternion() }, over = { L: 0, R: 0 }, turned = { L: false, R: false };
  const T = quats(), TW = quats(), W = quats(), _r = new THREE.Quaternion(), passed = names.map(() => false);
  for (const [p] of PARTS) { clear[p] = false; since[p] = 0; has[p] = false; }
  /** v turned toward `to` by `share` of the angle between them, about the axis square to both (`spare` if they are opposite). */
  function turnToward(v, to, share, spare) {
    const a = Math.acos(clamp(v.dot(to), -1, 1));
    if (a < 1e-4) return v;
    _ax.crossVectors(v, to); if (_ax.lengthSq() < 1e-8) _ax.copy(spare);
    return v.applyAxisAngle(_ax.normalize(), a * share).normalize();
  }
  const setLocal = (i, worldParent, world) => { T[i].copy(worldParent).invert().multiply(world); };
  /**
   * Where a limb points, from joint a to joint b. Across the picture it is taken from the picture itself, which the
   * camera model places well; only how far it leans toward or away from the camera comes from the model's 3D
   * estimate, and that share is squared, because the estimate overstates it unless the limb really points at the
   * camera. (Against rendered footage with the true pose known, this brought the upper arm from 20 degrees off to 8
   * and the forearm from 13 to 7.) Null when the two joints coincide.
   */
  function limb(P, I, a, b) {
    const w = V3(P[b]).sub(V3(P[a])), len = w.length();
    if (len < 1e-4) return null;
    if (!I[a] || !I[b]) return w.multiplyScalar(1 / len);
    const ix = I[b][0] - I[a][0], iy = I[b][1] - I[a][1], n = Math.hypot(ix, iy);
    let z = w.z / len; z = clamp(Math.sign(z) * z * z, -0.999, 0.999);
    if (n < 1e-5) return new THREE.Vector3(0, 0, Math.sign(z) || 1);
    const k = Math.sqrt(1 - z * z) / n;
    return new THREE.Vector3(ix * k, iy * k, z);
  }
  // A wrist is not a ball joint: against its forearm a hand bends at most WRIST.bend forward or back and WRIST.side to
  // either side, and turns about the forearm's own line by no more than WRIST.twist.
  const _j = new THREE.Quaternion(), _tw = new THREE.Quaternion(), _sw = new THREE.Quaternion();
  function limitWrist(q, a) {
    _j.copy(frameInv[a.fo]).multiply(q).multiply(frame[a.ha]);        // the hand as the forearm sees it: X along the arm, Z to the front
    if (_j.w < 0) _j.set(-_j.x, -_j.y, -_j.z, -_j.w);
    const tn = Math.hypot(_j.x, _j.w) || 1;
    _tw.set(_j.x / tn, 0, 0, _j.w / tn); _sw.copy(_j).multiply(_q.copy(_tw).invert());
    const twist = clamp(2 * Math.atan2(_tw.x, _tw.w), -WRIST.twist, WRIST.twist);
    const half = Math.acos(clamp(_sw.w, -1, 1)), sn = Math.sin(half) || 1, ang = 2 * half;
    const vy = clamp(_sw.y / sn * ang * WRIST_SHARE, -WRIST.side, WRIST.side), vz = clamp(_sw.z / sn * ang * WRIST_SHARE, -WRIST.bend, WRIST.bend), len = Math.hypot(vy, vz);
    _sw.setFromAxisAngle(len > 1e-6 ? _ax.set(0, vy / len, vz / len) : _ax.set(0, 0, 1), len);
    _j.copy(_sw).multiply(_tw.setFromAxisAngle(_ax.set(1, 0, 0), twist));
    q.copy(frame[a.fo]).multiply(_j).multiply(frameInv[a.ha]);
  }

  /** One reading -> the rotation the camera wants of every bone it can speak for (camT), and which parts those are. */
  function readCamera(basePose) {
    const P = cap.pts, V = cap.vis, I = cap.img || {}, IN = cap.inside || {}, p = n => V3(P[n]);
    const sure = (n, least) => !!P[n] && V[n] > least && IN[n] !== false;
    for (let i = 0; i < N; i++) T[i].copy(basePose.q[i]);
    worldOf(T, TW);
    const now = {};
    now.trunk = sure('shoulder.L', 0.5) && sure('shoulder.R', 0.5) && !!I['shoulder.L'] && !!I['shoulder.R'];
    if (now.trunk) {
      const sl = I['shoulder.L'], sr = I['shoulder.R'], SL = P['shoulder.L'], SR = P['shoulder.R'];
      const tilt = clamp(Math.atan2(sl[1] - sr[1], sl[0] - sr[0]), -0.5, 0.5);
      const turn = clamp(Math.atan2(-(SL[2] - SR[2]), SL[0] - SR[0]) * 0.8, -0.45, 0.45);
      // No lean forward or back is read: measured against rendered footage with the true pose known (scripts/
      // check_tracking_browser.py), shoulders against hips said 10 degrees of lean for a figure standing straight.
      const trunk = rot(Y, turn, Z, tilt * 0.75), H = TW[slot.hips], w1 = H.clone().slerp(trunk, 1 / 3), w2 = H.clone().slerp(trunk, 2 / 3);
      setLocal(slot.spine, H, w1); setLocal(slot.spine1, w1, w2); setLocal(slot.chest, w2, trunk);
      worldOf(T, TW);
    }
    // head, from the ears and the nose in the picture: the tilt of the ears' line; how far the nose sits to one side
    // of the ears' middle (a turn) and above or below their line (a nod), both against the distance between the ears.
    // An ear turned away from the camera is still placed well by the model, so the ears need little sureness.
    const el = I['ear.L'], er = I['ear.R'], no = I.nose;
    now.head = !!(el && er && no) && sure('nose', 0.5) && V['ear.L'] > 0.1 && V['ear.R'] > 0.1;
    if (now.head) {
      const ex = el[0] - er[0], ey = el[1] - er[1], d = Math.hypot(ex, ey) || 1, ux = ex / d, uy = ey / d, nx = no[0] - (el[0] + er[0]) / 2, ny = no[1] - (el[1] + er[1]) / 2;
      const yaw = clamp(Math.atan((nx * ux + ny * uy) / d * 1.6), -1.0, 1.0), nod = clamp(-Math.atan(((-nx * uy + ny * ux) / d - HEAD_NOSE) * 1.6), -0.7, 0.7), tip = clamp(Math.atan2(ey, ex), -0.6, 0.6);
      const C = TW[slot.chest], face = C.clone().multiply(capped(C.clone().invert().multiply(rot(Y, yaw, X, nod, Z, tip)), 1.0)), mid = C.clone().slerp(face, 0.4);
      setLocal(slot.neck, C, mid); setLocal(slot.head, mid, face);
    }
    for (const s of ['L', 'R']) {
      const a = ARM[s], sx = a.sx, arm = `arm.${s}`, fingers = `fingers.${s}`, hand = cap.hands ? cap.hands[s] : null;
      // an arm is the camera's while its shoulder and wrist are in the picture (the elbow may be below its edge, as it
      // is for someone at a desk who raises a hand), or while its hand is being tracked
      now[arm] = a.ok && sure(`shoulder.${s}`, 0.5) && !!P[`elbow.${s}`] && (sure(`wrist.${s}`, 0.5) || (!!hand && V[`wrist.${s}`] > 0.2));
      now[fingers] = now[arm] && !!hand;
      if (!now[arm]) { roll[s] = null; handW[s] = 0; continue; }
      const u = limb(P, I, `shoulder.${s}`, `elbow.${s}`), f = limb(P, I, `elbow.${s}`, `wrist.${s}`);
      if (!u || !f) { now[arm] = now[fingers] = false; roll[s] = null; continue; }
      // the collarbone rises with a raised arm and comes a little forward with a reaching one
      const chest = TW[slot.chest];
      let shoulder = chest;
      if (a.cl !== undefined) {
        T[a.cl].copy(rot(Z, sx * COLLAR * smoothstep(u.y, -0.1, 0.95), Y, -sx * 0.14 * clamp(u.z, 0, 1)));
        shoulder = chest.clone().multiply(T[a.cl]);
      }
      // The side the forearm leaves the upper arm on gives the arm its twist (the elbow's crease faces it). It is
      // carried along as the upper arm turns, and follows the camera only as far as the elbow is really bent: on a
      // nearly straight arm that side is whatever the trembling says.
      if (!crease[s] || !has[arm]) crease[s] = across(Z.clone().applyQuaternion(_q.copy(W[a.up]).multiply(frame[a.up])), u, Z);
      else crease[s].applyQuaternion(_r.setFromUnitVectors(creaseU[s], u)).normalize();
      creaseU[s].copy(u);
      const bend = f.clone().addScaledVector(u, -f.dot(u)), bent = bend.length();
      if (bent > 0.15) {
        // ... and never faster than CREASE_TURN: an arm swung overhead passes through nearly straight, where the side
        // it bends to swings round in a moment, and the whole upper arm used to twist with it
        bend.multiplyScalar(1 / bent);
        const away = Math.acos(clamp(crease[s].dot(bend), -1, 1));
        if (away > 1e-4) turnToward(crease[s], bend, Math.min(smoothstep(bent, 0.15, 0.45) * (1 - Math.exp(-capDt * 14)), CREASE_TURN * capDt / away), u);
      }
      const zu = across(crease[s], u, Z), xu = u.clone().multiplyScalar(sx);
      const Du = basis(xu, zu.clone().cross(xu), zu).multiply(frameInv[a.up]);
      setLocal(a.up, shoulder, Du);
      // the crease carried round the elbow; the hand's own turn about the forearm (palm up, palm down) is then given
      // mostly to the forearm and the rest to the wrist
      const carried = zu.clone().multiplyScalar(f.dot(u)).addScaledVector(u, -f.dot(zu));
      const zf = across(carried, f, zu);
      // A hand's own reading takes hold of the wrist over HAND_IN seconds and lets go over HAND_OUT, holding its
      // last orientation meanwhile: the hand model finds and loses a hand from one picture to the next, and a
      // wrist that snapped between "as the hand model says" and "in line with the forearm" each time was the
      // jerkiness of the earlier mirror mode.
      handW[s] = clamp(handW[s] + (hand ? capDt / HAND_IN : -capDt / HAND_OUT), 0, 1);
      const hw = ease(handW[s]);
      let g = null, t = null;
      if (hand) {
        g = V3(hand[9]).sub(V3(hand[0])); t = V3(hand[5]).sub(V3(hand[17]));
        if (g.lengthSq() < 1e-8 || t.lengthSq() < 1e-8) g = t = null;
        else { g.normalize(); t = across(t, g, zf); }
      }
      if (g) {
        // Which way up. Shown a hand edge-on (arms out, palms down), the hand model often reads it upside down: against
        // rendered footage with the true pose known, in one reading out of seven, for whole seconds at a time. The body
        // model also marks the knuckles of the first and little finger, roughly but the right way round (it agreed
        // with the hand model in 95 of 100 right readings and disagreed in 75 of 100 upside-down ones). So when the two
        // disagree steadily the hand is turned over; the count has to cross well past half way before it changes its
        // mind, so one stray reading turns nothing.
        const pi = P[`index.${s}`], pp = P[`pinky.${s}`];
        if (pi && pp && V[`index.${s}`] > 0.5 && V[`pinky.${s}`] > 0.5) {
          const agree = t.dot(_v.set(pi[0] - pp[0], pi[1] - pp[1], pi[2] - pp[2]).normalize());
          over[s] = clamp(over[s] + (agree < -0.2 ? 1 : agree > 0.2 ? -1 : 0) * capDt / 0.2, 0, 1);
          if (over[s] > 0.75) turned[s] = true; else if (over[s] < 0.25) turned[s] = false;
        }
        if (turned[s]) t.negate();
      }
      if (g) {
        const tp = t.clone().addScaledVector(f, -t.dot(f));
        if (tp.lengthSq() > 0.04) {
          tp.normalize();
          // The hand's turn about the forearm, from the crease's side: 0 with the thumb on that side (a handshake),
          // a quarter turn one way palm down, the other way palm up. An angle has other names a full turn away (170
          // degrees is also -190); the one nearer the last reading is taken, so a hand turning steadily through the
          // far side does not send the forearm round the other way.
          let turn = Math.atan2(_v.copy(zf).cross(tp).dot(f), zf.dot(tp));
          if (roll[s] !== null) { turn += 2 * Math.PI * Math.round((roll[s] - turn) / (2 * Math.PI)); if (Math.abs(turn) > Math.PI + 0.2) turn -= 2 * Math.PI * Math.sign(turn); }
          roll[s] = roll[s] === null ? turn : roll[s] + clamp(turn - roll[s], -HAND_TURN * capDt, HAND_TURN * capDt);
        }
      }
      if (roll[s] !== null && hw > 0) zf.applyAxisAngle(f, clamp(roll[s], -2.6, 2.6) * 0.75 * hw); else if (hw <= 0) roll[s] = null;
      const xf = f.clone().multiplyScalar(sx), Df = basis(xf, zf.clone().cross(xf), zf).multiply(frameInv[a.fo]);
      setLocal(a.fo, Du, Df);
      // the hand: fingers along g, thumb side along t, the back of the hand square to both; with no hand in view it
      // lies in line with its forearm
      const xh = g ? g.clone().multiplyScalar(sx) : xf, zh = g ? t : zf, back = zh.clone().cross(xh);
      const inLine = Df.clone().invert().multiply(basis(xf, zf.clone().cross(xf), zf).multiply(frameInv[a.ha]));
      if (g) {
        setLocal(a.ha, Df, basis(xh, back, zh).multiply(frameInv[a.ha])); limitWrist(T[a.ha], a);
        const far = 2 * Math.acos(clamp(Math.abs(wrist[s].dot(T[a.ha])), 0, 1));
        if (handW[s] <= capDt / HAND_IN + 1e-6 || far < 1e-4) wrist[s].copy(T[a.ha]); else wrist[s].slerp(T[a.ha], Math.min(1, HAND_TURN * capDt / far));
      }
      T[a.ha].copy(inLine).slerp(wrist[s], hw);                     // without a reading: the last one, fading to in line
      const Dw = Df.clone().multiply(T[a.ha]);                        // where the hand really ends up, limits kept
      if (!now[fingers] || !g) { now[fingers] = false; continue; }
      // fingers: each bone lies along its own segment of the finger; the two outer segments are kept in the plane the
      // finger curls in (a finger has one hinge direction), so trembling cannot bend a finger sideways
      for (const [name, at] of Object.entries(FINGERS)) {
        let prev = Dw, hinge = null;
        for (let k = 0; k < 3; k++) {
          const i = slot[`${name}${k + 1}.${s}`]; if (i === undefined) break;
          const d = V3(hand[at + k + 1]).sub(V3(hand[at + k]));
          if (d.lengthSq() < 1e-10) break;
          d.normalize();
          let D;
          if (name === 'thumb') { const x = d.clone().multiplyScalar(sx), y = across(back, d, zh); D = basis(x, y, x.clone().cross(y)); }
          else {
            if (!hinge) hinge = across(t, d, zh); else d.copy(across(d, hinge, d));
            const x = d.clone().multiplyScalar(sx), z = across(hinge, d, zh); D = basis(x, z.clone().cross(x), z);
          }
          D.multiply(frameInv[i]); setLocal(i, prev, D); prev = D;
        }
      }
    }
    // A part is taken over after SEEN seconds in clear view and let go after LOST seconds out of it, so a limb at
    // the picture's edge does not flicker between the camera and the clip. While it is out of view but not yet let
    // go, it holds its last reading.
    for (const [name] of PARTS) {
      const c = !!now[name];
      since[name] = c === clear[name] ? since[name] + capDt : 0; clear[name] = c;
      if (c !== has[name] && since[name] >= (c ? SEEN : LOST)) has[name] = c;
      if (c) for (let i = 0; i < N; i++) if (PARTS[part[i]][0] === name) {
        if (camT[i].dot(T[i]) < 0) T[i].set(-T[i].x, -T[i].y, -T[i].z, -T[i].w);
        const jump = has[name] ? 2 * Math.acos(clamp(camT[i].dot(T[i]), 0, 1)) : 0;
        if (jump > SKIP && !passed[i]) passed[i] = true; else { camT[i].copy(T[i]); passed[i] = false; }
      }
    }
  }

  // ---- the frame ----
  const target = newPose(), shown = newPose(), off = quats(), hipsOff = new THREE.Vector3();
  const src = PARTS.map(() => ''), blendT = PARTS.map(() => 9), blendLen = PARTS.map(() => TAKE), following = PARTS.map(() => false);
  const LEGS = PARTS.findIndex(([n]) => n === 'legs');
  let started = false;
  const _h = new THREE.Quaternion();

  /** Mix layer pose `p` into `out` by weight w (0..1). Upper-body gestures leave hips and legs alone. */
  function mixIn(out, p, w, full) {
    if (w <= 0) return;
    if (!full && SPINE !== undefined) {
      // the spine kept as the gesture turns it in the body's space: against the base's hips instead of the gesture's own
      _h.copy(out.q[slot.hips]).invert().multiply(p.q[slot.hips]).multiply(p.q[SPINE]);
      p.q[SPINE].copy(_h);
    }
    for (let i = 0; i < N; i++) {
      const k = full ? w : w * UPPER[i];
      if (k <= 0) continue;
      if (out.q[i].dot(p.q[i]) < 0) p.q[i].set(-p.q[i].x, -p.q[i].y, -p.q[i].z, -p.q[i].w);
      out.q[i].slerp(p.q[i], k);
    }
    if (full) out.hips.lerp(p.hips, w);
  }

  /** The clips' pose this frame: the base states crossfading, then each gesture over them by its weight. */
  function mixClips(step) {
    for (const b of bases) {
      b.t += step; b.age += step;
      const c = b.clip; if (b.t >= c.to) b.t = c.from + (b.t - c.to) % (c.to - c.from);
    }
    // a base state that has fully faded in hides every one before it
    for (let k = bases.length - 1; k > 0; k--) if (bases[k].age >= BASE_FADE) { bases.splice(0, k); break; }
    if (!bases.length) { for (const q of target.q) q.identity(); target.hips.set(0, 0, 0); }
    else {
      sampleClip(bases[0].clip, bases[0].t, true, target);
      for (let k = 1; k < bases.length; k++) { const b = bases[k]; sampleClip(b.clip, b.t, true, b.pose); mixIn(target, b.pose, ease(b.age / BASE_FADE), true); }
    }
    for (const g of gestures) {
      g.t += step;
      if (g.fade !== null) g.fade += step;
      else if (g.t >= g.clip.exit - GESTURE_OUT) { g.fade = 0; g.from = g.w; g.over = GESTURE_OUT; }   // its own end: the exit time
      // weights follow a smoothstep: gentler at its middle than the smootherstep used for settling, which matters
      // when a gesture takes over from another with the arms far from where they were
      g.w = g.fade !== null ? g.from * (1 - smoothstep(g.fade, 0, g.over)) : smoothstep(g.t, 0, g.in);
    }
    for (let k = gestures.length - 1; k >= 0; k--) if (gestures[k].fade !== null && gestures[k].fade >= gestures[k].over) gestures.splice(k, 1);
    for (const g of gestures) { sampleClip(g.clip, Math.min(g.t, g.clip.seconds), false, g.pose); mixIn(target, g.pose, g.w, g.clip.full); }
  }
  // the nods under way: each plays the recorded nod's difference from its first frame, by its own share (w). A second
  // nod starts NOD_GAP after the first, while the first is still on its slow way back: together, a double nod.
  const nods = [], nodPose = newPose(), nodRest = newPose(), _nod = new THREE.Quaternion(), nodSlots = NOD_BONES.map(n => slot[n]).filter(i => i !== undefined);
  let nodClip = null;
  function addNod(dt) {
    const c = clips[NOD_CLIP];
    if (!c || !nods.length) { nods.length = 0; return; }
    if (nodClip !== c) { nodClip = c; sampleClip(c, 0, false, nodRest); for (const i of nodSlots) nodRest.q[i].invert(); }
    for (let k = nods.length - 1; k >= 0; k--) { nods[k].t += dt; if (nods[k].t >= c.seconds) nods.splice(k, 1); }
    for (const n of nods) {
      if (n.t < 0) continue;
      sampleClip(c, n.t, false, nodPose);
      for (const i of nodSlots) {
        _nod.copy(nodRest.q[i]).multiply(nodPose.q[i]);               // how far the recorded nod has turned this bone
        if (_nod.w < 0) _nod.set(-_nod.x, -_nod.y, -_nod.z, -_nod.w);
        target.q[i].multiply(_q.copy(ID).slerp(_nod, n.w));
      }
    }
  }
  /** The gestures still under way start fading out (over `over` seconds). */
  const fadeGestures = (over = GESTURE_CUT) => { for (const g of gestures) if (g.fade === null) { g.fade = 0; g.from = g.w; g.over = over; } };
  const active = () => { for (let k = gestures.length - 1; k >= 0; k--) if (gestures[k].fade === null) return gestures[k]; return null; };

  function update(dt) {
    capAge += dt;
    const live = !!cap && capAge < STALE;
    if (!live && cap) { cap = null; for (const [p] of PARTS) { clear[p] = has[p] = false; since[p] = 0; } crease.L = crease.R = null; roll.L = roll.R = null; handW.L = handW.R = 0; }
    // 1. the clips; they stand still while the camera has the owner in view (a gesture under way fades out, still
    //    counted in real time, so it is gone by the time the camera lets go)
    if (live) { fadeGestures(); for (const g of gestures) g.fade += dt; }
    mixClips(live ? 0 : dt);
    addNod(dt);                                                        // (a head the camera moves is overwritten below)
    // 2. the camera: a new reading sets new rotations; every frame the bones follow them through their springs
    if (live) {
      if (capNew) { capNew = false; worldOf(shown.q, W); readCamera(target); }
      for (let i = 0; i < N; i++) {
        const p = part[i];
        if (!has[PARTS[p][0]]) continue;
        if (!following[p]) { camQ[i].copy(camT[i]); camW[i].set(0, 0, 0); }       // a part just taken over starts at its reading, at rest
        else spring(camQ[i], camW[i], camT[i], handy[i] ? SPRING_HAND : SPRING, dt);
        target.q[i].copy(camQ[i]);
      }
    }
    PARTS.forEach(([name], p) => { following[p] = live && has[name]; });
    // 3. a part handed between the camera and the clips lets go of where it was (the clips blend among themselves)
    PARTS.forEach(([name], p) => {
      const key = following[p] ? 'camera' : 'clips';
      if (key === src[p]) return;
      if (started) {
        for (let i = 0; i < N; i++) if (part[i] === p) { off[i].copy(target.q[i]).invert().multiply(shown.q[i]); if (off[i].w < 0) off[i].set(-off[i].x, -off[i].y, -off[i].z, -off[i].w); }
        if (p === LEGS) hipsOff.copy(shown.hips).sub(target.hips);
        blendT[p] = 0; blendLen[p] = key === 'camera' ? TAKE : GIVE_BACK;
      }
      src[p] = key;
    });
    started = true;
    for (let p = 0; p < PARTS.length; p++) blendT[p] += dt;
    for (let i = 0; i < N; i++) {
      const p = part[i], left = 1 - ease(blendT[p] / blendLen[p]), q = shown.q[i].copy(target.q[i]);
      if (left > 0) q.multiply(_q.copy(ID).slerp(off[i], left));
      bone[i].quaternion.copy(q);
    }
    shown.hips.copy(target.hips).addScaledVector(hipsOff, 1 - ease(blendT[LEGS] / blendLen[LEGS]));
    bone[slot.hips].position.copy(hipsRest).add(shown.hips);
  }

  /**
   * A clip's exit time: the last moment an upper-body bone is still more than SETTLED from where the clip ends, plus
   * 0.25 s, never past its end. (Measured, the speaking gestures stop moving 0.1 to 0.7 s before their end.)
   */
  function measure(c) {
    const last = c.frames - 1, L = c.quat[last];
    const ang = (A, Bq, j) => 2 * Math.acos(Math.min(1, Math.abs(A[j * 4] * Bq[j * 4] + A[j * 4 + 1] * Bq[j * 4 + 1] + A[j * 4 + 2] * Bq[j * 4 + 2] + A[j * 4 + 3] * Bq[j * 4 + 3])));
    let moving = 0;
    for (let f = 0; f <= last; f++) for (let j = 0; j < c.slot.length; j++) if (c.slot[j] >= 0 && UPPER[c.slot[j]] && ang(c.quat[f], L, j) > SETTLED) moving = f;
    c.exit = Math.min(c.seconds, moving / c.fps + 0.25);
    c.full = !!c.full;
  }

  return {
    update,
    /** Register a baked clip ({ name, fps, frames, bones, quat, hips }). */
    addClip(c) {
      if (!c || c.frames < 2) return;
      const seconds = (c.frames - 1) / c.fps;
      measure(clips[c.name] = { ...c, slot: c.bones.map(n => slot[n] ?? -1), seconds, from: 0, to: seconds, lead: LOOP_LEAD });
    },
    /** How a clip is mixed: { seconds, exit, full } (see measure). */
    clipInfo(name) { const c = clips[name]; return c ? { seconds: c.seconds, exit: c.exit, full: c.full } : null; },
    /**
     * When the clip loops, repeat only its stretch from..to (seconds), easing back over `lead` seconds. For a clip that
     * starts and ends with something done once: the texting clip raises the hands, types, and lowers them, and while
     * ORION goes on working only the typing should repeat.
     */
    loop(name, from, to, lead = LOOP_LEAD) { const c = clips[name]; if (c) { c.from = clamp(from, 0, c.seconds - 0.2); c.to = clamp(to, c.from + 0.2, c.seconds); c.lead = Math.min(lead, (c.to - c.from) / 2); } },
    get clips() { return Object.keys(clips); },
    /**
     * The clip that loops (by name), crossfading in from the one before over BASE_FADE (the first one is there at
     * once); null or an unknown name leaves the body in its T-pose. It starts from its beginning.
     */
    set base(name) {
      const c = clips[name] || null, top = bases.at(-1);
      if (c === (top ? top.clip : null)) return;
      if (!c) { bases.length = 0; return; }
      bases.push({ clip: c, t: 0, age: bases.length ? 0 : BASE_FADE, pose: newPose() });
    },
    get base() { const top = bases.at(-1); return top ? top.clip.name : null; },
    /** Seconds into the looping clip. */
    get baseTime() { const top = bases.at(-1); return top ? top.t : 0; },
    /**
     * Play a clip through once over the looping one: it fades in, and the gesture before it (if any) fades out while
     * still moving. False when there is no such clip or the camera moves the body.
     */
    play(name) {
      const c = clips[name];
      if (!c || (cap && capAge < STALE)) return false;
      const cut = !!active();
      fadeGestures();
      gestures.push({ clip: c, t: 0, w: 0, in: cut ? GESTURE_CUT : GESTURE_IN, fade: null, from: 0, over: GESTURE_CUT, id: ++played, pose: newPose() });
      if (gestures.length > 4) gestures.shift();
      return true;
    },
    /** Nod the head `times` times, `depth` 0..1 of a full nod, over whatever else the body is doing. */
    nod(times = 1, depth = 1) {
      if (!clips[NOD_CLIP] || nods.length > 2) return false;         // (one already under way is not started over)
      for (let k = 0; k < clamp(Math.round(times), 1, 3); k++) nods.push({ t: -k * NOD_GAP, w: clamp(depth, 0, 1.5) * NOD_SHARE * 0.8 ** k });
      return true;
    },
    get nodding() { return nods.length > 0; },
    /** Let the gesture under way fade out; the looping clip takes over again. */
    stop() { fadeGestures(); },
    /** The gesture under way (its name; one fading out no longer counts), or null. */
    get playing() { const g = active(); return g ? g.clip.name : null; },
    /** The owner as the camera sees him now (mirror.js), or null when the camera is off or he is out of view. */
    set camera(reading) {
      if (!reading) { capAge = 9; return; }
      capDt = clamp(cap ? capAge : 1 / 30, 1 / 120, 0.2); cap = reading; capAge = 0; capNew = true;
    },
    get mirroring() { return cap && capAge < STALE ? 1 : 0; },
    /** What moves the body now: 'mirror', the clip's name, or 'rest' when it stands in its T-pose. */
    get motion() { const g = active(), top = bases.at(-1); return cap && capAge < STALE && PARTS.some(([n]) => has[n]) ? 'mirror' : g ? g.clip.name : top ? top.clip.name : 'rest'; },
    /** For the checks: every part's source and how far its last change has settled. */
    get layers() {
      return { base: bases.map(b => `${b.clip.name} ${Math.min(1, b.age / BASE_FADE).toFixed(2)}`),
        gestures: gestures.map(g => `${g.clip.name} ${g.w.toFixed(2)}${g.fade !== null ? ' out' : ''}`), camera: !!cap && capAge < STALE,
        parts: Object.fromEntries(PARTS.map(([n], p) => [n, { source: src[p], settled: +Math.min(1, blendT[p] / blendLen[p]).toFixed(2) }])) };
    },
  };
}
