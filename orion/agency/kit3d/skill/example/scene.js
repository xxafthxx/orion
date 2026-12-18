/* Примерстрой: the 3D scene behind the page. One building site at the blue hour before dawn, in metres.
   The page scrolls through it: the tower goes up, the city they built lights up behind it, then the railway,
   the quarry, a steel pipe losing its rust, and the sun coming up over all of it.
   Everything here is drawn from code: no model or picture files. */
(function () {
  'use strict';
  const O = window.ORION3D;

  // The numbered steps at the side follow the page with or without 3D.
  const steps = [...document.querySelectorAll('.steps a')], parts = steps.map(a => document.querySelector(a.getAttribute('href')));
  let queued = false;
  const mark = () => { queued = false; const mid = innerHeight / 2; let best = 0, gap = 1e9;
    parts.forEach((p, i) => { const b = p.getBoundingClientRect(), d = Math.abs((b.top + b.bottom) / 2 - mid); if (d < gap) { gap = d; best = i; } });
    steps.forEach((a, i) => a.classList.toggle('on', i === best)); };
  addEventListener('scroll', () => { if (!queued) { queued = true; requestAnimationFrame(mark); } }, { passive: true });
  mark();
  if (!O) return;

  const { THREE, create, reveal, smooth, lerp, clamp, rand, path, glsl } = O;
  reveal();
  const stage = create({ canvas: '#stage', background: '#05080f', fog: { color: '#0b1a33', density: 0.0019 }, far: 4000, fov: 40, exposure: 1.02,
    bloom: { strength: 0.62, radius: 0.78, threshold: 0.86 }, grain: 0.045, vignette: 0.34, parallax: 0.1,
    env: { top: '#5d86c9', bottom: '#04060b', key: '#ffd0a0', rim: '#39b8ff', intensity: 0.85 } });
  window.stage = stage;
  if (!stage.ok) return;
  const scene = stage.scene, C = c => new THREE.Color(c), R = rand(1995);
  const std = (color, roughness = 0.8, metalness = 0, extra = {}) => new THREE.MeshStandardMaterial(Object.assign({ color: C(color), roughness, metalness }, extra));
  const box = (w, h, d, mat, x = 0, y = 0, z = 0, parent = scene) => { const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat); m.position.set(x, y, z); parent.add(m); return m; };
  const CYAN = '#00adee', WARM = '#ffc58a';

  // ------------------------------------------------------------------------------------------- sky, light, ground
  const sky = stage.sky({ top: '#02050c', horizon: '#1c3f78', bottom: '#03050a', spread: 0.5, stars: 0.9,
                          sun: { dir: [0.75, 0.03, -0.66], color: '#ff9a4a', intensity: 0.8, size: 420, hug: 5.5 } });
  const L = stage.lights({ key: { color: '#ffb27a', intensity: 2.1, pos: [225, 22, -198] }, rim: { color: '#7f9fd6', intensity: 0.7, pos: [-160, 120, 140] },
                           sky: { top: '#31507d', ground: '#05070b', intensity: 0.75 } });
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(9000, 9000), std('#080c13', 0.78));
  ground.rotation.x = -Math.PI / 2; scene.add(ground);
  stage.grid({ size: 1400, step: 4, major: 5, color: CYAN, opacity: 0.3, fade: 190, y: 0.04 });
  // Vitosha, far to the south behind the city: only ever a dark shape against the horizon
  stage.terrain({ at: [60, -2500], size: 3000, res: 150, height: 330, scale: 0.0017, seed: 4, ridge: true, island: true, color: '#070d18', y: -6 });
  const dust = stage.particles({ count: 2600, box: [240, 110, 240], size: 0.42, color: '#ffd9b0', opacity: 0.5, drift: [0.7, 0.22, 0.25], twinkle: 0.6 });
  dust.position.set(0, 50, 0);

  // ------------------------------------------------------------------------------------------- facades
  // One material draws every building's walls: rows of panes, some lit, a reflection of the sky on the dark ones.
  const facades = [];
  function facade(o) {
    const mat = new THREE.ShaderMaterial({ fog: true, uniforms: THREE.UniformsUtils.merge([THREE.UniformsLib.fog, {
      uBase: { value: C(o.base) }, uGlass: { value: C(o.glass) }, uWarm: { value: C(WARM) }, uCool: { value: C('#bfe4ff') }, uEdge: { value: C(CYAN) },
      uSunDir: { value: new THREE.Vector3(0.75, 0.03, -0.66) }, uSunCol: { value: C('#ffb27a') }, uSkyCol: { value: C('#16284a') },
      uLit: { value: 0 }, uCut: { value: 1e6 }, uCutGlow: { value: 0 }, uReveal: { value: 1 } }]),
      vertexShader: `#include <common>
#include <fog_pars_vertex>
#ifdef USE_INSTANCING
attribute float aSeed; attribute float aOrder;
#endif
uniform float uReveal; varying vec3 vN, vObj, vWorld; varying float vSeed, vK;
void main(){ vec3 p = position; vec3 sc = vec3(1.0); float k = 1.0, seed = 0.0;
#ifdef USE_INSTANCING
  sc = vec3(length(instanceMatrix[0].xyz), length(instanceMatrix[1].xyz), length(instanceMatrix[2].xyz));
  k = smoothstep(aOrder * 0.8, aOrder * 0.8 + 0.2, uReveal); p.y *= k; seed = aSeed;
  vec4 w = modelMatrix * instanceMatrix * vec4(p, 1.0);
#else
  vec4 w = modelMatrix * vec4(p, 1.0);
#endif
  vObj = p * sc; vN = normal; vWorld = w.xyz; vSeed = seed; vK = k;
  vec4 mvPosition = viewMatrix * w; gl_Position = projectionMatrix * mvPosition;
#include <fog_vertex>
}`,
      fragmentShader: `#include <common>
#include <fog_pars_fragment>
uniform vec3 uBase, uGlass, uWarm, uCool, uEdge, uSunDir, uSunCol, uSkyCol; uniform float uLit, uCut, uCutGlow;
varying vec3 vN, vObj, vWorld; varying float vSeed, vK;
float hs(vec2 p){ p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
// One level of the window pattern: x = how much of this pixel is glass, y = whether its window is lit.
vec3 panes(vec2 g, vec2 w, float level, vec2 off, float lit){ float s = exp2(level); vec2 q = g / s, f = fract(q), e = w / s;
  float pane = smoothstep(0.1, 0.1 + e.x, f.x) * smoothstep(0.9, 0.9 - e.x, f.x) * smoothstep(0.2, 0.2 + e.y, f.y) * smoothstep(0.82, 0.82 - e.y, f.y);
  return vec3(pane, step(1.0 - lit * 0.34, hs(floor(q) + off + level * 7.3)), 0.0); }
void main(){ if (vObj.y > uCut) discard;
  vec3 n = normalize(vN), V = normalize(cameraPosition - vWorld);
  float wall = step(abs(n.y), 0.5);
  vec2 uv = abs(n.x) > 0.5 ? vObj.zy : vObj.xy, g = uv / vec2(2.7, 3.1);
  vec2 off = vec2(floor(vSeed * 997.0 + 0.5) + (abs(n.x) > 0.5 ? 11.0 : 0.0) + (n.x + n.z > 0.0 ? 5.0 : 0.0));
  vec2 w = fwidth(g); float lod = max(0.0, log2(max(w.x, w.y) * 7.0)), l0 = floor(lod), mixl = smoothstep(0.5, 1.0, lod - l0);
  vec3 a = panes(g, w, l0, off, uLit), b = panes(g, w, l0 + 1.0, off, uLit);
  float far = clamp(lod / 4.0, 0.0, 1.0);
  float pane = mix(mix(a.x, b.x, mixl), 0.5, far * far) * wall, on = mix(mix(a.y, b.y, mixl), uLit * 0.34, far * far) * vK;
  vec2 id = floor(g / exp2(l0)) + off;
  vec3 lamp = mix(uWarm, uCool, step(0.84, hs(id + 3.3))) * (0.55 + 0.45 * hs(id + 9.1)) * mix(1.0, 0.7, far);
  float diff = max(dot(n, uSunDir), 0.0);
  vec3 wallCol = uBase * (uSkyCol * (0.6 + 0.4 * n.y) * 2.2 + uSunCol * diff * 1.3);
  float fres = pow(1.0 - max(dot(n, V), 0.0), 3.0);
  vec3 glass = uGlass * (0.25 + uSkyCol * 2.0) + uSkyCol * fres * 2.2 + uSunCol * pow(max(dot(reflect(-V, n), uSunDir), 0.0), 40.0) * 0.9;
  vec3 c = mix(wallCol, glass, pane) + lamp * pane * on * 1.25;
  c += uEdge * smoothstep(1.1, 0.0, uCut - vObj.y) * uCutGlow * 4.0;
  gl_FragColor = vec4(c, 1.0);
#include <fog_fragment>
}` });
    facades.push(mat);
    return mat;
  }

  // ------------------------------------------------------------------------------------------- the tower
  const FLOORS = 20, FH = 3.1, TW = 26, TD = 18, NX = 5, NZ = 4, H = FLOORS * FH;
  const concrete = std('#aab2bc', 0.92), steel = std('#77828f', 0.45, 0.75);
  const slabGeo = new THREE.BoxGeometry(TW + 1.4, 0.36, TD + 1.4);
  const colGeo = new THREE.BoxGeometry(0.62, FH, 0.62); colGeo.translate(0, FH / 2, 0);
  const slabs = stage.instances(slabGeo, concrete, FLOORS + 1, (i, o) => o.position.set(0, i * FH, 0));
  const cols = stage.instances(colGeo, steel, FLOORS * NX * NZ, () => {});
  const core = box(6.5, 1, 5, std('#8f98a3', 0.95), -3, 0.5, -1.5);
  const bars = stage.instances(new THREE.BoxGeometry(0.09, 1.5, 0.09), std('#c46a2d', 0.6, 0.6), NX * NZ * 4, () => {});
  let built = -1, clad = -1;
  function setBuilt(b, c) {                                  // b floors are standing (the top one part-way up); c are clad
    c = Math.floor(c) - 1;                                   // what the cladding hides is not drawn: nothing to fight with it
    if (Math.abs(b - built) < 0.004 && c === clad) return; built = b; clad = c;
    slabs.each((i, o) => { const k = clamp(b - (i - 1)); o.position.set(0, i * FH + (1 - k) * 5, 0); o.scale.setScalar(i < c ? 0.0001 : i === 0 ? 1 : k > 0 ? lerp(0.82, 1, k) : 0.0001); });
    cols.each((n, o) => { const fl = Math.floor(n / (NX * NZ)), cc = n % (NX * NZ), k = fl < c - 1 ? 0 : clamp(b - fl + 0.35);
      o.position.set((cc % NX) / (NX - 1) * TW - TW / 2, fl * FH, Math.floor(cc / NX) / (NZ - 1) * TD - TD / 2); if (k > 0) o.scale.set(1, k, 1); else o.scale.setScalar(0.0001); });
    core.visible = c < FLOORS;
    const top = Math.min(FLOORS, Math.floor(b + 0.35)) * FH, live = b < FLOORS - 0.05 ? 1 : 0.0001;
    bars.each((n, o) => { const c = Math.floor(n / 4), q = n % 4;
      o.position.set((c % NX) / (NX - 1) * TW - TW / 2 + (q % 2 ? 0.2 : -0.2), top + 0.9, Math.floor(c / NX) / (NZ - 1) * TD - TD / 2 + (q > 1 ? 0.2 : -0.2)); o.scale.setScalar(live); });
    core.scale.y = Math.max(1, b * FH + 2.4); core.position.y = core.scale.y / 2;
  }
  const skinGeo = new THREE.BoxGeometry(TW + 2.4, H + 0.5, TD + 2.4); skinGeo.translate(0, H / 2 + 0.25, 0);
  const skin = new THREE.Mesh(skinGeo, facade({ base: '#1b2a3d', glass: '#0d1b2c' })); scene.add(skin);
  const roof = box(9, 2.6, 6, std('#2a3442', 0.7, 0.3), 5, H + 2.1, -2);

  // The name on the roof, lit once the building is finished.
  const signCv = document.createElement('canvas'); signCv.width = 1024; signCv.height = 192;
  const signTex = new THREE.CanvasTexture(signCv); signTex.colorSpace = THREE.SRGBColorSpace;
  const drawSign = () => { const x = signCv.getContext('2d'); x.clearRect(0, 0, 1024, 192); x.fillStyle = '#fff'; x.textAlign = 'center'; x.textBaseline = 'middle';
    x.font = '800 150px Manrope, "Segoe UI", Arial, sans-serif'; x.fillText('КОМАНС', 512, 104); signTex.needsUpdate = true; };
  drawSign(); if (document.fonts && document.fonts.load) document.fonts.load('800 150px Manrope', 'КОМАНС').then(drawSign, () => {});
  const signMat = new THREE.MeshBasicMaterial({ map: signTex, color: C(CYAN), transparent: true, opacity: 0, blending: THREE.AdditiveBlending, depthWrite: false, fog: false });
  const sign = new THREE.Mesh(new THREE.PlaneGeometry(19, 3.56), signMat); sign.position.set(-1.5, H + 2.9, TD / 2 + 1.3); scene.add(sign);
  const sign2 = sign.clone(); sign2.rotation.y = Math.PI / 2; sign2.position.set(TW / 2 + 1.3, H + 2.9, 0); sign2.scale.setScalar(0.82); scene.add(sign2);

  // Welding on the working floor, and the site's flood lamps.
  const sparks = [0, 1, 2].map(i => stage.glow({ color: '#bfe9ff', size: 5, intensity: 0 }));
  const lamps = [[36, 15, 27], [-38, 15, -8], [30, 15, -32]];
  lamps.forEach(([x, y, z]) => { box(0.35, y, 0.35, steel, x, y / 2, z); stage.glow({ color: WARM, size: 13, intensity: 1.1, pos: [x, y + 0.4, z] });
    const p = new THREE.PointLight(C(WARM), 2400, 190, 2); p.position.set(x, y, z); scene.add(p); });

  // ------------------------------------------------------------------------------------------- the crane
  const crane = new THREE.Group(); crane.position.set(TW / 2 + 9, 0, -TD / 2 - 5); scene.add(crane);
  const yellow = std('#f4b41a', 0.55, 0.45), MAST = 84, SEG = 2.4;
  [[-1.1, -1.1], [1.1, -1.1], [-1.1, 1.1], [1.1, 1.1]].forEach(([x, z]) => box(0.3, MAST, 0.3, yellow, x, MAST / 2, z, crane));
  const nSeg = Math.floor(MAST / SEG), brace = new THREE.BoxGeometry(0.13, Math.hypot(SEG, 2.2), 0.13);
  crane.add(stage.instances(brace, yellow, nSeg * 4, (n, o) => { const s = Math.floor(n / 4), f = n % 4, flip = (s + f) % 2 ? 1 : -1, a = Math.atan2(2.2, SEG) * flip;
    o.position.set(f === 0 ? 0 : f === 1 ? 0 : f === 2 ? -1.1 : 1.1, s * SEG + SEG / 2, f === 0 ? -1.1 : f === 1 ? 1.1 : 0);
    if (f < 2) o.rotation.z = a; else o.rotation.x = a; }));
  const top = new THREE.Group(); top.position.y = MAST; crane.add(top);
  box(3.2, 1.6, 3.2, yellow, 0, 0.8, 0, top); box(2.2, 2.3, 2, std('#dfe7ef', 0.3, 0.2), 1.9, 0.2, 2.1, top);
  const JIB = 52, CJ = 15;
  [[-0.8, 2], [0.8, 2], [0, 3.9]].forEach(([z, y]) => box(JIB, 0.24, 0.24, yellow, JIB / 2, y, z, top));
  top.add(stage.instances(new THREE.BoxGeometry(0.11, 2.75, 0.11), yellow, 52, (n, o) => { const s = Math.floor(n / 2), side = n % 2 ? 1 : -1;
    o.position.set(s * 2 + 1, 2.95, side * 0.4); o.rotation.z = (s % 2 ? 1 : -1) * 0.75; o.rotation.x = side * -0.4; }));
  box(CJ, 0.3, 1.8, yellow, -CJ / 2, 2, 0, top); box(4, 2.6, 2.2, std('#6d747c', 0.95), -CJ + 2.4, 0.6, 0, top);
  box(0.3, 9, 0.3, yellow, 0, 6.5, 0, top);
  const tie = (x, y) => { const len = Math.hypot(x, 11 - y), m = box(len, 0.08, 0.08, steel, x / 2, (11 + y) / 2, 0, top); m.rotation.z = Math.atan2(y - 11, x); };
  tie(JIB * 0.72, 3.9); tie(-CJ + 1, 2.2);
  const trolley = box(1.6, 0.5, 1.5, steel, 20, 1.6, 0, top), cable = box(0.07, 1, 0.07, steel, 20, 0, 0, top);
  const load = box(7.5, 0.34, 0.5, std('#c9d2dc', 0.35, 0.9), 20, -20, 0, top);
  const beacon = stage.glow({ color: '#ff3b30', size: 7, intensity: 1 }), jibLamp = stage.glow({ color: '#eaf4ff', size: 10, intensity: 0.9 });

  // ------------------------------------------------------------------------------------------- the city: 40 more of the 41
  const spots = [];
  for (let gx = -6; gx <= 3; gx++) for (let gz = 0; gz <= 7; gz++) {
    const x = gx * 50 - 4 + (R() - 0.5) * 16, z = -74 - gz * 48 + (R() - 0.5) * 14;
    if (Math.abs(x) < 46 && z > -110) continue;
    spots.push({ x, z, w: 17 + R() * 13, d: 15 + R() * 11, h: (7 + Math.floor(R() * 10)) * FH, far: Math.hypot(x, z), s: R() });
  }
  spots.sort((a, b) => a.s - b.s); spots.length = 40; spots.sort((a, b) => (a.far + (a.x < 20 ? 260 : 0)) - (b.far + (b.x < 20 ? 260 : 0)));
  const unit = new THREE.BoxGeometry(1, 1, 1); unit.translate(0, 0.5, 0);
  unit.setAttribute('aSeed', new THREE.InstancedBufferAttribute(new Float32Array(spots.map(() => R())), 1));
  unit.setAttribute('aOrder', new THREE.InstancedBufferAttribute(new Float32Array(spots.map((s, i) => i / 39)), 1));
  const cityMat = facade({ base: '#253446', glass: '#0b1626' });
  const city = stage.instances(unit, cityMat, 40, (i, o) => { const s = spots[i]; o.position.set(s.x, 0, s.z); o.scale.set(s.w, s.h, s.d); });
  city.frustumCulled = false;

  // ------------------------------------------------------------------------------------------- the railway
  const RZ = 120, rail = std('#b9c2cc', 0.22, 1);
  box(1700, 0.5, 5.4, std('#14171c', 1), 500, 0.25, RZ);
  box(1700, 0.17, 0.09, rail, 500, 0.74, RZ - 0.72); box(1700, 0.17, 0.09, rail, 500, 0.74, RZ + 0.72);
  stage.instances(new THREE.BoxGeometry(0.26, 0.16, 2.6), std('#737a82', 0.9), stage.pick(460, 460, 260), (i, o) => o.position.set(36 + i * 0.6, 0.58, RZ));
  stage.instances(new THREE.BoxGeometry(0.28, 8.4, 0.28), steel, 24, (i, o) => o.position.set(40 + i * 34, 4.2, RZ - 3.5));
  stage.instances(new THREE.BoxGeometry(0.12, 0.12, 3.9), steel, 24, (i, o) => { o.position.set(40 + i * 34, 7.5, RZ - 1.7); });
  box(1700, 0.07, 0.07, steel, 500, 5.7, RZ); box(1700, 0.07, 0.07, steel, 500, 7.3, RZ);
  stage.glow({ color: '#ff3b30', size: 3.2, intensity: 1.2, pos: [176, 4.6, RZ + 3] }); box(0.2, 4.6, 0.2, steel, 176, 2.3, RZ + 3);
  stage.glow({ color: '#39ff9a', size: 3.2, intensity: 1.1, pos: [382, 4.6, RZ + 3] }); box(0.2, 4.6, 0.2, steel, 382, 2.3, RZ + 3);
  const train = new THREE.Group(); scene.add(train);
  box(64, 3.1, 2.8, std('#0d131c', 0.4, 0.7), 0, 2.45, RZ, train);
  box(61, 0.8, 3.0, new THREE.MeshBasicMaterial({ color: C('#ffd9a0').multiplyScalar(2.3) }), 0, 3.05, RZ, train);
  const head = stage.glow({ color: '#f1f7ff', size: 12, intensity: 1.4 }), tail = stage.glow({ color: '#ff2e2e', size: 2.6, intensity: 0.9 });

  // ------------------------------------------------------------------------------------------- the quarry
  // A pit cut in benches into a low hill, with a way in on the side the camera comes from.
  const QX = 330, QZ = -190, PITR = 34, way = new THREE.Vector2(-0.64, 0.77);
  const qh = (x, z) => { const dx = x - QX, dz = z - QZ, d = Math.hypot(dx, dz) || 1;
    const edge = 1 - smooth(Math.max(Math.abs(dx), Math.abs(dz)) / 170, 0.58, 0.97);
    const open = 1 - 0.9 * smooth((dx * way.x + dz * way.y) / d, 0.5, 0.92);
    const hill = (12 + 50 * O.fbm(x * 0.011, z * 0.011, { seed: 23, octaves: 4 })) * edge * open;
    const k = (d + (O.fbm(x * 0.028, z * 0.028, { seed: 31, octaves: 3 }) - 0.5) * 30 - PITR) / 15;
    const bench = k <= 0 ? 0 : (Math.floor(k) + smooth(k - Math.floor(k), 0.8, 1)) * 7;
    return Math.min(hill, bench) - (1 - edge) * 4; };
  const qres = stage.pick(240, 180, 120), qg = new THREE.PlaneGeometry(340, 340, qres, qres); qg.rotateX(-Math.PI / 2);
  for (let i = 0, q = qg.attributes.position; i < q.count; i++) q.setY(i, qh(q.getX(i) + QX, q.getZ(i) + QZ));
  qg.computeVertexNormals();
  const qcol = new Float32Array(qg.attributes.position.count * 3), rock = C('#b0946c'), gravel = C('#77726a');   // strata in the rock, gravel on the pit floor
  for (let i = 0, q = qg.attributes.position; i < q.count; i++) { const y = q.getY(i), x = q.getX(i), z = q.getZ(i);
    const steep = 1 - Math.pow(qg.attributes.normal.getY(i), 6);                       // the faces of the benches sit in shadow
    const k = y < 0.4 ? 0.9 + 0.2 * O.noise2(x * 0.3, z * 0.3, 7) : (0.74 + 0.5 * O.fbm(y * 0.26, (x + z) * 0.014, { seed: 9, octaves: 3 })) * (1 - 0.5 * steep);
    const c = y < 0.4 ? gravel : rock; qcol[i * 3] = c.r * k; qcol[i * 3 + 1] = c.g * k; qcol[i * 3 + 2] = c.b * k; }
  qg.setAttribute('color', new THREE.BufferAttribute(qcol, 3));
  const pit = new THREE.Mesh(qg, std('#ffffff', 1, 0, { flatShading: true, vertexColors: true })); pit.position.set(QX, 0.35, QZ); scene.add(pit);
  const sand = std('#c9b189', 1), grit = std('#8f939a', 1);
  [[-14, 2, 9, 7.5, sand], [4, -10, 10.5, 9, sand], [19, 7, 8, 6.5, grit], [-3, 18, 7, 5.5, grit], [22, -13, 6.5, 5, sand], [-22, -11, 6, 4.6, grit]].forEach(([x, z, r, h, m]) => {
    const c = new THREE.Mesh(new THREE.ConeGeometry(r, h, 32, 1, true), m); c.position.set(QX + x, h / 2, QZ + z); scene.add(c); });
  const belt = (x0, z0, x1, y1, z1) => { const len = Math.hypot(x1 - x0, y1, z1 - z0), g = new THREE.Group(); g.position.set((x0 + x1) / 2, y1 / 2 + 0.9, (z0 + z1) / 2);
    g.lookAt(x1, y1 + 0.9, z1); box(1.5, 0.4, len, std('#46505c', 0.6, 0.6), 0, 0, 0, g); scene.add(g);
    for (let i = 1; i < 4; i++) { const t = i / 4; box(0.2, y1 * t + 0.9, 0.2, steel, lerp(x0, x1, t), (y1 * t + 0.9) / 2, lerp(z0, z1, t)); }
    stage.glow({ color: WARM, size: 5, intensity: 1.1, pos: [x1, y1 + 2.2, z1] }); };
  belt(QX - 31, QZ + 12, QX - 14, 8.2, QZ + 3); belt(QX + 27, QZ + 1, QX + 5, 9.8, QZ - 9);
  box(6, 6.5, 5, std('#3f4955', 0.6, 0.5), QX - 31, 3.25, QZ + 14); box(5, 5, 5, std('#5a6573', 0.6, 0.5), QX + 28, 2.5, QZ + 3);
  [[QX - 26, 19, QZ - 20], [QX + 22, 21, QZ + 24]].forEach(([x, y, z]) => { box(0.3, y, 0.3, steel, x, y / 2, z); stage.glow({ color: WARM, size: 16, intensity: 1.2, pos: [x, y + 0.5, z] });
    const pl = new THREE.PointLight(C(WARM), 7000, 240, 2); pl.position.set(x, y, z); scene.add(pl); });

  // ------------------------------------------------------------------------------------------- Coating: rust leaving steel
  const PX = 346, PZ = 150, PLEN = 34, clean = { value: 0 };
  const pipeMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.3, metalness: 1, envMapIntensity: 0.75 });
  pipeMat.onBeforeCompile = sh => {
    sh.uniforms.uClean = clean;
    sh.vertexShader = sh.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vOP;').replace('#include <begin_vertex>', '#include <begin_vertex>\nvOP = position;');
    sh.fragmentShader = sh.fragmentShader.replace('#include <common>', '#include <common>\nvarying vec3 vOP; uniform float uClean;\n' + glsl.noise)
      .replace('#include <color_fragment>', `#include <color_fragment>
  float along = vOP.x / ${PLEN.toFixed(1)} + 0.5;
  float rustM = smoothstep(-0.05, 0.05, (1.0 - along) + (o3dFbm(vOP * 1.1) - 0.5) * 0.3 - (uClean * 1.5 - 0.25));
  vec3 rustC = mix(vec3(0.13, 0.042, 0.016), vec3(0.34, 0.125, 0.036), o3dFbm(vOP * 4.5 + 4.0));
  rustC = mix(rustC, vec3(0.045, 0.022, 0.016), smoothstep(0.55, 0.72, o3dFbm(vOP * 16.0)) * 0.7);
  rustC = mix(rustC, vec3(0.50, 0.22, 0.06), smoothstep(0.62, 0.8, o3dFbm(vOP * 9.0 + 11.0)) * 0.5);
  vec3 steelC = vec3(0.46, 0.52, 0.60) * (0.9 + 0.1 * o3dNoise(vec3(vOP.x * 0.4, vOP.yz * 26.0)));
  diffuseColor.rgb = mix(steelC, rustC, rustM);`)
      .replace('#include <roughnessmap_fragment>', '#include <roughnessmap_fragment>\nroughnessFactor = mix(0.26, 0.82 + 0.16 * o3dNoise(vOP * 30.0), rustM);')
      .replace('#include <metalnessmap_fragment>', '#include <metalnessmap_fragment>\nmetalnessFactor = mix(1.0, 0.08, rustM);')
      .replace('#include <emissivemap_fragment>', '#include <emissivemap_fragment>\ntotalEmissiveRadiance += vec3(0.0, 0.68, 0.93) * pow(1.0 - abs(rustM - 0.5) * 2.0, 2.0) * 3.2;');
  };
  const pipeGeo = new THREE.CylinderGeometry(1.35, 1.35, PLEN, 72, 48, true); pipeGeo.rotateZ(Math.PI / 2);
  const bore = new THREE.CylinderGeometry(1.24, 1.24, PLEN, 48, 1, true); bore.rotateZ(Math.PI / 2);
  const rim = new THREE.RingGeometry(1.24, 1.35, 48); rim.rotateY(Math.PI / 2);
  const dark = new THREE.MeshStandardMaterial({ color: C('#1a1410'), roughness: 0.9, side: THREE.BackSide });
  [[0, 4.42, 0], [0, 2.05, -1.42], [0, 2.05, 1.42]].forEach(([x, y, z]) => { const g = new THREE.Group(); g.position.set(PX + x, y, PZ + z); scene.add(g);
    g.add(new THREE.Mesh(pipeGeo, pipeMat), new THREE.Mesh(bore, dark));
    [-1, 1].forEach(s => { const r = new THREE.Mesh(rim, std('#8d99a6', 0.4, 1, { side: THREE.DoubleSide })); r.position.x = s * PLEN / 2; g.add(r); }); });
  [-12, -4, 4, 12].forEach(x => box(0.5, 0.7, 5.2, std('#4a3524', 0.95), PX + x, 0.35, PZ));
  const pipeLamp = new THREE.PointLight(C('#dff1ff'), 520, 70, 2); pipeLamp.position.set(PX - 6, 10, PZ + 12); scene.add(pipeLamp);
  const farLamp = new THREE.PointLight(C('#cfe8ff'), 900, 80, 2); farLamp.position.set(PX + 13, 9, PZ + 9); scene.add(farLamp);

  // ------------------------------------------------------------------------------------------- the camera's road through the page
  stage.chapters([
    { el: '#hero',     pos: [-44, 5, 74],      look: [2, 27, 0],        shift: 0.2, liftPhone: 0.24 },
    { el: '#visoko',   pos: [-96, 40, 76],     look: [0, 31, 0],        shift: -0.2 },
    { el: '#sgradi',   pos: [-150, 58, 120],   look: [-30, 26, -200],   shift: 0.14, fov: 38 },
    { el: '#infra',    pos: [66, 3.4, 124.7],  look: [420, 9, 119],     shift: 0.16, fov: 38 },
    { el: '#kariera',  pos: [262, 16, -100],   look: [336, 9, -198],    shift: -0.2 },
    { el: '#tehnologia', pos: [329, 5.4, 159],   look: [346, 3.3, 150],   shift: 0.22, fov: 34 },
    { el: '#ekip',     pos: [300, 26, 190],    look: [20, 30, -40],     lift: 0.14, liftPhone: 0.3, fov: 34 },
    { el: '#contact',  pos: [-150, 44, 170],   look: [220, 84, -150],   shift: 0.06, fov: 42 },
  ]);

  // The sun stands where each shot wants it, and climbs at the end. Per chapter: its bearing (x, z) and height.
  const sunX = path([0.75, 0.75, 0.45, 0.975, 0.75, -0.5, 0.75, 0.756]), sunZ = path([-0.66, -0.66, -0.89, -0.22, -0.66, -0.87, -0.66, -0.654]);
  const sunY = path([0.03, 0.03, 0.03, 0.035, 0.03, 0.03, 0.07, 0.12]);
  const sunDir = new THREE.Vector3(), tmp = new THREE.Color(), wp = new THREE.Vector3();
  const night = { top: C('#02050c'), hor: C('#1c3f78'), fog: C('#0b1a33') }, day = { top: C('#0c2148'), hor: C('#4b6fb5'), fog: C('#1d3157') };

  stage.onFrame(({ t, u }) => {
    const cladNow = lerp(2.2, FLOORS + 0.4, smooth(u, 0.1, 1.2));
    setBuilt(lerp(9.3, FLOORS, smooth(u, 0.02, 0.95)), cladNow);
    skin.material.uniforms.uCut.value = cladNow * FH; skin.material.uniforms.uCutGlow.value = cladNow < FLOORS ? 1 : 0;
    skin.material.uniforms.uLit.value = 0.25 + 0.75 * smooth(u, 0.6, 1.7);
    cityMat.uniforms.uReveal.value = 0.24 + 0.76 * smooth(u, 1.1, 2.0); cityMat.uniforms.uLit.value = 0.4 + 0.6 * smooth(u, 1.2, 2.2);
    const done = smooth(u, 1.15, 1.5); signMat.opacity = done * (0.92 + 0.08 * Math.sin(t * 9)) * 1.0; roof.scale.setScalar(Math.max(0.0001, done));
    signMat.color.set(CYAN).multiplyScalar(1 + done * 1.6);

    // the crane keeps working until the last floor is in
    top.rotation.y = 2.5 + Math.sin(t * 0.11) * 0.75;
    const reach = 22 + Math.sin(t * 0.17 + 1) * 12, drop = MAST - (built * FH + 6) - (0.5 + 0.5 * Math.sin(t * 0.23)) * 14;
    trolley.position.x = cable.position.x = load.position.x = reach;
    cable.scale.y = drop; cable.position.y = 1.4 - drop / 2; load.position.y = 1.4 - drop;
    top.localToWorld(wp.set(0, 11.4, 0)); beacon.position.copy(wp); beacon.material.opacity = 0.35 + 0.65 * (Math.sin(t * 2.6) > 0.2 ? 1 : 0.15);
    top.localToWorld(wp.set(JIB * 0.5, 1.4, 0)); jibLamp.position.copy(wp);
    const working = built < FLOORS - 0.05 ? 1 : 0;
    sparks.forEach((s, i) => { const k = Math.floor(t * 0.35 + i * 0.37), r = rand(k * 7 + i * 13 + 3);
      s.position.set((r() - 0.5) * TW, Math.floor(built + 0.35) * FH + 0.5, (r() > 0.5 ? 1 : -1) * TD / 2); const f = Math.sin(t * 47 + i * 5) * Math.sin(t * 31 + i);
      s.material.opacity = working * (f > 0.25 ? 1 : 0.06); s.scale.setScalar(3 + f * 3); });

    const tx = -160 + ((t * 52 + 340) % 980); train.position.x = tx; head.position.set(tx + 32.5, 2.2, RZ); tail.position.set(tx - 32.3, 2.2, RZ);

    clean.value = smooth(u, 4.55, 5.5);

    // dawn
    const dawn = smooth(u, 5.3, 6.8);
    sunDir.set(sunX(u), sunY(u), sunZ(u)).normalize();
    const su = sky.material.uniforms;
    su.uSunDir.value.copy(sunDir); su.uSun.value = lerp(0.85, 1.9, dawn); su.uStars.value = lerp(0.9, 0.15, dawn);
    su.uTop.value.lerpColors(night.top, day.top, dawn); su.uHor.value.lerpColors(night.hor, day.hor, dawn);
    scene.fog.color.lerpColors(night.fog, day.fog, dawn);
    L.key.position.copy(sunDir).multiplyScalar(300); L.key.intensity = lerp(2.1, 3.3, dawn); L.sky.intensity = lerp(0.75, 1.15, dawn);
    stage.renderer.toneMappingExposure = lerp(1.02, 1.14, dawn);
    tmp.set('#16284a').lerp(C('#2a467c'), dawn);
    facades.forEach(m => { m.uniforms.uSunDir.value.copy(sunDir); m.uniforms.uSkyCol.value.copy(tmp); m.uniforms.uSunCol.value.set('#ffb27a').multiplyScalar(lerp(1, 2.8, dawn)); });
  });
  stage.start();
})();
