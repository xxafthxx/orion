// Visual Lab: drives ORION's embodiment (core, humanoid, projector) by hand, with simulated events only, so the
// look and the motion can be checked without the assistant. Open /lab.html. For screenshots, the same controls
// are URL parameters: ?form=humanoid&state=greet&at=1.4&bare=1&level=0.3 ("at" freezes the behaviour clock).
import * as THREE from 'three';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { glowTexture } from './core3d.js';
import { createEmbodiment, loadClips, loadHumanoid } from './embodiment.js';
import { createProjector } from './projector.js';

const $ = id => document.getElementById(id);
const q = new URLSearchParams(location.search);
const FOV = 30, STATES = ['idle', 'thinking', 'listening', 'speaking', 'warning'];      // colour and brightness only: the body plays its idle clip in every state
if (q.get('bare')) document.body.classList.add('bare');

const canvas = $('view');
const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
const scene = new THREE.Scene(); scene.background = new THREE.Color(0x01030a);
const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 60);
const camHome = new THREE.Vector3(0, 1.36, 2.12), camLook = new THREE.Vector3(0, 1.43, 0);
const composer = new EffectComposer(renderer);
composer.addPass(new RenderPass(scene, camera));
const bloom = new UnrealBloomPass(new THREE.Vector2(256, 256), 0.45, 0.5, 0.26);
composer.addPass(bloom); composer.addPass(new OutputPass());

let W = 1, H = 1, px = 500, resScale = Number(q.get('res') || 1);
function resize() {
  W = Math.max(50, innerWidth); H = Math.max(50, innerHeight);
  renderer.setPixelRatio(Math.min(devicePixelRatio || 1, 2) * resScale);
  renderer.setSize(W, H, false); composer.setSize(W, H);
  camera.aspect = W / H; camera.updateProjectionMatrix();
  px = H * renderer.getPixelRatio() / (2 * Math.tan(FOV * Math.PI / 360));
}
addEventListener('resize', resize); resize();

// far dust, so the dark has depth
{
  const n = 500, p = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) { p[i * 3] = (Math.random() * 2 - 1) * 7; p[i * 3 + 1] = Math.random() * 4.2 - 0.2; p[i * 3 + 2] = -1.5 - Math.random() * 5; }
  const g = new THREE.BufferGeometry(); g.setAttribute('position', new THREE.BufferAttribute(p, 3));
  scene.add(new THREE.Points(g, new THREE.PointsMaterial({ color: 0x3fa8e6, size: 0.012, transparent: true, opacity: 0.5, blending: THREE.AdditiveBlending, depthWrite: false })));
}

const glow = glowTexture();
const projector = createProjector(); scene.add(projector.group);
// ?stage=0: ORION alone, no projector rings and no dust; ?bg=000000: the backdrop. For the video studio's pose
// sprites (scripts/studio_poses.py), which are laid over a scene with a screen blend, so black must be pure black.
if (q.get('stage') === '0') { projector.group.visible = false; scene.children.filter(o => o.isPoints).forEach(o => { o.visible = false; }); }
if (q.has('bg')) scene.background = new THREE.Color(`#${q.get('bg').replace(/[^0-9a-f]/gi, '').slice(0, 6)}`);
const clipSeconds = {};
let emb = null, pointer = null, level = Number(q.get('level') || 0), talking = false;
const frozen = q.has('at') ? Number(q.get('at')) : null, manual = q.get('manual') === '1';
let manualT = 0;

addEventListener('pointermove', e => { pointer = { x: e.clientX / W * 2 - 1, y: 1 - e.clientY / H * 2 }; });
document.documentElement.addEventListener('pointerleave', () => { pointer = null; });

function setForm(form, seconds = Number($('secs').value)) {
  if (!emb) return;
  emb.setForm(form, seconds); projector.pulse();
  document.querySelectorAll('#forms button').forEach(b => b.classList.toggle('on', b.dataset.form === form));
}
function setState(name) {
  if (!emb) return;
  emb.setState(name);
}

try {
  emb = createEmbodiment(await loadHumanoid(), { glow, surface: Number(q.get('surface') || 16000), lattice: q.has('lattice') ? q.get('lattice') === '1' : undefined });
  scene.add(emb.root);
  if (q.get('form') === 'humanoid') { emb.setMorph(1); emb.setForm('humanoid'); }
  if (q.has('morph')) emb.setMorph(Number(q.get('morph')));
  if (q.get('idle') !== '0') { try {
    // ?library=1: the studio's clip library as well (ui/assets/clips/library), for looking at those clips
    for (const base of q.get('library') === '1' ? ['/assets/clips', '/assets/clips/library'] : ['/assets/clips'])
      for (const n of await loadClips(emb, base)) { const c = await (await fetch(`${base}/${n}.json`)).json(); clipSeconds[n] = (c.frames - 1) / c.fps; }
    emb.base = q.get('base') || 'idle'; } catch (e) { console.warn('clips not loaded:', e.message); } }      // ?idle=0: the T-pose
  emb.loop('texting-while-standing', 3.2, 20.0, 0.8);
  if (q.get('tablet') === '1') emb.tablet = 1;      // the tablet whenever his hands are up and together
  if (q.get('state')) emb.setState(q.get('state'));
} catch (e) {
  $('note').textContent = `Could not build the embodiment: ${e.message}`; console.error(e);
}

