import { selectImage } from './image-editor.js';
import { remote, remoteAccess } from './remote.js';
// ORION HUD: wires the WebSocket event stream to the panels, the 3D core and the voice module.
import { createCore } from './core3d.js';
import { createVoice } from './voice.js';
import { voiceTraining } from './voicetrain.js';
import { createWindows } from './windows.js';
import { createCodeLink } from './codelink.js';
import { createMarketingStudio } from './marketingstudio.js';
import { createTransmission } from './transmission.js';
import { createProduction } from './production.js';
import { createSettings, savedMic } from './settings.js';

const $ = s => document.querySelector(s);
/** Tiny DOM builder. Text always goes in as text nodes (lead data comes from the open web). */
function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'data') Object.assign(el.dataset, v);
    else el.setAttribute(k, v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}
const css = name => getComputedStyle(document.body).getPropertyValue(name).trim();

// ---- state --------------------------------------------------------------------------------
let ws = null, connected = false, brainState = 'idle', transcribing = false, errorUntil = 0;
let info = { owner: 'You', marketing_url: 'http://127.0.0.1:8765', wake_word: 'orion' };
let hint = '', hintUntil = 0, turnVoice = false, lastSpokenTurn = -1e9;
const tasks = new Map(), replies = new Map(), openLeads = new Set();
let leads = [];

let core = null;
try { core = createCore($('#core'), $('#labels')); }
catch (e) { console.error('3D core failed to start', e); $('#stage').append(h('p', { class: 'empty', style: 'position:absolute;inset:auto 0 45% 0;text-align:center' }, '3D core unavailable (WebGL).')); }

let voice = null;
function makeVoice() {
  voice = createVoice({
    wakeWord: info.wake_word,
    pauseMs: info.voice?.pause_ms ?? info.end_of_turn?.pause_ms,
    unfinishedPauseMs: info.voice?.unfinished_pause_ms ?? info.end_of_turn?.unfinished_pause_ms,
    bargeIn: info.voice?.barge_in,
    mic: remote ? null : savedMic(),                      // the microphone chosen in Settings (this PC only)
    // Talking over ORION interrupts it only inside a spoken conversation, or with hands-free on.
    canBarge: () => !!voice?.handsFree || performance.now() - lastSpokenTurn < 180000,
    onNote: (outcome, ms, mode) => { if (!remote && ws?.readyState === 1) ws.send(JSON.stringify({ type: 'voice_event', outcome, ms, mode })); },
    onMicChange: m => {
      if (m.back) setHint(`Your microphone is back: ${m.label}.`, 6000);
      else alertBox('Microphone', `${m.wanted ? `“${m.wanted}”` : 'The chosen microphone'} is not available, so I am listening through ${m.label ? `“${m.label}”` : 'the default microphone'} for now.`, true);
      settingsWin?.micChanged();
    },
    onDevices: () => settingsWin?.micChanged(),
    onHold: (on, t) => { if (on) setHint(`…${t.slice(-40)} (go on, I am listening)`, 3500); else { hintUntil = 0; refresh(); } },
    onLevel: v => core?.setLevel(v),
    onSpeaking: () => refresh(),
    onUtterance: (cues, seconds) => { if (cues?.length) core?.cueAt(cues, seconds); },     // gestures timed to the words
    onCapture: () => refresh(),
    onFollow: () => refresh(),
    canFollow: () => brainState === 'idle',
    onBusy: b => { transcribing = b; refresh(); },
    onText: t => {
      if (remote) { $('#text').value = t; setHint('Review the transcript, then tap Send.', 8000); }
      else send({ type: 'user_text', text: t, source: 'voice' });
    },
    onIgnored: t => setHint(`Heard: “${t.slice(0, 70)}” (say “${cap(info.wake_word)}” first)`, 5000),
    onWake: () => { setHint('Yes? I am listening.', 8000); chime(); },
    onHint: t => setHint(t, 4000),
    onInterrupt: () => send({ type: 'interrupt' }),
    onListener: caps => { if (caps) setHint(caps.wake_model ? (caps.voiceprint ? 'Listening for your voice and “Orion”.' : 'Wake word ready; teach me your voice under VOICE.') : 'Speech detector on. Train your wake word under VOICE.', 4000); },
    onHandsFree: v => { $('#handsfree').classList.toggle('on', v); try { localStorage.setItem('orion.handsfree', v ? '1' : '0'); } catch { /* private mode */ } refresh(); },
    onMic: (ok, err) => {
      setChip('#chip-voice', ok ? 'ok' : 'bad');
      if (!ok) alertBox('Microphone', err?.name === 'NotAllowedError' ? 'Microphone access was blocked. Allow it for this window, then click the mic again.' : `The microphone could not be opened (${err?.message || err}).`, true);
    },
  });
}
const cap = s => s ? s[0].toUpperCase() + s.slice(1) : s;

function chime() {
  try {
    const a = new AudioContext(), o = a.createOscillator(), g = a.createGain();
    o.frequency.setValueAtTime(880, a.currentTime); o.frequency.exponentialRampToValueAtTime(1320, a.currentTime + 0.12);
    g.gain.setValueAtTime(0.0001, a.currentTime); g.gain.exponentialRampToValueAtTime(0.12, a.currentTime + 0.02); g.gain.exponentialRampToValueAtTime(0.0001, a.currentTime + 0.25);
    o.connect(g).connect(a.destination); o.start(); o.stop(a.currentTime + 0.26); o.onended = () => a.close();
  } catch { /* no audio */ }
}

// ---- status -------------------------------------------------------------------------------
const STATE_TEXT = { idle: 'STANDING BY', listening: 'LISTENING', thinking: 'PROCESSING', speaking: 'SPEAKING', error: 'ERROR' };
function setHint(t, ms = 4000) { hint = t; hintUntil = performance.now() + ms; refresh(); setTimeout(refresh, ms + 50); }
function refresh() {
  let s = 'idle', label = null;
  if (!connected) { s = 'error'; label = 'LINK LOST'; }
  else if (performance.now() < errorUntil) s = 'error';
  else if (voice?.capturing) s = 'listening';
  else if (voice?.speaking) s = 'speaking';
  else if (transcribing) { s = 'thinking'; label = 'TRANSCRIBING'; }
  else if (brainState === 'thinking') s = 'thinking';
  else if (voice?.following) { s = 'listening'; label = 'YOUR TURN'; }
  document.body.dataset.state = s;
  core?.setState(s);
  $('#state-text').textContent = label || STATE_TEXT[s];
  let sub = '';
  if (!connected) sub = 'Reconnecting to the ORION service…';
  else if (performance.now() < hintUntil) sub = hint;
  else if (tasks.size && [...tasks.values()].some(t => !t.done)) sub = [...tasks.values()].filter(t => !t.done).map(t => t.label).join(' · ');
  else if (voice?.following) sub = 'Go ahead, I am listening. No wake word needed · say “that’s all” to finish';
  else if (voice?.handsFree) sub = `Hands-free: say “${cap(info.wake_word)}, …”`;
  else sub = 'Click the mic or hold Space to talk · Esc to stop';
  $('#state-sub').textContent = sub;
  $('#mic').classList.toggle('live', !!voice?.capturing);
  $('#mic').classList.toggle('armed', (!!voice?.handsFree || !!voice?.following) && !voice?.capturing);
}
function setChip(sel, cls, text) {
  const el = $(sel); el.classList.remove('ok', 'warn', 'bad'); if (cls) el.classList.add(cls);
  if (text) (el.querySelector('b') || el).textContent = text;
}

