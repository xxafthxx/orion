// ORION memory constellation: the core's inner plexus unfolds into the mind map graph inside the main HUD.
// The camera glides into the core, the shell dissolves outward, and every inner star peels off to become a note.
// Closing plays the same path in reverse, so the core reforms where it was. Data: GET /api/mind-map (notegraph.py).
import * as THREE from 'three';
import { prepare, layout, clusters, curvePoint } from './constellation.js';

const MAX_NODES = 750, MAX_LABELS = 40, EDGE_STEPS = 18, R = 1.15, FOV_HOME = 40, FOV_MAP = 46;
const reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;
const OPEN_S = reduced ? 0.6 : 2.9, CLOSE_S = reduced ? 0.5 : 2.2;
// The core's own colours: one cool tint per cluster of connected thoughts, the core's orange for each cluster's
// best connected thought, and a quiet grey-blue for thoughts nothing connects to yet.
const PALETTE = ['#2fe1ff', '#7df0d0', '#6aa8ff', '#b8f1ff', '#4fc3c9', '#9db4ff'].map(c => new THREE.Color(c));
const LOOSE = new THREE.Color('#6f9bb0'), HUB = new THREE.Color('#ffa55c');
const ORANGE = new THREE.Color('#ff8418'), VIOLET = new THREE.Color('#a69be8'), WHITE = new THREE.Color('#ffffff');

const clamp01 = t => Math.min(Math.max(t, 0), 1);
const smooth = (a, b, t) => { t = clamp01((t - a) / (b - a)); return t * t * (3 - 2 * t); };
const inOut = t => { t = clamp01(t); return t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2; };
const lerp = (a, b, t) => a + (b - a) * t;
const hash = i => { const s = Math.sin(i * 127.1 + 311.7) * 43758.5453; return s - Math.floor(s); };

const NODE_VS = /* glsl */`
attribute float aSize; attribute float aSeed; attribute float aAlpha; attribute float aBoost; attribute vec3 aCol;
uniform float uTime; uniform float uPx; uniform float uAudio; uniform float uR;
varying vec3 vCol; varying float vAlpha; varying float vFocus;
void main(){
  vec4 mv = modelViewMatrix*vec4(position,1.0);
  vec4 c = modelViewMatrix*vec4(0.0,0.0,0.0,1.0);
  float depth = clamp((mv.z-c.z)/uR*0.5+0.5, 0.0, 1.0);
  float tw = 0.78+0.22*sin(uTime*(0.6+aSeed*1.8)+aSeed*40.0);
  gl_PointSize = clamp(aSize*aBoost*uPx*(0.92+0.08*tw)*(1.0+uAudio*0.35)/-mv.z, 1.5, 180.0);
  gl_Position = projectionMatrix*mv;
  vCol = aCol; vAlpha = aAlpha*tw*mix(0.55,1.0,depth); vFocus = smoothstep(1.3,1.6,aBoost);
}`;
const NODE_FS = /* glsl */`
varying vec3 vCol; varying float vAlpha; varying float vFocus;
void main(){
  float d = length(gl_PointCoord-0.5);
  if (d > 0.5) discard;
  float halo = exp(-d*d*28.0)*(1.0-smoothstep(0.35,0.5,d));
  float hot = 1.0-smoothstep(0.015,0.1,d);
  float ring = (1.0-smoothstep(0.012,0.035,abs(d-0.3)))*vFocus*0.2;
  gl_FragColor = vec4(mix(vCol,vec3(1.0,0.63,0.3),vFocus*0.65)+vec3(hot*0.7),
    min((halo*0.68+hot+ring)*vAlpha,1.0));
}`;
const EDGE_VS = /* glsl */`
attribute vec3 aCol; attribute float aAlong; attribute float aSuggested;
uniform float uR; varying vec3 vCol; varying float vDepth; varying float vAlong; varying float vSuggested;
void main(){
  vec4 mv = modelViewMatrix*vec4(position,1.0);
  vec4 c = modelViewMatrix*vec4(0.0,0.0,0.0,1.0);
  vDepth = clamp((mv.z-c.z)/uR*0.5+0.5, 0.0, 1.0); vCol = aCol; vAlong = aAlong; vSuggested = aSuggested;
  gl_Position = projectionMatrix*mv;
}`;
const EDGE_FS = /* glsl */`
varying vec3 vCol; varying float vDepth; varying float vAlong; varying float vSuggested;
void main(){
  if(vSuggested > 0.5 && fract(vAlong*12.0) > 0.52) discard;
  float taper = 0.45+0.55*sin(vAlong*3.14159);
  gl_FragColor = vec4(vCol*mix(0.38,1.0,vDepth)*taper,1.0);
}`;

