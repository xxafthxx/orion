// End-of-turn behaviour of the real ui/js/voice.js, driven by a simulated microphone and clock (no browser needed).
// Checks that a short pause mid-sentence does not send the request, and that a finished one still goes promptly.
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const moduleURL = source => `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`;
const turnURL = moduleURL(await readFile(new URL('../ui/js/turn.js', import.meta.url), 'utf8'));
const { looksUnfinished } = await import(turnURL);

// ---- the word check -----------------------------------------------------------------------------
for (const t of ['Open the', 'Open the...', 'Play some music and', 'Find dentists in Leeds and','Um,', 'Orion, could you, um',
                 'Remind me to', 'Open my', 'Search for', "I'd like", 'Move the window to the']) {
  assert.equal(looksUnfinished(t), true, `should wait after: ${t}`);
}
for (const t of ['What time is it?', 'Open Chrome.', 'Turn it on.', 'Thank you.', "That's all.", 'Do that.',
                 'Play some Hans Zimmer.', 'Move Orion to the second monitor.', 'Is it raining?', 'Stop!', '']) {
  assert.equal(looksUnfinished(t), false, `should not wait after: ${t}`);
}

// ---- the real voice module with a fake microphone -----------------------------------------------
let clock = 0, node = null;
const define = (k, v) => Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });
const analyser = () => ({ fftSize: 0, smoothingTimeConstant: 0, connect() {}, getByteTimeDomainData(a) { a.fill(128); } });
class FakeAudioContext {
  constructor() { this.state = 'running'; this.destination = {}; this.audioWorklet = { addModule: async () => {} }; }
  createAnalyser() { return analyser(); }
  createMediaStreamSource() { return { connect() {} }; }
  createGain() { return { gain: { value: 0 }, connect() {} }; }
  resume() { return Promise.resolve(); }
}
define('performance', { now: () => clock });
define('window', { AudioContext: FakeAudioContext });
define('AudioContext', FakeAudioContext);
define('AudioWorkletNode', class { constructor() { this.port = { onmessage: null }; node = this; } connect() {} });
define('navigator', { mediaDevices: { getUserMedia: async () => ({}) } });
define('addEventListener', () => {});
define('requestAnimationFrame', () => {});

let script = () => '';                    // audio length in ms -> what "Whisper" hears
let sttCalls = 0;
define('fetch', async (url, init) => {
  sttCalls++;
  const ms = (init.body.byteLength - 44) / 2 / 16;
  await new Promise(r => setTimeout(r, 5));                  // recognition is not instant
  return { json: async () => ({ text: script(ms) }) };
});

const voiceSrc = (await readFile(new URL('../ui/js/voice.js', import.meta.url), 'utf8')).replace("from './turn.js'", `from '${turnURL}'`);
const { createVoice } = await import(moduleURL(voiceSrc));

async function scenario(name, steps, sttScript, opts = {}) {
  const sent = [];
  script = sttScript; sttCalls = 0;
  const v = createVoice({ onText: t => sent.push({ t, at: clock }), ...opts });
  await v.pttStart(); v.pttEnd();                               // a click on the mic: listen until the turn ends
  const loud = new Float32Array(512).fill(0.1), quiet = new Float32Array(512), marks = [];
  for (const [kind, ms] of steps) {
    marks.push(clock);                                         // when each step (speech or silence) began
    for (let t = 0; t < ms; t += 32) {
      clock += 32;
      node.port.onmessage({ data: kind === 'speak' ? loud : quiet });
      await new Promise(r => setTimeout(r, 0));
      await new Promise(r => setTimeout(r, 6));                // let a pending recognition answer arrive
    }
  }
  return { sent, sttCalls, name, marks };
}

// 1. "Open the ... [1.5 s thinking] ... marketing dashboard": one request, the whole sentence.
let r = await scenario('mid-sentence pause', [['speak', 1000], ['quiet', 1500], ['speak', 800], ['quiet', 2500]],
  ms => (ms < 3000 ? 'Open the' : 'Open the marketing dashboard.'));
assert.equal(r.sent.length, 1, `${r.name}: expected one request, got ${JSON.stringify(r.sent)}`);
assert.equal(r.sent[0].t, 'Open the marketing dashboard.');

// 2. A finished request is not sent during a short pause (the old limit was 850 ms), but is sent after ~1.3 s.
r = await scenario('finished request',[['speak', 1000], ['quiet', 1100]], () => 'What time is it?');
assert.equal(r.sent.length, 0, `${r.name}: sent after only 1.1 s of silence`);
r = await scenario('finished request, longer pause', [['speak', 1000], ['quiet', 2000]], () => 'What time is it?');
assert.equal(r.sent.length, 1, `${r.name}: expected one request`);
const lag = r.sent[0].at - r.marks[1];
assert.ok(lag >= 1300 && lag < 1700, `${r.name}: sent ${lag} ms after the speaker stopped`);

// 3. An unfinished thought where the speaker really stops: sent anyway, but only after the longer pause.
r = await scenario('trailing off', [['speak', 1000], ['quiet', 4000]], () => 'Play some');
assert.equal(r.sent.length, 1, `${r.name}: expected one request`);
const waited = r.sent[0].at - r.marks[1];
assert.ok(waited >= 3200 && waited < 3600, `${r.name}: sent ${waited} ms after the speaker stopped`);

// 4. Settings from config.yaml are honoured.
r = await scenario('custom pause', [['speak', 1000], ['quiet', 2500]], () => 'Open Chrome.', { pauseMs: 2000 });
const custom = r.sent[0]?.at - r.marks[1];
assert.ok(custom >= 2000 && custom < 2400, `custom pause: sent ${custom} ms after the speaker stopped`);

console.log('end of turn: mid-sentence pause kept together, finished request after ~1.3 s, trailing off after ~3.2 s');
process.exit(0);
