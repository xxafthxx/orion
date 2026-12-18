import React from 'react';
import { Composition, Still } from 'remotion';
import { Episode } from './Episode';
import { Thumbnail } from './Thumbnail';
import type { EpisodeProps, ThumbProps } from './types';

const FPS = 30;

// A short sample so `npm run studio` opens on something; real episodes come from orion/studio.py as props.json.
const sample: EpisodeProps = {
  title: 'The Box Got Smaller', channel: 'Your Channel', total: 600,
  beats: [
    { from: 0, dur: 150, pose: 'wave', audio: '' }, { from: 150, dur: 150, pose: 'present', audio: '' },
    { from: 300, dur: 150, pose: 'point', audio: '' }, { from: 450, dur: 150, pose: 'think', audio: '' },
  ],
  panels: [
    { from: 0, dur: 150, el: { kind: 'intro', text: 'The Box Got Smaller', sub: 'Your Channel' } },
    { from: 150, dur: 150, el: { kind: 'figure', from: '500 g', value: '450 g', label: 'same $5 price' } },
    { from: 300, dur: 150, el: { kind: 'bullets', title: 'Check the shelf', items: ['Unit price', 'Weight', 'Servings'] }, reveal: [10, 50, 90] },
    { from: 450, dur: 150, el: { kind: 'bars', title: 'Price per 100 g', items: [{ label: 'Old box', value: 1, display: '$1.00' }, { label: 'New box', value: 1.11, display: '$1.11' }] } },
  ],
  lines: [{ from: 160, dur: 120, words: [{ text: 'The', at: 160 }, { text: 'box', at: 175 }, { text: 'shrank.', at: 195 }] }],
  chapters: [{ from: 0, title: 'The switch' }, { from: 300, title: 'The receipt' }],
};

export const Root: React.FC = () => (
  <>
    <Composition id="Episode" component={Episode as any} width={1920} height={1080} fps={FPS}
      durationInFrames={sample.total} defaultProps={sample}
      calculateMetadata={({ props }) => ({ durationInFrames: Math.max(1, (props as EpisodeProps).total) })} />
    <Still id="Thumbnail" component={Thumbnail as any} width={1280} height={720}
      defaultProps={{ title: 'The Box Got Smaller', words: ['THE BOX', 'GOT SMALLER'], pose: 'surprised' } as ThumbProps} />
  </>
);
