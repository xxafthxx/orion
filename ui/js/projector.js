// The holographic projector ORION stands on, and the ring halo behind it. Both forms rise from this platform, so
// it never changes with the form; it only reacts (voice, a pulse when the form changes).
import * as THREE from 'three';
import { ring, tickRing } from './core3d.js';

const BEAM_VS = /* glsl */`
varying float vH; varying vec3 vN; varying vec3 vV;
void main(){
  vH = uv.y; vec4 mv = modelViewMatrix*vec4(position, 1.0);
  vN = normalize(normalMatrix*normal); vV = normalize(-mv.xyz);
  gl_Position = projectionMatrix*mv;
}`;
const BEAM_FS = /* glsl */`
uniform vec3 uColor; uniform float uOpacity; uniform float uTime;
varying float vH; varying vec3 vN; varying vec3 vV;
void main(){
  float face = pow(clamp(abs(dot(vN, vV))/max(length(vN)*length(vV), 1e-9), 0.0, 1.0), 1.5);       // soft at the silhouette, so it reads as light
  float scan = 0.85 + 0.15*sin(vH*60.0 - uTime*3.0);
  gl_FragColor = vec4(uColor, pow(clamp(1.0-vH, 0.0, 1.0), 2.6)*face*scan*uOpacity);
}`;
const DISC_FS = /* glsl */`
uniform vec3 uColor; uniform float uOpacity; uniform float uTime; uniform float uPulse;
varying vec2 vUv;
void main(){
  float r = length(vUv-0.5)*2.0;
  float core = exp(-r*r*90.0)*0.7 + exp(-r*r*12.0)*0.10 + exp(-r*r*2.2)*0.025;
  float wave = exp(-((r - uPulse)*9.0)*((r - uPulse)*9.0))*step(0.0, uPulse)*(1.0-uPulse);     // the pulse that runs outward
  float grid = 0.5+0.5*sin(atan(vUv.y-0.5, vUv.x-0.5)*48.0);
  gl_FragColor = vec4(uColor, (core + wave*0.9 + (1.0-smoothstep(0.2,1.0,r))*grid*0.03)*uOpacity*(1.0-smoothstep(0.92,1.0,r)));
}`;
const UV_VS = /* glsl */`varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix*modelViewMatrix*vec4(position,1.0); }`;
const MOTE_VS = /* glsl */`
attribute float aSeed; uniform float uTime; uniform float uPx; uniform float uHeight;
varying float vA;
void main(){
  float t = fract(aSeed*13.7 + uTime*(0.05+aSeed*0.09));
  vec3 p = position; p.y = t*uHeight; p.xz *= 1.0 - t*0.35;
  p.x += sin(uTime*0.7+aSeed*50.0)*0.02;
  vec4 mv = modelViewMatrix*vec4(p, 1.0);
  gl_PointSize = max(1.0, (0.004+aSeed*0.006)*uPx/-mv.z);
  gl_Position = projectionMatrix*mv;
  vA = sin(t*3.14159)*(0.4+0.6*sin(uTime*2.0+aSeed*90.0)*0.5+0.3);
}`;
const MOTE_FS = /* glsl */`
uniform vec3 uColor; uniform float uOpacity; varying float vA;
void main(){ float d = length(gl_PointCoord-0.5); float a = smoothstep(0.5,0.0,d); gl_FragColor = vec4(uColor, a*a*vA*uOpacity); }`;

const glowing = { transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending };

