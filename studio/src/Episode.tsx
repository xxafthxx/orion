import React from 'react';
import { AbsoluteFill, Audio, Img, Sequence, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from 'remotion';
import { C, F, fontFaces, rnd } from './theme';
import { ElementView } from './Elements';
import type { Beat, EpisodeProps, Line } from './types';

/** The scene behind everything: deep blue light, a slow grid, drifting dust, a vignette. */
export const Backdrop: React.FC = () => {
  const f = useCurrentFrame();
  const dust = Array.from({ length: 70 }, (_, i) => {
    const x = (rnd(i) * 1920 + f * (0.15 + rnd(i + 99) * 0.35)) % 1960 - 20;
    const y = (rnd(i + 7) * 1080 - f * (0.05 + rnd(i + 3) * 0.12) + 2160) % 1080;
    const s = 1 + rnd(i + 5) * 2.2, o = 0.15 + 0.45 * rnd(i + 11) * (0.7 + 0.3 * Math.sin(f / 30 + i));
    return <div key={i} style={{ position: 'absolute', left: x, top: y, width: s, height: s, borderRadius: s, background: C.cy, opacity: o, boxShadow: `0 0 ${s * 4}px ${C.cy}` }} />;
  });
  return (
    <AbsoluteFill style={{ background: `radial-gradient(ellipse 70% 80% at 72% 55%, #0a2a44 0%, #04121f 45%, ${C.bg} 80%)` }}>
      <AbsoluteFill style={{
        backgroundImage: `linear-gradient(${C.line} 1px, transparent 1px), linear-gradient(90deg, ${C.line} 1px, transparent 1px)`,
        backgroundSize: '80px 80px', backgroundPosition: `${-f * 0.25}px ${f * 0.12}px`, opacity: 0.16,
        maskImage: 'radial-gradient(ellipse 80% 70% at 50% 50%, black 30%, transparent 85%)',
      }} />
      {dust}
      <AbsoluteFill style={{ background: 'radial-gradient(ellipse at center, transparent 55%, rgba(0,0,0,.65) 100%)' }} />
    </AbsoluteFill>
  );
};

/** ORION, in stop motion: every beat cuts to a held pose; the cut flashes like a hologram re-forming. */
const Orion: React.FC<{ beats: Beat[]; centre: boolean }> = ({ beats, centre }) => {
  const f = useCurrentFrame();
  const i = Math.max(0, beats.findIndex(b => f >= b.from && f < b.from + b.dur));
  const beat = beats[i] || beats[beats.length - 1];
  const since = f - beat.from;
  const flash = interpolate(since, [0, 2, 7], [1.9, 1.35, 1], { extrapolateRight: 'clamp' });
  const pop = interpolate(since, [0, 6], [1.025, 1], { extrapolateRight: 'clamp' });
  const held = Math.floor(f / 2);                                  // "on twos": the little life moves at 15 fps
  const bob = Math.sin(held / 9) * 5, flick = 0.93 + 0.07 * rnd(held);
  // the sprite is square (1350 px, the body in its middle, an outstretched arm reaching the left edge)
  const x = centre ? 960 - 575 : 1500 - 575;
  return (
    <div style={{ position: 'absolute', left: x, top: -10 + bob, width: 1150, height: 1150, transform: `scale(${pop})`,
                  transformOrigin: '50% 80%', opacity: flick, filter: `brightness(${flash})` }}>
      <div style={{ position: 'absolute', left: 380, right: 380, top: 300, bottom: 200, borderRadius: '50%',
                    background: `radial-gradient(circle, rgba(47,225,255,.16), transparent 65%)` }} />
      <Img src={staticFile(`orion/${beat.pose}.png`)} style={{ width: '100%', height: '100%', objectFit: 'contain' }} />
    </div>
  );
};

/** Captions: one line at a time, each word lighting up as ORION says it. */
const Captions: React.FC<{ lines: Line[] }> = ({ lines }) => {
  const f = useCurrentFrame();
  const line = lines.find(l => f >= l.from && f < l.from + l.dur);
  if (!line) return null;
  const enter = interpolate(f - line.from, [0, 5], [0, 1], { extrapolateRight: 'clamp' });
  return (
    <div style={{ position: 'absolute', left: 110, width: 1080, bottom: 78, opacity: enter, fontFamily: F.ui,
                  fontWeight: 700, fontSize: 46, lineHeight: 1.15, letterSpacing: 0.3, textShadow: '0 3px 14px rgba(0,0,0,.9)' }}>
      {line.words.map((w, k) => {
        const next = line.words[k + 1]?.at ?? line.from + line.dur;
        const now = f >= w.at && f < next, said = f >= w.at;
        return <span key={k} style={{ color: now ? C.cy : said ? C.tx : 'rgba(227,246,255,.45)', marginRight: 12 }}>{w.text}</span>;
      })}
    </div>
  );
};

/** The frame around it: channel and chapter at the top, how far along at the bottom. */
const Chrome: React.FC<{ p: EpisodeProps }> = ({ p }) => {
  const f = useCurrentFrame();
  const ch = [...p.chapters].reverse().find(c => f >= c.from);
  const since = ch ? f - ch.from : 999;
  const show = interpolate(since, [0, 10], [0, 1], { extrapolateRight: 'clamp' });
  return (
    <>
      <div style={{ position: 'absolute', left: 110, top: 54, fontFamily: F.mono, fontSize: 22, letterSpacing: 4, color: C.dim }}>
        <span style={{ color: C.cy }}>◆</span> {p.channel.toUpperCase()}
        {ch && <span style={{ opacity: show, marginLeft: 26, color: C.tx }}>/ {ch.title.toUpperCase()}</span>}
      </div>
      <div style={{ position: 'absolute', left: 0, bottom: 0, height: 4, width: `${(f / p.total) * 100}%`, background: C.cy, boxShadow: `0 0 12px ${C.cy}` }} />
      {p.chapters.map((c, k) => (
        <div key={k} style={{ position: 'absolute', bottom: 0, left: `${(c.from / p.total) * 100}%`, width: 3, height: 10, background: C.or }} />
      ))}
    </>
  );
};

export const Episode: React.FC<EpisodeProps> = (p) => {
  const f = useCurrentFrame();
  const { fps } = useVideoConfig();
  const panel = p.panels.find(x => f >= x.from && f < x.from + x.dur);
  const centre = panel?.el.kind === 'end' && false;
  return (
    <AbsoluteFill style={{ background: C.bg, overflow: 'hidden' }}>
      <style>{fontFaces}</style>
      <Backdrop />
      <Orion beats={p.beats} centre={centre} />
      {p.panels.map((x, k) => (
        <Sequence key={k} from={x.from} durationInFrames={x.dur} layout="none">
          <ElementView el={x.el} dur={x.dur} reveal={x.reveal || []} />
        </Sequence>
      ))}
      <Captions lines={p.lines} />
      <Chrome p={p} />
      {p.beats.filter(b => b.audio).map((b, k) => (
        <Sequence key={`a${k}`} from={b.from} durationInFrames={b.dur} layout="none">
          <Audio src={staticFile(b.audio)} />
        </Sequence>
      ))}
      {p.music && <Audio src={staticFile(p.music)} loop volume={(fr) => (p.musicVolume ?? 0.08) *
        interpolate(fr, [0, fps * 2, p.total - fps * 3, p.total], [0, 1, 1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })} />}
    </AbsoluteFill>
  );
};
