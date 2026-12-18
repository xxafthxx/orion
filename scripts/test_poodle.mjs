// Exercise Aria's real animation and Three.js scene graph without requiring a desktop or WebGL.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const moduleURL = source => `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`;
const threeURL = moduleURL(await readFile(new URL('../ui/vendor/three/three.module.min.js', import.meta.url), 'utf8'));
const THREE = await import(threeURL);
const source = await readFile(new URL('../ui/js/poodle.js', import.meta.url), 'utf8');
const { createPoodle } = await import(moduleURL(source.replace("from 'three'", `from '${threeURL}'`)));
globalThis.localStorage = { getItem: () => null, setItem() {} };

let seed = 12345;
const reseed = s => { seed = s; };
Math.random = () => ((seed = (1664525 * seed + 1013904223) >>> 0) / 4294967296);

function makeDog() {
  return createPoodle(new THREE.Scene(), {
    makeConstellation: () => ({ group: new THREE.Group(), U: Object.fromEntries(
      ['uTime', 'uPx', 'uScale', 'uAudio', 'uColor', 'uAccent', 'uGain'].map(k => [k,
        { value: k === 'uColor' || k === 'uAccent' ? new THREE.Color() : 0 }])) }),
    spriteMat: color => new THREE.SpriteMaterial({ color }),
  });
}
function makeView() {
  const camera = new THREE.PerspectiveCamera(40, 1.6, 0.1, 100);
  camera.position.set(0, 0, 5.6); camera.updateMatrixWorld(); camera.updateProjectionMatrix();
  const halfH = Math.tan(20 * Math.PI / 180) * 5.6;
  return { color: new THREE.Color('cyan'), accent: new THREE.Color('orange'), audio: 0.2, state: 'idle', px: 1,
    halfW: halfH * 1.6, halfH, camZ: 5.6, camera, pointer: null };
}
const S = () => 0.78;
const paws = dog => { const p = []; dog.root.traverse(o => { if (o.name === 'paw') p.push(o); }); return p; };
const contact = (dog, name) => dog.root.getObjectByName(name).getObjectByName('paw').userData.contact;
/** Pointer position (NDC) right over the dog's body. */
function pointerOver(dog, camera) {
  const c = new THREE.Vector3(0, 0.5, 0); dog.root.updateMatrixWorld(true); dog.root.localToWorld(c); c.project(camera);
  return { x: c.x, y: c.y };
}

const LEGS = ['front-left', 'front-right', 'hind-left', 'hind-right'];
/** Records the order in which paws touch down, tagged with the gait level at that moment. */
function footfalls() {
  const was = {}, log = [];
  return {
    log,
    note(dog) {
      const { level } = dog.status();
      for (const name of LEGS) {
        const now = contact(dog, name);
        if (now && was[name] === false) log.push({ name, level });
        was[name] = now;
      }
    },
  };
}
/** True when `seq` repeats `cycle` (in some rotation) for at least `need` touchdowns in a row. */
function follows(seq, cycle, need) {
  let best = 0, run = 0;
  for (let i = 1; i < seq.length; i++) {
    run = cycle[(cycle.indexOf(seq[i - 1]) + 1) % cycle.length] === seq[i] ? run + 1 : 0;
    best = Math.max(best, run);
  }
  return best + 1 >= need;
}

/** Checks that hold on every frame: finite, level paws on the floor, upright hocks standing still, and the floor bounds. */
function frameChecks(dog, view) {
  dog.root.updateMatrixWorld(true);
  const st = dog.status();
  for (const paw of paws(dog)) {
    const up = new THREE.Vector3(0, 1, 0).applyQuaternion(paw.getWorldQuaternion(new THREE.Quaternion()));
    // In the air the wrist and hock fold and the paw tips with them; on the floor it rests flat.
    if (paw.userData.contact) assert.ok(up.y > 0.9999, 'paws on the floor rest flat');
    const hock = paw.parent;
    if (hock.name === 'hock' && st.sit < 0.001 && paw.userData.contact && Math.abs(st.speed) < 1e-4) {
      const heel = hock.getWorldPosition(new THREE.Vector3()), toe = paw.getWorldPosition(new THREE.Vector3());
      assert.ok(Math.hypot(heel.x - toe.x, heel.z - toe.z) < 2e-4, 'standing rear hock stays upright');
      assert.ok(Math.abs(heel.y - toe.y - 0.145 * S()) < 2e-4, 'rear hock keeps its length');
    }
  }
  assert.ok(st.z >= st.far - 0.051 && st.z <= st.near + 0.051, `stays between the far and near floor limits (${st.z})`);
  const xr = Math.max(0.15, view.halfW * (view.camZ - st.z) / view.camZ * 0.86 - 0.45 * S()) * 1.081;
  assert.ok(Math.abs(st.x) <= xr, 'stays inside the visible floor');
}

