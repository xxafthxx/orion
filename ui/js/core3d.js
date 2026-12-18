// ORION core: a plexus sphere with bloom, HUD rings, and satellite cores that split off for every running tool.
import * as THREE from 'three';
import { EffectComposer } from 'three/addons/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/addons/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/addons/postprocessing/UnrealBloomPass.js';
import { OutputPass } from 'three/addons/postprocessing/OutputPass.js';
import { createPoodle } from './poodle.js';
import { createMemoryMap } from './memorymap.js';
import { createEmbodiment, loadClips, loadHumanoid } from './embodiment.js';
import { createProjector } from './projector.js';
import { createDirector } from './director.js';

const COL = {
  cyan: new THREE.Color('#1fd0ff'), bright: new THREE.Color('#8ff0ff'), orange: new THREE.Color('#ff8418'),
  green: new THREE.Color('#2dff95'), red: new THREE.Color('#ff2a40'), white: new THREE.Color('#ffffff'),
};
const STATES = {
  idle:      { color: COL.cyan,   accent: COL.orange, gain: 1.0,  spin: 0.07, wobble: 0.0 },
  listening: { color: COL.bright, accent: COL.orange, gain: 1.3,  spin: 0.11, wobble: 0.05 },
  thinking:  { color: COL.orange, accent: COL.cyan,   gain: 1.15, spin: 0.38, wobble: 0.2 },
  speaking:  { color: COL.cyan,   accent: COL.orange, gain: 1.2,  spin: 0.1,  wobble: 0.03 },
  error:     { color: COL.red,    accent: COL.orange, gain: 1.1,  spin: 0.03, wobble: 0.1 },
};
const FOV = 40, BG = 0x02060b;
const SLOTS = [22, 158, -22, 202, 52, 128, -52, 232].map(d => d * Math.PI / 180);

const DISPLACE = /* glsl */`
uniform float uTime; uniform float uAudio; uniform float uRadius; uniform float uDeform;
vec3 displace(vec3 p){
  vec3 q = p / uRadius;
  float n = sin(q.x*3.1+uTime*0.9)*sin(q.y*2.7+uTime*1.1)*sin(q.z*3.3+uTime*0.7);
  float n2 = sin(q.x*7.0-uTime*2.3+q.y*5.0)*sin(q.z*6.0+uTime*1.7);
  return p*(1.0 + uDeform*(n*(0.03+uAudio*0.2) + n2*uAudio*0.09));
}
float depthOf(vec4 mv){
  vec4 c = modelViewMatrix*vec4(0.0,0.0,0.0,1.0);
  return clamp((mv.z-c.z)/uRadius*0.5+0.5, 0.0, 1.0);
}`;

const POINT_VS = DISPLACE + /* glsl */`
attribute float aSize; attribute float aSeed; attribute float aMix;
uniform float uPx; uniform float uScale;
varying float vMix; varying float vAlpha;
void main(){
  vec4 mv = modelViewMatrix*vec4(displace(position),1.0);
  float tw = 0.62+0.38*sin(uTime*(0.8+aSeed*2.2)+aSeed*40.0);
  gl_PointSize = max(1.5, aSize*uScale*uPx*(0.8+0.2*tw)*(1.0+uAudio*0.9)/-mv.z);
  gl_Position = projectionMatrix*mv;
  vMix = aMix; vAlpha = tw*mix(0.3,1.0,depthOf(mv));
}`;
const POINT_FS = /* glsl */`
uniform vec3 uColor; uniform vec3 uAccent; uniform float uGain;
varying float vMix; varying float vAlpha;
void main(){
  float d = length(gl_PointCoord-0.5);
  float a = smoothstep(0.5,0.0,d); a *= a;
  vec3 col = mix(uColor,uAccent,vMix);
  gl_FragColor = vec4(col*(0.5+0.9*a), a*vAlpha*uGain*0.8);
}`;
const LINE_VS = DISPLACE + /* glsl */`
varying float vDepth;
void main(){
  vec4 mv = modelViewMatrix*vec4(displace(position),1.0);
  gl_Position = projectionMatrix*mv; vDepth = depthOf(mv);
}`;
const LINE_FS = /* glsl */`
uniform vec3 uColor; uniform float uGain; uniform float uOpacity;
varying float vDepth;
void main(){ gl_FragColor = vec4(uColor, uOpacity*uGain*mix(0.12,1.0,vDepth*vDepth)); }`;

export function glowTexture() {
  const c = document.createElement('canvas'); c.width = c.height = 128;
  const g = c.getContext('2d'), r = g.createRadialGradient(64, 64, 0, 64, 64, 64);
  r.addColorStop(0, 'rgba(255,255,255,1)'); r.addColorStop(0.18, 'rgba(255,255,255,.55)');
  r.addColorStop(0.45, 'rgba(255,255,255,.13)'); r.addColorStop(1, 'rgba(255,255,255,0)');
  g.fillStyle = r; g.fillRect(0, 0, 128, 128);
  const t = new THREE.CanvasTexture(c); t.colorSpace = THREE.SRGBColorSpace; return t;
}

