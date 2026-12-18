// ORION's two bodies as one particle system: the spherical core and the humanoid share every particle and node, so
// changing form is the same points flying between two sets of positions (never a crossfade between two objects).
//
// The humanoid is a rigged mesh built in Blender (assets-src/body/build_generated.py -> /assets/humanoid.json):
// "skin" is sampled for surface particles and drawn as a dark glass shell, "wire" gives the visible triangle
// network and its bright nodes. Points and lines are skinned in their own shaders from the skeleton's bone texture,
// because three.js only skins triangle meshes.
import * as THREE from 'three';
import { createAnimator, NOD_CLIP } from './animator.js';
import { createTablet } from './tablet.js';

const FLOOR_Y = 0.97, FADE = 0.09;          // the body dissolves into the projector between FLOOR_Y and FLOOR_Y+FADE
const CORE_Y = 1.47, CORE_R = 0.36;

const SKIN = /* glsl */`
uniform highp sampler2D uBones;
attribute vec4 aSI; attribute vec4 aSW;
mat4 boneMat(float i){
  int size = textureSize(uBones, 0).x, j = int(i)*4, x = j % size, y = j / size;
  return mat4(texelFetch(uBones, ivec2(x,y), 0), texelFetch(uBones, ivec2(x+1,y), 0),
              texelFetch(uBones, ivec2(x+2,y), 0), texelFetch(uBones, ivec2(x+3,y), 0));
}
vec3 skinned(vec3 p){
  vec4 v = vec4(p, 1.0);
  return (boneMat(aSI.x)*v*aSW.x + boneMat(aSI.y)*v*aSW.y + boneMat(aSI.z)*v*aSW.z + boneMat(aSI.w)*v*aSW.w).xyz;
}`;

// Where a particle is for the current form. uMorph 0 = core, 1 = humanoid. Each particle leaves on its own delay
// (low ones first, so the body builds upward from the projector) and swirls round the core's axis on the way.
const FORM = SKIN + /* glsl */`
uniform float uMorph; uniform vec3 uCoreC; uniform float uCoreR; uniform mat3 uCoreRot;
uniform float uTime; uniform float uAudio; uniform float uFloorY; uniform float uFade; uniform float uLoose;
attribute vec3 aSphere; attribute float aSeed; attribute float aDelay; attribute float aY;
vec3 formPos(out float m, out float low){
  m = smoothstep(aDelay*0.52, aDelay*0.52+0.48, uMorph);
  m = m*m*(3.0-2.0*m);
  vec3 s = uCoreRot*aSphere;
  float n = sin(s.x*3.1+uTime*0.9)*sin(s.y*2.7+uTime*1.1)*sin(s.z*3.3+uTime*0.7);
  float n2 = sin(s.x*7.0-uTime*2.3+s.y*5.0)*sin(s.z*6.0+uTime*1.7);
  vec3 core = uCoreC + s*uCoreR*(1.0 + n*(0.03+uAudio*0.2) + n2*uAudio*0.09);
  vec3 body = skinned(position);
  low = 1.0 - smoothstep(uFloorY, uFloorY+uFade, aY);
  // dissolving lower body: particles loosen, drift and sink toward the projector
  vec3 j = vec3(sin(aSeed*91.0+uTime*0.7), fract(aSeed*7.3+uTime*0.11)*-1.6, cos(aSeed*57.0+uTime*0.5));
  body += j*low*low*0.07*uLoose;
  vec3 p = mix(core, body, m);
  float arc = sin(m*3.14159265);
  vec3 r = p - uCoreC; float a = arc*(1.3+aSeed*2.4);
  float ca = cos(a), sa = sin(a);
  p = uCoreC + vec3(ca*r.x - sa*r.z, r.y + arc*0.12*(aSeed-0.5), sa*r.x + ca*r.z)*(1.0 + arc*0.5*(aSeed-0.25));
  return p;
}`;

const POINT_VS = FORM + /* glsl */`
attribute float aSize; attribute float aKind; attribute float aCoreSize;
uniform float uPx; uniform float uDensity;
varying float vAlpha; varying float vKind; varying float vHot; varying float vStar; varying float vBody;
void main(){
  float m, low; vec3 p = formPos(m, low);
  vec4 mv = viewMatrix*vec4(p, 1.0);
  float tw = 0.6+0.4*sin(uTime*(0.9+aSeed*2.6)+aSeed*40.0);
  float flight = sin(m*3.14159265);
  // an energy band that climbs the body
  float band = pow(0.5+0.5*sin(position.y*5.0 - uTime*1.3), 24.0)*m;
  float size = mix(aCoreSize, aSize, m)*(0.8+0.25*tw)*(1.0+uAudio*0.7+flight*0.3+band*0.3);
  gl_PointSize = max(1.2, size*uPx/-mv.z);
  gl_Position = projectionMatrix*mv;
  if (size < 0.0005) gl_Position = vec4(2.0, 2.0, 2.0, 1.0);                      // lattice switched off: its nodes vanish on the body
  if (aSeed > uDensity && aKind < 0.5) gl_Position = vec4(2.0, 2.0, 2.0, 1.0);   // density control: drop surface dust
  float below = smoothstep(uFloorY-0.10, uFloorY+0.02, aY);
  vAlpha = tw*mix(1.0, below*mix(1.0, 0.3, low), m)*(1.0+band*0.5);
  vKind = aKind; vHot = flight*0.6 + band*0.6; vStar = step(0.5, aKind)*m; vBody = m;
}`;
const POINT_FS = /* glsl */`
uniform vec3 uColor; uniform vec3 uAccent; uniform float uGain;
varying float vAlpha; varying float vKind; varying float vHot; varying float vStar; varying float vBody;
void main(){
  vec2 q = gl_PointCoord-0.5; float d = length(q);
  float a = smoothstep(0.5, 0.0, d); a *= a;
  // body nodes are stars: a tight hot centre, a soft halo and four thin rays
  float star = exp(-d*d*300.0)*1.7 + exp(-d*d*34.0)*0.16
    + (exp(-abs(q.x)*90.0)*exp(-abs(q.y)*9.0) + exp(-abs(q.y)*90.0)*exp(-abs(q.x)*9.0))*0.55*smoothstep(0.5, 0.2, d);
  a = mix(a, star, vStar);
  vec3 col = vKind > 1.5 ? mix(uAccent, vec3(1.0, 0.75, 0.75), vStar*exp(-d*d*220.0))
                         : mix(uColor, vec3(0.86, 0.96, 1.0), clamp(vKind*0.6 + vHot*0.5 + vStar*exp(-d*d*120.0), 0.0, 1.0));
  gl_FragColor = vec4(col*(0.5+0.7*a), a*vAlpha*uGain*(vKind > 0.5 ? 1.0 : mix(0.36, 0.34, vBody)));
}`;

