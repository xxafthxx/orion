// Talking back to ORION: the real ui/js/voice.js with a simulated microphone, clock, listener (/ws/audio) and
// ORION speech. One scenario per cause of "ORION did not pick up" found on 28 Nov 2026 (CHANGES.md), plus the
// microphone choice. No browser, no audio device, no network.
//
//   node scripts/test_talkback.mjs
//   ORION_VOICE_JS=<path to an older voice.js> node scripts/test_talkback.mjs --report   (shows which scenarios it fails)
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const moduleURL = source => `data:text/javascript;base64,${Buffer.from(source).toString('base64')}`;
const turnURL = moduleURL(await readFile(new URL('../ui/js/turn.js', import.meta.url), 'utf8'));
const report = process.argv.includes('--report');

// ---- a clock the test owns: timers fire when the simulated time reaches them --------------------------------
let clock = 1000, seq = 0;
const timers = [];
const define = (k, v) => Object.defineProperty(globalThis, k, { value: v, configurable: true, writable: true });
const flush = () => new Promise(r => setImmediate(r));
define('setTimeout', (fn, ms = 0) => { timers.push({ fn, at: clock + ms, id: ++seq }); return seq; });
define('clearTimeout', id => { const i = timers.findIndex(t => t.id === id); if (i >= 0) timers.splice(i, 1); });
async function due() {
  for (;;) {
    timers.sort((a, b) => a.at - b.at);
    if (!timers.length || timers[0].at > clock) return;
    timers.shift().fn(); await flush();
  }
}

// ---- fake browser -----------------------------------------------------------------------------------------
let node = null, sources = [], sockets = [], verdicts = [], gum = [], world = {};
const analyser = () => ({ fftSize: 0, smoothingTimeConstant: 0, connect() {}, getByteTimeDomainData(a) { a.fill(128); } });
class FakeAudioContext {
  constructor() { this.state = 'running'; this.destination = {}; this.audioWorklet = { addModule: async () => {} }; this.outputLatency = 0; this.baseLatency = 0; }
  createAnalyser() { return analyser(); }
  createMediaStreamSource(stream) { return { stream, connect() {}, disconnect() {} }; }
  createGain() { return { gain: { value: 0 }, connect() {} }; }
  createBufferSource() { const s = { connect() {}, start() { sources.push(s); }, stop() {}, onended: null }; return s; }
  decodeAudioData() { return Promise.resolve({ duration: 1 }); }
  resume() { return Promise.resolve(); }
}
function fakeStream(label, id) {
  const track = { label, getSettings: () => ({ deviceId: id }), stop() { track.stopped = true; }, onended: null };
  return { track, getAudioTracks: () => [track], getTracks: () => [track] };
}
class FakeSocket {
  constructor() {
    this.readyState = 1; this.marks = []; sockets.push(this);
    setTimeout(() => this.onmessage?.({ data: JSON.stringify({ type: 'ready', vad: true, marks: true, ...world.caps }) }), 0);
  }
  send(data) {
    if (typeof data === 'string') { this.marks.push({ text: data, at: clock }); return; }
    const n = data.byteLength / 2 / 512, batch = verdicts.splice(0, n);
    const retract = batch.reduce((a, v) => a + (v.retract || 0), 0);
    this.onmessage({ data: JSON.stringify({ p: batch.map(v => v.p), o: batch.map(v => v.o), c: batch.map(v => v.c), wake: batch.some(v => v.wake), retract, sim: null }) });
  }
  close() { this.readyState = 3; this.onclose?.(); }
}
define('performance', { now: () => clock });
define('window', { AudioContext: FakeAudioContext });
define('AudioContext', FakeAudioContext);
define('AudioWorkletNode', class { constructor() { this.port = { onmessage: null }; node = this; } connect() {} });
define('WebSocket', FakeSocket);
define('location', { protocol: 'http:', host: 'test' });
define('addEventListener', () => {});
define('requestAnimationFrame', () => {});
define('navigator', { mediaDevices: {
  getUserMedia: async c => {
    const want = c.audio.deviceId?.exact || '';
    gum.push(want);
    const dev = world.devices.find(d => d.deviceId === (want || 'default'));
    if (!dev) throw Object.assign(new Error('no such device'), { name: 'OverconstrainedError' });
    return (world.stream = fakeStream(dev.label, dev.deviceId));
  },
  enumerateDevices: async () => world.devices.map(d => ({ kind: 'audioinput', ...d })),
  addEventListener: (type, fn) => { world.deviceChange = fn; },
} });
define('fetch', async (url, init) => {
  if (!String(url).startsWith('/api/stt')) return { arrayBuffer: async () => new ArrayBuffer(8) };       // a sentence of ORION's
  const ms = (init.body.byteLength - 44) / 2 / 16, call = { url: String(url), ms, at: clock };
  world.stt.push(call);
  if (world.busy > 0) { world.busy--; return { ok: false, status: 429, json: async () => ({ error: 'busy' }) }; }
  const answer = world.hear(ms, call);
  return { ok: true, json: async () => (typeof answer === 'string' ? { text: answer } : answer) };
});