/** A plexus ball: points on a noisy sphere, nearest-neighbour lines, a few faint triangles. */
export function makeConstellation({ count, radius, k = 3, triangles = 0, size = [0.03, 0.07], lineOpacity = 0.3 }) {
  const pos = new Float32Array(count * 3), aSize = new Float32Array(count), aSeed = new Float32Array(count), aMix = new Float32Array(count);
  for (let i = 0; i < count; i++) {
    const y = 1 - (i + 0.5) / count * 2, r = Math.sqrt(1 - y * y), th = i * 2.39996323;
    let x = Math.cos(th) * r + (Math.random() - 0.5) * 0.09, yy = y + (Math.random() - 0.5) * 0.09, z = Math.sin(th) * r + (Math.random() - 0.5) * 0.09;
    const inner = Math.random() < 0.1;
    const rad = radius * (inner ? 0.35 + Math.random() * 0.4 : 0.86 + Math.random() * 0.2) / Math.hypot(x, yy, z);
    pos[i * 3] = x * rad; pos[i * 3 + 1] = yy * rad; pos[i * 3 + 2] = z * rad;
    const big = Math.random() < 0.07;
    aSize[i] = (big ? size[1] * 1.7 : size[0] + Math.random() * (size[1] - size[0]));
    aSeed[i] = Math.random(); aMix[i] = Math.random() < 0.09 ? 1 : 0;
  }
  // k nearest neighbours
  const edges = new Set(), nb = [];
  for (let i = 0; i < count; i++) {
    const best = [];
    const ax = pos[i * 3], ay = pos[i * 3 + 1], az = pos[i * 3 + 2];
    for (let j = 0; j < count; j++) {
      if (j === i) continue;
      const dx = pos[j * 3] - ax, dy = pos[j * 3 + 1] - ay, dz = pos[j * 3 + 2] - az, d = dx * dx + dy * dy + dz * dz;
      if (best.length < k) { best.push([d, j]); best.sort((a, b) => a[0] - b[0]); }
      else if (d < best[k - 1][0]) { best[k - 1] = [d, j]; best.sort((a, b) => a[0] - b[0]); }
    }
    nb.push(best.map(b => b[1]));
    for (const [, j] of best) edges.add(i < j ? i * count + j : j * count + i);
  }
  const li = [];
  for (const e of edges) li.push(Math.floor(e / count), e % count);
  const ti = [];
  for (let i = 0; i < count && ti.length < triangles * 3; i++) {
    const [a, b] = nb[i];
    if (b !== undefined && edges.has(a < b ? a * count + b : b * count + a) && Math.random() < 0.6) ti.push(i, a, b);
  }

  const U = {
    uDeform: { value: 1 },
    uTime: { value: 0 }, uAudio: { value: 0 }, uRadius: { value: radius }, uPx: { value: 500 }, uScale: { value: 1 },
    uColor: { value: COL.cyan.clone() }, uAccent: { value: COL.orange.clone() }, uGain: { value: 1 },
  };
  const base = { transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending };
  const posAttr = new THREE.BufferAttribute(pos, 3);
  const group = new THREE.Group();

  const pg = new THREE.BufferGeometry();
  pg.setAttribute('position', posAttr);
  pg.setAttribute('aSize', new THREE.BufferAttribute(aSize, 1));
  pg.setAttribute('aSeed', new THREE.BufferAttribute(aSeed, 1));
  pg.setAttribute('aMix', new THREE.BufferAttribute(aMix, 1));
  const points = new THREE.Points(pg, new THREE.ShaderMaterial({ ...base, uniforms: U, vertexShader: POINT_VS, fragmentShader: POINT_FS }));

  const lg = new THREE.BufferGeometry(); lg.setAttribute('position', posAttr); lg.setIndex(li);
  const lines = new THREE.LineSegments(lg, new THREE.ShaderMaterial({ ...base, uniforms: { ...U, uOpacity: { value: lineOpacity } }, vertexShader: LINE_VS, fragmentShader: LINE_FS }));
  group.add(lines, points);
  if (ti.length) {
    const tg = new THREE.BufferGeometry(); tg.setAttribute('position', posAttr); tg.setIndex(ti);
    group.add(new THREE.Mesh(tg, new THREE.ShaderMaterial({ ...base, side: THREE.DoubleSide, uniforms: { ...U, uOpacity: { value: 0.07 } }, vertexShader: LINE_VS, fragmentShader: LINE_FS })));
  }
  for (const o of group.children) o.frustumCulled = false;
  return { group, U };
}

function arc(radius, start, length, color, opacity, seg = 64) {
  const pts = [];
  for (let i = 0; i <= seg; i++) { const a = start + length * i / seg; pts.push(new THREE.Vector3(Math.cos(a) * radius, Math.sin(a) * radius, 0)); }
  return new THREE.Line(new THREE.BufferGeometry().setFromPoints(pts),
    new THREE.LineBasicMaterial({ color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthTest: false, depthWrite: false }));
}

// ---- HUD ring strokes: soft, tapered ribbons drawn by one shader (WebGL lines are always 1px and aliased) ----
const RING_VS = /* glsl */`
attribute float aU; attribute float aV; attribute float aTip;
uniform float uTime; uniform float uAudio; uniform float uTicks; uniform float uR;
varying float vU; varying float vV; varying float vTip; varying float vDepth; varying float vLift;
void main(){
  vec3 p = position; float lift = 0.0;
  if (uTicks > 0.5) {               // tick ring: ticks stretch outwards with the voice, like a radial spectrum
    float a = aU*6.2831853;
    lift = uAudio*(0.55+0.45*sin(a*7.0+uTime*3.1))*(0.6+0.4*sin(a*3.0-uTime*1.7)) + 0.08*uAudio;
    p.xy += normalize(p.xy)*aTip*lift*0.16;
  }
  vec4 mv = modelViewMatrix*vec4(p,1.0);
  vec4 c = modelViewMatrix*vec4(0.0,0.0,0.0,1.0);
  vDepth = clamp((mv.z-c.z)/uR*0.5+0.5, 0.0, 1.0);
  vU = aU; vV = aV; vTip = aTip; vLift = lift;
  gl_Position = projectionMatrix*mv;
}`;
const RING_FS = /* glsl */`
uniform vec3 uColor; uniform float uOpacity; uniform float uTime;
uniform float uCap; uniform float uTail; uniform float uDash; uniform float uDashFill;
uniform float uGlint; uniform float uSeed; uniform float uDepthFade; uniform float uTicks;
varying float vU; varying float vV; varying float vTip; varying float vDepth; varying float vLift;
void main(){
  float a = 1.0 - smoothstep(0.25, 1.0, abs(vV));                                     // soft edge across the stroke
  if (uCap > 0.0) a *= smoothstep(0.0, uCap, vU)*smoothstep(0.0, uCap, 1.0-vU);     // tapered ends
  if (uTail > 0.0) a *= pow(vU, uTail);                                               // comet: bright head, fading tail
  if (uDash > 0.0) { float d = fract(vU*uDash); a *= smoothstep(0.0, 0.12, d)*(1.0-smoothstep(uDashFill-0.12, uDashFill, d)); }
  if (uTicks > 0.5) a *= mix(1.0, 0.35, vTip)*(1.0+vLift*1.5);
  float g = 0.0;
  if (uGlint > 0.0) { float d = vU - fract(uTime*uGlint + uSeed); d -= floor(d+0.5); g = exp(-d*d*1400.0); }
  a *= mix(1.0, mix(0.12, 1.0, vDepth*vDepth), uDepthFade);
  gl_FragColor = vec4(mix(uColor, vec3(1.0), g*0.6), a*(1.0+g*3.0)*uOpacity);
}`;

