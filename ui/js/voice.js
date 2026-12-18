// ORION voice: microphone capture (16 kHz PCM via AudioWorklet), energy VAD, wake word, and ordered speech playback.
//
// Modes
//   push to talk : hold the mic button or Space; everything said while held is sent.
//   one shot     : click the mic once; ORION listens until you stop talking.
//   hands-free   : always listening; a phrase must contain the wake word, except for ~25 s after ORION spoke.
//   conversation : after ORION answers something you said (or asks a question), the mic stays open for a while
//                  with no wake word needed, and every exchange renews it. "That's all" or silence ends it.
// The microphone is ignored while ORION is speaking, so it does not hear itself. Two things get through: the wake
// word, and (with a taught voice) the owner simply talking, both of which interrupt ORION.
//
// Talking back (28 Nov 2026). The moment ORION's last sentence ends the microphone is open again: the service
// says how many sentences are still to come, so the HUD no longer waits 0.7 s to see whether another one turns
// up, and what was said in the meantime is kept (the pre-roll) instead of thrown away. For a short while after
// ORION stops, a capture must also be LOUD to start, so the tail of its own voice in the room is not a reply.
//
// Listener (/ws/audio): while the microphone is open its audio also streams to ORION's local listener, which
// answers per 32 ms frame: is this speech, is it the owner's voice (after voice training), was 'Orion' said.
// With it, speech (not loudness) opens and ends a turn, other voices count as silence, hands-free waits for the
// wake-word model instead of transcribing every sound, and 'Orion' while ORION speaks interrupts it.
// Without it (old service, no connection, tests) the original loudness check is used.
//
// End of turn (all modes except push to talk): after a pause of pauseMs the words so far are transcribed while
// the microphone keeps recording. If they sound finished, they are sent. If they end mid-thought ("open the ...",
// "and um"), ORION keeps listening until the pause reaches unfinishedPauseMs. Speaking again at any point
// cancels that and the whole utterance is transcribed again at the next pause, so a pause never splits a request.

import { looksUnfinished } from './turn.js';