const path = process.env.ORION_VOICE_JS ? new URL('file:///' + process.env.ORION_VOICE_JS.replace(/\\/g, '/')) : new URL('../ui/js/voice.js', import.meta.url);
const voiceSrc = (await readFile(path, 'utf8')).replace("from './turn.js'", `from '${turnURL}'`);
const { createVoice } = await import(moduleURL(voiceSrc));

// ---- what the microphone hears, 32 ms at a time ---------------------------------------------------------------
const LOUD = new Float32Array(512).fill(0.1), FAINT = new Float32Array(512).fill(0.004), SOFT = new Float32Array(512).fill(0.02), SILENT = new Float32Array(512);
async function hear(ms, frame, verdict) {
  for (let t = 0; t < ms; t += 32) {
    clock += 32; await due();
    verdicts.push(typeof verdict === 'function' ? verdict(t) : verdict);
    node.port.onmessage({ data: frame });
    await flush();
  }
}
const quiet = ms => hear(ms, SILENT, { p: 0.02, o: 0, c: 0 });
const me = (ms, judged = true) => hear(ms, LOUD, { p: 0.95, o: 1, c: judged ? 1 : 0 });
const orionInTheRoom = ms => hear(ms, SOFT, { p: 0.8, o: 0, c: 0 });          // its voice through the speakers, judged "not you"
const tail = ms => hear(ms, FAINT, { p: 0.8, o: 1, c: 0 });                   // the last of it: speech, not judged yet, quiet

async function setup(opts = {}, { caps = { wake_model: false, voiceprint: true }, devices } = {}) {
  node = null; sources = []; sockets = []; verdicts = []; gum = []; timers.length = 0;
  world = { caps, stt: [], busy: 0, hear: () => '', devices: devices || [{ deviceId: 'default', label: 'Default mic' }] };
  const got = { sent: [], interrupts: 0, ignored: [], notes: [], hints: [], idle: true };
  const v = createVoice({ onText: t => got.sent.push({ t, at: clock }), onInterrupt: () => got.interrupts++, onIgnored: t => got.ignored.push(t),
    onNote: (outcome, ms, mode) => got.notes.push(`${outcome}:${mode}`), onHint: t => got.hints.push(t), canFollow: () => got.idle,
    onMicChange: m => (got.mic = m), ...opts });
  await v.setHandsFree(true); await v.setHandsFree(false);      // opens the microphone (in any version of voice.js)
  clock += 1; await due(); await flush();
  return { v, got };
}
/** ORION says one sentence that lasts `ms`; `more` = sentences the service says are still to come. */
async function orionSays(v, ms, more, room = orionInTheRoom) {
  const before = sources.length;
  v.say('/tts/x.wav', 'A sentence.', [], more);
  for (let i = 0; i < 4 && sources.length === before; i++) await flush();
  assert.equal(sources.length, before + 1, 'the sentence did not start playing');
  await room(ms);
  sources.at(-1).onended(); await flush();
  return clock;                                     // when ORION's voice stopped
}

const results = [];
async function scenario(name, fn) {
  try { await fn(); results.push([name, null]); }
  catch (e) { if (!report) { console.error(`FAILED: ${name}`); throw e; } results.push([name, String(e.message).split('\n')[0]]); }
}