function pose(dog) {
  const values = [], rotations = [];
  dog.root.traverse(o => {
    rotations.push(o.quaternion.clone());
    assert.ok(o.quaternion.toArray().every(Number.isFinite), 'all joint rotations remain finite');
    for (const v of [...o.position, ...o.scale]) { assert.ok(Number.isFinite(v), 'all poses remain finite'); values.push(v); }
  });
  return { values, rotations };
}

/** Scripted run: walking, sit, lie, stand, hop, hope, play (chase without pointer). */
function scripted(fps) {
  reseed(12345);
  const dog = makeDog(), view = makeView();
  reseed(12345);                                  // Three.js consumes random values for object IDs
  const snapshots = [];
  let previous, maxJump = 0, jumpAt = 0, supportSamples = 0, mismatched = 0, seated, lying, hopStart, hopeX;
  let maxSpeed = 0, maxBow = 0, maxRunJump = 0, flightFrames = 0, maxFlex = 0;
  const steps = footfalls();
  for (let frame = 0; frame < fps * 58; frame++) {
    const t = frame / fps;
    if (frame === 0) dog.command('walk');
    if (frame === fps * 8) dog.command('sit');
    if (frame === fps * 14) dog.command('lie');
    if (frame === fps * 24) dog.command('walk');
    if (frame === fps * 30) { hopStart = dog.root.getObjectByName('body').position.y; dog.command('hop'); }
    if (frame === fps * 33) { dog.command('hide'); dog.command('hope'); assert.ok(dog.root.visible); }
    if (frame === fps * 40) dog.command('play');
    view.state = t >= 29 && t < 33 ? 'listening' : 'idle';
    dog.update(1 / fps, t, view);
    frameChecks(dog, view);
    const st = dog.status(), body = dog.root.getObjectByName('body');
    steps.note(dog);
    if (t > 3 && t < 7.5 && Math.abs(st.speed) > 0.2) {
      const supporting = paws(dog).filter(p => p.userData.contact);
      assert.ok(supporting.length >= 2, 'walk keeps at least two supporting paws');
      for (const paw of supporting) {
        assert.ok(paw.getWorldPosition(new THREE.Vector3()).distanceTo(paw.userData.target) < 0.02,
          'support paws follow ground contacts');
      }
      supportSamples++;
      if (supporting.length >= 3) mismatched++;            // here: frames with three paws down, as in a real walk
    }
    if (t > 41 && st.level > 1.9 && st.mode === 'chase') {
      if (paws(dog).every(p => !p.userData.contact)) flightFrames++;
      maxFlex = Math.max(maxFlex, Math.abs(dog.root.getObjectByName('rear').rotation.z));
    }
    const ground = dog.root.position.y + 0.03 * S();
    if (frame === Math.round(fps * 13.6)) {
      assert.ok(st.sit > 0.98 && body.rotation.z > 0.6, 'sits upright on command');
      seated = paws(dog).map(p => p.getWorldPosition(new THREE.Vector3()));
    }
    if (frame > Math.round(fps * 13.6) && frame < fps * 14) paws(dog).forEach((paw, i) => {
      const at = paw.getWorldPosition(new THREE.Vector3());
      assert.ok(Math.abs(at.y - ground) < 0.001, `seated paws rest on the floor (${(at.y - ground).toFixed(4)})`);
      assert.ok(at.distanceTo(seated[i]) < 0.001, 'breathing does not slide seated paws');
    });
    if (frame === fps * 22) {
      assert.ok(st.lie > 0.98, 'lies down on command');
      assert.ok(Math.abs(body.rotation.z) < 0.1 && body.position.y < -0.25, 'lying levels the body low to the floor');
      lying = paws(dog).map(p => p.getWorldPosition(new THREE.Vector3()));
      for (const name of ['front-left', 'front-right']) {
        const paw = dog.root.worldToLocal(dog.root.getObjectByName(name).getObjectByName('paw')
          .getWorldPosition(new THREE.Vector3()));
        assert.ok(paw.x > 0.4, 'lying forepaws stretch out in front');
      }
    }
    if (frame > fps * 22 && frame < fps * 23) paws(dog).forEach((paw, i) => {
      const at = paw.getWorldPosition(new THREE.Vector3());
      assert.ok(Math.abs(at.y - ground) < 0.001, 'lying paws rest on the floor');
      assert.ok(at.distanceTo(lying[i]) < 0.001, 'breathing does not slide lying paws');
    });
    if (frame === fps * 28) assert.ok(st.sit < 0.02 && st.lie < 0.02 && Math.abs(st.speed) > 0.05, 'walk gets her up again');
    if (frame === Math.round(fps * 30.4)) assert.ok(body.position.y > hopStart + 0.15, 'hop lifts the body');
    if (frame === fps * 32) assert.ok(Math.abs(body.position.y - hopStart) < 0.03, 'hop settles');
    if (frame === fps * 37) hopeX = st.x;
    if (frame === fps * 39) {
      assert.ok(Math.abs(st.x - hopeX) < 0.001, 'hope holds still after settling');
      assert.ok(body.rotation.z > 0.6, 'hope sits upright');
      assert.ok(dog.root.getObjectByName('head').rotation.z > 0.5, 'hope looks upward');
    }
    if (t > 40 && t < 41.1) assert.ok(st.mode === 'bow', 'play starts by getting up for a play bow');
    if (t > 40) maxBow = Math.max(maxBow, st.bow);
    if (t > 41) maxSpeed = Math.max(maxSpeed, Math.abs(st.speed));
    const now = pose(dog);
    if (previous) {
      // Measure actual rotation, independent of Euler angle wrapping and axis decomposition.
      const jump = Math.max(...now.values.map((v, i) => Math.abs(v - previous.values[i])),
        ...now.rotations.map((q, i) => q.angleTo(previous.rotations[i])));
      // A trot or gallop swings the legs far faster than a walk; those frames get their own, still strict, limit.
      if (dog.status().mode === 'chase' || dog.status().level > 0.6) maxRunJump = Math.max(maxRunJump, jump);
      else if (jump > maxJump) {
        maxJump = jump; jumpAt = `${t.toFixed(3)}s (${dog.status().mode})`;
        const turns = now.rotations.map((q, i) => q.angleTo(previous.rotations[i]));
        let i = 0, k = 0; dog.root.traverse(o => { if (k++ === turns.indexOf(Math.max(...turns))) jumpAt += ` ${o.name || o.parent.name}`; });
      }
    }
    previous = now;
    if ((frame + 1) % fps === 0) snapshots.push([...now.values, ...now.rotations.flatMap(q => q.toArray())]);
  }
  // Walking and standing: at most 14 rad/s (the real poodle's forefoot folds about that fast mid-swing).
  assert.ok(maxJump < 14 / fps + 0.02, `no abrupt pose jumps at ${fps} fps: ${maxJump} at ${jumpAt}`);
  // Galloping legs sweep about 1.2-1.5 rad between reference frames 0.05 s apart (24-30 rad/s), so running
  // frames get a rate limit of 30 rad/s instead of the walking limit.
  assert.ok(maxRunJump < 30 / fps + 0.02, `no abrupt pose jumps while running at ${fps} fps: ${maxRunJump}`);
  assert.ok(supportSamples > 0 && mismatched > supportSamples * 0.3,
    `the walk often stands on three paws (${mismatched}/${supportSamples})`);
  const walkSteps = steps.log.filter(s => s.level < 0.05).map(s => s.name);
  assert.ok(follows(walkSteps, ['hind-left', 'front-left', 'hind-right', 'front-right'], 8),
    `walk footfalls go left hind, left fore, right hind, right fore (${walkSteps.slice(0, 12).join(' ')})`);
  const gallopSteps = steps.log.filter(s => s.level > 1.9).map(s => s.name);
  // Gallop bursts in a small arena are short and start and end in gait changes: ask for 1.5 clean strides.
  assert.ok(follows(gallopSteps, ['hind-left', 'hind-right', 'front-right', 'front-left'], 6),
    `gallop footfalls go round: left hind, right hind, right fore, left fore (${gallopSteps.slice(0, 12).join(' ')})`);
  assert.ok(flightFrames > 0, 'the gallop has moments with all four paws off the floor');
  assert.ok(maxFlex > 0.1, `the back arches and stretches at a gallop (${maxFlex.toFixed(2)})`);
  assert.ok(maxBow > 0.6, `play bow drops the chest (${maxBow})`);
  assert.ok(maxSpeed > 1.3, `play gallops (${maxSpeed.toFixed(2)})`);
  dog.command('hide'); assert.equal(dog.root.visible, false);
  dog.command('show'); assert.equal(dog.root.visible, true);
  return snapshots;
}
const reference = scripted(60);
for (const fps of [30, 120]) {
  const result = scripted(fps);
  for (let i = 0; i < reference.length; i++) {
    assert.ok(result[i].every((v, j) => Math.abs(v - reference[i][j]) < 1e-8), `same motion at ${fps} fps, second ${i + 1}`);
  }
}