/** A ring stroke of world-space width. Options: cap (taper), tail (comet), dash (count) + fill, glint (laps/s), depth. */
export function ring(radius, start, length, width, opacity, o = {}) {
  const seg = Math.max(24, Math.ceil(length * 72)), pos = [], aU = [], aV = [], aTip = [], idx = [];
  for (let i = 0; i <= seg; i++) {
    const t = i / seg, a = start + length * t, c = Math.cos(a), s = Math.sin(a);
    for (const v of [-1, 1]) { const r = radius + v * width / 2; pos.push(c * r, s * r, 0); aU.push(t); aV.push(v); aTip.push(0); }
    if (i < seg) { const k = i * 2; idx.push(k, k + 1, k + 2, k + 1, k + 3, k + 2); }
  }
  return ringMesh(pos, aU, aV, aTip, idx, radius, opacity, o);
}
/** n radial ticks; every `every`-th is a long major tick. With audio they stretch outwards (see RING_VS). */
export function tickRing(radius, n, len, width, opacity, every, longLen) {
  const pos = [], aU = [], aV = [], aTip = [], idx = [];
  for (let i = 0; i < n; i++) {
    const a = i / n * Math.PI * 2, l = i % every === 0 ? longLen : len, c = Math.cos(a), s = Math.sin(a), w = width / 2;
    const base = pos.length / 3;
    for (const [r, tip] of [[radius, 0], [radius + l, 1]]) for (const v of [-1, 1]) {
      pos.push(c * r - s * w * v, s * r + c * w * v, 0); aU.push(i / n); aV.push(v); aTip.push(tip);
    }
    idx.push(base, base + 1, base + 2, base + 1, base + 3, base + 2);
  }
  return ringMesh(pos, aU, aV, aTip, idx, radius, opacity, { ticks: true });
}
function ringMesh(pos, aU, aV, aTip, idx, radius, opacity, o) {
  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute('aU', new THREE.Float32BufferAttribute(aU, 1));
  g.setAttribute('aV', new THREE.Float32BufferAttribute(aV, 1));
  g.setAttribute('aTip', new THREE.Float32BufferAttribute(aTip, 1));
  g.setIndex(idx);
  const m = new THREE.ShaderMaterial({
    uniforms: {
      uColor: { value: new THREE.Color(1, 1, 1) }, uOpacity: { value: opacity }, uTime: { value: 0 }, uAudio: { value: 0 },
      uR: { value: radius }, uCap: { value: o.cap ?? 0 }, uTail: { value: o.tail ?? 0 }, uDash: { value: o.dash ?? 0 },
      uDashFill: { value: o.fill ?? 0.55 }, uGlint: { value: o.glint ?? 0 }, uSeed: { value: o.seed ?? Math.random() },
      uDepthFade: { value: o.depth ? 1 : 0 }, uTicks: { value: o.ticks ? 1 : 0 },
    },
    vertexShader: RING_VS, fragmentShader: RING_FS, transparent: true, side: THREE.DoubleSide,
    blending: THREE.AdditiveBlending, depthTest: false, depthWrite: false,
  });
  m.opacity = opacity;                      // base opacity, read once by the HUD loop
  const mesh = new THREE.Mesh(g, m); mesh.frustumCulled = false; return mesh;
}

const ease = t => 1 - Math.pow(1 - Math.min(Math.max(t, 0), 1), 3);
const easeIn = t => { t = Math.min(Math.max(t, 0), 1); return t * t * t; };
const smooth = (a, b, t) => { t = Math.min(Math.max((t - a) / (b - a), 0), 1); return t * t * (3 - 2 * t); };
const _v = new THREE.Vector3(), _p0 = new THREE.Vector3(), _p1 = new THREE.Vector3(), _p2 = new THREE.Vector3(), _p3 = new THREE.Vector3();
function bez(out, p0, p1, p2, p3, t) {
  const u = 1 - t, a = u * u * u, b = 3 * u * u * t, c = 3 * u * t * t, d = t * t * t;
  return out.set(a * p0.x + b * p1.x + c * p2.x + d * p3.x, a * p0.y + b * p1.y + c * p2.y + d * p3.y, a * p0.z + b * p1.z + c * p2.z + d * p3.z);
}

const SAT_R = 0.3, STRANDS = 3, SEG = 40, PULSES = 4;

