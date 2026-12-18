// ORION's tablet: a hand-held slab of dark glass with the owner's dashboard picture (ui/assets/tablet.webp) lit on it.
//
// It is its own thing, held, not a part of the body, and it is held the way a prop is held in a game: the prop has
// ONE place, and the hands that hold it are put on it (inverse kinematics), instead of the prop chasing two hands that
// each move on their own. The texting clip was recorded with a phone: its two hands drift apart and together by
// centimetres, which no rigid tablet can follow. Following them (the first two versions of this file) either tilted
// and shook the tablet, or kept it steady while the fingers slid through it (measured 26 Nov 2026: a finger through
// the glass in 32% of frames).
//
//   the grip        Each hand remembers how the tablet sits in it: where its middle is and how it is turned, in that
//                   hand's own space (learned from the clip while both hands hold it: across the tops of the curled
//                   first fingers, under the thumbs, level, its screen tipped up to his face by PITCH). The glass
//                   RESTS on the hand: its underside is kept on the highest point of that hand's first and second
//                   fingers, and when a finger curls upward the grip gives way at once (down again only slowly), so
//                   a finger does not come up through it.
//   where it is     Each hand that holds it says where the tablet is from its grip (as the clip moves that hand); the
//                   tablet goes where the holding hands say, the stiller hand counting for more. Its tilt may differ
//                   from level only by TILT, and it follows a little late (it has weight).
//   who holds it    A hand holds it until the clip takes that hand well away from it (a broad scroll, a tap from
//                   above): then it has let go, the tablet stays in the other hand and moves with that hand, and the
//                   free hand does what the clip has it do. When it comes back it takes hold again.
//   the hands       A hand that holds the tablet is put ON it: its wrist is moved to where its grip has the tablet
//                   now and turned with it (the upper arm and forearm are turned to reach, the elbow keeping its
//                   plane). The fingers still move as the clip moves them (the thumbs type), but the hand no longer
//                   slides under or through the glass.
//   when it shows   Only while he is meant to hold it AND his hands are really up and together; the clip begins and
//                   ends with his arms at his sides, and a tablet in the air between two lowered hands would be wrong.
//
// The picture is on both faces, each the right way round for whoever looks at it: ORION reads the screen, and the
// owner, who mostly sees the tablet from behind and below, can read the back. It is a hologram's tablet.
import * as THREE from 'three';

const WIDTH = 0.178, ASPECT = 1.506, HEIGHT = WIDTH / ASPECT, THICK = 0.006;     // metres: a small tablet, the picture's own proportions
const FINGER = 0.007;                            // metres from the middle of a finger joint to the skin over it, where the tablet rests
const FORWARD = 0.038;                           // metres its middle lies beyond the middle of his first fingers, away from him: he
//                                                  holds it by its near edge, at the two corners, thumbs on the glass and fingers
//                                                  behind it. (Centred over his fists, as it first was, its near half had to pass
//                                                  through the curled fingers and the ball of the thumb: his hands are closed as
//                                                  round a phone, and nothing flat fits inside a fist.)
const PITCH = 0.42;                              // radians (24 degrees): how far its far edge is raised, the screen tipped to his face
const YAW = 0.2, YAW_SLOW = 0.6;                 // radians the level it is learned at may turn with the line between his hands, and how slowly
const TILT = 0.08;                               // radians (4.6 degrees): the most it leans away from that level in the hand that holds it
const WEIGHT = 0.09;                             // seconds: how late the tablet follows the hands that hold it (its heaviness)
const LEARN = 0.8;                               // seconds over which a hand's grip settles while both hands hold steady
const GIVE = 0.05;                               // seconds for a grip to give way to a finger that comes up under the glass
const STILL = 0.16;                              // metres a second: a hand moving faster than this counts for less in where the tablet is
const AWAY = [0.055, 0.105];                     // metres: a hand whose grip is this far from the tablet starts to let go / has let go
const TAKE = 0.1;                                // seconds for a hand to take hold or let go