/** The note's text without a first heading that only repeats its title. */
function body(n) {
  const text = n.preview || '', first = text.match(/^#\s+(.+)\s*/);
  return first && first[1].trim() === n.title ? text.slice(first[0].length) : text;
}

function el(tag, cls, parent, text) {
  const e = document.createElement(tag); if (cls) e.className = cls; if (text) e.textContent = text;
  if (parent) parent.append(e); return e;
}

/**
 * The memory map lives in the core's own scene. `innerSpin`/`innerPoints` are the core's inner constellation
 * (the stars that become notes); `view()` gives {W, H, pr, homeZ} so the camera can return exactly home.
 */
export function createMemoryMap({ scene, camera, canvas, glow, innerSpin, innerPoints, view }) {
  const root = new THREE.Group(); root.visible = false; scene.add(root);
  const stage = canvas.parentElement;
  let phase = 'idle', k = 0, t = 0, graph = null, sel = -1, hover = -1, loadId = 0;
  let nodes = [], edges = [], dst = [], src = [], delay = [], neighbours = [], group = [], groupSize = [];
  let points = null, lines = null, nodeAttr = null, edgeAttr = null;
  const filters = { suggestions: true, navigation: false };
  const cur = { yaw: 0, pitch: 0, dist: 5.6, target: new THREE.Vector3(), fov: FOV_HOME };
  const goal = { yaw: 0, pitch: 0, dist: 5.6, target: new THREE.Vector3() };
  const from = { yaw: 0, pitch: 0, dist: 5.6, target: new THREE.Vector3(), fov: FOV_MAP };
  let restDist = 3.3, lastInput = 0, flash = 0, found = null;
  const screen = { x: new Float32Array(MAX_NODES), y: new Float32Array(MAX_NODES), r: new Float32Array(MAX_NODES), on: new Uint8Array(MAX_NODES) };
  const _v = new THREE.Vector3(), _w = new THREE.Vector3(), _c = new THREE.Color(), _m = new THREE.Matrix4();

  // Distant dust that only exists inside the map, for parallax while orbiting.
  const dustPos = new Float32Array(900 * 3);
  for (let i = 0; i < 900; i++) {
    const y = hash(i) * 2 - 1, r = Math.sqrt(1 - y * y), th = hash(i + 900) * Math.PI * 2, d = 4 + hash(i + 1800) * 10;
    dustPos.set([Math.cos(th) * r * d, y * d, Math.sin(th) * r * d], i * 3);
  }
  const dustGeo = new THREE.BufferGeometry(); dustGeo.setAttribute('position', new THREE.BufferAttribute(dustPos, 3));
  const dust = new THREE.Points(dustGeo, new THREE.PointsMaterial({ map: glow, size: 0.035, color: 0x7fb6d6, transparent: true,
    opacity: 0, blending: THREE.AdditiveBlending, depthTest: false, depthWrite: false }));
  dust.frustumCulled = false; root.add(dust);
  const pulseGeo = new THREE.BufferGeometry(); pulseGeo.setAttribute('position', new THREE.BufferAttribute(new Float32Array(64 * 3), 3));
  const pulses = new THREE.Points(pulseGeo, new THREE.PointsMaterial({ map: glow, size: 0.045, color: 0xffd2a8, transparent: true,
    opacity: 0.75, blending: THREE.AdditiveBlending, depthTest: false, depthWrite: false }));
  pulses.frustumCulled = false; root.add(pulses);
  const U = { uTime: { value: 0 }, uPx: { value: 500 }, uAudio: { value: 0 }, uR: { value: R } };
  let gR = R, dens = 1, edgeDens = 1;          // per graph: radius, and brightness so many stars do not add up to white
  const base = { transparent: true, depthWrite: false, depthTest: false, blending: THREE.AdditiveBlending };

  // Broken orbital guides echo the core's instruments. They never join notes or imply a relationship.
  const guides = new THREE.Group(); root.add(guides);
  for (let ring = 0; ring < 3; ring++) {
    const p = [], radius = 1.25 + ring * 0.09;
    for (let j = 0; j < 180; j++) {
      if ((j + ring * 17) % 60 > 38) continue;
      for (const a of [j, j + 0.65]) {
        const theta = a / 180 * Math.PI * 2;
        p.push(Math.cos(theta) * radius, Math.sin(theta) * radius, 0);
      }
    }
    const geometry = new THREE.BufferGeometry(); geometry.setAttribute('position', new THREE.Float32BufferAttribute(p, 3));
    const orbit = new THREE.LineSegments(geometry, new THREE.LineBasicMaterial({ ...base,
      color: ring === 2 ? 0xff9a46 : 0x389bb4, opacity: 0 }));
    orbit.rotation.set(0.45 + ring * 0.28, ring * 0.35, ring * 0.7); guides.add(orbit);
  }
  {                                             // the core's tick dial, laid flat around the whole constellation
    const p = [];
    for (let j = 0; j < 120; j++) {
      const theta = j / 120 * Math.PI * 2, inner = j % 10 ? 1.62 : 1.57;
      p.push(Math.cos(theta) * inner, Math.sin(theta) * inner, 0, Math.cos(theta) * 1.66, Math.sin(theta) * 1.66, 0);
    }
    const geometry = new THREE.BufferGeometry(); geometry.setAttribute('position', new THREE.Float32BufferAttribute(p, 3));
    const dial = new THREE.LineSegments(geometry, new THREE.LineBasicMaterial({ ...base, color: 0x2fe1ff, opacity: 0 }));
    dial.rotation.x = Math.PI / 2; guides.add(dial);
  }

  // ---- DOM overlay inside the stage (no new window) ----
  const layer = el('div', 'mm-layer', stage); layer.hidden = true;
  const labelBox = el('div', 'mm-labels', layer);
  const labels = Array.from({ length: MAX_LABELS }, () => el('span', 'mm-label', labelBox));
  const reticle = el('div', 'mm-reticle', layer);
  const tip = el('div', 'mm-tip', layer), tipTitle = el('b', null, tip), tipMeta = el('span', null, tip), tipText = el('p', null, tip);
  const card = el('aside', 'mm-card', layer);
  el('small', 'mm-eyebrow', card, 'MEMORY CONSTELLATION');
  const intro = el('p', 'mm-intro', card, 'Follow a thought. Discover what connects.');
  const search = el('input', 'mm-search', card); search.type = 'search'; search.placeholder = 'Find a note…';
  search.spellcheck = false; search.setAttribute('aria-label', 'Find a note in the mind map');
  const filterBar = el('div', 'mm-filters', card);
  const suggestBtn = el('button', 'mm-filter', filterBar, 'Related thoughts'); suggestBtn.type = 'button';
  const navBtn = el('button', 'mm-filter', filterBar, 'Index links'); navBtn.type = 'button';
  suggestBtn.title = 'Show suggestions based on shared tags or distinctive terms';
  navBtn.title = 'Show the generated filing indexes and their navigation links';
  const legend = el('div', 'mm-legend', card);
  el('span', 'written', legend, 'Written link'); el('span', 'suggested', legend, 'Suggested');
  const cardTitle = el('h3', null, card), cardFolder = el('p', 'mm-folder', card), cardText = el('p', 'mm-preview', card);
  const cardLinks = el('div', 'mm-links', card);
  const moreLinks = el('button', 'mm-more', card, 'Show more connections'); moreLinks.type = 'button'; moreLinks.hidden = true;
  let linkLimit = 24;
  moreLinks.onclick = () => { linkLimit += 24; showCard(); };
  const warnings = el('p', 'mm-warning', card); warnings.hidden = true;
  const openNote = el('a', 'mm-open', card, 'OPEN IN OBSIDIAN'); openNote.hidden = true;
  const bar = el('div', 'mm-bar', layer);
  const count = el('span', 'mm-count', bar);
  el('span', 'mm-hint', bar, 'Drag to orbit · Wheel to zoom · Right-drag to pan · Click a star');
  const centre = el('button', 'mm-btn', bar, 'RECENTRE'); centre.type = 'button';
  const closeBtn = el('button', 'mm-btn mm-close', bar, 'RETURN TO CORE · ESC'); closeBtn.type = 'button';
  centre.onclick = () => { select(-1); goal.target.set(0, 0, 0); goal.dist = restDist; };
  closeBtn.onclick = () => close();
  function changeFilter(name) {
    filters[name] = !filters[name];
    const selected = nodes[sel]?.id, query = search.value;
    build(graph);
    restDist = fitDist(); goal.dist = restDist; goal.target.set(0, 0, 0);
    search.value = query; search.dispatchEvent(new Event('input'));
    const i = nodes.findIndex(n => n.id === selected); if (i >= 0) select(i);
    lastInput = performance.now();
  }
  suggestBtn.onclick = () => changeFilter('suggestions'); navBtn.onclick = () => changeFilter('navigation');
  search.addEventListener('input', () => {
    const q = search.value.trim().toLowerCase();
    found = q ? new Set(nodes.map((n, i) => `${n.title} ${n.folder || ''}`.toLowerCase().includes(q) ? i : -1).filter(i => i >= 0)) : null;
  });
  search.addEventListener('keydown', e => {
    if (e.key === 'Enter' && found?.size) {          // best match: exact title, then title start, then anything
      e.preventDefault();
      const q = search.value.trim().toLowerCase(), score = i => { const s = nodes[i].title.toLowerCase(); return s === q ? 0 : s.startsWith(q) ? 1 : s.includes(q) ? 2 : 3; };
      select([...found].sort((a, b) => score(a) - score(b) || a - b)[0]);
    }
    e.stopPropagation();                         // typing here must not trigger push-to-talk or other HUD keys
    if (e.key === 'Escape') { search.blur(); close(); }
  });

  function build(data) {
    for (const o of [points, lines]) if (o) { root.remove(o); o.geometry.dispose(); o.material.dispose(); }
    const prep = prepare(data, filters);
    graph = data; nodes = prep.nodes; edges = prep.edges; sel = -1; hover = -1; found = null; search.value = '';
    gR = R * Math.min(1.5, Math.max(1, Math.cbrt(nodes.length / 160))); U.uR.value = gR;
    dens = Math.min(1, Math.sqrt(180 / Math.max(1, nodes.length))); edgeDens = Math.min(1, Math.sqrt(200 / Math.max(1, edges.length)));
    dst = layout(nodes, edges, gR).map(p => new THREE.Vector3().fromArray(p)); src = nodes.map(() => new THREE.Vector3());
    guides.scale.setScalar(gR * 0.82);
    neighbours = nodes.map(() => []);
    edges.forEach((e, i) => { neighbours[e.a].push([e.b, i]); neighbours[e.b].push([e.a, i]); });
    group = clusters(nodes, edges); groupSize = [];
    for (const g of group) groupSize[g] = (groupSize[g] || 0) + 1;
    const hubs = new Set();                    // nodes are sorted by connections, so the first of a cluster is its hub
    nodes.forEach((x, i) => { x.hub = groupSize[group[i]] >= 3 && !hubs.has(group[i]); hubs.add(group[i]); });
    for (const e of edges) e.bridge = group[e.a] !== group[e.b];
    const rank = nodes.map((_, i) => i);      // already sorted by degree: hubs unfold first
    delay = rank.map(r => 0.38 * r / Math.max(nodes.length - 1, 1) + hash(r + 7) * 0.06);
    const n = nodes.length;
    const pos = new Float32Array(n * 3), col = new Float32Array(n * 3), size = new Float32Array(n), seed = new Float32Array(n);
    const alpha = new Float32Array(n), boost = new Float32Array(n).fill(1);
    nodes.forEach((x, i) => {
      (x.hub ? HUB : groupSize[group[i]] < 2 ? LOOSE : PALETTE[group[i] % PALETTE.length]).toArray(col, i * 3);
      size[i] = x.navigation ? 0.035 : (x.hub ? 0.09 : groupSize[group[i]] < 2 ? 0.052 : 0.068)
        + 0.012 * Math.min(4, Math.log2(1 + x.degree));
      seed[i] = hash(i + 51);
    });
    const g = new THREE.BufferGeometry();
    nodeAttr = { pos: new THREE.BufferAttribute(pos, 3), alpha: new THREE.BufferAttribute(alpha, 1), boost: new THREE.BufferAttribute(boost, 1), size };
    g.setAttribute('position', nodeAttr.pos); g.setAttribute('aCol', new THREE.BufferAttribute(col, 3));
    g.setAttribute('aSize', new THREE.BufferAttribute(size, 1)); g.setAttribute('aSeed', new THREE.BufferAttribute(seed, 1));
    g.setAttribute('aAlpha', nodeAttr.alpha); g.setAttribute('aBoost', nodeAttr.boost);
    points = new THREE.Points(g, new THREE.ShaderMaterial({ ...base, uniforms: U, vertexShader: NODE_VS, fragmentShader: NODE_FS }));
    const lg = new THREE.BufferGeometry();
    const vertexCount = edges.length * EDGE_STEPS * 2, along = new Float32Array(vertexCount), dashed = new Float32Array(vertexCount);
    edges.forEach((edge, i) => {
      const a = dst[edge.a], b = dst[edge.b];
      _v.subVectors(b, a); const len = _v.length();
      _w.set(0, 1, 0).cross(_v); if (_w.lengthSq() < 0.0001) _w.set(1, 0, 0).cross(_v);
      edge.bend = _w.normalize().multiplyScalar(Math.min(gR * 0.12, len * 0.09) * (i % 2 ? -1 : 1)).toArray();
      for (let j = 0; j < EDGE_STEPS * 2; j++) {
        const v = i * EDGE_STEPS * 2 + j;
        along[v] = (Math.floor(j / 2) + j % 2) / EDGE_STEPS;
        dashed[v] = edge.kind === 'link' ? 0 : 1;
      }
    });
    edgeAttr = { pos: new THREE.BufferAttribute(new Float32Array(vertexCount * 3), 3),
      col: new THREE.BufferAttribute(new Float32Array(vertexCount * 3), 3), glow: new Float32Array(edges.length), along };
    lg.setAttribute('position', edgeAttr.pos); lg.setAttribute('aCol', edgeAttr.col);
    lg.setAttribute('aAlong', new THREE.BufferAttribute(along, 1)); lg.setAttribute('aSuggested', new THREE.BufferAttribute(dashed, 1));
    lines = new THREE.LineSegments(lg, new THREE.ShaderMaterial({ ...base, uniforms: U, vertexShader: EDGE_VS, fragmentShader: EDGE_FS }));
    points.frustumCulled = lines.frustumCulled = false;
    root.add(lines, points);
    const shown = prep.dropped > 0 ? ` (showing the ${n} best connected)` : '';
    const written = edges.filter(e => e.kind === 'link').length, suggested = edges.filter(e => e.kind === 'suggested').length;
    count.textContent = `${graph.demo ? 'EXAMPLE · ' : ''}${n} notes · ${written} links · ${suggested} suggested${shown}`;
    suggestBtn.setAttribute('aria-pressed', String(filters.suggestions)); navBtn.setAttribute('aria-pressed', String(filters.navigation));
    const navCount = (data.edges || []).filter(e => e.kind === 'navigation').length;
    navBtn.hidden = !navCount && !(data.nodes || []).some(n => n.navigation);
    warnings.textContent = [...(data.warnings || []), ...(data.unresolved ? [`${data.unresolved} written link${data.unresolved === 1 ? '' : 's'} could not be resolved.`] : []),
      ...(prep.dropped ? [`${prep.dropped} notes exceed the display limit.`] : []),
      ...(edges.length >= 2400 ? ['Showing up to 2,400 connections.'] : [])].join(' ');
    warnings.hidden = !warnings.textContent;
    canvas.dataset.mindNodes = String(n); canvas.dataset.mindEdges = String(edges.length);
    showCard();
  }

  /** Where each note starts: on one of the inner constellation's stars, as they are right now. */
  function sources() {
    const p = innerPoints.geometry.attributes.position, m = p.count;
    innerSpin.updateMatrixWorld(); _m.copy(innerSpin.matrixWorld);
    for (let i = 0; i < nodes.length; i++) {
      const j = (i * 37) % m;
      src[i].fromBufferAttribute(p, j).applyMatrix4(_m);
      if (i >= m) src[i].addScalar((hash(i) - 0.5) * 0.03);
    }
  }

  function homePose(out) { out.yaw = 0; out.pitch = 0; out.dist = view().homeZ; out.target.set(0, 0, 0); out.fov = FOV_HOME; return out; }
  function fitDist() {
    const tan = Math.tan(FOV_MAP * Math.PI / 360);
    return 1.22 * gR / (tan * Math.min(1, camera.aspect));
  }

  async function open() {
    if (phase === 'opening' || phase === 'open') return;
    if (phase === 'closing') { phase = 'opening'; t = k * OPEN_S; document.body.classList.add('mind-open'); return; }
    const id = ++loadId; phase = 'loading'; canvas.dataset.mind = phase;
    let data;
    try {
      const r = await fetch('/api/mind-map', { credentials: 'same-origin', cache: 'no-store' });
      data = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(data.error || `The mind map could not be read (HTTP ${r.status}).`);
      if (!(data.nodes || []).length) throw new Error('No notes were found in the connected vault.');
    } catch (e) { if (id === loadId) { phase = 'idle'; canvas.dataset.mind = phase; } throw e; }
    if (id !== loadId || phase !== 'loading') return;
    build(data);
    restDist = fitDist();
    homePose(cur);
    Object.assign(goal, { yaw: 0.4, pitch: 0.78, dist: restDist }); goal.target.set(0, 0, 0);
    phase = 'opening'; t = 0; k = 0; root.visible = true; layer.hidden = false;
    document.body.classList.add('mind-open');
  }

  /** The notes changed while the map is open (ORION tidied it): draw the new set in place. */
  async function refresh() {
    if (phase !== 'open') return;
    const r = await fetch('/api/mind-map', { credentials: 'same-origin', cache: 'no-store' });
    const data = await r.json().catch(() => ({}));
    if (!r.ok || !(data.nodes || []).length || phase !== 'open') return;
    build(data);
    restDist = fitDist(); goal.dist = restDist; goal.target.set(0, 0, 0); showCard();
  }

  function close() {
    if (phase === 'loading') { loadId++; phase = 'idle'; canvas.dataset.mind = phase; return; }
    if (phase !== 'open' && phase !== 'opening') return;
    // Return along the path from home to wherever the owner left the camera, with the yaw unwound.
    from.yaw = Math.atan2(Math.sin(cur.yaw), Math.cos(cur.yaw)); from.pitch = cur.pitch; from.dist = cur.dist;
    from.target.copy(cur.target); from.fov = cur.fov;
    if (phase === 'opening') { from.yaw = goal.yaw; from.pitch = goal.pitch; from.dist = goal.dist; from.target.set(0, 0, 0); from.fov = FOV_MAP; }
    phase = 'closing'; t = (1 - k) * CLOSE_S; hover = -1; tip.classList.remove('on'); reticle.classList.remove('on');
    document.body.classList.remove('mind-open');
  }

  function select(i) {
    sel = i; linkLimit = 24; showCard();
    if (i >= 0) { goal.target.copy(dst[i]).multiplyScalar(0.85); goal.dist = Math.min(goal.dist, restDist * 0.62); lastInput = performance.now(); }
  }
  function showCard() {
    const n = nodes[sel];
    cardLinks.replaceChildren();
    moreLinks.hidden = true; intro.hidden = !!n;
    if (!n) {
      cardTitle.textContent = graph?.vault || 'Mind map';
      cardFolder.textContent = graph?.demo ? 'Example only. Tell ORION the full path of your Obsidian vault to see your own notes.' : 'Read-only view of your vault.';
      cardText.textContent = nodes.length ? 'Each star is a thought. Follow its connections across projects and topics. Click a star to explore; dashed lines suggest a relationship.' : 'Only filing indexes are visible in this vault. Turn on Index links to see them.';
      openNote.hidden = true; return;
    }
    const around = groupSize[group[sel]] || 1;
    cardTitle.textContent = n.title; cardText.textContent = body(n);
    cardFolder.textContent = `${n.folder || 'Vault root'} · ${around > 1 ? `in a cluster of ${around} connected thoughts` : 'not connected yet'}`;
    openNote.hidden = !n.uri; if (n.uri) openNote.href = n.uri; else openNote.removeAttribute('href');
    for (const [j, ei] of neighbours[sel].slice(0, linkLimit)) {
      const b = el('button', null, cardLinks, nodes[j].title); b.type = 'button';
      const e = edges[ei];
      b.dataset.kind = e.kind;
      el('small', null, b, e.kind === 'suggested' ? `Suggested · ${e.reason || 'related'}` : e.kind === 'navigation' ? 'Index navigation' : 'Linked in your notes');
      b.onclick = () => select(j);
    }
    moreLinks.hidden = neighbours[sel].length <= linkLimit;
    moreLinks.textContent = `Show more connections (${Math.max(0, neighbours[sel].length - linkLimit)} remaining)`;
    if (!neighbours[sel].length) el('p', 'mm-folder', cardLinks, 'No connections yet.');
  }

  // ---- input (the core forwards nothing while the map is active; these listeners own the canvas) ----
  const pointers = new Map(); let down = null, moved = false, panning = false, pinch = 0;
  function pick(cx, cy) {
    const r = canvas.getBoundingClientRect(), x = cx - r.left, y = cy - r.top;
    let best = -1, bd = Infinity;
    for (let i = 0; i < nodes.length; i++) {
      if (!screen.on[i]) continue;
      const d = (screen.x[i] - x) ** 2 + (screen.y[i] - y) ** 2, lim = Math.max(11, screen.r[i] * 0.55) ** 2;
      if (d < lim && d < bd) { bd = d; best = i; }
    }
    return best;
  }
  function pan(dx, dy) {
    const s = 2 * cur.dist * Math.tan(cur.fov * Math.PI / 360) / Math.max(1, view().H);
    goal.target.addScaledVector(_v.setFromMatrixColumn(camera.matrixWorld, 0), -dx * s);
    goal.target.addScaledVector(_v.setFromMatrixColumn(camera.matrixWorld, 1), dy * s);
    goal.target.clampLength(0, gR * 1.6);
  }
  const zoom = f => { goal.dist = Math.min(Math.max(goal.dist * f, 0.55), 9); };
  canvas.addEventListener('pointerdown', e => {
    if (phase !== 'open') return;
    canvas.setPointerCapture(e.pointerId); pointers.set(e.pointerId, [e.clientX, e.clientY]);
    down = [e.clientX, e.clientY]; moved = pointers.size > 1; pinch = 0; lastInput = performance.now();
    panning = e.button === 1 || e.button === 2 || e.shiftKey;
    if (pointers.size === 2) { const [a, b] = [...pointers.values()]; pinch = Math.hypot(a[0] - b[0], a[1] - b[1]); }
  });
  canvas.addEventListener('pointermove', e => {
    if (phase !== 'open') return;
    if (!pointers.has(e.pointerId)) {
      hover = pick(e.clientX, e.clientY); canvas.style.cursor = hover >= 0 ? 'pointer' : 'grab'; return;
    }
    const old = pointers.get(e.pointerId); pointers.set(e.pointerId, [e.clientX, e.clientY]);
    const dx = e.clientX - old[0], dy = e.clientY - old[1]; lastInput = performance.now();
    if (Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 4) moved = true;
    if (pointers.size === 2) {
      const [a, b] = [...pointers.values()], len = Math.hypot(a[0] - b[0], a[1] - b[1]);
      if (pinch) zoom(pinch / Math.max(len, 1)); pinch = len; pan(dx / 2, dy / 2);
    } else if (panning) pan(dx, dy);
    else { goal.yaw -= dx * 0.0065; goal.pitch = Math.min(Math.max(goal.pitch + dy * 0.0055, -1.35), 1.35); }
    if (moved) { hover = -1; canvas.style.cursor = 'grabbing'; }
  });
  const release = e => {
    if (!pointers.has(e.pointerId)) return;
    pointers.delete(e.pointerId); pinch = 0;
    if (phase === 'open' && !moved && down && !panning && e.button === 0 && e.type === 'pointerup') {
      const i = pick(e.clientX, e.clientY);
      select(i === sel && i >= 0 ? sel : i);
      if (i < 0) { goal.target.set(0, 0, 0); goal.dist = Math.max(goal.dist, restDist * 0.8); }
    }
    canvas.style.cursor = phase === 'open' ? 'grab' : '';
  };
  canvas.addEventListener('pointerup', release); canvas.addEventListener('pointercancel', release);
  canvas.addEventListener('contextmenu', e => { if (phase !== 'idle') e.preventDefault(); });
  canvas.addEventListener('wheel', e => {
    if (phase !== 'open') return;
    e.preventDefault(); lastInput = performance.now(); zoom(Math.exp(e.deltaY * 0.0012));
  }, { passive: false });
  canvas.addEventListener('pointerleave', () => { hover = -1; });

  // ---- per frame ----
  function placeCamera(p, roll) {
    const cp = Math.cos(p.pitch);
    camera.position.set(Math.sin(p.yaw) * cp, Math.sin(p.pitch), Math.cos(p.yaw) * cp).multiplyScalar(p.dist).add(p.target);
    camera.up.set(Math.sin(roll), Math.cos(roll), 0);
    camera.lookAt(p.target);
    if (camera.fov !== p.fov) { camera.fov = p.fov; camera.updateProjectionMatrix(); }
    camera.updateMatrixWorld();
  }

  function update(dt, time, live) {
    canvas.dataset.mind = phase;
    if (phase === 'idle' || phase === 'loading') { flash = 0; return 0; }
    let e;
    if (phase === 'opening') {
      t += dt; k = clamp01(t / OPEN_S); e = inOut(k);
      const h = homePose(_pose);
      cur.yaw = lerp(h.yaw, goal.yaw, e); cur.pitch = lerp(h.pitch, goal.pitch, e); cur.dist = lerp(h.dist, goal.dist, e);
      cur.target.set(0, 0, 0); cur.fov = lerp(FOV_HOME, FOV_MAP, e) + (reduced ? 0 : 13 * Math.sin(Math.PI * e) ** 2);
      placeCamera(cur, reduced ? 0 : 0.11 * Math.sin(Math.PI * e));
      if (k >= 1) { phase = 'open'; lastInput = performance.now(); canvas.style.cursor = 'grab'; }
    } else if (phase === 'closing') {
      t += dt; k = 1 - clamp01(t / CLOSE_S); e = inOut(k);
      const h = homePose(_pose);
      cur.yaw = lerp(h.yaw, from.yaw, e); cur.pitch = lerp(h.pitch, from.pitch, e); cur.dist = lerp(h.dist, from.dist, e);
      cur.target.lerpVectors(h.target, from.target, e);
      cur.fov = lerp(FOV_HOME, from.fov, e) + (reduced ? 0 : 11 * Math.sin(Math.PI * e) ** 2);
      placeCamera(cur, reduced ? 0 : -0.09 * Math.sin(Math.PI * e));
      if (k <= 0) { finish(); return 0; }
    } else {
      k = 1; e = 1;
      if (sel < 0 && !pointers.size && performance.now() - lastInput > 6000 && !reduced) goal.yaw += dt * 0.045;
      const f = 1 - Math.pow(0.0025, dt);           // critically damped follow: smooth orbit and glide-to-focus
      cur.yaw += (goal.yaw - cur.yaw) * f; cur.pitch += (goal.pitch - cur.pitch) * f; cur.dist += (goal.dist - cur.dist) * f;
      cur.target.lerp(goal.target, f); cur.fov = FOV_MAP;
      placeCamera(cur, 0);
    }
    flash = reduced ? 0 : Math.sin(Math.PI * e) ** 3 * 0.4;
    const { H, pr } = view(), tan = Math.tan(camera.fov * Math.PI / 360);
    U.uTime.value = reduced ? 0 : time; U.uPx.value = H * pr / (2 * tan); U.uAudio.value = reduced ? 0 : live.audio;
    const pxCss = H / (2 * tan);

    // nodes: morph from the inner stars, spiral out, then breathe gently
    const morphing = phase !== 'open';
    if (morphing) sources();
    const P = nodeAttr.pos.array, A = nodeAttr.alpha.array, B = nodeAttr.boost.array, n = nodes.length;
    const lit = new Set(sel >= 0 ? [sel, ...neighbours[sel].map(x => x[0])] : []);
    const hoverLit = hover >= 0 ? new Set([hover, ...neighbours[hover].map(x => x[0])]) : null;
    const reveal = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      const ti = clamp01((k - delay[i]) / 0.6), ei = inOut(ti);
      reveal[i] = smooth(0.45, 1, ti);
      const d = dst[i], s = reduced ? 0 : Math.sin(time * 0.35 + i) * 0.006 * ei;
      _v.set(d.x + s, d.y + (reduced ? 0 : Math.cos(time * 0.29 + i * 1.7) * 0.006 * ei), d.z - s);
      if (ei < 1) {
        _v.lerpVectors(src[i], _v, ei);
        const swirl = Math.sin(Math.PI * ei) * (0.9 + hash(i) * 0.6), c = Math.cos(swirl), si = Math.sin(swirl);
        const x = _v.x * c - _v.z * si; _v.z = _v.x * si + _v.z * c; _v.x = x;
      }
      P[i * 3] = _v.x; P[i * 3 + 1] = _v.y; P[i * 3 + 2] = _v.z;
      let a = 0.25 + 0.75 * smooth(0, 0.35, ti), b = 1;
      if (sel >= 0) { a *= lit.has(i) ? 1 : 0.22; b = i === sel ? 1.6 : lit.has(i) ? 1.25 : 0.85; }
      if (found && !found.has(i)) { a *= 0.12; b *= 0.8; } else if (found) b *= 1.3;
      if (hoverLit?.has(i)) { a = Math.max(a, 0.85); b *= i === hover ? 1.6 : 1.1; }
      a *= (1 + live.audio * 0.4) * (lit.has(i) || hoverLit?.has(i) || found?.has(i) ? Math.max(dens, 0.8) : dens);
      A[i] += (a - A[i]) * Math.min(1, dt * 9); B[i] += (b - B[i]) * Math.min(1, dt * 9);
      if (morphing) { A[i] = a * smooth(0, 0.15, k); B[i] = b * (0.85 + 0.15 * ei); }
      // screen position for picking and labels
      _w.set(P[i * 3], P[i * 3 + 1], P[i * 3 + 2]).applyMatrix4(camera.matrixWorldInverse);
      const z = -_w.z; _w.applyMatrix4(camera.projectionMatrix);
      screen.on[i] = z > 0.05 && Math.abs(_w.x) < 1.05 && Math.abs(_w.y) < 1.05 ? 1 : 0;
      screen.x[i] = (_w.x * 0.5 + 0.5) * view().W; screen.y[i] = (-_w.y * 0.5 + 0.5) * H;
      screen.r[i] = nodeAttr.size[i] * B[i] * pxCss / Math.max(z, 0.05);
    }
    nodeAttr.pos.needsUpdate = nodeAttr.alpha.needsUpdate = nodeAttr.boost.needsUpdate = true;

    // links: core colour (follows ORION's state), orange for the focused note, violet for suggestions
    const EP = edgeAttr.pos.array, EC = edgeAttr.col.array;
    let pulseCount = 0; const PP = pulses.geometry.attributes.position;
    edges.forEach((ed, i) => {
      const on = sel >= 0 && (ed.a === sel || ed.b === sel), hv = hover >= 0 && (ed.a === hover || ed.b === hover);
      const isSuggestion = ed.kind === 'suggested', isIndex = ed.kind === 'navigation';
      let g = (isIndex ? 0.08 : isSuggestion ? 0.17 : 0.28) * (ed.bridge ? 0.16 : 1);   // inside a cluster reads first
      if (sel >= 0) g = on ? (isSuggestion ? 0.68 : 0.95) : g * 0.07;
      if (hv) g = Math.max(g, isSuggestion ? 0.55 : 0.72);
      if (found && !found.has(ed.a) && !found.has(ed.b)) g *= 0.15;
      edgeAttr.glow[i] += (g - edgeAttr.glow[i]) * Math.min(1, dt * 8);
      const w = (morphing ? g : edgeAttr.glow[i]) * Math.min(reveal[ed.a], reveal[ed.b]) * (1 + live.audio * 0.5) * (on || hv ? 1 : edgeDens);
      _c.copy(isSuggestion ? VIOLET : on ? ORANGE : live.color).multiplyScalar(w);
      if (on || hv) _c.lerp(WHITE, 0.15 * w);
      const a = P.subarray(ed.a * 3, ed.a * 3 + 3), b = P.subarray(ed.b * 3, ed.b * 3 + 3);
      for (let j = 0; j < EDGE_STEPS * 2; j++) {
        const v = i * EDGE_STEPS * 2 + j, u = edgeAttr.along[v], bow = 2 * u * (1 - u);
        for (let axis = 0; axis < 3; axis++) EP[v * 3 + axis] = lerp(a[axis], b[axis], u) + bow * ed.bend[axis];
        _c.toArray(EC, v * 3);
      }
      if (on && ed.kind === 'link' && !morphing && !reduced && pulseCount < 64) {
        const u = (time * 0.22 + hash(i)) % 1;
        const p = curvePoint(a, b, ed.bend, ed.a === sel ? u : 1 - u);
        PP.setXYZ(pulseCount++, ...p);
      }
    });
    edgeAttr.pos.needsUpdate = edgeAttr.col.needsUpdate = true;
    PP.needsUpdate = true; pulses.geometry.setDrawRange(0, pulseCount); pulses.visible = pulseCount > 0;
    dust.material.opacity = 0.25 * smooth(0.25, 0.9, k) + flash * 0.15;
    dust.rotation.y = reduced ? 0 : time * 0.003;
    guides.children.forEach((o, i) => {
      o.material.opacity = (i === 2 ? 0.12 : i === 3 ? 0.3 : 0.18) * smooth(0.55, 1, k) * (sel >= 0 ? 0.3 : 1);
      o.rotation.z = i * 0.7 + (reduced ? 0 : time * (i % 2 ? -0.012 : 0.009));
    });

    overlay(time);
    canvas.dataset.mindK = k.toFixed(3);
    return k;
  }
  const _pose = { yaw: 0, pitch: 0, dist: 5.6, target: new THREE.Vector3(), fov: FOV_HOME };

  function overlay() {
    const show = smooth(0.72, 1, k);
    layer.style.opacity = show.toFixed(3);
    layer.classList.toggle('live', phase === 'open');
    // labels: hovered, focused and its neighbours; with a small graph every note; otherwise the biggest hubs
    const want = [], occupied = [];
    const cr = card.getBoundingClientRect(), sr = canvas.getBoundingClientRect();
    occupied.push([cr.left - sr.left - 8, cr.top - sr.top - 8, cr.right - sr.left + 8, cr.bottom - sr.top + 8]);
    const push = (i, cls) => {
      if (i < 0 || !screen.on[i] || want.length >= MAX_LABELS || want.some(w => w[0] === i)) return;
      const x = screen.x[i] + Math.max(6, screen.r[i] * 0.3) + 4, y = screen.y[i] - 8;
      const width = Math.min(240, nodes[i].title.length * 7 + 8), box = [x, y, x + width, y + 18];
      if (x < 6 || x + width > view().W - 6 || y < 8 || y > view().H - 100) return;
      if (occupied.some(b => box[0] < b[2] && box[2] > b[0] && box[1] < b[3] && box[3] > b[1])) return;
      occupied.push(box); want.push([i, cls]);
    };
    push(hover, 'hot'); push(sel, 'sel');
    if (sel >= 0) for (const [j] of neighbours[sel]) push(j, 'near');
    if (found) for (const i of found) push(i, 'hot');
    const quiet = sel >= 0 || found ? 0 : nodes.length <= 30 ? nodes.length : 10;
    for (let i = 0; i < nodes.length && want.length < quiet; i++) push(i, 'dim');
    labels.forEach((lab, s) => {
      const w = want[s];
      if (!w || show < 0.02) { if (!lab.hidden) lab.hidden = true; return; }
      const [i, cls] = w;
      lab.hidden = false; lab.className = `mm-label ${cls}`;
      if (lab.textContent !== nodes[i].title) lab.textContent = nodes[i].title;
      lab.dataset.id = nodes[i].id; lab.dataset.x = screen.x[i].toFixed(1); lab.dataset.y = screen.y[i].toFixed(1);
      lab.style.transform = `translate(${(screen.x[i] + Math.max(6, screen.r[i] * 0.3) + 4).toFixed(1)}px,${(screen.y[i] - 8).toFixed(1)}px)`;
    });
    const focus = hover >= 0 ? hover : -1;
    if (focus >= 0 && phase === 'open' && screen.on[focus]) {
      const r = Math.max(14, screen.r[focus] * 0.45);
      reticle.style.transform = `translate(${(screen.x[focus] - r).toFixed(1)}px,${(screen.y[focus] - r).toFixed(1)}px)`;
      reticle.style.width = reticle.style.height = `${(2 * r).toFixed(1)}px`; reticle.classList.add('on');
      const n = nodes[focus];
      if (tipTitle.textContent !== n.title || tip.dataset.id !== n.id) {
        tip.dataset.id = n.id; tipTitle.textContent = n.title;
        tipMeta.textContent = `${n.folder || 'Vault root'} · ${neighbours[focus].length} connection${neighbours[focus].length === 1 ? '' : 's'}`;
        tipText.textContent = body(n).slice(0, 220);
      }
      const W = view().W, x = Math.min(screen.x[focus] + r + 14, W - tip.offsetWidth - 8);
      tip.style.transform = `translate(${Math.max(8, x).toFixed(1)}px,${Math.max(8, screen.y[focus] - 18).toFixed(1)}px)`;
      tip.classList.add('on');
    } else { tip.classList.remove('on'); reticle.classList.remove('on'); }
  }

  function finish() {
    phase = 'idle'; k = 0; root.visible = false; layer.hidden = true; sel = -1; hover = -1;
    canvas.style.cursor = ''; canvas.dataset.mind = phase; canvas.dataset.mindK = '0.000';
    placeCamera(homePose(_pose), 0); camera.up.set(0, 1, 0);
    camera.position.set(0, 0, view().homeZ); camera.rotation.set(0, 0, 0);
    camera.fov = FOV_HOME; camera.updateProjectionMatrix();
  }

  return {
    update, open, close, refresh,
    get active() { return phase !== 'idle'; },
    get isOpen() { return phase === 'open' || phase === 'opening' || phase === 'loading'; },
    get flash() { return flash; },
  };
}
