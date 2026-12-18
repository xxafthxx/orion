import React from 'react';
import { AbsoluteFill, Img, staticFile } from 'remotion';
import { Backdrop } from './Episode';
import { C, F, fontFaces } from './theme';
import type { ThumbProps } from './types';

/** The thumbnail: ORION in a strong pose on the right, two or three huge words on the left. */
export const Thumbnail: React.FC<ThumbProps> = ({ words, pose, image }) => (
  <AbsoluteFill style={{ background: C.bg, overflow: 'hidden' }}>
    <style>{fontFaces}</style>
    {image ? <Img src={staticFile(image)} style={{ position: 'absolute', inset: 0, width: '100%', height: '100%', objectFit: 'cover', opacity: 0.55 }} />
           : <Backdrop />}
    <AbsoluteFill style={{ background: 'linear-gradient(90deg, rgba(2,6,11,.95) 0%, rgba(2,6,11,.6) 50%, rgba(2,6,11,.1) 100%)' }} />
    <Img src={staticFile(`orion/${pose}.png`)} style={{ position: 'absolute', right: -40, top: -20, height: 860, mixBlendMode: 'screen',
                                                          filter: 'brightness(1.25)' }} />
    <div style={{ position: 'absolute', left: 60, top: 0, bottom: 0, width: 760, display: 'flex', flexDirection: 'column', justifyContent: 'center' }}>
      {words.map((w, k) => (
        <div key={k} style={{ fontFamily: F.disp, fontWeight: 900, fontSize: w.length > 9 ? 92 : 118, lineHeight: 1.02, textTransform: 'uppercase',
                              color: k === words.length - 1 ? C.or : '#fff', WebkitTextStroke: '3px #000',
                              textShadow: '0 6px 0 #000, 0 0 40px rgba(0,0,0,.8)' }}>{w}</div>
      ))}
      <div style={{ height: 10, width: 220, background: C.cy, marginTop: 26, boxShadow: `0 0 20px ${C.cy}` }} />
    </div>
  </AbsoluteFill>
);