export function createCore(canvas, labelLayer) {
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, powerPreference: 'high-performance' });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(BG);     // set per render, so it is correct inside the composer's linear target
  const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 100);
  camera.position.set(0, 0, 5.6);
  const glow = glowTexture();

  // ---- main core ----
  const core = makeConstellation({ count: 1400, radius: 1, k: 3, triangles: 380, size: [0.022, 0.05], lineOpacity: 0.2 });
  const coreSpin = new THREE.Group(); coreSpin.add(core.group); scene.add(coreSpin);
  coreSpin.rotation.set(0.25, 0, 0.12);
  const inner = makeConstellation({ count: 160, radius: 0.42, k: 3, size: [0.03, 0.06], lineOpacity: 0.4 });
  const innerSpin = new THREE.Group(); innerSpin.add(inner.group); scene.add(innerSpin);

  const spriteMat = (color, opacity) => new THREE.SpriteMaterial({ map: glow, color, transparent: true, opacity, blending: THREE.AdditiveBlending, depthTest: false, depthWrite: false });
  const halo = new THREE.Sprite(spriteMat(COL.cyan.clone(), 0.1)); halo.scale.setScalar(3.0); scene.add(halo);
  const nucleus = new THREE.Sprite(spriteMat(COL.cyan.clone(), 0.55)); nucleus.scale.setScalar(0.7); scene.add(nucleus);
  const hot = new THREE.Sprite(spriteMat(COL.white.clone(), 0.7)); hot.scale.setScalar(0.2); scene.add(hot);

  // ---- HUD rings (face the camera, do not spin with the core) ----
  const hud = new THREE.Group(); scene.add(hud);
  const ringA = new THREE.Group(), ringB = new THREE.Group(), ringC = new THREE.Group(), ringD = new THREE.Group();
  const ringMats = [];
  const add = (g, o, accent = false) => { g.add(o); ringMats.push([o.material, accent, o.material.opacity]); return o; };
  // A: main bracket ring, three tapered arcs with light gliding along them, and heavier accent brackets
  for (const [st, len] of [[0.2, 1.7], [2.3, 1.2], [4.0, 1.9]]) add(ringA, ring(1.3, st, len, 0.009, 0.6, { cap: 0.08, glint: 0.09 }));
  add(ringA, ring(1.338, 0.5, 0.5, 0.02, 0.95, { cap: 0.18 }), true);
  add(ringA, ring(1.338, 3.64, 0.18, 0.012, 0.7, { cap: 0.3 }), true);
  add(ringA, ring(1.372, 0, Math.PI * 2, 0.004, 0.22));                                 // hairline
  // B: instrument ticks that become a radial voice spectrum
  add(ringB, tickRing(1.41, 120, 0.022, 0.0065, 0.55, 10, 0.06));
  // C: fine dashed segments with accent brackets
  for (const [st, len] of [[0, 0.9], [1.4, 2.2], [4.2, 1.3]])
    add(ringC, ring(1.56, st, len, 0.008, 0.5, { cap: 0.06, dash: Math.round(len * 1.56 / 0.045), fill: 0.6 }));
  add(ringC, ring(1.6, 3.3, 0.35, 0.018, 0.9, { cap: 0.2 }), true);
  add(ringC, ring(1.6, 0.1, 0.2, 0.018, 0.9, { cap: 0.25 }), true);
  // D: outer scanner, a faint track with comets sweeping round it
  add(ringD, ring(1.7, 0, Math.PI * 2, 0.004, 0.12));
  add(ringD, ring(1.7, 0, 1.7, 0.011, 0.9, { tail: 2.2 }));
  add(ringD, ring(1.7, Math.PI, 0.9, 0.008, 0.6, { tail: 2.5 }), true);
  hud.add(ringA, ringB, ringC, ringD);

  // ---- 3D orbits: tilted rings round the core with a bead riding each; dimmer where they pass behind ----
  const orbits = [[1.2, 1.15, 0.35, 0.05, 0.11], [1.24, -1.0, -0.55, 0.35, 0.08]].map(([r, tx, ty, tz, speed]) => {
    const tilt = new THREE.Group(); tilt.rotation.set(tx, ty, tz); scene.add(tilt);
    const spinner = new THREE.Group(); tilt.add(spinner);
    add(spinner, ring(r, 0, Math.PI * 2, 0.006, 0.55, { depth: true }));
    add(spinner, ring(r, 0, 1.4, 0.01, 0.9, { depth: true, tail: 2.0 }), true);
    const bead = new THREE.Sprite(spriteMat(COL.orange.clone(), 0.9)); bead.scale.setScalar(0.11);
    bead.position.set(Math.cos(1.4) * r, Math.sin(1.4) * r, 0); spinner.add(bead);
    return { spinner, bead, speed };
  });

  // ---- embodiment: the humanoid on its projector (embodiment.js), formed out of the core ----
  // Scaled so the embodiment's own core sphere is this core (radius 1 at the origin): the particles fly from the core
  // into the body and back. The body shows from the hips up, inside the rings. 'core' keeps the plain plexus core.
  const FIG = 1 / 0.36;                               // embodiment CORE_R -> this core's radius
  // Once formed, the body is BODY_ZOOM times larger and the height BODY_LOOK_Y of it (metres, mid-chest) sits at the
  // centre of the stage, which frames it like the design reference: crown under the tabs, projector above the dock.
  const BODY_ZOOM = 1.10, BODY_LOOK_Y = 1.38;
  const REF_COLOR = new THREE.Color(0.08, 0.45, 1.0), REF_ACCENT = new THREE.Color(1.0, 0.14, 0.2);    // the reference's blue and red
  const stageColor = new THREE.Color(), stageAccent = new THREE.Color();
  let emb = null, projector = null, director = null, form = 'core', bodyReady = false;
  let mirrorStop = null, mirrorView = null, mirrorBusy = false;
  // ---- gestures timed to speech: clips fetched as needed, and how early each must start ----
  const cueTimers = [], leads = {}, loading = {};
  // where each clip lives: the HUD's own clips or the studio's library (each folder's index.json), read once
  let homes = null;
  const homeOf = async name => {
    homes ||= (async () => { const h = {}; for (const base of ['/assets/clips/library', '/assets/clips']) {
      const list = await fetch(`${base}/index.json`, { cache: 'no-cache' }).then(r => (r.ok ? r.json() : [])).catch(() => []);
      for (const n of list) h[n] = base; } return h; })();
    return (await homes)[name] || null;
  };
  /**
   * Seconds from a clip's start to its main movement: when the arms, hands and head have made 60% of the biggest
   * change they make in the clip's first three quarters. Kept between 0.15 and 1.0.
   */
  function leadOf(c) {
    const idx = c.bones.map((n, i) => (/^(upperarm|forearm|hand|head|neck)/.test(n) ? i : -1)).filter(i => i >= 0), q0 = c.quat[0];
    const away = f => idx.reduce((s, i) => s + 2 * Math.acos(Math.min(1, Math.abs(q0[i * 4] * c.quat[f][i * 4] + q0[i * 4 + 1] * c.quat[f][i * 4 + 1] + q0[i * 4 + 2] * c.quat[f][i * 4 + 2] + q0[i * 4 + 3] * c.quat[f][i * 4 + 3]))), 0);
    const last = Math.max(1, Math.floor((c.frames - 1) * 0.75)), d = [];
    for (let f = 0; f <= last; f++) d.push(away(f));
    const top = Math.max(...d), f60 = d.findIndex(x => x >= top * 0.6);
    return Math.min(1.0, Math.max(0.15, (f60 < 0 ? 0 : f60) / c.fps));
  }
  /** The clip, loaded into the body if it is not yet (from the HUD's clips or the studio's library). */
  function ensureClip(name) {
    if (!emb || !name) return Promise.resolve(false);
    if (loading[name]) return loading[name];
    return (loading[name] = (async () => {
      const base = await homeOf(name);
      const r = base && await fetch(`${base}/${name}.json`, { cache: 'no-cache' }).catch(() => null);
      if (!r || !r.ok) { console.warn('gesture clip not found:', name); delete loading[name]; return false; }
      const c = await r.json();
      leads[name] = leadOf(c);
      if (!emb.clips.includes(name)) emb.addClip(c);
      return true;
    })());
  }
  try { form = localStorage.getItem('orion.form') === 'core' ? 'core' : 'humanoid'; } catch { form = 'humanoid'; }
  if (new URLSearchParams(location.search).get('form') === 'core') form = 'core';
  loadHumanoid().then(data => {
    const lat = new URLSearchParams(location.search).get('lattice');      // ?lattice=1 / 0; otherwise embodiment.js LATTICE
    emb = createEmbodiment(data, { glow, surface: 14000, lattice: lat === null ? undefined : lat === '1' });
    projector = createProjector();
    for (const o of [emb.root, projector.group]) { o.scale.setScalar(FIG); o.position.y = -emb.coreY * FIG; scene.add(o); }
    emb.root.visible = projector.group.visible = false;
    // The body plays the owner's clips (embodiment.js, animator.js; which one and when is decided further down) and
    // does not form until they are in, so it is never seen in its T-pose first. Without a clip it stands in the T-pose. ?idle=0 leaves it there (the checks that
    // need a figure that does not move use it).
    const still = new URLSearchParams(location.search).get('idle') === '0';
    (still ? Promise.resolve([]) : loadClips(emb)).then(names => {
      if (names.includes('idle')) emb.base = 'idle'; else if (!still) console.error('no idle clip; ORION stands in its T-pose');
      emb.loop('texting-while-standing', 3.2, 20.0, 0.8);      // only the typing repeats: the hands rise once and stay up
      if (!still) director = createDirector(emb);               // what he plays and when: ui/js/director.js
    })
      .catch(e => console.error('the clips did not load; ORION stands in its T-pose:', e.message))
      .finally(() => { bodyReady = true; });
  }).catch(e => { canvas.dataset.figure = 'core'; console.warn('humanoid not loaded; the core stays:', e.message); });
  const EMB_STATE = { idle: 'idle', listening: 'listening', thinking: 'thinking', speaking: 'speaking', error: 'warning' };

  // ---- mascot: a white plexus poodle that walks along the bottom of the view (poodle.js) ----
  const poodle = createPoodle(scene, { makeConstellation, spriteMat });

  // ---- post ----
  const composer = new EffectComposer(renderer);
  composer.addPass(new RenderPass(scene, camera));
  const bloom = new UnrealBloomPass(new THREE.Vector2(256, 256), 0.5, 0.35, 0.18);
  composer.addPass(bloom);
  composer.addPass(new OutputPass());

  // ---- state ----
  let state = 'idle', target = STATES.idle, level = 0, levelTarget = 0, spin = 0.07, wobble = 0, gain = 1;
  let W = 1, H = 1, halfW = 3, halfH = 2, px = 500, homeZ = 5.6;
  const color = COL.cyan.clone(), accent = COL.orange.clone();
  const sats = new Map();
  let vx = 0, vy = 0, drag = null;

  function resize() {
    const r = canvas.parentElement.getBoundingClientRect();
    W = Math.max(50, Math.floor(r.width)); H = Math.max(50, Math.floor(r.height));
    renderer.setSize(W, H, false); composer.setSize(W, H);
    camera.aspect = W / H;
    homeZ = 5.6 * Math.max(1, 1.35 / camera.aspect);
    if (!map?.active) camera.position.z = homeZ;      // the memory map owns the camera while it is shown
    camera.updateProjectionMatrix();
    halfH = Math.tan(FOV * Math.PI / 360) * homeZ; halfW = halfH * camera.aspect;
    px = H * renderer.getPixelRatio() / (2 * Math.tan(FOV * Math.PI / 360));
    // setSize clears the canvas and the ResizeObserver runs after this frame was drawn: draw again, or the core blinks
    // out on every frame while the side panels animate the stage's size.
    if (sized) composer.render();
    sized = true;
  }
  let sized = false;
  // ---- memory map: the inner constellation unfolds into the mind map graph (memorymap.js) ----
  let map = null;
  map = createMemoryMap({ scene, camera, canvas, glow, innerSpin, innerPoints: inner.group.children.find(o => o.isPoints),
    view: () => ({ W, H, pr: renderer.getPixelRatio(), homeZ }) });
  new ResizeObserver(resize).observe(canvas.parentElement);
  resize();

  canvas.addEventListener('dblclick', e => map.active || poodle.poke(e.clientX, e.clientY, camera, canvas.getBoundingClientRect()));
  // Aria watches the mouse (in normalised device coordinates) so she can chase it now and then.
  let pointer = null;
  window.addEventListener('pointermove', e => {
    const r = canvas.getBoundingClientRect();
    const nx = (e.clientX - r.left) / r.width * 2 - 1, ny = 1 - (e.clientY - r.top) / r.height * 2;
    pointer = Math.abs(nx) <= 1 && Math.abs(ny) <= 1 ? { x: nx, y: ny } : null;
  });
  document.documentElement.addEventListener('pointerleave', () => { pointer = null; });
  window.addEventListener('blur', () => { pointer = null; });
  canvas.addEventListener('pointerdown', e => { if (map.active) return; drag = { x: e.clientX, y: e.clientY }; canvas.setPointerCapture(e.pointerId); });
  canvas.addEventListener('pointermove', e => {
    if (!drag || map.active) return;
    vy = (e.clientX - drag.x) * 0.006; vx = (e.clientY - drag.y) * 0.006;
    coreSpin.rotation.y += vy; coreSpin.rotation.x += vx;
    drag = { x: e.clientX, y: e.clientY };
  });
  const up = () => { drag = null; };
  canvas.addEventListener('pointerup', up); canvas.addEventListener('pointercancel', up);

  // ---- satellites ----
  function slotPos(i, out) {
    const a = SLOTS[i % SLOTS.length], ring = 1 + Math.floor(i / SLOTS.length) * 0.22;
    const rx = Math.max(1.75, Math.min(halfW * 0.74, 2.7)) * ring, ry = Math.max(1.3, Math.min(halfH * 0.66, 1.75)) * ring;
    return out.set(Math.cos(a) * rx, Math.sin(a) * ry, 0);
  }

  function nodeStart(id, label, detail, background) {
    if (sats.has(id)) return;
    const used = new Set([...sats.values()].map(s => s.slot));
    let slot = 0; while (used.has(slot)) slot++;
    const c = makeConstellation({ count: 110, radius: SAT_R, k: 3, triangles: 30, size: [0.022, 0.045], lineOpacity: 0.5 });
    c.U.uColor.value.copy(COL.orange); c.U.uAccent.value.copy(COL.white); c.U.uAudio.value = 0.25;
    const group = new THREE.Group(); group.add(c.group);
    const nuc = new THREE.Sprite(spriteMat(COL.orange.clone(), 0.9)); nuc.scale.setScalar(SAT_R * 1.5); group.add(nuc);
    const ring = arc(SAT_R * 1.35, 0, Math.PI * 1.5, 0xffffff, 0.7, 48); group.add(ring);
    const ring2 = arc(SAT_R * 1.5, 2, Math.PI * 0.6, 0xffffff, 0.5, 24); group.add(ring2);
    scene.add(group);

    const strands = [];
    for (let s = 0; s < STRANDS; s++) {
      const g = new THREE.BufferGeometry();
      g.setAttribute('position', new THREE.BufferAttribute(new Float32Array((SEG + 1) * 3), 3));
      g.setAttribute('color', new THREE.BufferAttribute(new Float32Array((SEG + 1) * 3), 3));
      const line = new THREE.Line(g, new THREE.LineBasicMaterial({ vertexColors: true, transparent: true, opacity: 0.9, blending: THREE.AdditiveBlending, depthTest: false, depthWrite: false }));
      line.frustumCulled = false; scene.add(line);
      strands.push({ line, phase: Math.random() * 6.28, amp: 0.1 + Math.random() * 0.16, speed: 0.9 + Math.random() * 0.9, side: s - 1 });
    }
    const pg = new THREE.BufferGeometry();
    pg.setAttribute('position', new THREE.BufferAttribute(new Float32Array(STRANDS * PULSES * 3), 3));
    const pulses = new THREE.Points(pg, new THREE.PointsMaterial({ map: glow, size: 0.17, color: 0xffffff, transparent: true, blending: THREE.AdditiveBlending, depthTest: false, depthWrite: false, sizeAttenuation: true }));
    pulses.frustumCulled = false; scene.add(pulses);

    const el = document.createElement('div'); el.className = 'sat-label';
    const b = document.createElement('b'), sp = document.createElement('span');
    b.textContent = label + (background ? ' Â· BG' : ''); sp.textContent = detail || 'starting';
    el.append(b, sp); labelLayer.append(el);

    sats.set(id, { id, slot, c, group, nuc, ring, ring2, strands, pulses, el, sp, phase: 'out', t: 0, result: null, background: !!background,
      color: COL.orange.clone(), targetColor: COL.orange, home: slotPos(slot, new THREE.Vector3()), k: 0 });
  }

  function nodeProgress(id, text) { const s = sats.get(id); if (s) s.sp.textContent = text; }

  function nodeEnd(id, ok, summary) {
    const s = sats.get(id); if (!s || s.result) return;
    s.result = ok ? 'ok' : 'fail'; s.targetColor = ok ? COL.green : COL.red;
    s.el.classList.add(s.result);
    s.sp.textContent = ok ? 'complete' : (summary || 'failed');
    if (s.phase === 'work') { s.phase = 'done'; s.t = 0; }
  }

  function removeSat(s) {
    scene.remove(s.group, s.pulses); s.strands.forEach(st => { scene.remove(st.line); st.line.geometry.dispose(); st.line.material.dispose(); });
    s.group.traverse(o => { o.geometry?.dispose(); o.material?.dispose(); });
    s.pulses.geometry.dispose(); s.pulses.material.dispose(); s.el.remove(); sats.delete(s.id);
  }
  function clearNodes() { [...sats.values()].forEach(removeSat); }

  function updateSat(s, dt, time) {
    s.t += dt;
    if (s.phase === 'out') { s.k = ease(s.t / 0.9); if (s.t >= 0.9) { s.phase = s.result ? 'done' : 'work'; s.t = 0; } }
    else if (s.phase === 'done') { s.k = 1; if (s.t >= 1.7) { s.phase = 'back'; s.t = 0; } }
    else if (s.phase === 'back') { s.k = 1 - easeIn(s.t / 0.8); if (s.t >= 0.8) { removeSat(s); return; } }
    slotPos(s.slot, s.home);
    const bob = s.phase === 'out' || s.phase === 'back' ? 0 : 1;
    s.group.position.copy(s.home).multiplyScalar(s.k);
    s.group.position.x += Math.sin(time * 0.7 + s.slot) * 0.04 * bob; s.group.position.y += Math.cos(time * 0.9 + s.slot * 2) * 0.04 * bob;
    const scale = 0.15 + 0.85 * s.k; s.group.scale.setScalar(scale);
    s.c.group.rotation.y += dt * (s.result ? 0.5 : 1.5); s.c.group.rotation.x += dt * 0.4;
    s.ring.rotation.z -= dt * 1.6; s.ring2.rotation.z += dt * 2.3;
    s.color.lerp(s.targetColor, Math.min(1, dt * 6));
    s.c.U.uTime.value = time; s.c.U.uPx.value = px; s.c.U.uScale.value = scale; s.c.U.uColor.value.copy(s.color);
    s.c.U.uAudio.value = s.result ? 0.05 : 0.22 + 0.12 * Math.sin(time * 5 + s.slot);
    s.nuc.material.color.copy(s.color); s.ring.material.color.copy(s.color); s.ring2.material.color.copy(s.color);

    // strands from the core to the satellite
    const P = s.group.position, len = P.length() || 1e-4, dx = P.x / len, dy = P.y / len;
    const fade = Math.min(1, s.k * 1.4);
    s.strands.forEach((st, si) => {
      const w1 = Math.sin(time * st.speed + st.phase) * st.amp + st.side * 0.14, w2 = Math.cos(time * st.speed * 0.8 + st.phase * 2) * st.amp + st.side * 0.1;
      const z1 = Math.cos(time * st.speed * 1.2 + st.phase) * st.amp * 1.5, z2 = Math.sin(time * st.speed + st.phase * 3) * st.amp * 1.5;
      _p0.set(dx * 0.3, dy * 0.3, 0);
      _p3.set(P.x - dx * SAT_R * 0.5 * scale, P.y - dy * SAT_R * 0.5 * scale, 0);
      _p1.lerpVectors(_p0, _p3, 0.33); _p1.x += -dy * w1 * len; _p1.y += dx * w1 * len; _p1.z = z1;
      _p2.lerpVectors(_p0, _p3, 0.66); _p2.x += -dy * w2 * len; _p2.y += dx * w2 * len; _p2.z = z2;
      const pa = st.line.geometry.attributes.position, ca = st.line.geometry.attributes.color;
      for (let i = 0; i <= SEG; i++) {
        const u = i / SEG; bez(_v, _p0, _p1, _p2, _p3, u); pa.setXYZ(i, _v.x, _v.y, _v.z);
        // colour travels along the link: core colour at one end, task colour at the other, with a moving band
        const band = 0.5 + 0.5 * Math.sin(u * 7 - time * 4 * (si % 2 ? -1 : 1) + st.phase);
        const m = Math.min(1, Math.max(0, u * 1.2 - 0.1 + (band - 0.5) * 0.7));
        const br = (0.35 + 0.65 * band) * fade * (0.55 + 0.45 * Math.sin(u * Math.PI));
        ca.setXYZ(i, (color.r + (s.color.r - color.r) * m) * br, (color.g + (s.color.g - color.g) * m) * br, (color.b + (s.color.b - color.b) * m) * br);
      }
      pa.needsUpdate = true; ca.needsUpdate = true;
      const pp = s.pulses.geometry.attributes.position;
      for (let k = 0; k < PULSES; k++) {
        let u = (time * (s.result ? 0.9 : 0.45) * st.speed + k / PULSES + st.phase) % 1;
        if (s.result ? true : (k + si) % 2) u = 1 - u;      // both ways while working; all flow home when done
        bez(_v, _p0, _p1, _p2, _p3, u); pp.setXYZ(si * PULSES + k, _v.x, _v.y, _v.z);
      }
      pp.needsUpdate = true;
    });
    s.pulses.material.color.copy(s.color).lerp(COL.white, 0.45);
    s.pulses.material.opacity = fade; s.pulses.material.size = 0.15 + 0.05 * Math.sin(time * 9);

    // label under the satellite
    _v.copy(s.group.position).project(camera);
    const x = (_v.x * 0.5 + 0.5) * W, y = (-_v.y * 0.5 + 0.5) * H, rp = SAT_R * 1.75 * scale * (H / (2 * halfH));
    const lw = s.el.offsetWidth, cx = Math.min(Math.max(x - lw / 2, 2), W - lw - 2);
    s.el.style.transform = `translate(${cx.toFixed(1)}px,${(y + rp + 6).toFixed(1)}px)`;
    s.el.style.opacity = s.phase === 'back' ? Math.max(0, 1 - s.t * 3) : Math.min(1, s.k * 1.5);
  }

  // ---- health ----
  const health = { n: 0, stalls: 0, at: 0, el: null };
  if (new URLSearchParams(location.search).get('fps') === '1') {
    health.el = document.createElement('div');
    health.el.style.cssText = 'position:absolute;left:12px;top:44px;z-index:5;font:400 11px/1 monospace;color:#9af4ff;background:rgba(2,6,11,.7);padding:4px 6px;pointer-events:none';
    canvas.parentElement.append(health.el);
  }
  // When the graphics card takes the 3D view away (it is shared with the language model and can run out of memory),
  // the canvas goes blank. The browser hands it back a moment later; the page is then loaded afresh, at most once a
  // minute, because rebuilding every texture in place is not worth the risk of a half-drawn body.
  canvas.addEventListener('webglcontextlost', e => {
    e.preventDefault(); canvas.dataset.contextLost = String(Number(canvas.dataset.contextLost || 0) + 1);
    console.error('ORION: the graphics card took the 3D view away (video memory is probably full).');
  });
  canvas.addEventListener('webglcontextrestored', () => {
    let lastReload = 0; try { lastReload = Number(sessionStorage.getItem('orion.gl.reload') || 0); } catch { /* private mode */ }
    if (Date.now() - lastReload > 60000) { try { sessionStorage.setItem('orion.gl.reload', String(Date.now())); } catch { /* private mode */ } location.reload(); }
  });

  // ---- loop ----
  const clock = new THREE.Clock();
  let wasMapped = false;
  function frame() {
    requestAnimationFrame(frame);
    const raw = clock.getDelta(), dt = Math.min(raw, 0.1), time = clock.elapsedTime, f = Math.min(1, dt * 4);
    // health, once a second: frames drawn and frames that took longer than 50 ms (a visible hitch). On the canvas for
    // the checks; ?fps=1 shows it on screen.
    health.n++; if (raw > 0.05) health.stalls++;
    if (time - health.at >= 1) {
      canvas.dataset.fps = String(Math.round(health.n / (time - health.at))); canvas.dataset.stalls = String(health.stalls);
      if (health.el) health.el.textContent = `${canvas.dataset.fps} fps · ${health.stalls} stalls${canvas.dataset.poseMs ? ` · body ${canvas.dataset.poseFps}/s ${canvas.dataset.poseMs} ms · hands ${canvas.dataset.handFps}/s ${canvas.dataset.handMs} ms · delay ${canvas.dataset.poseLag} ms` : ''}`;
      health.n = 0; health.at = time;
    }
    level += (levelTarget - level) * Math.min(1, dt * 14); levelTarget *= Math.pow(0.02, dt);
    spin += (target.spin - spin) * f; wobble += (target.wobble - wobble) * f; gain += (target.gain - gain) * f;
    color.lerp(target.color, f); accent.lerp(target.accent, f);
    const pulse = state === 'thinking' ? 0.5 + 0.5 * Math.sin(time * 3.2) : state === 'speaking' ? 0.5 + 0.5 * Math.sin(time * 6) : 0;
    const audio = Math.min(1.2, level * 1.25 + wobble * (0.6 + 0.4 * pulse));

    if (!drag) { coreSpin.rotation.y += dt * spin + vy; coreSpin.rotation.x += vx; vx *= 0.93; vy *= 0.93; }
    innerSpin.rotation.y -= dt * (spin * 2.2 + 0.1); innerSpin.rotation.z += dt * 0.07;
    for (const c of [core, inner]) {
      c.U.uTime.value = time; c.U.uAudio.value = audio; c.U.uPx.value = px;
      c.U.uColor.value.copy(color); c.U.uAccent.value.copy(accent); c.U.uGain.value = gain;
    }
    inner.U.uColor.value.copy(color).lerp(COL.white, 0.35);
    const beat = 1 + audio * 0.55 + 0.04 * Math.sin(time * 1.7);
    nucleus.material.color.copy(color); nucleus.scale.setScalar(0.7 * beat);
    halo.material.color.copy(color); halo.material.opacity = 0.09 + audio * 0.16; halo.scale.setScalar(3.0 + audio * 0.8);
    hot.scale.setScalar(0.2 * beat);
    ringA.rotation.z += dt * (0.12 + spin * 0.6); ringB.rotation.z -= dt * 0.05; ringC.rotation.z -= dt * (0.08 + spin * 0.4);
    ringD.rotation.z += dt * (0.45 + spin * 1.5);
    hud.scale.setScalar(1 + audio * 0.035);
    for (const o of orbits) {
      o.spinner.rotation.z += dt * (o.speed + spin * 0.8);
      o.bead.material.color.copy(accent); o.bead.scale.setScalar(0.11 * (1 + audio * 0.6));
    }
    for (const [m, isAccent, op] of ringMats) {
      const u = m.uniforms;
      u.uColor.value.copy(isAccent ? accent : color); u.uOpacity.value = op * (0.8 + 0.3 * gain - 0.3);
      u.uTime.value = time; u.uAudio.value = audio;
    }
    bloom.strength = 0.5 + audio * 0.35;

    // Memory map transition: the camera flies in, the shell and HUD dissolve outward, the inner stars become notes.
    const mk = map.update(dt, time, { color, audio });
    if (mk > 0 || map.active) {
      const shell = smooth(0, 0.55, mk), burst = 1 + 6 * Math.pow(smooth(0, 1, mk), 1.5);
      coreSpin.scale.setScalar(burst); core.U.uGain.value = gain * (1 - shell); core.U.uScale.value = 1 / (1 + (burst - 1) * 0.6);
      inner.U.uGain.value = gain * (1 - smooth(0.04, 0.42, mk));
      nucleus.material.opacity = 0.55 * (1 - smooth(0, 0.4, mk)); hot.material.opacity = 0.7 * (1 - smooth(0, 0.35, mk));
      halo.material.opacity *= 1 - 0.85 * mk; halo.scale.multiplyScalar(1 + mk * 1.5);
      const rings = 1 - smooth(0, 0.5, mk);
      hud.scale.multiplyScalar(1 + 2.6 * Math.pow(mk, 2));
      for (const [m] of ringMats) m.uniforms.uOpacity.value *= rings;
      for (const o of orbits) o.bead.material.opacity = 0.9 * rings;
      bloom.strength = bloom.strength * (1 - 0.8 * mk) + map.flash;      // less haze between the map's stars
    } else if (wasMapped) {
      coreSpin.scale.setScalar(1); core.U.uScale.value = 1; nucleus.material.opacity = 0.55; hot.material.opacity = 0.7;
      for (const o of orbits) o.bead.material.opacity = 0.9;
      try { poodle.root.visible = localStorage.getItem('orion.poodle.hidden') !== '1'; } catch { poodle.root.visible = true; }
    }
    wasMapped = mk > 0 || map.active;

    if (emb) {
      // the memory map unfolds from the plexus core's inner stars, so the body goes back into the core while it is open
      const want = form === 'humanoid' && bodyReady && !wasMapped && !map.isOpen;
      emb.setForm(want ? 'humanoid' : 'core', want ? 2.4 : 0.7);
      emb.setState(EMB_STATE[state] || 'idle');
      const on = want || emb.morph > 0.001;
      // what the figure shows now, for the browser checks: 'core', 'forming', or the body's state once it stands
      const figure = want ? (emb.morph > 0.999 ? emb.state : 'forming') : (emb.morph < 0.001 ? 'core' : 'forming');
      if (canvas.dataset.figure !== figure) canvas.dataset.figure = figure;
      if (director) {
        // his foreground tasks under way (the satellites still working): only real work brings the tablet out
        let tasks = 0; for (const s of sats.values()) if (!s.result && !s.background) tasks++;
        director.update(dt, { state, formed: want && emb.morph > 0.98, tasks }); emb.tablet = director.working || emb.playing === 'texting-while-standing';
      }
      if (canvas.dataset.motion !== emb.motion) canvas.dataset.motion = emb.motion;      // the clip playing, 'mirror', or 'rest'
      emb.root.visible = projector.group.visible = on;
      if (on) {
        // As the body forms the stage becomes the design reference's: the figure grows to fill the height between
        // the tabs and the dock, the core's own rings step back, and the projector with its halo (blue, red marks)
        // is the background. Everything returns when the body goes back into the core.
        const z = smooth(0.1, 1, emb.morph), sc = FIG * (1 + (BODY_ZOOM - 1) * z), ly = emb.coreY + (BODY_LOOK_Y - emb.coreY) * z;
        for (const o of [emb.root, projector.group]) { o.scale.setScalar(sc); o.position.y = -ly * sc; }
        for (const [m] of ringMats) m.uniforms.uOpacity.value *= 1 - 0.85 * z;
        stageColor.copy(color).lerp(REF_COLOR, z); stageAccent.copy(accent).lerp(REF_ACCENT, z);
        emb.update(dt, time, { audio, px: px * sc });
        projector.update(dt, time, { audio, color: stageColor, accent: stageAccent, px: px * sc, power: emb.morph });
        // the plexus core hands over to the embodiment's own particles (which start as the same sphere)
        const keep = 1 - Math.min(1, emb.morph * 4);
        core.U.uGain.value *= keep; inner.U.uGain.value *= keep;
        nucleus.material.opacity = 0.55 * keep; hot.material.opacity = 0.7 * keep;
        for (const o of orbits) o.bead.material.opacity = 0.9 * keep;
        for (const o of orbits) o.spinner.parent.visible = keep > 0.01;
      } else for (const o of orbits) o.spinner.parent.visible = true;
    }

    poodle.update(dt, time, { color, accent, audio, state, px, halfW, halfH, camZ: homeZ, camera,
      pointer: drag || wasMapped ? null : pointer });
    if (wasMapped) poodle.root.visible = false;
    for (const s of [...sats.values()]) updateSat(s, dt, time);
    composer.render();
  }
  frame();

  return {
    setState(name) { if (STATES[name]) { state = name; target = STATES[name]; } },
    setLevel(v) { levelTarget = Math.max(levelTarget, Math.min(1, v)); },
    nodeStart, nodeProgress, nodeEnd, clearNodes,
    poodle: action => poodle.command(action),
    get count() { return sats.size; },
    /** 'open' | 'close' | 'toggle' | 'refresh' the memory map inside the core. Rejects with a plain reason if it cannot open. */
    mindMap(action) {
      if (action === 'toggle') action = map.isOpen ? 'close' : 'open';
      if (action === 'close') { map.close(); return Promise.resolve(); }
      if (action === 'refresh') return map.refresh();
      return map.open();
    },
    get mindMapOpen() { return map.isOpen; },
    /** 'humanoid' | 'core' | 'toggle': ORION's body or the plain core. Remembered in this browser. */
    setForm(f) {
      form = f === 'toggle' ? (form === 'humanoid' ? 'core' : 'humanoid') : f === 'core' ? 'core' : 'humanoid';
      try { localStorage.setItem('orion.form', form); } catch { /* private mode */ }
      return form;
    },
    get form() { return form; },
    /** A gesture asked for by name (hud_gesture): a cue of director.js (salute, stretch, no, dismiss, defeat) or a clip's name. */
    gesture(name) { return !!director && form === 'humanoid' && director.cue(name, { asked: true }); },
    /** What happened in the conversation, for the body to answer with a gesture of its own (director.js). */
    said(text, opts) { return !!director && director.reply(text, opts); },
    heard(text) { return !!director && director.heard(text); },
    taskEnded(m) { return !!director && director.task(m); },
    waveAway() { return !!director && director.cue('dismiss'); },
    /** Load the clips of a sentence's gestures ahead of its audio (the studio library is not loaded up front). */
    prepareCues(cues) { for (const c of cues || []) ensureClip(c.clip); },
    /**
     * A sentence has started playing and lasts `seconds`: play each of its gestures as its words are heard. A clip
     * starts a little early (lead) so its main movement, not its wind-up, lands on the word.
     */
    cueAt(cues, seconds) {
      for (const c of cues || []) {
        // the same gesture again while it still plays carries on instead of starting over: "[count] First ...
        // [count] Second ..." is one count to five, not "one" twice
        const fire = async () => { await ensureClip(c.clip); if (director && form === 'humanoid' && emb.playing !== c.clip) director.cue(c.clip, { asked: true, timed: true }); };
        const at = Math.max(0, c.at * (seconds || 0) - (leads[c.clip] ?? 0.35));
        cueTimers.push(setTimeout(fire, at * 1000));
      }
    },
    /** Speech was stopped: the gestures still waiting for their words are dropped. */
    cancelCues() { for (const t of cueTimers) clearTimeout(t); cueTimers.length = 0; director?.clear(); },
    /**
     * Mirror mode (ui/js/mirror.js, ui/js/animator.js): the camera on, the owner's upper body, hands and fingers copied
     * by the body. on = true, false or 'toggle'. Resolves to whether it is on; rejects with a plain message when the
     * camera cannot be used. The canvas tells the rest of the page with an 'orion-mirror' event and carries data-mirror
     * (off, starting, on).
     */
    async setMirror(on) {
      const say = state => { canvas.dataset.mirror = state; canvas.dispatchEvent(new CustomEvent('orion-mirror', { detail: { on: state !== 'off', state } })); };
      on = on === 'toggle' ? !(mirrorStop || mirrorBusy) : !!on;
      if (!on) {
        mirrorStop?.(); mirrorStop = null; mirrorView?.remove(); mirrorView = null; if (emb) emb.mirror = null;
        say('off'); return false;
      }
      if (mirrorStop || mirrorBusy) return true;
      if (!emb) throw new Error("ORION's body is not loaded, so there is nothing to mirror with.");
      mirrorBusy = true; say('starting');
      try {
        const { startMirror } = await import('./mirror.js');
        const view = document.createElement('div'), video = document.createElement('video'), tag = document.createElement('span');
        view.className = 'mirror-view'; view.title = 'What ORION sees. It stays on this PC. Click to switch the camera off.';
        tag.textContent = 'CAMERA ON'; view.append(video, tag);
        view.addEventListener('click', () => this.setMirror(false));
        const stop = await startMirror({ video, onPose: reading => { if (emb) emb.mirror = reading; },
          onStats: s => { Object.assign(canvas.dataset, { poseMs: s.ms.toFixed(0), poseFps: s.fps.toFixed(0), handMs: s.handMs.toFixed(0), handFps: s.handFps.toFixed(0), poseLag: s.lag.toFixed(0), poseOn: s.delegate }); } });
        mirrorStop = stop; mirrorView = view; canvas.parentElement.append(view);
        form = 'humanoid';                                // the body is what mirrors; bring it out if the core was showing
        say('on'); return true;
      } catch (e) { say('off'); throw e; } finally { mirrorBusy = false; }
    },
  };
}