const LINE_VS = FORM + /* glsl */`
uniform float uBodySet; uniform float uLift; uniform float uFlow; attribute float aKind;
varying float vA; varying float vPulse; varying float vRed; varying float vFlow;
void main(){
  float m, low; vec3 p = formPos(m, low);
  vec4 mv = viewMatrix*vec4(p, 1.0);
  // The body's strands are straight chords between nodes on a curved skin, so they are lifted toward the eye by
  // uLift metres, just enough that the skin does not swallow them. (It was 5 cm for every strand, which made the
  // network float in front of the body and slide against it as he moved: the lattice that "did not fit".)
  if (uBodySet > 0.5) mv.xyz *= 1.0 - uLift*m/length(mv.xyz);
  vRed = step(1.5, aKind);
  gl_Position = projectionMatrix*mv;
  float formed = uBodySet > 0.5 ? smoothstep(0.55, 1.0, m) : 1.0 - smoothstep(0.0, 0.4, m);
  float below = smoothstep(uFloorY-0.05, uFloorY+0.05, aY);
  vA = formed*(uBodySet > 0.5 ? below*(1.0-low*0.8) : 1.0);
  vPulse = uBodySet > 0.5 ? pow(0.5+0.5*sin(position.y*5.0 - uTime*1.3), 24.0)*0.6 : 0.5+0.5*sin(aSeed*30.0+uTime*1.3);
  // Light moving through the network: two slow waves cross the body in different directions, and every node has its
  // own beat. Each is worked out at the nodes and runs along the strands between them, so the lines are never
  // evenly lit: dim for the most part, with brightness travelling through them.
  float beat = aSeed*6.2831;
  vFlow = uBodySet > 0.5 ? uFlow*(pow(0.5+0.5*sin(position.y*8.0 + position.x*3.5 - uTime*1.5 + beat*0.35), 4.0)
    + 0.8*pow(0.5+0.5*sin(position.x*9.0 - position.z*6.0 + position.y*2.0 + uTime*1.05 + beat*0.6), 5.0)
    + 0.35*(0.5+0.5*sin(uTime*(0.7+aSeed*1.3) + beat*3.0))) : 0.0;
}`;
const LINE_FS = /* glsl */`
uniform vec3 uColor; uniform float uOpacity; uniform float uGain; uniform float uFlow;
uniform vec3 uAccent;
varying float vA; varying float vPulse; varying float vRed; varying float vFlow;
void main(){
  vec3 col = mix(mix(mix(uColor, vec3(0.30, 0.66, 1.0), 0.5), vec3(0.6,0.85,1.0), clamp(vPulse*0.25 + vFlow*0.3, 0.0, 1.0)), uAccent, smoothstep(0.35, 0.9, vRed));
  gl_FragColor = vec4(col, vA*uOpacity*uGain*(mix(0.75, 0.30, step(0.5, uFlow)) + vPulse*1.1 + vFlow*1.6));
}`;

const SHELL_VS = /* glsl */`
#include <common>
#include <skinning_pars_vertex>
attribute float aY; attribute float aCurv;
varying vec3 vN; varying vec3 vV; varying float vY; varying vec3 vP; varying vec3 vVP; varying float vCurv;
void main(){
  #include <beginnormal_vertex>
  #include <skinbase_vertex>
  #include <skinnormal_vertex>
  #include <defaultnormal_vertex>
  #include <begin_vertex>
  #include <skinning_vertex>
  vec4 mv = modelViewMatrix*vec4(transformed, 1.0);
  vN = transformedNormal; vV = -mv.xyz; vY = aY; vP = position; vVP = mv.xyz; vCurv = aCurv;
  gl_Position = projectionMatrix*mv;
}`;
// The body in the reference is black glass drawn by its own light: a saturated blue glow that gathers toward every
// outline, a white-hot line on the outline itself, and thin blue lines in the valleys between muscles.
const SHELL_FS = /* glsl */`
uniform vec3 uColor; uniform float uShell; uniform float uFloorY; uniform float uFade; uniform float uTime; uniform float uGain;
varying vec3 vN; varying vec3 vV; varying float vY; varying vec3 vP; varying vec3 vVP; varying float vCurv;
float hash(vec2 p){ return fract(sin(dot(p, vec2(12.9898, 78.233)))*43758.5453); }
void main(){
  float keep = smoothstep(uFloorY, uFloorY+uFade, vY)*uShell;
  if (keep < hash(gl_FragCoord.xy)) discard;                      // dithered dissolve keeps the depth buffer honest
  // Every number below is kept finite and inside its range. One pixel that is "not a number" (the length of a
  // normal that came out zero, or a power of something a hair below zero where the skin faces the eye exactly) is
  // invisible by itself, but the bloom blurs it over most of the view and the whole picture goes black for that
  // frame: the blink the owner saw "from time to time" (found 25 Nov 2026 with scripts/check_blink_browser.py).
  float nl = length(vN), vl = length(vV);
  vec3 V = vl > 1e-9 ? vV/vl : vec3(0.0, 0.0, 1.0);
  vec3 n = nl > 1e-9 ? vN/nl : V; if (!gl_FrontFacing) n = -n;
  float f = clamp(1.0 - max(dot(n, V), 0.0), 0.0, 1.0);
  // skin stretched by a raised arm keeps smooth normals that lie about where it faces; the triangle itself does not
  vec3 gn = cross(dFdx(vVP), dFdy(vVP)); float gnl = length(gn);
  float fg = gnl > 1e-18 ? 1.0 - abs(dot(gn/gnl, V)) : 1.0;
  f = clamp(min(f, fg + 0.22), 0.0, 1.0);
  float front = gl_FrontFacing ? 1.0 : 0.12;                      // inside faces seen through a fold stay dark
  float glow = pow(f, 3.2)*0.34;                                  // the blue that gathers toward an outline
  float line = pow(f, 6.0)*1.3;                                  // the outline itself
  float hot = pow(f, 16.0)*0.9;                                   // and its white core
  float valley = smoothstep(0.55, 0.95, vCurv)*(0.4 + 0.6*(1.0 - f));
  float band = pow(0.5+0.5*sin(vP.y*5.0 - uTime*1.3), 24.0);
  float under = pow(max(-n.y, 0.0), 3.0);
  vec3 deep = uColor*vec3(0.55, 0.85, 1.0);
  vec3 col = vec3(0.0, 0.0035, 0.011)
    + (deep*glow + uColor*line*vec3(1.6, 1.25, 1.0) + vec3(0.75, 0.92, 1.0)*hot)*front*uGain
    + uColor*(valley*0.5 + band*0.04 + under*0.04)*uGain;
  if (any(isnan(col)) || any(isinf(col))) col = vec3(0.0, 0.0035, 0.011);      // the last guard: never hand the bloom a bad pixel
  gl_FragColor = vec4(col, 1.0);
}`;