// Left alone she wanders near and far, and sits and lies down on her own now and then.
{
  reseed(99); const dog = makeDog(), view = makeView(); reseed(99);
  const seen = new Set(); let zMin = Infinity, zMax = -Infinity, previous, maxJump = 0, trotFrames = 0, paired = 0;
  let slide = 0, poseSlide = 0, worstContact = 0, bodyPop = 0, lastYaw = dog.root.rotation.y, lastBody = [];
  const arcSteps = [], lifted = {}, was = {}, prevAt = {};
  for (let frame = 0; frame < 60 * 400; frame++) {
    dog.update(1 / 60, frame / 60, view);
    if (frame % 6 === 0) frameChecks(dog, view);
    const st = dog.status();
    dog.root.updateMatrixWorld(true);
    const yawRate = (dog.root.rotation.y - lastYaw) * 60; lastYaw = dog.root.rotation.y;
    const bodyY = dog.root.getObjectByName('body').position.y;
    // A pop shows as a spike in the body's vertical acceleration (second difference between frames).
    if (lastBody.length === 2) bodyPop = Math.max(bodyPop, Math.abs(bodyY - 2 * lastBody[1] + lastBody[0]));
    lastBody = [lastBody[1] ?? bodyY, bodyY];
    for (const name of LEGS) {
      const paw = dog.root.getObjectByName(name).getObjectByName('paw'), down = paw.userData.contact;
      const at = paw.getWorldPosition(new THREE.Vector3());
      if (down) worstContact = Math.max(worstContact, at.distanceTo(paw.userData.target));
      if (down && prevAt[name]) {                  // a planted paw should not move over the floor
        const moved = Math.hypot(at.x - prevAt[name].x, at.z - prevAt[name].z);
        slide += moved; if (st.sit > 0.01 || st.lie > 0.01 || st.bow > 0.01) poseSlide += moved;
      }
      if (!down && was[name] !== false) lifted[name] = at.clone();
      if (down && was[name] === false && lifted[name] && Math.abs(yawRate) > 0.6 && Math.abs(st.speed) > 0.1
        && st.level < 0.5) arcSteps.push(at.distanceTo(lifted[name]));
      was[name] = down; prevAt[name] = down ? at : null;
    }
    seen.add(st.mode); zMin = Math.min(zMin, st.z); zMax = Math.max(zMax, st.z);
    if (Math.abs(st.level - 1) < 0.12 && Math.abs(st.speed) > 0.6) {
      trotFrames++;
      if (contact(dog, 'front-left') === contact(dog, 'hind-right')
        && contact(dog, 'front-right') === contact(dog, 'hind-left')) paired++;
    }
    if (st.lie > 0.98) seen.add('lying'); if (st.sit > 0.98) seen.add('sitting');
    const now = pose(dog);
    if (previous) maxJump = Math.max(maxJump, ...now.rotations.map((q, i) => q.angleTo(previous.rotations[i])));
    previous = now;
  }
  for (const m of ['wander', 'idle', 'sitting', 'lying']) assert.ok(seen.has(m), `on her own she ends up ${m}`);
  assert.ok(!seen.has('chase'), 'never chases without a pointer or a play command');
  assert.ok(zMax - zMin > 1.2, `walks into the foreground and background (z ${zMin.toFixed(2)}..${zMax.toFixed(2)})`);
  assert.ok(maxJump < 0.4, `autonomous motion stays smooth (${maxJump})`);
  // Sitting is a tuck sit (the hind paws step in first), lying walks the forepaws out, a bow bounces them forward:
  // planted paws no longer slide over the floor (the previous rig slid them about 17 units in this run).
  assert.ok(poseSlide < 2, `paws do not slide while she sits, lies or bows (${poseSlide.toFixed(2)})`);
  assert.ok(slide < 8, `planted paws hardly slide at all (${slide.toFixed(2)})`);
  assert.ok(worstContact < 0.045, `planted paws stay within reach of their legs (${worstContact.toFixed(3)})`);
  // (The previous rig's breathing switched rhythm as she dozed off: 0.013 in this run.)
  assert.ok(bodyPop < 0.006, `the body never jolts between frames (${bodyPop.toFixed(4)})`);
  // Walking a turn is a few long strides, not a patter (the previous rig: median 0.18, a tenth under 0.12).
  arcSteps.sort((a, b) => a - b);
  const median = arcSteps[arcSteps.length >> 1], p10 = arcSteps[Math.floor(arcSteps.length * 0.1)];
  assert.ok(arcSteps.length > 50 && median > 0.25 && p10 > 0.15,
    `walking turns take full strides (${arcSteps.length} steps, median ${median?.toFixed(3)}, p10 ${p10?.toFixed(3)})`);

  console.log(`On her own for 400 s: ${[...seen].join(', ')}; depth ${zMin.toFixed(2)} to ${zMax.toFixed(2)}; `
    + `${trotFrames} trotting frames; paw slide ${slide.toFixed(2)} (poses ${poseSlide.toFixed(2)}); `
    + `walking-turn strides median ${median.toFixed(2)}; worst contact error ${worstContact.toFixed(3)}.`);
}

