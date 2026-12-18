// Marketing studio: the Marketing Agent's posts inside ORION, as a floating window: a three-week calendar, the lists
// (awaiting approval, queued, failed, posted) and a preview of the selected post with its picture or reel.
// Read-only by the owner's rule: ORION never approves or publishes. "Open for review" hands over to the agent's own
// dashboard. Data comes from GET /api/marketing/studio (orion/tools/marketing.py `studio`).
const TABS = [['approval', 'Approval', ['draft']], ['queued', 'Queued', ['approved', 'scheduled', 'posting']],
  ['failed', 'Failed', ['failed']], ['posted', 'Posted', ['posted']]];
const DAYS = ['MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT', 'SUN'];
const iso = d => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

export function createMarketingStudio({ h, send, windows, review }) {
  let ui = null, data = null, selected = null, tab = null, loading = false, again = false;

  windows.define('marketing', { title: 'Marketing studio', pill: 'MARKETING', pillId: 'market-open', build, width: 800, height: 680, minWidth: 420, minHeight: 360, onOpen: load });

  function build(body) {
    ui = { top: h('div', { class: 'ms-top' }), cal: h('div', { class: 'ms-cal' }), tabs: h('div', { class: 'ms-tabs' }),
      list: h('div', { class: 'ms-list' }), detail: h('div', { class: 'ms-detail' }) };
    body.append(ui.top, ui.cal, h('div', { class: 'ms-main' }, h('div', { class: 'ms-side' }, ui.tabs, ui.list), ui.detail),
      h('p', { class: 'ms-note' }, 'Approving and editing happen in the Review window, by your own click. Nothing is published without it.'));
    ui.list.append(h('p', { class: 'empty' }, 'Reading the marketing queue…'));
  }

  async function load() {
    if (loading) { again = true; return; }
    loading = true;
    try {
      const r = await fetch('/api/marketing/studio', { credentials: 'same-origin', cache: 'no-store' });
      if (!r.ok) throw new Error(`The marketing data could not be read (${r.status}).`);
      data = await r.json();
      render();
    } catch (e) {
      if (ui && !data) ui.list.replaceChildren(h('p', { class: 'empty' }, e.message || String(e)));
    } finally {
      loading = false;
      if (again) { again = false; load(); }
    }
  }

  const postsIn = statuses => (data?.posts || []).filter(p => statuses.includes(p.status));
  const tabOf = p => TABS.find(t => t[2].includes(p.status))?.[0];
  const reviewPost = p => () => review(`/post/${p.id}`);
  function select(p) { selected = p.id; tab = tabOf(p) || tab; render(); }

  function media(p, cls) {
    if (!p.has_media) return h('div', { class: `${cls} none` }, 'NO PICTURE');
    const url = `/api/marketing/media/${p.id}`;
    if (p.media !== 'video') return h('img', { class: cls, src: url, alt: `Picture for the ${p.kind} post`, loading: 'lazy' });
    return cls === 'ms-thumb' ? h('div', { class: `${cls} reel` }, 'REEL')
      : h('video', { class: cls, src: url, controls: '', preload: 'metadata', playsinline: '', 'aria-label': `Reel for the ${p.kind} post` });
  }

  function render() {
    if (!ui || !data) return;
    const c = data.counts || {}, posts = data.posts || [];
    windows.setState('marketing', c.failed ? 'fail' : c.draft ? 'live' : '');
    windows.setMeta('marketing', data.running ? 'AGENT ONLINE' : 'AGENT OFFLINE');
    if (!posts.some(p => p.id === selected)) {      // first look: what needs the owner most
      const first = postsIn(['draft'])[0] || postsIn(['failed'])[0] || postsIn(['approved', 'scheduled', 'posting']).pop() || posts[0];
      selected = first?.id ?? null; tab = first ? tabOf(first) : 'approval';
    }
    const stat = (n, label, cls = '') => h('div', { class: cls }, h('b', null, String(n ?? 0)), h('span', null, label));
    ui.top.replaceChildren(
      h('div', { class: 'counts' }, stat(c.draft, 'DRAFTS', c.draft ? 'warn' : ''), stat((c.scheduled ?? 0) + (c.approved ?? 0), 'QUEUED'),
        stat(c.failed, 'FAILED', c.failed ? 'bad' : ''), stat(data.posted_last_7_days, 'POSTED 7D')),
      h('div', { class: 'btns' },
        h('button', { type: 'button', class: 'btn', onclick: load }, 'REFRESH'),
        h('button', { type: 'button', class: 'btn', onclick: () => review('/') }, 'REVIEW'),
        h('button', { type: 'button', class: 'btn or', title: 'The agent writes drafts only; nothing is published without your approval',
          onclick: () => send({ type: 'marketing_generate' }) }, 'DRAFT A WEEK'),
        !data.running && h('button', { type: 'button', class: 'btn or', onclick: () => send({ type: 'user_text', text: 'Start the marketing agent.', source: 'text' }) }, 'START AGENT')));

    // Calendar: last week, this week, next week; a chip per post on the day it went out or is due.
    const [y, m, d] = String(data.week_start).split('-').map(Number), byDay = new Map();
    for (const p of posts) if (p.day) byDay.set(p.day, [...(byDay.get(p.day) || []), p]);
    const cells = DAYS.map(name => h('b', { class: 'ms-dow' }, name));
    for (let i = -7; i < 14; i++) {
      const date = new Date(y, m - 1, d + i), key = iso(date);
      const chips = (byDay.get(key) || []).sort((a, b) => a.time.localeCompare(b.time)).map(p => h('button', {
        type: 'button', class: `ms-chip ${p.status} ${p.id === selected ? 'on' : ''}`, title: `${p.time} · ${p.status} · ${p.topic}`,
        onclick: () => select(p) }, `${p.time} ${p.media === 'video' ? 'reel' : p.kind}`));
      cells.push(h('div', { class: `ms-day ${key === data.today ? 'today' : ''} ${key < data.today ? 'past' : ''}` },
        h('i', null, date.getDate() === 1 || i === -7 ? date.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }) : String(date.getDate())), chips));
    }
    ui.cal.replaceChildren(...cells);

    ui.tabs.replaceChildren(...TABS.map(([id, label, statuses]) => h('button', { type: 'button', class: `cl-tab ${id === tab ? 'on' : ''}`,
      onclick: () => { tab = id; render(); } }, `${label} ${postsIn(statuses).length}`)));
    const rows = postsIn(TABS.find(t => t[0] === tab)[2]);
    ui.list.replaceChildren(...(rows.length ? rows.map(p => h('button', { type: 'button', class: `ms-row ${p.id === selected ? 'on' : ''}`, onclick: () => select(p) },
      media(p, 'ms-thumb'), h('span', null, h('b', null, p.topic), h('small', null, `${p.media === 'video' ? 'reel' : p.kind} · ${p.when}`))))
      : [h('p', { class: 'empty' }, tab === 'approval' ? 'Nothing is waiting for your approval.' : tab === 'failed' ? 'No failed posts.' : tab === 'queued' ? 'Nothing is queued to go out.' : 'Nothing was posted in the last 45 days.')]));

    const p = posts.find(x => x.id === selected);
    ui.detail.replaceChildren(...(p ? [
      media(p, 'ms-media'),
      h('div', { class: 'ms-head' }, h('span', { class: `tag ms-${p.status}` }, p.status), h('small', null, `${p.media === 'video' ? 'reel' : p.kind} · ${p.brand} · ${p.when}`)),
      h('h3', null, p.topic),
      h('pre', { class: 'ms-text' }, [p.text, p.hashtags].filter(Boolean).join('\n\n')),
      p.error && h('p', { class: 'ms-error' }, p.error),
      h('div', { class: 'btns' },
        p.status !== 'posted' && h('button', { type: 'button', class: 'btn or', title: 'Opens this post in the Review window, where you edit and approve it', onclick: reviewPost(p) }, 'OPEN FOR REVIEW'),
        p.status === 'posted' && h('button', { type: 'button', class: 'btn', onclick: reviewPost(p) }, 'OPEN IN REVIEW'),
        p.post_url && h('button', { type: 'button', class: 'btn', onclick: () => send({ type: 'open', target: p.post_url }) }, 'VIEW ON FACEBOOK')),
    ] : [h('p', { class: 'empty' }, 'No posts yet. Ask ORION to draft a week of posts.')]));
  }

  return {
    open: () => windows.open('marketing'),
    toggle: () => windows.toggle('marketing'),
    /** The queue changed (hub `marketing` event): refresh if the window is showing. */
    changed: () => { if (windows.isOpen('marketing')) load(); },
  };
}
