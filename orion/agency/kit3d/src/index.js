// ORION3D: three.js plus a "stage" for scroll-driven 3D pages on client websites.
//
// Built into ONE classic script (dist/orion3d.min.js, global ORION3D) so a site that uses it still opens straight
// from disk and needs no build step. The stage owns everything that is easy to get wrong when nobody can watch
// the page while writing it: the renderer and its quality tiers, the camera that follows the scroll, the finishing
// effects, pausing, resizing, and what happens when there is no WebGL or the visitor asked for less motion.
// A site's own scene file only builds objects and says where the camera stands for each part of the page.
import * as THREE from 'three';
import { EffectComposer } from 'three/examples/jsm/postprocessing/EffectComposer.js';
import { RenderPass } from 'three/examples/jsm/postprocessing/RenderPass.js';
import { UnrealBloomPass } from 'three/examples/jsm/postprocessing/UnrealBloomPass.js';
import { ShaderPass } from 'three/examples/jsm/postprocessing/ShaderPass.js';
import { OutputPass } from 'three/examples/jsm/postprocessing/OutputPass.js';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { RoundedBoxGeometry } from 'three/examples/jsm/geometries/RoundedBoxGeometry.js';
import { mergeGeometries } from 'three/examples/jsm/utils/BufferGeometryUtils.js';

export { THREE, RoundedBoxGeometry, mergeGeometries };
export const version = '1.0.0';
export const errors = [];                 // script errors seen on the page, for ORION's review of a build
export const stages = [];
export const photos = {};                 // file name -> data: address, filled by photos.js (beside this script) when ORION made one
const HOME = typeof document !== 'undefined' && document.currentScript ? document.currentScript.src.replace(/[^/]*$/, '') : '';
export const models = {};                 // file name -> data: address, filled by models.js the same way
const diskFiles = {};
/** Opened from disk, fetch photos.js or models.js once (they are big, and a site on a web server never needs them). */
function disk(file) {
  if (!diskFiles[file]) diskFiles[file] = new Promise(res => { const s = document.createElement('script'); s.src = HOME + file; s.onload = s.onerror = () => res(); document.head.append(s); });
  return diskFiles[file];
}

if (typeof window !== 'undefined') {
  window.addEventListener('error', e => errors.push(String(e.message || e.error || e).slice(0, 300)));
  window.addEventListener('unhandledrejection', e => errors.push(String(e.reason && e.reason.message || e.reason).slice(0, 300)));
}

// ---------------------------------------------------------------------------------------------- small maths
export const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
export const lerp = (a, b, t) => a + (b - a) * t;
/** 0 before a, 1 after b, straight in between: the workhorse for "this happens during that part of the scroll". */
export const range = (x, a, b) => clamp((x - a) / (b - a || 1e-6));
export const smooth = (x, a = 0, b = 1) => { const t = range(x, a, b); return t * t * (3 - 2 * t); };
export const remap = (x, a, b, c, d) => lerp(c, d, range(x, a, b));
export const damp = (cur, target, rate, dt) => lerp(cur, target, 1 - Math.exp(-rate * dt));
export const ease = {
  in: t => t * t * t,
  out: t => 1 - Math.pow(1 - t, 3),
  inOut: t => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2),
  outExpo: t => (t >= 1 ? 1 : 1 - Math.pow(2, -10 * t)),
  outBack: t => 1 + 2.70158 * Math.pow(t - 1, 3) + 1.70158 * Math.pow(t - 1, 2),
};