// Trotting trips move diagonal pairs together.
{
  reseed(31); const dog = makeDog(), view = makeView(); reseed(31);
  let trotFrames = 0, paired = 0;
  for (let frame = 0; frame < 60 * 60; frame++) {
    if (frame % (60 * 6) === 0) dog.command('trot');           // keep her on trotting trips
    dog.update(1 / 60, frame / 60, view);
    if (frame % 6 === 0) frameChecks(dog, view);
    const st = dog.status();
    if (Math.abs(st.level - 1) < 0.04 && Math.abs(st.speed) > 0.6) {
      trotFrames++;
      if (contact(dog, 'front-left') === contact(dog, 'hind-right')
        && contact(dog, 'front-right') === contact(dog, 'hind-left')) paired++;
    }
  }
  assert.ok(trotFrames > 120, `trotting trips reach a steady trot (${trotFrames} frames)`);
  // A one-frame offset between partners at each touchdown and lift-off already costs ~12% of frames at 60 fps.
  assert.ok(paired > trotFrames * 0.85, `trot moves diagonal pairs together (${paired}/${trotFrames})`);
  console.log(`Trot: ${(100 * paired / trotFrames).toFixed(0)}% of ${trotFrames} frames with diagonal pairs together.`);
}

// Turning round on the spot swings the forequarters round the hind legs, with the head leading and the body bent.
{
  reseed(5); const dog = makeDog(), view = makeView(); reseed(5);
  dog.command('walk');
  let turned = 0, frontMoved = 0, hindMoved = 0, maxLead = 0, maxBend = 0, startYaw = 0, last;
  for (let frame = 0; frame < 60 * 40; frame++) {
    const t = frame / 60;
    // Every few seconds ORION starts listening: she stops and turns to face the viewer, then walks on.
    view.state = t % 8 > 4 ? 'listening' : 'idle';
    dog.update(1 / 60, t, view);
    dog.root.updateMatrixWorld(true);
    const st = dog.status();
    const feet = LEGS.map(n => dog.root.getObjectByName(n).getObjectByName('paw').getWorldPosition(new THREE.Vector3()));
    if (last && Math.abs(st.speed) < 0.05 && st.sit < 0.01) {
      const turn = Math.abs(dog.root.rotation.y - startYaw);
      frontMoved += feet[0].distanceTo(last[0]) + feet[1].distanceTo(last[1]);
      hindMoved += feet[2].distanceTo(last[2]) + feet[3].distanceTo(last[3]);
      turned = Math.max(turned, turn);
      maxLead = Math.max(maxLead, Math.abs(dog.root.getObjectByName('neck').rotation.y));
      maxBend = Math.max(maxBend, Math.abs(dog.root.getObjectByName('rear').rotation.y));
    } else startYaw = dog.root.rotation.y;
    last = feet;
  }
  assert.ok(turned > 0.8, `she turns round to face the viewer (${turned.toFixed(2)} rad)`);
  assert.ok(hindMoved < frontMoved * 0.6, `slow turns pivot on the hind legs (front ${frontMoved.toFixed(2)}, hind ${hindMoved.toFixed(2)})`);
  assert.ok(maxLead > 0.2 && maxBend > 0.05, `the head leads and the body bends (${maxLead.toFixed(2)}, ${maxBend.toFixed(2)})`);
  console.log(`Turn: ${turned.toFixed(2)} rad on the spot; paws moved front ${frontMoved.toFixed(2)} vs hind `
    + `${hindMoved.toFixed(2)}; neck lead ${maxLead.toFixed(2)}, body bend ${maxBend.toFixed(2)} rad.`);
}

