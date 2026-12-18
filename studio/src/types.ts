// What orion/studio.py sends (props.json). All times are frames; beat and line times are absolute.
export type Side = { title: string; value?: string; items?: string[] };
export type Element =
  | { kind: 'intro'; text: string; sub?: string }
  | { kind: 'title'; text: string; sub?: string; number?: number }
  | { kind: 'statement'; text: string }
  | { kind: 'bullets'; title?: string; items: string[] }
  | { kind: 'figure'; value: string; label?: string; from?: string }
  | { kind: 'compare'; left: Side; right: Side }
  | { kind: 'bars'; title?: string; items: { label: string; value: number; display?: string }[] }
  | { kind: 'image'; src: string; caption?: string }
  | { kind: 'quote'; text: string; by?: string }
  | { kind: 'end'; text: string; sub?: string }
  | { kind: 'none' };

export type Beat = { from: number; dur: number; pose: string; audio: string };
export type Panel = { from: number; dur: number; el: Element; reveal?: number[] };
export type Line = { from: number; dur: number; words: { text: string; at: number }[] };
export type Chapter = { from: number; title: string };

export type EpisodeProps = {
  title: string; channel: string; total: number;
  beats: Beat[]; panels: Panel[]; lines: Line[]; chapters: Chapter[];
  music?: string; musicVolume?: number;
};
export type ThumbProps = { title: string; words: string[]; pose: string; image?: string };