/** How deep in a valley each vertex sits, 0..1: its neighbours stand above it along its normal. Smoothed twice. */
function valleys(pos, idx, nor) {
  const n = pos.length / 3, sum = new Float32Array(n * 3), cnt = new Uint16Array(n), len = new Float32Array(n);
  for (let i = 0; i < idx.length; i += 3) for (let k = 0; k < 3; k++) {
    const a = idx[i + k], b = idx[i + (k + 1) % 3];
    for (const [p, q] of [[a, b], [b, a]]) {
      sum[p * 3] += pos[q * 3]; sum[p * 3 + 1] += pos[q * 3 + 1]; sum[p * 3 + 2] += pos[q * 3 + 2]; cnt[p]++;
      len[p] += Math.hypot(pos[q * 3] - pos[p * 3], pos[q * 3 + 1] - pos[p * 3 + 1], pos[q * 3 + 2] - pos[p * 3 + 2]);
    }
  }
  let c = new Float32Array(n);
  for (let i = 0; i < n; i++) if (cnt[i]) {
    const lx = sum[i * 3] / cnt[i] - pos[i * 3], ly = sum[i * 3 + 1] / cnt[i] - pos[i * 3 + 1], lz = sum[i * 3 + 2] / cnt[i] - pos[i * 3 + 2];
    c[i] = (lx * nor[i * 3] + ly * nor[i * 3 + 1] + lz * nor[i * 3 + 2]) / (len[i] / cnt[i]);
  }
  for (let pass = 0; pass < 3; pass++) {
    const acc = new Float32Array(n), m = new Uint16Array(n);
    for (let i = 0; i < idx.length; i += 3) for (let k = 0; k < 3; k++) { const a = idx[i + k], b = idx[i + (k + 1) % 3]; acc[a] += c[b]; m[a]++; acc[b] += c[a]; m[b]++; }
    const next = new Float32Array(n);
    for (let i = 0; i < n; i++) next[i] = m[i] ? c[i] * 0.4 + acc[i] / m[i] * 0.6 : c[i];
    c = next;
  }
  const top = Float32Array.from(c).sort()[Math.floor(n * 0.975)] || 1;
  for (let i = 0; i < n; i++) c[i] = Math.min(1, Math.max(0, c[i] / top));
  return c;
}

/** Unique edges of an indexed triangle list, as line indices. */
function meshEdges(idx) {
  const seen = new Set(), out = [];
  for (let i = 0; i < idx.length; i += 3) for (let k = 0; k < 3; k++) {
    const a = idx[i + k], b = idx[i + (k + 1) % 3], key = a < b ? a * 65536 + b : b * 65536 + a;
    if (!seen.has(key)) { seen.add(key); out.push(a, b); }
  }
  return out;
}

/** k nearest neighbours among the first n points of a flat xyz array, as line indices (built once, never per frame). */
function nearestEdges(pos, n, k) {
  const seen = new Set(), out = [];
  for (let i = 0; i < n; i++) {
    const best = [];
    for (let j = 0; j < n; j++) {
      if (j === i) continue;
      const dx = pos[j * 3] - pos[i * 3], dy = pos[j * 3 + 1] - pos[i * 3 + 1], dz = pos[j * 3 + 2] - pos[i * 3 + 2], d = dx * dx + dy * dy + dz * dz;
      if (best.length < k) { best.push([d, j]); best.sort((a, b) => a[0] - b[0]); }
      else if (d < best[k - 1][0]) { best[k - 1] = [d, j]; best.sort((a, b) => a[0] - b[0]); }
    }
    for (const [, j] of best) { const key = i < j ? i * 65536 + j : j * 65536 + i; if (!seen.has(key)) { seen.add(key); out.push(i, j); } }
  }
  return out;
}

/** Sphere targets: evenly spread points handed out so each particle flies to roughly its own side of the core. */
function sphereTargets(pos, n, radius) {
  const order = [...Array(n).keys()].map(i => {
    const x = pos[i * 3], y = pos[i * 3 + 1] - CORE_Y, z = pos[i * 3 + 2], l = Math.hypot(x, y, z) || 1;
    return { i, lat: y / l, lon: Math.atan2(z, x) };
  });
  const fib = [...Array(n).keys()].map(i => {
    const y = 1 - (i + 0.5) / n * 2, r = Math.sqrt(1 - y * y), th = i * 2.39996323;
    return { x: Math.cos(th) * r, y, z: Math.sin(th) * r, lon: Math.atan2(Math.sin(th) * r, Math.cos(th) * r) };
  });
  // pair by latitude band, then by longitude inside the band
  order.sort((a, b) => b.lat - a.lat); fib.sort((a, b) => b.y - a.y);
  const out = new Float32Array(n * 3), band = Math.max(8, Math.round(Math.sqrt(n) * 1.6));
  for (let s = 0; s < n; s += band) {
    const A = order.slice(s, s + band).sort((a, b) => a.lon - b.lon), B = fib.slice(s, s + band).sort((a, b) => a.lon - b.lon);
    A.forEach((a, k) => {
      const f = B[k], rr = radius(a.i);
      out[a.i * 3] = f.x * rr; out[a.i * 3 + 1] = f.y * rr; out[a.i * 3 + 2] = f.z * rr;
    });
  }
  return out;
}

function rand(seed) { let s = seed >>> 0; return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296); }

// The body is rebuilt under the same file name and the server sends it without a cache rule, so it is always
// re-checked with it ('no-cache'): a browser must never show yesterday's body.
export async function loadHumanoid(url = '/assets/humanoid.json') {
  const r = await fetch(url, { cache: 'no-cache' });
  if (!r.ok) throw new Error(`humanoid asset: HTTP ${r.status}`);
  return r.json();
}

/** Give an embodiment every baked clip under `base` (ui/assets/clips, listed in index.json; the studio's library is
 *  ui/assets/clips/library); returns the names that loaded. */