// Turning on the spot is a few deliberate steps (no shuffle), the spine curls into a C toward the inside of the turn,
// and in a tight pivot the outside foreleg crosses over in front of the inside one.
{
  let episodes = 0, worst = [0, ''], tinyMost = 0, crossings = 0, outsideLandings = 0, bend = 0, bendFrames = 0;
  let wrongWay = 0;
  for (const s of [5, 6, 7, 8, 9]) {
    reseed(s); const dog = makeDog(), view = makeView(); reseed(s);
    dog.command('walk');
    const was = {}, lifted = {}; let episode = null, lastYaw = dog.root.rotation.y;
    for (let frame = 0; frame < 60 * 48; frame++) {
      const t = frame / 60;
      view.state = t % 8 > 4 ? 'listening' : 'idle';
      dog.update(1 / 60, t, view);
      dog.root.updateMatrixWorld(true);
      const st = dog.status(), yawRate = (dog.root.rotation.y - lastYaw) * 60; lastYaw = dog.root.rotation.y;
      const still = Math.abs(st.speed) < 0.05 && st.sit < 0.01;
      if (still && !episode) episode = { from: dog.root.rotation.y, steps: [] };
      if (!still && episode) {
        const turn = Math.abs(dog.root.rotation.y - episode.from);
        if (turn > 0.6) {
          episodes++;
          tinyMost = Math.max(tinyMost, episode.steps.filter(d => d < 0.04).length);
          // The previous rig: 14 steps (5 of them tiny) for 1.4 rad, 11 for 0.7 rad.
          assert.ok(episode.steps.length <= 4 + 5 * turn,
            `a ${turn.toFixed(2)} rad turn takes few steps (${episode.steps.length})`);
          if (episode.steps.length / turn > worst[0]) {
            worst = [episode.steps.length / turn, `${episode.steps.length} steps for ${turn.toFixed(2)} rad`];
          }
        }
        episode = null;
      }
      if (still && Math.abs(yawRate) > 0.5) {
        const fore = dog.root.getObjectByName('fore').rotation.y, rear = dog.root.getObjectByName('rear').rotation.y;
        bend = Math.max(bend, Math.abs(fore - rear)); bendFrames++;
        // Positive yaw turns her toward local -z: both ends of the C curl that way (fore +, rear -).
        if (fore * yawRate < 0 || rear * yawRate > 0) wrongWay++;
      }
      for (const name of LEGS) {
        const paw = dog.root.getObjectByName(name).getObjectByName('paw'), down = paw.userData.contact;
        const at = paw.getWorldPosition(new THREE.Vector3());
        if (!down && was[name] !== false) lifted[name] = at.clone();
        if (down && was[name] === false && episode && lifted[name]) {
          episode.steps.push(at.distanceTo(lifted[name]));
          const side = name.endsWith('left') ? 1 : -1;             // local +z side
          if (name.startsWith('front') && Math.abs(yawRate) > 0.4 && side === Math.sign(yawRate)) {
            outsideLandings++;                                    // the outside foreleg touching down mid-pivot
            const other = dog.root.getObjectByName(side > 0 ? 'front-right' : 'front-left').getObjectByName('paw');
            const mine = dog.root.worldToLocal(at.clone()).z;
            const theirs = dog.root.worldToLocal(other.getWorldPosition(new THREE.Vector3())).z;
            if (-side * (mine - theirs) > 0.03) crossings++;        // landed inside of the inside foreleg
          }
        }
        was[name] = down;
      }
    }
  }
  assert.ok(episodes >= 5, `turns on the spot were exercised (${episodes})`);
  assert.ok(tinyMost <= 1, `no shuffle of tiny steps when turning on the spot (at most ${tinyMost} per turn)`);
  assert.ok(crossings >= 3 && crossings >= outsideLandings * 0.5,
    `tight pivots cross the outside foreleg over in front (${crossings} of ${outsideLandings} landings)`);
  assert.ok(bend > 0.4, `the spine curls into a C while turning (${bend.toFixed(2)} rad between fore- and hindquarters)`);
  assert.ok(wrongWay < bendFrames * 0.05, `the C curls toward the inside of the turn (${wrongWay} of ${bendFrames} frames not)`);
  console.log(`Pivots: ${episodes} turns, worst ${worst[1]}, at most ${tinyMost} tiny step per turn; `
    + `${crossings}/${outsideLandings} outside-fore landings crossed over; spine bend up to ${bend.toFixed(2)} rad.`);
}