// ---- controls ----
for (const s of STATES) {
  const b = document.createElement('button'); b.textContent = s; b.dataset.state = s; b.onclick = () => setState(s); $('states').append(b);
}
document.querySelectorAll('#forms button').forEach(b => { b.onclick = () => setForm(b.dataset.form); });
const bind = (id, fn, fmt = v => v) => { const el = $(id); const run = () => { fn(Number(el.value)); $(`${id}-v`).textContent = fmt(el.value); }; el.oninput = run; return run; };
bind('morph', v => emb?.setMorph(v), v => Number(v).toFixed(2));
bind('secs', () => {});
bind('level', v => { level = v; });
bind('density', v => emb?.setDensity(v), v => `${Math.round(v * 100)}%`);
bind('bloom', v => { bloom.strength = v; })();
bind('res', v => { resScale = v; resize(); });
$('talk').onclick = () => { talking = !talking; $('talk').classList.toggle('on', talking); if (talking) setState('speaking'); };

// ---- loop ----
const yaw = Number(q.get('yaw') || 0) * Math.PI / 180;
if (q.has('look')) { const [x, y, z] = q.get('look').split(',').map(Number); camLook.set(x, y, z); camHome.set(x, y, Number(q.get('dist') || 1)); }   // lab: close-up (?look=x,y,z&dist=0.9)
const clock = new THREE.Clock(), accent = new THREE.Color(1.0, 0.14, 0.2), color = new THREE.Color(0.08, 0.45, 1.0);
let frames = 0, last = performance.now(), fps = 0, ms = 0, simT = 0;
function frame() {
  requestAnimationFrame(frame);
  const t0 = performance.now();
  let dt = Math.min(clock.getDelta(), 0.1);
  const time = clock.elapsedTime;
  let audio = level;
  if (talking) audio = Math.max(0, 0.35 + 0.35 * Math.sin(time * 9.1) * Math.sin(time * 2.3) + 0.2 * Math.sin(time * 17.0)) * (Math.sin(time * 0.8) > -0.6 ? 1 : 0.05);
  if (emb) {
    if (frozen !== null) {
      // screenshots: run the behaviour clock straight to the requested moment, then hold it
      while (simT < frozen) { emb.update(1 / 60, simT, { audio, px, pointer: null }); simT += 1 / 60; }
      emb.update(0, simT, { audio, px, pointer: null });
    } else if (!manual) emb.update(dt, time, { audio, px, pointer });      // ?manual=1: a check steps the body itself (lab.step)
    projector.update(dt, time, { audio, color, accent, px });
    const m = emb.morph;
    if (document.activeElement !== $('morph')) { $('morph').value = m; $('morph-v').textContent = m.toFixed(2); }
    document.querySelectorAll('#states button').forEach(b => b.classList.toggle('on', b.dataset.state === emb.state));
  }
  // slight parallax: the camera leans a little toward the pointer
  const tx = camHome.x + (pointer ? pointer.x * 0.12 : 0), ty = camHome.y + (pointer ? pointer.y * 0.05 : 0);
  camera.position.x += (tx - camera.position.x) * Math.min(1, dt * 2); camera.position.y += (ty - camera.position.y) * Math.min(1, dt * 2);
  camera.position.z = q.has('look') ? camHome.z : camHome.z * Math.max(1, 1.6 / camera.aspect);
  if (yaw) {                                    // lab: look at the figure from another side (?yaw=90)
    const d = camera.position.z; camera.position.set(Math.sin(yaw) * d, camera.position.y, Math.cos(yaw) * d);
  }
  camera.lookAt(camLook);
  composer.render();
  ms += performance.now() - t0; frames++;
  if (t0 - last > 500) {
    fps = frames * 1000 / (t0 - last); const cpu = ms / frames; frames = 0; ms = 0; last = t0;
    const i = renderer.info;
    $('stats').textContent = `${fps.toFixed(0)} fps   ${cpu.toFixed(2)} ms script\n${W}x${H} @${renderer.getPixelRatio().toFixed(2)}\n`
      + `calls ${i.render.calls}  tris ${i.render.triangles}\ngeometries ${i.memory.geometries}  textures ${i.memory.textures}`
      + (emb ? `\nnodes ${emb.counts.nodes}  dust ${emb.counts.surface}\nbones ${emb.counts.bones}  edges ${emb.counts.bodyEdges}/${emb.counts.coreEdges}` : '');
  }
}
frame();
window.lab = { get emb() { return emb; }, setForm, setState, projector, renderer, get fps() { return fps; },
  /** Play a clip once over the idle (a clip named as the looping base is started as the base instead). */
  play(name) { return emb.play(name); },
  clipSeconds(name) { return clipSeconds[name] || 0; },
  /** With ?manual=1: move the body on by dt seconds (the checks play camera footage frame by frame, not in real time). */
  step(dt) { manualT += dt; emb.update(dt, manualT, { audio: 0, px }); } };
