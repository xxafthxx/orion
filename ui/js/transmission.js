// Transmission: watch a post go out. When the Marketing Agent starts publishing something the owner approved, this
// window unfolds from the core, shows the picture or reel, types the text out as it is sent, walks the real steps
// (queued, transmitting, live or failed) and ends on the proof: the agent's screenshot and the link to the post.
// Fed by `publish` events (orion/scheduler.py `_publishing`, read from the agent's own log). ORION only watches.
const CHANNELS = { facebook_page: 'FACEBOOK PAGE', linkedin: 'LINKEDIN', instagram: 'INSTAGRAM', youtube: 'YOUTUBE' };
const STEPS = [['queued', 'QUEUED'], ['posting', 'TRANSMITTING'], ['posted', 'LIVE']];
const calm = matchMedia('(prefers-reduced-motion: reduce)');

export function createTransmission({ h, send, windows, core, review }) {
  let ui = null, now = null, typer = 0, typed = 0, closer = 0, selfOpened = false;

  const win = windows.define('publish', { title: 'Transmission', pill: 'PUBLISH', build, width: 640, height: 500, minWidth: 380, minHeight: 320 });
  win.el.addEventListener('pointerdown', () => { clearTimeout(closer); selfOpened = false; });   // touched: it stays

  function build(body) {
    ui = { target: h('b'), status: h('span'), rail: h('div', { class: 'tx-rail' }), view: h('div', { class: 'tx-view' }),
      topic: h('h3'), text: h('pre', { class: 'tx-text' }), log: h('div', { class: 'tx-log' }), btns: h('div', { class: 'btns' }) };
    body.append(h('div', { class: 'tx-head' }, ui.target, ui.status), ui.rail,
      h('div', { class: 'tx-main' }, ui.view, h('div', { class: 'tx-copy' }, ui.topic, ui.text, ui.btns)), ui.log);
    render();
  }

  const full = p => [p.text, p.hashtags].filter(Boolean).join('\n\n');
  function type() {
    clearInterval(typer);
    if (!now || !ui) return;
    const text = full(now.post), show = () => { ui.text.textContent = text.slice(0, typed); ui.text.classList.toggle('typing', typed < text.length); };
    if (now.stage !== 'posting' || calm.matches) { typed = now.stage === 'queued' ? 0 : text.length; show(); return; }
    show();
    typer = setInterval(() => { typed = Math.min(text.length, typed + 2); show(); if (typed >= text.length) clearInterval(typer); }, 28);
  }

  function render() {
    if (!ui) return;
    if (!now) {
      ui.target.textContent = 'NO TRANSMISSION'; ui.status.textContent = 'Posts you approve appear here while the agent sends them.';
      for (const el of [ui.rail, ui.view, ui.log, ui.btns]) el.replaceChildren(); delete ui.view.dataset.shown;
      ui.topic.textContent = ''; ui.text.textContent = ''; return;
    }
    const { post: p, stage } = now, failed = stage === 'failed', at = STEPS.findIndex(s => s[0] === (failed ? 'posting' : stage));
    ui.target.textContent = `→ ${CHANNELS[now.channel] || String(now.channel || 'channel').replace(/_/g, ' ').toUpperCase()}`;
    ui.status.textContent = { queued: 'Standing by for the runner', posting: 'Sending what you approved', posted: `Live since ${p.time || 'now'}`, failed: 'Not sent' }[stage];
    ui.rail.replaceChildren(...STEPS.map(([id, label], i) => h('div', {
      class: `tx-step ${i < at || stage === 'posted' ? 'done' : i === at ? (failed ? 'bad' : 'on') : ''}` },
      h('i'), h('span', null, failed && id === 'posted' ? 'FAILED' : label))));
    const proof = stage === 'posted' && now.has_shot, url = proof ? `/api/marketing/shot/${p.id}` : `/api/marketing/media/${p.id}`;
    ui.view.className = `tx-view ${stage}`;
    // The picture or reel is built once per post, not on every step, so a reel does not restart each time.
    if (ui.view.dataset.shown !== url) {
      ui.view.dataset.shown = url;
      let node = h('p', { class: 'empty' }, 'Text only');
      if (proof || (p.has_media && p.media !== 'video')) node = h('img', { src: url, alt: proof ? 'Screenshot of the published post' : 'Picture being posted' });
      else if (p.has_media) {
        node = h('video', { src: url, loop: '', playsinline: '', 'aria-label': 'Reel being posted' });
        node.muted = true;       // the property, not the attribute: an attribute set from script does not silence it
        node.volume = 0;
      }
      ui.view.replaceChildren(node, h('em'));
    }
    ui.view.querySelector('em').textContent = proof ? 'PROOF · AGENT SCREENSHOT' : p.media === 'video' ? 'REEL' : 'PICTURE';
    const reel = ui.view.querySelector('video');
    if (reel) {                  // silent loop only while it is being sent; afterwards it rests with its own controls
      reel.controls = stage === 'posted' || stage === 'failed';
      if (stage === 'posting') reel.play().catch(() => {}); else reel.pause();
    }
    ui.topic.textContent = p.topic;
    ui.log.replaceChildren(...(now.events || []).map(e => h('div', { class: `fl lv-${e.level === 'error' ? 'error' : e.level === 'warn' ? 'warn' : 'info'}` }, h('time', null, e.ts), h('span', { title: e.text }, e.text))));
    ui.btns.replaceChildren(
      p.post_url && h('button', { type: 'button', class: 'btn or', onclick: () => send({ type: 'open', target: p.post_url }) }, 'VIEW POST'),
      h('button', { type: 'button', class: 'btn', title: 'Opens this post in the Review window', onclick: () => review(`/post/${p.id}`) }, failed ? 'OPEN FOR REVIEW' : 'OPEN IN REVIEW'));
    type();
  }

  return {
    /** Hub `publish` {post, stage: queued | posting | posted | failed, channel, events[], has_shot}. */
    event(m) {
      if (!m?.post) return;
      const same = now?.post.id === m.post.id, node = `pub-${m.post.id}`;
      if (!same) typed = 0;
      if (!same || now.stage !== m.stage) {          // the core sends a satellite out for the post and pulls it back at the end
        if (m.stage === 'queued' || (m.stage === 'posting' && !(same && now.stage === 'queued'))) core?.nodeStart(node, 'publishing', m.post.topic, true);
        if (m.stage === 'posting') core?.nodeProgress(node, 'Transmitting');
        if (m.stage === 'posted' || m.stage === 'failed') core?.nodeEnd(node, m.stage === 'posted', m.post.error || '');
      }
      now = m;
      windows.setState('publish', m.stage === 'posted' ? 'ok' : m.stage === 'failed' ? 'fail' : 'live');
      windows.setMeta('publish', `POST ${m.post.id} · ${m.stage.toUpperCase()}`);
      clearTimeout(closer);
      if (!windows.isOpen('publish') && innerWidth > 900) { selfOpened = true; windows.open('publish'); }
      render();
      // A window that opened by itself folds back into the core a while after success; a failure stays up.
      if (m.stage === 'posted' && selfOpened) closer = setTimeout(() => { if (selfOpened) windows.close('publish', false); }, 45000);
    },
    open: () => windows.open('publish'),
  };
}