export async function loadClips(emb, base = '/assets/clips') {
  const list = await fetch(`${base}/index.json`, { cache: 'no-cache' }).then(r => (r.ok ? r.json() : []));
  // all at once, and one clip that fails does not take the others with it
  const got = await Promise.allSettled(list.map(name => fetch(`${base}/${name}.json`, { cache: 'no-cache' })
    .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })));
  const loaded = [];
  got.forEach((g, i) => { if (g.status === 'fulfilled') { emb.addClip(g.value); loaded.push(list[i]); } else console.error(`clip ${list[i]} not loaded:`, g.reason?.message || g.reason); });
  // the recorded nod the body adds to its head by itself lives in the studio's library: it is always loaded
  if (base === '/assets/clips' && !emb.clips.includes(NOD_CLIP)) {
    const r = await fetch(`${base}/library/${NOD_CLIP}.json`, { cache: 'no-cache' }).catch(() => null);
    if (r && r.ok) emb.addClip(await r.json()); else console.error(`the nod clip ${NOD_CLIP} was not loaded`);
  }
  return loaded;
}

/**
 * Build the embodiment. `data` is the humanoid asset; the returned object owns a root group to add to the scene.
 * update(dt, time, { audio, px }) must run every frame before rendering.
 */
/** Whether the body wears its lattice. On again since 25 Nov 2026 (it was off while the owner inspected the models);
 *  ?lattice=0 on the HUD or the lab takes it off. */
export const LATTICE = true;

