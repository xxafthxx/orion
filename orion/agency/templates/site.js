/* The motion of a generated site (assets/site.js). No library, no network; about 9 KB.
   Everything here is an enhancement: with scripts off, or for a visitor who asked for less motion, every section is
   simply there. The markup says what it wants with data attributes; sections.css and motion.css draw it.

     data-rv="up|fade|left|right|zoom|clip|words"   comes into view once (data-rv-each: its children, one after another)
     data-count                                      a figure counts up to the value written in it
     data-p="view|pin"                               --p runs 0 to 1 as it crosses the screen / while it is pinned
     .mq                                             a ribbon that runs for ever (pauses under the pointer)
     data-slider, data-tabs, data-lightbox, data-story, data-follow, data-tilt, data-spot, data-magnet, data-compare */
(() => {
  window.__orion = 1;                                   /* the page's head waits for this before it trusts the entrances */
  const root = document.documentElement, $ = (s, e = document) => [...e.querySelectorAll(s)];
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches, fine = matchMedia('(hover: hover) and (pointer: fine)').matches;
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v));

  /* ---- the header: tightens once the page has moved, and shows how far down the page you are */
  const top = document.querySelector('.top'), bar = document.querySelector('.progress i'), up = document.querySelector('.totop');
  const onScroll = () => {
    const y = scrollY, h = root.scrollHeight - innerHeight;
    if (top) top.classList.toggle('scrolled', y > 24);
    if (bar) bar.style.transform = `scaleX(${h > 0 ? clamp(y / h) : 0})`;
    if (up) up.classList.toggle('on', y > innerHeight * 1.2);
  };
  if (up) up.addEventListener('click', () => scrollTo({ top: 0, behavior: calm ? 'auto' : 'smooth' }));

  /* ---- the name across the footer is set as large as fits its line, whatever the name and the typeface */
  const fit = () => $('.foot-word').forEach(el => { el.style.fontSize = ''; const w = el.clientWidth, need = el.scrollWidth;
    if (need > w + 1) el.style.fontSize = Math.floor(parseFloat(getComputedStyle(el).fontSize) * w / need) + 'px'; });
  fit(); if (document.fonts && document.fonts.ready) document.fonts.ready.then(fit); addEventListener('resize', fit);

  /* ---- words of a heading, wrapped so each can rise on its own (text nodes only: an <em> inside stays an <em>) */
  const split = el => {
    let n = 0;
    const walk = node => [...node.childNodes].forEach(c => {
      if (c.nodeType === 3) {
        const f = document.createDocumentFragment();
        c.textContent.split(/(\s+)/).forEach(w => {
          if (!w.trim()) return f.append(w);
          const o = document.createElement('span'), i = document.createElement('span');
          o.className = 'w'; i.textContent = w; i.style.setProperty('--i', n++); o.append(i); f.append(o);
        });
        c.replaceWith(f);
      } else if (c.nodeType === 1 && !c.classList.contains('w')) walk(c);
    });
    el.setAttribute('aria-label', el.textContent.trim()); walk(el);
  };

  /* ---- figures count up to what is written, and end as exactly what is written */
  const count = el => {
    const full = el.textContent, m = full.match(/\d[\d\s.,  ]*/);
    if (!m || calm) return;
    const digits = m[0].replace(/\D/g, ''), goal = +digits, sep = (m[0].match(/[\s.,  ]/) || [''])[0];
    if (!goal || digits.length > 7) return;
    const fmt = v => sep ? String(v).replace(/\B(?=(\d{3})+(?!\d))/g, sep) : String(v);
    const t0 = performance.now(), ms = 1400;
    el.style.minWidth = el.getBoundingClientRect().width + 'px';
    const step = t => { const k = clamp((t - t0) / ms), e = 1 - Math.pow(1 - k, 4);
      el.textContent = full.replace(m[0], fmt(Math.round(goal * e)) + (/\s$/.test(m[0]) ? ' ' : ''));
      if (k < 1) requestAnimationFrame(step); else { el.textContent = full; el.style.minWidth = ''; } };
    requestAnimationFrame(step);
  };

  /* ---- coming into view */
  $('[data-rv="words"]').forEach(split);
  $('[data-rv-each]').forEach(g => [...g.children].forEach((c, i) => { c.style.setProperty('--i', i % 12); if (!c.dataset.rv) c.dataset.rv = g.dataset.rvEach || 'up'; }));
  /* "done" a moment after "in": from then on the element's own hover transitions apply, not the entrance's */
  const seen = el => { el.classList.add('in'); if (el.dataset.count !== undefined) count(el);
    setTimeout(() => el.classList.add('done'), 1700 + (parseInt(el.style.getPropertyValue('--i')) || 0) * 70); };
  if ('IntersectionObserver' in window && !calm) {
    const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { seen(e.target); io.unobserve(e.target); } }),
      { rootMargin: '0px 0px -8% 0px', threshold: 0.08 });
    $('[data-rv], [data-count]').forEach(el => io.observe(el));
  } else $('[data-rv], [data-count]').forEach(el => el.classList.add('in', 'done'));

  /* ---- scroll-linked: --p from 0 to 1. "view": while the element crosses the screen. "pin": while its tall
     wrapper holds a pinned child in place. Only what is near the screen is measured, once per frame. */
  const linked = $('[data-p]');
  let ticking = false;
  const measure = () => {
    ticking = false;
    const vh = innerHeight;
    for (const el of linked) {
      const r = el.getBoundingClientRect();
      if (r.bottom < -vh || r.top > vh * 2) continue;
      const p = el.dataset.p === 'pin' ? clamp(-r.top / Math.max(1, r.height - vh)) : clamp((vh - r.top) / (vh + r.height));
      el.style.setProperty('--p', p.toFixed(4));
      if (el.dataset.track !== undefined) {              /* a row moved sideways by exactly its own overflow */
        const row = el.querySelector('[data-row]');
        if (row) el.style.setProperty('--shift', -Math.max(0, row.scrollWidth - row.parentElement.clientWidth) * p + 'px');
      }
    }
  };
  const tick = () => { onScroll(); if (!ticking && linked.length && !calm) { ticking = true; requestAnimationFrame(measure); } };
  addEventListener('scroll', tick, { passive: true }); addEventListener('resize', tick); tick();

  /* ---- ribbons: the row is repeated until it is twice as wide as its window, then slides by one copy for ever */
  $('.mq').forEach(mq => {
    const track = mq.querySelector('.mq-track');
    if (!track || calm) return mq.classList.add('still');
    const one = [...track.children], w = track.scrollWidth;
    if (!w) return;
    let copies = Math.ceil((mq.clientWidth * 2) / w) + 1;
    while (copies-- > 0) one.forEach(c => { const k = c.cloneNode(true); k.setAttribute('aria-hidden', 'true'); $('a, button', k).forEach(a => a.tabIndex = -1); track.append(k); });
    track.style.setProperty('--mq-w', w + 'px');
    track.style.setProperty('--mq-t', Math.max(12, w / (+mq.dataset.speed || 60)) + 's');
    mq.classList.add('run');
  });

  /* ---- sliders: a scroll-snap row with arrows, dots, dragging and (if asked) a slow turn of its own */
  $('[data-slider]').forEach(box => {
    const row = box.querySelector('[data-row]'); if (!row) return;
    const items = [...row.children], prev = box.querySelector('[data-prev]'), next = box.querySelector('[data-next]'), dots = box.querySelector('[data-dots]'), num = box.querySelector('[data-num]');
    const at = () => { const x = row.scrollLeft + row.clientWidth / 2; let best = 0, d = 1e9;
      items.forEach((it, i) => { const c = it.offsetLeft - row.offsetLeft + it.offsetWidth / 2, k = Math.abs(c - x); if (k < d) { d = k; best = i; } }); return best; };
    const go = i => { const it = items[(i + items.length) % items.length];
      row.scrollTo({ left: it.offsetLeft - row.offsetLeft - (row.clientWidth - it.offsetWidth) / 2 * (box.dataset.slider === 'center' ? 1 : 0), behavior: calm ? 'auto' : 'smooth' }); };
    if (dots) items.forEach((_, i) => { const b = document.createElement('button'); b.type = 'button'; b.setAttribute('aria-label', String(i + 1)); b.addEventListener('click', () => go(i)); dots.append(b); });
    const mark = () => { const i = at(); if (dots) [...dots.children].forEach((b, k) => b.classList.toggle('on', k === i));
      if (num) num.textContent = `${i + 1} / ${items.length}`;
      if (prev) prev.disabled = row.scrollLeft < 4 && !box.dataset.loop; if (next) next.disabled = row.scrollLeft > row.scrollWidth - row.clientWidth - 4 && !box.dataset.loop;
      items.forEach((it, k) => it.classList.toggle('on', k === i)); };
    if (prev) prev.addEventListener('click', () => go(at() - 1)); if (next) next.addEventListener('click', () => go(at() + 1));
    let t; row.addEventListener('scroll', () => { clearTimeout(t); t = setTimeout(mark, 60); }, { passive: true }); mark();
    if (fine) { let down = null;                          /* drag with the mouse, as a finger would */
      row.addEventListener('pointerdown', e => { if (e.pointerType === 'mouse') down = { x: e.clientX, s: row.scrollLeft, moved: false }; });
      addEventListener('pointermove', e => { if (!down) return; const dx = e.clientX - down.x; if (Math.abs(dx) > 4) { down.moved = true; row.classList.add('drag'); row.scrollLeft = down.s - dx; } });
      addEventListener('pointerup', () => { if (down && down.moved) { row.classList.remove('drag'); go(at()); } down = null; });
      row.addEventListener('click', e => { if (row.classList.contains('drag')) e.preventDefault(); }, true); }
    if (box.dataset.auto && !calm) { let hold = false; ['pointerenter', 'focusin', 'touchstart'].forEach(ev => box.addEventListener(ev, () => hold = true, { passive: true }));
      box.addEventListener('pointerleave', () => hold = false);
      setInterval(() => { if (!hold && !document.hidden && box.getBoundingClientRect().top < innerHeight && box.getBoundingClientRect().bottom > 0) go(at() + 1 >= items.length ? 0 : at() + 1); }, +box.dataset.auto * 1000 || 5000); }
  });

  /* ---- tabs (arrow keys move between them) */
  $('[data-tabs]').forEach(box => {
    const tabs = $('[role=tab]', box), panels = $('[role=tabpanel]', box);
    const pick = (i, focus) => { tabs.forEach((t, k) => { t.setAttribute('aria-selected', k === i); t.tabIndex = k === i ? 0 : -1; }); panels.forEach((p, k) => p.hidden = k !== i); if (focus) tabs[i].focus(); };
    tabs.forEach((t, i) => { t.addEventListener('click', () => pick(i));
      if (box.dataset.tabs === 'hover' && fine) t.addEventListener('pointerenter', () => pick(i));
      t.addEventListener('keydown', e => { const d = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key]; if (d) { e.preventDefault(); pick((i + d + tabs.length) % tabs.length, true); } }); });
    pick(0);
  });

  /* ---- a story told beside one picture: the step nearest the middle of the screen is the one shown */
  $('[data-story]').forEach(box => {
    const steps = $('[data-step]', box), shots = $('[data-shot]', box);
    const show = i => { box.dataset.active = i; steps.forEach((s, k) => s.classList.toggle('on', k === i)); shots.forEach((s, k) => s.classList.toggle('on', k === i)); };
    if (!('IntersectionObserver' in window)) return show(0);
    const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) show(steps.indexOf(e.target)); }), { rootMargin: '-45% 0px -45% 0px' });
    steps.forEach(s => io.observe(s)); show(0);
  });

  /* ---- pictures open large, with arrows and Esc */
  const boxes = $('[data-lightbox]');
  if (boxes.length && 'showModal' in HTMLDialogElement.prototype) {
    const dlg = document.createElement('dialog'); dlg.className = 'lightbox';
    dlg.innerHTML = '<button type="button" data-x aria-label="Close">×</button><button type="button" data-prev aria-label="Previous">‹</button><img alt="" src="data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw=="><button type="button" data-next aria-label="Next">›</button>';
    document.body.append(dlg);
    const big = dlg.querySelector('img'); let set = [], i = 0;
    const show = k => { i = (k + set.length) % set.length; big.src = set[i].currentSrc || set[i].src; big.alt = set[i].alt; };
    boxes.forEach(b => { const imgs = $('img', b); imgs.forEach((im, k) => { im.tabIndex = 0; im.setAttribute('role', 'button');
      const open = () => { set = imgs; show(k); dlg.showModal(); };
      im.addEventListener('click', e => { if (!e.target.closest('.drag')) open(); }); im.addEventListener('keydown', e => { if (e.key === 'Enter') open(); }); }); });
    dlg.addEventListener('click', e => { if (e.target === dlg || e.target.dataset.x !== undefined) dlg.close(); else if (e.target.dataset.prev !== undefined) show(i - 1); else if (e.target.dataset.next !== undefined) show(i + 1); });
    dlg.addEventListener('keydown', e => { if (e.key === 'ArrowLeft') show(i - 1); if (e.key === 'ArrowRight') show(i + 1); });
  }

  /* ---- before and after under one handle */
  $('[data-compare]').forEach(box => { const r = box.querySelector('input[type=range]'); if (r) { const set = () => box.style.setProperty('--pos', r.value + '%'); r.addEventListener('input', set); set(); } });

  /* ---- the opening's photographs take turns */
  $('[data-turns]').forEach(box => { const shots = [...box.children]; if (shots.length < 2 || calm) return; let i = 0;
    setInterval(() => { if (document.hidden) return; shots[i].classList.remove('on'); i = (i + 1) % shots.length; shots[i].classList.add('on'); }, +box.dataset.turns * 1000 || 5200); });

  /* ---- only where there is a pointer to follow */
  if (fine && !calm) {
    $('[data-spot]').forEach(el => el.addEventListener('pointermove', e => { const r = el.getBoundingClientRect(); el.style.setProperty('--mx', e.clientX - r.left + 'px'); el.style.setProperty('--my', e.clientY - r.top + 'px'); }));
    $('[data-tilt]').forEach(el => { const max = +el.dataset.tilt || 6;
      el.addEventListener('pointermove', e => { const r = el.getBoundingClientRect(), x = (e.clientX - r.left) / r.width - .5, y = (e.clientY - r.top) / r.height - .5;
        el.style.transform = `perspective(900px) rotateY(${x * max}deg) rotateX(${-y * max}deg) translateZ(0)`; });
      el.addEventListener('pointerleave', () => { el.style.transform = ''; }); });
    $('[data-magnet]').forEach(el => { el.addEventListener('pointermove', e => { const r = el.getBoundingClientRect();
        el.style.transform = `translate(${(e.clientX - r.left - r.width / 2) * .22}px, ${(e.clientY - r.top - r.height / 2) * .3}px)`; });
      el.addEventListener('pointerleave', () => { el.style.transform = ''; }); });
    $('[data-follow]').forEach(box => { const pic = box.querySelector('[data-pic]'); if (!pic) return; const im = pic.querySelector('img');
      $('[data-src]', box).forEach(row => { row.addEventListener('pointerenter', () => { if (row.dataset.src) { im.src = row.dataset.src; pic.classList.add('on'); } else pic.classList.remove('on'); }); });
      box.addEventListener('pointerleave', () => pic.classList.remove('on'));
      box.addEventListener('pointermove', e => { const r = box.getBoundingClientRect(); pic.style.setProperty('--fx', e.clientX - r.left + 'px'); pic.style.setProperty('--fy', e.clientY - r.top + 'px'); }); });
  }
})();
