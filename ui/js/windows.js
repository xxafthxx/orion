// Floating HUD windows: glass panes that unfold from the core, stay tied to it by a strand, and can be dragged,
// resized and closed. Each window remembers its place and whether it was open (localStorage `orion.win.<id>`).
const SVG = 'http://www.w3.org/2000/svg';
const MARGIN = 8;

export function createWindows({ layer, anchor, dock, h }) {
  const wins = new Map();
  let z = 1, raf = 0;
  const strands = document.createElementNS(SVG, 'svg');
  strands.setAttribute('class', 'win-strands');
  layer.append(strands);

  const load = id => { try { return JSON.parse(localStorage.getItem(`orion.win.${id}`) || '{}'); } catch { return {}; } };
  const save = w => { try { localStorage.setItem(`orion.win.${w.id}`, JSON.stringify({ ...w.geo, open: w.wantOpen })); } catch { /* private mode */ } };
  const narrow = () => innerWidth <= 900;   // phones and the tiled HUD: windows become one sheet (orion.css)
  const coreCentre = () => { const r = anchor.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2, r }; };

  function clamp(w) {
    const g = w.geo;
    g.w = Math.max(w.min.w, Math.min(g.w, innerWidth - 2 * MARGIN));
    g.h = Math.max(w.min.h, Math.min(g.h, innerHeight - 2 * MARGIN));
    g.x = Math.max(MARGIN, Math.min(g.x, innerWidth - g.w - MARGIN));
    g.y = Math.max(MARGIN, Math.min(g.y, innerHeight - g.h - MARGIN));
  }
  function place(w) {
    clamp(w);
    Object.assign(w.el.style, { left: `${w.geo.x}px`, top: `${w.geo.y}px`, width: `${w.geo.w}px`, height: `${w.geo.h}px` });
  }
  function front(w) { w.el.style.zIndex = String(++z); }

  /** Pointer drag on `handle`; `apply(dx, dy, start)` changes the window's geometry from where the drag began. */
  function drag(w, handle, apply) {
    handle.addEventListener('pointerdown', e => {
      if (e.button || e.target.closest('button,input,a') || narrow()) return;
      e.preventDefault(); front(w);
      const start = { ...w.geo, px: e.clientX, py: e.clientY };
      const move = ev => { apply(ev.clientX - start.px, ev.clientY - start.py, start); place(w); };
      const up = () => { for (const [type, fn] of [['pointermove', move], ['pointerup', up], ['pointercancel', up]]) removeEventListener(type, fn); save(w); };
      // Listening on the window (not the handle) keeps the drag alive when the pointer outruns the pane.
      addEventListener('pointermove', move); addEventListener('pointerup', up); addEventListener('pointercancel', up);
    });
  }

  /** Strands run every frame only while a window is open: the stage moves when side panels slide. */
  function tick() {
    raf = 0;
    const open = [...wins.values()].filter(w => w.open);
    if (!open.length) return;
    const c = coreCentre(), hide = narrow();
    for (const w of open) {
      const r = w.el.getBoundingClientRect();
      const x = Math.max(r.left, Math.min(c.x, r.right)), y = Math.max(r.top, Math.min(c.y, r.bottom));   // nearest edge point
      const inside = hide || (c.x > r.left && c.x < r.right && c.y > r.top && c.y < r.bottom);
      const bend = (x - c.x) * 0.5;
      w.strand.setAttribute('d', inside ? '' : `M${c.x.toFixed(1)} ${c.y.toFixed(1)} C${(c.x + bend).toFixed(1)} ${c.y.toFixed(1)} ${(x - bend).toFixed(1)} ${y.toFixed(1)} ${x.toFixed(1)} ${y.toFixed(1)}`);
    }
    raf = requestAnimationFrame(tick);
  }
  const run = () => { if (!raf) raf = requestAnimationFrame(tick); };

  /** Register a window. `build(body, win)` fills it once, the first time it opens. `x`/`y` give its first place
   *  (negative = measured from the right or bottom edge); `pill` adds a button for it to the dock. */
  function define(id, { title, build, width = 520, height = 560, minWidth = 340, minHeight = 260, x, y, defaultOpen = false,
    pill, pillId, onOpen, onClose }) {
    const meta = h('span', { class: 'meta' }), body = h('div', { class: 'win-body' });
    const grip = h('i', { class: 'win-grip', title: 'Drag to resize' });
    const head = h('header', { title: 'Drag to move' }, h('h2', null, title), meta,
      h('button', { type: 'button', class: 'win-x', title: 'Close', 'aria-label': `Close ${title}`, onclick: () => close(id) }, '×'));
    const el = h('section', { class: 'win', id: `win-${id}`, role: 'dialog', 'aria-label': title, hidden: '' }, head, body, grip);
    const strand = document.createElementNS(SVG, 'path');
    const saved = load(id);
    const w = { id, el, body, meta, strand, built: false, build, open: false, available: true, onOpen, onClose,
      wantOpen: saved.open ?? defaultOpen, first: { x, y },
      min: { w: minWidth, h: minHeight }, geo: { x: saved.x, y: saved.y, w: saved.w || width, h: saved.h || height } };
    layer.append(el); strands.append(strand);
    if (pill && dock) {
      w.pill = h('button', { type: 'button', class: 'win-pill', id: pillId || `open-${id}`, title: `Show or hide ${title}`,
        'aria-pressed': 'false', onclick: () => (w.open ? close(id) : open(id)) }, pill);
      dock.append(w.pill);
    }
    el.addEventListener('pointerdown', () => front(w), true);
    drag(w, head, (dx, dy, s) => { w.geo.x = s.x + dx; w.geo.y = s.y + dy; });
    drag(w, grip, (dx, dy, s) => { w.geo.w = s.w + dx; w.geo.h = s.h + dy; });
    wins.set(id, w);
    return w;
  }
  const mark = w => { w.pill?.classList.toggle('on', w.open); w.pill?.setAttribute('aria-pressed', String(w.open)); };

  function open(id) {
    const w = wins.get(id);
    if (!w?.available) return null;
    if (!w.built) { w.built = true; w.build?.(w.body, w); }
    if (w.open) { front(w); return w; }
    const c = coreCentre();
    if (!Number.isFinite(w.geo.x)) {
      const f = w.first;
      if (Number.isFinite(f.x)) {             // a given first place; its height shrinks to what the screen leaves below it
        w.geo.x = f.x >= 0 ? f.x : innerWidth - w.geo.w + f.x;
        w.geo.y = f.y >= 0 ? f.y : innerHeight - w.geo.h + f.y;
        w.geo.h = Math.min(w.geo.h, Math.max(w.min.h, innerHeight - w.geo.y - 2 * MARGIN));
      } else {                                // otherwise at the right edge, clear of the core where there is room
        w.geo.x = Math.max(c.x + 60, innerWidth - w.geo.w - 24); w.geo.y = c.r.top + 24;
        w.geo.h = Math.min(w.geo.h, Math.max(w.min.h, c.r.height - 48));
      }
    }
    w.open = w.wantOpen = true; w.el.hidden = false; w.el.classList.remove('out');
    place(w); front(w); mark(w);
    // It unfolds from the core: start small at the core's centre, then fly to its place.
    w.el.style.setProperty('--from-x', `${(c.x - (w.geo.x + w.geo.w / 2)).toFixed(0)}px`);
    w.el.style.setProperty('--from-y', `${(c.y - (w.geo.y + w.geo.h / 2)).toFixed(0)}px`);
    w.el.classList.remove('in'); void w.el.offsetWidth; w.el.classList.add('in');
    save(w); run(); w.onOpen?.(w);
    return w;
  }

  /** `remember: false` puts a window away without forgetting that the owner had it open (screen style changes). */
  function close(id, remember = true) {
    const w = wins.get(id);
    if (!w?.open) return;
    w.open = false; w.el.classList.remove('in'); w.el.classList.add('out'); w.strand.setAttribute('d', ''); mark(w);
    for (const media of w.el.querySelectorAll('video, audio')) media.pause();   // a closed window must fall silent
    setTimeout(() => { if (!w.open) w.el.hidden = true; }, 240);
    if (remember) { w.wantOpen = false; save(w); w.onClose?.(w); }
  }

  addEventListener('resize', () => { for (const w of wins.values()) if (w.open) place(w); });

  return {
    define, open, close,
    toggle: id => (wins.get(id)?.open ? close(id) : open(id)),
    isOpen: id => !!wins.get(id)?.open,
    closeAll: () => { for (const id of wins.keys()) close(id); },
    /** Reopen what was open when the page last closed (call once, after every window is defined). */
    restore: () => { for (const w of wins.values()) if (w.wantOpen && w.available) open(w.id); },
    /** Windows that only exist in one screen style: unavailable ones are put away and their pills hidden. */
    setAvailable(ids, on) {
      for (const id of ids) {
        const w = wins.get(id); if (!w) continue;
        w.available = on;
        if (w.pill) w.pill.hidden = !on;
        if (!on) close(id, false); else if (w.wantOpen) open(id);
      }
    },
    setMeta(id, text) { const w = wins.get(id); if (w) w.meta.textContent = text; },
    /** Colour of a window's frame and strand: live (working) | ok | fail | '' (idle). */
    setState(id, state) {
      const w = wins.get(id); if (!w) return;
      for (const target of [w.el, w.strand]) { target.classList.remove('live', 'ok', 'fail'); if (state) target.classList.add(state); }
    },
  };
}
