// Geometry and graph selection for the memory constellation; deliberately independent of WebGL.
export const MAX_NODES = 750, MAX_EDGES = 2400;
const BRIDGE = 0.15, ANCHOR = 0.04;

const order = (a, b) => a < b ? -1 : a > b ? 1 : 0;
const weight = e => e.kind === 'navigation' ? 0.06 : e.kind === 'suggested' ? 0.45 + 0.35 * (e.score || 0) : 1;
const hash = (id, salt = 0) => {
  let h = (2166136261 ^ salt) >>> 0;
  for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619) >>> 0;
  h ^= h >>> 16; h = Math.imul(h, 0x7feb352d); h ^= h >>> 15;
  return (h >>> 0) / 4294967296;
};

/** Keep authored connections before suggestions, with administrative index links available on demand. */
export function prepare(data, { navigation = false, suggestions = true } = {}) {
  const all = new Map();
  for (const n of data.nodes || []) if (typeof n.id === 'string' && !all.has(n.id)) all.set(n.id, n);
  const unique = new Map(), priority = { link: 0, suggested: 1, navigation: 2 };
  const links = [...(data.edges || []).map(e => ({ ...e, kind: e.kind === 'navigation' ? 'navigation' : 'link' })),
    ...(data.suggested_edges || []).map(e => ({ ...e, kind: 'suggested' }))];
  for (const e of links) {
    if (!all.has(e.source) || !all.has(e.target) || e.source === e.target) continue;
    const [a, b] = [e.source, e.target].sort(order), key = JSON.stringify([a, b]);
    const old = unique.get(key);
    if (!old || priority[e.kind] < priority[old.kind] ||
        (e.kind === old.kind && (e.score || 0) > (old.score || 0))) unique.set(key, { ...e, source: a, target: b });
  }
  const visible = new Map([...all].filter(([, n]) => navigation || !n.navigation));
  const eligible = [...unique.values()].filter(e => (navigation || e.kind !== 'navigation') &&
    (suggestions || e.kind !== 'suggested') && visible.has(e.source) && visible.has(e.target));
  const degree = new Map();
  for (const e of eligible) for (const id of [e.source, e.target]) degree.set(id, (degree.get(id) || 0) + weight(e));
  const nodes = [...visible.values()].sort((a, b) => (degree.get(b.id) || 0) - (degree.get(a.id) || 0) ||
    order(a.id, b.id)).slice(0, MAX_NODES).map(n => ({ ...n, degree: degree.get(n.id) || 0 }));
  const index = new Map(nodes.map((n, i) => [n.id, i]));
  const edges = eligible.sort((a, b) => priority[a.kind] - priority[b.kind] || (b.score || 0) - (a.score || 0) ||
    order(a.source, b.source) || order(a.target, b.target)).filter(e => index.has(e.source) && index.has(e.target))
    .slice(0, MAX_EDGES).map(e => ({ a: index.get(e.source), b: index.get(e.target), kind: e.kind,
      reason: e.reason || '', score: Number.isFinite(e.score) ? e.score : 0 }));
  return { nodes, edges, dropped: visible.size - nodes.length,
    hiddenNavigation: navigation ? 0 : [...unique.values()].filter(e => e.kind === 'navigation').length,
    hiddenNavigationNodes: all.size - visible.size,
    hiddenSuggestions: suggestions ? 0 : [...unique.values()].filter(e => e.kind === 'suggested').length };
}

/** Small weighted communities anchor the layout; folders have no influence on relationships or placement. */
function communities(nodes, edges) {
  const n = nodes.length, adjacent = Array.from({ length: n }, () => []), degree = new Float64Array(n);
  for (const e of edges) if (e.kind !== 'navigation') { degree[e.a]++; degree[e.b]++; }
  const strength = new Float64Array(n);
  for (const e of edges) {
    if (e.kind === 'navigation') continue;
    // A project index or other high-degree hub must not pull every thought into a single central ball.
    const w = weight(e) / Math.sqrt(Math.max(1, degree[e.a], degree[e.b]));
    adjacent[e.a].push([e.b, w]); adjacent[e.b].push([e.a, w]); strength[e.a] += w; strength[e.b] += w;
  }
  const labels = Array.from({ length: n }, (_, i) => i), totals = Float64Array.from(strength);
  const total = strength.reduce((a, b) => a + b, 0) || 1;
  const visit = nodes.map((_, i) => i).sort((a, b) => order(nodes[a].id, nodes[b].id));
  for (let pass = 0; pass < 16; pass++) {
    let moved = false;
    for (const i of visit) {
      const own = labels[i], sums = new Map([[own, 0]]);
      totals[own] -= strength[i];
      for (const [j, w] of adjacent[i]) sums.set(labels[j], (sums.get(labels[j]) || 0) + w);
      const score = label => sums.get(label) - 1.1 * strength[i] * totals[label] / total;
      let best = own, bestScore = score(own);
      for (const label of [...sums.keys()].sort((a, b) => a - b)) {
        const value = score(label);
        if (value > bestScore + 1e-9) { best = label; bestScore = value; }
      }
      totals[best] += strength[i]; labels[i] = best;
      if (best !== own) moved = true;
    }
    if (!moved) break;
  }
  // One pass leaves many pairs and triples; fold each small group into the cluster it is tied to most strongly.
  const size = new Map(), small = Math.max(4, Math.ceil(n / 40));
  for (const label of labels) size.set(label, (size.get(label) || 0) + 1);
  for (let round = 0; round < 6; round++) {
    let merged = false;
    for (const label of [...size.keys()].sort((x, y) => size.get(x) - size.get(y) || x - y)) {
      if (!size.has(label) || size.get(label) >= small) continue;
      const ties = new Map();
      for (const i of visit) if (labels[i] === label) {
        for (const [j, w] of adjacent[i]) if (labels[j] !== label) ties.set(labels[j], (ties.get(labels[j]) || 0) + w);
      }
      let best = -1, bestTie = 0;
      for (const [other, w] of [...ties].sort((x, y) => x[0] - y[0])) if (w > bestTie + 1e-9) { best = other; bestTie = w; }
      if (best < 0) continue;
      for (const i of visit) if (labels[i] === label) labels[i] = best;
      size.set(best, size.get(best) + size.get(label)); size.delete(label); merged = true;
    }
    if (!merged) break;
  }
  const groups = new Map();
  for (const i of visit) { if (!groups.has(labels[i])) groups.set(labels[i], []); groups.get(labels[i]).push(i); }
  return [...groups.values()].sort((a, b) => b.length - a.length || order(nodes[a[0]].id, nodes[b[0]].id));
}

