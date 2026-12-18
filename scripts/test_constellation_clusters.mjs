// Clusters of connected thoughts: what the mind map colours and gathers. Run: node scripts/test_constellation_clusters.mjs
import assert from 'node:assert/strict';
import { prepare, layout, clusters } from '../ui/js/constellation.js';

const node = (id, folder = 'Notes') => ({ id, title: id, folder });
const link = (source, target) => ({ source, target });
const ring = (prefix, size, folder) => {
  const nodes = Array.from({ length: size }, (_, i) => node(`${prefix}-${i}`, folder(i))), edges = [];
  for (let i = 0; i < size; i++) for (const step of [1, 2, 3, 4]) edges.push(link(nodes[i].id, nodes[(i + step) % size].id));
  return { nodes, edges };
};
// Two tightly linked topics, each spread over two folders, joined by one bridge; plus two loose notes.
const a = ring('astro', 8, i => i % 2 ? 'Projects' : 'Insights'), b = ring('garden', 8, i => i % 2 ? 'Plans' : 'Projects');
const graph = prepare({ nodes: [...a.nodes, ...b.nodes, node('loose-1'), node('loose-2')],
  edges: [...a.edges, ...b.edges, link('astro-0', 'garden-0')] });
const of = clusters(graph.nodes, graph.edges), by = id => of[graph.nodes.findIndex(n => n.id === id)];

assert.equal(of.length, graph.nodes.length);
assert.equal(new Set(a.nodes.map(n => by(n.id))).size, 1, 'a linked topic is one cluster, whatever its folders');
assert.equal(new Set(b.nodes.map(n => by(n.id))).size, 1);
assert.notEqual(by('astro-0'), by('garden-0'), 'one bridge does not merge two topics');
assert.notEqual(by('loose-1'), by('loose-2'), 'unconnected thoughts are not grouped together');
assert(![by('astro-0'), by('garden-0')].includes(by('loose-1')), 'an unconnected thought joins no cluster');
assert.deepEqual(of, clusters(graph.nodes, graph.edges), 'clusters are deterministic');
assert.deepEqual(of, clusters(graph.nodes.map(n => ({ ...n, folder: 'Same' })), graph.edges), 'folders have no say');

// A pair hanging off a topic folds into it instead of becoming a two-star cluster of its own.
const tail = prepare({ nodes: [...a.nodes, node('tail-1'), node('tail-2')],
  edges: [...a.edges, link('astro-3', 'tail-1'), link('tail-1', 'tail-2')] });
assert.equal(new Set(clusters(tail.nodes, tail.edges)).size, 1, 'small groups fold into the cluster they hang from');

// In the layout, members of a cluster sit closer to each other than to the other cluster.
const pos = layout(graph.nodes, graph.edges), at = id => pos[graph.nodes.findIndex(n => n.id === id)];
const mean = pairs => pairs.reduce((s, [p, q]) => s + Math.hypot(p[0] - q[0], p[1] - q[1], p[2] - q[2]), 0) / pairs.length;
const inside = [], across = [];
for (const x of a.nodes) {
  for (const y of a.nodes) if (x.id < y.id) inside.push([at(x.id), at(y.id)]);
  for (const y of b.nodes) across.push([at(x.id), at(y.id)]);
}
assert(mean(inside) < mean(across) * 0.6, `clusters must read apart: ${mean(inside).toFixed(2)} vs ${mean(across).toFixed(2)}`);
console.log(`PASS: clusters follow links not folders, a bridge keeps topics apart, loose notes stay alone, small groups ` +
  `fold in, deterministic; inside ${mean(inside).toFixed(2)} vs across ${mean(across).toFixed(2)}.`);