// ---- socket + local authentication ---------------------------------------------------------
// The secret is supplied by ORION's launcher in the URL fragment. Fragments are not sent
// to the web server, and we remove it immediately before opening any links.
const setupParams = new URLSearchParams(location.hash.slice(1));
const launcherKey = setupParams.get('orion-key');
if (launcherKey) {
  try { sessionStorage.setItem('orion.launcherKey', launcherKey); } catch { /* private storage blocked */ }
  history.replaceState(null, '', location.pathname + location.search);
}
let ephemeralKey = launcherKey;
let authWarned = false;
const access = remoteAccess({connect, send, notify: text => alertBox('Phone access', text)});
async function sessionReady() {
  const status = await fetch('/api/session/status', { credentials: 'same-origin', cache: 'no-store' });
  if (status.ok) return true;
  if (remote) { access.locked(); return false; }
  let key = ephemeralKey;
  if (!key) { try { key = sessionStorage.getItem('orion.launcherKey'); } catch { /* private mode */ } }
  if (!key) return false;
  const response = await fetch('/api/session', {
    method: 'POST', credentials: 'same-origin', cache: 'no-store',
    headers: { 'X-ORION-Setup': key },
  });
  if (response.status === 401) {
    ephemeralKey = '';
    try { sessionStorage.removeItem('orion.launcherKey'); } catch { /* ignore */ }
  }
  return response.ok;
}
function send(obj) { if (ws && ws.readyState === 1) { ws.send(JSON.stringify(obj)); return true; } alertBox('Link', 'Not connected to the ORION service.', true); return false; }
async function connect() {
  if (ws && [WebSocket.OPEN, WebSocket.CONNECTING].includes(ws.readyState)) return;
  try {
    if (!await sessionReady()) {
      if (!remote && !authWarned) {
        authWarned = true;
        alertBox('ORION locked', 'Launch ORION using start_orion.bat. Direct links cannot control your computer.', true);
      }
      return;
    }
  } catch (e) {
    console.warn('ORION service unavailable', e);
    setTimeout(connect, 1500);
    return;
  }
  authWarned = false;
  ws = new WebSocket(`${location.protocol === 'https:' ? 'wss:' : 'ws:'}//${location.host}/ws`);
  ws.onopen = () => { connected = true; setChip('#chip-link', 'ok'); refresh(); };
  ws.onclose = () => {
    access.clear(); voice?.cancelCapture();
    if (connected) feedLine({ text: 'Link to the ORION service lost', level: 'error', ts: now() });
    connected = false; brainState = 'idle'; setChip('#chip-link', 'bad'); refresh(); setTimeout(connect, 1500);
  };
  ws.onmessage = e => { let m; try { m = JSON.parse(e.data); } catch { return; } try { (on[m.type] || (() => {}))(m); } catch (err) { console.error(m.type, err); } };
}
const now = () => new Date().toTimeString().slice(0, 5);