/** A repeatable random source: rand(7)() gives the same numbers every time, so a scene looks the same on every visit. */
export function rand(seed = 1) {
  let a = seed >>> 0 || 1;
  return () => { a |= 0; a = (a + 0x6d2b79f5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
}

function hash2(ix, iy, seed) {
  let h = Math.imul(ix, 374761393) ^ Math.imul(iy, 668265263) ^ Math.imul(seed, 1274126177);
  h = Math.imul(h ^ (h >>> 13), 1274126177);
  return ((h ^ (h >>> 16)) >>> 0) / 4294967295;
}
/** Smooth 2D noise in 0..1. */
export function noise2(x, y, seed = 1) {
  const ix = Math.floor(x), iy = Math.floor(y), fx = x - ix, fy = y - iy;
  const u = fx * fx * fx * (fx * (fx * 6 - 15) + 10), v = fy * fy * fy * (fy * (fy * 6 - 15) + 10);
  return lerp(lerp(hash2(ix, iy, seed), hash2(ix + 1, iy, seed), u), lerp(hash2(ix, iy + 1, seed), hash2(ix + 1, iy + 1, seed), u), v);
}
/** Layered noise in 0..1: octaves of noise2, each finer and fainter. ridge=true gives mountain crests. */
export function fbm(x, y, { octaves = 5, seed = 1, ridge = false, gain = 0.5, lacunarity = 2 } = {}) {
  let sum = 0, amp = 0.5, norm = 0;
  for (let o = 0; o < octaves; o++) {
    let n = noise2(x, y, seed + o * 17);
    if (ridge) n = 1 - Math.abs(2 * n - 1);
    sum += n * amp; norm += amp; amp *= gain; x *= lacunarity; y *= lacunarity;
  }
  return sum / norm;
}

/** GLSL to paste into a ShaderMaterial: float o3dNoise(vec3) in 0..1 and float o3dFbm(vec3). */
export const glsl = {
  noise: `
float o3dHash(vec3 p){ p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
float o3dNoise(vec3 x){ vec3 i = floor(x), f = fract(x); f = f * f * (3.0 - 2.0 * f);
  return mix(mix(mix(o3dHash(i), o3dHash(i + vec3(1,0,0)), f.x), mix(o3dHash(i + vec3(0,1,0)), o3dHash(i + vec3(1,1,0)), f.x), f.y),
             mix(mix(o3dHash(i + vec3(0,0,1)), o3dHash(i + vec3(1,0,1)), f.x), mix(o3dHash(i + vec3(0,1,1)), o3dHash(i + vec3(1,1,1)), f.x), f.y), f.z); }
float o3dFbm(vec3 p){ float s = 0.0, a = 0.5; for (int i = 0; i < 5; i++) { s += a * o3dNoise(p); p *= 2.02; a *= 0.5; } return s; }
`,
};

/**
 * A smooth curve through evenly spaced values that never swings past them (monotone cubic). The camera path uses it:
 * an ordinary spline through "high over the city, down at the rails, up over the quarry" dips under the ground.
 */
export function path(vals) {
  const n = vals.length, d = [], m = new Array(n).fill(0);
  for (let i = 0; i < n - 1; i++) d[i] = vals[i + 1] - vals[i];
  for (let i = 1; i < n - 1; i++) m[i] = d[i - 1] * d[i] <= 0 ? 0 : (2 * d[i - 1] * d[i]) / (d[i - 1] + d[i]);
  if (n > 1) { m[0] = d[0] * 0.5; m[n - 1] = d[n - 2] * 0.5; }
  return t => { if (n === 1) return vals[0];
    const i = Math.min(n - 2, Math.max(0, Math.floor(t))), f = clamp(t - i), f2 = f * f, f3 = f2 * f;
    return (2 * f3 - 3 * f2 + 1) * vals[i] + (f3 - 2 * f2 + f) * m[i] + (-2 * f3 + 3 * f2) * vals[i + 1] + (f3 - f2) * m[i + 1]; };
}

const col = c => (c && c.isColor ? c : new THREE.Color(c));
const vec = v => (v && v.isVector3 ? v.clone() : new THREE.Vector3(v[0], v[1], v[2]));
const mq = q => typeof matchMedia === 'function' && matchMedia(q).matches;

// ---------------------------------------------------------------------------------------------- finishing pass
// Runs last, on the picture as the screen will show it: a touch of lens colour-fringing toward the corners, a
// vignette, and film grain (which also hides the banding dark gradients get on 8-bit screens).
const FinishShader = {
  uniforms: { tDiffuse: { value: null }, uTime: { value: 0 }, uGrain: { value: 0.05 }, uVignette: { value: 0.3 },
              uAberration: { value: 0.0012 }, uRes: { value: new THREE.Vector2(1, 1) } },
  vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
  fragmentShader: `
uniform sampler2D tDiffuse; uniform float uTime, uGrain, uVignette, uAberration; uniform vec2 uRes; varying vec2 vUv;
float h(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
void main(){
  vec2 c = vUv - 0.5; float d = dot(c, c);
  vec2 off = c * d * uAberration * 6.0;
  vec3 colr = vec3(texture2D(tDiffuse, vUv + off).r, texture2D(tDiffuse, vUv).g, texture2D(tDiffuse, vUv - off).b);
  colr *= mix(1.0 - uVignette, 1.0, smoothstep(0.95, 0.25, length(c) * 1.25));
  colr += (h(vUv * uRes + fract(uTime) * 91.0) - 0.5) * uGrain;
  gl_FragColor = vec4(colr, 1.0);
}`,
};

// ---------------------------------------------------------------------------------------------- the stage
class Stage {
  constructor(opts = {}) {
    this.opts = Object.assign({ background: '#0a0d12', exposure: 1, damping: 4.5, settle: 0.4, parallax: 0.12,
                                drift: 0.04, fov: 42, near: null, far: 900, bloom: {}, grain: 0.05, vignette: 0.3,
                                aberration: 0.0012, env: {}, shadows: false }, opts);
    const root = document.documentElement;
    this.still = mq('(prefers-reduced-motion: reduce)');
    this.touch = mq('(pointer: coarse)');
    this.auto = !!navigator.webdriver;                      // being photographed by ORION: keep full resolution
    this.t = 0; this.u = 0; this.scroll = 0; this.pointer = new THREE.Vector2();
    this._frames = []; this._ticks = []; this._chapters = []; this._anchors = []; this._ptr = new THREE.Vector2();
    this.scene = new THREE.Scene();
    // The depth buffer tells surfaces apart worst when `near` is tiny and `far` is huge: two walls 20 cm apart then
    // flicker through each other at a distance (z-fighting). Unless the page says otherwise, near follows far.
    if (this.opts.near == null) this.opts.near = Math.max(0.05, this.opts.far / 4000);
    this.camera = new THREE.PerspectiveCamera(this.opts.fov, 1, this.opts.near, this.opts.far);
    this.camera.position.set(0, 2, 10);
    this._look = new THREE.Vector3();
    root.classList.add('o3d-js');
    if (this.still) root.classList.add('o3d-still');

    const cores = navigator.hardwareConcurrency || 4, mem = navigator.deviceMemory || 4;
    const small = this.touch || innerWidth < 760;
    this.tier = this.opts.quality || (small ? (cores >= 8 && mem >= 6 ? 'mid' : 'low') : (cores >= 8 ? 'high' : 'mid'));

    let canvas = typeof this.opts.canvas === 'string' ? document.querySelector(this.opts.canvas) : this.opts.canvas;
    if (!canvas) { canvas = document.createElement('canvas'); document.body.prepend(canvas); }
    canvas.classList.add('o3d-canvas'); canvas.setAttribute('aria-hidden', 'true');
    this.canvas = canvas;
    try {
      this.renderer = new THREE.WebGLRenderer({ canvas, antialias: false, alpha: false, powerPreference: 'high-performance', stencil: false });
      if (!this.renderer.capabilities.isWebGL2) throw new Error('WebGL 2 is not available');
    } catch (e) {
      this.ok = false; this.reason = String(e.message || e);
      root.classList.add('no-3d');                          // the page's own CSS shows its still picture instead
      this.ready = Promise.resolve(this); stages.push(this); return;
    }
    this.ok = true;
    root.classList.add('o3d-loading');
    setTimeout(() => root.classList.remove('o3d-loading'), 6000);   // never leave the veil up if a scene is slow
    const r = this.renderer;
    r.info.autoReset = false;
    r.setClearColor(col(this.opts.background), 1);
    r.toneMapping = THREE.ACESFilmicToneMapping; r.toneMappingExposure = this.opts.exposure;
    if (this.opts.shadows && this.tier !== 'low') { r.shadowMap.enabled = true; r.shadowMap.type = THREE.PCFSoftShadowMap; }
    this.scene.background = col(this.opts.background);
    const fog = this.opts.fog;
    if (fog) this.scene.fog = fog.density ? new THREE.FogExp2(col(fog.color || this.opts.background), fog.density)
                                          : new THREE.Fog(col(fog.color || this.opts.background), fog.near ?? 20, fog.far ?? 200);
    if (this.opts.env) this.environment(this.opts.env);

    this._scale = 1; this._ms = []; this._count = 0;
    this._build();
    this._resize = this._resize.bind(this); this._frame = this._frame.bind(this);
    addEventListener('resize', this._resize, { passive: true });
    addEventListener('pointermove', e => { this._ptr.set((e.clientX / innerWidth) * 2 - 1, -((e.clientY / innerHeight) * 2 - 1)); }, { passive: true });
    document.addEventListener('visibilitychange', () => { if (!document.hidden && this._running) { this._last = performance.now(); this._raf = requestAnimationFrame(this._frame); } });
    if (typeof ResizeObserver === 'function') new ResizeObserver(() => { this._stale = true; }).observe(document.body);
    canvas.addEventListener('webglcontextlost', e => e.preventDefault());
    // A stage that is only part of the page (class o3d-inflow) stops drawing once it has scrolled out of sight.
    if (typeof IntersectionObserver === 'function') new IntersectionObserver(es => { this._away = !es[0].isIntersecting; }).observe(canvas);
    this.ready = new Promise(res => { this._ready = res; });
    stages.push(this);
  }

  /** v for a strong desktop, w for an ordinary one, x for a phone: stage.pick(40000, 15000, 5000). */
  pick(high, mid, low) { return this.tier === 'high' ? high : this.tier === 'mid' ? (mid ?? high) : (low ?? mid ?? high); }

  _build() {
    const r = this.renderer, o = this.opts;
    const samples = this.pick(4, 2, 0);
    const target = new THREE.WebGLRenderTarget(4, 4, { type: THREE.HalfFloatType, samples });
    this.composer = new EffectComposer(r, target);
    this.composer.addPass(new RenderPass(this.scene, this.camera));
    if (o.bloom && this.tier !== 'low') {
      const b = Object.assign({ strength: 0.55, radius: 0.7, threshold: 0.82 }, o.bloom);
      this.bloom = new UnrealBloomPass(new THREE.Vector2(4, 4), b.strength, b.radius, b.threshold);
      this.composer.addPass(this.bloom);
    }
    this.composer.addPass(new OutputPass());
    this.finish = new ShaderPass(FinishShader);
    this.finish.uniforms.uGrain.value = o.grain; this.finish.uniforms.uVignette.value = o.vignette;
    this.finish.uniforms.uAberration.value = this.tier === 'low' ? 0 : o.aberration;
    this.composer.addPass(this.finish);
    this._resize();
  }

  _resize() {
    if (!this.ok) return;
    const w = this.canvas.clientWidth || innerWidth, h = this.canvas.clientHeight || innerHeight;
    // A phone's address bar sliding away changes the height on every scroll: not worth a new set of buffers.
    if (this.touch && this._w === w && Math.abs(h - this._h) < 140) return;
    this._w = w; this._h = h;
    // Never more pixels than the effects can afford: a 4K screen at 2x would be 8 million, drawn several times over.
    const most = Math.sqrt(this.pick(4.2e6, 2.6e6, 1.6e6) / Math.max(1, w * h));
    const dpr = Math.min(devicePixelRatio || 1, this.pick(2, 1.5, 1.5), most) * this._scale;
    this.renderer.setPixelRatio(dpr); this.renderer.setSize(w, h, false);
    this.composer.setPixelRatio(dpr); this.composer.setSize(w, h);
    this.finish.uniforms.uRes.value.set(w * dpr, h * dpr);
    this.camera.aspect = w / h; this._fovFit(); this.camera.updateProjectionMatrix();
    this.width = w; this.height = h; this.dpr = dpr; this._stale = true;
  }

  /** On an upright phone the same field of view shows a thin slice of the scene: widen it so the subject stays in frame. */
  _fovFit() {
    const a = this.camera.aspect, base = this._fov ?? this.opts.fov;
    this.camera.fov = a >= 1.2 ? base : THREE.MathUtils.radToDeg(2 * Math.atan(Math.tan(THREE.MathUtils.degToRad(base) / 2) * Math.min(1.75, 1.2 / a)));
  }

  /** Soft studio reflections for metal, glass and gloss, made here (no picture file to load). */
  environment({ top = '#8fb4ff', bottom = '#0b0d12', key = '#ffffff', rim = '#7fd0ff', intensity = 1 } = {}) {
    if (!this.ok) return;
    const s = new THREE.Scene();
    const dome = new THREE.Mesh(new THREE.SphereGeometry(50, 32, 16), new THREE.ShaderMaterial({ side: THREE.BackSide,
      uniforms: { a: { value: col(top) }, b: { value: col(bottom) } },
      vertexShader: 'varying float h; void main(){ h = normalize(position).y; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
      fragmentShader: 'uniform vec3 a, b; varying float h; void main(){ gl_FragColor = vec4(mix(b, a, smoothstep(-0.2, 0.9, h)) * 0.5, 1.0); }' }));
    s.add(dome);
    const box = (c, x, y, z, w, hgt, power) => { const m = new THREE.Mesh(new THREE.PlaneGeometry(w, hgt), new THREE.MeshBasicMaterial({ color: col(c).clone().multiplyScalar(power), side: THREE.DoubleSide }));
      m.position.set(x, y, z); m.lookAt(0, 0, 0); s.add(m); };
    box(key, 18, 22, 14, 22, 14, 6); box(rim, -24, 10, -16, 16, 20, 4); box(key, 0, 30, 0, 26, 26, 1.5);
    const pm = new THREE.PMREMGenerator(this.renderer);
    this.scene.environment = pm.fromScene(s, 0.035).texture;
    this.scene.environmentIntensity = intensity;
    pm.dispose(); dome.geometry.dispose();
  }

  /**
   * Where the camera stands for each part of the page, in page order.
   * Each: { el: '#hero' | element, pos: [x,y,z], look: [x,y,z], fov?: degrees, roll?: radians, shift?: -0.5..0.5,
   * lift?: -0.5..0.5 }. Aim the camera AT the subject, then use shift to slide the whole picture sideways so the
   * subject stands clear of the words: shift 0.2 puts it a fifth of the screen to the right of centre (text on the
   * left), -0.2 to the left. lift does the same upward. On an upright phone shift is dropped and the picture is
   * lifted instead (liftPhone, default 0.14), because there the words sit below the subject.
   * The camera is at a chapter's place when that element's middle is at the middle of the screen, and travels a
   * smooth path through all of them as the page scrolls. `el` can be any element, including an empty marker
   * inside a tall section, to hold or turn the camera part-way through.
   */
  chapters(list) {
    this._chapters = list.map((c, i) => {
      const node = typeof c.el === 'string' ? document.querySelector(c.el) : c.el;
      if (!node) errors.push(`ORION3D: chapter ${i} has no element (${c.el})`);
      return { node, pos: vec(c.pos), look: vec(c.look || [0, 0, 0]), fov: c.fov ?? this.opts.fov, roll: c.roll || 0,
               shift: c.shift || 0, lift: c.lift || 0, liftPhone: c.liftPhone ?? 0.14 };
    }).filter(c => c.node);
    const axes = key => ['x', 'y', 'z'].map(a => path(this._chapters.map(c => c[key][a])));
    this._posPath = axes('pos'); this._lookPath = axes('look');
    this._stale = true;
    return this;
  }

  _layout() {
    const vh = innerHeight;
    this._max = Math.max(1, document.documentElement.scrollHeight - vh);
    let prev = -1;
    this._anchors = this._chapters.map(c => {
      const b = c.node.getBoundingClientRect();
      const a = Math.max(prev + 1, clamp(b.top + scrollY + b.height / 2 - vh / 2, 0, this._max));
      prev = a; return a;
    });
    this._stale = false;
  }

  _target() {
    const a = this._anchors, y = scrollY;
    if (a.length < 2 || y <= a[0]) return 0;
    for (let i = 0; i < a.length - 1; i++) if (y < a[i + 1]) return i + (y - a[i]) / (a[i + 1] - a[i]);
    return a.length - 1;
  }

  _rig(dt) {
    const ch = this._chapters, n = ch.length;
    if (!n) return;
    const i = Math.min(n - 1, Math.floor(this.u)), f = this.u - i, s = this.opts.settle;
    const fe = lerp(f, f * f * (3 - 2 * f), s);               // slow into and out of each chapter: the shot "lands"
    const cam = this.camera;
    const j2 = Math.min(n - 1, i + 1), tall = cam.aspect < 1;
    const sx = tall ? 0 : lerp(ch[i].shift, ch[j2].shift, fe), sy = tall ? lerp(ch[i].liftPhone, ch[j2].liftPhone, fe) : lerp(ch[i].lift, ch[j2].lift, fe);
    if (sx || sy) cam.setViewOffset(this.width, this.height, -sx * this.width, sy * this.height, this.width, this.height);
    else if (cam.view) cam.clearViewOffset();
    if (n === 1) { cam.position.copy(ch[0].pos); this._look.copy(ch[0].look); this._fov = ch[0].fov; }
    else {
      const uu = i + fe;
      cam.position.set(this._posPath[0](uu), this._posPath[1](uu), this._posPath[2](uu));
      this._look.set(this._lookPath[0](uu), this._lookPath[1](uu), this._lookPath[2](uu));
      const j = Math.min(n - 1, i + 1);
      this._fov = lerp(ch[i].fov, ch[j].fov, fe); this._roll = lerp(ch[i].roll, ch[j].roll, fe);
    }
    this._fovFit(); cam.updateProjectionMatrix();
    cam.lookAt(this._look);
    if (!this.still && !this._held) {
      const p = this.pointer, k = this.opts.parallax * cam.position.distanceTo(this._look) * 0.12;
      if (!this.touch) { p.x = damp(p.x, this._ptr.x, 3, dt); p.y = damp(p.y, this._ptr.y, 3, dt); }
      const d = this.opts.drift * cam.position.distanceTo(this._look) * 0.05;
      cam.translateX(p.x * k + Math.sin(this.t * 0.23) * d); cam.translateY(p.y * k * 0.6 + Math.cos(this.t * 0.31) * d);
      cam.lookAt(this._look);
    }
    if (this._roll) cam.rotateZ(this._roll);
    if (this._jog) cam.rotateY(this._jog * THREE.MathUtils.degToRad(cam.fov) / (this.height || 900));
  }

  /**
   * For ORION's review. hold(true) stops time and the camera's own drift, so two pictures of the same shot are
   * identical; jog(px) then turns the camera by that many pixels (0.25 is a quarter of one), which moves nothing
   * relative to anything else. What changes a lot between the two is not steady: surfaces fighting for the same
   * depth, a pattern finer than a pixel, or a shader whose result hangs on rounding.
   */
  hold(on = true) { this._held = on; return this; }
  jog(k = 0) { this._jog = k; return this; }

  /** fn({ t, dt, u, scroll, pointer, stage }) every frame, before drawing. t stands still when the visitor asked for less motion. */
  onFrame(fn) { this._frames.push(fn); return this; }

  /** 1 when chapter i is the current one, falling to 0 at its neighbours. */
  chapter(i) { return clamp(1 - Math.abs(this.u - i)); }
  /** 0 until the scroll reaches chapter a, 1 from chapter b on (fractions allowed: between(1.2, 1.8)). */
  between(a, b) { return range(this.u, a, b); }
  /** How far an element has travelled through the screen: 0 as its top enters at the bottom, 1 as its bottom leaves at the top. */
  through(el) {
    const node = typeof el === 'string' ? document.querySelector(el) : el;
    if (!node) return 0;
    const b = node.getBoundingClientRect();
    return clamp((innerHeight - b.top) / (innerHeight + b.height));
  }

  start() {
    if (!this.ok || this._running) return this;
    this._running = true; this._last = performance.now(); this._first = true;
    this._raf = requestAnimationFrame(this._frame);
    return this;
  }

  /** Jump the camera to chapter position u at once (tests and ORION's review use it). */
  goto(u) { this.u = u; this._forced = u; return this; }

  _frame(now) {
    if (!this._running || document.hidden) return;
    this._raf = requestAnimationFrame(this._frame);
    const dt = Math.min(0.05, Math.max(0.001, (now - this._last) / 1000)); this._last = now;
    if (!this.still && !this._held) this.t += dt;
    if (this._stale) this._layout();
    const target = this._forced ?? this._target();
    this.u = this._first || this.still ? target : damp(this.u, target, this.opts.damping, dt);
    const sc = clamp(scrollY / (this._max || 1));
    this.scroll = this._first || this.still ? sc : damp(this.scroll, sc, this.opts.damping, dt);
    this._rig(dt);
    const state = { t: this.t, dt, u: this.u, scroll: this.scroll, pointer: this.pointer, stage: this };
    for (const fn of this._frames) fn(state);
    for (const fn of this._ticks) fn(state);
    if (this._away && !this._first) return;
    this.finish.uniforms.uTime.value = this.t;
    this.renderer.info.reset();
    this.composer.render(dt);
    this._calls = this.renderer.info.render.calls; this._tris = this.renderer.info.render.triangles;
    this._adapt(dt);
    if (this._first) {
      this._first = false;
      requestAnimationFrame(() => { const root = document.documentElement; root.classList.remove('o3d-loading'); root.classList.add('o3d-ready'); this._ready(this); });
    }
  }

  /** Keep the page smooth on a slow graphics chip by drawing fewer pixels, and take them back when there is room. */
  _adapt(dt) {
    if (this.auto || this.still) return;
    this._count++; if (this._count < 90) return;             // shaders are still compiling in the first second
    this._ms.push(dt * 1000);
    if (this._ms.length < 45) return;
    const avg = this._ms.reduce((a, b) => a + b, 0) / this._ms.length; this._ms.length = 0; this.fps = Math.round(1000 / avg);
    const was = this._scale;
    if (avg > 24 && this._scale > 0.55) this._scale = Math.max(0.55, this._scale * 0.85);
    else if (avg < 12.5 && this._scale < 1) this._scale = Math.min(1, this._scale * 1.12);
    if (was !== this._scale) { this._w = 0; this._resize(); }
  }

  /** What the page is costing, for ORION's review: draw calls, triangles, tier. */
  info() {
    return { ok: !!this.ok, reason: this.reason || '', tier: this.tier, still: this.still, calls: this._calls || 0, triangles: this._tris || 0,
             dpr: this.dpr || 0, fps: this.fps || 0, u: this.u, chapters: this._chapters.length, near: this.opts.near, far: this.opts.far,
             errors: errors.slice(0, 8) };
  }

  // ------------------------------------------------------------------------------------------ things to put on it
  /** Key, rim and sky light in one call. Returns { key, rim, sky }. With the stage's `shadows: true` the key light casts them. */
  lights({ key = {}, rim = {}, sky = {} } = {}) {
    const k = new THREE.DirectionalLight(col(key.color || '#fff4e0'), key.intensity ?? 2.4);
    k.position.copy(vec(key.pos || [12, 20, 10]));
    if (this.ok && this.renderer.shadowMap.enabled) {
      const s = key.shadowSize || 40; k.castShadow = true;
      k.shadow.mapSize.setScalar(this.pick(2048, 1024, 1024)); k.shadow.bias = -0.0004; k.shadow.normalBias = 0.03;
      Object.assign(k.shadow.camera, { left: -s, right: s, top: s, bottom: -s, near: 1, far: 160 });
    }
    const r = new THREE.DirectionalLight(col(rim.color || '#6fc3ff'), rim.intensity ?? 1.2);
    r.position.copy(vec(rim.pos || [-14, 8, -12]));
    const h = new THREE.HemisphereLight(col(sky.top || '#9db8ff'), col(sky.ground || '#0b0d12'), sky.intensity ?? 0.5);
    this.scene.add(k, r, h);
    return { key: k, rim: r, sky: h };
  }

  /** A sky dome: colour from `bottom` through `horizon` to `top`, an optional sun glow and optional stars (0..1). */
  sky({ top = '#05070d', horizon = '#27406b', bottom = '#05070d', spread = 0.45, sun = null, stars = 0 } = {}) {
    // sun: { dir, color, intensity, size (bigger = smaller disc), hug (0 = glow all round it, 6 = glow kept low along the horizon) }
    const mat = new THREE.ShaderMaterial({ side: THREE.BackSide, depthWrite: false, fog: false, uniforms: {
      uTop: { value: col(top) }, uHor: { value: col(horizon) }, uBot: { value: col(bottom) }, uSpread: { value: spread },
      uSunDir: { value: vec(sun?.dir || [0, 0.1, -1]).normalize() }, uSunCol: { value: col(sun?.color || '#ffb070') },
      uSun: { value: sun ? (sun.intensity ?? 1) : 0 }, uSunSize: { value: sun?.size ?? 220 }, uHug: { value: sun?.hug ?? 0 }, uStars: { value: stars }, uTime: { value: 0 } },
      vertexShader: 'varying vec3 vDir; void main(){ vDir = position; vec4 p = projectionMatrix * modelViewMatrix * vec4(position, 1.0); gl_Position = p.xyww; }',
      fragmentShader: `uniform vec3 uTop, uHor, uBot, uSunDir, uSunCol; uniform float uSpread, uSun, uSunSize, uStars, uTime, uHug; varying vec3 vDir;
float hs(vec3 p){ p = fract(p * 0.3183099 + 0.1); p *= 17.0; return fract(p.x * p.y * p.z * (p.x + p.y + p.z)); }
void main(){ vec3 d = normalize(vDir); float h = d.y;
  vec3 c = mix(uHor, uTop, smoothstep(0.0, uSpread, h)); c = mix(c, uBot, smoothstep(0.0, -0.3, h));
  float s = max(dot(d, uSunDir), 0.0); c += uSunCol * uSun * (pow(s, uSunSize) * 2.0 + (pow(s, 12.0) * 0.35 + pow(s, 3.0) * 0.08) * exp(-max(h, 0.0) * uHug));
  if (uStars > 0.0) { vec3 p = d * 190.0; vec3 id = floor(p); float n = hs(id);
    float tw = 0.75 + 0.25 * sin(uTime * (1.0 + n * 3.0) + n * 40.0);
    c += vec3(0.85, 0.92, 1.0) * step(1.0 - 0.012 * uStars, n) * smoothstep(0.5, 0.05, length(fract(p) - 0.5)) * smoothstep(0.02, 0.35, h) * tw * 1.6; }
  gl_FragColor = vec4(c, 1.0); }` });
    const m = new THREE.Mesh(new THREE.SphereGeometry(1, 48, 24), mat);
    m.renderOrder = -10; m.frustumCulled = false;
    this.scene.add(m);
    this._ticks.push(({ t }) => { m.position.copy(this.camera.position); m.scale.setScalar(this.camera.far * 0.9); mat.uniforms.uTime.value = t; });
    this.scene.background = null;
    return m;
  }

  /**
   * Land: a square of ground centred on at: [x, z], raised by layered noise. flat: [x, z, radius] keeps a level
   * patch (where the subject stands); terrace: 3 cuts it into level benches 3 high (a quarry); island: true lets
   * it sink to nothing at its edges so it can sit on other ground. Returns the mesh,
   * with .heightAt(x, z) in world coordinates for standing things on it.
   */
  terrain({ size = 300, res = 160, height = 26, scale = 0.012, seed = 3, ridge = true, color = '#1b2330', roughness = 0.95,
            flat = null, flatShading = false, wire = null, y = 0, terrace = 0, at = [0, 0], island = false } = {}) {
    res = Math.round(res * this.pick(1, 0.75, 0.5));
    const hAt = (x, z) => {
      let h = fbm(x * scale, z * scale, { seed, ridge, octaves: 5 }); h = Math.pow(h, 1.6) * height;
      if (flat) { const d = Math.hypot(x - flat[0], z - flat[1]); h *= smooth(d, flat[2], flat[2] * 2.6); }
      if (island) h *= 1 - smooth(Math.max(Math.abs(x - at[0]), Math.abs(z - at[1])) / (size / 2), 0.62, 0.97);   // sinks to nothing at its edges
      if (terrace) { const k = h / terrace, f = k - Math.floor(k); h = (Math.floor(k) + smooth(f, 0.72, 1)) * terrace; }   // quarry benches
      return h + y;
    };
    const g = new THREE.PlaneGeometry(size, size, res, res); g.rotateX(-Math.PI / 2);
    const p = g.attributes.position;
    for (let i = 0; i < p.count; i++) p.setY(i, hAt(p.getX(i) + at[0], p.getZ(i) + at[1]));
    g.computeVertexNormals();
    const m = new THREE.Mesh(g, new THREE.MeshStandardMaterial({ color: col(color), roughness, metalness: 0, flatShading }));
    m.receiveShadow = true; m.heightAt = hAt; m.position.set(at[0], 0, at[1]);
    if (wire) { const w = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ color: col(wire.color || '#4fd2ff'), wireframe: true, transparent: true,
      opacity: wire.opacity ?? 0.18, depthWrite: false, blending: THREE.AdditiveBlending })); w.position.y = 0.02; m.add(w); }
    this.scene.add(m);
    return m;
  }

  /** A drawn ground grid that fades with distance (blueprint, studio floor). */
  grid({ size = 400, step = 2, color = '#3aa7ff', opacity = 0.35, fade = 90, y = 0, major = 5 } = {}) {
    const mat = new THREE.ShaderMaterial({ transparent: true, depthWrite: false, side: THREE.DoubleSide, polygonOffset: true,
      polygonOffsetFactor: -4, polygonOffsetUnits: -8, uniforms: {
      uColor: { value: col(color) }, uStep: { value: step }, uOpacity: { value: opacity }, uFade: { value: fade }, uMajor: { value: major } },
      vertexShader: 'varying vec3 vW; void main(){ vec4 w = modelMatrix * vec4(position, 1.0); vW = w.xyz; gl_Position = projectionMatrix * viewMatrix * w; }',
      fragmentShader: `uniform vec3 uColor; uniform float uStep, uOpacity, uFade, uMajor; varying vec3 vW;
float line(vec2 p, float s){ vec2 g = abs(fract(p / s - 0.5) - 0.5) / fwidth(p / s); return 1.0 - min(min(g.x, g.y), 1.0); }
void main(){ float a = line(vW.xz, uStep) * 0.45 + line(vW.xz, uStep * uMajor) * 0.9;
  a *= smoothstep(uFade, uFade * 0.15, distance(vW.xz, cameraPosition.xz)) * uOpacity;
  if (a < 0.003) discard; gl_FragColor = vec4(uColor * 1.4, a); }` });
    const g = new THREE.PlaneGeometry(size, size); g.rotateX(-Math.PI / 2);
    const m = new THREE.Mesh(g, mat); m.position.y = y; m.renderOrder = 1;
    this.scene.add(m);
    return m;
  }

  /** Dust, snow, sparks, stars: soft points drifting inside a box that follows nothing (place it with .position). */
  particles({ count = 4000, box = [60, 30, 60], size = 0.12, color = '#ffffff', opacity = 0.7, drift = [0, 0.15, 0], twinkle = 0.5, seed = 5 } = {}) {
    count = Math.round(count * this.pick(1, 0.6, 0.3));
    const r = rand(seed), pos = new Float32Array(count * 3), sd = new Float32Array(count);
    for (let i = 0; i < count; i++) { pos[i * 3] = (r() - 0.5) * box[0]; pos[i * 3 + 1] = (r() - 0.5) * box[1]; pos[i * 3 + 2] = (r() - 0.5) * box[2]; sd[i] = r(); }
    const g = new THREE.BufferGeometry();
    g.setAttribute('position', new THREE.BufferAttribute(pos, 3)); g.setAttribute('aSeed', new THREE.BufferAttribute(sd, 1));
    const mat = new THREE.ShaderMaterial({ transparent: true, depthWrite: false, blending: THREE.AdditiveBlending, uniforms: {
      uTime: { value: 0 }, uBox: { value: new THREE.Vector3(...box) }, uDrift: { value: new THREE.Vector3(...drift) }, uSize: { value: size },
      uColor: { value: col(color) }, uOpacity: { value: opacity }, uTwinkle: { value: twinkle }, uPx: { value: 1 } },
      vertexShader: `attribute float aSeed; uniform float uTime, uSize, uPx, uTwinkle; uniform vec3 uBox, uDrift; varying float vA;
void main(){ vec3 p = position + uDrift * uTime * (0.4 + aSeed) + vec3(sin(uTime * 0.3 + aSeed * 40.0), 0.0, cos(uTime * 0.27 + aSeed * 31.0)) * 0.35;
  p = mod(p + uBox * 0.5, uBox) - uBox * 0.5;
  vec4 mv = modelViewMatrix * vec4(p, 1.0); gl_Position = projectionMatrix * mv;
  gl_PointSize = uSize * (0.4 + aSeed * 1.2) * uPx / max(0.1, -mv.z);
  vec3 e = abs(p) / (uBox * 0.5); float edge = 1.0 - smoothstep(0.8, 1.0, max(e.x, max(e.y, e.z)));
  vA = edge * (1.0 - uTwinkle * (0.5 + 0.5 * sin(uTime * (0.6 + aSeed * 2.0) + aSeed * 60.0))); }`,
      fragmentShader: 'uniform vec3 uColor; uniform float uOpacity; varying float vA; void main(){ float d = length(gl_PointCoord - 0.5); float a = smoothstep(0.5, 0.0, d); gl_FragColor = vec4(uColor, a * a * vA * uOpacity); }' });
    const m = new THREE.Points(g, mat); m.frustumCulled = false;
    this.scene.add(m);
    this._ticks.push(({ t }) => { mat.uniforms.uTime.value = t; mat.uniforms.uPx.value = (this.height || 800) * (this.dpr || 1) * 0.9; });
    return m;
  }

  /** A soft ball of light that always faces the camera: a lamp's halo, a sun behind haze, light spilling from a doorway. */
  glow({ color = '#6fc3ff', size = 6, intensity = 1, pos = [0, 0, 0] } = {}) {
    if (!Stage._glowTex) {
      const c = document.createElement('canvas'); c.width = c.height = 128; const x = c.getContext('2d');
      const g = x.createRadialGradient(64, 64, 0, 64, 64, 64);
      g.addColorStop(0, 'rgba(255,255,255,1)'); g.addColorStop(0.25, 'rgba(255,255,255,0.45)'); g.addColorStop(0.6, 'rgba(255,255,255,0.08)'); g.addColorStop(1, 'rgba(255,255,255,0)');
      x.fillStyle = g; x.fillRect(0, 0, 128, 128);
      Stage._glowTex = new THREE.CanvasTexture(c);
    }
    const s = new THREE.Sprite(new THREE.SpriteMaterial({ map: Stage._glowTex, color: col(color).clone().multiplyScalar(intensity), blending: THREE.AdditiveBlending,
      depthWrite: false, transparent: true, fog: false }));
    s.scale.setScalar(size); s.position.copy(vec(pos));
    this.scene.add(s);
    return s;
  }

  /**
   * The soft dark patch under a thing that stands on a floor. Without it furniture and machines look as if they
   * float. size is its width in the scene's units; put it just above the floor under the object.
   */
  contact({ pos = [0, 0, 0], size = 3, opacity = 0.55, stretch = 1 } = {}) {
    if (!Stage._contactTex) {
      const c = document.createElement('canvas'); c.width = c.height = 128; const x = c.getContext('2d');
      const g = x.createRadialGradient(64, 64, 0, 64, 64, 64);
      g.addColorStop(0, 'rgba(0,0,0,1)'); g.addColorStop(0.45, 'rgba(0,0,0,0.55)'); g.addColorStop(1, 'rgba(0,0,0,0)');
      x.fillStyle = g; x.fillRect(0, 0, 128, 128);
      Stage._contactTex = new THREE.CanvasTexture(c);
    }
    const g = new THREE.PlaneGeometry(1, 1); g.rotateX(-Math.PI / 2);
    const m = new THREE.Mesh(g, new THREE.MeshBasicMaterial({ map: Stage._contactTex, color: 0x000000, transparent: true, opacity, depthWrite: false, fog: false }));
    m.scale.set(size * stretch, 1, size); m.position.copy(vec(pos)); m.position.y += 0.012; m.renderOrder = 2;
    this.scene.add(m);
    return m;
  }

  /**
   * One of the client's photographs as a card in the scene. src is the file's address as the page would write it
   * ('assets/photo-3.jpg'). Opened straight from disk a browser will not let WebGL read a picture file, so ORION
   * also writes the photographs into photos.js beside this script; it is fetched only when the page is opened from
   * disk. Nothing in the page needs to link it.
   */
  photo(src, { width = 4, radius = 0.04, opacity = 1 } = {}) {
    const mat = new THREE.ShaderMaterial({ transparent: true, side: THREE.DoubleSide, uniforms: { map: { value: null }, uR: { value: radius }, uAspect: { value: 1.5 },
      uOpacity: { value: 0 }, uTint: { value: new THREE.Color(1, 1, 1) } },
      vertexShader: 'varying vec2 vUv; void main(){ vUv = uv; gl_Position = projectionMatrix * modelViewMatrix * vec4(position, 1.0); }',
      fragmentShader: `uniform sampler2D map; uniform float uR, uAspect, uOpacity; uniform vec3 uTint; varying vec2 vUv;
void main(){ vec2 p = (vUv - 0.5) * vec2(uAspect, 1.0); vec2 b = vec2(uAspect, 1.0) * 0.5 - uR; vec2 q = abs(p) - b;
  float d = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - uR; float a = 1.0 - smoothstep(-0.004, 0.004, d);
  vec4 t = texture2D(map, vUv); gl_FragColor = vec4(t.rgb * uTint, a * uOpacity); }` });
    const m = new THREE.Mesh(new THREE.PlaneGeometry(1, 1), mat);
    m.scale.set(width, width / 1.5, 1); m.visible = false; m.loaded = false;
    const name = String(src).split('/').pop();
    const img = new Image();
    img.onload = () => { const t = new THREE.Texture(img); t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; t.needsUpdate = true;
      const a = img.naturalWidth / img.naturalHeight; mat.uniforms.map.value = t; mat.uniforms.uAspect.value = a; mat.uniforms.uOpacity.value = opacity;
      m.scale.set(width, width / a, 1); m.visible = true; m.loaded = true; };
    img.onerror = () => errors.push(`ORION3D: photograph did not load (${name})`);
    if (location.protocol === 'file:') disk('photos.js').then(() => { img.src = photos[name] || src; });
    else { img.crossOrigin = 'anonymous'; img.src = src; }
    Object.defineProperty(m, 'opacity', { get: () => mat.uniforms.uOpacity.value, set: v => { mat.uniforms.uOpacity.value = v; } });
    this.scene.add(m);
    return m;
  }

  /**
   * Many copies of one shape in a single draw call. place(i, o) positions copy i by setting o.position, o.rotation
   * and o.scale. The mesh comes back with .each(fn) to move them again later (fn the same as place).
   */
  instances(geometry, material, count, place) {
    const m = new THREE.InstancedMesh(geometry, material, count), o = new THREE.Object3D();
    m.each = fn => { for (let i = 0; i < count; i++) { o.position.set(0, 0, 0); o.rotation.set(0, 0, 0); o.scale.set(1, 1, 1); fn(i, o); o.updateMatrix(); m.setMatrixAt(i, o.matrix); }
      m.instanceMatrix.needsUpdate = true; m.computeBoundingSphere(); return m; };
    m.each(place);
    this.scene.add(m);
    return m;
  }

  /** Run fn(state) every frame after the page's own onFrame callbacks (for helpers that keep themselves moving). */
  tick(fn) { this._ticks.push(fn); return this; }
}