export function createProjector({ y = 0.845, hipY = 0.985, haloY = 1.5, size = 0.84 } = {}) {
  const group = new THREE.Group();
  const mats = [];                                    // [material, accent?, base opacity]
  let dim = 0.95;
  const add = (g, o, accent = false) => { g.add(o); mats.push([o.material, accent, o.material.opacity * dim]); return o; };
  const TAU = Math.PI * 2;

  // ---- platform: flat ring layers that turn at different speeds ----
  const floor = new THREE.Group(); floor.position.y = y; floor.rotation.x = -Math.PI / 2; floor.scale.setScalar(size); group.add(floor);
  const layers = [0.10, -0.06, 0.16, -0.03, 0.05, -0.11].map(speed => { const g = new THREE.Group(); floor.add(g); return { g, speed }; });
  const [l0, l1, l2, l3, l4, l5] = layers.map(l => l.g);
  add(l0, ring(0.27, 0, TAU, 0.012, 0.9));                                           // emitter lip
  add(l0, ring(0.33, 0, TAU, 0.004, 0.45));
  for (let i = 0; i < 4; i++) add(l0, ring(0.385, i * TAU / 4 + 0.2, 1.1, 0.02, 0.85, { cap: 0.1 }));
  add(l1, tickRing(0.45, 96, 0.025, 0.004, 0.55, 8, 0.055));
  add(l1, ring(0.535, 0, TAU, 0.005, 0.4));
  for (const [st, len] of [[0.3, 1.5], [2.5, 1.0], [4.1, 1.6]]) add(l2, ring(0.60, st, len, 0.03, 0.75, { cap: 0.05, dash: Math.round(len * 9), fill: 0.72 }));
  add(l2, ring(0.60, 1.95, 0.4, 0.03, 0.95, { cap: 0.2 }), true);
  add(l3, ring(0.70, 0, TAU, 0.006, 0.5, { glint: 0.07 }));
  add(l3, tickRing(0.725, 180, 0.014, 0.003, 0.4, 15, 0.04));
  for (const [st, len] of [[0.0, 0.5], [1.2, 0.22], [2.2, 0.8], [3.6, 0.3], [4.4, 1.1]]) add(l4, ring(0.86, st, len, 0.045, 0.8, { cap: 0.08 }));
  add(l4, ring(0.86, 5.7, 0.28, 0.045, 0.95, { cap: 0.2 }), true);
  add(l4, ring(0.86, 3.2, 0.16, 0.045, 0.95, { cap: 0.25 }), true);
  add(l5, ring(1.02, 0, TAU, 0.004, 0.3));
  for (const [st, len] of [[0.6, 1.3], [2.6, 0.9], [4.6, 1.2]]) add(l5, ring(1.10, st, len, 0.012, 0.55, { cap: 0.1, tail: 0.6 }));
  add(l5, ring(1.24, 0, TAU, 0.003, 0.16));
  add(l5, ring(1.24, 2.0, 0.5, 0.01, 0.7, { cap: 0.2 }), true);

  const discMat = new THREE.ShaderMaterial({ ...glowing, side: THREE.DoubleSide,
    uniforms: { uColor: { value: new THREE.Color() }, uOpacity: { value: 1 }, uTime: { value: 0 }, uPulse: { value: -1 } }, vertexShader: UV_VS, fragmentShader: DISC_FS });
  const disc = new THREE.Mesh(new THREE.PlaneGeometry(2.6, 2.6), discMat); floor.add(disc);

  // ---- hip ring: the thin bright ellipse the body stands in, floating above the platform ----
  const hip = new THREE.Group(); hip.position.y = hipY; hip.rotation.x = -Math.PI / 2; group.add(hip);
  dim = 2.2;
  add(hip, ring(0.30, 0, TAU, 0.005, 0.95));
  add(hip, ring(0.318, 0, TAU, 0.0025, 0.5));
  for (let i = 0; i < 3; i++) add(hip, ring(0.288, i * TAU / 3 + 0.4, 1.3, 0.004, 0.6, { cap: 0.15, glint: 0.12 }));
  dim = 0.95;

  // ---- projection light: a soft column and motes rising in it ----
  const beamMat = new THREE.ShaderMaterial({ ...glowing, side: THREE.DoubleSide,
    uniforms: { uColor: { value: new THREE.Color() }, uOpacity: { value: 0.12 }, uTime: { value: 0 } }, vertexShader: BEAM_VS, fragmentShader: BEAM_FS });
  const beamH = 0.5;
  const beam = new THREE.Mesh(new THREE.CylinderGeometry(0.31, 0.26, beamH, 48, 1, true), beamMat);
  beam.position.y = y + beamH / 2; group.add(beam);
  const N = 140, mp = new Float32Array(N * 3), ms = new Float32Array(N);
  for (let i = 0; i < N; i++) { const a = Math.random() * TAU, r = Math.sqrt(Math.random()) * 0.3; mp[i * 3] = Math.cos(a) * r; mp[i * 3 + 2] = Math.sin(a) * r; ms[i] = Math.random(); }
  const mg = new THREE.BufferGeometry(); mg.setAttribute('position', new THREE.BufferAttribute(mp, 3)); mg.setAttribute('aSeed', new THREE.BufferAttribute(ms, 1));
  const moteMat = new THREE.ShaderMaterial({ ...glowing, uniforms: { uColor: { value: new THREE.Color() }, uOpacity: { value: 0.9 }, uTime: { value: 0 }, uPx: { value: 500 }, uHeight: { value: 0.2 } }, vertexShader: MOTE_VS, fragmentShader: MOTE_FS });
  const motes = new THREE.Points(mg, moteMat); motes.position.y = y; motes.frustumCulled = false; group.add(motes);

  // ---- floor traces: short dashes of light scattered across the ground plane, a few of them red ----
  const dp = [], dc = [], di = [];
  for (let i = 0; i < 90; i++) {
    const x = (Math.random() * 2 - 1) * 4.6, z = (Math.random() * 2 - 1) * 2.4 - 0.4;
    if (Math.hypot(x, z) < 0.95) continue;
    const len = 0.03 + Math.random() * Math.random() * 0.3, w = 0.003 + Math.random() * 0.006, red = Math.random() < 0.14, b = 0.25 + Math.random() * 0.75, k = dp.length / 3;
    dp.push(x, 0, z - w, x + len, 0, z - w, x + len, 0, z + w, x, 0, z + w);
    for (let v = 0; v < 4; v++) dc.push(red ? b : 0.12 * b, red ? 0.1 * b : 0.6 * b, red ? 0.16 * b : b);
    di.push(k, k + 1, k + 2, k, k + 2, k + 3);
  }
  const dg = new THREE.BufferGeometry(); dg.setAttribute('position', new THREE.Float32BufferAttribute(dp, 3)); dg.setAttribute('color', new THREE.Float32BufferAttribute(dc, 3)); dg.setIndex(di);
  const dashes = new THREE.Mesh(dg, new THREE.MeshBasicMaterial({ ...glowing, vertexColors: true, side: THREE.DoubleSide, opacity: 0.8 }));
  dashes.position.y = y; group.add(dashes);

  // ---- halo: instrument rings standing behind the figure ----
  const halo = new THREE.Group(); halo.position.set(0, haloY, -0.8); halo.scale.setScalar(0.44); group.add(halo);
  const h = [0.035, -0.02, 0.05, -0.012].map(speed => { const g = new THREE.Group(); halo.add(g); return { g, speed }; });
  const [h0, h1, h2, h3] = h.map(l => l.g);
  dim = 0.45;                                         // the halo stays behind the figure in brightness too
  add(h0, ring(0.98, 0, TAU, 0.004, 0.32));
  for (const [st, len] of [[0.5, 1.2], [2.4, 1.5], [4.7, 0.9]]) add(h0, ring(1.02, st, len, 0.012, 0.5, { cap: 0.08, glint: 0.05 }));
  add(h1, tickRing(1.10, 144, 0.018, 0.004, 0.35, 12, 0.05));
  for (const [st, len] of [[0.9, 0.7], [3.0, 0.5], [5.2, 0.6]]) add(h1, ring(1.20, st, len, 0.012, 0.7, { cap: 0.12 }), true);
  for (const [st, len] of [[-0.6, 1.3], [1.9, 1.0], [3.7, 1.4]]) add(h2, ring(1.26, st, len, 0.012, 0.3, { cap: 0.05, dash: Math.round(len * 22), fill: 0.6 }));
  add(h2, ring(1.34, 0, TAU, 0.003, 0.22));
  for (const [st, len] of [[0.2, 0.9], [2.9, 1.2], [5.0, 0.5]]) add(h3, ring(1.46, st, len, 0.008, 0.4, { cap: 0.1, tail: 0.5 }));
  add(h3, ring(1.58, 0.4, 0.35, 0.016, 0.7, { cap: 0.2 }), true);
  add(h3, ring(1.58, 3.5, 0.5, 0.016, 0.7, { cap: 0.2 }), true);
  add(h3, ring(1.70, 0, TAU, 0.002, 0.12));

  let pulse = -1;
  const white = new THREE.Color(0.8, 0.94, 1);
  return {
    group,
    /** Send one ring of light outward across the platform (a form change, a wake). */
    pulse() { pulse = 0; },
    update(dt, time, { audio = 0, color, accent, px = 500, power = 1 }) {
      if (pulse >= 0) { pulse += dt * 0.9; if (pulse > 1) pulse = -1; }
      for (const l of layers) l.g.rotation.z += dt * l.speed * (1 + audio * 2);
      for (const l of h) l.g.rotation.z += dt * l.speed;
      for (const [m, isAccent, op] of mats) {
        const u = m.uniforms;
        u.uColor.value.copy(isAccent ? accent : color).lerp(white, isAccent ? 0 : 0.12);
        u.uOpacity.value = op * (0.8 + audio * 0.5) * power; u.uTime.value = time; u.uAudio.value = audio;
      }
      discMat.uniforms.uColor.value.copy(color).lerp(white, 0.3); discMat.uniforms.uTime.value = time; discMat.uniforms.uPulse.value = pulse;
      discMat.uniforms.uOpacity.value = (0.7 + audio * 0.5) * power;
      beamMat.uniforms.uColor.value.copy(color); beamMat.uniforms.uTime.value = time; beamMat.uniforms.uOpacity.value = (0.10 + audio * 0.15 + (pulse >= 0 ? (1 - pulse) * 0.25 : 0)) * power;
      moteMat.uniforms.uColor.value.copy(color).lerp(white, 0.4); moteMat.uniforms.uTime.value = time; moteMat.uniforms.uPx.value = px;
      halo.scale.setScalar(1 + audio * 0.02);
    },
  };
}