// 1. A quick answer. Until 28 Nov the microphone stayed shut for 1.05 s after ORION's last word and the pre-roll
//    was thrown away when it opened, so "Yes please" said a quarter of a second after ORION finished was lost.
await scenario('quick answer right after ORION stops', async () => {
  const { v, got } = await setup();
  world.hear = ms => (ms >= 900 ? 'Yes please.' : 'please.');
  v.expectReply(15000);                              // the reply was to something spoken
  await orionSays(v, 2000, 0);
  await quiet(256); await me(704); await quiet(2200);
  assert.deepEqual(got.sent.map(s => s.t), ['Yes please.'], `sent ${JSON.stringify(got.sent)} notes ${got.notes}`);
  const heard = world.stt.at(-1).ms;
  assert.ok(heard >= 900 && heard <= 1400, `the recogniser got ${heard} ms of audio; the answer was 704 ms long`);
  assert.equal(sockets[0].marks.filter(m => m.text === 'orion-stopped').length, 1, 'the listener was not told ORION had stopped');
});

// 2. The end of ORION's own voice in the room must not come back as a request.
await scenario("ORION's own voice is not an answer", async () => {
  const { v, got } = await setup();
  world.hear = () => 'How can I help you today?';
  v.expectReply(15000);
  await orionSays(v, 2000, 0);
  await tail(416); await quiet(3000);
  assert.equal(got.sent.length, 0, `ORION answered itself: ${JSON.stringify(got.sent)}`);
  assert.equal(world.stt.length, 0, 'the tail of its voice was transcribed');
});

// 3. Between two sentences of one answer the microphone stays shut; it opens after the last.
await scenario('the microphone waits for the last sentence', async () => {
  const { v, got } = await setup();
  world.hear = () => 'And tomorrow?';
  v.expectReply(15000);
  await orionSays(v, 1000, 1);                       // one more sentence is coming
  await quiet(320);
  assert.equal(v.following, false, 'the window opened in the gap between two sentences');
  await orionSays(v, 1000, 0);
  await quiet(192);
  assert.equal(v.following, true, 'the window did not open 0.2 s after the last sentence');
  await me(800); await quiet(2000);
  assert.deepEqual(got.sent.map(s => s.t), ['And tomorrow?']);
});

// 4. "Okay." is an answer. The recogniser is told an answer is expected, so it does not discard it as noise
//    (the server side of this is in scripts/test_listener.py).
await scenario('a one-word answer reaches the recogniser as an answer', async () => {
  const { v, got } = await setup();
  world.hear = () => 'Okay.';
  v.expectReply(30000);
  await orionSays(v, 1500, 0);
  await quiet(600); await me(416, false); await quiet(2000);
  assert.deepEqual(got.sent.map(s => s.t), ['Okay.']);
  assert.ok(world.stt.every(c => c.url.includes('answer=1')), `asked without answer=1: ${world.stt.map(c => c.url)}`);
});

// 5. A busy recogniser (HTTP 429) used to count as "nothing was said". Now it is asked again.
await scenario('a busy recogniser does not lose the sentence', async () => {
  const { v, got } = await setup();
  world.hear = () => 'Open the marketing dashboard.';
  v.expectReply(15000);
  await orionSays(v, 1500, 0);
  await quiet(500);
  world.busy = 2;                                    // the pause check and the first real attempt are refused
  await me(1500); await quiet(4500);
  assert.deepEqual(got.sent.map(s => s.t), ['Open the marketing dashboard.'], `notes ${got.notes} hints ${got.hints}`);
});

// 6. The live voice check heard "another voice" in part of his sentence and never confirmed his (it judges
//    half-second stretches and is sometimes wrong). That alone used to drop the request before it was even
//    transcribed; now the check of the whole utterance decides.
await scenario('a wrong live voice verdict does not drop his request', async () => {
  for (const [whole, want] of [['owner', 1], ['other', 0], ['unknown', 0]]) {
    const { v, got } = await setup();
    world.hear = () => ({ text: 'What about the other leads?', voice: whole });
    v.expectReply(15000);
    await orionSays(v, 1500, 0);
    await quiet(500);
    await me(448, false);                                    // his voice, on trust
    await hear(320, LOUD, { p: 0.95, o: 0, c: 0 });          // ...a stretch the live check calls "not you"
    await me(448, false);
    await quiet(2500);
    assert.equal(got.sent.length, want, `whole utterance judged ${whole}: sent ${JSON.stringify(got.sent)} ignored ${got.ignored}`);
    if (!want) assert.deepEqual(got.ignored, ['(another voice)']);
  }
});