const on = {
  remote_confirmation(m) { access.challenge(m); },
  voice_training(m) { trainer?.event(m); if (!m.running) setHint(m.error ? 'Voice training failed.' : 'Voice training finished.', 5000); },
  hello(m) {
    if (info.boot && m.boot && info.boot !== m.boot) { location.reload(); return; }   // service restarted: pick up any new UI
    info = { ...info, ...m };
    if (!voice) { makeVoice(); try { if (!remote && localStorage.getItem('orion.handsfree') === '1') voice.setHandsFree(true); } catch { /* ignore */ } }
    setChip('#chip-llm', m.llm_ok ? 'ok' : 'bad', m.llm_ok ? String(m.llm).toUpperCase() : 'LLM OFFLINE');
    setChip('#chip-tools', 'ok', `${m.tools} TOOLS`);
    if (!$('#chip-voice').classList.contains('bad')) setChip('#chip-voice', m.tts ? 'ok' : 'warn');
    $('#ro-model').textContent = m.llm_ok ? m.llm : 'offline';
    if (!m.llm_ok) alertBox('Language model', m.llm, true);
    // A fresh hello means the service (re)started: rebuild everything from its snapshot.
    for (const t of tasks.values()) t.el.remove(); tasks.clear(); core?.clearNodes(); renderTaskCount();
    codeLink.hello(m.code_streams);
    production.hello(m.mk_gen);
    for (const task of m.tasks || []) { on.node_start(task); if (task.project) on.node_identity(task); on.node_progress(task); }
    $('#chat').replaceChildren(); replies.clear();
    for (const c of m.chat || []) { const el = addMsg(c.role === 'user' ? 'user' : 'orion', c.text, true); appendImages(el, c.images || []); }
    $('#feed').replaceChildren(); (m.feed || []).forEach(feedLine);
    on.reminders({ items: m.reminders || [] }); on.leads({ items: m.leads || [] }); if (m.marketing) on.marketing(m.marketing);
    $('#chat-meta').textContent = `OPERATOR: ${String(m.owner || '').toUpperCase()}`;
    refresh();
  },
  state(m) {
    brainState = m.state;
    // speech = sentences of this turn the service has still to send: the microphone opens after the last of them.
    if (m.state === 'idle') { voice?.speechPending(m.speech); voice?.tryFollow(); turnVoice = false; }
    refresh();
  },
  user(m) { turnVoice = m.source === 'voice'; if (turnVoice) lastSpokenTurn = performance.now(); appendImages(addMsg('user', m.text), m.images || []); core?.heard(m.text); },
  image_result(m) { appendImages(addMsg('orion', m.text), [m.image.id]); },
  reply(m) {
    let el = replies.get(m.id);
    if (!el) { el = addMsg('orion', ''); replies.set(m.id, el); }
    // the body answers too: a shake of the head with a no, a salute with an order taken (once per reply, when its first words are in)
    // ORION's own gestures (tags in his reply, timed to his words) take the place of the body's guesses from the text
    if (m.cued) el.dataset.acted = '1';
    if (!el.dataset.cued && (m.error || m.final || (m.text || '').length > 24)) { el.dataset.cued = '1'; if (!m.quiet && !el.dataset.acted) core?.said(m.text || '', { error: !!m.error }); }
    el.firstChild ? el.firstChild.textContent = m.text : el.append(m.text);
    el.classList.toggle('streaming', !m.final);
    if (m.error) { el.classList.add('error'); errorUntil = performance.now() + 4000; refresh(); setTimeout(refresh, 4100); }
    // Conversation: keep the mic open after answering something spoken, longer when ORION asked a question.
    if (!remote && m.final && !m.error && !m.quiet) {
      const asks = /\?[\s"”’')]*$/.test(m.text);
      const secs = (key, fallback) => { const v = Number(info.voice?.[key]); return (Number.isFinite(v) && v > 0 ? v : fallback) * 1000; };
      if (asks || turnVoice) voice?.expectReply(asks ? secs('after_question_s', 30) : secs('after_answer_s', 15));
    }
    scrollChat();
  },
  speak(m) { core?.prepareCues(m.cues); voice?.say(m.url, m.text, m.cues, m.more); },
  /** Settings were saved (ui/js/settings.js, orion/settings.py): what the HUD itself uses applies at once. */
  settings(m) {
    if (m.voice) { info.voice = m.voice; voice?.configure({ pauseMs: m.voice.pause_ms, unfinishedPauseMs: m.voice.unfinished_pause_ms, bargeIn: m.voice.barge_in }); }
    if (m.listener) voice?.reconnectListener();
    if (m.llm && info.llm_ok) { info.llm = m.llm; setChip('#chip-llm', 'ok', String(m.llm).toUpperCase()); $('#ro-model').textContent = m.llm; }
    if (m.owner) { info.owner = m.owner; $('#chat-meta').textContent = `OPERATOR: ${String(m.owner).toUpperCase()}`; }
  },
  speak_stop() { voice?.stopSpeech(); core?.cancelCues(); },
  node_start(m) {
    const el = h('div', { class: 'task' }, h('b', null, m.label, m.background ? h('em', null, 'BG') : null),
      h('span', null, m.detail || ''), h('small', null, 'starting…'), h('button', { class: 'btn', onclick: () => send({ type: 'cancel_task', task: m.id }) }, 'CANCEL'),
      ...(['develop_orion', 'ask_claude_code'].includes(m.name) ? [
        h('button', { class: 'btn', onclick: () => send({ type: 'coding_control', action: 'pause', task: m.id }) }, 'PAUSE'),
        h('button', { class: 'btn', onclick: () => send({ type: 'coding_control', action: 'resume', task: m.id }) }, 'RESUME'),
        h('button', { class: 'btn', onclick: () => { const instruction = prompt('Correction for this coding task:'); if (instruction?.trim()) send({ type: 'coding_control', action: 'revise', task: m.id, instruction }); } }, 'REVISE')
      ] : []), h('div', { class: 'bar' }));
    $('#tasks').querySelector('.empty')?.remove(); $('#tasks').prepend(el);
    tasks.set(m.id, { el, label: m.label, done: false });
    core?.nodeStart(m.id, m.label, m.detail, m.background);
    codeLink.taskStart(m);
    renderTaskCount(); refresh();
  },
  code_stream(m) { codeLink.event(m); },
  node_identity(m) {
    codeLink.identity(m);
    const t = tasks.get(m.id); if (!t) return;
    const label = t.el.querySelector('span');
    label.textContent = `${m.project} · ${m.engineer} · ${m.model}`; label.title = m.cwd || '';
  },
  node_progress(m) {
    const t = tasks.get(m.id); if (!t) return;
    t.el.querySelector('small').textContent = m.text; core?.nodeProgress(m.id, m.text);
  },
  node_end(m) {
    codeLink.taskEnd(m);
    const t = tasks.get(m.id); if (!t) return;
    t.done = true; t.el.querySelectorAll('button').forEach(b => b.remove()); t.el.classList.add(m.ok ? 'ok' : 'fail');
    t.el.querySelector('small').textContent = m.cancelled ? (m.summary || 'cancelled') : m.ok ? 'complete' : (m.summary || 'failed');
    core?.nodeEnd(m.id, m.ok, m.summary);
    core?.taskEnded({ ok: !!m.ok, cancelled: !!m.cancelled });
    setTimeout(() => { t.el.classList.add('gone'); setTimeout(() => { t.el.remove(); tasks.delete(m.id); renderTaskCount(); }, 650); }, m.ok ? 9000 : 20000);
    renderTaskCount(); refresh();
  },
  feed: feedLine,
  poodle(m) { core?.poodle(m.action); },
  form(m) { core?.setForm(m.action); },
  gesture(m) { core?.gesture(m.gesture); },
  mirror(m) { setMirror(m.action === 'toggle' ? 'toggle' : m.action === 'on'); },
  mind_map(m) { mindMap(m.action); },
  alert(m) { alertBox(m.title, m.text); },
  results(m) {
    const box = h('div', { class: 'results' }, h('h3', null, m.title),
      (m.items || []).slice(0, 5).map(it => h("a", { title: it.url, onclick: () => send({ type: 'open', target: it.url }) }, h('b', null, it.title || it.url), h('span', null, it.snippet || it.url))));
    $('#chat').append(box); scrollChat();
  },
  sysmon(m) {
    gauge('cpu', m.cpu, `${m.cpu}%`); gauge('ram', m.ram, `${m.ram_used_gb}/${m.ram_total_gb} GB`);
    if (m.gpu !== undefined) {
      if (m.gpu) { gauge('gpu', m.gpu.util, `${m.gpu.temp_c} °C`, m.gpu.temp_c >= 83); gauge('vram', m.gpu.vram_pct, `${(m.gpu.vram_used_mb / 1024).toFixed(1)}/${Math.round(m.gpu.vram_total_mb / 1024)} GB`); }
      else { gauge('gpu', null, 'n/a'); gauge('vram', null, 'n/a'); }
    }
    $('#ro-net').textContent = `↑ ${rate(m.net_up_kb)}\n↓ ${rate(m.net_down_kb)}`;   // two lines beside the state
    $('#ro-disk').textContent = `${m.disk}% used`;
  },
  marketing(m) { renderMarketing(m); studio.changed(); },
  publish(m) { transmission.event(m); },
  mk_gen(m) { production.event(m); },
  marketing_review(m) { openReview(m.path); },
  business_open() { windows.open('business'); },
  marketing_confirm(m) { confirmCard(m); },
  marketing_confirm_done() { $('#mk-confirm')?.remove(); studio.changed(); },
  reminders(m) {
    const items = m.items || [];
    $('#rem-meta').textContent = String(items.length);
    $('#reminders').replaceChildren(...(items.length ? items.map(r => h('div', { class: 'rem' },
      h('time', null, due(r.due_at) + (r.repeat && r.repeat !== 'none' ? ' ↻' : '')), h('span', { title: r.text }, r.text),
      h('button', { title: 'Mark done', onclick: () => send({ type: 'reminder_done', id: r.id }) }, '✓'))) : [h('p', { class: 'empty' }, 'None pending.')]));
  },
  leads(m) { leads = m.items || []; renderLeads(); },
  lead(m) {
    const i = leads.findIndex(l => l.id === m.lead.id);
    if (i >= 0) leads[i] = m.lead; else leads.unshift(m.lead);
    renderLeads(m.lead.id);
  },
  show_lead(m) { openLeads.add(m.id); windows.open('leads'); renderLeads(m.id); },
};

// ---- conversation ---------------------------------------------------------------------------
function addMsg(who, text, old = false) {
  const el = h('div', { class: `msg ${who === 'user' ? 'user' : ''} ${old ? 'old' : ''}`, data: { who: String(info.owner || 'YOU').toUpperCase() } }, text);
  const chat = $('#chat'); chat.append(el);
  while (chat.children.length > 120) chat.firstChild.remove();
  scrollChat(); return el;
}
function scrollChat() { const c = $('#chat'); c.scrollTop = c.scrollHeight; }
function renderTaskCount() {
  const n = [...tasks.values()].filter(t => !t.done).length;
  $('#task-count').textContent = `${n} ACTIVE`; $('#ro-nodes').textContent = String(n);
  if (!tasks.size && !$('#tasks').children.length) $('#tasks').append(h('p', { class: 'empty' }, 'No active processes.'));
}
function feedLine(m) {
  const f = $('#feed');
  f.append(h('div', { class: `fl lv-${m.level || "info"}` }, h('time', null, m.ts || now()), h('span', { title: m.text }, m.text)));
  while (f.children.length > 80) f.firstChild.remove();
  f.scrollTop = f.scrollHeight;
}
function alertBox(title, text, bad = false) {
  const el = h('div', { class: `alert ${bad ? 'bad' : ''}`, title: 'Click to dismiss' }, h('b', null, title), h('span', null, text));
  const close = () => { el.classList.add('out'); setTimeout(() => el.remove(), 420); };
  el.addEventListener('click', close); setTimeout(close, 14000);
  const box = $('#alerts'); box.append(el); while (box.children.length > 3) box.firstChild.remove();
}

// ---- gauges -------------------------------------------------------------------------------
const CIRC = 2 * Math.PI * 34;
const SVG = 'http://www.w3.org/2000/svg';
function svg(tag, attrs) { const e = document.createElementNS(SVG, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); return e; }
for (const [id, name] of [['cpu', 'CPU'], ['ram', 'RAM'], ['gpu', 'GPU'], ['vram', 'VRAM']]) {
  const s = svg('svg', { viewBox: '0 0 84 84' });
  const txt = svg('text', { x: 42, y: 43 }); txt.textContent = '--';
  s.append(svg('circle', { cx: 42, cy: 42, r: 34, class: 'track' }), svg('circle', { cx: 42, cy: 42, r: 40, class: 'ticks' }),
    svg('circle', { cx: 42, cy: 42, r: 34, class: 'val', 'stroke-dasharray': CIRC.toFixed(2), 'stroke-dashoffset': CIRC.toFixed(2) }), txt);
  $('#gauges').append(h('div', { class: 'gauge', id: `g-${id}` }, s, h('b', null, name), h('small', null, ' ')));
}
function gauge(id, pct, sub, forceHot = false) {
  const g = $(`#g-${id}`);
  g.querySelector('text').textContent = pct == null ? '--' : String(pct);
  g.querySelector('.val').setAttribute('stroke-dashoffset', (CIRC * (1 - Math.min(100, pct || 0) / 100)).toFixed(2));
  g.querySelector('small').textContent = sub;
  g.classList.toggle('crit', pct >= 92); g.classList.toggle('hot', (pct >= 75 && pct < 92) || (forceHot && pct < 92));
}
const rate = kb => kb >= 1024 ? `${(kb / 1024).toFixed(1)} MB/s` : `${kb} KB/s`;

// ---- marketing ----------------------------------------------------------------------------
function renderMarketing(m) {
  setChip('#chip-agent', m.running ? 'ok' : 'warn');
  $('#mk-meta').textContent = m.running ? 'AGENT ONLINE' : 'AGENT OFFLINE';
  $('#mk-meta').style.color = m.running ? css('--gr') : css('--or');
  const c = m.counts || {}, open = id => () => openReview(`/post/${id}`);
  const row = (p, cls = '') => h('div', { class: `row ${cls}`, title: `Open post ${p.id} for review`, onclick: open(p.id) },
    h('i', null, p.media === 'video' ? 'reel' : p.kind || 'post'), h('span', null, p.topic), h('time', null, p.when));
  const kids = [h('div', { class: 'counts' },
    h('div', { class: c.draft ? 'warn' : '' }, h('b', null, c.draft ?? 0), h('span', null, 'DRAFTS')),
    h('div', null, h('b', null, (c.scheduled ?? 0) + (c.approved ?? 0)), h('span', null, 'QUEUED')),
    h('div', { class: c.failed ? 'bad' : '' }, h('b', null, c.failed ?? 0), h('span', null, 'FAILED')),
    h('div', null, h('b', null, m.posted_last_7_days ?? 0), h('span', null, 'POSTED 7D')))];
  if (m.failed?.length) kids.push(h('div', { class: 'sub' }, 'Failed'), ...m.failed.map(p => row(p, 'failed')));
  if (m.next_scheduled?.length) kids.push(h('div', { class: 'sub' }, 'Next up'), ...m.next_scheduled.slice(0, 3).map(p => row(p)));
  if (m.drafts?.length) kids.push(h('div', { class: 'sub' }, 'Awaiting your approval'), ...m.drafts.slice(0, 5).map(p => row(p)));
  if (m.last_posted) kids.push(h('div', { class: 'sub' }, 'Last posted'), h('div', { class: 'row', onclick: open(m.last_posted.id) }, h('i', null, m.last_posted.kind || 'post'), h('span', null, m.last_posted.topic), h('time', null, m.last_posted.posted)));
  kids.push(h('div', { class: 'btns' },
    h('button', { class: 'btn', onclick: () => openReview('/') }, 'REVIEW'),
    h('button', { class: 'btn', onclick: () => send({ type: 'open', target: 'my facebook page' }) }, 'FACEBOOK PAGE'),
    !m.running && h('button', { class: 'btn or', onclick: () => send({ type: 'user_text', text: 'Start the marketing agent.', source: 'text' }) }, 'START AGENT')));
  $('#marketing').replaceChildren(...kids);
}

// ---- reminders / leads --------------------------------------------------------------------
function due(s) {
  const d = new Date(String(s).replace(' ', 'T')); if (isNaN(d)) return s;
  const t = d.toTimeString().slice(0, 5), today = new Date(), tm = new Date(Date.now() + 864e5);
  if (d.toDateString() === today.toDateString()) return `Today ${t}`;
  if (d.toDateString() === tm.toDateString()) return `Tmrw ${t}`;
  return `${d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' })} ${t}`;
}
function copy(text, what) { navigator.clipboard?.writeText(text).then(() => setHint(`${what} copied to the clipboard.`, 3000), () => setHint('Could not copy.', 3000)); }
function ask(text) { send({ type: 'user_text', text, source: 'text' }); }
function renderLeads(flashId) {
  $('#leads-meta').textContent = String(leads.length);
  if (!leads.length) { $('#leads').replaceChildren(h('p', { class: 'empty' }, 'No leads yet. Ask: “run a client campaign for dentists in Leeds”.')); return; }
  $('#leads').replaceChildren(...leads.map(l => {
    const isOpen = openLeads.has(l.id);
    const el = h('div', { class: `lead ${isOpen ? 'open' : ''} ${l.id === flashId ? 'flash' : ''}`, data: { id: l.id } },
      h('div', { class: 'lead-head', title: 'Show details', onclick: () => { openLeads.has(l.id) ? openLeads.delete(l.id) : openLeads.add(l.id); renderLeads(); } },
        l.fit ? h('div', { class: `score ${l.fit.verdict === 'pitch' ? 'high' : l.fit.verdict === 'maybe' ? 'mid' : ''}`,
                           title: `Fit ${l.fit.fit}/100 (${l.fit.verdict}). Needs a new site: ${l.fit.need}. Signs they can pay: ${l.fit.means}. Can be reached: ${l.fit.reach}.` }, String(l.fit.fit))
              : h('div', { class: `score ${l.score >= 50 ? 'high' : l.score >= 25 ? 'mid' : ''}`, title: 'Opportunity score: higher = the site needs more work' }, String(l.score)),
        h('div', { class: 'lead-id' }, h('b', null, l.name || l.domain), h('span', null, [l.domain, l.niche, l.location].filter(Boolean).join(' · '))),
        l.judged ? h('span', { class: `tag ${l.judged.better ? 'approved' : 'failed'}`, title: l.judged.better
            ? `The same checks run on both: their site ${l.judged.before}/100, the redesign ${l.judged.after}/100. ${l.judged.fixed} of ${l.judged.found} problems put right.`
            : `The redesign does not measure better everywhere (lower on: ${(l.judged.worse || []).join(', ') || 'overall'}). Check it before sending.` },
          `${l.judged.before} → ${l.judged.after}`) : null,
        h('span', { class: `tag ${l.status}` }, l.status)),
      l.fit ? h('ul', null, [`${l.fit.verdict.toUpperCase()}: need ${l.fit.need}, means ${l.fit.means}, reach ${l.fit.reach}`, ...l.fit.reasons.slice(0, isOpen ? 4 : 1)].map(i => h('li', null, i))) : null,
      (l.issues || []).length && (isOpen || !l.fit) ? h('ul', null, l.issues.slice(0, isOpen ? 4 : 2).map(i => h('li', null, i))) : null,
      h('div', { class: 'lead-more' },
        (l.emails || []).map(e => h('span', { class: 'contact', title: 'Copy', onclick: () => copy(e, 'Email address') }, `✉ ${e}`)),
        (l.phones || []).map(p => h('span', { class: 'contact', title: 'Copy', onclick: () => copy(p, 'Phone number') }, `☎ ${p}`)),
        isOpen ? h('img', { src: l.shot, alt: '', loading: 'lazy', onerror: e => e.target.remove() }) : null,
        l.outreach ? h('pre', null, l.outreach) : null),
      h('div', { class: 'btns' },
        h('button', { class: 'btn', onclick: () => send({ type: 'open', target: l.url }) }, 'OPEN SITE'),
        l.redesign ? h('button', { class: 'btn', title: 'The redesign ORION built, as a working page', onclick: () => ask(`Open the redesign for lead ${l.id}.`) }, 'PREVIEW')
                   : h('button', { class: 'btn or', title: 'Build a redesign of their home page on this PC (about a minute)', onclick: () => ask(`Redesign lead ${l.id} (${l.domain}).`) }, 'REDESIGN'),
        l.redesign ? h('button', { class: 'btn dim', title: 'Build it again in a different design (about a minute)', onclick: () => ask(`Redesign lead ${l.id} in another look.`) }, 'ANOTHER LOOK') : null,
        l.redesign ? h('button', { class: 'btn dim', title: 'Open the page on a 3D model made on this PC, lit in their colour, turning as you scroll (free, about six minutes the first time)', onclick: () => ask(`Redesign lead ${l.id} in 3D.`) }, '3D OPENING') : null,
        l.preview ? h('button', { class: 'btn or', title: l.preview, onclick: () => copy(l.preview, 'Preview link') }, 'COPY LINK')
                  : l.redesign ? h('button', { class: 'btn', title: 'Put the preview on your website and get a private link', onclick: () => ask(`Upload the preview for lead ${l.id}.`) }, 'UPLOAD') : null,
        l.build ? h('button', { class: 'btn', title: 'The website Claude Code built for this client', onclick: () => ask(`Open the build for lead ${l.id}.`) }, 'OPEN BUILD')
                : l.redesign ? h('button', { class: 'btn dim', title: 'Have Claude Code build the real website for this client with the design skills (20 to 60 minutes, uses your Claude plan)', onclick: () => ask(`Have Claude build the real website for lead ${l.id}.`) }, 'CLAUDE BUILD') : null,
        l.redesign ? h('button', { class: 'btn dim', title: 'Have Claude Code build a 3D website for this client: a home page that is a 3D scene the camera moves through as you scroll (about an hour, uses your Claude plan)', onclick: () => ask(`Have Claude build a 3D website for lead ${l.id}.`) }, '3D BUILD') : null,
        l.report ? h('button', { class: 'btn', title: 'The audit report (PDF)', onclick: () => ask(`Open the report for lead ${l.id}.`) }, 'REPORT') : null,
        l.redesign ? h('button', { class: 'btn dim', title: 'All files: picture to attach, report, page', onclick: () => ask(`Open the folder for lead ${l.id}.`) }, 'FILES') : null,
        l.outreach ? h('button', { class: 'btn or', onclick: () => copy(l.outreach, 'Draft') }, 'COPY DRAFT')
                   : h('button', { class: 'btn or', onclick: () => ask(`Draft an outreach email for lead ${l.id} (${l.domain}).`) }, 'DRAFT EMAIL'),
        l.status === 'drafted' ? h('button', { class: 'btn', title: 'Mark as contacted after you send it yourself', onclick: () => send({ type: 'lead_status', id: l.id, status: 'contacted' }) }, 'SENT') : null,
        h('button', { class: 'btn dim', onclick: () => send({ type: 'lead_status', id: l.id, status: 'dismissed' }) }, 'DISMISS')));
    return el;
  }));
  if (flashId) $(`#leads .lead[data-id="${flashId}"]`)?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

// ---- input --------------------------------------------------------------------------------
const pendingImages = [];
let imageUploads = 0;
function appendImages(el, ids) {
  for (const id of ids) {
    if (!/^[a-f0-9]{32}$/.test(id)) continue;
    const url = '/api/images/' + id;
    el.append(h('a', { href: url, target: '_blank', rel: 'noopener', title: 'Open image · ' + id },
      h('img', { src: url, class: 'chat-image', alt: 'Attached or generated image', loading: 'lazy' })));
    el.append(h('button', { type: 'button', class: 'btn', onclick: () => {
      if (pendingImages.length + imageUploads < 4 && !pendingImages.some(i => i.id === id)) {
        pendingImages.push({ id, url, name: 'Image reference' }); renderImageTray(); $('#text').focus();
      }
    } }, 'USE IMAGE'));
    el.append(h('button', {type:'button', class:'btn', onclick:()=>selectArea({id,url,name:'Image reference'})}, 'SELECT AREA'));
  }
  scrollChat();
}
async function selectArea(im) {
  if (imageUploads) return;
  const existing=pendingImages.filter(i=>i.maskFor!==im.id);
  const needed=existing.some(i=>i.id===im.id)?1:2;
  if (existing.length+needed>4) {alertBox('Selection','Remove other attachments first; a photo and selection use two slots.');return;}
  imageUploads++;renderImageTray();
  try {
    const mask=await selectImage(im);
    if(mask) {
      for(let i=pendingImages.length-1;i>=0;i--) if(pendingImages[i].maskFor===im.id)pendingImages.splice(i,1);
      if(!pendingImages.some(i=>i.id===im.id))pendingImages.push(im);
      pendingImages.push(mask);$('#text').focus();
    }
  } catch(error) {alertBox('Selection',error.message);}
  finally {imageUploads--;renderImageTray();}
}
function renderImageTray() {
  $('#image-tray').replaceChildren(...pendingImages.map(im => h('div', { class: 'image-preview' },
    h('img', { src: im.url, alt: im.maskFor ? 'Selected area mask' : im.name }),
    !im.maskFor && h('button', {type:'button', class:'select-area', onclick:()=>selectArea(im)}, 'SELECT AREA'),
    h('button', { type: 'button', title: 'Remove attachment', onclick: () => {
      for(let i=pendingImages.length-1;i>=0;i--) if(pendingImages[i]===im || pendingImages[i].maskFor===im.id)pendingImages.splice(i,1); renderImageTray();
    } }, '×'))));
  if (imageUploads) $('#image-tray').append(h('span', null, 'Uploading image…'));
}
async function attachImages(files) {
  for (const file of files) {
    if (!['image/png','image/jpeg','image/webp'].includes(file.type)) { alertBox('Image', 'Use PNG, JPEG or WebP.'); continue; }
    if (pendingImages.length + imageUploads >= 4 || file.size > 12 * 1024 * 1024) {
      alertBox('Image', 'Attach up to four images, at most 12 MB each.'); continue;
    }
    imageUploads++; renderImageTray();
    try {
      const response = await fetch('/api/images', { method: 'POST', credentials: 'same-origin',
        headers: { 'Content-Type': file.type }, body: file });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || 'Image upload failed.');
      pendingImages.push(result);
    } catch (error) { alertBox('Image', error.message); }
    finally { imageUploads--; renderImageTray(); }
  }
}
$('#attach-image').addEventListener('click', () => $('#image-files').click());
$('#image-files').addEventListener('change', e => { attachImages([...e.target.files]); e.target.value = ''; });
addEventListener('paste', e => {
  const files = [...(e.clipboardData?.items || [])].filter(i => i.kind === 'file' && i.type.startsWith('image/')).map(i => i.getAsFile());
  if (files.length) { e.preventDefault(); attachImages(files); }
});
addEventListener('dragover', e => { if ([...(e.dataTransfer?.types || [])].includes('Files')) e.preventDefault(); });
addEventListener('drop', e => {
  if (e.dataTransfer?.files.length) { e.preventDefault(); attachImages([...e.dataTransfer.files]); }
});
$('#form').addEventListener('submit', e => {
  e.preventDefault();
  const t = $('#text').value.trim();
  if ((!t && !pendingImages.length) || imageUploads) return;
  voice?.stopSpeech();
  const selections = pendingImages.filter(i=>i.maskFor).map(i=>`[Image selection: source image_id=${i.maskFor}; mask_id=${i.id}. White=selected, black=protected. For cutout white=subject to keep.]`).join('\n');
  if (send({ type: 'user_text', text: [t,selections].filter(Boolean).join('\n'), source: 'text', images: pendingImages.map(i => i.id) })) {
    $('#text').value = ''; pendingImages.length = 0; renderImageTray();
  }
});
function stopAll() { core?.cancelCues(); core?.waveAway(); voice?.stopSpeech(); voice?.cancelCapture(); send({ type: 'stop' }); setHint('Stop requested; waiting for tasks to clean up.', 4000); }
$('#stop').addEventListener('click', stopAll);
$('#handsfree').addEventListener('click', () => voice?.setHandsFree(!voice.handsFree));
// Mirror mode: ORION watches through the camera and copies the owner's movements (core3d.setMirror, mirror.js).
async function setMirror(on) {
  if (on !== false) setHint('Starting the camera…', 8000);
  try { const now = await core?.setMirror(on); setHint(now ? 'Mirror mode: I am copying your head, arms, hands and fingers. Click MIRROR or the camera picture to stop.' : 'Mirror mode off; the camera is off.', 5000); }
  catch (e) { setHint(e.message || 'The camera did not start.', 7000); }
}
$('#mirror').addEventListener('click', () => setMirror('toggle'));
$('#core').addEventListener('orion-mirror', e => $('#mirror').classList.toggle('on', e.detail.on));
const mic = $('#mic');
let micHeld = false, micCancelled = false;
mic.addEventListener('pointerdown', async e => {
  e.preventDefault(); mic.setPointerCapture(e.pointerId); micHeld = true; micCancelled = false;
  await voice?.pttStart();
  if (micCancelled) voice?.cancelCapture();
  else if (!micHeld) voice?.pttEnd(); // Permission may resolve after a quick phone tap.
});
mic.addEventListener('pointerup', () => { micHeld = false; voice?.pttEnd(); });
mic.addEventListener('pointercancel', () => { micHeld = false; micCancelled = true; voice?.cancelCapture(); });
const typing = () => /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || '');
addEventListener('keydown', e => {
  if (e.key === 'Escape' && core?.mindMapOpen && !$('#remote-confirm').open) { e.preventDefault(); mindMap('close'); return; }
  if (e.key === 'Escape' && !$('#remote-confirm').open && !$('.image-editor[open]')) { stopAll(); $('#text').blur(); }
  else if (e.code === 'Space' && !typing() && !e.repeat) { e.preventDefault(); voice?.pttStart(); }
  else if (e.key === '/' && !typing()) { e.preventDefault(); $('#text').focus(); }
});
addEventListener('keyup', e => { if (e.code === 'Space' && !typing()) { e.preventDefault(); voice?.pttEnd(); } });
addEventListener('blur', () => voice?.pttEnd());