export function createEmbodiment(data, { glow, surface = 16000, lattice = LATTICE } = {}) {
  const root = new THREE.Group();
  const rnd = rand(7);

  // ---- skeleton: every bone axis-aligned at rest, so a bone's rotation is simply its turn away from rest ----
  const bones = data.bones.map(b => { const o = new THREE.Bone(); o.name = b.name; return o; });
  const B = {};
  data.bones.forEach((b, i) => {
    const p = b.parent >= 0 ? data.bones[b.parent].head : [0, 0, 0];
    bones[i].position.set(b.head[0] - p[0], b.head[1] - p[1], b.head[2] - p[2]);
    (b.parent >= 0 ? bones[b.parent] : root).add(bones[i]);
    B[b.name] = bones[i];
  });
  const skeleton = new THREE.Skeleton(bones, data.bones.map(b => new THREE.Matrix4().makeTranslation(-b.head[0], -b.head[1], -b.head[2])));
  skeleton.computeBoneTexture();
  const U = {
    uBones: { value: skeleton.boneTexture }, uMorph: { value: 0 }, uCoreC: { value: new THREE.Vector3(0, CORE_Y, 0) },
    uCoreR: { value: CORE_R }, uCoreRot: { value: new THREE.Matrix3() }, uTime: { value: 0 }, uAudio: { value: 0 },
    uFloorY: { value: FLOOR_Y }, uFade: { value: FADE }, uLoose: { value: 1 }, uPx: { value: 500 }, uDensity: { value: 1 },
    uColor: { value: new THREE.Color(0.05, 0.40, 1.0) }, uAccent: { value: new THREE.Color(1.0, 0.16, 0.24) }, uGain: { value: 1 },
  };

  // ---- shell: dark glass body with a rim of light; hides what is behind it ----
  const skin = data.skin, wire = data.wire;
  const sg = new THREE.BufferGeometry();
  sg.setAttribute('position', new THREE.Float32BufferAttribute(skin.pos, 3));
  sg.setAttribute('skinIndex', new THREE.Uint16BufferAttribute(skin.si, 4));
  sg.setAttribute('skinWeight', new THREE.Float32BufferAttribute(skin.sw, 4));
  sg.setIndex(skin.idx); sg.computeVertexNormals();
  sg.setAttribute('aCurv', new THREE.BufferAttribute(valleys(skin.pos, skin.idx, sg.attributes.normal.array), 1));
  // height used for the dissolve: the real rest height, except that arms and hands never dissolve
  const ARM = new Set(data.bones.map((b, i) => /^(upperarm|forearm|hand|thumb|index|middle|ring|pinky)/.test(b.name) ? i : -1).filter(i => i >= 0));
  const HANDS = new Set(data.bones.map((b, i) => /^(hand|thumb|index|middle|ring|pinky)/.test(b.name) ? i : -1).filter(i => i >= 0));
  const liftArms = (y, si4, sw4, o) => { let a = 0; for (let k = 0; k < 4; k++) if (ARM.has(si4[o + k])) a += sw4[o + k]; return y + Math.min(1, a * 2.5) * 5; };
  sg.setAttribute('aY', new THREE.Float32BufferAttribute(Float32Array.from({ length: skin.pos.length / 3 }, (_, i) => liftArms(skin.pos[i * 3 + 1], skin.si, skin.sw, i * 4)), 1));
  const shellMat = new THREE.ShaderMaterial({
    uniforms: { uColor: U.uColor, uShell: { value: 0 }, uFloorY: U.uFloorY, uFade: U.uFade, uTime: U.uTime, uGain: U.uGain },
    vertexShader: SHELL_VS, fragmentShader: SHELL_FS, side: THREE.DoubleSide,
    polygonOffset: true, polygonOffsetFactor: 2, polygonOffsetUnits: 4,
  });
  const shell = new THREE.SkinnedMesh(sg, shellMat);
  shell.bind(skeleton, new THREE.Matrix4()); shell.frustumCulled = false; shell.renderOrder = 1; shell.visible = false;
  root.add(shell);

  // ---- one buffer for everything that glows: wire nodes first, then surface particles ----
  const fineMesh = data.fine || { pos: [], idx: [], si: [], sw: [] }, fineN = fineMesh.pos.length / 3;
  const nodes = wire.pos.length / 3, total = nodes + fineN + surface;
  const pos = new Float32Array(total * 3), si = new Float32Array(total * 4), sw = new Float32Array(total * 4);
  const aSize = new Float32Array(total), aSeed = new Float32Array(total), aKind = new Float32Array(total), aDelay = new Float32Array(total);
  const aCoreSize = new Float32Array(total), coreNodes = Math.min(total, 1800);     // the core keeps a dense shell of nodes
  // wire nodes, pushed a few millimetres off the smooth skin so the network is never buried in it. Thin parts get
  // less: 12 mm on each side of a 6 cm wrist made the wrists and fingers look half as thick again.
  const FINGERS = new Set(data.bones.map((b, i) => /^(thumb|index|middle|ring|pinky)/.test(b.name) ? i : -1).filter(i => i >= 0));
  const FOREARM = new Set(data.bones.map((b, i) => /^forearm/.test(b.name) ? i : -1).filter(i => i >= 0));
  const HEADB = data.bones.findIndex(b => b.name === 'head');
  const proud = lead => FINGERS.has(lead) ? 0.0015 : HANDS.has(lead) ? 0.002 : FOREARM.has(lead) ? 0.003 : lead === HEADB ? 0.003 : ARM.has(lead) ? 0.004 : 0.005;
  const wg = new THREE.BufferGeometry();
  wg.setAttribute('position', new THREE.Float32BufferAttribute(wire.pos, 3)); wg.setIndex(wire.idx); wg.computeVertexNormals();
  const wn = wg.attributes.normal.array;
  for (let i = 0; i < nodes; i++) {
    const off = proud(wire.si[i * 4]);
    for (let k = 0; k < 3; k++) pos[i * 3 + k] = wire.pos[i * 3 + k] + wn[i * 3 + k] * off;
    for (let k = 0; k < 4; k++) { si[i * 4 + k] = wire.si[i * 4 + k]; sw[i * 4 + k] = wire.sw[i * 4 + k]; }
    // Small points of light, as on his face; a few a little brighter; about one in eleven red. (The large white stars
    // of the earlier lattice are gone: the owner found the outer network too loud.)
    const rank = rnd();
    // the outer network's joints: faint specks only (26 Nov 2026, the owner: "remove his outer lattice or make it even
    // less noticeable"); a few are a touch brighter so the body still glints
    aSize[i] = rank < 0.06 ? 0.010 + rnd() * 0.003 : 0.005 + rnd() * 0.003; aKind[i] = rnd() < 0.09 ? 2 : 1;
  }
  wg.dispose();
  for (let j = 0; j < fineN; j++) {                    // the fine network's corners: faint specks, some red
    const i = nodes + j;
    for (let k = 0; k < 3; k++) pos[i * 3 + k] = fineMesh.pos[j * 3 + k];
    for (let k = 0; k < 4; k++) { si[i * 4 + k] = fineMesh.si[j * 4 + k]; sw[i * 4 + k] = fineMesh.sw[j * 4 + k]; }
    aSize[i] = 0.006 + rnd() * 0.006; aKind[i] = rnd() < 0.05 ? 2 : 0;
  }
  // surface particles, by triangle area (the dissolving legs get fewer)
  const tris = skin.idx.length / 3, cdf = new Float32Array(tris), P = skin.pos;
  let acc = 0;
  for (let t = 0; t < tris; t++) {
    const a = skin.idx[t * 3] * 3, b = skin.idx[t * 3 + 1] * 3, c = skin.idx[t * 3 + 2] * 3;
    const ux = P[b] - P[a], uy = P[b + 1] - P[a + 1], uz = P[b + 2] - P[a + 2], vx = P[c] - P[a], vy = P[c + 1] - P[a + 1], vz = P[c + 2] - P[a + 2];
    const area = Math.hypot(uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx);
    const y = (P[a + 1] + P[b + 1] + P[c + 1]) / 3;
    const lead = skin.si[skin.idx[t * 3] * 4];           // fingers carry the densest dust, as in the reference; the palm and
    //                                                      wrist less than before (5x there read as a thick glowing cuff)
    acc += area * (FINGERS.has(lead) ? 4 : HANDS.has(lead) ? 2 : ARM.has(lead) ? 1.5 : y < FLOOR_Y - 0.12 ? 0 : y < FLOOR_Y + FADE ? 0.6 : 1); cdf[t] = acc;
  }
  for (let n = nodes + fineN; n < total; n++) {
    const r = rnd() * acc; let lo = 0, hi = tris - 1;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (cdf[mid] < r) lo = mid + 1; else hi = mid; }
    let u = rnd(), v = rnd(); if (u + v > 1) { u = 1 - u; v = 1 - v; }
    const w = 1 - u - v, ia = skin.idx[lo * 3], ib = skin.idx[lo * 3 + 1], ic = skin.idx[lo * 3 + 2];
    for (let k = 0; k < 3; k++) pos[n * 3 + k] = P[ia * 3 + k] * w + P[ib * 3 + k] * u + P[ic * 3 + k] * v;
    const near = w >= u && w >= v ? ia : u >= v ? ib : ic;
    for (let k = 0; k < 4; k++) { si[n * 4 + k] = skin.si[near * 4 + k]; sw[n * 4 + k] = skin.sw[near * 4 + k]; }
    aSize[n] = 0.0032 + rnd() * 0.0038; aKind[n] = rnd() < 0.03 ? 2 : 0;
  }
  const aY = new Float32Array(total);
  for (let i = 0; i < total; i++) {
    aSeed[i] = rnd(); aY[i] = liftArms(pos[i * 3 + 1], si, sw, i * 4);
    aCoreSize[i] = i < coreNodes ? (rnd() < 0.09 ? 0.026 : 0.010 + rnd() * 0.007) : 0.0045 + rnd() * 0.0045;
    aDelay[i] = Math.min(1, Math.max(0, ((pos[i * 3 + 1] - FLOOR_Y) / 1.2) * 0.75 + aSeed[i] * 0.25));
  }
  // core positions: nodes make the shell of the sphere, dust fills a looser shell and the interior
  const sphere = new Float32Array(total * 3);
  sphere.set(sphereTargets(pos, nodes, () => 0.96 + rnd() * 0.08), 0);
  const dust = sphereTargets(pos.subarray(nodes * 3), fineN + surface, i => i < coreNodes - nodes ? 0.96 + rnd() * 0.08 : rnd() < 0.16 ? 0.25 + rnd() * 0.5 : 0.86 + rnd() * 0.22);
  sphere.set(dust, nodes * 3);

  const g = new THREE.BufferGeometry();
  g.setAttribute('position', new THREE.BufferAttribute(pos, 3));
  g.setAttribute('aSI', new THREE.BufferAttribute(si, 4)); g.setAttribute('aSW', new THREE.BufferAttribute(sw, 4));
  g.setAttribute('aSphere', new THREE.BufferAttribute(sphere, 3));
  g.setAttribute('aSize', new THREE.BufferAttribute(aSize, 1)); g.setAttribute('aSeed', new THREE.BufferAttribute(aSeed, 1));
  g.setAttribute('aKind', new THREE.BufferAttribute(aKind, 1)); g.setAttribute('aDelay', new THREE.BufferAttribute(aDelay, 1));
  g.setAttribute('aCoreSize', new THREE.BufferAttribute(aCoreSize, 1)); g.setAttribute('aY', new THREE.BufferAttribute(aY, 1));
  const glowing = { transparent: true, depthWrite: false, depthTest: true, blending: THREE.AdditiveBlending };
  const points = new THREE.Points(g, new THREE.ShaderMaterial({ ...glowing, uniforms: U, vertexShader: POINT_VS, fragmentShader: POINT_FS }));
  points.frustumCulled = false; points.renderOrder = 3; root.add(points);

  const lineSet = (index, bodySet, opacity, lift = 0, flow = 0) => {
    const lg = new THREE.BufferGeometry();
    for (const n of ['position', 'aSI', 'aSW', 'aSphere', 'aSeed', 'aDelay', 'aKind', 'aY']) lg.setAttribute(n, g.attributes[n]);
    lg.setIndex(index);
    const m = new THREE.ShaderMaterial({ ...glowing, uniforms: { ...U, uLoose: { value: 0 }, uBodySet: { value: bodySet }, uOpacity: { value: opacity }, uLift: { value: lift }, uFlow: { value: flow } }, vertexShader: LINE_VS, fragmentShader: LINE_FS });
    const o = new THREE.LineSegments(lg, m); o.frustumCulled = false; o.renderOrder = 2; root.add(o); return o;
  };
  // the face stays clean: no strands across it, only the eyes
  const faceY = data.eyes ? data.eyes[0][1] - 0.13 : 9;
  const onFace = i => pos[i * 3 + 1] > faceY && pos[i * 3 + 2] > 0.045;
  const allEdges = meshEdges(wire.idx), bodyEdges = [];
  for (let i = 0; i < allEdges.length; i += 2) if (!(onFace(allEdges[i]) && onFace(allEdges[i + 1]))) bodyEdges.push(allEdges[i], allEdges[i + 1]);
  for (let i = 0; i < nodes; i++) if (onFace(i)) { aSize[i] *= 0.35; aKind[i] = 1; }
  g.attributes.aSize.needsUpdate = true;
  // As the owner asked after seeing it (25 Nov 2026): the lattice is what was on his face, everywhere. A fine network
  // lying on the skin, faint; over it the wider network, barely there; light moving through both. Lines are one
  // pixel wide, the thinnest a screen draws, so "thinner" is done with faintness: dim lines also bloom less.
  // The outer network's own lines are taken off (OUTER_LINES = 0): only its faint joints and the fine network remain.
  const OUTER_LINES = 0;
  const bodyLines = lineSet(bodyEdges, 1, OUTER_LINES, 0.010, 1);
  const fineLines = lineSet(meshEdges(fineMesh.idx).map(i => i + nodes), 1, 0.05, 0.005, 1);
  const coreLines = lineSet(nearestEdges(sphere, coreNodes, 3), 0, 0.2);
  // The lattice (the triangle network, its star nodes and the fine network) can be taken off the body, leaving the
  // glass skin and its dust, so the model itself can be looked at. The core sphere keeps its nodes either way.
  const latticeSize = aSize.slice(0, nodes + fineN);
  let latticeOn = true;
  function setLattice(on) {
    latticeOn = !!on; fineLines.visible = latticeOn; bodyLines.visible = latticeOn && OUTER_LINES > 0;
    for (let i = 0; i < nodes + fineN; i++) aSize[i] = latticeOn ? latticeSize[i] : 0;
    g.attributes.aSize.needsUpdate = true;
  }
  if (!lattice) setLattice(false);

  // ---- face and chest: the only solid light on the body ----
  const lit = new THREE.MeshBasicMaterial({ color: 0xe6f6ff, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide });
  // front surface of the bind pose near (x, y); the radius grows until it finds skin, so a coarse mesh cannot lose the light
  const surfaceZ = (x, y, r) => {
    for (; r < 0.3; r *= 1.6) { let z = -9; for (let i = 0; i < P.length; i += 3) if (Math.abs(P[i] - x) < r && Math.abs(P[i + 1] - y) < r && P[i + 2] > z) z = P[i + 2]; if (z > -9) return z; }
    return 0.12;
  };
  const head = data.bones.find(b => b.name === 'head').head, chest = data.bones.find(b => b.name === 'chest').head;
  const eyes = [];
  for (const s of [1, -1]) {
    // a narrow blade, low at the nose and swept up toward the temple
    // The blade's outline, densely stepped, then laid onto the face: every point takes the depth of the skin under
    // it, so the eye follows the curve of whatever head the asset has. Low at the nose, swept up to the temple.
    const eye = data.eyes ? data.eyes[s > 0 ? 0 : 1] : [0.034 * s, 1.772, 0];
    // a long blade: its point low beside the centre strip, its tail up at the temple (corners relative to the eye)
    const corners = data.eyeShape || [[-0.034, -0.019], [0.003, -0.011], [0.040, 0.017], [0.036, 0.027], [-0.004, 0.007]], outline = [];
    corners.forEach((c, i) => { const n = corners[(i + 1) % corners.length]; for (let t = 0; t < 6; t++) outline.push(new THREE.Vector2(c[0] + (n[0] - c[0]) * t / 6, c[1] + (n[1] - c[1]) * t / 6)); });
    const eg = new THREE.ShapeGeometry(new THREE.Shape(outline)), ep = eg.attributes.position;
    const ox = eye[0], oy = eye[1];
    for (let i = 0; i < ep.count; i++) {
      const wx = ox + ep.getX(i) * s, wy = oy + ep.getY(i);
      ep.setXYZ(i, wx - head[0], wy - head[1], surfaceZ(wx, wy, 0.008) + 0.007 - head[2]);
    }
    const e = new THREE.Mesh(eg, lit); B.head.add(e); eyes.push(e);
  }
  // when the head has real eye slits, the light sits on their floors (the asset says where)
  if (data.eyePoly) {
    for (const e of eyes) { B.head.remove(e); e.geometry.dispose(); }
    eyes.length = 0;
    for (const poly of data.eyePoly) {
      const eg = new THREE.BufferGeometry().setFromPoints(poly.map(q => new THREE.Vector3(q[0] - head[0], q[1] - head[1], q[2] - head[2])));
      // The outline runs along the slit's lower edge and back along its upper edge, so it is filled as a strip between
      // the two. (A fan from the inner corner filled everything between that corner and the outline: on a curved slit
      // that put white triangles on the cheek.)
      const strip = [], n = poly.length;
      for (let i = 0; i < n / 2 - 1; i++) strip.push(i, i + 1, n - 1 - i, i + 1, n - 2 - i, n - 1 - i);
      eg.setIndex(strip);
      const e = new THREE.Mesh(eg, lit); B.head.add(e); eyes.push(e);
    }
  }
  // The eyes narrow and widen. Each eye's light is a strip between the slit's lower and upper edge; narrowing brings
  // the two edges together (the upper one more, like a lid), widening parts them. `open` is 1 at rest.
  const eyeRest = eyes.map(e => Float32Array.from(e.geometry.attributes.position.array));
  let eyeDrawn = 1;
  function openEyes(open) {
    if (Math.abs(open - eyeDrawn) < 0.003) return;
    eyeDrawn = open;
    eyes.forEach((e, k) => {
      const p = e.geometry.attributes.position, a = p.array, r = eyeRest[k], n = p.count;
      if (data.eyePoly) {
        for (let i = 0; i < n >> 1; i++) for (let c = 0, j = n - 1 - i; c < 3; c++) {       // point i on the lower edge faces point j on the upper
          const d = r[j * 3 + c] - r[i * 3 + c];
          a[i * 3 + c] = r[i * 3 + c] + d * 0.3 * (1 - open); a[j * 3 + c] = r[j * 3 + c] - d * 0.7 * (1 - open);
        }
      } else {
        let cy = 0; for (let i = 0; i < n; i++) cy += r[i * 3 + 1] / n;
        for (let i = 0; i < n; i++) a[i * 3 + 1] = cy + (r[i * 3 + 1] - cy) * open;
      }
      p.needsUpdate = true;
    });
  }
  // what the eyes do: a resting opening for each state, a look asked for from outside for a while (look()), and now
  // and then a narrowing or a widening of their own, so the face is never a fixed mask
  const EYE_STATE = { thinking: 0.72, listening: 1.1, warning: 0.62 };
  const eye = { open: 1, asked: 1, askedFor: 0, own: 1, ownFor: 0, wait: 3 + Math.random() * 5 };
  function moveEyes(dt) {
    eye.askedFor -= dt; eye.ownFor -= dt; eye.wait -= dt;
    if (eye.wait <= 0) {
      const narrow = Math.random() < 0.65;
      eye.own = narrow ? 0.6 + Math.random() * 0.16 : 1.2 + Math.random() * 0.12;
      eye.ownFor = narrow ? 0.9 + Math.random() * 1.3 : 0.6 + Math.random() * 0.7;
      eye.wait = eye.ownFor + 4 + Math.random() * 8;
    }
    const rest = EYE_STATE[state] ?? 1;
    const want = eye.askedFor > 0 ? eye.asked : eye.ownFor > 0 ? rest * eye.own : rest;
    eye.open += (THREE.MathUtils.clamp(want, 0.45, 1.35) - eye.open) * (1 - Math.exp(-dt * 9));
    openEyes(eye.open);
  }
  // the lines the references draw on the face (the centre wedge, the cheek edge, the jaw), riding on the head
  const faceLines = (data.headLines || []).map(L => {
    const lg = new THREE.BufferGeometry().setFromPoints(L.pts.map(q => new THREE.Vector3(q[0] - head[0], q[1] - head[1], q[2] - head[2])));
    const line = new THREE.Line(lg, new THREE.LineBasicMaterial({ color: L.color === 'r' ? 0xff3848 : 0x58b4ff, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false }));
    line.userData.gain = L.color === 'r' ? 0.75 : 0.9; B.head.add(line); return line;
  });
  // a chevron: two swept wings meeting in a point, notched at the top
  const tri = new THREE.Shape(); tri.moveTo(-0.066, 0.042); tri.lineTo(0, 0.010); tri.lineTo(0.066, 0.042); tri.lineTo(0.012, -0.014); tri.lineTo(0, -0.074); tri.lineTo(-0.012, -0.014); tri.closePath();
  const heart = new THREE.Mesh(new THREE.ShapeGeometry(tri), lit);
  const heartY = data.bones.find(b => b.name === 'upperarm.L').head[1] - 0.115; heart.scale.setScalar(0.8);
  heart.position.set(0, heartY - chest[1], surfaceZ(0, heartY, 0.05) + 0.004 - chest[2]); B.chest.add(heart);
  // the reference's emblem burns red along its left wing
  const wing = new THREE.Shape(); wing.moveTo(-0.070, 0.046); wing.lineTo(-0.004, 0.012); wing.lineTo(-0.014, -0.016); wing.closePath();
  const redWing = new THREE.Mesh(new THREE.ShapeGeometry(wing), new THREE.MeshBasicMaterial({ color: 0xff2030, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, side: THREE.DoubleSide }));
  redWing.position.z = -0.001; heart.add(redWing);
  const heartGlow = new THREE.Sprite(new THREE.SpriteMaterial({ map: glow, color: 0x7fd4ff, transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, depthTest: false }));
  heartGlow.scale.setScalar(0.16); heart.add(heartGlow);

  // ---- the core's own light: a nucleus that becomes the chest light when the body forms ----
  const nucleus = new THREE.Sprite(new THREE.SpriteMaterial({ map: glow, color: 0x58c8ff, transparent: true, opacity: 0.7, blending: THREE.AdditiveBlending, depthWrite: false, depthTest: false }));
  const hot = new THREE.Sprite(new THREE.SpriteMaterial({ map: glow, color: 0xffffff, transparent: true, opacity: 0.8, blending: THREE.AdditiveBlending, depthWrite: false, depthTest: false }));
  root.add(nucleus, hot);

  // ---- behaviour ----
  // How the body moves is animator.js: the clips the owner chose on Mixamo, played exactly as baked (one looping,
  // others once over it), and in mirror mode the owner seen through the camera. This file draws the body. Without a clip the body
  // stands in its T-pose. The state only changes the body's colour and brightness.
  const anim = createAnimator(data, B);
  const tablet = createTablet(); root.add(tablet.group);
  let wantTablet = 0;
  let state = 'idle', morph = 0, morphTarget = 0, morphSpeed = 0.42, level = 0;
  const coreEuler = new THREE.Euler(0.25, 0, 0.12), coreM4 = new THREE.Matrix4();
  const baseColor = new THREE.Color(0.05, 0.40, 1.0), warnColor = new THREE.Color(1.0, 0.2, 0.26), thinkColor = new THREE.Color(0.14, 0.52, 1.0);
  const _c = new THREE.Vector3(), _w = new THREE.Vector3();
  function setState(name) { state = name; }

  function update(dt, time, { audio = 0, px = 500 } = {}) {
    level += (audio - level) * Math.min(1, dt * 12);
    const dm = morphTarget - morph;
    if (dm) morph += Math.sign(dm) * Math.min(Math.abs(dm), dt * morphSpeed);
    if (morph > 0.02) anim.update(dt);
    // the clip has posed the body; the tablet then puts the hands that hold it on itself (ui/js/tablet.js), and only
    // then is the skin moved
    root.updateMatrixWorld(true);
    tablet.update(dt, root, B, wantTablet, THREE.MathUtils.smoothstep(morph, 0.92, 1));
    root.updateMatrixWorld(true); skeleton.update();

    coreEuler.y += dt * (0.09 + level * 0.3) * (1 - morph * 0.6);
    U.uCoreRot.value.setFromMatrix4(coreM4.makeRotationFromEuler(coreEuler));
    U.uCoreC.value.set(0, CORE_Y, 0).applyMatrix4(root.matrixWorld);
    U.uCoreR.value = CORE_R * root.scale.x;
    U.uTime.value = time; U.uAudio.value = level; U.uPx.value = px; U.uMorph.value = morph;
    const tc = state === 'warning' ? warnColor : state === 'thinking' ? thinkColor : baseColor;
    U.uColor.value.lerp(tc, Math.min(1, dt * 4));
    U.uGain.value += ((state === 'listening' ? 1.25 : 1) - U.uGain.value) * Math.min(1, dt * 4);

    const formed = THREE.MathUtils.smoothstep(morph, 0.72, 1);
    shell.visible = formed > 0.001; shellMat.uniforms.uShell.value = formed;
    const litUp = THREE.MathUtils.smoothstep(morph, 0.9, 1);
    lit.opacity = litUp * (0.92 + 0.08 * Math.sin(time * 2.2)) * (state === 'warning' ? 0.7 : 1);
    lit.color.set(state === 'warning' ? 0xff5060 : 0xe6f6ff);
    heartGlow.material.opacity = litUp * (0.5 + level * 0.5 + 0.08 * Math.sin(time * 1.25));
    heartGlow.material.color.copy(U.uColor.value).lerp(new THREE.Color(1, 1, 1), 0.25);
    for (const e of eyes) e.visible = litUp > 0;
    if (litUp > 0) moveEyes(dt);
    for (const l of faceLines) l.material.opacity = litUp * l.userData.gain;
    heart.visible = litUp > 0; redWing.material.opacity = litUp * 0.9;

    // nucleus: sits in the core, then rides to the chest and hands over to the chest light
    heart.getWorldPosition(_w); root.worldToLocal(_w); _c.set(0, CORE_Y, 0).lerp(_w, THREE.MathUtils.smoothstep(morph, 0.1, 0.9));
    const beat = 1 + level * 0.55 + 0.04 * Math.sin(time * 1.7), away = 1 - THREE.MathUtils.smoothstep(morph, 0.55, 1);
    nucleus.position.copy(_c); hot.position.copy(_c);
    nucleus.scale.setScalar((0.2 + 0.16 * away) * beat); hot.scale.setScalar(0.07 * beat);
    nucleus.material.color.copy(U.uColor.value); nucleus.material.opacity = 0.45 * away; hot.material.opacity = 0.6 * away;
  }

  return {
    root, bones: B, update, setState,
    /** Show or hide the lattice on the body (the network, its nodes and the fine network). */
    set lattice(on) { setLattice(on); },
    get lattice() { return latticeOn; },
    /** Register a baked clip ({ name, fps, frames, bones, quat, hips }). */
    addClip(c) { anim.addClip(c); },
    get clips() { return anim.clips; },
    /** The clip that loops, by name (the idle; the texting clip while ORION works); null for the T-pose. */
    set base(name) { anim.base = name; },
    get base() { return anim.base; },
    get baseTime() { return anim.baseTime; },
    /** Play a clip through once over the looping one; false when there is no such clip or the camera moves the body. */
    play(name) { return anim.play(name); },
    stop() { anim.stop(); },
    /** The clip being played once (its name), or null. */
    get playing() { return anim.playing; },
    /** Loop only part of a clip when it is the looping one (animator.js loop()). */
    loop(name, from, to, lead) { anim.loop(name, from, to, lead); },
    /** Whether ORION should hold his tablet (0..1). It shows only while his hands are really up and together (tablet.js). */
    set tablet(v) { wantTablet = v ? 1 : 0; },
    get tabletShown() { return tablet.shown; },
    get tabletAt() { return tablet.at; },
    get tabletTilt() { return tablet.tilt; },
    get tabletHands() { return tablet.hands; },
    get tabletBox() { return tablet.box; },
    /** What moves the body: 'mirror', the clip's name, or 'rest' when it stands in its T-pose. For the checks. */
    get motion() { return anim.motion; },
    /** The owner as the camera sees him (mirror.js), or null when he is not in view; the upper body, hands and fingers copy him. */
    set mirror(reading) { anim.camera = reading; },
    get mirroring() { return anim.mirroring; },
    /** For the checks: every body part's source of movement (clip or camera) and how far its last change has settled. */
    get layers() { return anim.layers; },
    /** Nod the head `times` times (depth 0..1), over whatever else the body is doing (animator.js). */
    nod(times, depth) { anim.nod(times, depth); },
    get nodding() { return anim.nodding; },
    /** A look for `seconds`: 'wide' (surprise, attention), 'narrow' (a squint) or a number (1 = at rest). */
    look(kind, seconds = 1.2) { eye.asked = kind === 'wide' ? 1.32 : kind === 'narrow' ? 0.58 : Number(kind) || 1; eye.askedFor = seconds; },
    /** How far the eyes are open now (1 = at rest). For the checks. */
    get eyes() { return eye.open; },
    /** How a clip is mixed: { seconds, exit, full } (animator.js). */
    clipInfo(name) { return anim.clipInfo(name); },
    get state() { return state; },
    get morph() { return morph; },
    /** 'core' | 'humanoid'. The flight can be reversed at any moment; it simply turns round. */
    setForm(form, seconds = 2.4) { morphTarget = form === 'humanoid' ? 1 : 0; morphSpeed = 1 / Math.max(0.2, seconds); },
    setMorph(v) { morph = morphTarget = Math.min(1, Math.max(0, v)); },
    setDensity(v) { U.uDensity.value = v; },
    counts: { nodes, surface, bones: bones.length, bodyEdges: bodyLines.geometry.index.count / 2, coreEdges: coreLines.geometry.index.count / 2 },
    floorY: FLOOR_Y, coreY: CORE_Y, coreR: CORE_R,
  };
}
