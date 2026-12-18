import React from 'react';
import { Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { C, DISP, F, fit } from './theme';
import type { Element, Side } from './types';

// Every element lives in the left part of the frame (ORION stands on the right and gestures toward it).
const BOX = { left: 110, top: 150, width: 960, height: 740 };   // ORION's hands reach to about x 1100

/** In with a spring, out with a short fade before the panel ends. */
function useEntry(dur: number, delay = 0) {
  const f = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = spring({ frame: f - delay, fps, config: { damping: 18, stiffness: 140, mass: 0.7 } });
  const out = interpolate(f, [dur - 8, dur], [1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  return { s, out, f };
}

const Frame: React.FC<{ children: React.ReactNode; dur: number; plain?: boolean }> = ({ children, dur, plain }) => {
  const { s, out } = useEntry(dur);
  return (
    <div style={{ position: 'absolute', ...BOX, display: 'flex', flexDirection: 'column', justifyContent: 'center',
                  opacity: s * out, transform: `translateX(${(1 - s) * -60}px)` }}>
      {!plain && <div style={{ position: 'absolute', left: -28, top: '18%', bottom: '18%', width: 4, background: C.cy,
                               boxShadow: `0 0 18px ${C.cy}`, transform: `scaleY(${s})` }} />}
      {children}
    </div>
  );
};

const Label: React.FC<{ children: React.ReactNode; color?: string }> = ({ children, color = C.cy }) => (
  <div style={{ fontFamily: F.mono, fontSize: 26, letterSpacing: 5, color, marginBottom: 22, textTransform: 'uppercase' }}>{children}</div>
);

function Intro({ el, dur }: { el: { text: string; sub?: string }; dur: number }) {
  const { s, out, f } = useEntry(dur, 4);
  const wipe = interpolate(f, [0, 22], [0, 100], { extrapolateRight: 'clamp' });
  return (
    <div style={{ position: 'absolute', ...BOX, display: 'flex', flexDirection: 'column', justifyContent: 'center', opacity: out }}>
      {el.sub && <Label>{el.sub}</Label>}
      <div style={{ fontFamily: F.disp, fontWeight: 900, fontSize: fit(el.text, 1040, 3, 112, 44, DISP), lineHeight: 1.05, color: C.tx,
                    textTransform: 'uppercase', clipPath: `inset(0 ${100 - wipe}% 0 0)`, textShadow: `0 0 30px rgba(47,225,255,.35)` }}>{el.text}</div>
      <div style={{ height: 6, width: `${s * 46}%`, background: `linear-gradient(90deg, ${C.or}, ${C.rd})`, marginTop: 30 }} />
    </div>
  );
}

function Title({ el, dur }: { el: { text: string; sub?: string; number?: number }; dur: number }) {
  const { s, out } = useEntry(dur);
  return (
    <Frame dur={dur} plain>
      <div style={{ opacity: out }}>
        <Label color={C.or}>{el.number ? `Chapter ${String(el.number).padStart(2, '0')}` : 'Next'}</Label>
        <div style={{ fontFamily: F.disp, fontWeight: 700, fontSize: fit(el.text, 1040, 2, 92, 44, DISP), lineHeight: 1.1, color: C.tx,
                      transform: `translateY(${(1 - s) * 30}px)` }}>{el.text}</div>
        {el.sub && <div style={{ fontFamily: F.ui, fontWeight: 500, fontSize: 40, color: C.dim, marginTop: 24 }}>{el.sub}</div>}
      </div>
    </Frame>
  );
}

function Statement({ text, dur }: { text: string; dur: number }) {
  const { f } = useEntry(dur);
  const words = text.split(/\s+/);
  const size = fit(text, 1040, 4, 84, 44);
  return (
    <Frame dur={dur}>
      <div style={{ fontFamily: F.ui, fontWeight: 700, fontSize: size, lineHeight: 1.12, color: C.tx }}>
        {words.map((w, k) => {
          const o = interpolate(f - 4 - k * 1.6, [0, 6], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
          const hot = /\d|%|\$|€|£/.test(w);
          return <span key={k} style={{ opacity: o, color: hot ? C.cy : C.tx, marginRight: size * 0.26, display: 'inline-block',
                                        transform: `translateY(${(1 - o) * 14}px)` }}>{w}</span>;
        })}
      </div>
    </Frame>
  );
}

function Bullets({ el, dur, reveal }: { el: { title?: string; items: string[] }; dur: number; reveal: number[] }) {
  const f = useCurrentFrame();
  const { fps } = useVideoConfig();
  const longest = Math.max(...el.items.map(i => i.length), 10);
  const size = Math.min(54, fit('x'.repeat(longest), 900, 1, 54, 32), Math.floor(560 / (el.items.length * 1.6)));
  return (
    <Frame dur={dur}>
      {el.title && <Label>{el.title}</Label>}
      {el.items.map((it, k) => {
        const at = reveal[k] ?? 6 + k * 12;
        const s = spring({ frame: f - at, fps, config: { damping: 16, stiffness: 160 } });
        const current = f >= at && (reveal[k + 1] === undefined || f < reveal[k + 1]);
        return (
          <div key={k} style={{ display: 'flex', alignItems: 'center', gap: 26, marginBottom: size * 0.55, opacity: s,
                                transform: `translateX(${(1 - s) * -40}px)` }}>
            <div style={{ width: size * 0.62, height: size * 0.62, flex: 'none', border: `3px solid ${current ? C.cy : C.faint}`,
                          background: current ? 'rgba(47,225,255,.18)' : 'transparent', fontFamily: F.mono, fontSize: size * 0.36,
                          color: C.cy, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>{k + 1}</div>
            <div style={{ fontFamily: F.ui, fontWeight: 700, fontSize: size, lineHeight: 1.1, color: current ? C.tx : 'rgba(227,246,255,.7)' }}>{it}</div>
          </div>
        );
      })}
    </Frame>
  );
}

/** "$1,240" counts up from 0 in the same format; anything else simply appears. */
function counted(value: string, t: number): string {
  const m = value.match(/^([^\d-]*)(-?[\d,]*\.?\d+)(.*)$/);
  if (!m) return value;
  const n = parseFloat(m[2].replace(/,/g, ''));
  const dec = (m[2].split('.')[1] || '').length;
  const cur = (n * t).toFixed(dec);
  const withCommas = m[2].includes(',') ? Number(cur).toLocaleString('en-US', { minimumFractionDigits: dec }) : cur;
  return `${m[1]}${withCommas}${m[3]}`;
}

function Figure({ el, dur }: { el: { value: string; label?: string; from?: string }; dur: number }) {
  const { s, f } = useEntry(dur, 3);
  const t = interpolate(f, [4, 34], [0, 1], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' });
  const ease = 1 - Math.pow(1 - t, 3);
  const big = fit(el.value + (el.from || '') + '   ', 900, 1, 190, 40, DISP);
  return (
    <Frame dur={dur}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 40 }}>
        {el.from && <>
          <div style={{ fontFamily: F.disp, fontWeight: 700, fontSize: big * 0.62, color: C.dim, textDecoration: t > 0.6 ? `line-through ${C.rd}` : 'none' }}>{el.from}</div>
          <div style={{ fontFamily: F.ui, fontSize: big * 0.5, color: C.or, opacity: s }}>→</div>
        </>}
        <div style={{ fontFamily: F.disp, fontWeight: 900, fontSize: big, color: C.cy, textShadow: `0 0 40px rgba(47,225,255,.45)`,
                      transform: `scale(${0.85 + 0.15 * s})`, transformOrigin: 'left center' }}>{el.from ? el.value : counted(el.value, ease)}</div>
      </div>
      {el.label && <div style={{ fontFamily: F.ui, fontWeight: 600, fontSize: 48, color: C.tx, marginTop: 18, opacity: s }}>{el.label}</div>}
    </Frame>
  );
}

function SideCard({ side, accent, delay, dur }: { side: Side; accent: string; delay: number; dur: number }) {
  const { s } = useEntry(dur, delay);
  return (
    <div style={{ flex: 1, padding: '34px 34px', background: C.panel, border: `2px solid ${accent}`, opacity: s,
                  transform: `translateY(${(1 - s) * 40}px)`, boxShadow: `0 0 30px ${accent}33` }}>
      <div style={{ fontFamily: F.mono, fontSize: 24, letterSpacing: 4, color: accent, textTransform: 'uppercase' }}>{side.title}</div>
      {side.value && <div style={{ fontFamily: F.disp, fontWeight: 900, fontSize: fit(side.value, 400, side.value.length > 12 ? 2 : 1, 96, 26, DISP), lineHeight: 1.05, color: C.tx, margin: '18px 0' }}>{side.value}</div>}
      {(side.items || []).map((it, k) => <div key={k} style={{ fontFamily: F.ui, fontWeight: 600, fontSize: 34, color: C.tx, marginTop: 10 }}>· {it}</div>)}
    </div>
  );
}

function Compare({ el, dur }: { el: { left: Side; right: Side }; dur: number }) {
  return (
    <Frame dur={dur} plain>
      <div style={{ display: 'flex', gap: 34, alignItems: 'stretch' }}>
        <SideCard side={el.left} accent={C.or} delay={2} dur={dur} />
        <SideCard side={el.right} accent={C.cy} delay={12} dur={dur} />
      </div>
    </Frame>
  );
}

function Bars({ el, dur }: { el: { title?: string; items: { label: string; value: number; display?: string }[] }; dur: number }) {
  const f = useCurrentFrame();
  const { fps } = useVideoConfig();
  const max = Math.max(...el.items.map(i => i.value), 1e-9);
  const h = Math.min(86, Math.floor(520 / el.items.length) - 22);
  return (
    <Frame dur={dur}>
      {el.title && <Label>{el.title}</Label>}
      {el.items.map((it, k) => {
        const s = spring({ frame: f - 6 - k * 8, fps, config: { damping: 20, stiffness: 90 } });
        const top = it.value === max;
        return (
          <div key={k} style={{ marginBottom: 22 }}>
            <div style={{ fontFamily: F.ui, fontWeight: 600, fontSize: Math.max(28, h * 0.45), color: C.tx, marginBottom: 6 }}>{it.label}</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 20 }}>
              <div style={{ height: h * 0.6, flex: 'none', width: `${(it.value / max) * 62 * s}%`, background: top ? C.cy : 'rgba(47,225,255,.38)',
                            boxShadow: top ? `0 0 22px ${C.cy}` : 'none' }} />
              <div style={{ fontFamily: F.disp, fontWeight: 700, fontSize: Math.min(Math.max(24, h * 0.5), fit(String(it.display ?? it.value), 330, 1, 60, 22, DISP)), whiteSpace: 'nowrap', color: top ? C.cy : C.tx, opacity: s }}>{it.display ?? it.value}</div>
            </div>
          </div>
        );
      })}
    </Frame>
  );
}

function Picture({ el, dur }: { el: { src: string; caption?: string }; dur: number }) {
  const { s, f } = useEntry(dur);
  const zoom = interpolate(f, [0, dur], [1.0, 1.1]);
  return (
    <Frame dur={dur} plain>
      <div style={{ position: 'relative', width: 1000, height: 562, overflow: 'hidden', border: `2px solid ${C.line}`,
                    boxShadow: `0 0 40px rgba(47,225,255,.18)`, clipPath: `inset(0 ${(1 - s) * 100}% 0 0)` }}>
        <Img src={staticFile(el.src)} style={{ width: '100%', height: '100%', objectFit: 'cover', transform: `scale(${zoom})` }} />
        {['left', 'right'].map(side => <div key={side} style={{ position: 'absolute', top: 10, [side]: 10, width: 36, height: 36,
          borderTop: `3px solid ${C.cy}`, [side === 'left' ? 'borderLeft' : 'borderRight']: `3px solid ${C.cy}` } as React.CSSProperties} />)}
      </div>
      {el.caption && <div style={{ fontFamily: F.mono, fontSize: 26, letterSpacing: 2, color: C.dim, marginTop: 18 }}>{el.caption}</div>}
    </Frame>
  );
}

function Quote({ el, dur }: { el: { text: string; by?: string }; dur: number }) {
  const { s } = useEntry(dur);
  return (
    <Frame dur={dur}>
      <div style={{ fontFamily: F.disp, fontSize: 160, lineHeight: 0.6, color: C.or, opacity: s }}>“</div>
      <div style={{ fontFamily: F.ui, fontWeight: 600, fontStyle: 'italic', fontSize: fit(el.text, 1000, 4, 70, 40), color: C.tx, lineHeight: 1.2 }}>{el.text}</div>
      {el.by && <div style={{ fontFamily: F.mono, fontSize: 28, color: C.dim, marginTop: 24 }}>— {el.by}</div>}
    </Frame>
  );
}

function End({ el, dur }: { el: { text: string; sub?: string }; dur: number }) {
  const { s } = useEntry(dur);
  return (
    <Frame dur={dur}>
      <Label color={C.or}>Your turn</Label>
      <div style={{ fontFamily: F.ui, fontWeight: 700, fontSize: fit(el.text, 1000, 3, 76, 44), color: C.tx, lineHeight: 1.15 }}>{el.text}</div>
      {el.sub && <div style={{ display: 'inline-block', marginTop: 34, padding: '14px 30px', border: `2px solid ${C.cy}`, fontFamily: F.disp,
                               fontSize: 30, color: C.cy, letterSpacing: 3, opacity: s, alignSelf: 'flex-start' }}>{el.sub}</div>}
    </Frame>
  );
}

export const ElementView: React.FC<{ el: Element; dur: number; reveal: number[] }> = ({ el, dur, reveal }) => {
  switch (el.kind) {
    case 'intro': return <Intro el={el} dur={dur} />;
    case 'title': return <Title el={el} dur={dur} />;
    case 'statement': return <Statement text={el.text} dur={dur} />;
    case 'bullets': return <Bullets el={el} dur={dur} reveal={reveal} />;
    case 'figure': return <Figure el={el} dur={dur} />;
    case 'compare': return <Compare el={el} dur={dur} />;
    case 'bars': return <Bars el={el} dur={dur} />;
    case 'image': return <Picture el={el} dur={dur} />;
    case 'quote': return <Quote el={el} dur={dur} />;
    case 'end': return <End el={el} dur={dur} />;
    default: return null;
  }
};
