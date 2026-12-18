// ORION's mascot Aria: a white standard poodle in a continental show clip, built from the same plexus
// constellations as the core (glowing points, nearest-neighbour lines, faint triangles, additive light, bloom).
// She wanders over a floor plane in front of and behind the core, stands, sits and lies down on her own, looks up
// and wags while ORION listens or speaks, and now and then chases the mouse pointer when it hovers over her.
// Double-click her and she hops.
//
// Proportions follow a stacked show poodle (photo reference in scripts/poodle-motion-references.md): a big mane
// over the chest and shoulders, a clipped loin with hip rosettes, a high tail pom-pom, long upright forelegs under
// the shoulders, hind legs stretched back with vertical hocks, and bracelet pom-poms on all four feet.
//
// Ground-space paw contacts and two-link IK drive three gaits taken from a dog-gait reference (see
// scripts/poodle-motion-references.md), blended by speed: a four-beat lateral walk (left hind, left fore, right
// hind, right fore; two or three paws down), a diagonal trot, and a rotary gallop for chases with two flight
// phases, a flexing back and a stretched head. Standing, turning on the spot and changing pose, paws step only when
// needed: a pivot about the hind feet is a few deliberate steps with the outside foreleg crossing over, the spine
// curls into a C, she tucks her hind paws under before sitting and walks her forepaws out to lie down (sphinx).
import * as THREE from 'three';

const WHITE = new THREE.Color('#f4fbff');
const HOPE = new THREE.Color('#ffd58a');
const S = 0.78;                    // world size of the dog (local units: about 1 = height to the topknot)
const WALK = 0.46;                 // walking speed, world units per second (about 0.55 body heights/s)
const TROT = 0.92;                 // trotting speed for longer trips (about 1.1 body heights/s)
const RUN = 1.6;                   // galloping speed (chases)
// Footfall phase of each leg [front-left, front-right, hind-left, hind-right], duty factor (share of the cycle a
// paw is on the floor), stride per cycle (local units) and swing height [fore, hind]. The hind-left paw always
// lands at phase 0, so the body's rhythm stays tied to it while gaits blend. The trot's front-right phase is
// written as 1 (the same as 0) and the gallop's continue from the trot's, so blending moves each foot the short way.
const GAITS = [
  // (A forefoot's clearance comes mostly from the wrist folding the paw up behind it, so its wrist rises little.)
  { off: [0.25, 0.75, 0, 0.5], duty: 0.64, stride: 0.52, lift: [0.035, 0.05] },     // walk: LH, LF, RH, RF
  { off: [0.5, 1, 0, 0.5], duty: 0.45, stride: 0.64, lift: [0.05, 0.06] },       // trot: diagonal pairs
  { off: [0.58, 1.42, 0, 0.12], duty: 0.26, stride: 0.86, lift: [0.09, 0.075] },    // gallop: LH, RH, RF, LF
];
const TAU = Math.PI * 2;
// Stacked show stance (owner's photos): forelegs straight down under the chest, hind legs stretched well back, the
// paws behind the rump with the hocks vertical.
const FRONT_X = 0.25, HIND_X = -0.49, FOOT_Z = 0.075, PAW_Y = 0.03;   // stacked stance paw positions (local)
const PIVOT_X = -0.49;             // turning on the spot swings the forequarters round a point between the hind feet
// Trotting, the feet land closer under the body than in the stretched show stance, so a full stride stays in reach.
const GAIT_FRONT_X = 0.26, GAIT_HIND_X = -0.42;   // walking; the trot's hind stride sits 0.06 further forward
// Forelegs. A dog's chest hangs between its forelegs in a sling of muscle, and what shows of the leg is a straight
// forearm from the elbow (tucked against the bottom of the chest) to the wrist, then a short pastern. So the elbow is
// placed, not solved: it sits at its spot under the chest, follows the foot a little fore and aft, and slides along
// the forearm's line to keep the forearm's length (up into the chest as the foot lifts, a little down as the leg
// reaches). The forearm never kinks; the upper arm is fur hidden in the mane, stretched from the shoulder to the elbow.
const ELBOW = new THREE.Vector2(0.245, 0.4), SHOULDER = new THREE.Vector2(0.33, 0.58), ELBOW_FOLLOW = 0.35;
const SIT_FRONT_X = 0.19;          // seated, the forepaws stand under the elbows
const BOW_FRONT_X = 0.56;          // in a play bow they reach out in front (blended 85% from the stance spot)
const WAIST = new THREE.Vector2(-0.04, 0.6);                        // the back flexes here when she gallops
const HIP = new THREE.Vector2(-0.25, 0.5);                          // sit/lie/bow pivot: the hind hip joint
const MID = new THREE.Vector2(-0.04, 0.5);                          // sway and hop pivot: middle of the back
const Z_NEAR = 1.15, Z_FAR = -1.2; // how far she wanders toward the viewer and back behind the core
const FOLD = Math.PI / 2 * 0.92;   // seated and lying, the rear hocks lie almost flat on the floor
const CHASE_CHANCE = 0.35;         // odds that a pointer hovering over her starts a chase

const smooth = t => { t = Math.min(1, Math.max(0, t)); return t * t * (3 - 2 * t); };
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const lerp = (a, b, t) => a + (b - a) * t;
const wrap = a => a - TAU * Math.round(a / TAU);

/** Damped spring toward a target; sub-stepped so it behaves the same at any frame rate. */
function spring(st, target, freq, zeta, dt) {
  const w = TAU * freq, n = Math.max(1, Math.ceil(dt / 0.008)), h = dt / n;
  for (let i = 0; i < n; i++) {
    st.v += (w * w * (target - st.x) - 2 * zeta * w * st.v) * h;
    st.x += st.v * h;
  }
  return st.x;
}
const sp = (x = 0) => ({ x, v: 0 });

