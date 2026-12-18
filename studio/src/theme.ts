// ORION's HUD look (ui/css/orion.css): near-black blue, cyan light, an orange and a red accent, its own fonts.
import { staticFile } from 'remotion';

export const C = {
  bg: '#02060b', bg2: '#061726', cy: '#2fe1ff', cy2: '#9af4ff', or: '#ff8a1f', gr: '#3dffa0', rd: '#ff3b4e',
  tx: '#e3f6ff', dim: '#6f97ab', faint: '#2a4a5e', line: 'rgba(47,225,255,.28)', panel: 'rgba(6,22,38,.72)',
};
export const F = { disp: 'Orbitron, sans-serif', ui: 'Rajdhani, "Segoe UI", sans-serif', mono: '"Share Tech Mono", Consolas, monospace' };

export const fontFaces = `
@font-face{font-family:Orbitron;src:url(${staticFile('fonts/orbitron-latin-700-normal.woff2')}) format("woff2");font-weight:700}
@font-face{font-family:Orbitron;src:url(${staticFile('fonts/orbitron-latin-900-normal.woff2')}) format("woff2");font-weight:900}
@font-face{font-family:Orbitron;src:url(${staticFile('fonts/orbitron-latin-500-normal.woff2')}) format("woff2");font-weight:500}
@font-face{font-family:Rajdhani;src:url(${staticFile('fonts/rajdhani-latin-500-normal.woff2')}) format("woff2");font-weight:500}
@font-face{font-family:Rajdhani;src:url(${staticFile('fonts/rajdhani-latin-600-normal.woff2')}) format("woff2");font-weight:600}
@font-face{font-family:Rajdhani;src:url(${staticFile('fonts/rajdhani-latin-700-normal.woff2')}) format("woff2");font-weight:700}
@font-face{font-family:"Share Tech Mono";src:url(${staticFile('fonts/share-tech-mono-latin-400-normal.woff2')}) format("woff2")}
`;

/** A font size that fits `text` in a box of about `width` pixels and `lines` lines. */
export function fit(text: string, width: number, lines: number, max: number, min = 30, em = 0.52): number {
  // a line holds width / (0.52 * size) characters (Rajdhani's average advance is about half an em, Orbitron's more)
  const chars = Math.max(1, text.length) + 2;
  const size = (lines * width) / (em * chars);           // em: 0.52 for Rajdhani, DISP for Orbitron
  return Math.round(Math.max(min, Math.min(max, size)));
}

/** Deterministic noise (the same frame always renders the same). */
export function rnd(i: number): number {
  const x = Math.sin(i * 127.1 + 311.7) * 43758.5453;
  return x - Math.floor(x);
}

/** Orbitron's average advance (it is wide). */
export const DISP = 0.74;