// 7. Talking over ORION: his confirmed voice stops it and is heard. Off in the settings: ORION keeps talking.
await scenario('his voice over ORION interrupts it', async () => {
  for (const bargeIn of [true, false]) {
    const { v, got } = await setup({ bargeIn, canBarge: () => true });
    world.hear = () => 'No, the other one.';
    const before = sources.length;
    v.say('/tts/x.wav', 'A long sentence.', [], 0);
    for (let i = 0; i < 4 && sources.length === before; i++) await flush();
    await orionInTheRoom(1000);
    await me(416, false); await me(512);             // he starts talking; after ~0.4 s the voiceprint confirms him
    assert.equal(v.speaking, !bargeIn, bargeIn ? 'ORION kept talking over him' : 'ORION stopped although barge-in is off');
    assert.equal(got.interrupts, bargeIn ? 1 : 0);
    await me(320); await quiet(2200);
    if (bargeIn) assert.deepEqual(got.sent.map(s => s.t), ['No, the other one.']);
    else assert.equal(got.sent.length, 0);
  }
});

// 8. Timing changed in the settings panel applies to the next thing said.
await scenario('a pause changed in settings is used at once', async () => {
  const { v, got } = await setup({}, { caps: { wake_model: false, voiceprint: false } });
  world.hear = () => 'Open Chrome.';
  v.configure({ pauseMs: 2200 });
  await v.pttStart(); v.pttEnd();                    // a click on the mic
  await me(1000); const stopped = clock;
  await quiet(3200);
  const lag = got.sent[0]?.at - stopped;
  assert.ok(lag >= 2200 && lag < 2600, `sent ${lag} ms after he stopped`);
});

// 9. The chosen microphone: used when present, replaced by the default (and said so) when it is unplugged.
await scenario('microphone choice and fallback', async () => {
  const devices = [{ deviceId: 'default', label: 'Default mic' }, { deviceId: 'usb1', label: 'USB mic' }, { deviceId: 'hs2', label: 'Headset' }];
  let { v, got } = await setup({ mic: { id: 'usb1', label: 'USB mic' } }, { devices });
  assert.deepEqual(gum, ['usb1']);
  assert.equal(v.microphone.label, 'USB mic'); assert.equal(v.microphone.fallback, false);
  assert.deepEqual((await v.devices()).map(d => d.id), ['usb1', 'hs2']);
  await v.setMicrophone({ id: 'hs2', label: 'Headset' });
  assert.equal(v.microphone.label, 'Headset');
  world.devices = devices.filter(d => d.deviceId !== 'hs2');     // the headset is pulled out
  world.stream.track.onended(); await flush(); await flush();
  assert.equal(v.microphone.label, 'Default mic'); assert.equal(v.microphone.fallback, true);
  assert.equal(got.mic?.fallback, true); assert.equal(got.mic?.wanted, 'Headset');
  world.devices = devices;                                        // ...and plugged back in
  await world.deviceChange(); await flush();
  assert.equal(v.microphone.label, 'Headset'); assert.equal(v.microphone.fallback, false);
  assert.equal(got.mic?.back, true);
  // Chosen but absent at start-up: the default is used and the owner is told.
  ({ v, got } = await setup({ mic: { id: 'gone', label: 'Old mic' } }, { devices }));
  assert.equal(v.microphone.label, 'Default mic'); assert.equal(v.microphone.fallback, true);
  assert.equal(got.mic?.wanted, 'Old mic');
  // Same microphone, new id (Chrome reissues ids when its data is cleared): found again by its name.
  ({ v, got } = await setup({ mic: { id: 'stale-id', label: 'USB mic' } }, { devices }));
  assert.equal(v.microphone.label, 'USB mic'); assert.equal(v.microphone.fallback, false);
});

const failed = results.filter(r => r[1]);
if (report) for (const [name, why] of results) console.log(`${why ? 'FAIL' : 'pass'}  ${name}${why ? '  -> ' + why : ''}`);
if (failed.length) process.exit(1);
console.log(`talking back: ${results.length} scenarios (quick answer, own voice, last sentence, one-word answer, busy recogniser, wrong voice verdict, barge-in, settings, microphone fallback)`);
process.exit(0);