/** Make the stage. See the options at the top of Stage; returns it even when WebGL is missing (stage.ok is then false). */
export function create(opts) { return new Stage(opts); }

/**
 * Load a .glb model the owner supplied: loadModel('assets/models/crane.glb').then(model => stage.scene.add(model)).
 * Opened from disk a browser cannot read the file, so ORION also writes the models into models.js beside this
 * script, fetched only then. No Draco or KTX2 compression. Resolves with the model's root object.
 */
export function loadModel(url) {
  const name = String(url).split('/').pop();
  const go = src => new Promise((res, rej) => new GLTFLoader().load(src, g => res(g.scene), undefined, e => { errors.push(`ORION3D: model did not load (${name})`); rej(e); }));
  return location.protocol === 'file:' ? disk('models.js').then(() => go(models[name] || url)) : go(url);
}

// ---------------------------------------------------------------------------------------------- words on the page
/**
 * Bring the page's own text in as it scrolls into view. Mark elements in the HTML:
 *   data-reveal            fades up
 *   data-reveal="words"    a heading whose words rise one after another from behind a mask
 *   data-reveal="stagger"  its children fade up one after another
 * Nothing is hidden unless this script ran (html.o3d-js), and nothing moves for a visitor who asked for less motion.
 */
export function reveal(root = document) {
  const still = mq('(prefers-reduced-motion: reduce)');
  const nodes = [...root.querySelectorAll('[data-reveal]')];
  for (const n of nodes) {
    const kind = n.getAttribute('data-reveal');
    if (kind === 'words' && !n.dataset.o3dSplit) {
      n.dataset.o3dSplit = '1';
      const walk = node => { for (const c of [...node.childNodes]) {
        if (c.nodeType === 3) { const frag = document.createDocumentFragment();
          c.textContent.split(/(\s+)/).forEach(w => { if (!w) return; if (/^\s+$/.test(w)) { frag.append(' '); return; }
            const o = document.createElement('span'); o.className = 'o3d-w'; const i = document.createElement('span'); i.textContent = w; o.append(i); frag.append(o); });
          c.replaceWith(frag); }
        else if (c.nodeType === 1 && c.tagName !== 'BR') walk(c); } };
      walk(n);
      [...n.querySelectorAll('.o3d-w > span')].forEach((s, i) => s.style.setProperty('--i', i));
    }
    if (kind === 'stagger') [...n.children].forEach((c, i) => c.style.setProperty('--i', i));
  }
  if (still || typeof IntersectionObserver !== 'function') { nodes.forEach(n => n.classList.add('is-in')); return; }
  const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { e.target.classList.add('is-in'); io.unobserve(e.target); } }),
                                      { threshold: 0.18, rootMargin: '0px 0px -8% 0px' });
  nodes.forEach(n => io.observe(n));
}