/** Cluster number of every note (0 is the largest); notes with no connection each get their own. */
export function clusters(nodes, edges) {
  const out = new Array(nodes.length).fill(0);
  communities(nodes, edges).forEach((group, g) => { for (const i of group) out[i] = g; });
  return out;
}

/** Precomputed, deterministic force layout: connected thoughts gather even when they belong to different projects. */
export function layout(nodes, edges, radius = 1.15) {
  const n = nodes.length;
  if (!n) return [];
  if (n === 1) return [[0, 0, 0]];
  const groups = communities(nodes, edges), span = Math.max(18, Math.cbrt(n) * 7);
  const P = new Float64Array(n * 3), V = new Float64Array(n * 3), H = new Float64Array(n * 3);
  groups.forEach((group, g) => {
    const angle = g * 2.39996323, r = groups.length > 1 ? span * 0.8 * Math.sqrt((g + 0.5) / groups.length) : 0;
    const anchor = [Math.cos(angle) * r, Math.sin(g * 1.9) * r * 0.16, Math.sin(angle) * r];
    const spread = 2 + Math.cbrt(group.length) * 2;
    for (const i of group) for (let k = 0; k < 3; k++) {
      H[i * 3 + k] = anchor[k]; P[i * 3 + k] = anchor[k] + (hash(nodes[i].id, k * 313 + 17) - 0.5) * spread;
    }
  });
  const degree = new Float64Array(n), member = new Int32Array(n);
  groups.forEach((group, g) => { for (const i of group) member[i] = g; });
  for (const e of edges) { degree[e.a] += weight(e); degree[e.b] += weight(e); }
  // A link that bridges two clusters pulls gently, so each cluster stays a readable constellation of its own.
  const springs = edges.map(e => ({ ...e,
    force: (e.kind === 'navigation' ? 0.001 : 0.065) * weight(e) * (member[e.a] === member[e.b] ? 1 : BRIDGE) /
      Math.sqrt(1 + Math.max(degree[e.a], degree[e.b]) * 0.12) }));
  const samples = Math.min(n - 1, 64);
  for (let step = 0; step < 220; step++) {
    const heat = 1 - step / 220 * 0.85;
    for (let i = 0; i < n; i++) {
      for (let k = 0; k < 3; k++) V[i * 3 + k] += (H[i * 3 + k] - P[i * 3 + k]) * ANCHOR;
      for (let s = 0; s < samples; s++) {
        const j = n <= 65 ? (s >= i ? s + 1 : s) : (i + 1 + (s * 131 + step * 17) % (n - 1)) % n;
        const dx = P[i * 3] - P[j * 3], dy = P[i * 3 + 1] - P[j * 3 + 1], dz = P[i * 3 + 2] - P[j * 3 + 2];
        const d = Math.max(dx * dx + dy * dy + dz * dz, 1), f = 0.9 / d * (n - 1) / samples;
        V[i * 3] += dx * f; V[i * 3 + 1] += dy * f; V[i * 3 + 2] += dz * f;
      }
    }
    for (const e of springs) {
      const a = e.a * 3, b = e.b * 3, dx = P[b] - P[a], dy = P[b + 1] - P[a + 1], dz = P[b + 2] - P[a + 2];
      const len = Math.max(Math.hypot(dx, dy, dz), 0.01), f = (len - 5) * e.force / len;
      V[a] += dx * f; V[a + 1] += dy * f; V[a + 2] += dz * f;
      V[b] -= dx * f; V[b + 1] -= dy * f; V[b + 2] -= dz * f;
    }
    for (let i = 0; i < P.length; i++) { V[i] = Math.max(-1.5, Math.min(1.5, V[i] * 0.72)) * heat; P[i] += V[i]; }
  }
  const center = [0, 0, 0];
  for (let i = 0; i < n; i++) for (let k = 0; k < 3; k++) center[k] += P[i * 3 + k] / n;
  const positions = nodes.map((_, i) => [P[i * 3] - center[0], P[i * 3 + 1] - center[1], P[i * 3 + 2] - center[2]]);
  const radii = positions.map(p => Math.hypot(...p)).sort((a, b) => a - b);
  const scale = radius / Math.max(radii[Math.floor((n - 1) * 0.95)], 0.001) * (n < 4 ? 0.6 : 1);
  return positions.map(p => {
    const size = Math.hypot(...p) * scale, gain = scale * Math.min(1, radius * 1.18 / Math.max(size, 0.001));
    return p.map(v => v * gain);
  });
}

/** Quadratic arc: bend is the offset of the control point from the midpoint, not a displaced endpoint. */
export function curvePoint(a, b, bend, t) {
  return a.map((v, k) => v + (b[k] - v) * t + 2 * t * (1 - t) * bend[k]);
}