const smooth = THREE.MathUtils.smoothstep, clamp = THREE.MathUtils.clamp;

export function createTablet() {
  const group = new THREE.Group(); group.visible = false;
  const picture = new THREE.TextureLoader().load('/assets/tablet.webp');
  picture.colorSpace = THREE.SRGBColorSpace; picture.anisotropy = 4;
  const glass = new THREE.Mesh(new THREE.BoxGeometry(WIDTH * 1.03, HEIGHT * 1.04, THICK),
    new THREE.MeshBasicMaterial({ color: 0x020a12, transparent: true, opacity: 0 }));
  const rim = new THREE.LineSegments(new THREE.EdgesGeometry(glass.geometry),
    new THREE.LineBasicMaterial({ color: 0x58c8ff, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false }));
  const face = (side, dim) => {
    const m = new THREE.Mesh(new THREE.PlaneGeometry(WIDTH, HEIGHT),
      new THREE.MeshBasicMaterial({ map: picture, color: new THREE.Color(dim, dim * 1.05, dim * 1.1), transparent: true, opacity: 0, depthWrite: false, toneMapped: false }));
    m.position.z = side * (THICK / 2 + 0.0008); if (side < 0) m.rotation.y = Math.PI;      // the back face is turned to its own viewer
    m.renderOrder = 6; return m;
  };
  const front = face(1, 0.75), back = face(-1, 0.6);
  glass.renderOrder = 5; rim.renderOrder = 6;
  group.add(glass, rim, front, back);

  const V = () => new THREE.Vector3(), Q = () => new THREE.Quaternion();
  // per hand, all in the body's own space: the wrist as the clip has it (p, q), the grip (off: the tablet in the
  // hand's space), where that grip puts the tablet now (at), and how far the hand is holding it (hold, 0..1)
  const hand = Object.fromEntries(['L', 'R'].map(s => [s, { p: V(), q: Q(), was: V(), speed: 0, off: { p: V(), q: Q() }, at: { p: V(), q: Q() }, hold: 0, slip: 0 }]));
  const P = { i1L: V(), i2L: V(), i1R: V(), i2R: V() };
  // the points of each hand the glass rests on: the joints of its first finger and that finger's tip, and the second finger's first two joints
  const REST = ['index1', 'index2', 'index3', 'middle1', 'middle2'], rest = { L: REST.map(V).concat([V()]), R: REST.map(V).concat([V()]) }, top = { L: V(), R: V() };
  // ... and the thumb that lies on it: its last two joints and its tip
  const press = { L: [V(), V(), V()], R: [V(), V(), V()] };
  const x = V(), y = V(), z = V(), c = V(), tp = V(), tq = Q(), m4 = new THREE.Matrix4(), rootQ = Q(), gp = V(), level = Q();
  const _v = V(), _w = V(), _q = Q(), _r = Q(), ID = Q();
  let shown = 0, learned = 0, placed = false, settled = 0, yaw = 0;

  /**
   * The clip's own grip this frame: where the tablet would lie across both hands' first fingers (gp), and the level
   * it is learned at (level): its long side horizontal, tipped to his face by PITCH, turned with the line between his
   * hands (slowly, and no further than YAW). In the body's space he faces +z and his left hand is at +x.
   */
  function grip(dt) {
    x.copy(P.i1L).add(P.i2L).sub(P.i1R).sub(P.i2R);                               // from his right hand to his left
    const want = clamp(Math.atan2(-x.z, x.x), -YAW, YAW);
    yaw = !placed ? want : yaw + (want - yaw) * (dt === 0 ? 0 : 1 - Math.exp(-dt / YAW_SLOW));
    const cy = Math.cos(yaw), sy = Math.sin(yaw), cp = Math.cos(PITCH), sp = Math.sin(PITCH);
    x.set(-cy, 0, sy);                                                              // as he reads it, the picture's right is on his right
    y.set(sy * cp, sp, cy * cp);                                                    // its far edge: away from him, raised
    z.crossVectors(x, y);                                                           // the screen: up and back, to his face
    level.setFromRotationMatrix(m4.makeBasis(x, y, z));
    c.copy(P.i1L).add(P.i2L).add(P.i1R).add(P.i2R).multiplyScalar(0.25);
    gp.copy(c).addScaledVector(y, FORWARD);
    // for each hand, the tablet's middle as that hand has it: there, and as high (along the screen's own direction) as
    // the highest point of that hand's fingers, the skin over it, and half its thickness
    for (const s of ['L', 'R']) {
      // (only what is under the glass counts: fingertips curled back past its near edge are not under it)
      let high = -9;
      for (const q of rest[s]) { _v.copy(q).sub(gp); if (Math.abs(_v.dot(x)) < WIDTH / 2 + 0.012 && Math.abs(_v.dot(y)) < HEIGHT / 2 + 0.006) high = Math.max(high, q.dot(z)); }
      if (high < -8) high = rest[s][0].dot(z);
      // the thumb comes down on the glass from above: where there is not room for the glass between the fingers and
      // the thumb, it lies half way between them
      let low = 9;
      for (const q of press[s]) { _v.copy(q).sub(gp); if (Math.abs(_v.dot(x)) < WIDTH / 2 + 0.012 && Math.abs(_v.dot(y)) < HEIGHT / 2 + 0.006) low = Math.min(low, q.dot(z)); }
      const height = Math.min(high + FINGER + THICK / 2, Math.max(low - THICK / 2 - 0.002, (high + low) / 2));
      top[s].copy(gp).addScaledVector(z, height - gp.dot(z));
    }
  }

  // ---- putting a hand on the tablet: the arm turned so the wrist is at `to`, the hand turned to `turn` ----
  const S = V(), E = V(), W = V(), n = V(), ra = V(), rb = V(), bend = Q(), swing = Q(), Qc = Q(), Qu = Q(), Qf = Q();
  function reach(root, B, s, to, turn) {
    const up = B[`upperarm.${s}`], fo = B[`forearm.${s}`], ha = B[`hand.${s}`];
    if (!up || !fo || !up.parent) return;
    const local = (bone, v) => root.worldToLocal(bone.getWorldPosition(v)), turnOf = (bone, q) => bone.getWorldQuaternion(q).premultiply(rootQ);
    local(up, S); local(fo, E); local(ha, W);
    turnOf(up.parent, Qc); turnOf(up, Qu); turnOf(fo, Qf);
    const a = E.distanceTo(S), b = W.distanceTo(E), d0 = W.distanceTo(S), d1 = clamp(to.distanceTo(S), Math.abs(a - b) + 1e-3, a + b - 1e-3);
    // the elbow opens or closes until the wrist is as far from the shoulder as it has to be (in the plane the arm is in)
    const inner = d => Math.acos(clamp((a * a + b * b - d * d) / (2 * a * b), -1, 1));
    n.crossVectors(ra.copy(S).sub(E), rb.copy(W).sub(E));
    if (n.lengthSq() < 1e-10) n.set(0, 0, 1); else n.normalize();
    bend.setFromAxisAngle(n, inner(d1) - inner(d0));
    W.sub(E).applyQuaternion(bend).add(E);
    // ... and the whole arm swings about the shoulder until the wrist is there
    swing.setFromUnitVectors(ra.copy(W).sub(S).normalize(), rb.copy(to).sub(S).normalize());
    Qu.premultiply(swing); Qf.premultiply(bend).premultiply(swing);
    up.quaternion.copy(Qc).invert().multiply(Qu);
    fo.quaternion.copy(Qu).invert().multiply(Qf);
    ha.quaternion.copy(Qf).invert().multiply(turn);
  }

  /**
   * Hold the tablet. root = the body's root group (the tablet is its child), B = its bones, posed by the clip for
   * this frame and with their world matrices up to date; want = 0..1 whether he should be holding it, formed = 0..1
   * how far the body itself has formed. The arms of the hands that hold it are turned here: the caller updates the
   * skeleton afterwards.
   */
  function update(dt, root, B, want, formed = 1) {
    if (!B['hand.L'] || !B['hand.R'] || !B['index1.L'] || !B['index2.L'] || !B['index1.R'] || !B['index2.R']) return;
    const local = (bone, v) => root.worldToLocal(bone.getWorldPosition(v));
    root.getWorldQuaternion(rootQ).invert();
    for (const s of ['L', 'R']) {
      const h = hand[s];
      local(B[`hand.${s}`], h.p); B[`hand.${s}`].getWorldQuaternion(h.q).premultiply(rootQ);
      if (dt > 0) { h.speed += (h.p.distanceTo(h.was) / dt - h.speed) * (1 - Math.exp(-dt * 10)); h.was.copy(h.p); }      // dt 0: a frozen frame, nothing has moved
      local(B[`index1.${s}`], P[`i1${s}`]); local(B[`index2.${s}`], P[`i2${s}`]);
      REST.forEach((n, k) => { if (B[`${n}.${s}`]) local(B[`${n}.${s}`], rest[s][k]); else rest[s][k].copy(P[`i1${s}`]); });
      rest[s][REST.length].copy(rest[s][2]).multiplyScalar(1.8).addScaledVector(rest[s][1], -0.8);        // the first finger's tip, beyond its last joint
      const th = press[s];
      if (B[`thumb2.${s}`] && B[`thumb3.${s}`]) { local(B[`thumb2.${s}`], th[0]); local(B[`thumb3.${s}`], th[1]); th[2].copy(th[1]).multiplyScalar(1.8).addScaledVector(th[0], -0.8); }
      else for (const q of th) q.set(0, 9, 0);
    }
    const apart = hand.L.p.distanceTo(hand.R.p), up = smooth(Math.min(hand.L.p.y, hand.R.p.y), 1.08, 1.2);
    // It appears only once both hands have come together and stopped (a quarter of a second in the grip): shown while
    // they were still closing, it lay at whatever angle the half-made grip gave. Once shown it stays until they part.
    const together = up > 0.9 && apart < 0.32 && hand.L.speed < 0.3 && hand.R.speed < 0.3;
    settled = together ? settled + dt : shown > 0.5 ? settled : 0;
    const held = settled > 0.25 || shown > 0.5 ? want * formed * up * (1 - smooth(apart, 0.36, 0.5)) : 0;
    shown += (held - shown) * (dt === 0 ? 1 : 1 - Math.exp(-dt * (held > shown ? 5 : 9)));
    group.visible = shown > 0.01;
    if (!group.visible) { learned = 0; placed = false; hand.L.hold = hand.R.hold = 0; if (!together) settled = 0; return; }
    grip(dt);
    // Each hand learns how the tablet sits in it, from the clip. Along the glass and in its turn: while both hands hold
    // it and are steady. In its height over the fingers: all the time that hand holds it, at once when a finger comes
    // up under the glass and slowly when the fingers sink away from it.
    const first = learned === 0, steady = hand.L.speed < STILL && hand.R.speed < STILL && apart < 0.34 && (first || (hand.L.hold > 0.9 && hand.R.hold > 0.9));
    for (const s of ['L', 'R']) {
      const h = hand[s];
      _q.copy(h.q).invert();
      if (first) { h.off.p.copy(top[s]).sub(h.p).applyQuaternion(_q); h.off.q.copy(_q).multiply(level); continue; }
      if (dt === 0 || h.hold < 0.9) continue;
      const slow = 1 - Math.exp(-dt / LEARN);
      _v.copy(h.off.p).applyQuaternion(h.q).add(h.p).sub(top[s]).negate();          // from where the grip has the tablet to where the fingers want it
      const rise = _v.dot(z);
      _w.copy(z).multiplyScalar(rise * (rise > 0 ? 1 - Math.exp(-dt / GIVE) : slow));
      if (steady) _w.add(_v.addScaledVector(z, -rise).multiplyScalar(slow));
      h.off.p.add(_w.applyQuaternion(_q));
      if (steady) h.off.q.slerp(_r.copy(_q).multiply(level), slow);
    }
    if (first || steady) learned += dt || 1e-3;
    // where each hand's grip puts the tablet now; a hand whose grip has left the tablet has let go of it
    for (const s of ['L', 'R']) {
      const h = hand[s];
      h.at.p.copy(h.off.p).applyQuaternion(h.q).add(h.p); h.at.q.copy(h.q).multiply(h.off.q);
      h.slip = placed ? h.at.p.distanceTo(group.position) : 0;
      const holds = 1 - smooth(h.slip, AWAY[0], AWAY[1]);
      h.hold = !placed ? 1 : h.hold + (holds - h.hold) * (dt === 0 ? 0 : 1 - Math.exp(-dt / TAKE));
    }
    const wL = hand.L.hold / (1 + (hand.L.speed / STILL) ** 2) + 1e-4, wR = hand.R.hold / (1 + (hand.R.speed / STILL) ** 2) + 1e-4, share = wR / (wL + wR);
    tp.copy(hand.L.at.p).lerp(hand.R.at.p, share);
    // its tilt: as the holding hands have it, but never more than TILT from the level
    tq.copy(hand.L.at.q).slerp(hand.R.at.q, share);
    _q.copy(level).invert().multiply(tq); if (_q.w < 0) _q.set(-_q.x, -_q.y, -_q.z, -_q.w);
    const lean = 2 * Math.acos(clamp(_q.w, -1, 1));
    tq.copy(level).multiply(lean > TILT ? _r.copy(ID).slerp(_q, TILT / lean) : _q);
    const k = !placed ? 1 : dt === 0 ? 0 : 1 - Math.exp(-dt / WEIGHT);
    group.position.lerp(tp, k); group.quaternion.slerp(tq, k); placed = true;
    group.scale.setScalar(0.8 + 0.2 * shown); group.updateMatrix();
    // the hands that hold it are put on it
    for (const s of ['L', 'R']) {
      const h = hand[s], on = smooth(h.hold, 0, 1) * smooth(shown, 0.2, 1);
      if (on < 0.002) continue;
      _r.copy(h.off.q).invert().premultiply(group.quaternion);                       // the hand, turned as its grip has it on the tablet
      _v.copy(h.off.p).applyQuaternion(_r).negate().add(group.position);             // ... and its wrist there
      reach(root, B, s, _w.copy(h.p).lerp(_v, on), _q.copy(h.q).slerp(_r, on));
    }
    glass.material.opacity = 0.82 * shown; rim.material.opacity = 0.9 * shown;
    front.material.opacity = back.material.opacity = shown;
  }
  return {
    group, update, get shown() { return shown; },
    /** For the checks: where it is, in the body's own space (metres). */
    get at() { return group.position.toArray(); },
    /** For the checks: [roll, pitch] in degrees: how far its long side dips to one hand, how far its far edge is raised. */
    get tilt() { const e = group.matrix.elements, k = group.scale.x || 1; return [Math.asin(clamp(e[1] / k, -1, 1)) * 180 / Math.PI, Math.asin(clamp(e[5] / k, -1, 1)) * 180 / Math.PI]; },
    /** For the checks: its place and turn in the world (a 4x4 matrix, column by column) and its half sizes (metres). */
    get box() { group.updateWorldMatrix(true, false); return { matrix: group.matrixWorld.toArray(), half: [WIDTH * 1.03 / 2, HEIGHT * 1.04 / 2, THICK / 2] }; },
    /** For the checks: how far each hand holds it (0..1), and how far the clip alone would have that hand's grip from the tablet (metres). */
    get hands() { return { L: { hold: hand.L.hold, slip: hand.L.slip }, R: { hold: hand.R.hold, slip: hand.R.slip } }; },
  };
}