// Hovering the pointer over her starts a chase only some of the time, and she runs toward the pointer.
{
  reseed(7); const dog = makeDog(), view = makeView(); reseed(7);
  let hovers = 0, chases = 0, wasChasing = false, closest = Infinity;
  for (let frame = 0; frame < 60 * 600; frame++) {
    const t = frame / 60;
    // Every 4 seconds, rest the pointer on her for half a second, then move it to a spot on the floor.
    const phase = t % 4;
    if (phase < 0.5) { if (frame % 240 === 0) hovers++; view.pointer = pointerOver(dog, view.camera); }
    else if (phase < 3.5) view.pointer = { x: 0.55 * Math.sign(Math.sin(t * 0.37)), y: -0.72 };
    else view.pointer = null;
    dog.update(1 / 60, t, view);
    if (frame % 6 === 0) frameChecks(dog, view);
    const st = dog.status(), chasing = st.mode === 'bow' || st.mode === 'chase';
    if (chasing && !wasChasing) chases++;
    if (st.mode === 'chase' && phase > 1.5 && phase < 3.5) {
      const ray = new THREE.Raycaster(); ray.setFromCamera(new THREE.Vector2(view.pointer.x, view.pointer.y), view.camera);
      const at = new THREE.Vector3();
      ray.ray.intersectPlane(new THREE.Plane(new THREE.Vector3(0, 1, 0), -st.floor), at);
      closest = Math.min(closest, Math.hypot(at.x - st.x, at.z - st.z));
    }
    wasChasing = chasing;
  }
  assert.ok(chases >= 2 && chases <= hovers / 3, `chases now and then, not always (${chases} of ${hovers} hovers)`);
  assert.ok(closest < 0.25, `the chase reaches the pointer (${closest.toFixed(2)})`);
  console.log(`Pointer: ${chases} chases from ${hovers} hovers; closest approach ${closest.toFixed(2)}.`);
}