// ---- clock + waveform ---------------------------------------------------------------------
function clock() {
  const d = new Date();
  $('#clock-time').textContent = d.toTimeString().slice(0, 8);
  $('#clock-date').textContent = d.toLocaleDateString('en-GB', { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' }).toUpperCase();
}
clock(); setInterval(clock, 1000);
const waveEl = $('#wave');
(function drawWave() {
  requestAnimationFrame(drawWave);
  const w = waveEl.clientWidth; if (!w) return;
  if (waveEl.width !== w * 2) { waveEl.width = w * 2; waveEl.height = 88; }
  if (voice) voice.wave(waveEl, css('--accent') || '#2fe1ff');
})();

// ---- floating windows (windows.js): they unfold from the core; the Coding link is the first one ----------------
const windows = createWindows({ layer: $('#windows'), anchor: $('#stage'), dock: $('#win-dock'), h });
// The side panels as windows. In the floating style each panel's element moves into its window (ids and renderers
// stay the same); in the classic style, on phones and on a narrow tiled HUD it sits in its column as before.
const GROUP = { left: ['tasks', 'chat'], right: ['system', 'reminders', 'leads', 'feed'] }, STARTERS = ['tasks', 'chat', 'system'];
const panels = [
  ['tasks', 'Mission control', 'TASKS', '#p-mission', { width: 340, height: 250, minHeight: 150, x: 16, y: 122 }],
  ['chat', 'Conversation', 'CHAT', '#p-chat', { width: 380, height: 540, x: 16, y: 384 }],
  ['system', 'System', 'SYSTEM', '#p-system', { width: 370, height: 190, minHeight: 150, x: -16, y: 122 }],
  ['reminders', 'Reminders', 'REMINDERS', '#p-reminders', { width: 360, height: 240, minHeight: 150, x: -16, y: 324 }],
  ['leads', 'Leads', 'LEADS', '#p-leads', { width: 440, height: 520, x: -16, y: 324 }],
  ['feed', 'Live feed', 'FEED', '#p-feed', { width: 400, height: 240, minHeight: 150, x: -16, y: -130 }],
].map(([id, title, pill, sel, opts]) => {
  const el = $(sel), meta = el.querySelector('header .meta');
  const win = windows.define(id, { title, pill, minWidth: 260, defaultOpen: STARTERS.includes(id), ...opts });
  const sync = () => { win.meta.textContent = meta.textContent; };
  new MutationObserver(sync).observe(meta, { childList: true, characterData: true, subtree: true }); sync();
  return { id, el, win, home: { parent: el.parentNode, next: el.nextElementSibling } };
});
const codeLink = createCodeLink({
  h, send, windows, localModel: () => (info.llm_ok ? info.llm : ''), autoOpen: !remote,
  onLive: n => $('#code-open').classList.toggle('live', n > 0),
});
// Review: the marketing engine's own pages (edit, approve, schedule) in a window. Approving is the owner's click here.
const reviewWin = windows.define('review', { title: 'Review and approve', pill: 'REVIEW', width: 1040, height: 780, minWidth: 420, minHeight: 360,
  build: (body, w) => { w.frame = h('iframe', { class: 'review-frame', title: 'Marketing review pages', src: 'about:blank' }); body.append(w.frame); },
  onOpen: w => { if (w.frame.getAttribute('src') === 'about:blank') w.frame.src = '/marketing/'; },
  onClose: () => studio.changed() });
function openReview(path = '/') {
  const safe = /^\/[\w\-/?=&%.]*$/.test(path) ? path : '/';
  windows.open('review');
  reviewWin.frame.src = `/marketing${safe}`;
}
// Business: ORION Enterprise's dashboard in a window. It only answers to this desktop session, so it is shown here
// and never in an ordinary browser tab. Approving there is the owner's click.
const businessWin = windows.define('business', { title: 'Business research', pill: 'BUSINESS', width: 1120, height: 800, minWidth: 420, minHeight: 360,
  build: (body, w) => { w.frame = h('iframe', { class: 'review-frame', title: 'ORION Enterprise dashboard', src: 'about:blank' }); body.append(w.frame); },
  onOpen: w => { w.frame.src = '/enterprise/'; } });
const studio = createMarketingStudio({ h, send, windows, review: openReview });
const transmission = createTransmission({ h, send, windows, core, review: openReview });
const production = createProduction({ h, send, windows, review: openReview });
// Settings: microphone, voice, conversation timing, models, client details and keys. This PC only, never a phone.
const settingsWin = remote ? null : createSettings({ h, windows, voice: () => voice, alertBox, setHint, ask, info: () => info });
$('#settings-open').addEventListener('click', e => { e.preventDefault(); settingsWin?.toggle(); });
if (remote) $('#settings-open').hidden = true;

// ---- screen style: floating windows (the default on a wide screen) or the classic docked side panels -----------
let style = 'floating';
try { style = localStorage.getItem('orion.style') === 'panels' ? 'panels' : 'floating'; } catch { /* private mode */ }
const wide = matchMedia('(min-width: 901px)');
const floating = () => style === 'floating' && wide.matches && !remote;
function applyStyle() {
  const on = floating();
  document.body.classList.toggle('floating', on);
  for (const p of [...panels].reverse()) {       // last first, so each panel's old neighbour is already back in place
    if (on) p.win.body.append(p.el);
    else if (p.el.parentNode !== p.home.parent) p.home.parent.insertBefore(p.el, p.home.next?.parentNode === p.home.parent ? p.home.next : null);
  }
  windows.setAvailable(panels.map(p => p.id), on);
  $('#mode-toggle').textContent = style === 'floating' ? 'Classic panels' : 'Floating windows';
  scrollChat();
}
function setStyle(next) {
  style = next === 'panels' ? 'panels' : 'floating';
  try { localStorage.setItem('orion.style', style); } catch { /* private mode */ }
  applyStyle();
}
/** The side-panel actions in the floating style: the same words open and close the matching windows. */
function floatAction(action) {
  const all = [...GROUP.left, ...GROUP.right], shut = ids => ids.forEach(id => windows.close(id)), show = ids => ids.forEach(id => windows.open(id));
  if (action === 'full' || (action === 'toggle' && all.some(windows.isOpen))) shut(all);
  else if (action === 'panels' || action === 'toggle') show(STARTERS);
  else if (action === 'hide_left') shut(GROUP.left);
  else if (action === 'show_left') show(GROUP.left);
  else if (action === 'hide_right') shut(GROUP.right);
  else if (action === 'show_right') show(['system']);
}
$('#mode-toggle').addEventListener('click', e => { e.preventDefault(); setStyle(style === 'floating' ? 'panels' : 'floating'); });
wide.addEventListener('change', applyStyle);
applyStyle();
windows.restore();

/** A delete / approve / post that ORION prepared and is holding for the owner's "confirm" (or a click here). */
function confirmCard(m) {
  $('#mk-confirm')?.remove();
  const answer = ok => () => { send({ type: 'marketing_confirm', id: m.id, ok }); };
  const card = h('section', { id: 'mk-confirm', class: `confirm-card ${m.action}`, role: 'alertdialog', 'aria-label': 'Confirm marketing action' },
    h('b', null, 'CONFIRM'), h('p', null, `ORION is ready to ${m.what}.`),
    h('ul', null, (m.posts || []).map(p => h('li', null, p.label)), m.total > (m.posts || []).length ? h('li', null, `and ${m.total - m.posts.length} more`) : null),
    h('small', null, 'Say “confirm” or “cancel”, or use the buttons. Nothing has been changed yet.'),
    h('div', { class: 'btns' },
      h('button', { type: 'button', class: `btn ${m.action === 'delete' ? 'danger' : 'or'}`, onclick: answer(true) }, 'CONFIRM'),
      h('button', { type: 'button', class: 'btn', onclick: answer(false) }, 'CANCEL')));
  document.body.append(card);
  setTimeout(() => { if (card.isConnected) card.remove(); }, (m.seconds || 120) * 1000);
}

// ---- memory map: shown inside the 3D core (memorymap.js), never in a separate window -------------
function mindMap(action) {
  if (!core) { alertBox('Mind map', '3D core unavailable (WebGL), so the mind map cannot be shown.', true); return; }
  core.mindMap(action || 'open').catch(e => alertBox('Mind map', e.message || String(e), true));
}
$('#mind-open').addEventListener('click', e => { e.preventDefault(); mindMap('toggle'); });

// ---- layout: hide the side panels so the core can fill the window (remembered in this browser) -------------------
const layout = { left: false, right: false };   // true = that side's panels are hidden
try { Object.assign(layout, JSON.parse(localStorage.getItem('orion.layout') || '{}')); } catch { /* ignore */ }
let layoutAnimTimer = 0;
/** Columns animate their width (orion.css); while they move they clip their panels, which slide out/in. */
function setLayout(next, instant = false) {
  const changed = layout.left !== !!next.left || layout.right !== !!next.right;
  layout.left = !!next.left; layout.right = !!next.right;
  if (changed && !instant) {
    document.body.classList.add('layout-anim');
    clearTimeout(layoutAnimTimer);
    layoutAnimTimer = setTimeout(() => document.body.classList.remove('layout-anim'), 700);
  }
  document.body.classList.toggle('hide-left', layout.left);
  document.body.classList.toggle('hide-right', layout.right);
  for (const side of ['left', 'right']) {
    const b = $(`#toggle-${side}`), hidden = layout[side], key = side === 'left' ? '[' : ']';
    b.setAttribute('aria-expanded', String(!hidden));
    b.title = `${hidden ? 'Show' : 'Hide'} the ${side} panels (${key})`;
  }
  const full = layout.left && layout.right;
  $('#full-core').classList.toggle('on', full);
  $('#full-core').textContent = full ? 'Panels' : 'Full core';
  try { localStorage.setItem('orion.layout', JSON.stringify(layout)); } catch { /* private mode */ }
}
/** Hub event `hud_layout` {action}: full | panels | hide_left | show_left | hide_right | show_right | toggle. */
function layoutAction(action) {
  const full = layout.left && layout.right;
  const acts = {
    full: { left: true, right: true }, panels: { left: false, right: false },
    toggle: { left: !full, right: !full },
    hide_left: { ...layout, left: true }, show_left: { ...layout, left: false },
    hide_right: { ...layout, right: true }, show_right: { ...layout, right: false },
  };
  if (action === 'coding_window') codeLink.open();
  else if (action === 'marketing_window') studio.open();
  else if (action === 'production_window') production.open();
  else if (action === 'review_window') openReview('/');
  else if (action === 'business_window') windows.open('business');
  else if (action === 'settings_window') settingsWin?.open();
  else if (action === 'close_windows') windows.closeAll();
  else if (action === 'floating_windows' || action === 'classic_panels') setStyle(action === 'classic_panels' ? 'panels' : 'floating');
  else if (floating()) floatAction(action);
  else if (acts[action]) setLayout(acts[action]);
}
/** One side from a key or an edge arrow: the panels' column, or that side's windows in the floating style. */
function toggleSide(side) {
  const hidden = floating() ? !GROUP[side].some(windows.isOpen) : layout[side];
  layoutAction((hidden ? 'show_' : 'hide_') + side);
}
on.hud_layout = m => layoutAction(m.action);
$('#toggle-left').addEventListener('click', () => toggleSide('left'));
$('#toggle-right').addEventListener('click', () => toggleSide('right'));
$('#full-core').addEventListener('click', e => { e.preventDefault(); layoutAction('toggle'); });
addEventListener('keydown', e => {
  if (typing() || e.ctrlKey || e.altKey || e.metaKey || document.querySelector('dialog[open]')) return;
  if (e.key === '[') toggleSide('left');
  else if (e.key === ']') toggleSide('right');
  else if (e.key === '\\') layoutAction('toggle');
});
// The dock (NET / state line / DISK, image tray, voice bar) floats over the bottom of the core.
new ResizeObserver(() => $('.centre').style.setProperty('--dock-h', `${$('#dock').offsetHeight}px`)).observe($('#dock'));
// The remembered layout applies without animation when the HUD loads.
document.body.classList.add('layout-instant');
setLayout(layout, true);
requestAnimationFrame(() => requestAnimationFrame(() => document.body.classList.remove('layout-instant')));
// Old bookmarks of /mindmap.html ask this window to open the map instead of showing a second page.
let hudChannel = null;   // kept in a variable: an unreferenced channel can be garbage-collected and go deaf
try { hudChannel = new BroadcastChannel('orion-hud'); hudChannel.onmessage = e => { if (e.data?.mindMap) mindMap(e.data.mindMap); }; } catch { /* unsupported */ }

refresh();
if (remote) $('#handsfree').hidden = true;
if (remote) $('#mirror').hidden = true;             // the camera is this PC's; a phone has no body to mirror with
let trainer = null;
$('#voice-train-open').addEventListener('click', () => {
  if (!voice) return;
  trainer ??= voiceTraining({ voice, $, alertBox });
  trainer.open();
});
if (remote) $('#voice-train-open').hidden = true;   // training uses the PC microphone
document.addEventListener('visibilitychange', () => {
  if (!document.hidden) connect();
  else { voice?.cancelCapture(); access.clear(); }
});
window.addEventListener('online', connect);
connect();