export function createPoodle(scene, { makeConstellation, spriteMat }) {
  const root = new THREE.Group(), body = new THREE.Group();
  body.name = 'body';
  root.add(body); root.scale.setScalar(S); scene.add(root);
  const parts = [];                // every constellation, for per-frame uniforms
  const sprites = [];

  /** One fluffy part: a plexus ball stretched to an ellipsoid. */
  function puff(parent, [x, y, z], [rx, ry, rz], count, opts = {}) {
    const c = makeConstellation({ count, radius: 1, k: 3, triangles: opts.tri ?? Math.round(count / 5),
      size: opts.size ?? [0.022, 0.045], lineOpacity: opts.lines ?? 0.45 });
    c.group.scale.set(rx, ry, rz); c.group.position.set(x, y, z);
    c.U.uAudio.value = 0.12; c.fluff = opts.fluff ?? 0.12;
    // Fur may shimmer, but the silhouette follows the skeleton, not the core's pulsing shader.
    if (c.U.uDeform) c.U.uDeform.value = 0.12;
    parent.add(c.group); parts.push(c);
    return c.group;
  }
  function pivot(parent, x, y, z) { const g = new THREE.Group(); g.position.set(x, y, z); parent.add(g); return g; }
  function dot(parent, [x, y, z], size, accent) {
    const s = new THREE.Sprite(spriteMat(WHITE.clone(), 0.8)); s.scale.setScalar(size); s.position.set(x, y, z);
    s.userData.accent = accent; s.userData.size = size; parent.add(s); sprites.push(s); return s;
  }

  // ---- anatomy (faces +x, ground at y = 0) ----
  // The spine bends at a waist joint: the forequarters (mane, neck, forelegs) and the hindquarters (loin, rump,
  // tail, hind legs) each hang from it, so the back can arch and stretch at a gallop and curl into a C in a turn.
  const fore = pivot(body, WAIST.x, WAIST.y, 0), rear = pivot(body, WAIST.x, WAIST.y, 0);
  fore.name = 'fore'; rear.name = 'rear';
  const back = (parent, x, y, z) => pivot(parent, x - WAIST.x, y - WAIST.y, z);   // body coordinates, under the waist
  // The mane sweeps back from the chest over the ribs; the forelegs come down at its front, under the neck.
  puff(back(fore, 0.09, 0.57, 0), [0, 0, 0], [0.27, 0.2, 0.19], 260, { fluff: 0.15 });   // mane over chest and ribs
  puff(back(fore, 0.21, 0.7, 0), [0, 0, 0], [0.15, 0.14, 0.15], 110, { fluff: 0.15 });   // mane over the shoulders
  puff(back(fore, 0.3, 0.55, 0), [0, 0, 0], [0.08, 0.11, 0.13], 60, { fluff: 0.15 });    // forechest, ahead of the legs
  puff(back(rear, -0.16, 0.54, 0), [0, 0, 0], [0.18, 0.09, 0.09], 80, { fluff: 0.04 });        // clipped loin
  puff(back(rear, -0.29, 0.53, 0), [0, 0, 0], [0.085, 0.095, 0.085], 55, { fluff: 0.04 });     // clipped rump
  for (const side of [-1, 1]) {
    puff(back(rear, -0.21, 0.56, side * 0.085), [0, 0, 0], [0.075, 0.075, 0.05], 50, { fluff: 0.16 });  // rosettes
  }

  const neck = back(fore, 0.22, 0.68, 0);
  neck.name = 'neck';
  puff(neck, [0.05, 0.1, 0], [0.085, 0.13, 0.085], 70, { fluff: 0.1 });
  const head = pivot(neck, 0.08, 0.2, 0);
  head.name = 'head';
  puff(head, [0, 0, 0], [0.085, 0.075, 0.075], 70);                                // skull
  const topknot = pivot(head, -0.02, 0.085, 0);
  puff(topknot, [0, 0, 0], [0.12, 0.1, 0.11], 120, { fluff: 0.18 });              // topknot
  puff(head, [0.12, -0.025, 0], [0.085, 0.035, 0.036], 40, { fluff: 0.03 });      // long, fine muzzle
  const ears = [-1, 1].map(side => {
    const e = pivot(head, -0.02, 0.0, side * 0.075);
    puff(e, [0, -0.11, 0], [0.05, 0.12, 0.04], 55, { fluff: 0.16 });
    return { e, side, swing: sp(0.1), spread: sp(0.12) };
  });
  const eyes = [dot(head, [0.065, 0.02, 0.045], 0.045, false), dot(head, [0.065, 0.02, -0.045], 0.045, false)];
  dot(head, [0.205, -0.02, 0], 0.055, true);                                       // nose

  const tail = back(rear, -0.34, 0.58, 0);
  puff(tail, [-0.01, 0.1, 0], [0.022, 0.1, 0.022], 22, { fluff: 0.02, tri: 0 });
  puff(tail, [-0.02, 0.22, 0], [0.085, 0.085, 0.085], 70, { fluff: 0.18 });        // tail pom-pom

  // Legs in GAITS order. `pair` names the diagonal partners: [front-left + hind-right], [front-right + hind-left].
  const legs = [[true, 1], [true, -1], [false, 1], [false, -1]].map(([front, side], index) => {
    // Forelegs: a straight forearm hanging from the elbow, a short pastern that folds, the bracelet round the wrist.
    // Hind legs: muscular clipped thigh, a shin sloping back, and a separate upright hock carrying the bracelet. Each
    // segment overlaps the next and every joint has its own round of fur, so a leg reads as one tapering limb.
    const a = front ? 0 : 0.2, b = front ? 0.305 : 0.24, heel = front ? 0.065 : 0.145;
    // A foreleg's top pivot is its elbow; a hind leg's is the hip joint.
    const hip = front ? back(fore, ELBOW.x, ELBOW.y, side * 0.07) : back(rear, HIP.x, HIP.y, side * 0.07);
    hip.name = `${front ? 'front' : 'hind'}-${side > 0 ? 'left' : 'right'}`;
    const segment = (parent, len, r0, r1, count) => {          // a tapered run of fur from the joint downward
      puff(parent, [0, -len * 0.3, 0], [r0, len * 0.38 + 0.02, r0], Math.round(count * 0.55), { fluff: 0.04, tri: 0 });
      puff(parent, [0, -len * 0.72, 0], [r1, len * 0.34 + 0.02, r1], Math.round(count * 0.45), { fluff: 0.04, tri: 0 });
    };
    let arm = null, armFur = null;
    if (front) {
      arm = back(fore, SHOULDER.x, SHOULDER.y, side * 0.065);
      puff(arm, [0, -0.01, 0], [0.065, 0.08, 0.065], 34, { fluff: 0.08 });         // shoulder, inside the mane
      armFur = puff(arm, [0, -0.05, 0], [0.05, 0.07, 0.05], 30, { fluff: 0.04, tri: 0 });   // upper arm, stretched
    } else {
      puff(hip, [-0.01, -0.03, 0], [0.085, 0.1, 0.075], 45, { fluff: 0.04 });     // haunch
      segment(hip, a, 0.075, 0.058, 60);                                           // clipped thigh, tapering
    }
    const knee = pivot(hip, 0, -a, 0);
    knee.name = front ? 'elbow' : 'stifle';
    puff(knee, [0, 0, 0], front ? [0.05, 0.05, 0.05] : [0.055, 0.055, 0.055], 22, { fluff: 0.04, tri: 0 });
    segment(knee, b, front ? 0.042 : 0.047, front ? 0.037 : 0.038, front ? 46 : 36);   // forearm / shin
    const hock = pivot(knee, 0, -b, 0);
    hock.name = front ? 'wrist' : 'hock';
    if (!front) {
      puff(hock, [0, 0, 0], [0.04, 0.04, 0.04], 16, { fluff: 0.04, tri: 0 });     // point of the hock
      puff(hock, [0, -heel / 2, 0], [0.034, heel / 2 + 0.02, 0.034], 20, { fluff: 0.04, tri: 0 });
    }
    // Bracelet pom-poms. In front the big one rides on the lower forearm round the wrist and a smaller one on the
    // pastern, so a folding wrist flips only the foot back; behind, one round the hock.
    if (front) {
      puff(knee, [0, -b + 0.035, 0], [0.072, 0.085, 0.072], 60, { fluff: 0.16 });
      puff(hock, [0, -heel * 0.55, 0], [0.058, 0.05, 0.058], 30, { fluff: 0.14 });
    } else puff(hock, [0, -heel * 0.4, 0], [0.068, 0.095, 0.068], 65, { fluff: 0.16 });
    const ankle = pivot(hock, 0, -heel, 0);
    ankle.name = 'paw';
    puff(ankle, [0.025, 0, 0], [0.05, 0.026, 0.042], 22, { fluff: 0.03, tri: 0 });
    return { hip, knee, hock, ankle, a, b, heel, index, off: GAITS[0].off[index], front, side,
      homeX: front ? FRONT_X : HIND_X, over: false, severe: false,
      pair: side * (front ? 1 : -1), flex0: 0, home: hip.position.clone(), arm, armFur,
      planted: null, lift: null, landing: null, swingT: -1, swingDuration: 0,
      landedAt: 0, stoodAt: 0, rest: new THREE.Vector3(), aimYaw: 0, need: false, crossing: false, liftScale: 1 };
  });

  // Solve in body space, so a planted paw survives body pitch, roll and root turns.
  const down = new THREE.Vector3(0, -1, 0), zAxis = new THREE.Vector3(0, 0, 1), yAxis = new THREE.Vector3(0, 1, 0);
  const target = new THREE.Vector3(), direction = new THREE.Vector3(), bend = new THREE.Vector3();
  const upper = new THREE.Vector3(), lower = new THREE.Vector3(), inverse = new THREE.Quaternion();
  const reachV = new THREE.Vector3(), heelV = new THREE.Vector3();
  const foldQ = new THREE.Quaternion();
  const xb = new THREE.Vector3(), yb = new THREE.Vector3(), zb = new THREE.Vector3(), basis = new THREE.Matrix4();
  const aimed = new THREE.Quaternion(), swing = new THREE.Quaternion(), boneDir = new THREE.Vector3();
  /** Point a bone (its -y axis) along `dir`. The bone turns by the smallest rotation from where it pointed last
   *  tick, so it never spins about its own length (round fur would hide that, but the joints below would whip);
   *  it eases slowly toward the side axis lying in the leg's plane, so no twist builds up over time. */
  function aimBone(q, dir) {
    yb.copy(dir).negate(); zb.set(0, 0, 1).addScaledVector(yb, -yb.z).normalize(); xb.crossVectors(yb, zb);
    aimed.setFromRotationMatrix(basis.makeBasis(xb, yb, zb));
    if (!q.userData) { q.userData = true; q.copy(aimed); return; }
    boneDir.copy(down).applyQuaternion(q);
    q.premultiply(swing.setFromUnitVectors(boneDir, dir)).slerp(aimed, 0.03);
  }
  /** Where the shin must end so the hock (upright, or folded flat by `fold`) puts the paw on `foot`. */
  function heelTarget(l, foot, fold, out) {
    heelV.set(-Math.sin(fold), Math.cos(fold), 0).multiplyScalar(l.heel * S).applyQuaternion(root.quaternion);
    return out.copy(foot).add(heelV);
  }
  const elbowV = new THREE.Vector3(), awayV = new THREE.Vector3(), armV = new THREE.Vector3();
  const stretchV = new THREE.Vector3();
  const backDir = new THREE.Vector3(-1, 0, 0), foreQ = new THREE.Quaternion();   // 'back along the floor', fore space
  let follow = ELBOW_FOLLOW;        // eased to 0 in the poses, where the elbow stays put under the chest
  /** Where a foreleg's elbow goes for its wrist at `w` (forequarter space): its home under the chest, a little
   *  toward the foot, then along the forearm's line at a forearm's length from the wrist. Returns how far the
   *  forearm would have had to stretch (positive: the elbow is pulled down out of the chest). */
  function elbowFor(l, w, out) {
    out.copy(l.home); out.x += clamp((w.x - l.home.x) * follow, -0.07, 0.07);
    awayV.subVectors(out, w);
    const len = awayV.length();
    // A wrist nearer than a forearm's length (a raised or tucked foot) first lets the elbow ride a little up into
    // the chest; past that the leg folds: the elbow goes back (along the floor, whatever the body's pitch) and the
    // forearm swings forward and up, rather than the elbow riding up into the shoulder.
    const fold = l.b - len - 0.04;
    if (fold > 0) { out.addScaledVector(backDir, fold * 1.2); awayV.subVectors(out, w); }
    out.copy(w).addScaledVector(awayV, l.b / Math.max(awayV.length(), 1e-6));
    return len - l.b;
  }
  function placeLeg(l, foot, fold, tilt = 0) {
    heelTarget(l, foot, fold, target);
    l.hip.parent.worldToLocal(target);
    if (l.front) {
      elbowFor(l, target, elbowV);
      l.hip.position.copy(elbowV);
      aimBone(l.hip.quaternion, direction.subVectors(target, elbowV).normalize());
      l.knee.quaternion.identity();
      // The upper arm: fur from the shoulder to wherever the elbow is.
      armV.subVectors(elbowV, l.arm.position);
      const len = armV.length();
      aimBone(l.arm.quaternion, armV.divideScalar(Math.max(len, 1e-6)));
      l.armFur.position.set(0, -len / 2, 0); l.armFur.scale.set(0.05, len / 2 + 0.03, 0.05);
    } else {
      target.sub(l.hip.position);
      // Soft IK: near full stretch the knee angle changes almost infinitely fast with reach, so a paw drifting just
      // out of range (e.g. while turning on the spot) and back snapped the knee. Ease the last few hundredths in.
      const reach = target.length(), SOFT = 0.045, firm = l.a + l.b - 0.0005 - SOFT;
      const distance = Math.max(Math.abs(l.a - l.b) + 0.001,
        reach <= firm ? reach : firm + SOFT * (1 - Math.exp(-(reach - firm) / SOFT)));
      direction.copy(target).normalize();
      // Stifles bend forward and keep their natural bend through the sit.
      bend.set(1, 0, 0).addScaledVector(direction, -direction.x).normalize();
      const along = (l.a ** 2 - l.b ** 2 + distance ** 2) / (2 * distance);
      upper.copy(direction).multiplyScalar(along).addScaledVector(bend, Math.sqrt(Math.max(0, l.a ** 2 - along ** 2)));
      lower.copy(direction).multiplyScalar(distance).sub(upper);
      // Smooth foot trajectories drive both joints together. Filtering each joint separately breaks contact.
      aimBone(l.hip.quaternion, upper.normalize());
      inverse.copy(l.hip.quaternion).invert();
      aimBone(l.knee.quaternion, lower.normalize().applyQuaternion(inverse));
    }
    // The hock (or front pastern) is set in floor space: upright standing, folded flat seated, flexed forward
    // (heel or wrist ahead of the paw) at push-off and in the swing. On the floor the paw rests level.
    l.knee.getWorldQuaternion(inverse).invert();
    foldQ.setFromAxisAngle(zAxis, fold);
    l.hock.quaternion.copy(inverse).multiply(root.quaternion).multiply(foldQ);
    l.ankle.quaternion.setFromAxisAngle(zAxis, tilt - fold);
  }

  // soft light on the floor under the dog
  const shadow = new THREE.Sprite(spriteMat(WHITE.clone(), 0.07));
  shadow.scale.set(1.6, 0.26, 1); shadow.position.set(-0.08, 0.0, 0); root.add(shadow);

  for (const p of parts) p.group.traverse(o => { o.frustumCulled = false; });

  // ---- behaviour state ----
  // mode: wander (walk to a spot), idle (stand and look), attend (ORION is listening/speaking), sit, lie,
  // bow (play bow before a chase), chase. `held` is a voice command pose that lasts until 'walk'.
  let x = 0, z = 0.5, mode = 'wander', modeT = 0, modeFor = 0, held = null, faceYaw = -Math.PI / 2 + 0.8;
  const goal = new THREE.Vector2(NaN, NaN);
  let turnSign = 0, chaseCool = 12, rollCool = 0, hovering = false, pounceCool = 0, sniffT = -4, chasing = 0;
  let cycle = 0, wagPhase = 0, hopT = -1, blinkIn = 3, blinkT = -1, glanceIn = 2, prevBodyY = 0, dozeT = 0;
  let floor = -1, near = Z_NEAR, far = Z_FAR, halfWv = 2, camZv = 5;
  let pace = WALK;                  // this trip's speed: mostly a walk, sometimes a trot
  let breathPhase = 0;
  let lagging = 0;                  // how far (local units) the worst planted forefoot was left behind last tick
  const dozeW = sp(0), steady = sp(0), beatW = sp(0), curl = sp(0), speed = sp(0), gait = sp(0), level = sp(0), aim = sp(0), sniff = sp(0), turnLead = sp(0), yaw = sp(faceYaw), sit = sp(0), lie = sp(0), bow = sp(0);
  const headZ = sp(0), headX = sp(0), headY = sp(0), neckZ = sp(0), tailLift = sp(0.2), wagAmp = sp(0.3);
  const wagFreq = sp(0.7), knot = sp(0), hope = sp(0), lid = sp(1);
  let hoping = false, sniffing = false, squared = true, pawsOut = false, bowHold = 0, frontOut = 0, lieWait = 0;
  let glanceZ = 0, glanceX = 0, glanceY = 0;
  root.visible = localStorage.getItem('orion.poodle.hidden') !== '1';

  /** Half-width of the floor she may use at depth zz (so she never walks out of view). */
  const xRange = zz => Math.max(0.15, halfWv * (camZv - zz) / camZv * 0.86 - 0.45 * S);
  function setMode(m, dur = 0) {
    mode = m; modeT = 0; modeFor = dur;
    // Stopping, she turns three-quarters toward the viewer on the side she was heading.
    faceYaw = Math.cos(yaw.x) >= 0 ? -Math.PI / 2 + 0.8 : -Math.PI / 2 - 0.8;
  }
  /** A new spot to walk to; `ahead` keeps it in front of her (zoomies curve on instead of doubling back). */
  function pickGoal(ahead = false) {
    for (let i = 0; i < 16; i++) {
      const gz = lerp(far, near, Math.random()), r = xRange(gz);
      goal.set((Math.random() * 2 - 1) * r, gz);
      const far_ = Math.hypot(goal.x - x, goal.y - z) > 0.6;
      if (far_ && (!ahead || Math.abs(wrap(Math.atan2(-(goal.y - z), goal.x - x) - yaw.x)) < 1.3)) break;
    }
  }
  function wanderOff(trot = Math.random() < 0.3) { setMode('wander'); pickGoal(); pace = trot ? TROT : WALK; }
  /** After finishing something, pick what to do next: mostly walking, sometimes standing, sitting or lying. */
  function choose() {
    const r = Math.random();
    if (r < 0.48) wanderOff();
    else if (r < 0.68) setMode('idle', 2 + 3 * Math.random());
    else if (r < 0.86) setMode('sit', 6 + 8 * Math.random());
    else setMode('lie', 12 + 14 * Math.random());
  }
  function startHop() { hoping = false; root.visible = true; if (hopT < 0) hopT = 0; }
  function startChase(byPointer) {
    held = null; hoping = false; chasing = byPointer ? 1 : 2; bowHold = 0; setMode('bow');
  }

  /** Does `delta` (a turn from `from`) sweep through facing the viewer? */
  function passesFront(from, delta) {
    const t = wrap(-Math.PI / 2 - from) * Math.sign(delta || 1);
    return (t < 0 ? t + TAU : t) <= Math.abs(delta);
  }
  /** Signed turn toward `desired`. Big turns swing round through facing us rather than showing the back. */
  function turnErr(desired) {
    let e = wrap(desired - yaw.x);
    if (Math.abs(e) > 2.2) {
      if (!turnSign) turnSign = passesFront(yaw.x, e) ? Math.sign(e) : -Math.sign(e);
      if (Math.sign(e) !== turnSign) e += turnSign * TAU;
    } else turnSign = 0;
    return e;
  }
  const turnTo = angle => yaw.x + turnErr(angle);
  /** Speed and heading that bring her to (gx, gz): she slows for sharp turns and brakes on arrival. */
  function steer(gx, gz, max, stop = true) {
    const dx = gx - x, dz = gz - z, d = Math.hypot(dx, dz);
    if (d < 0.04) return [d, 0, yaw.x];
    const e = turnErr(Math.atan2(-dz, dx));
    // Zoomies (stop = false) only pass through their spots: no braking, and wider turns taken at speed.
    const brake = stop ? Math.min(1, d / (0.12 + Math.abs(speed.x) * 1.3)) : 1;
    // A dog turns round by walking a tight arc, not by stopping and spinning: big turns slow her, never stop her.
    return [d, max * lerp(0.35, 1, smooth(1 - Math.abs(e) / (stop ? 1.6 : 1.9))) * brake, yaw.x + e];
  }

  // ---- the pointer: hover detection and the floor point under it ----
  const ndc = new THREE.Vector2(), caster = new THREE.Raycaster(), hit = new THREE.Vector3();
  const ground = new THREE.Plane(new THREE.Vector3(0, 1, 0), 0), slab = new THREE.Plane(new THREE.Vector3(0, 0, 1), 0);
  const centre = new THREE.Vector3(), cursor = new THREE.Vector2();
  let lostFor = 0;
  function sense({ pointer, camera }, dt, canChase) {
    if (!pointer || !camera) { hovering = false; lostFor += dt; return null; }
    lostFor = 0;
    centre.set(0, 0.5, 0); root.localToWorld(centre);
    const dist = camera.position.distanceTo(centre);
    centre.project(camera);
    const r = 0.42 * S / (Math.tan(camera.fov * Math.PI / 360) * dist);
    const over = root.visible && Math.hypot((pointer.x - centre.x) * camera.aspect, pointer.y - centre.y) < r;
    // Only now and then: a hover rolls the dice once, and a miss or a finished chase rests for a while.
    if (over && !hovering && canChase) { if (Math.random() < CHASE_CHANCE) startChase(true); else rollCool = 6; }
    hovering = over;
    ndc.set(pointer.x, pointer.y); caster.setFromCamera(ndc, camera);
    ground.constant = -floor;
    if (!(caster.ray.intersectPlane(ground, hit) && hit.z >= far && hit.z <= near)) {
      slab.constant = -z;                         // above the horizon: the point at her own depth
      if (!caster.ray.intersectPlane(slab, hit)) return null;
      hit.z = z;
    }
    const xr = xRange(hit.z);
    return cursor.set(clamp(hit.x, -xr, xr), hit.z);
  }

  function step(dt, time, view) {
    const { color, accent, audio, state, px, halfW, halfH, camZ } = view;
    halfWv = halfW; camZv = camZ;
    floor = -0.7 * halfH;                         // a fixed floor plane; nearer means lower on screen
    near = Math.min(Z_NEAR, camZ * 0.24); far = Z_FAR;
    const attentive = state === 'listening' || state === 'speaking';
    modeT += dt; chaseCool -= dt; rollCool -= dt; pounceCool -= dt; sniffT -= dt;
    const ready = sit.x < 0.025 && lie.x < 0.02;   // fully standing before she walks off
    const pointed = sense(view, dt, chaseCool <= 0 && rollCool <= 0 && !held && !attentive && hopT < 0
      && mode !== 'chase' && mode !== 'bow');
    if (Number.isNaN(goal.x)) pickGoal();

    // -- decide what to do --
    let wantSpeed = 0, wantYaw = yaw.x, sitWant = 0, lieWant = 0, bowWant = 0, speedFreq = 0.55, turnFreq = 0;
    let lookAt = null;
    sniffing = false;
    if (held) {
      sitWant = 1; lieWant = held === 'lie' ? 1 : 0; wantYaw = turnTo(faceYaw);
    } else {
      if (attentive && (mode === 'wander' || mode === 'idle')) setMode('attend');
      if (mode === 'wander') {
        if (sniffT < -6 && Math.random() < dt * 0.05) sniffT = 1.5 + 2 * Math.random();
        sniffing = sniffT > 0;
        const [d, s, y] = steer(goal.x, goal.y, sniffing ? WALK * 0.5 : pace);
        wantSpeed = ready ? s : 0; wantYaw = y;
        if (d < 0.07 || modeT > 30) choose();
      } else if (mode === 'idle' || mode === 'attend') {
        wantYaw = turnTo(faceYaw);
        if (mode === 'idle' && modeT > modeFor) choose();
        if (mode === 'attend' && !attentive) setMode('idle', 1.5 + 2 * Math.random());
      } else if (mode === 'sit') {
        sitWant = 1; wantYaw = turnTo(faceYaw);
        if (modeT > modeFor && !attentive) {
          if (Math.random() < 0.35) setMode('lie', 10 + 14 * Math.random()); else wanderOff();
        }
      } else if (mode === 'lie') {
        sitWant = 1; lieWant = 1; wantYaw = turnTo(faceYaw);
        if (modeT > modeFor && !attentive) wanderOff();
      } else if (mode === 'bow') {
        // Get up if needed, face the pointer, drop the chest, wag hard, then go.
        if (pointed) goal.copy(pointed); else if (chasing === 2 && modeT < dt * 1.5 && bowHold === 0) pickGoal();
        const dx = goal.x - x, dz = goal.y - z;
        if (Math.hypot(dx, dz) > 0.05) wantYaw = turnTo(Math.atan2(-dz, dx));
        if (!ready || Math.abs(wantYaw - yaw.x) > 0.35) modeT = 0;     // up and facing it before the bow
        else if (!pawsOut && bowHold < 1.2) { bowHold += dt; modeT = 0; }   // and the forepaws stepped out
        bowWant = ready && modeT < 1.1 ? 1 : 0;
        if (modeT > 1.4 && bow.x < 0.2) setMode('chase', 6 + 4 * Math.random());
      } else if (mode === 'chase') {
        if (pointed) goal.copy(pointed);
        speedFreq = 0.9; turnFreq = 0.6;
        const [d, s, y] = steer(goal.x, goal.y, RUN, !!pointed || chasing !== 2);
        wantSpeed = d < 0.12 ? 0 : s; wantYaw = d > 0.05 ? y : yaw.x;
        lookAt = goal;
        // Close to the pointer: pounce at it. Playing without a pointer: zoom on to another spot.
        if (d < 0.2 && pointed && pounceCool <= 0 && hopT < 0) { startHop(); pounceCool = 2.2; }
        if (d < 0.3 + Math.abs(speed.x) * 1.2 && !pointed && chasing === 2) pickGoal(true);
        if (modeT > modeFor || (chasing === 1 && lostFor > 1.5)) {
          chaseCool = 25 + 20 * Math.random(); chasing = 0; setMode('idle', 2.5 + 2 * Math.random());
        }
      }
    }

    spring(speed, wantSpeed, speedFreq, 1, dt);   // ease in and out, no overshoot
    // Moving, paws step on the gait's beat; standing, turning on the spot or changing pose, they step when needed.
    const gaitMode = Math.abs(speed.x) > 0.08 || Math.abs(wantSpeed) > 0.05;
    // Finish turning before lowering onto the haunches; rise before turning away.
    if (sit.x > 0.08 || lie.x > 0.02) wantYaw = yaw.x;
    const yawBefore = yaw.x;
    // Standing, a turn gets going and settles a little more briskly than a walking arc.
    spring(yaw, wantYaw, turnFreq || lerp(0.42, 0.3, clamp(Math.abs(speed.x) / 0.2, 0, 1)), 1, dt);
    // The feet must keep up with a turn: on the spot she turns gently, at a run she can carve quicker arcs.
    // Turning on the spot, the forefeet must step round: if one has been left far behind, the turn waits for it.
    // Walking an arc, a leg stretched to its limit slows the turn the same way.
    const keepUp = clamp((0.24 - lagging) / 0.08, 0.2, 1) * (legs.some(l => l.over) && level.x < 1.3 ? 0.7 : 1);
    const maxTurn = lerp(0.7, 1.1, clamp(Math.abs(speed.x) / 0.15, 0, 1)) * keepUp + 0.9 * clamp(level.x - 1, 0, 1);
    yaw.v = clamp(yaw.v, -maxTurn, maxTurn);
    // Turning slowly or on the spot, a dog swings its forequarters round its hind legs (as in hand-drawn dog
    // turnarounds): the turn pivots about a point between the hind feet, so those barely move and the forefeet
    // step round. Moving faster, she simply arcs.
    const pivotX = PIVOT_X * S * clamp(1 - Math.abs(speed.x) / 0.3, 0, 1);
    x += pivotX * (Math.cos(yawBefore) - Math.cos(yaw.x));
    z += pivotX * (Math.sin(yaw.x) - Math.sin(yawBefore));
    x += Math.cos(yaw.x) * speed.x * dt;
    z -= Math.sin(yaw.x) * speed.x * dt;
    z = clamp(z, far - 0.05, near + 0.05);
    const xr = xRange(z) * 1.08;
    x = clamp(x, -xr, xr);

    // Gait level (0 walk, 1 trot, 2 gallop) follows speed; phases, duty and stride blend between neighbours.
    const v = Math.abs(speed.x);
    spring(level, clamp((v - 0.6) / 0.2, 0, 1) + clamp((v - 1.12) / 0.3, 0, 1), 2.2, 1, dt);
    const lvl = clamp(level.x, 0, 2), from = GAITS[lvl < 1 ? 0 : 1], to = GAITS[lvl < 1 ? 1 : 2];
    const k = lvl < 1 ? lvl : lvl - 1, wT = lvl < 1 ? lvl : 2 - lvl, wG = Math.max(0, lvl - 1);
    const wW = Math.max(0, 1 - lvl), rn = wG;
    for (const l of legs) l.off = lerp(from.off[l.index], to.off[l.index], k);
    const duty = lerp(from.duty, to.duty, k), stride = lerp(from.stride, to.stride, k) * S;
    const liftF = lerp(from.lift[0], to.lift[0], k), liftH = lerp(from.lift[1], to.lift[1], k);
    // Trotting and galloping, the hind feet work further under the body than in the long walking stride.
    const hindX = GAIT_HIND_X + 0.06 * clamp(lvl, 0, 1);
    // The gait advances with the distance the paws travel over the floor (no skating). Walking an arc, the forefeet
    // also swing round, so the cadence counts that too, but each step stays a full stride: a tight walking turn is a
    // few long steps, not a patter of short ones. Standing, the feet step only when needed (see the feet below)
    const turning = Math.abs(yaw.v);
    // (the forefeet sweep round the pivot between the hind feet).
    // Walking slowly, a dog shortens its steps rather than slowing its rhythm in proportion.
    // (eased in and out with the stepping mode, so a stride in the air never sees its timing jump).
    spring(beatW, gaitMode ? 1 : 0, 3, 1, dt);
    const footSpeed = Math.hypot(speed.x, (FRONT_X * S - pivotX) * yaw.v * clamp(beatW.x, 0, 1));
    const cadence = footSpeed / (stride * clamp(0.45 + 0.55 * footSpeed / WALK, 0.45, 1));
    cycle += cadence * dt;
    // The gait's rhythm (bob, roll, neck reach) runs while she walks; stepping on the spot has its own small motion.
    spring(gait, Math.min(1, Math.abs(speed.x) / WALK + (gaitMode ? turning * 0.7 : 0)), 1.2, 1, dt);
    const g = Math.max(0, gait.x);

    // -- poses: sit (lowers onto the haunches), lie (then slides the forepaws forward), play bow --
    const still = Math.abs(speed.x) < 0.012 && Math.abs(yaw.v) < 0.08;
    // She squares her feet up under her before she sits (after a pivot turn a forefoot can be out to the side).
    spring(sit, (sitWant && still && (squared || sit.x > 0.08)) || lie.x > 0.05 ? 1 : 0, 0.7, 1, dt);
    // Lying down from the sit, she walks her forepaws out first and only then lowers her chest (lowering first would
    // squash the forelegs under her). A paw that cannot step out still lets her lie after a moment.
    lieWait = lieWant && sit.x > 0.92 ? lieWait + dt : 0;
    spring(lie, lieWant && sit.x > 0.92 && (lie.x > 0.05 || frontOut > 0.42 || lieWait > 2.5) ? 1 : 0, 0.45, 1, dt);
    // The chest drops only once the forepaws are out in front (else the forelegs would fold up under it).
    spring(bow, bowWant && pawsOut ? 1 : 0, 0.85, 1, dt);
    const st = clamp(sit.x, 0, 1), lt = clamp(lie.x, 0, 1), bt = clamp(bow.x, 0, 1);
    spring(hope, hoping && st > 0.6 ? 1 : 0, 0.8, 1, dt);         // sits first, then begs
    const ht = clamp(hope.x, 0, 1);
    follow = ELBOW_FOLLOW * (1 - Math.max(st, lt, bt, ht));
    let hopY = 0, hopPitch = 0, hopKnee = 0, squash = 0, hopTuck = 0;
    if (hopT >= 0) {
      hopT += dt;
      const h = hopT;
      if (h < 0.16) {                                               // anticipation: crouch
        const c = smooth(h / 0.16); squash = 0.07 * c; hopKnee = 0.55 * c;
      } else if (h < 0.6) {                                         // flight: a real arc, legs tucked
        // every curve starts where the crouch ended and ends where the landing starts: no pops
        const a = (h - 0.16) / 0.44;
        hopY = 4 * a * (1 - a) * 0.3; hopPitch = 0.14 * Math.sin(TAU * a);           // nose up, then down
        squash = 0.07 * (1 - smooth(a * 4));
        hopKnee = 0.55 * (1 - a) + 0.45 * Math.sin(Math.PI * a);
        hopTuck = Math.sin(Math.PI * a) ** 2;                          // wrists and hocks fold in the air
      } else if (h < 0.82) {                                        // landing: squash and recover
        const l = (h - 0.6) / 0.22; squash = 0.06 * Math.sin(Math.PI * l); hopKnee = 0.45 * Math.sin(Math.PI * l);
      } else hopT = -1;
    }
    // Seated haunches are already folded; a full standing crouch would push hips through the paws.
    squash *= 1 - 0.8 * st;
    // Seated, the hind legs are folded tight, so body pitch swings them hard: a sitting dog hops straight up.
    hopPitch *= 1 - 0.85 * st;

    // -- body: rides on the legs in each gait's rhythm; breathing when still --
    const c2 = cycle * TAU;
    const walkW = g * (1 - st);
    // Walk: a small rise twice a cycle. Trot: rises over each diagonal pair's mid-stance. Gallop: lifts through
    // the extended flight (phase ~0.4) and the gathered one (~0.9), the back stretching and arching between.
    const twice = c => 0.5 - 0.5 * Math.cos(2 * c);
    const bob = walkW * (wW * 0.007 * twice(c2 - TAU * 0.08) + wT * 0.012 * twice(c2 - TAU * (0.45 / 2 - 0.25))
      + wG * 0.05 * twice(c2 - TAU * 0.41)) - (0.005 + 0.01 * wG) * walkW;
    rear.rotation.z = walkW * wG * 0.24 * Math.cos(TAU * (cycle - 0.9));
    // Turning, the spine curls into a C round the inside of the turn: the head and neck lead toward the new heading,
    // the forequarters follow, and the hindquarters swing the other way at the waist, so the rump comes round toward
    // the inside too (a real dog bends through its whole length, it does not turn like a plank).
    spring(turnLead, clamp(wantYaw - yaw.x, -1.3, 1.3) * (1 - st), 1.1, 0.9, dt);
    const tl = turnLead.x;
    spring(curl, clamp(0.4 * yaw.v + 0.2 * tl, -0.55, 0.55) * (1 - st) * (1 - lt), 1.3, 1, dt);
    rear.rotation.y = -0.62 * curl.x;
    fore.rotation.y = 0.3 * curl.x;
    const dozing = lt > 0.9 && !attentive && (mode === 'lie' || held === 'lie') && modeT > 6;
    dozeT = dozing ? dozeT + dt : 0;
    // Dozing, breathing slows and deepens; one rhythm eases into the other (switching formulas made the body jump).
    spring(dozeW, dozing ? 1 : 0, 0.4, 1, dt);
    const dw = clamp(dozeW.x, 0, 1);
    breathPhase += dt * lerp(2.3, 1.3, dw);
    const breath = lerp(0.006, 0.009, dw) * Math.sin(breathPhase) * (1 - g);
    // Pitch and drop about the hind hip: sitting tips the chest up, lying levels out low, a bow drops the chest.
    spring(sniff, sniffing ? 1 : 0, 1.2, 1, dt);                   // eases the nose down and back up
    const basePitch = lerp(0.7 * st, 0.03, lt) - 0.45 * bt - 0.06 * clamp(sniff.x, 0, 1) * walkW;
    // Running, she reaches out lower and longer.
    const drop = lerp(0.35 * st, 0.335, lt) + 0.04 * bt + 0.025 * rn * walkW;
    const cs = Math.cos(basePitch), sn = Math.sin(basePitch);
    const bx = HIP.x - (HIP.x * cs - HIP.y * sn);
    // Stepping on the spot, the chest dips a touch while a paw is off the floor (her weight on three legs).
    const stepDip = legs.reduce((a, l) => a + (l.need && l.swingT >= 0 ? (l.front ? 0.008 : 0.004)
      * Math.sin(Math.PI * l.swingT) : 0), 0);
    const by = HIP.y - (HIP.x * sn + HIP.y * cs) - drop + bob + breath + hopY - squash - stepDip;
    // Trot sway, running lean and hop pitch turn about the middle of the back, so neither end swings far.
    const tilt = walkW * ((wW + wT) * 0.016 * Math.sin(2 * c2 + 0.6) + wG * 0.07 * Math.cos(TAU * (cycle - 0.3)))
      - 0.03 * rn * walkW + hopPitch;
    const mx = MID.x * cs - MID.y * sn + bx, my = MID.x * sn + MID.y * cs + by;
    const ct = Math.cos(tilt), stl = Math.sin(tilt);
    body.rotation.z = basePitch + tilt;
    body.rotation.x = (0.012 + 0.012 * wW) * walkW * (1 - wG) * Math.sin(c2);   // the walk rolls a little more
    body.position.x = mx + (bx - mx) * ct - (by - my) * stl;
    body.position.y = my + (bx - mx) * stl + (by - my) * ct;
    root.position.set(x, floor, z);
    root.rotation.y = yaw.x;
    const bodyVY = (body.position.y - prevBodyY) / Math.max(dt, 1e-3);
    prevBodyY = body.position.y;

    // -- feet: hold world contacts, step, then solve joints to the targets --
    // Moving (gait mode), paws lift on the gait's beat. Standing, pivoting on the spot, squaring up or changing pose,
    // a paw steps only once the body has turned or moved far enough off it, and lands where it will be needed when
    // the step ends (toward the heading the turn is going to), so a turn on the spot is a few deliberate steps, not a
    // shuffle. In a tight pivot the outside foreleg crosses over in front of the inside one, as dogs do.
    root.updateMatrixWorld(true);
    foreQ.copy(body.quaternion).multiply(fore.quaternion).invert();
    backDir.set(-1, 0, 0).applyQuaternion(foreQ);
    const moving = Math.abs(speed.x) > 0.00001 || turning > 0.00001;
    const turnLeft = wantYaw - yaw.x;                // still to turn (wantYaw is unwrapped next to yaw.x)
    const settling = Math.abs(speed.x) < 0.005 && turning < 0.06 && Math.abs(turnLeft) < 0.03;
    // Place landings for the speed she is heading toward, so speeding up does not leave paws behind.
    // Smoothed, because swinging paws re-aim from it every tick and the wanted speed can jump.
    const travel = spring(aim, lerp(speed.x, wantSpeed, 0.3), 2.5, 1, dt);
    // Where each paw belongs for the pose she is going into. Before sitting, the hind paws step in under the
    // haunches (a tuck sit), so they never slide; lying, the forepaws walk out in front a step ahead of the body
    // lowering (and back in as she rises); a play bow bounces both forepaws forward.
    const tuck = sitWant > 0 || !ready;
    const lieAim = clamp(lieWant && sit.x > 0.92 ? lt + 0.45 : (lt - 0.1) / 0.9, 0, 1);
    const bowAim = bowWant || bow.x > 0.2 ? 0.85 : 0;   // paws come back once the chest is up
    const pivotAt = new THREE.Vector2(x + pivotX * Math.cos(yaw.x), z - pivotX * Math.sin(yaw.x));
    /** A paw spot (local x, z) seen from where her root will be at heading `ang`, `ahead` further on. */
    function toWorld(lx, lz, ang, ahead, out) {
      out.set(lx * S, PAW_Y * S, lz * S).applyAxisAngle(yAxis, ang);
      out.x += pivotAt.x - pivotX * Math.cos(ang) + Math.cos(ang) * ahead;
      out.z += pivotAt.y + pivotX * Math.sin(ang) - Math.sin(ang) * ahead;
      out.y = floor + PAW_Y * S;
      return out;
    }
    function restLocal(l, out, pose = true) {
      let rx = l.homeX, rz = l.side * FOOT_Z;
      if (!pose) { /* a walking stride: the stance spot */ } else if (l.front) {
        // Sitting, the forepaws step back under the chest so the forelegs stand upright (the chest rises over them).
        if (tuck) rx = SIT_FRONT_X;
        rx = lerp(rx, lieAim > 0 ? lerp(0.5, 0.6, lieAim) : BOW_FRONT_X, Math.max(lieAim, bowAim));
      }
      else if (tuck) { rx = lerp(-0.07, -0.05, lt); rz = l.side * lerp(0.105, 0.115, lt); }
      // The spots ignore the spine's bend: the legs angle in under a curled body, and the paws need not step
      // again when it straightens.
      return out.set(rx, PAW_Y, rz);
    }
    const local = new THREE.Vector3(), probe = new THREE.Vector3();
    for (const l of legs) { restLocal(l, local); toWorld(local.x, local.z, yaw.x, 0, l.rest); }
    /** Need-step landing: the paw's spot at the heading she will have, a little past it while the turn goes on. */
    const aimV = new THREE.Vector3();
    function needLanding(l, remaining, snap = false) {
      if (snap) {
        // The heading to land for, chosen once at lift-off. Hind paws stand close to the pivot, so they can land at
        // the turn's final heading straight away; forepaws swing round far out and reach only part of the way.
        // A leftover too small for a proper step is taken now, so no little squaring steps follow.
        let reachT = turning * remaining + (l.crossing ? 0.12 : l.front ? 0.3 : 1);
        if (Math.abs(turnLeft) - reachT < (l.front ? 0.15 : 0.3)) reachT = Math.abs(turnLeft);
        l.aimYaw = yaw.x + clamp(turnLeft, -reachT, reachT);
      }
      const ang = l.aimYaw, ahead = speed.x * (remaining + 0.15);
      restLocal(l, local);
      if (l.crossing) {
        // Cross in front of the inside foreleg: land just inside of where that paw stands, a little ahead of it,
        // as far as the leg reaches from its own shoulder.
        const other = legs.find(o => o.front && o !== l), inside = -l.side;
        toWorld(0, 0, ang, ahead, probe);
        probe.subVectors(other.planted, probe).applyAxisAngle(yAxis, -ang).divideScalar(S);
        const want = (probe.z - l.side * 0.07) * inside + 0.035;
        local.z = l.side * 0.07 + inside * clamp(want, 0, 0.17);
        local.x += 0.04;
      }
      toWorld(local.x, local.z, ang, ahead, aimV);
      // The aim can jump (a pose ends mid-step, the turn's goal changes): a paw in the air bends its path toward the
      // new spot at a limited speed instead of snapping across.
      if (snap) return l.landing.copy(aimV);
      const gap = aimV.sub(l.landing), most = 1.2 * S * dt, len = gap.length();
      return l.landing.addScaledVector(gap, len > most ? most / len : 1);
    }
    // A paw the body has moved or pivoted away from (starting off from the stance, turns on the spot) steps early
    // instead of being dragged to full stretch, together with its diagonal partner and only while the other pair
    // stands, so the trot keeps its pairs and two supporting paws.
    // Outside the trot, legs catch up one at a time, while enough of the others stand.
    const paired = wT > 0.5;
    const over = { 1: false, '-1': false }, severe = { 1: false, '-1': false };
    for (const l of legs) {
      l.over = l.severe = l.strained = false;
      if (!l.planted || l.swingT >= 0 || hopT >= 0 || ht >= 0.01) continue;
      heelTarget(l, l.planted, 0, reachV);
      l.hip.parent.worldToLocal(reachV);
      if (l.front) {
        // A foreleg is over-stretched once its elbow would be pulled well down out of the chest.
        const stretch = elbowFor(l, reachV, stretchV);
        l.over = stretch > 0.045 - 0.015 * wT + 0.01 * rn;
        l.severe = l.strained = stretch > 0.08;
      } else {
        reachV.sub(l.hip.position);
        l.over = reachV.length() > l.a + l.b - 0.012 - 0.01 * wT + 0.01 * rn;
        // The hind legs pivot on the spot near full stretch; the soft IK takes up the last centimetre.
        l.severe = reachV.length() > l.a + l.b + 0.02;
        l.strained = reachV.length() > l.a + l.b - 0.005;     // walking, a leg this stretched may not wait
      }
      if (l.over) over[l.pair] = true;
      if (l.severe) severe[l.pair] = true;
    }
    if (!gaitMode && hopT < 0) {
      // Which paws need a step: those the body has left behind. A paw that landed ahead of a turn (as it should)
      // counts only a third of its distance, so it is not picked up again the moment it lands.
      const wanted = [];
      for (const l of legs) {
        if (!l.planted || l.swingT >= 0 || (l.front ? ht >= 0.01 : st >= 0.08)) continue;
        restLocal(l, local);
        toWorld(local.x, local.z, yaw.x + yaw.v * 0.05, speed.x * 0.05, probe).sub(l.rest);   // where the spot is going
        const gap = new THREE.Vector3().subVectors(l.rest, l.planted); gap.y = 0;
        const behind = probe.lengthSq() < 1e-10 || gap.dot(probe) >= 0;
        const dev = gap.length() / S * (behind ? 1 : 0.35);
        // Pivoting, the inside foreleg opens the turn a little early and the outside one follows (crossing over),
        // so the two forefeet take turns instead of falling behind together.
        const opens = l.front && turning > 0.2 && l.side === -Math.sign(yaw.v);
        const tol = settling ? 0.015 : l.front ? (opens ? 0.075 : 0.12) : 0.1;
        // Most urgent first; between equals, the paw that has stood longest goes, so the two alternate.
        if (dev > tol || l.severe) wanted.push([(l.severe ? 10 : 0) + dev / tol + Math.min(1, time - l.stoodAt), l]);
      }
      wanted.sort((a, b) => b[0] - a[0]);
      const bouncing = bowAim > 0 || bow.x > 0.05;
      for (const [, l] of wanted) {
        const up = legs.filter(o => o.swingT >= 0);
        // One fore and one hind paw at most, and those diagonal partners, so she always stands on the other two;
        // a play bow bounces both forepaws together.
        const ok = !up.length || (up.length === 1 && (up[0].front !== l.front ? up[0].pair === l.pair || l.severe
          : l.front && bouncing));
        if (!ok) continue;
        l.swingT = 0; l.need = true; l.lift = l.planted.clone(); l.landing = new THREE.Vector3();
        l.crossing = l.front && !bouncing && Math.abs(turnLeft) > 0.5 && turning > 0.3 && l.side === Math.sign(yaw.v);
        const span = needLanding(l, 0.28, true).distanceTo(l.lift) / S;
        // A long step takes longer, so the leg never whips across.
        l.swingDuration = Math.max(bouncing ? 0.42 : 0.22, clamp(0.22 + 0.5 * span, 0.22, 0.5));
        l.liftScale = bouncing ? 0.6 : clamp(0.4 + span / 0.2, 0.4, 1);
      }
    }
    /** The stance roll of a paw at `at` (world): + heel/wrist ahead of the paw (push-off), - behind (touchdown). */
    function roll(l, at) {
      if (walkW < 0.01) return 0;
      const ahead = root.worldToLocal(probe.copy(at)).x - (l.front ? GAIT_FRONT_X : hindX);
      const r = ahead > 0 ? -(l.front ? 0.15 : 0.5) * clamp(ahead / 0.16, 0, 1)
        : (l.front ? 0.25 : 0.32) * clamp((-ahead - 0.02) / 0.13, 0, 1);
      return r * walkW * clamp(Math.abs(speed.x) / 0.1, 0, 1);
    }
    let swinging = legs.filter(l => l.swingT >= 0).length;
    let allHome = true;
    lagging = 0;
    for (const l of legs) if (l.front && l.swingT < 0 && l.planted) lagging = Math.max(lagging, l.planted.distanceTo(l.rest) / S);
    for (const l of legs) {
      const u = ((cycle - l.off) % 1 + 1) % 1;      // phase since this paw's touchdown
      if (!l.planted) {
        l.planted = new THREE.Vector3((l.front ? GAIT_FRONT_X : hindX) + (0.5 - Math.min(u, duty) / duty) * stride * duty / S,
          PAW_Y, l.side * FOOT_Z);
        root.localToWorld(l.planted);
        l.landedAt = cycle - Math.min(u, duty);
      }
      // Contacts follow the floor if the viewport changes.
      l.planted.y = floor + PAW_Y * S;
      if (l.swingT >= 0 || l.planted.distanceTo(l.rest) > 0.03 * S) allHome = false;
      // A run has a moment with all four feet off the floor anyway, so there the pair need not wait.
      const otherSwinging = legs.some(other => other.swingT >= 0 && other.pair !== l.pair);
      // Walking, a catch-up step still waits while two others are in the air (one that touches down this tick
      // does not count), so she always stands on two paws.
      // (Legs already updated this tick have advanced their swing: one still up stays up until the next tick.)
      const airborne = legs.filter(o => o !== l && o.swingT >= 0
        && (o.index < l.index || o.swingT + dt / o.swingDuration < 1)).length;
      const overreach = paired ? over[l.pair] && (!otherSwinging || severe[l.pair] || rn > 0.3)
        : l.over && (airborne <= 1 || rn > 0.3);
      // Walking, never two paws of one end up together and never more than two at once: after steps on the spot
      // the paws are off the gait's beat, and they fall back into the footfall order one at a time.
      // Walking, a paw that came down off the beat (a catch-up step) would wait most of a cycle for its next lift;
      // once the body has carried it a full stance behind its place, it steps anyway.
      let overdue = false;
      if (gaitMode && wW > 0.5 && l.swingT < 0 && airborne <= 1 && Math.abs(travel) > 0.05) {
        const half = duty * Math.abs(travel) / Math.max(0.3, cadence) / (2 * S);
        const at = root.worldToLocal(probe.copy(l.planted)).x;
        overdue = Math.sign(travel) * ((l.front ? GAIT_FRONT_X : hindX) - at) > half + 0.04;
      }
      const crowded = wW > 0.5 && Math.abs(speed.x) < 0.35
        && (swinging >= 2 || legs.some(o => o !== l && o.front === l.front && o.swingT >= 0));
      if (gaitMode && l.swingT < 0 && st < 0.08 && hopT < 0
        // Lift once the stance phase is over. Counting from the actual touchdown (not a single crossing of the
        // phase) means a swing that landed late after a speed change never leaves the paw dragging for a stride.
        && moving && ((u >= duty && cycle - l.landedAt > duty * 0.5 && !crowded) || overreach || overdue)
        // Walking, she always stands on at least two paws: a third paw waits for one of the others to land.
        && !(wW > 0.5 && airborne >= 2 && !l.strained)) {
        l.swingT = 0; l.need = false; l.crossing = false; l.liftScale = 1; swinging++;
        l.lift = l.planted.clone();
        // Follow cadence, but give turning steps enough time to avoid whipping a bent rear knee.
        // A phase lift ends the swing on the paw's next touchdown beat, so a paw that fell behind (after a speed
        // change or a catch-up step) rejoins the gait's footfall order within a stride.
        const beat = u >= duty ? 1 - u : 1 - duty;
        // A walking step never takes less than about a quarter second (a foreleg whipped through faster looks
        // like a twitch); trot and gallop swings are quicker.
        l.swingDuration = clamp(beat / Math.max(0.8, cadence), wG > 0 ? lerp(0.18, 0.25, wG) : lerp(0.26, 0.18, lvl), 0.45);
        l.landing = new THREE.Vector3();
      }
      const foot = l.planted.clone();
      let swingFlex = 0, carry = 0;
      if (l.swingT >= 0) {
        // Re-aim the landing every tick from her current motion, so a step begun while settling still lands
        // under her if she bursts into a run (and the other way round).
        const remaining = (1 - l.swingT) * l.swingDuration;
        if (l.need) needLanding(l, remaining);
        else {
          const lead = remaining + duty / (2 * Math.max(0.8, cadence));
          // Where her heading will be at touchdown, from how fast she is turning (smooth; the steering error's sign
          // can flip mid-turn, and swinging paws re-aim every tick).
          const angle = yaw.x + clamp(yaw.v * lead, -0.4, 0.4);
          const gaitX = l.front ? GAIT_FRONT_X : hindX;
          const moved = clamp(Math.abs(travel) / WALK, 0, 1);
          // Touch down half a stance ahead of the paw's place under the body, measured in strides rather than
          // predicted speed, so speeding up or slowing down never puts a paw out of reach.
          restLocal(l, local, false);
          const stepX = lerp(local.x, gaitX, moved)
            + clamp(Math.sign(travel) * duty * Math.abs(travel) / Math.max(0.3, cadence) / (2 * S), -0.15, 0.15);
          const ahead = lerp(speed.x, travel, 0.5) * remaining;
          aimV.set(stepX * S, PAW_Y * S, local.z * S).applyAxisAngle(yAxis, angle);
          aimV.add(new THREE.Vector3(x + Math.cos(angle) * ahead, floor, z - Math.sin(angle) * ahead));
          // Re-aimed every tick, but never faster than a paw can bend its path in the air.
          if (l.swingT === 0) {
            l.landing.copy(aimV);
            // A long catch-up step (a paw left far behind as she slows down) takes longer instead of whipping the leg
            // through: about 1.6 body lengths a second walking, up to 4 at a run. It lands late and rejoins the beat.
            const most = lerp(1.6, 4, clamp((lvl - 0.6) / 0.6, 0, 1)) * S;
            l.swingDuration = Math.min(0.6, Math.max(l.swingDuration, l.lift.distanceTo(l.landing) / most));
          }
          else { const gap = aimV.sub(l.landing), most = 3 * S * dt, len = gap.length();
            l.landing.addScaledVector(gap, len > most ? most / len : 1); }
        }
        l.swingT = Math.min(1, l.swingT + dt / l.swingDuration);
        const sT = l.swingT;
        // Gallop swings (from the reference frames): a hind paw trails back after push-off, then whips forward
        // under the body; a forepaw comes through early and reaches out ahead before it lands. Steps on the spot
        // are plain arcs; a crossing forefoot swings round in front of the other leg.
        const shape = l.need ? 0 : Math.min(1, wG + 0.6 * wT + 0.35 * wW);
        const progress = l.front ? lerp(smooth(sT), smooth(sT / 0.85), shape)
          : lerp(smooth(sT), smooth((sT - 0.2) / 0.8), shape);
        foot.lerpVectors(l.lift, l.landing, progress);
        const reach = l.need ? (l.crossing ? 0.05 * S * Math.sin(Math.PI * sT) : 0)
          : S * (l.front ? (0.05 * wW + 0.07 * wT + 0.11 * wG) * Math.sin(Math.PI * clamp((sT - 0.35) / 0.65, 0, 1))
            : -(0.015 * wW + 0.025 * wT + 0.06 * wG) * Math.sin(Math.PI * clamp(sT / 0.6, 0, 1)));
        foot.x += Math.cos(yaw.x) * reach; foot.z -= Math.sin(yaw.x) * reach;
        // Poodles lift the forefeet a little higher than the hind feet; a gallop folds them high under the body.
        // Small adjusting steps barely leave the floor.
        foot.y = floor + S * (PAW_Y + (l.front ? liftF : liftH) * l.liftScale * Math.sin(Math.PI * l.swingT) ** 2);
        // A real dog folds the leg to carry it forward: the forefoot's wrist flexes as it leaves the floor (the paw
        // flips up behind, pads showing) and flicks straight just before it lands; the hind hock flexes so the paw
        // trails, then swings through and opens out to land. The paw rises and trails with the fold.
        // A short, quick step folds less: the wrist or hock never whips faster than about 9 rad/s walking (22 running).
        const peak = Math.min(l.need ? (l.front ? 0.6 : 0.3) * l.liftScale
          : l.front ? 1.1 * wW + 1.5 * wT + 1.9 * wG : 0.65 * wW + 0.85 * wT + 1.05 * wG,
          lerp(9, 22, clamp((lvl - 0.6) / 0.6, 0, 1)) * l.swingDuration / 5.3);
        // Eases in and out (no flick on the first frame) and peaks early, about a third of the way through.
        const kk = clamp(sT / (l.front ? 0.82 : 0.8), 0, 1), w = 1 - (1 - kk) ** 1.5;
        swingFlex = peak * Math.sin(Math.PI * w) ** 2;
        carry = l.flex0 * (1 - smooth(sT / 0.35));       // the push-off's bend, let go as the fold takes over
        foot.x -= Math.cos(yaw.x) * l.heel * S * Math.sin(swingFlex);
        foot.z += Math.sin(yaw.x) * l.heel * S * Math.sin(swingFlex);
        foot.y += l.heel * S * (1 - Math.cos(swingFlex));
        if (l.swingT >= 1) {
          // A step on the spot counts as a finished stance, so the gait can pick the paw up as soon as she walks on.
          l.planted.copy(l.landing); l.swingT = -1; l.landedAt = cycle - (l.need ? duty : 0); l.crossing = false;
          l.stoodAt = time;
        }
      }
      // On the floor the rear pastern (and a little the front one) rolls over the paw as the body passes: it lands
      // with the heel behind the paw (so a hind leg landing under the hip is not folded up under the belly), stands
      // upright mid-stance, and the heel rises ahead of the paw as the leg pushes off. A swing ends in the roll its
      // landing spot will have, so touchdown is seamless.
      let push = 0, landRoll = 0;
      if (l.swingT < 0 && l.planted) push = roll(l, l.planted);
      else if (l.swingT >= 0) landRoll = roll(l, l.landing) * smooth((l.swingT - 0.45) / 0.55);
      if (l.swingT < 0) l.flex0 = push;
      let flex = swingFlex + carry + push + landRoll;
      if (hopT >= 0) flex += hopTuck * (l.front ? 0.9 : 0.7) * (1 - st);
      if (l.front) flex += 1.2 * ht;                                  // begging: the forepaws hang from the wrists
      let fold = -flex;
      if (l.front) fold = lerp(fold, FOLD * 0.9, Math.max(lt, bt));  // lying (sphinx) or bowing, forearms rest flat
      // The paw tips (toes down) with the fold it hangs from in the air: swinging, begging, hopping.
      const tilt = -0.85 * (swingFlex + (l.front ? 1.2 * ht : 0) + hopTuck * (l.front ? 0.9 : 0.7) * (1 - st));
      if (!l.front) {
        // Seated: the hocks fold flat under the haunches. The paws already stepped in there before she sat, so this
        // only takes up the last few millimetres as she settles from sitting to lying.
        const seated = new THREE.Vector3(lerp(-0.07, -0.05, lt), PAW_Y, l.side * lerp(0.105, 0.115, lt));
        root.localToWorld(seated); foot.lerp(seated, st);
        fold = lerp(fold, FOLD, st);
      }
      foot.y += hopY * S;
      if (hopT >= 0) foot.y += hopKnee * 0.055 * S * (1 - st);
      if (hopTuck > 0) {
        // In the air the forelegs fold up under the chest and the hind legs swing in under the belly.
        // (Forelegs: the forearm swings forward and up from the elbow, the paw folds back under it.)
        const tx = (l.front ? 0.1 : 0.12) * hopTuck * (1 - st), ty = (l.front ? 0.09 : 0.08) * hopTuck * (1 - st);
        foot.x += Math.cos(yaw.x) * tx * S; foot.z -= Math.sin(yaw.x) * tx * S; foot.y += ty * S;
      }
      if (l.front && ht > 0) {
        // Just below shoulder height: above it the upper arm points straight up and its rotation turns unstable.
        const raised = new THREE.Vector3(0.36, 0.26, l.side * 0.08);   // forearms down-forward, paws hanging
        root.localToWorld(raised); foot.lerp(raised, ht);
      }
      placeLeg(l, foot, fold, tilt);
      l.ankle.userData.contact = l.swingT < 0 && hopT < 0 && !(l.front && ht > 0.01);
      l.ankle.userData.target = foot;
    }

    squared = allHome;
    // The bow's chest drop waits until both forepaws have bounced out in front.
    // How far out in front the forepaws stand (the nearer of the two; -1 while one is in the air).
    frontOut = Math.min(...legs.filter(l => l.front).map(l => l.swingT < 0
      ? root.worldToLocal(probe.copy(l.planted)).x : -1));
    pawsOut = frontOut > 0.45;

    // -- head and neck: spring toward a goal pose; glance around now and then when not busy --
    glanceIn -= dt;
    const looking = mode === 'idle' || mode === 'attend' || mode === 'sit' || mode === 'lie' || !!held;
    if (glanceIn <= 0) {
      glanceIn = 1.5 + Math.random() * 3;
      const idle = looking && !attentive;
      glanceZ = idle ? (Math.random() - 0.4) * 0.25 : 0;
      glanceX = idle ? (Math.random() - 0.5) * 0.35 : 0;
      glanceY = idle ? (Math.random() - 0.5) * 0.7 : 0;
    }
    // Neck and head counter the body's pitch, so a seated or bowing dog still looks straight ahead.
    // Moving, the neck reaches forward (more at a trot, most at a gallop) with the head kept level.
    const reachNeck = walkW * (0.2 * wW + 0.3 * wT + 0.4 * wG);
    // A big turn dips the head as it swings round.
    spring(neckZ, -0.5 * basePitch + (sniffing ? -0.85 : 0) + (dozing ? -0.95 : 0) - reachNeck + 0.15 * ht
      - 0.3 * clamp(Math.abs(tl) - 0.4, 0, 0.8),
      0.9, 0.85, dt);
    // Walking, the head nods down as each forefoot lands; galloping, it reaches forward low and steady.
    neck.rotation.z = neckZ.x - walkW * wW * 0.035 * Math.cos(2 * TAU * (cycle - 0.25));
    neck.rotation.y = 0.4 * tl + 0.25 * curl.x;                       // the neck swings round first
    let towardY = (attentive ? clamp(wrap(-Math.PI / 2 - yaw.x), -0.9, 0.9) : glanceY);
    if (lookAt) towardY = clamp(wrap(Math.atan2(-(lookAt.y - z), lookAt.x - x) - yaw.x), -0.8, 0.8);
    spring(headZ, -0.3 * basePitch + (looking ? 0.12 : 0) + (attentive ? 0.1 : 0) + (dozing ? 0 : glanceZ)
      + (state === 'thinking' ? 0.1 : 0) - 0.02 * walkW + (sniffing ? -0.35 : 0) + 0.9 * ht + 0.15 * bt + 0.65 * reachNeck,
      1.1, 0.75, dt);
    spring(headX, state === 'thinking' ? 0.28 : dozing ? 0.12 : glanceX, 0.9, 0.7, dt);
    spring(headY, (dozing ? 0 : towardY) + clamp(yaw.v * 0.18, -0.3, 0.3) + 0.3 * tl, 0.8, 0.8, dt);
    // a little head stabilisation against the body bounce, like a real dog
    spring(steady, clamp(bodyVY, -0.3, 0.3), 5, 1, dt);             // smoothed, so a landing does not jolt the head
    head.rotation.z = headZ.x - steady.x * 0.25;
    head.rotation.x = headX.x;
    head.rotation.y = headY.x;

    // -- follow-through: ears and topknot are loose springs kicked by the bounce; ears stream back at speed --
    for (const ear of ears) {
      ear.swing.v -= bodyVY * 8.64 * dt;
      spring(ear.swing, 0.1 + 0.2 * walkW * (1 - rn) - 0.55 * rn + hopY * 1.2, 2.0, 0.22, dt);
      spring(ear.spread, 0.12 + audio * 0.15 + (attentive || mode === 'bow' ? 0.1 : 0), 1.6, 0.4, dt);
      ear.e.rotation.z = ear.swing.x;
      ear.e.rotation.x = ear.side * -ear.spread.x;
    }
    knot.v -= bodyVY * 0.576 * dt;
    spring(knot, 0, 2.6, 0.25, dt);
    topknot.position.y = 0.085 + knot.x * 0.4;
    topknot.scale.y = 1 + knot.x * 1.5;

    // -- tail: carried high; wag speed and size ease between moods --
    const playful = mode === 'bow' || mode === 'chase';
    spring(wagFreq, playful ? 2.6 : hoping ? 1.8 : attentive ? 1.6 + audio * 1.4 : dozing ? 0.35
      : looking ? 1.15 : 0.7, 0.7, 1, dt);
    spring(wagAmp, playful ? 0.6 : hoping ? 0.6 : attentive ? 0.55 : dozing ? 0.05 : looking ? 0.38 : 0.26,
      0.8, 1, dt);
    spring(tailLift, rn > 0.3 ? 0.9 : playful || attentive || hopT >= 0 ? 0.12 : lerp(0.2 + 0.4 * st, 0.95, lt), 0.9, 0.8, dt);
    wagPhase += dt * TAU * wagFreq.x;
    tail.rotation.z = tailLift.x - 0.25 * basePitch + 0.05 * Math.sin(wagPhase * 2);
    tail.rotation.x = Math.sin(wagPhase) * wagAmp.x;

    // -- eyes: blinking; half closed and then shut while dozing --
    blinkIn -= dt;
    if (blinkIn <= 0 && blinkT < 0) { blinkT = 0; blinkIn = 2.5 + Math.random() * 4; }
    let blink = 1;
    if (blinkT >= 0) {
      blinkT += dt; blink = 1 - 0.9 * Math.sin(Math.PI * Math.min(1, blinkT / 0.15));
      if (blinkT > 0.15) blinkT = -1;
    }
    spring(lid, dozing ? (dozeT > 4 ? 0.1 : 0.45) : 1, 0.6, 1, dt);
    for (const e of eyes) e.scale.set(e.userData.size, e.userData.size * clamp(lid.x, 0.08, 1) * blink, 1);

    // light and colour: white fur with a touch of the core's colour, sparkles in the core's accent
    for (const p of parts) {
      p.U.uTime.value = time; p.U.uPx.value = px; p.U.uScale.value = S;
      p.U.uAudio.value = p.fluff + audio * 0.15;
      p.U.uColor.value.copy(WHITE).lerp(color, 0.3).lerp(HOPE, ht * 0.65);
      p.U.uAccent.value.copy(color).lerp(HOPE, ht);
      p.U.uGain.value = 0.62 + ht * (0.12 + 0.04 * Math.sin(time * 2.3));
    }
    for (const s of sprites) s.material.color.copy(s.userData.accent ? accent : WHITE).lerp(color, s.userData.accent ? 0 : 0.3);
    shadow.material.color.copy(color);
    shadow.material.opacity = 0.07 * (1 - Math.min(0.8, hopY * 2.5));
    shadow.scale.set(1.6 * (1 - hopY * 0.8) + 0.3 * lt, 0.26, 1);
  }

  // Advance all motion on the same small clock, including behaviour and secondary motion.
  // A stalled/background tab resumes gently instead of jumping through an entire action.
  let remaining = 0, motionTime = 0;
  function update(dt, time, view) {
    remaining += Math.max(0, Math.min(0.1, Number.isFinite(dt) ? dt : 0));
    const tick = 1 / 120;
    while (remaining + 1e-10 >= tick) {
      motionTime += tick;
      step(tick, motionTime, view);
      remaining -= tick;
    }
  }

  /** Voice commands from ORION (the 'poodle' tool): sit, lie, walk, play, hop, hope, hide, show ('trot' for tests). */
  function command(action) {
    if (action === 'hide' || action === 'show') {
      root.visible = action === 'show';
      localStorage.setItem('orion.poodle.hidden', root.visible ? '0' : '1');
    } else if (action === 'hop') {
      startHop();
    } else if (action === 'hope') {
      hoping = true; held = 'sit'; chasing = 0; setMode('idle');
      root.visible = true; localStorage.setItem('orion.poodle.hidden', '0');
    } else if (action === 'sit' || action === 'lie') {
      hoping = false; held = action; chasing = 0; setMode('idle');
    } else if (action === 'walk' || action === 'trot') {
      hoping = false; held = null; chasing = 0; wanderOff(action === 'trot');
    } else if (action === 'play') {
      root.visible = true; startChase(false);
    }
    return action;
  }

  /** Screen-space hit test so a double-click on the dog makes it hop. */
  const _c = new THREE.Vector3();
  function poke(clientX, clientY, camera, rect) {
    root.updateMatrixWorld(); _c.set(0, 0.5, 0).applyMatrix4(root.matrixWorld);
    const dist = camera.position.distanceTo(_c);
    _c.project(camera);
    const sx = rect.left + (_c.x * 0.5 + 0.5) * rect.width, sy = rect.top + (-_c.y * 0.5 + 0.5) * rect.height;
    const r = (S * 0.5) / (2 * Math.tan(camera.fov * Math.PI / 360) * dist) * rect.height;
    if (Math.hypot(clientX - sx, clientY - sy) > Math.max(30, r)) return false;
    startHop(); return true;
  }

  /** Read-only snapshot for tests and previews. */
  const status = () => ({ mode, held, x, z, speed: speed.x, sit: sit.x, lie: lie.x, bow: bow.x, floor, near, far,
    level: level.x, cycle });

  return { update, poke, command, status, root };
}
