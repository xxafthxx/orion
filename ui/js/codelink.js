// Coding link: the live exchange between ORION's local model and the coding engineer, as two lanes in a floating
// window. ORION's briefs, corrections and checks sit on the left; the engineer's words, tool calls, edits and
// command output on the right. Fed by `code_stream` events (orion/codestream.py); `hello` replays recent ones.
const ENGINEERS = { claude: ['CLAUDE CODE', 'CLOUD'], codex: ['CODEX', 'CLOUD'], local: ['LOCAL ENGINEER', 'ON THIS PC'] };
const CODING = new Set(['develop_orion', 'ask_claude_code', 'consult_expert']);
const STEERABLE = new Set(['develop_orion', 'ask_claude_code']);
const MAX_EVENTS = 400, STORE = 'orion.codelink';
const base = p => String(p || '').split(/[\\/]/).pop();

export function createCodeLink({ h, send, windows, localModel, autoOpen = true, onLive = () => {} }) {
  const streams = new Map(), dismissed = new Set();
  let current = null, ui = null;

  const win = windows.define('coding', {
    title: 'Coding link', pill: 'CODING', pillId: 'code-open', build, width: 580, height: 620, minWidth: 380, minHeight: 320,
    onOpen: () => render(),
    onClose: () => { for (const s of streams.values()) if (s.status === 'live') dismissed.add(s.id); },   // stay closed for this job
  });

  function build(body) {
    ui = {
      tabs: h('div', { class: 'cl-tabs' }),
      local: h('span'), engName: h('b'), engMeta: h('span'),
      log: h('div', { class: 'cl-log' }),
      files: h('div', { class: 'cl-files' }),
      input: h('input', { type: 'text', placeholder: 'Correction for the engineer…', spellcheck: 'false', 'aria-label': 'Correction for the engineer' }),
    };
    const act = action => () => current && send({ type: 'coding_control', action, task: current });
    ui.controls = h('form', { class: 'cl-controls', autocomplete: 'off', onsubmit: e => {
      e.preventDefault();
      const instruction = ui.input.value.trim();
      if (instruction && current && send({ type: 'coding_control', action: 'revise', task: current, instruction })) ui.input.value = '';
    } }, ui.input,
      h('button', { type: 'submit', class: 'btn or steer', title: 'Send this correction; the engineer restarts with the updated brief' }, 'REVISE'),
      h('button', { type: 'button', class: 'btn steer', onclick: act('pause') }, 'PAUSE'),
      h('button', { type: 'button', class: 'btn steer', onclick: act('resume') }, 'RESUME'),
      h('button', { type: 'button', class: 'btn dim', onclick: () => current && send({ type: 'cancel_task', task: current }) }, 'CANCEL'));
    body.append(ui.tabs,
      h('div', { class: 'cl-lanes' },
        h('div', { class: 'cl-lane orion' }, h('b', null, 'ORION'), ui.local),
        h('i', { class: 'cl-wire', 'aria-hidden': 'true' }),
        h('div', { class: 'cl-lane eng' }, ui.engName, ui.engMeta)),
      ui.log, ui.files, ui.controls);
  }

  function stream(id, meta = {}) {
    let s = streams.get(id);
    if (!s) {
      s = { id, label: 'coding', name: '', project: '', engineer: '', model: '', status: 'ended', events: [], files: [] };
      streams.set(id, s);
      while (streams.size > 4) streams.delete(streams.keys().next().value);
    }
    for (const k of ['label', 'name', 'project', 'engineer', 'model', 'status']) if (meta[k]) s[k] = meta[k];
    return s;
  }
  function add(s, ev) {
    s.events.push(ev);
    if (s.events.length > MAX_EVENTS) s.events.shift();
    if (ev.kind === 'edit' && ev.file && !s.files.includes(base(ev.file))) s.files.push(base(ev.file));
  }

  // ---- rendering --------------------------------------------------------------------------------------------
  /** Long text starts folded to a few lines with a button to show all of it. */
  function fold(node, text, lines) {
    if (text.split('\n').length <= lines && text.length <= lines * 110) return [node];
    node.classList.add('folded'); node.style.setProperty('--lines', String(lines));
    const more = h('button', { type: 'button', class: 'cl-more', onclick: () => { more.textContent = node.classList.toggle('folded') ? 'SHOW ALL' : 'SHOW LESS'; } }, 'SHOW ALL');
    return [node, more];
  }
  const pre = (text, lines) => fold(h('pre', { class: 'cl-text' }, text), text, lines);
  function diff(ev) {
    const rows = [];
    for (const [sign, text] of [['-', ev.removed], ['+', ev.added]])
      if (text) for (const line of text.split('\n')) rows.push(h('span', { class: sign === '-' ? 'del' : 'add' }, `${sign} ${line}\n`));
    if (!rows.length) return [];
    return fold(h('pre', { class: 'cl-text cl-diff' }, rows), `${ev.removed || ''}\n${ev.added || ''}`, 12);
  }
  function bubble(ev) {
    const cls = `cl-ev ${ev.lane === 'orion' ? 'orion' : 'eng'} k-${ev.kind}`;
    const tag = text => h('small', null, h('time', null, ev.ts || ''), ` ${text}`);
    switch (ev.kind) {
      case 'brief': return h('div', { class: cls }, tag(ev.to === 'correction' ? 'CORRECTION' : `BRIEF → ${String(ev.to || 'engineer').toUpperCase()}`), pre(ev.text, 7));
      case 'say': return h('div', { class: cls }, tag('REPORT'), pre(ev.text, 14));
      case 'edit': return h('div', { class: cls }, tag(`${ev.new ? 'NEW FILE' : 'EDIT'} · ${base(ev.file)}`), diff(ev));
      case 'output': return h('div', { class: `${cls} ${ev.ok === false ? 'bad' : ''}` }, tag(ev.ok === false ? 'OUTPUT · FAILED' : 'OUTPUT'), pre(ev.text || '(no output)', 8));
      case 'error': return h('div', { class: `${cls} bad` }, tag('PROBLEM'), pre(ev.text, 8));
      case 'end': return h('div', { class: `cl-ev orion k-note ${ev.ok ? 'good' : 'bad'}` }, h('time', null, ev.ts || ''), h('span', null, ev.text));
      default: return h('div', { class: cls }, h('time', null, ev.ts || ''), h('span', { title: ev.text }, ev.kind === 'tool' ? `▸ ${ev.text}` : ev.text));
    }
  }
  function append(ev) {
    const log = ui.log, stick = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
    log.querySelector('.empty')?.remove();
    log.append(bubble(ev));
    while (log.children.length > MAX_EVENTS) log.firstChild.remove();
    if (stick) log.scrollTop = log.scrollHeight;
  }
  function header(s) {
    const [name, where] = ENGINEERS[s?.engineer] || ['ENGINEER', ''];
    ui.local.textContent = `${localModel() || 'local model'} · ON THIS PC`;
    ui.engName.textContent = name;
    ui.engMeta.textContent = [s?.model, where].filter(Boolean).join(' · ') || 'not chosen yet';
    win.meta.textContent = s ? `${s.status === 'live' ? 'LIVE' : s.status === 'ok' ? 'DONE' : s.status === 'fail' ? 'FAILED' : 'ENDED'}${s.project ? ` · ${s.project.toUpperCase()}` : ''}` : 'IDLE';
    ui.files.replaceChildren(...(s?.files.length ? [h('b', null, 'FILES'), ...s.files.map(f => h('span', null, f))] : []));
    ui.controls.hidden = s?.status !== 'live';
    ui.controls.classList.toggle('no-steer', !STEERABLE.has(s?.name));
    ui.tabs.replaceChildren(...(streams.size > 1 ? [...streams.values()].map(t => h('button', {
      type: 'button', class: `cl-tab ${t.status} ${t.id === current ? 'on' : ''}`, title: t.label,
      onclick: () => { current = t.id; render(); } }, `${t.project || t.label} · ${t.id.slice(0, 4)}`)) : []));
  }
  /** Frame colour and the header link follow the jobs; returns whether the window is showing. */
  function sync() {
    const live = [...streams.values()].filter(s => s.status === 'live');
    const s = streams.get(current);
    windows.setState('coding', live.length ? 'live' : s?.status === 'ok' ? 'ok' : s?.status === 'fail' ? 'fail' : '');
    onLive(live.length);
    return !!ui && windows.isOpen('coding');
  }
  function render() {
    const s = streams.get(current);
    if (!sync()) return;
    header(s);
    ui.log.replaceChildren(...(s?.events.length ? s.events.map(bubble)
      : [h('p', { class: 'empty' }, 'No coding session yet. Ask ORION to have Claude or Codex build something and the whole exchange appears here, live.')]));
    ui.log.scrollTop = ui.log.scrollHeight;
  }

  // ---- kept across the reload that follows ORION restarting itself after self-development -----------------------
  function remember() {
    const s = streams.get(current);
    try { if (s) sessionStorage.setItem(STORE, JSON.stringify({ ...s, events: s.events.slice(-200) })); } catch { /* private mode or full */ }
  }
  function recall() {
    try {
      const s = JSON.parse(sessionStorage.getItem(STORE) || 'null');
      if (s?.id && !streams.has(s.id) && Array.isArray(s.events)) Object.assign(stream(s.id), s, { status: s.status === 'live' ? 'ended' : s.status });
    } catch { /* ignore */ }
  }
  addEventListener('pagehide', remember);

  return {
    /** `hello`: rebuild from the service's snapshot (plus the stream this page was showing before a reload). */
    hello(list) {
      streams.clear(); current = null;
      recall();
      for (const item of list || []) { const s = stream(item.id, item); s.events = []; s.files = []; for (const ev of item.events || []) add(s, ev); }
      const all = [...streams.values()];
      current = (all.filter(s => s.status === 'live').pop() || all.pop())?.id || null;
      render();
    },
    taskStart(m) {
      if (!CODING.has(m.name)) return;
      stream(m.id, { label: m.label, name: m.name, project: m.project, engineer: m.engineer, status: 'live' });
      current = m.id;
      if (autoOpen && innerWidth > 900 && !dismissed.has(m.id)) windows.open('coding');
      render();
    },
    identity(m) {
      const s = streams.get(m.id); if (!s) return;
      Object.assign(s, { project: m.project || s.project, engineer: m.engineer || s.engineer, model: m.model || s.model });
      if (ui && m.id === current && windows.isOpen('coding')) header(s);
    },
    event(m) {
      const s = stream(m.id);
      add(s, m);
      current ??= m.id;
      if (ui && m.id === current && windows.isOpen('coding')) { append(m); if (m.kind === 'edit') header(s); }
    },
    taskEnd(m) {
      const s = streams.get(m.id); if (!s) return;
      s.status = m.ok ? 'ok' : 'fail';
      const ev = { id: m.id, lane: 'orion', kind: 'end', ok: !!m.ok, ts: new Date().toTimeString().slice(0, 8),
        text: m.cancelled ? `Cancelled. ${m.summary || ''}` : m.ok ? 'Finished.' : `Stopped: ${m.summary || 'failed'}` };
      add(s, ev);
      if (m.id === current) remember();
      if (sync()) { if (m.id === current) append(ev); header(streams.get(current)); }   // no rebuild: bubbles would flash
    },
    open: () => windows.open('coding'),
    toggle: () => windows.toggle('coding'),
  };
}
