// Behavioral checks for topology, administrative links and geometry; no browser or external dependencies.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { performance } from 'node:perf_hooks';
const source = fs.readFileSync(new URL('../ui/js/constellation.js', import.meta.url), 'utf8');
const { prepare, layout, curvePoint } = await import(`data:text/javascript;base64,${Buffer.from(source).toString('base64')}`);
const distance = (a, b) => Math.hypot(...a.map((v, i) => v - b[i]));
const node = (id, folder = 'Projects') => ({ id, title: id, folder });

const data = { nodes: [node('A'), node('B', 'Ideas'), node('C'), { ...node('Index'), navigation: true }],
  edges: [{ source: 'Index', target: 'A', kind: 'navigation' }, { source: 'A', target: 'B' },
    { source: 'B', target: 'A' }, { source: 'A', target: 'A' }, { source: 'A', target: 'missing' }],
  suggested_edges: [{ source: 'A', target: 'B', score: 0.9 },
    { source: 'B', target: 'C', score: 0.7, reason: 'Shared tags: astronomy' }] };
const standard = prepare(data);
assert.equal(standard.nodes.length, 3);
assert.equal(standard.edges.length, 2);
assert.equal(standard.edges[0].kind, 'link', 'an authored edge wins over its reciprocal and suggested duplicates');
assert.equal(standard.edges[1].reason, 'Shared tags: astronomy');
assert.equal(standard.hiddenNavigation, 1);
assert.equal(standard.hiddenNavigationNodes, 1);
assert.equal(standard.dropped, 0, 'hidden administrative nodes are not truncated notes');
assert.equal(prepare(data, { navigation: true }).nodes.length, 4);
assert.equal(prepare(data, { navigation: true }).edges.at(-1).kind, 'navigation');
assert.equal(prepare(data, { suggestions: false }).edges.length, 1);
assert.equal(prepare(data, { suggestions: false }).nodes.length, 3, 'turning off suggestions keeps isolated thoughts');
assert.deepEqual(standard, prepare({ ...data, nodes: [...data.nodes].reverse(), edges: [...data.edges].reverse() }));
assert.equal(prepare({ nodes: [node('A'), node('A')] }).nodes.length, 1);

const thoughts = { nodes: ['a', 'b', 'c', 'd', 'e', 'f'].map((id, i) => node(id, i % 2 ? 'Ideas' : 'Projects')),
  edges: [{ source: 'a', target: 'b' }, { source: 'c', target: 'd' }, { source: 'e', target: 'f' }] };
const graph = prepare(thoughts), positions = layout(graph.nodes, graph.edges);
const at = id => positions[graph.nodes.findIndex(n => n.id === id)];
assert(distance(at('a'), at('b')) < distance(at('a'), at('c')) * 0.55,
  'related thoughts across folders must be closer than unrelated notes sharing a folder');
assert.deepEqual(positions, layout(graph.nodes.map(n => ({ ...n, folder: 'Everything' })), graph.edges),
  'changing folders must not change a thought relationship layout');
assert.deepEqual(positions, layout(graph.nodes, graph.edges), 'layout must be deterministic');
assert.deepEqual(layout([], []), []);
assert.deepEqual(layout([node('alone')], []), [[0, 0, 0]]);
assert(layout([node('a'), node('b')], []).flat().every(Number.isFinite));

const many = { nodes: Array.from({ length: 800 }, (_, i) => node(`note-${i.toString().padStart(3, '0')}`)), edges: [] };
for (let i = 0; i < 800; i++) for (let j = 1; j <= 7; j++) {
  many.edges.push({ source: many.nodes[i].id, target: many.nodes[(i + j) % 800].id });
}
const dense = prepare(many);
assert.equal(dense.nodes.length, 750); assert.equal(dense.edges.length, 2400); assert.equal(dense.dropped, 50);
const started = performance.now(), large = layout(dense.nodes, dense.edges, 1.7), elapsed = performance.now() - started;
assert.equal(large.length, 750);
assert(large.flat().every(Number.isFinite));
assert(large.every(p => Math.hypot(...p) <= 1.7 * 1.18 + 1e-9), 'outliers stay within the camera fitting bound');
assert(elapsed < 8000, `750-note layout took ${elapsed.toFixed(0)} ms`);

const a = [-1, 0, 2], b = [3, 4, 1], bend = [0, 0, 0.8];
assert.deepEqual(curvePoint(a, b, bend, 0), a); assert.deepEqual(curvePoint(a, b, bend, 1), b);
assert.deepEqual(curvePoint(a, b, bend, 0.5), [1, 2, 1.9]);
assert.deepEqual(curvePoint(a, b, [0, 0, 0], 0.25), [0, 1, 1.75]);
console.log(`PASS: navigation/suggestion filters, authored precedence, stable deduplication and caps, connected-thought ` +
  `placement independent of folders, deterministic bounded geometry, curve endpoints; 750 notes in ${elapsed.toFixed(0)} ms.`);
