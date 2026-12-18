// Settings window: the microphone, how ORION talks and listens, which models think, the client details, and the
// keys in .env. Everything except the microphone is checked and stored by the service (orion/settings.py) through
// /api/settings, which answers only to this PC's own HUD window. A stored key is never sent here: the window
// shows "set" or "not set" and can replace or remove it.
//
// The microphone choice lives in this browser (localStorage `orion.mic`: the device id and its name), because a
// device id means something only to the browser that issued it.
const MIC_KEY = 'orion.mic';

export function savedMic() {
  try { const m = JSON.parse(localStorage.getItem(MIC_KEY) || 'null'); return m && m.id ? { id: String(m.id), label: String(m.label || '') } : null; }
  catch { return null; }
}
function rememberMic(dev) {
  try { if (dev) localStorage.setItem(MIC_KEY, JSON.stringify(dev)); else localStorage.removeItem(MIC_KEY); } catch { /* private mode */ }
}

export function createSettings({ h, windows, voice, alertBox, setHint, ask, info }) {
  let ui = null, snap = null, raf = 0, loading = false;
  const dirty = new Map(), controls = new Map();
  const win = windows.define('settings', { title: 'Settings', pill: 'SETTINGS', pillId: 'settings-pill', build, width: 600, height: 760,
    minWidth: 380, minHeight: 320, onOpen: opened, onClose: () => cancelAnimationFrame(raf) });

  function build(body) {
    ui = {
      mic: h('select', { id: 'st-mic', 'aria-label': 'Microphone' }), micNote: h('small', { class: 'st-help', id: 'st-mic-note' }),
      bar: h('i'), chips: { sound: h('span', null, 'SOUND'), speech: h('span', null, 'SPEECH'), mine: h('span', null, 'YOUR VOICE') },
      groups: h('div', { class: 'st-groups' }), keys: h('div', { class: 'st-keys' }),
      status: h('p', { class: 'st-status', id: 'st-status', role: 'status' }),
      save: h('button', { type: 'button', class: 'btn or', id: 'st-save', disabled: '', onclick: save }, 'SAVE CHANGES'),
      revert: h('button', { type: 'button', class: 'btn dim', id: 'st-revert', disabled: '', onclick: () => { dirty.clear(); render(); say(''); } }, 'UNDO EDITS'),
      restart: h('button', { type: 'button', class: 'btn', id: 'st-restart', hidden: '', title: 'ORION restarts itself and reloads this window',
        onclick: () => ask('Restart yourself.') }, 'RESTART ORION'),
    };
    ui.mic.addEventListener('change', chooseMic);
    const micBox = h('section', { class: 'st-group', id: 'st-g-mic' },
      h('h3', null, 'Microphone'), h('p', { class: 'st-about' }, 'Which microphone ORION listens through. Speak: the bar should move and SPEECH should light up.'),
      h('label', { class: 'st-field' }, h('span', { class: 'st-label' }, 'Listen through'), ui.mic, ui.micNote),
      h('div', { class: 'st-meter', id: 'st-meter', role: 'meter', 'aria-label': 'Microphone level', 'aria-valuemin': '0', 'aria-valuemax': '100' }, ui.bar),
      h('div', { class: 'st-chips', id: 'st-heard' }, ui.chips.sound, ui.chips.speech, ui.chips.mine));
    body.append(h('div', { class: 'st-body', id: 'st-body' }, micBox, ui.groups,
      h('section', { class: 'st-group', id: 'st-g-keys' }, h('h3', null, 'Keys and passwords'),
        h('p', { class: 'st-about' }, 'Stored in the .env file on this PC. A saved value is never shown again: you can replace it or remove it.'), ui.keys)),
      h('footer', { class: 'st-foot' }, ui.status, h('div', { class: 'btns' }, ui.save, ui.revert, ui.restart)));
  }

  const say = (text, cls = '') => { ui.status.textContent = text; ui.status.className = `st-status ${cls}`; };

  async function call(path, body) {
    const r = await fetch(path, body === undefined ? { credentials: 'same-origin', cache: 'no-store' }
      : { method: 'POST', credentials: 'same-origin', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    let data = {};
    try { data = await r.json(); } catch { /* an empty or broken answer is reported below */ }
    if (!r.ok) throw new Error(data.error || `The service refused this (${r.status}).`);
    return data;
  }

  async function opened() {
    meter(); mics();
    if (dirty.size || loading) return;              // keep what is being edited
    loading = true;
    try { snap = await call('/api/settings'); render(); if (!ui.status.textContent) say(''); }
    catch (e) { ui.groups.replaceChildren(h('p', { class: 'empty' }, e.message)); }
    finally { loading = false; }
  }

  // ---- microphone -------------------------------------------------------------------------------------
  async function mics() {
    const v = voice();
    if (!v || !ui) return;
    // Device names are given to a page only once the microphone has been opened.
    try { await v.ensureMic(); } catch { ui.micNote.textContent = 'The microphone could not be opened, so its devices cannot be listed.'; return; }
    const list = await v.devices(), now = v.microphone, want = now.wanted;
    const options = [h('option', { value: '' }, 'System default')];
    for (const d of list) options.push(h('option', { value: d.id }, d.label));
    if (want && !list.some(d => d.id === want.id)) options.push(h('option', { value: want.id }, `${want.label || 'Chosen microphone'} (not connected)`));
    ui.mic.replaceChildren(...options);
    ui.mic.value = want ? want.id : '';
    ui.micNote.className = `st-help ${now.fallback ? 'warn' : ''}`;
    ui.micNote.textContent = now.fallback ? `“${want?.label || 'The chosen microphone'}” is not connected. Listening through “${now.label || 'the default microphone'}” until it is back.`
      : now.label ? `In use: ${now.label}` : '';
  }
  async function chooseMic() {
    const v = voice(), id = ui.mic.value, label = id ? ui.mic.selectedOptions[0].textContent : '';
    const dev = id ? { id, label } : null;
    try {
      const now = await v.setMicrophone(dev);
      rememberMic(dev);
      setHint(now?.fallback ? 'That microphone did not open; using the default one.' : `Listening through ${now?.label || 'the default microphone'}.`, 5000);
    } catch (e) { alertBox('Microphone', `That microphone could not be opened (${e?.message || e}). The previous one is still in use.`, true); }
    mics();
  }
  function meter() {
    cancelAnimationFrame(raf);
    const tick = () => {
      if (!windows.isOpen('settings')) return;
      raf = requestAnimationFrame(tick);
      const m = voice()?.meter?.() || { level: 0 };
      ui.bar.style.width = `${Math.round(m.level * 100)}%`;
      ui.bar.parentNode.setAttribute('aria-valuenow', String(Math.round(m.level * 100)));
      ui.chips.sound.classList.toggle('on', m.level > 0.04);
      ui.chips.speech.classList.toggle('on', !!m.speech); ui.chips.speech.hidden = !m.listener;
      ui.chips.mine.classList.toggle('on', !!m.mine && !!m.voiceprint); ui.chips.mine.hidden = !m.listener || !m.voiceprint;
    };
    tick();
  }

  // ---- settings ---------------------------------------------------------------------------------------
  function control(f) {
    const value = dirty.has(f.key) ? dirty.get(f.key) : f.value;
    let el;
    if (f.kind === 'choice') {
      el = h('select', null, (f.options || []).map(o => h('option', { value: o.value }, o.label)));
      el.value = value ?? '';
    } else if (f.kind === 'bool') {
      el = h('input', { type: 'checkbox' }); el.checked = !!value;
    } else if (f.kind === 'number') {
      el = h('input', { type: 'number', min: f.min, max: f.max, step: f.step, inputmode: 'decimal' }); el.value = value;
    } else {
      el = h('input', { type: 'text', maxlength: f.max_len, spellcheck: 'false', autocomplete: 'off' }); el.value = value ?? '';
    }
    el.dataset.key = f.key;
    const read = () => (f.kind === 'bool' ? el.checked : f.kind === 'number' ? (el.value.trim() === '' ? '' : Number(el.value)) : el.value);
    el.addEventListener(f.kind === 'bool' || f.kind === 'choice' ? 'change' : 'input', () => {
      const v = read();
      if (v === f.value || (f.kind === 'text' && String(v).trim() === f.value)) dirty.delete(f.key); else dirty.set(f.key, v);
      row.classList.toggle('dirty', dirty.has(f.key)); err.textContent = ''; buttons();
    });
    const err = h('small', { class: 'st-error', role: 'alert' });
    const row = h(f.kind === 'bool' ? 'label' : 'div', { class: `st-field ${f.kind} ${dirty.has(f.key) ? 'dirty' : ''}`, data: { field: f.key } },
      h('span', { class: 'st-label' }, f.label, h('em', { class: f.applies === 'restart' ? 'later' : '', title: f.applies === 'restart' ? 'Saved now, used after ORION restarts' : 'Takes effect as soon as it is saved' },
        f.applies === 'restart' ? 'AFTER RESTART' : 'AT ONCE')),
      h('span', { class: 'st-input' }, el, f.unit ? h('i', null, f.unit) : null),
      f.help ? h('small', { class: 'st-help' }, f.help) : null, err);
    controls.set(f.key, { row, err, el });
    return row;
  }
  function render() {
    if (!snap) return;
    controls.clear();
    ui.groups.replaceChildren(...snap.groups.map(g => h('section', { class: 'st-group', id: `st-g-${g.id}` },
      h('h3', null, g.title), g.about ? h('p', { class: 'st-about' }, g.about) : null, g.fields.map(control))));
    ui.keys.replaceChildren(...snap.secrets.map(secretRow));
    buttons();
  }
  function buttons() {
    ui.save.disabled = ui.revert.disabled = !dirty.size;
    ui.save.textContent = dirty.size > 1 ? `SAVE ${dirty.size} CHANGES` : 'SAVE CHANGES';
    const waiting = snap?.restart || [];
    ui.restart.hidden = !waiting.length;
    win.meta.textContent = dirty.size ? `${dirty.size} UNSAVED` : waiting.length ? 'RESTART TO FINISH' : '';
  }

  async function save() {
    if (!dirty.size) return;
    ui.save.disabled = true; say('Saving…');
    let r;
    try { r = await call('/api/settings', { changes: Object.fromEntries(dirty) }); }
    catch (e) { say(e.message, 'bad'); buttons(); return; }
    const fields = new Map(snap.groups.flatMap(g => g.fields).map(f => [f.key, f]));
    for (const s of r.saved || []) { fields.get(s.key).value = dirty.get(s.key); dirty.delete(s.key); }
    // What was sent and neither saved nor refused was already the stored value.
    for (const key of [...dirty.keys()]) if (!(key in (r.errors || {}))) dirty.delete(key);
    snap.restart = r.restart || [];
    render();
    for (const [key, text] of Object.entries(r.errors || {})) {
      const c = controls.get(key); if (c) { c.err.textContent = text; c.row.classList.add('bad'); }
    }
    const now = (r.saved || []).filter(s => s.applies !== 'restart'), later = (r.saved || []).filter(s => s.applies === 'restart');
    const notes = [...new Set((r.saved || []).map(s => s.note).filter(Boolean))];
    const parts = [];
    if (now.length) parts.push(`In effect now: ${now.map(s => s.label).join(', ')}.`);
    if (later.length) parts.push(`Saved, used after a restart: ${later.map(s => s.label).join(', ')}.`);
    if (notes.length) parts.push(notes.join(' '));
    const refused = Object.keys(r.errors || {}).length;
    if (refused) parts.push(`${refused} not saved: see the red note${refused > 1 ? 's' : ''} above.`);
    if (!parts.length) parts.push('Nothing needed saving.');
    say(parts.join(' '), refused ? 'bad' : 'ok');
  }

  // ---- keys ---------------------------------------------------------------------------------------------
  function secretRow(s) {
    const input = h('input', { type: 'password', placeholder: s.set ? 'Type a new value to replace it' : 'Type the value', autocomplete: 'new-password',
      spellcheck: 'false', maxlength: '512', 'aria-label': s.label });
    const state = h('em', { class: s.set ? 'set' : 'unset' }, s.set ? 'SET' : 'NOT SET'), err = h('small', { class: 'st-error', role: 'alert' });
    const send = async body => {
      err.textContent = '';
      try {
        const r = await call('/api/settings/secret', { name: s.name, ...body });
        s.set = r.set; input.value = '';             // the typed value does not stay on the screen
        row.replaceWith(secretRow(s));
        say(`${s.label}: ${r.set ? 'saved. In effect now.' : 'removed.'}`, 'ok');
      } catch (e) { err.textContent = e.message; }
    };
    let armed = 0;
    const remove = h('button', { type: 'button', class: 'btn dim', hidden: s.set ? null : '', onclick: () => {
      if (Date.now() - armed < 4000) { send({ clear: true }); return; }
      armed = Date.now(); remove.textContent = 'CLICK AGAIN TO REMOVE';
      setTimeout(() => { if (remove.isConnected) remove.textContent = 'REMOVE'; }, 4000);
    } }, 'REMOVE');
    const store = h('button', { type: 'button', class: 'btn or', onclick: () => { if (input.value.trim()) send({ value: input.value }); else err.textContent = 'Type the new value first.'; } }, s.set ? 'REPLACE' : 'SAVE');
    input.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); store.click(); } });
    const row = h('div', { class: 'st-field st-key', data: { secret: s.name } },
      h('span', { class: 'st-label' }, s.label, state), h('span', { class: 'st-input' }, input, store, remove),
      s.help ? h('small', { class: 'st-help' }, s.help) : null, err);
    return row;
  }

  return {
    open: () => windows.open('settings'),
    toggle: () => windows.toggle('settings'),
    micChanged: () => { if (ui && windows.isOpen('settings')) mics(); },
    get info() { return info?.(); },
  };
}
