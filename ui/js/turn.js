// End of turn: did the speaker finish the thought, or only pause in the middle of it?
//
// A pause alone is a weak signal: people stop for a second mid-sentence while they think ("open the ... um ...
// marketing dashboard"). The words heard so far are a better one. A request that ends on a joining word, an
// article, a filler or a trailing comma is not finished yet, so the voice module keeps listening longer.

// Words a finished request almost never ends on. Words that often do end one ("on", "off", "that", "you", "it",
// "up", "then", "all") are deliberately left out: a false "unfinished" only costs a short extra wait, but it
// should stay rare.
const TRAILING = new RegExp(String.raw`\b(` + [
  'and', 'or', 'but', 'so', 'because', 'cause', 'plus', 'also', 'nor',
  'the', 'a', 'an', 'my', 'your', 'his', 'her', 'its', 'our', 'their', 'some', 'any', 'every', 'each',
  'to', 'of', 'for', 'with', 'without', 'from', 'into', 'onto', 'about', 'by', 'at', 'between', 'than', 'via',
  'which', 'who', 'whose', 'where', 'when', 'while', 'if', 'unless', 'until', 'whether', 'like',
  'is', 'are', 'was', 'were', 'be', 'could', 'would', 'should', 'might', 'must',
  'i', "i'm", 'im', "i'd", "i'll", 'we', "let's", 'lets', 'please and',
  'just', 'maybe', 'actually', 'basically', 'kind of', 'sort of',
  'um+', 'uh+', 'u+m', 'er+', 'erm+', 'hmm+', 'mm+', 'ah+',
].join('|') + String.raw`)[\s.,…-]*$`, 'i');

/** True when the transcript sounds cut off mid-thought. A question or exclamation mark counts as an ending. */
export function looksUnfinished(text) {
  const t = String(text || '').trim();
  if (!t || /[?!]\s*$/.test(t)) return false;
  if (/(,|…|\.\.\.|\s[-–—]|:|;)\s*$/.test(t)) return true;      // Whisper marks a trailing-off voice this way
  return TRAILING.test(t);
}