const SR = 16000, FRAME_MS = 32;
const PRE_FRAMES = 13;            // ~400 ms kept before speech starts
const MAX_MS = 30000, MIN_VOICED_MS = 220;
const PAUSE_MS = 1300, UNFINISHED_PAUSE_MS = 3200;      // defaults; config.yaml voice.end_of_turn overrides them
const FOLLOW_UP_MS = 25000, ONE_SHOT_WAIT_MS = 7000;
const SENTENCE_GAP_MS = 700;      // wait this long for ORION's next sentence when the service has not said it is the last
const LAST_GAP_MS = 120;          // ...and only this long when it has
const ECHO_TAIL_MS = 150;         // ORION's voice still in the room / in the speakers after playback ends
const GUARD_MS = 900;             // after ORION stops, a reply must also be loud to start a capture
const BARGE_FRAMES = 8;           // frames of the owner's confirmed voice over ORION's that interrupt it (~0.25 s)
const BARGE_PRE_FRAMES = 32;      // ~1 s kept from before the interruption: the start of what he said
const PENDING_TRUST_MS = 8000;    // how long "a sentence is still coming" is believed without one arriving
const MIC = { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true };
const CLOSERS = /^\W*(no,?\s+)?(that'?s all|that is all|that will be all|that'?ll be all|never ?mind|stop listening|nothing else|we'?re done|good ?bye|bye)([\s,.!]+(for now|thanks|thank you|orion|please))*\W*$/i;

function wav(frames) {
  const n = frames.reduce((a, f) => a + f.length, 0), buf = new ArrayBuffer(44 + n * 2), v = new DataView(buf);
  const str = (o, s) => { for (let i = 0; i < s.length; i++) v.setUint8(o + i, s.charCodeAt(i)); };
  str(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); str(8, 'WAVEfmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true);
  v.setUint16(22, 1, true); v.setUint32(24, SR, true); v.setUint32(28, SR * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, 'data'); v.setUint32(40, n * 2, true);
  let o = 44;
  for (const f of frames) for (let i = 0; i < f.length; i++, o += 2) { const s = Math.max(-1, Math.min(1, f[i])); v.setInt16(o, s < 0 ? s * 0x8000 : s * 0x7fff, true); }
  return buf;
}

export function createVoice(o) {
  // Whisper spells the wake word many ways.
  const wake = (o.wakeWord || 'orion').toLowerCase();
  const WAKE = wake === 'orion'
    ? /\b(orion|o'?ryan|oryan|orien|oreon|orian|aurion|o'?rion|oh ryan|a ryan|or ion)\b[\s,.!?:;-]*/i
    : new RegExp(`\\b${wake.replace(/[^a-z0-9 ]/g, '')}\\b[\\s,.!?:;-]*`, 'i');

  let mic = null;                 // { ctx, analyser, node, src, stream, label, id, fallback }
  let micStarting = null;
  let wantMic = o.mic && o.mic.id ? { id: String(o.mic.id), label: String(o.mic.label || '') } : null;   // the chosen device
  let heardNow = { p: 0, owner: false, at: 0 };       // the listener's latest verdict, for the settings meter
  let handsFree = false, ptt = false, oneShot = false, oneShotUntil = 0;
  let speaking = false, muteUntil = 0, followUntil = 0, busy = 0;
  let pre = [], rec = null, active = false, above = 0, voiced = 0, silence = 0, noise = 0.004;
  let expect = 0, spoke = false, capDirect = false, capWake = false, followTimer = 0, followMs = 0;
  let ear = null, earRetry = 0, recording = null;     // listener connection; training recorder
  let confirmed = 0, foreign = 0;                     // owner-confirmed / other-voice frames in this capture
  // Per captured frame: 0 not the owner, 1 the owner on trust (voiceprint not judged yet), 2 owner confirmed.
  let marks = [], resumedAt = null, decideText = null, decideGen = 0, probeVoice = null;
  const WAKE_PRE_FRAMES = 38;                         // ~1.2 s: the wake word itself is in the pre-roll
  const num = (v, d, lo, hi) => (Number.isFinite(+v) && v !== null && v !== '' ? Math.min(hi, Math.max(lo, +v)) : d);
  let pauseMs = num(o.pauseMs, PAUSE_MS, 400, 5000);
  let holdMs = Math.max(pauseMs, num(o.unfinishedPauseMs, UNFINISHED_PAUSE_MS, 400, 10000));
  let bargeIn = o.bargeIn !== false;
  /** Settings changed in the panel: they apply to the next thing said. */
  function configure(c = {}) {
    pauseMs = num(c.pauseMs, pauseMs, 400, 5000);
    holdMs = Math.max(pauseMs, num(c.unfinishedPauseMs, holdMs, 400, 10000));
    if (typeof c.bargeIn === 'boolean') bargeIn = c.bargeIn;
  }
  // When ORION's audio really ended, how many more sentences the service has announced, and the owner's voice
  // heard over ORION's (barge-in).
  let quietAt = -1e9, guardUntil = 0, serverMore, pendingUntil = 0, bargeFrames = 0, capMode = '';
  const morePending = () => serverMore > 0 && performance.now() < pendingUntil;
  const outputLagMs = () => Math.min(400, ((out.outputLatency || 0) + (out.baseLatency || 0)) * 1000);
  const note = (outcome, ms = 0, mode = capMode) => o.onNote?.(outcome, Math.round(ms), mode);
  // While a pause is being judged: probeGen invalidates a transcription that speech overtook, held is the
  // transcript of an unfinished thought we are waiting on (null when not waiting).
  let probeGen = 0, probing = false, held = null;

  // ---- playback ---------------------------------------------------------------------------
  const out = new (window.AudioContext || window.webkitAudioContext)();
  const outAnalyser = out.createAnalyser(); outAnalyser.fftSize = 512; outAnalyser.smoothingTimeConstant = 0.6;
  outAnalyser.connect(out.destination);
  const unlock = () => { if (out.state === 'suspended') out.resume().catch(() => {}); };
  addEventListener('pointerdown', unlock, true); addEventListener('keydown', unlock, true);
  let queue = [], playing = false, current = null, gen = 0, quietTimer = 0;

  function setSpeaking(v) {
    clearTimeout(quietTimer);
    if (v) {
      spoke = true;
      // Speech that starts inside an open window (it lagged behind the end of the turn) re-opens it afterwards.
      if (performance.now() < followUntil) { expect = Math.max(expect, followMs); followUntil = 0; clearTimeout(followTimer); o.onFollow?.(false); }
      if (!speaking) { speaking = true; bargeFrames = 0; resetCapture(); o.onSpeaking?.(true); }
      return;
    }
    // The audio has stopped. Sentences arrive one by one, so this is the end only if the service said no more are
    // coming and its turn is over; then the microphone opens almost at once. Otherwise wait for the next one.
    wentQuiet();
    const last = serverMore === 0 && (!o.canFollow || o.canFollow());
    quietTimer = setTimeout(() => {
      if (playing || queue.length) return;
      speaking = false;
      o.onSpeaking?.(false);
      tryFollow();
    }, last ? LAST_GAP_MS : SENTENCE_GAP_MS);
  }
  /** ORION's voice has just stopped: note when, stay deaf for its tail, and tell the listener the voice was ORION's. */
  function wentQuiet() {
    quietAt = performance.now();
    muteUntil = quietAt + ECHO_TAIL_MS + outputLagMs();
    guardUntil = quietAt + GUARD_MS + outputLagMs();
    if (listening() && ear.caps.marks) {
      flushEar();
      try { ear.ws.send('orion-stopped'); } catch { /* the socket is closing; it reconnects by itself */ }
    }
  }

  // ---- follow-up window: keep listening, no wake word, so a conversation can continue ----
  function openFollow(ms) {
    // The pre-roll is kept: what he began to say just before the window opened is part of his answer.
    followUntil = performance.now() + ms; followMs = ms; above = 0;
    clearTimeout(followTimer); followTimer = setTimeout(() => o.onFollow?.(false), ms + 60);
    o.onFollow?.(true);
  }
  function endFollow() {
    const was = performance.now() < followUntil;
    followUntil = 0; expect = 0; clearTimeout(followTimer);
    if (was) o.onFollow?.(false);
  }
  /** Open the window once ORION has finished its whole turn (not between a remark and a tool call). */
  function tryFollow() {
    if (speaking || playing || queue.length || !mic || morePending()) return;
    const ms = spoke ? Math.max(handsFree ? FOLLOW_UP_MS : 0, expect) : 0;
    if (!ms || (o.canFollow && !o.canFollow())) return;
    expect = 0; spoke = false; openFollow(ms);
  }
  function expectReply(ms) { expect = Math.max(expect, ms); }
  /** The service's count of sentences it has not sent yet (with every sentence, and when its turn ends). */
  let pendingTimer = 0;
  function speechPending(count) {
    if (!Number.isFinite(count)) return;
    serverMore = count; pendingUntil = performance.now() + PENDING_TRUST_MS;
    clearTimeout(pendingTimer);
    // A sentence that was announced but never arrives must not keep the microphone closed for good.
    if (count > 0) pendingTimer = setTimeout(tryFollow, PENDING_TRUST_MS + 50);
  }

  async function next() {
    if (playing) return;
    const item = queue.shift();
    if (!item) { setSpeaking(false); return; }
    playing = true; setSpeaking(true);
    const my = gen, done = () => { if (my !== gen) return; playing = false; current = null; next(); };
    try {
      if (item.url) {
        if (out.state === 'suspended') await out.resume().catch(() => {});
        const data = await (await fetch(item.url)).arrayBuffer();
        const audio = await out.decodeAudioData(data);
        if (my !== gen) return;
        const src = out.createBufferSource(); src.buffer = audio; src.connect(outAnalyser);
        src.onended = done; current = src; src.start();
        o.onUtterance?.(item.cues, audio.duration);          // the sentence starts now: the body times its gestures to it
      } else if (window.speechSynthesis && item.text) {
        const u = new SpeechSynthesisUtterance(item.text); u.rate = 1.05; u.onend = done; u.onerror = done;
        current = { stop: () => speechSynthesis.cancel() }; speechSynthesis.speak(u);
        o.onUtterance?.(item.cues, item.text.length / 14);   // the browser voice gives no length: about 14 characters a second
      } else { o.onUtterance?.(item.cues, 0); done(); }       // a gesture after the last word: now
    } catch (e) { console.warn('speech playback failed', e); done(); }
  }

  /** Queue a sentence. cues: gestures timed in it ({ at: 0..1 of the sentence, clip }, orion/gestures.py). */
  function say(url, text, cues, more) { speechPending(more); queue.push({ url, text, cues: cues || [] }); next(); }
  function stopSpeech() {
    gen++; queue = []; playing = false; expect = 0; spoke = false; serverMore = 0;
    try { current?.stop(); } catch { /* already stopped */ }
    current = null; window.speechSynthesis?.cancel();
    clearTimeout(quietTimer);
    if (speaking) { speaking = false; wentQuiet(); muteUntil = performance.now() + 250; o.onSpeaking?.(false); }
  }

  // ---- microphone -------------------------------------------------------------------------
  async function ensureMic() {
    if (mic) { if (mic.ctx.state === 'suspended') await mic.ctx.resume(); return mic; }
    if (micStarting) return micStarting;
    micStarting = (async () => {
      const got = await openStream(wantMic);
      const ctx = new AudioContext({ sampleRate: SR });
      await ctx.audioWorklet.addModule('/js/pcm-worklet.js');
      const node = new AudioWorkletNode(ctx, 'pcm-capture');
      const analyser = ctx.createAnalyser(); analyser.fftSize = 512; analyser.smoothingTimeConstant = 0.5;
      const mute = ctx.createGain(); mute.gain.value = 0;
      node.connect(mute); mute.connect(ctx.destination);
      node.port.onmessage = e => frameIn(e.data);
      mic = { ctx, analyser, node };
      attach(got);
      o.onMic?.(true);
      connectEar();
      return mic;
    })();
    try { return await micStarting; }
    catch (e) { o.onMic?.(false, e); throw e; }
    finally { micStarting = null; }
  }

  /** Open the chosen microphone; when it is gone (unplugged, renamed), the same one by name, else the default. */
  async function openStream(want) {
    const open = id => navigator.mediaDevices.getUserMedia({ audio: id ? { ...MIC, deviceId: { exact: id } } : MIC });
    if (!want) return { stream: await open(null), fallback: false };
    const gone = e => ['OverconstrainedError', 'NotFoundError', 'NotReadableError', 'AbortError'].includes(e?.name);
    try { return { stream: await open(want.id), fallback: false }; }
    catch (e) { if (!gone(e)) throw e; }
    // Chrome gives a device a new id when its site data is cleared; the name stays.
    const twin = want.label && (await devices()).find(d => d.label === want.label && d.id !== want.id);
    if (twin) { try { return { stream: await open(twin.id), fallback: false }; } catch (e) { if (!gone(e)) throw e; } }
    return { stream: await open(null), fallback: true };
  }
  /** Plug a microphone stream into the capture graph (the worklet and the meter stay the same). */
  function attach({ stream, fallback }) {
    const track = stream.getAudioTracks?.()[0];
    mic.src = mic.ctx.createMediaStreamSource(stream);
    mic.src.connect(mic.node); mic.src.connect(mic.analyser);
    mic.stream = stream; mic.fallback = !!fallback;
    mic.label = track?.label || ''; mic.id = track?.getSettings?.().deviceId || '';
    if (track) track.onended = () => { if (mic?.stream === stream) lost(); };
    if (fallback) { note('mic_fallback', 0, ''); o.onMicChange?.({ fallback: true, wanted: wantMic?.label || '', label: mic.label }); }
  }
  function detach() {
    for (const t of mic.stream?.getTracks?.() || []) { t.onended = null; t.stop(); }
    try { mic.src?.disconnect(); } catch { /* already disconnected */ }
    mic.src = null; mic.stream = null;
  }
  /** The microphone in use was unplugged: carry on with the default one and say so. */
  async function lost() {
    const was = mic.label;
    detach(); resetCapture();
    try {
      attach({ stream: await navigator.mediaDevices.getUserMedia({ audio: MIC }), fallback: false });
      mic.fallback = !!wantMic;
      note('mic_fallback', 0, '');
      o.onMicChange?.({ fallback: true, wanted: was || wantMic?.label || '', label: mic.label });
    } catch (e) { o.onMic?.(false, e); }
  }
  /** Choose a microphone ({id, label}; null = the system default). It is used at once and remembered by the caller. */
  async function setMicrophone(dev) {
    wantMic = dev && dev.id ? { id: String(dev.id), label: String(dev.label || '') } : null;
    if (!mic) return null;
    const got = await openStream(wantMic);          // the new one first: a failure leaves the old one working
    detach(); resetCapture(); attach(got);
    return micInfo();
  }
  async function devices() {
    const all = await navigator.mediaDevices.enumerateDevices?.() || [];
    return all.filter(d => d.kind === 'audioinput' && d.deviceId && !['default', 'communications'].includes(d.deviceId))
      .map(d => ({ id: d.deviceId, label: d.label || 'Microphone' }));
  }
  const micInfo = () => (mic ? { label: mic.label, id: mic.id, fallback: !!mic.fallback, wanted: wantMic } : { label: '', id: '', fallback: false, wanted: wantMic });
  // A microphone was plugged in or pulled out: the list in the settings changes, and the chosen one may be back.
  navigator.mediaDevices?.addEventListener?.('devicechange', async () => {
    try {
      const list = await devices();
      if (mic?.fallback && wantMic && list.some(d => d.id === wantMic.id || d.label === wantMic.label)) {
        const got = await openStream(wantMic);
        if (!got.fallback) { detach(); resetCapture(); attach(got); o.onMicChange?.({ fallback: false, back: true, label: mic.label }); }
        else for (const t of got.stream.getTracks?.() || []) t.stop();
      }
      o.onDevices?.(list);
    } catch (e) { console.warn('microphone list', e); }
  });
  /** Loudness now and what the listener makes of it: the live meter in the settings window. */
  const meterData = new Uint8Array(512);
  function meter() {
    if (!mic?.stream) return { level: 0, speech: false, mine: false, listener: listening() };
    mic.analyser.getByteTimeDomainData(meterData);
    let q = 0; for (let i = 0; i < meterData.length; i++) { const x = (meterData[i] - 128) / 128; q += x * x; }
    const fresh = performance.now() - heardNow.at < 400;
    return { level: Math.min(1, Math.sqrt(q / meterData.length) * 6), speech: fresh && heardNow.p >= 0.5, mine: fresh && heardNow.owner,
             listener: listening(), voiceprint: !!ear?.caps?.voiceprint };
  }

  // ---- listener connection ------------------------------------------------------------------
  const listening = () => ear && ear.ws.readyState === 1 && ear.caps && !ear.stale;
  function connectEar() {
    if (ear || typeof location === 'undefined' || typeof WebSocket === 'undefined' || o.listener === false) return;
    let ws;
    try { ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/audio`); }
    catch { return; }
    const me = { ws, caps: null, batch: [], waiting: [], stale: false };
    ear = me; ws.binaryType = 'arraybuffer';
    ws.onmessage = e => {
      const m = JSON.parse(e.data);
      if (m.type === 'ready') { me.caps = m; o.onListener?.(m); return; }
      const n = m.p.length;
      if (n) heardNow = { p: m.p[n - 1], owner: !!m.o[n - 1], at: performance.now() };
      for (let i = 0; i < n; i++) {
        const f = me.waiting.shift();
        if (f) onFrame(f, { p: m.p[i], owner: !!m.o[i], judged: !!m.c?.[i], sim: m.sim, wake: m.wake && i === n - 1 });
      }
      if (m.retract) retract(m.retract);
    };
    ws.onclose = () => {
      for (const f of me.waiting.splice(0)) onFrame(f, null);
      if (ear === me) { ear = null; o.onListener?.(null); }
      clearTimeout(earRetry); earRetry = setTimeout(() => { if (mic) connectEar(); }, me.again ? 50 : 5000);
    };
  }
  /** Ask the listener again what it can do (the wake-word setting changed, or voice training finished). */
  function reconnectListener() { if (ear) { ear.again = true; ear.ws.close(); } else if (mic) connectEar(); }
  /** Send the frames collected so far, so a marker that follows them arrives in the right order. */
  function flushEar() {
    if (!ear?.batch.length) return;
    const n = ear.batch.reduce((a, b) => a + b.length, 0), pcm = new Int16Array(n);
    let k = 0;
    for (const b of ear.batch) for (let i = 0; i < b.length; i++) { const x = Math.max(-1, Math.min(1, b[i])); pcm[k++] = x < 0 ? x * 0x8000 : x * 0x7fff; }
    ear.batch = []; ear.ws.send(pcm.buffer);
  }
  function frameIn(f) {
    if (recording) recording.push(f);
    if (!listening()) { onFrame(f, null); return; }
    ear.batch.push(f); ear.waiting.push(f);
    if (ear.batch.length >= 4) flushEar();
    if (ear.waiting.length > 40) {             // listener too slow (over ~1.3 s behind): fall back, reconnect later
      ear.stale = true; for (const w of ear.waiting.splice(0)) onFrame(w, null);
      ear.ws.close();
    }
  }
  /** Raw frames for the voice-training panel; normal listening is paused meanwhile. */
  function record(ms) {
    return ensureMic().then(() => new Promise(resolve => {
      cancelCapture(); recording = [];
      setTimeout(() => { const r = recording; recording = null; resolve(r); }, ms);
    }));
  }
  function wavOf(frames) { return wav(frames); }

  /** The listener says the last n 'owner on trust' frames were another voice: they become silence. */
  function retract(n) {
    if (!active || !rec) return;
    for (let i = marks.length - 1; i >= 0 && n > 0; i--) if (marks[i] === 1) { marks[i] = 0; voiced--; foreign++; n--; }
    silence = (rec.length - 1 - lastMine()) * FRAME_MS;
    if (resumedAt !== null && !marks.slice(resumedAt).some(x => x > 0)) {
      if (decideText !== null) split(decideText); else resumedAt = null;   // the 'resumed' speech was not yours
    }
  }
  function lastMine() { for (let i = marks.length - 1; i >= 0; i--) if (marks[i] > 0) return i; return -1; }
  /** Audio up to shortly after the owner's last speech; another voice that followed is not transcribed. */
  function mineOnly(frames) {
    if (!ear?.caps?.voiceprint || marks.length !== frames.length) return frames;
    const last = lastMine();
    return last >= 0 && last + 10 < frames.length ? frames.slice(0, last + 10) : frames;
  }
  /** Send the finished sentence; speech that began during its transcription is judged as a new utterance. */
  function split(text) {
    const carry = rec.slice(resumedAt);
    rec = rec.slice(0, resumedAt); marks = marks.slice(0, resumedAt);
    finish(text);
    pre = asPre(carry.slice(-(ear?.caps?.wake_model ? WAKE_PRE_FRAMES : PRE_FRAMES)));
  }
  // The pre-roll: the last second or so before a capture starts. Each entry remembers when it was heard and
  // whether it counted as the owner speaking, so ORION's own voice (anything before it went quiet) can be left out.
  const asPre = frames => frames.map(f => ({ f, t: performance.now(), h: false }));
  function pushPre(f, h, max) { pre.push({ f, t: performance.now(), h }); while (pre.length > max) pre.shift(); }
  /** Start recording from the pre-roll. own = keep ORION's voice out (a reply); false for the wake word, which is in it. */
  function takePre(own, max = pre.length) {
    const from = own ? quietAt + ECHO_TAIL_MS : -Infinity;
    const kept = pre.filter(e => e.t >= from).slice(-max);
    pre = [];
    rec = kept.map(e => e.f); marks = kept.map(e => (e.h ? 1 : 0));
    return marks.reduce((a, b) => a + b, 0);
  }

  function resetCapture() {
    rec = null; active = false; above = 0; voiced = 0; silence = 0; confirmed = 0; foreign = 0; capWake = false;
    marks = []; resumedAt = null; decideText = null; decideGen++; probeVoice = null;
    dropProbe(); held = null;
    emitCapture();
  }
  let lastCap = false;
  function emitCapture() { const c = ptt || active || oneShot; if (c !== lastCap) { lastCap = c; o.onCapture?.(c); } }

  // v: the listener's verdict for this frame ({p, owner, sim, wake}), or null for the loudness check.
  function onFrame(f, v = null) {
    let sum = 0; for (let i = 0; i < f.length; i++) sum += f[i] * f[i];
    const rms = Math.sqrt(sum / f.length);
    let now = performance.now();
    if (recording) return;
    if (ptt) { rec.push(f); o.onLevel?.(Math.min(1, rms * 9)); if (rec.length * FRAME_MS > MAX_MS * 1.5) pttEnd(); return; }
    const wakeModel = !!(v && ear?.caps?.wake_model), voiceprint = !!(v && ear?.caps?.voiceprint);
    // With the listener, a capture may start ~0.6 s late (a voice is not trusted right after another voice spoke).
    const preFrames = wakeModel ? WAKE_PRE_FRAMES : v ? 25 : PRE_FRAMES;
    if (speaking || now < muteUntil) {
      // Deaf while ORION talks (and for the tail of its voice), but the audio is kept: it holds the wake word, or
      // the first words of someone talking over it.
      pushPre(f, false, Math.max(preFrames, BARGE_PRE_FRAMES));
      if (speaking && v?.wake && wakeModel && handsFree) {        // barge-in: 'Orion' while ORION is talking
        stopSpeech(); muteUntil = 0; guardUntil = 0; o.onInterrupt?.(); note('interrupted', 0, 'wake'); now = performance.now();
        pre.pop();                                                // this frame is added again below
      } else if (speaking && voiceprint && bargeIn && v.owner && v.judged && (!o.canBarge || o.canBarge())) {
        // Barge-in by voice: the owner's own voice, confirmed by the voiceprint, over ORION's. ORION stops and
        // listens; what he said so far is in the pre-roll.
        if (++bargeFrames >= BARGE_FRAMES) {
          stopSpeech(); muteUntil = 0; guardUntil = 0; o.onInterrupt?.(); note('interrupted', 0, 'barge');
          takePre(false, BARGE_PRE_FRAMES);
          marks = marks.map((_, i) => (i >= marks.length - BARGE_FRAMES ? 2 : 1));
          active = true; capDirect = true; capWake = false; capMode = 'barge'; above = 0; silence = 0;
          voiced = marks.length; confirmed = BARGE_FRAMES; emitCapture();
        }
        return;
      } else { if (speaking && v && !v.owner) bargeFrames = 0; return; }
    }
    const following = now < followUntil;
    if (!handsFree && !oneShot && !following && !active) return;
    if (oneShot && !active && now > oneShotUntil) { oneShot = false; resetCapture(); o.onHint?.('I did not hear anything.'); return; }
    const thr = Math.max(0.011, noise * 3.2);
    // Speech from the owner (listener) or simply loud enough (fallback). Other voices and music are not 'heard'.
    // Just after ORION stopped, a reply must be both: what is left of its voice in the room is neither.
    const heard = v ? v.owner && (now >= guardUntil || rms > thr) : rms > thr;
    if (!active) {
      pushPre(f, heard, preFrames);
      const direct = oneShot || following;
      if (wakeModel && handsFree && !direct) {
        // Hands-free: only the wake-word model starts a capture; nothing else is transcribed.
        if (v.wake) {
          takePre(false);
          active = true; capDirect = true; capWake = true; capMode = 'wake';
          marks = rec.map(() => 2);                  // the wake word itself (the voiceprint already agreed)
          voiced = Math.round(MIN_VOICED_MS / FRAME_MS); silence = 0; emitCapture();   // confirmed by transcript
        } else if (v.p < 0.2) noise = noise * 0.96 + rms * 0.04;
        return;
      }
      if (heard) {
        if (++above >= (v ? 2 : 3)) {
          // A reply starts with what he said just before (never with ORION's own voice); those frames count.
          voiced = Math.max(above, takePre(direct));
          active = true; capDirect = direct; capMode = following ? 'follow' : oneShot ? 'click' : 'wake'; silence = 0;
          emitCapture();
        }
      }
      else { above = 0; if (!v || v.p < 0.2) noise = noise * 0.96 + rms * 0.04; }
      if (oneShot || following) o.onLevel?.(Math.min(1, rms * 9));
      return;
    }
    rec.push(f); o.onLevel?.(Math.min(1, rms * 9));
    const mark = v ? (v.owner ? (v.judged && voiceprint ? 2 : 1) : 0) : (rms > thr * 0.7 ? 1 : 0);
    marks.push(mark);
    if (v && voiceprint) { if (mark === 2) confirmed++; else if (v.p >= 0.5 && !v.owner) foreign++; }
    if (v ? v.owner : rms > thr * 0.7) {             // (the loudness guard only decides whether a capture starts)
      silence = 0; voiced++;
      if (held !== null) {                           // an unfinished thought goes on: keep recording
        o.onHold?.(false); dropProbe(); held = null;
      } else if (probing || decideText !== null) {
        // Speech during the pause check. With a voiceprint, wait to learn whose it is; without one a pause
        // never splits a request (the owner's earlier rule), so the judgement is dropped as before.
        if (voiceprint) { if (resumedAt === null) resumedAt = rec.length - 1; }
        else dropProbe();
      }
      if (resumedAt !== null && mark === 2) {        // it was the owner continuing: one request, as always
        dropProbe(); decideText = null; resumedAt = null; decideGen++;
      }
    } else silence += FRAME_MS;
    if (decideText !== null) return;                 // waiting for the voiceprint verdict on the resumed speech
    if (rec.length * FRAME_MS >= MAX_MS) { finish(null); return; }
    if (voiced * FRAME_MS < MIN_VOICED_MS) { if (silence >= pauseMs) finish(null); return; }   // a click or a cough
    if (held !== null) { if (silence >= holdMs) finish(held); return; }
    if (!probing && silence >= pauseMs) probe();
  }

  /** A pause: transcribe what we have while still recording, then decide whether the turn is over. */
  let probeAbort = null;
  /** The pause check in flight no longer matters (he went on talking): stop waiting for it and free the recogniser. */
  function dropProbe() { probeGen++; probing = false; try { probeAbort?.abort(); } catch { /* not supported */ } probeAbort = null; }
  function probe() {
    probing = true;
    const g = ++probeGen;
    probeAbort = typeof AbortController === 'undefined' ? null : new AbortController();
    const answer = oneShot || capDirect;
    stt(mineOnly(rec.slice()), { verify: verifying(), answer, signal: probeAbort?.signal }).then(({ text, voice, failed }) => {
      if (g !== probeGen || !rec) return;           // speech resumed, or the capture was cancelled meanwhile
      probing = false; probeVoice = voice; probeAbort = null;
      // The recogniser was busy or unreachable: not an empty answer. End the turn and transcribe it properly
      // (that path retries); treating it as "nothing was said" used to lose the whole sentence.
      if (failed) { if (resumedAt !== null) { resumedAt = null; return; } finish(null); return; }
      // Only wait for speech meant for ORION; background talk without the wake word is let go at once.
      const forMe = oneShot || capDirect || performance.now() < followUntil || WAKE.test(text);
      if (resumedAt !== null) {                      // someone spoke while this was being transcribed
        if (forMe && text && looksUnfinished(text)) { resumedAt = null; return; }   // mid-thought: keep going
        if (!marks.slice(resumedAt).some(x => x > 0)) { split(text); return; }      // already known: not you
        decideText = text;                          // finished sentence: send it unless the new voice is yours
        const dg = ++decideGen;
        setTimeout(() => { if (dg === decideGen && decideText !== null && rec) split(decideText); }, 1500);
        return;
      }
      if (forMe && text && looksUnfinished(text) && silence < holdMs) { held = text; o.onHold?.(true, text); }
      else finish(text);
    });
  }

  /** The turn is over: stop capturing and route the text (transcribing first when there is none yet). */
  function finish(text) {
    const frames = rec && mineOnly(rec), ok = voiced * FRAME_MS >= MIN_VOICED_MS, direct = oneShot || capDirect, wasHeld = held !== null;
    // The live voice check saw only another voice. It judges half-second stretches and is sometimes wrong about
    // the owner, so this no longer drops the words by itself: the check of the whole utterance decides (route).
    const suspect = !capWake && !!ear?.caps?.voiceprint && confirmed === 0 && foreign > 0;
    const cap = { direct, byWake: capWake, verify: verifying(), voice: probeVoice, suspect, mode: capMode, ms: (frames?.length || 0) * FRAME_MS };
    oneShot = false; resetCapture();
    if (wasHeld) o.onHold?.(false);
    if (!ok || !frames) { if (direct && frames) note('too_short', cap.ms, cap.mode); return; }
    if (text === null || text === undefined) transcribe(frames, cap);
    else route(text, cap);
  }
  // Whole-utterance voice check: for everything not already voiceprint-checked at the wake word.
  const verifying = () => !!ear?.caps?.voiceprint && !capWake;

  /** One transcription. failed = the recogniser did not answer (busy, offline, aborted), which is not "silence". */
  async function stt(frames, { showBusy = false, verify = false, answer = false, signal = null } = {}) {
    if (showBusy) { busy++; o.onBusy?.(true); }
    try {
      const query = [verify && 'verify=1', answer && 'answer=1'].filter(Boolean).join('&');
      const r = await fetch('/api/stt' + (query ? '?' + query : ''), { method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wav(frames), signal });
      if (r.ok === false) return { text: '', voice: null, failed: true };
      const body = await r.json();
      return { text: (body.text || '').trim(), voice: body.voice || null, failed: false };
    } catch (e) { if (e?.name !== 'AbortError') console.warn(e); return { text: '', voice: null, failed: true }; }
    finally { if (showBusy && --busy === 0) o.onBusy?.(false); }
  }

  /** The final transcription of a turn. A busy recogniser is asked again: his words are not thrown away. */
  async function transcribe(frames, cap) {
    let r = null;
    for (const wait of [0, 600, 1500]) {
      if (wait) await new Promise(res => setTimeout(res, wait));
      r = await stt(frames, { showBusy: true, verify: cap.verify, answer: cap.direct });
      if (!r.failed) break;
    }
    if (r.failed) { o.onHint?.('Speech recognition did not answer. Please say that again.'); note('stt_failed', cap.ms, cap.mode); return; }
    route(r.text, { ...cap, voice: r.voice });
  }

  function route(text, cap) {
    const { direct, byWake = false, voice = null, suspect = false } = cap;
    const sent = t => { endFollow(); note('sent', cap.ms, cap.mode); o.onText?.(t[0].toUpperCase() + t.slice(1)); };
    if (!text) { if (direct && !byWake) o.onHint?.('I did not catch that.'); note('empty', cap.ms, cap.mode); return; }
    // The whole utterance was not the owner's voice; or it was too short to judge and the live check only ever
    // heard someone else.
    if (voice === 'other' || (suspect && voice !== 'owner')) { o.onIgnored?.('(another voice)'); note('other_voice', cap.ms, cap.mode); return; }
    const m = text.match(WAKE), now = performance.now();
    // Second stage: a capture opened by the wake-word model counts only if the transcript really has 'Orion'.
    // A false wake therefore costs one transcription, never a command.
    if (byWake && !m) { o.onIgnored?.(text); note('no_wake_word', cap.ms, cap.mode); return; }
    if (direct || now < followUntil) {
      // The wake word is optional here; drop it when it leads the phrase. A capture opened by the wake-word model
      // starts in its pre-roll, which may hold the end of ORION's own sentence (barge-in): drop all of that too.
      const t = m && (m.index < 12 || byWake) ? text.slice(m.index + m[0].length).trim() : text;
      if (CLOSERS.test(t)) { endFollow(); note('closer', cap.ms, cap.mode); o.onHint?.('Standing by.'); return; }
      if (t) sent(t); else armFollow();
    } else if (m) {
      const t = text.slice(m.index + m[0].length).trim();
      if (t.replace(/[^\p{L}\p{N}]/gu, '').length > 1) sent(t);
      else armFollow();
    } else { o.onIgnored?.(text); note('no_wake_word', cap.ms, cap.mode); }
  }
  function armFollow() { openFollow(9000); o.onWake?.(); }

  async function pttStart() {
    if (ptt) return;
    stopSpeech(); o.onInterrupt?.();
    try { await ensureMic(); } catch { return; }
    if (held !== null) o.onHold?.(false);
    dropProbe(); held = null;                       // a pause being judged must not end this new recording
    oneShot = false; active = false; ptt = true; takePre(true); pttAt = performance.now(); emitCapture();
  }
  let pttAt = 0;
  function pttEnd() {
    if (!ptt) return;
    const held = performance.now() - pttAt, frames = rec;
    ptt = false; rec = null;
    if (held < 320) {                 // a click, not a hold: listen until the speaker stops
      oneShot = true; oneShotUntil = performance.now() + ONE_SHOT_WAIT_MS; active = false; above = 0; pre = asPre(frames.slice(-PRE_FRAMES));
      muteUntil = 0; guardUntil = 0; emitCapture(); return;
    }
    emitCapture();
    // Do not send silence: Whisper tends to invent words for it.
    const loud = (frames || []).filter(f => { let q = 0; for (let i = 0; i < f.length; i++) q += f[i] * f[i]; return Math.sqrt(q / f.length) > Math.max(0.011, noise * 3.2); }).length;
    if (loud * FRAME_MS >= MIN_VOICED_MS) transcribe(frames, { direct: true, verify: false, mode: 'hold', ms: frames.length * FRAME_MS });
    else o.onHint?.('I did not hear anything.');
  }
  function cancelCapture() { ptt = false; oneShot = false; endFollow(); resetCapture(); }

  async function setHandsFree(v) {
    if (v) { try { await ensureMic(); } catch { handsFree = false; o.onHandsFree?.(false); return false; } }
    handsFree = !!v; if (!v) { endFollow(); if (!ptt && !oneShot) resetCapture(); }
    o.onHandsFree?.(handsFree); return handsFree;
  }

  // ---- meters -----------------------------------------------------------------------------
  const td = new Uint8Array(512);
  function wave(canvas, colour) {
    const g = canvas.getContext('2d'), w = canvas.width, h = canvas.height, mid = h / 2;
    g.clearRect(0, 0, w, h);
    const an = speaking ? outAnalyser : (mic && (lastCap || handsFree || performance.now() < followUntil) ? mic.analyser : null);
    g.lineWidth = 1.6; g.strokeStyle = colour; g.shadowColor = colour; g.shadowBlur = 8; g.beginPath();
    if (an) {
      an.getByteTimeDomainData(td);
      const n = 128, step = Math.floor(td.length / n);
      for (let i = 0; i < n; i++) { const y = mid + (td[i * step] - 128) / 128 * mid * 2.4; i ? g.lineTo(i / (n - 1) * w, y) : g.moveTo(0, y); }
    } else {
      const t = performance.now() / 600;
      for (let i = 0; i <= 60; i++) { const y = mid + Math.sin(i * 0.45 + t) * 1.6; i ? g.lineTo(i / 60 * w, y) : g.moveTo(0, y); }
    }
    g.stroke();
  }
  function tick() {
    requestAnimationFrame(tick);
    if (!speaking) return;
    outAnalyser.getByteTimeDomainData(td);
    let s = 0; for (let i = 0; i < td.length; i++) { const x = (td[i] - 128) / 128; s += x * x; }
    o.onLevel?.(Math.min(1, Math.sqrt(s / td.length) * 4.5));
  }
  tick();

  return {
    say, stopSpeech, pttStart, pttEnd, cancelCapture, setHandsFree, wave, expectReply, tryFollow, endFollow,
    speechPending, configure, ensureMic, setMicrophone, devices, meter, reconnectListener,
    get microphone() { return micInfo(); },
    record, wavOf, get listener() { return listening() ? ear.caps : null; },
    get speaking() { return speaking; }, get handsFree() { return handsFree; }, get capturing() { return lastCap; },
    get following() { return performance.now() < followUntil; },
  };
}
