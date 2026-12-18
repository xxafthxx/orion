// Production: watch a week of posts being made. The planner's steps arrive as `mk_gen` events
// (orion/marketing/live.py): the week's plan, topics, each post's text as the language model writes it, each picture
// rendered, each reel drawn frame by frame. Every step carries a plain sentence (`say`) shown as the caption; with
// NARRATE on, ORION also speaks the main ones. Everything made here is a draft for the owner's approval.
const CHANNELS = { facebook_page: 'FACEBOOK', linkedin: 'LINKEDIN', instagram: 'INSTAGRAM', youtube: 'YOUTUBE' };
const chan = c => CHANNELS[c] || String(c || '').replace(/_/g, ' ').toUpperCase();

export function createProduction({ h, send, windows, review }) {
  let ui = null, plan = null, cells = new Map(), current = null, narrate = false, running = false, captions = [], frame = null, shown = '';
  const key = (i, c) => `${i}:${c}`;
  const cell = (i, c) => { const k = key(i, c); if (!cells.has(k)) cells.set(k, { i, channel: c, status: 'wait', text: '' }); return cells.get(k); };

  const win = windows.define('production', { title: 'Production', pill: 'PRODUCTION', build, width: 900, height: 660, minWidth: 420, minHeight: 380, onOpen: () => render() });

  function build(body) {
    ui = { title: h('b'), progress: h('span'),
      narrate: h('button', { type: 'button', class: 'btn', title: 'ORION describes each step aloud while the week is made',
        onclick: () => send({ type: 'narrate', on: !narrate }) }, 'NARRATE'),
      slots: h('div', { class: 'pd-slots' }), kicker: h('small'), topic: h('h3'), text: h('pre', { class: 'pd-text' }), tags: h('p', { class: 'pd-tags' }),
      bay: h('div', { class: 'pd-bay' }), bar: h('i'), barLabel: h('span'), caption: h('p', { class: 'pd-caption', 'aria-live': 'polite' }),
      log: h('div', { class: 'pd-log' }), btns: h('div', { class: 'btns' }) };
    body.append(h('div', { class: 'pd-head' }, ui.title, ui.progress, ui.narrate),
      h('div', { class: 'pd-main' }, ui.slots,
        h('div', { class: 'pd-script' }, ui.kicker, ui.topic, ui.text, ui.tags),
        h('div', { class: 'pd-render' }, ui.bay, h('div', { class: 'pd-bar' }, ui.bar), ui.barLabel)),
      ui.caption, ui.log, ui.btns);
  }

  // ---- drawing ----------------------------------------------------------------------------------------------
  function renderSlots() {
    if (!plan) { ui.slots.replaceChildren(h('p', { class: 'empty' }, 'No week in production. Say “draft a week of posts”, or press DRAFT A WEEK in the Marketing studio.')); return; }
    ui.slots.replaceChildren(...plan.slots.map(s => h('button', { type: 'button', class: `pd-slot ${current?.i === s.i ? 'on' : ''}`,
      onclick: () => { const c = plan.channels.map(ch => cells.get(key(s.i, ch))).filter(Boolean).pop(); if (c) { current = c; shown = ''; render(); } } },
      h('small', null, `${s.when} · ${s.kind}`), h('b', null, s.topic || s.angle || 'Topic to be chosen'),
      h('span', null, plan.channels.map(ch => h('em', { class: cells.get(key(s.i, ch))?.status || 'wait', title: `${chan(ch)}: ${cells.get(key(s.i, ch))?.status || 'waiting'}` }, chan(ch)))))));
  }
  function renderScript() {
    const c = current, s = plan?.slots[c?.i];
    ui.kicker.textContent = c ? `${chan(c.channel)} · ${s?.kind || ''} · ${s?.when || ''}`.toUpperCase() : '';
    ui.topic.textContent = c ? (s?.topic || '') : '';
    ui.text.textContent = c?.text || '';
    ui.text.classList.toggle('typing', c?.status === 'writing');
    ui.tags.textContent = c?.hashtags || '';
    if (c?.status === 'writing') ui.text.scrollTop = ui.text.scrollHeight;
  }
  function renderBay() {
    const c = current;
    const want = !c ? 'none' : c.status === 'rendering' ? `frames:${c.i}:${c.channel}` : c.media ? `${c.media}:${c.postId}` : 'none';
    if (want !== shown) {
      shown = want;
      let node = h('p', { class: 'empty' }, c?.status === 'writing' ? 'The visual is made after the text.' : c?.status === 'fail' ? 'The visual failed; a fallback picture was attached.' : 'Waiting.');
      if (want.startsWith('frames')) node = h('img', { class: 'pd-frame', alt: 'The visual being rendered' });
      else if (c?.media === 'video') { node = h('video', { src: `/api/marketing/media/${c.postId}`, loop: '', playsinline: '', controls: '', 'aria-label': 'The finished reel' }); node.muted = true; node.volume = 0; if (windows.isOpen('production')) node.play().catch(() => {}); }
      else if (c?.media) node = h('img', { src: `/api/marketing/media/${c.postId}`, alt: 'The finished picture' });
      ui.bay.replaceChildren(node);
      ui.bay.className = `pd-bay ${c?.status || ''}`;
    }
    const rendering = c?.status === 'rendering';
    const img = ui.bay.querySelector('.pd-frame');
    if (img && frame?.img) img.src = frame.img;
    ui.bar.style.width = rendering && frame ? `${Math.round(100 * frame.i / frame.n)}%` : c?.media ? '100%' : '0%';
    ui.barLabel.textContent = rendering ? (frame ? `FRAME ${frame.i} / ${frame.n}` : `RENDERING ${String(c.label || '').toUpperCase()}`) : c?.media ? `${c.media === 'video' ? 'REEL' : 'PICTURE'} READY` : '';
  }
  function renderHead() {
    const all = [...cells.values()], done = all.filter(c => c.status === 'done' || c.status === 'fail').length, total = plan ? plan.slots.length * plan.channels.length : 0;
    ui.title.textContent = plan ? `${String(plan.name || plan.brand).toUpperCase()} · ${plan.week}` : 'STANDING BY';
    ui.progress.textContent = plan ? `${done} of ${total} drafts${running ? '' : ' · finished'}` : '';
    ui.narrate.classList.toggle('on', narrate); ui.narrate.classList.toggle('or', narrate);
    ui.narrate.setAttribute('aria-pressed', String(narrate));
    ui.caption.textContent = captions[captions.length - 1]?.text || '';
    ui.log.replaceChildren(...captions.slice(-5, -1).map(c => h('div', { class: 'fl' }, h('time', null, c.ts), h('span', { title: c.text }, c.text))));
    ui.btns.replaceChildren(...(plan && !running ? [h('button', { type: 'button', class: 'btn or', onclick: () => review(`/brand/${plan.brand}`) }, 'REVIEW THE DRAFTS')] : []));
    windows.setState('production', running ? 'live' : plan ? 'ok' : '');
    windows.setMeta('production', running ? 'IN PRODUCTION' : plan ? 'WEEK READY' : 'IDLE');
  }
  function render() {
    if (!ui || !windows.isOpen('production')) { windows.setState('production', running ? 'live' : plan ? 'ok' : ''); return; }
    renderHead(); renderSlots(); renderScript(); renderBay();
  }

  // ---- events ----------------------------------------------------------------------------------------------
  function apply(m) {
    if (m.say) { captions.push({ ts: m.ts || '', text: m.say }); if (captions.length > 40) captions.shift(); }
    const c = m.i != null && m.channel ? cell(m.i, m.channel) : null;
    switch (m.ev) {
      case 'narrate': narrate = !!m.on; break;
      case 'plan': plan = { brand: m.brand, name: m.name, week: m.week, channels: m.channels || [], slots: (m.slots || []).map(s => ({ ...s })) };
        cells = new Map(); current = null; frame = null; shown = ''; running = true; captions = captions.slice(-1); break;
      case 'topics': (m.topics || []).forEach((t, i) => { if (plan?.slots[i]) plan.slots[i].topic = t; }); break;
      case 'write_start': c.status = 'writing'; c.text = ''; current = c; frame = null; if (plan?.slots[m.i] && m.topic) plan.slots[m.i].topic = m.topic; break;
      case 'delta': if (c.status === 'writing') c.text = m.text; break;
      case 'written': Object.assign(c, { status: 'written', text: m.text, hashtags: m.hashtags, postId: m.post_id }); break;
      case 'visual_start': Object.assign(c, { status: 'rendering', label: m.label, postId: m.post_id }); current = c; frame = null; break;
      case 'frame': frame = { i: m.i, n: m.n, img: m.img }; break;
      case 'visual_done': Object.assign(c, { status: 'done', media: m.media, postId: m.post_id }); break;
      case 'visual_failed': c.status = 'fail'; break;
      case 'post_done': if (c.status !== 'fail') c.status = 'done'; break;
      case 'done': case 'error': running = false; break;
    }
  }

  return {
    /** Hub `mk_gen`. Text deltas and frames touch only their own part of the window, so nothing flickers. */
    event(m) {
      apply(m);
      if (m.ev === 'plan' && innerWidth > 900) windows.open('production');
      if (!ui || !windows.isOpen('production')) { windows.setState('production', running ? 'live' : plan ? 'ok' : ''); return; }
      if (m.ev === 'delta') renderScript(); else if (m.ev === 'frame') renderBay(); else render();
    },
    /** `hello`: catch up with a job that is running (or the last finished one). */
    hello(snap) {
      plan = null; cells = new Map(); current = null; frame = null; shown = ''; captions = []; running = false;
      narrate = !!snap?.narrate;
      for (const m of snap?.events || []) apply(m);
      running = !!snap?.running;
      render();
    },
    open: () => windows.open('production'),
  };
}