// A dog that stops for ORION finishes its turn with parallel paws in the show stance.
{
  const dog = makeDog(), view = makeView(); view.state = 'listening';
  for (let frame = 0; frame < 120 * 12; frame++) dog.update(1 / 120, frame / 120, view);
  dog.root.updateMatrixWorld(true);
  for (const name of ['front-left', 'front-right', 'hind-left', 'hind-right']) {
    const paw = dog.root.getObjectByName(name).getObjectByName('paw');
    const at = dog.root.worldToLocal(paw.getWorldPosition(new THREE.Vector3()));
    const expected = new THREE.Vector3(name.startsWith('front') ? 0.25 : -0.49, 0.03, name.endsWith('left') ? 0.075 : -0.075);
    assert.ok(at.distanceTo(expected) < 0.02, `${name} settles into the stacked show stance`);
  }
  const elbow = dog.root.getObjectByName('front-left').getObjectByName('elbow').getWorldPosition(new THREE.Vector3());
  assert.ok(elbow.y - dog.root.position.y > 0.3 * S(), 'front elbow sits high beneath the chest');
}
console.log('Aria: show stance, pivoting turns with few steps, C-bend and crossover, lateral walk, diagonal trot, rotary gallop, sit, lie, play bow, hop, hope, autonomous wandering near/far, '
  + 'occasional pointer chase, smooth poses and 30/60/120 fps all pass.');
