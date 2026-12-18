"""Audit a website locally: measure it at desktop and phone size, and read the content a redesign needs.

Everything is measured in the visible research Chrome (no stealth; the phone size is DevTools' own device
emulation). There is no outside audit service and no credits: the timings come from the browser itself.
`inspect(page, url, out)` runs on the browser thread and returns {"facts", "content", "findings", "scores"}.
"""
from __future__ import annotations

import base64
import io
import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlparse

from .. import config

log = logging.getLogger(__name__)
DESKTOP = {"width": 1440, "height": 900, "deviceScaleFactor": 1, "mobile": False}
PHONE = {"width": 390, "height": 844, "deviceScaleFactor": 2, "mobile": True}

# A cookie or consent notice lies over the page in every picture and says nothing about the site itself, so it must
# not be in the pictures; but that a site greets its visitors with one, and how much of the screen it takes, is a fact
# about the site, so it is recorded first: what it says, how much of the first screen it covers, where it sits,
# whether it stops the page from scrolling. It is never answered: nothing is accepted on a visitor's behalf.
# Only boxes pinned over the page (fixed or sticky) count, found by what they are called or, failing that, by what
# a small pinned box with a button says. Returns [{box, fact}] for those not yet dealt with.
FIND_NOTICES = r"""() => {
  const html = document.documentElement, out = [], seen = new Set();
  const pinned = e => { for (let n = e, k = 0; n && n !== document.body && k < 4; n = n.parentElement, k++) {
      const p = getComputedStyle(n).position; if (p === 'fixed' || p === 'sticky') return n; } return null; };
  const add = (box, kind) => { if (!box || seen.has(box) || box.dataset.orionNotice) return; const r = box.getBoundingClientRect();
    if (r.width < 2 || r.height < 2 || getComputedStyle(box).display === 'none') return;
    seen.add(box); box.dataset.orionNotice = '1';
    const w = Math.max(0, Math.min(r.right, innerWidth) - Math.max(r.left, 0)), h = Math.max(0, Math.min(r.bottom, innerHeight) - Math.max(r.top, 0));
    const mid = (r.top + r.bottom) / 2;
    out.push({ box, fact: { kind, text: (box.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 220), covers: Math.round(100 * w * h / (innerWidth * innerHeight)),
      where: mid < innerHeight * 0.33 ? 'top' : mid > innerHeight * 0.67 ? 'bottom' : 'middle',
      locks: [html, document.body].some(e => e && getComputedStyle(e).overflowY === 'hidden') } }); };
  const named = '[id*="cookie" i], [class*="cookie" i], [id*="consent" i], [class*="consent" i], [id*="gdpr" i], [class*="gdpr" i], ' +
                '[id*="onetrust" i], [id*="cookiebot" i], [class*="cky-" i], [id*="usercentrics" i], [aria-label*="cookie" i]';
  document.querySelectorAll(named).forEach(e => { const box = pinned(e);
    if (box && (box.innerText || '').length < 2500 && !box.querySelector('nav, h1')) add(box, 'cookies'); });
  document.querySelectorAll('body > *, body > * > *').forEach(e => { const st = getComputedStyle(e), t = e.innerText || '';
    if ((st.position === 'fixed' || st.position === 'sticky') && t.length > 15 && t.length < 900 && !e.querySelector('nav, h1') &&
        /cookies?\b|бисквитк|consent/i.test(t) && e.querySelector('button, a, [role=button], input[type=button]')) add(e, 'cookies'); });
  // A pop-up that opens by itself over the first screen (an announcement, a newsletter box) and the dimmed sheet
  // behind it: the same treatment. Only pinned boxes that say they are dialogs or are named as pop-ups.
  const shown = e => { const st = getComputedStyle(e), r = e.getBoundingClientRect(); return st.display !== 'none' && st.visibility !== 'hidden' && +st.opacity > 0.05 && r.width > 40 && r.height > 20; };
  document.querySelectorAll('[role=dialog], [aria-modal=true], [class*="modal" i], [class*="popup" i], [class*="pop-up" i], [class*="lightbox" i], [class*="fancybox" i], [class*="newsletter" i]').forEach(e => {
    const st = getComputedStyle(e);
    if (st.position === 'fixed' && shown(e) && (e.innerText || '').trim().length > 3 && (e.innerText || '').length < 2500 && !e.querySelector('nav, h1')) add(e, 'popup'); });
  if (out.some(n => n.fact.kind === 'popup')) document.querySelectorAll('[class*="backdrop" i], [class*="overlay" i], [class*="modal-bg" i], [class*="mask" i]').forEach(e => {
    const st = getComputedStyle(e), r = e.getBoundingClientRect();
    if (st.position === 'fixed' && shown(e) && r.width >= innerWidth * 0.9 && r.height >= innerHeight * 0.9 && !(e.innerText || '').trim() && !e.dataset.orionNotice) {
      e.dataset.orionNotice = '1'; out.push({ box: e, fact: null }); } });
  return out;
}"""
# For the record, before anything is hidden: what notices are on the first screen (they stay in place for a picture).
NOTICES = "() => (" + FIND_NOTICES + ")().map(n => { delete n.box.dataset.orionNotice; return n.fact; }).filter(Boolean)"

# Let a page finish, and walk all of it, before anything is read or photographed. A visitor waits for the loading
# screen to lift, scrolls, and sees pictures arrive and sections fade in; a browser that grabs the page the moment
# it "loaded" sees an empty slider and blank boxes. In order: fonts; a loading screen, if one covers the page; the
# whole page from top to bottom a screen at a time (re-measured each step, because pages grow as they are scrolled),
# pausing at each step until the pictures there have arrived; back to the top; whatever is still animating in.
# Every wait has a limit, and `budget` (ms) limits the whole: a page that never settles is read as it is.
# Returns what happened, so the audit can say how much of the page it really saw.
SETTLE = r"""async (opt) => {
  const findNotices = %FIND%;
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const t0 = performance.now(), budget = (opt && opt.budget) || 14000, left = () => budget - (performance.now() - t0);
  const html = document.documentElement;
  try { await Promise.race([document.fonts.ready, sleep(2500)]); } catch (e) {}
  const veiled = () => { let n = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
    for (; n && n !== document.body && n !== html; n = n.parentElement) { const st = getComputedStyle(n), r = n.getBoundingClientRect();
      if ((st.position === 'fixed' || st.position === 'absolute') && r.width >= innerWidth * 0.9 && r.height >= innerHeight * 0.9 &&
          /pre-?load|loader|loading|splash|spinner/i.test((n.id || '') + ' ' + (typeof n.className === 'string' ? n.className : ''))) return true; }
    return false; };
  let veil = 0;
  for (; veil < 20 && veiled() && left() > 3000; veil++) await sleep(250);
  // Cookie and consent notices: recorded, then put out of sight (see NOTICES). Again at the end, for late ones.
  const noticed = [];
  const clear = () => { for (const n of findNotices()) { if (n.fact) noticed.push(n.fact); n.box.style.setProperty('display', 'none', 'important'); }
    if (noticed.length) [html, document.body].forEach(e => { if (e && getComputedStyle(e).overflowY === 'hidden') e.style.setProperty('overflow', 'auto', 'important'); }); };
  clear();
  document.querySelectorAll('img[loading="lazy"], iframe[loading="lazy"]').forEach(e => { e.loading = 'eager'; });
  // Some sites scroll a box inside the page instead of the page itself.
  const page = document.scrollingElement || html;
  let box = null;
  if (page.scrollHeight <= innerHeight + 4) box = [...document.querySelectorAll('main, div, section, article')].filter(e => {
      const st = getComputedStyle(e), r = e.getBoundingClientRect();
      return /auto|scroll/.test(st.overflowY) && e.scrollHeight > e.clientHeight + 200 && r.width >= innerWidth * 0.6 && r.height >= innerHeight * 0.6; })
    .sort((a, b) => b.scrollHeight - a.scrollHeight)[0] || null;
  const tall = () => box ? box.scrollHeight : Math.max(page.scrollHeight, document.body ? document.body.scrollHeight : 0);
  const view = () => box ? box.clientHeight : innerHeight;
  const at = () => box ? box.scrollTop : window.scrollY;
  const go = y => { if (box) box.scrollTop = y; else window.scrollTo(0, y); };
  const near = () => [...document.images].filter(i => { if (i.complete) return false; const r = i.getBoundingClientRect();
    return r.width > 0 && r.bottom > -300 && r.top < innerHeight + 700; }).length;
  const keep = html.style.scrollBehavior; html.style.scrollBehavior = 'auto';
  let y = 0, steps = 0;
  while (steps < 80 && left() > 2200) {
    go(y); steps++;
    await sleep(160);                                      // lazy loaders and reveal-on-scroll fire on the next frames
    for (let k = 0; k < 9 && near() && left() > 2200; k++) await sleep(140);
    const h = tall();
    if (y + view() >= h - 2) break;
    y = Math.min(y + Math.round(view() * 0.85), h - view());
  }
  const height = tall(), reached = Math.round(at() + view());
  for (let k = 0; k < 24 && left() > 1200 && [...document.images].some(i => !i.complete && i.getBoundingClientRect().width > 0); k++) await sleep(150);
  go(0); await sleep(350);
  clear();                                                 // a notice that slid in while the page was being walked
  const moving = () => (document.getAnimations ? document.getAnimations() : []).filter(a => { try {
      const t = a.effect && a.effect.getComputedTiming(), rest = t ? t.endTime - (a.currentTime || 0) : 0;
      return a.playState === 'running' && isFinite(rest) && rest > 0 && rest < 4000; } catch (e) { return false; } }).length;
  for (let k = 0; k < 14 && left() > 0 && (moving() || near()); k++) await sleep(180);
  html.style.scrollBehavior = keep;
  const imgs = [...document.images].filter(i => i.getBoundingClientRect().width > 0);
  return { height, reached, whole: reached >= height - 4, steps, veil: veil * 250, inner: !!box, notices: noticed, images: imgs.length,
           loaded: imgs.filter(i => i.complete && i.naturalWidth > 0).length, ms: Math.round(performance.now() - t0) };
}""".replace("%FIND%", FIND_NOTICES)

# Facts about the page as a visitor's browser sees it. No judgement here: `_checks` decides what is a problem.
PROBE = r"""async () => {
  const q = s => document.querySelector(s), qa = s => [...document.querySelectorAll(s)];
  const text = document.body ? document.body.innerText : '';
  const seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none' && +s.opacity > 0.05; };
  const observe = type => new Promise(done => { let out = [];
    try { new PerformanceObserver(l => { out = out.concat(l.getEntries()); }).observe({ type, buffered: true }); } catch (e) {}
    setTimeout(() => done(out), 350); });
  const [lcpE, clsE] = await Promise.all([observe('largest-contentful-paint'), observe('layout-shift')]);
  const nav = performance.getEntriesByType('navigation')[0] || {};
  const res = performance.getEntriesByType('resource');
  const bytes = res.reduce((a, r) => a + (r.transferSize || r.encodedBodySize || 0), 0) + (nav.transferSize || 0);
  const imgBytes = res.filter(r => r.initiatorType === 'img' || /\.(jpe?g|png|gif|webp|avif)(\?|$)/i.test(r.name))
      .reduce((a, r) => a + (r.transferSize || r.encodedBodySize || 0), 0);
  const years = [...text.matchAll(/(?:©|copyright|\(c\))\s*(?:\d{4}\s*[-–]\s*)?((?:19|20)\d{2})/gi)].map(m => +m[1]);
  const imgs = qa('img').filter(seen);
  const lum = c => { const [r, g, b] = c.map(v => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
    return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const rgb = s => { const m = s.match(/rgba?\(([^)]+)\)/); if (!m) return null;
    const p = m[1].split(/[ ,/]+/).map(parseFloat); return { c: p.slice(0, 3), a: p.length > 3 ? p[3] : 1 }; };
  const bgOf = e => { for (let n = e; n && n.nodeType === 1; n = n.parentElement) { const s = getComputedStyle(n);
      if (s.backgroundImage && s.backgroundImage !== 'none') return null;
      const c = rgb(s.backgroundColor); if (c && c.a > 0.9) return c.c; } return [255, 255, 255]; };
  let low = 0, sampled = 0, small = 0, chars = 0; const families = new Set();
  for (const e of qa('p, li, a, span, h1, h2, h3, h4, td, button, label').filter(seen).slice(0, 400)) {
    const own = [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent.trim()).join(' ');
    if (own.length < 12) continue;
    const s = getComputedStyle(e), size = parseFloat(s.fontSize);
    families.add(s.fontFamily.split(',')[0].replace(/["']/g, '').trim().toLowerCase());
    chars += own.length; if (size < 13) small += own.length;
    const fg = rgb(s.color), bg = bgOf(e); if (!fg || !bg) continue;
    const a = lum(fg.c), b = lum(bg), ratio = (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
    sampled++; if (ratio < (size >= 24 ? 3 : 4.5)) low++;
  }
  const taps = qa('a[href], button, input[type=submit], [role=button]').filter(seen)
      .filter(e => e.getBoundingClientRect().top < innerHeight * 4);
  const tiny = taps.filter(e => { const r = e.getBoundingClientRect(); return r.height < 32 || r.width < 32; });
  const ld = []; for (const s of qa('script[type="application/ld+json"]')) { try { const j = JSON.parse(s.textContent);
      (Array.isArray(j) ? j : (j['@graph'] || [j])).forEach(x => ld.push(x)); } catch (e) {} }
  const types = ld.flatMap(x => [].concat(x['@type'] || []));
  const top = text.slice(0, 2500);
  const phoneRe = /(?:\+|00)?\d[\d\s().-]{7,16}\d/g;
  const html = document.documentElement.outerHTML;
  return {
    title: document.title || '', description: ((q('meta[name=description]') || {}).content || '').trim(),
    lang: document.documentElement.lang || '', viewport: /device-width/i.test((q('meta[name=viewport]') || {}).content || ''),
    cutOff: qa('img, h1, h2, h3, p, a, button').filter(seen).filter(e => { const r = e.getBoundingClientRect();
      return r.top < innerHeight * 3 && r.left < innerWidth && r.right > innerWidth + 16 && r.width < 3000; }).length,
    generator: (q('meta[name=generator]') || {}).content || '',
    noindex: /noindex/i.test((q('meta[name=robots]') || {}).content || ''),
    og: !!q('meta[property="og:title"]'), ogImage: !!q('meta[property="og:image"]'),
    favicon: !!q('link[rel~=icon], link[rel="shortcut icon"]'),
    h1: qa('h1').length, h1text: ((q('h1') || {}).innerText || '').trim().slice(0, 160), h2: qa('h2').length,
    copyrightYear: years.length ? Math.max(...years) : null,
    layoutTables: qa('table table, td > table').length, oldTags: qa('font, center, marquee, frameset, frame').length,
    plugins: qa('object, embed').length,
    imgs: imgs.length, imgsNoAlt: imgs.filter(i => !i.alt).length,
    imgsBroken: imgs.filter(i => i.complete && i.naturalWidth === 0).length,
    imgsOversized: imgs.filter(i => i.naturalWidth > 1400 && i.naturalWidth > i.getBoundingClientRect().width * 2.2).length,
    cta: /book|quote|call (us|now|today)|get started|get in touch|contact us|send (us )?a message|request|schedule|appointment|order|enquir|inquir|запаз|обад|свърж|пишете ни|поръчай|оферта/i.test(top),
    telLinks: qa('a[href^="tel:"]').length, phoneInText: (text.match(phoneRe) || []).length > 0,
    mailLinks: qa('a[href^="mailto:"]').length, forms: qa('form').filter(f => f.querySelector('textarea, input[type=email], input[type=tel]')).length,
    reviews: /testimonial|review|what (our )?(clients|customers|patients) say|отзив|мнения/i.test(text) || types.some(t => /Review|AggregateRating/.test(t)),
    localSchema: types.some(t => /LocalBusiness|Dentist|Plumber|Restaurant|Store|Organization|ProfessionalService|MedicalBusiness|LegalService|Hotel|AutoRepair/.test(t)),
    analytics: /googletagmanager|google-analytics|gtag\(|fbq\(|plausible|matomo/i.test(html),
    map: !!q('iframe[src*="google.com/maps"], iframe[src*="openstreetmap"], a[href*="maps.app.goo"], a[href*="google.com/maps"]'),
    mixed: location.protocol === 'https:' ? qa('img[src^="http:"], script[src^="http:"], link[href^="http:"][rel=stylesheet]').length : 0,
    words: text.split(/\s+/).filter(Boolean).length,
    gambling: (text.match(/\b(casino|sportsbook|igaming|betting|slots?|jackpot|poker|baccarat|togel)\b/gi) || []).length,
    lowContrast: sampled ? low / sampled : 0, smallText: chars ? small / chars : 0, families: [...families].slice(0, 12),
    taps: taps.length, tinyTaps: tiny.length,
    overflow: document.documentElement.scrollWidth > innerWidth + 8, pageHeight: document.documentElement.scrollHeight,
    ttfb: Math.round(nav.responseStart || 0), dcl: Math.round(nav.domContentLoadedEventEnd || 0),
    load: Math.round(nav.loadEventEnd || 0), lcp: Math.round(lcpE.length ? lcpE[lcpE.length - 1].startTime : 0),
    cls: +clsE.filter(e => !e.hadRecentInput).reduce((a, e) => a + e.value, 0).toFixed(3),
    requests: res.length + 1, bytes, imgBytes,
  };
}"""

# The content a redesign is built from: only what is really on the site.
EXTRACT = r"""() => {
  const q = s => document.querySelector(s), qa = s => [...document.querySelectorAll(s)];
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const seen = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 1 && r.height > 1 && s.visibility !== 'hidden' && s.display !== 'none'; };
  const whole = document.body.innerText.length;
  const chrome = e => { const c = e.closest('header, nav, footer, aside, [role=navigation], [class*=cookie i], [id*=cookie i], [class*=consent i], [class*=menu i]');
    if (!c || c === document.body || c === document.documentElement) return false;
    // A real header, footer or menu is a small part of the page. A wrapper that merely has "menu" in its class is not one.
    return (/^(HEADER|NAV|FOOTER|ASIDE)$/.test(c.tagName) || c.getAttribute('role') === 'navigation') ? c.innerText.length < whole * 0.6 : c.innerText.length < 1200; };
  const abs = u => { try { return new URL(u, location.href).href; } catch (e) { return ''; } };
  const ld = []; for (const s of qa('script[type="application/ld+json"]')) { try { const j = JSON.parse(s.textContent);
      (Array.isArray(j) ? j : (j['@graph'] || [j])).forEach(x => ld.push(x)); } catch (e) {} }
  const biz = ld.find(x => x && (x.telephone || x.address || x.openingHours || x.openingHoursSpecification)) || {};
  const addr = biz.address && typeof biz.address === 'object'
      ? [biz.address.streetAddress, biz.address.addressLocality, biz.address.postalCode].filter(Boolean).join(', ')
      : clean(biz.address || (q('address') || {}).innerText || '');
  const rate = (ld.find(x => x && x.aggregateRating) || {}).aggregateRating || null;

  // Logo: an image in the header that says it is one, else the first small image up there.
  const head = q('header') || document.body;
  const himgs = [...head.querySelectorAll('img, svg')].filter(seen).filter(e => e.getBoundingClientRect().top < 260);
  const named = himgs.find(e => /logo|brand/i.test([e.id, e.className && e.className.baseVal || e.className, e.alt, e.src,
      e.parentElement.className, e.parentElement.id].join(' ')));
  const lg = named || himgs.find(e => e.tagName === 'IMG' && e.getBoundingClientRect().width < 420);
  const logo = lg && lg.tagName === 'IMG' ? { src: abs(lg.currentSrc || lg.src), w: lg.naturalWidth, h: lg.naturalHeight } : null;
  const icon = q('link[rel="apple-touch-icon"], link[rel~=icon][sizes="192x192"], link[rel~=icon]');

  // Brand colour candidates: what the site paints its buttons, links, header and accents with.
  const colors = [];
  const add = (c, w, role) => { if (c && !/rgba?\(0, 0, 0, 0\)|transparent|rgb\(0, 0, 238\)|rgb\(85, 26, 139\)/.test(c)) colors.push({ c, w, role }); };
  for (const e of qa('a, button, .btn, [class*=button i], input[type=submit], header, nav, footer, h1, h2, h3, [class*=hero i], [class*=banner i]').filter(seen).slice(0, 500)) {
    const s = getComputedStyle(e), r = e.getBoundingClientRect(), area = Math.sqrt(Math.max(1, r.width * r.height));
    const btn = /^(BUTTON|INPUT)$/.test(e.tagName) || /btn|button/i.test(e.className + '');
    add(s.backgroundColor, area * (btn ? 3 : 1), btn ? 'button' : e.tagName.toLowerCase());
    if (e.tagName === 'A' || /^H[1-3]$/.test(e.tagName)) add(s.color, 14, 'text');
    if (s.borderTopWidth !== '0px') add(s.borderTopColor, 6, 'border');
  }
  const theme = (q('meta[name=theme-color]') || {}).content; if (theme) colors.push({ c: theme, w: 500, role: 'theme' });

  const nav = [...new Set(qa('header a, nav a').filter(seen).map(a => clean(a.innerText)).filter(t => t.length > 1 && t.length < 26))].slice(0, 9);

  // Headings with the text under them.
  const sections = [];
  for (const h of qa('h1, h2, h3').filter(seen)) {
    if (chrome(h)) continue;
    const title = clean(h.innerText); if (title.length < 3 || title.length > 140) continue;
    let body = '', n = h.nextElementSibling, hops = 0;
    while (n && hops++ < 6 && !/^H[1-3]$/.test(n.tagName) && body.length < 700) { if (seen(n)) body += ' ' + n.innerText; n = n.nextElementSibling; }
    if (body.trim().length < 40) { let box = h.parentElement, up = 0;
      while (box && up++ < 5 && box.innerText.length < h.innerText.length + 80) box = box.parentElement;
      if (box && box !== document.body && box.innerText.length < 2600) body = box.innerText.replace(h.innerText, ''); }
    sections.push({ level: +h.tagName[1], title, text: clean(body).slice(0, 700) });
  }
  const paras = qa('p').filter(seen).filter(p => !chrome(p)).map(p => clean(p.innerText)).filter(t => t.length > 70).slice(0, 14);

  // Services: repeated cards with a small heading, and plain lists under a services heading.
  const cards = [];
  for (const h of qa('h2, h3, h4, h5').filter(seen)) {
    if (chrome(h)) continue;
    const box = h.parentElement, sibs = box && box.parentElement ? [...box.parentElement.children].filter(c => c.tagName === box.tagName) : [];
    if (sibs.length < 3 || sibs.length > 14) continue;
    const title = clean(h.innerText), p = box.querySelector('p'), img = box.querySelector('img');
    if (title.length > 2 && title.length < 60 && p && clean(p.innerText).length > 20) cards.push({ title, text: clean(p ? p.innerText : '').slice(0, 260),
      img: img ? abs(img.currentSrc || img.src) : '' });
  }
  const lists = [];
  for (const ul of qa('ul, ol')) {
    if (chrome(ul) || !seen(ul)) continue;
    const items = [...ul.children].map(li => clean(li.innerText)).filter(t => t.length > 2 && t.length < 70);
    if (items.length < 3 || items.length > 16) continue;
    let h = ul.previousElementSibling; while (h && !/^H[1-5]$/.test(h.tagName)) h = h.previousElementSibling;
    lists.push({ heading: clean(h ? h.innerText : ''), items });
  }

  // Photos worth reusing: big, real, not a logo or an icon.
  const images = [];
  for (const i of qa('img').filter(seen)) {
    const w = i.naturalWidth, hh = i.naturalHeight, src = abs(i.currentSrc || i.src);
    if (w < 560 || hh < 320 || !/^https?:/.test(src) || /\.(svg|gif)(\?|$)/i.test(src) || /logo|icon|sprite|badge|avatar|placeholder/i.test(src + ' ' + i.className)) continue;
    images.push({ src, w, h: hh, alt: clean(i.alt).slice(0, 120), y: Math.round(i.getBoundingClientRect().top + scrollY), inHeader: !!i.closest('header') });
  }
  for (const e of qa('section, div, header').filter(seen).slice(0, 300)) {
    const m = getComputedStyle(e).backgroundImage.match(/url\(["']?([^"')]+)["']?\)/), r = e.getBoundingClientRect();
    if (m && /^https?:/.test(abs(m[1])) && r.width > 700 && r.height > 280 && !/\.(svg|gif)(\?|$)/i.test(m[1]) && !/gradient|pattern|texture/i.test(m[1]))
      images.push({ src: abs(m[1]), w: Math.round(r.width), h: Math.round(r.height), alt: '', y: Math.round(r.top + scrollY), bg: true });
  }

  const quotes = [];
  for (const e of qa('blockquote, [class*=testimonial i], [class*=review i] p, [itemprop=reviewBody]').filter(seen)) {
    const t = clean(e.innerText); if (t.length < 50 || t.length > 420 || quotes.some(x => x.text.includes(t.slice(0, 40)))) continue;
    const who = e.querySelector('cite, footer, [class*=author i], [class*=name i]') || (e.nextElementSibling && e.nextElementSibling.innerText.length < 50 ? e.nextElementSibling : null);
    quotes.push({ text: t, author: clean(who ? who.innerText : '').slice(0, 50) });
  }

  const text = document.body.innerText;
  const mails = qa('a[href^="mailto:"]').map(a => decodeURIComponent(a.href.replace(/^mailto:/i, '').split('?')[0]).trim().toLowerCase())
      .concat((text.match(/[\w.+-]+@[\w-]+\.[\w.-]+[a-z]/gi) || []).map(s => s.toLowerCase()));
  const hours = (text.match(/[^\n]*\b(mon|tue|wed|thu|fri|sat|sun|пон|вт|ср|чет|пет|съб|нед)[a-zа-я]*\.?\s*[-–to ]+[^\n]{3,60}\d[^\n]*/gi) || []).map(clean).filter(t => t.length < 90).slice(0, 7);
  const pick = re => { const a = qa('a[href]').find(a => re.test(clean(a.innerText) + ' ' + a.getAttribute('href')) && new URL(a.href, location.href).host === location.host);
    return a ? abs(a.getAttribute('href')).split('#')[0] : ''; };
  return {
    siteName: clean((q('meta[property="og:site_name"]') || {}).content || biz.name || ''),
    title: document.title, lang: (document.documentElement.lang || '').slice(0, 2).toLowerCase(),
    cyrillic: (text.match(/[а-яА-Я]/g) || []).length > text.length * 0.2,
    logo, icon: icon ? abs(icon.getAttribute('href')) : '', colors, nav, sections, paras, cards: cards.slice(0, 14), lists: lists.slice(0, 6),
    images: images.slice(0, 30), quotes: quotes.slice(0, 4),
    phones: [...new Set(qa('a[href^="tel:"]').map(a => /\d{3}/.test(clean(a.innerText)) && clean(a.innerText).length < 22 ? clean(a.innerText) : decodeURIComponent(a.href.replace(/^tel:/i, '')))
        .concat((text.match(/(?:\+|\b0)\d[\d ().-]{8,15}\d\b/g) || []).map(clean).filter(t => { const n = t.replace(/\D/g, '').length; return n >= 10 && n <= 13; }))
        .concat(biz.telephone ? [biz.telephone] : []))].slice(0, 4),
    emails: [...new Set(mails)].slice(0, 6), address: clean(addr).slice(0, 160), hours,
    rating: rate && rate.ratingValue ? { value: String(rate.ratingValue), count: String(rate.reviewCount || rate.ratingCount || '') } : null,
    socials: [...new Set(qa('a[href]').map(a => a.href).filter(h => /facebook\.com|instagram\.com|linkedin\.com|youtube\.com|tiktok\.com|x\.com|twitter\.com/.test(h)))].slice(0, 6),
    navLinks: (() => { const out = [], got = new Set(), host = location.host;
      for (const a of qa('header a[href], nav a[href], [role=navigation] a[href], [class*=menu i] a[href], [class*=nav i] a[href]')) {
        if (a.closest('footer')) continue;
        let u; try { u = new URL(a.getAttribute('href'), location.href); } catch (e) { continue; }
        if (u.host !== host || !/^https?:$/.test(u.protocol) || /\.(pdf|jpe?g|png|zip|docx?|xlsx?)$/i.test(u.pathname)) continue;
        const href = u.origin + u.pathname.replace(/\/$/, '') + u.search, label = clean(a.innerText || a.textContent);
        if (got.has(href) || label.length < 2 || label.length > 34 || u.pathname.replace(/\/$/, '') === location.pathname.replace(/\/$/, '')) continue;
        got.add(href);
        out.push({ label, href, path: u.pathname, sub: !seen(a) || !!a.closest('ul ul, [class*=sub-menu i], [class*=dropdown i], [class*=submenu i]') });
      } return out.slice(0, 40); })(),
    footerText: qa('footer p, footer div, [class*=footer i] p').filter(e => !e.querySelector('p, div, ul')).map(e => clean(e.innerText))
        .filter(t => t.length > 80 && t.length < 600 && !/cookie|©|copyright|all rights/i.test(t)).slice(0, 2),
    links: { about: pick(/about|who we are|our story|за нас/i), services: pick(/services|treatments|what we do|услуги/i), contact: pick(/contact|get in touch|контакт/i) },
  };
}"""

# One page as a reader meets it, top to bottom: headings, paragraphs, lists, photos, quotes.
FLOW = r"""() => {
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const abs = u => { try { return new URL(u, location.href).href; } catch (e) { return ''; } };
  const shown = e => { const s = getComputedStyle(e); return s.display !== 'none' && s.visibility !== 'hidden'; };
  const total = document.body.innerText.length;
  const junk = e => {
    if (e.matches('form, script, style, noscript, iframe, svg, button, select, template, [role=dialog], [aria-hidden=true]')) return true;
    if (/^(HEADER|NAV|FOOTER|ASIDE)$/.test(e.tagName) || e.getAttribute('role') === 'navigation') return (e.innerText || '').length < total * 0.6;
    const c = ((e.className && e.className.baseVal !== undefined) ? e.className.baseVal : (e.className || '')) + ' ' + (e.id || '');
    return /cookie|consent|gdpr|popup|modal|newsletter|subscribe|breadcrumb|sidebar|widget|share|social|pagination|menu|navbar|lang/i.test(c) && (e.innerText || '').length < 1500; };
  const BLOCK = 'p, div, ul, ol, h1, h2, h3, h4, h5, h6, section, article, table, blockquote, figure, li, dl';
  const out = [], said = new Set();
  const say = b => { const key = b.text || b.src || (b.items || []).join('|'); if (!key || said.has(key)) return; said.add(key); out.push(b); };
  const image = i => { const w = i.naturalWidth, h = i.naturalHeight, src = abs(i.currentSrc || i.src);
    if (w >= 480 && h >= 280 && /^https?:/.test(src) && !/\.(svg|gif)(\?|$)/i.test(src) && !/logo|icon|sprite|badge|avatar|placeholder|qr/i.test(src + ' ' + i.className + ' ' + i.alt))
      say({ t: 'img', src, w, h, alt: clean(i.alt).slice(0, 120) }); };
  // Cards: three or more look-alike boxes that each hold one picture and a few words (a team, a row of services).
  // Many sites build these from bare text and line breaks, with no paragraph or heading to find them by.
  const sig = e => e ? e.tagName + '.' + clean(typeof e.className === 'string' ? e.className : '').split(' ').sort().join('.') : '';
  const cardOf = new Map(), holdsCard = new Set(), told = new Set();
  (() => { const groups = new Map();
    for (const im of document.images) {
      if (im.naturalWidth < 90 || im.naturalHeight < 90 || im.closest('header, nav, footer, aside, form')) continue;
      let e = im.parentElement;
      for (let up = 0; up < 3 && e && e !== document.body; up++, e = e.parentElement) {
        const t = clean(e.innerText);
        if (t.length >= 3 && t.length <= 340 && e.querySelectorAll('img').length === 1) {
          const k = e.tagName + '>' + sig(e.parentElement); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(e); break; }
        if (t.length > 340) break; } }
    for (const g of groups.values()) if (g.length >= 3) g.forEach(e => { cardOf.set(e, g); for (let p = e.parentElement; p; p = p.parentElement) holdsCard.add(p); }); })();
  const card = e => { const im = e.querySelector('img'), head = e.querySelector('h1, h2, h3, h4, h5, h6');
    const lines = (e.innerText || '').split(/\n+/).map(clean).filter(x => x.length > 1), alt = clean(im.alt);
    const own = [...e.childNodes].filter(n => n.nodeType === 3).map(n => clean(n.textContent)).filter(x => x.length > 1)[0];
    let title = (head ? clean(head.innerText) : '') || own || (alt && lines[0] && lines[0].toLowerCase().startsWith(alt.toLowerCase()) ? alt : '') || lines[0] || alt;
    if (lines[0] && title && lines[0] !== title && lines[0].toLowerCase().startsWith(title.toLowerCase())) lines[0] = clean(lines[0].slice(title.length));
    const link = e.tagName === 'A' ? e : e.querySelector('a[href]'), href = link ? abs(link.getAttribute('href') || '') : '';
    return { title: title.slice(0, 90), lines: lines.filter(x => x && x !== title).slice(0, 6).map(x => x.slice(0, 200)), src: abs(im.currentSrc || im.src),
             w: im.naturalWidth, h: im.naturalHeight, alt: alt.slice(0, 120), href: /^https?:/.test(href) && !/#$/.test(href) ? href : '' }; };
  // (a site's small print is not its story: the copyright line, the cookie notice)
  const small = t => /©|copyright|all rights reserved|всички права запазени|cookies?\b|privacy policy|бисквитки/i.test(t) && t.length < 200;
  const sentence = t => !small(t) && (t.length >= 40 || (t.length >= 18 && /[.!?…]$/.test(t) && t.split(' ').length >= 4));
  const walk = el => { for (const c of el.childNodes) {
    if (out.length > 220) return;
    if (c.nodeType === 3) { const t = clean(c.textContent); if (sentence(t)) say({ t: 'p', text: t.slice(0, 1400) }); continue; }   // words lying loose between boxes
    if (c.nodeType !== 1 || !shown(c) || junk(c)) continue;
    const tag = c.tagName;
    if (cardOf.has(c)) { const g = cardOf.get(c); if (!told.has(g)) { told.add(g); const items = g.map(card).filter(x => x.title);
        if (items.length >= 3) say({ t: 'cards', items: items.slice(0, 40), text: items.map(x => x.title).join('|') }); } continue; }
    // A review marked up as one (schema.org): what was said, and who said it.
    if (c.matches('[itemtype*="schema.org/Review"]')) { const body = c.querySelector('[itemprop=reviewBody]'), by = c.querySelector('[itemprop=author]');
      const t = clean(body ? body.innerText : ''); if (t.length > 12) { say({ t: 'quote', text: t.slice(0, 1800), by: clean(by ? by.innerText : '').slice(0, 60) }); continue; } }
    if (/^H[1-6]$/.test(tag)) { const t = clean(c.innerText); if (t.length > 2 && t.length < 160) say({ t: 'h', level: +tag[1], text: t }); continue; }
    if (tag === 'IMG') { image(c); continue; }
    if (tag === 'BLOCKQUOTE') { const who = c.querySelector('cite, footer'), by = clean(who ? who.innerText : '').replace(/^[—–-]\s*/, '').slice(0, 60);
      let t = clean(c.innerText); if (by && t.endsWith(clean(who.innerText))) t = clean(t.slice(0, -clean(who.innerText).length));
      if (t.length > 30) say({ t: 'quote', text: t.slice(0, 1800), by }); continue; }
    if (tag === 'TABLE') { const rows = [...c.querySelectorAll('tr')].map(r => [...r.children].map(d => clean(d.innerText).slice(0, 160))).filter(r => r.some(x => x));
      const cols = Math.max(0, ...rows.map(r => r.length));
      if (rows.length >= 2 && cols >= 2 && cols <= 5 && !c.querySelector('table, img, form')) { say({ t: 'table', rows: rows.slice(0, 60), text: rows.slice(0, 3).join('|') }); continue; } }
    if (tag === 'UL' || tag === 'OL') { const items = [...c.children].filter(li => li.tagName === 'LI').map(li => clean(li.innerText)).filter(x => x.length > 1);
      if (items.length >= 2 && items.every(x => x.length < 240) && !c.querySelector('h1, h2, h3, h4, h5, img')) { say({ t: 'ul', items: items.slice(0, 24), ordered: tag === 'OL' }); continue; } }
    if ((tag === 'P' || !c.querySelector(BLOCK)) && !holdsCard.has(c)) {
      if (c.querySelectorAll) c.querySelectorAll('img').forEach(image);
      const t = clean(c.innerText); if (t.length < 3) continue;
      const cs = getComputedStyle(c), size = parseFloat(cs.fontSize), weight = +cs.fontWeight || 400;
      if (t.length < 110 && (size >= 22 || (weight >= 600 && size >= 17 && tag !== 'P' && !/[.!?:]$/.test(t)))) { say({ t: 'h', level: size >= 30 ? 2 : 3, text: t }); continue; }
      // One box holding several paragraphs parted only by blank lines is still several paragraphs.
      const parts = (c.innerText || '').split(/\n\s*\n/).map(clean).filter(Boolean);
      if (parts.length > 1 && t.length >= 40) parts.forEach(x => { if (sentence(x)) say({ t: 'p', text: x.slice(0, 1400) }); });
      else if (sentence(t)) say({ t: 'p', text: t.slice(0, 1400) });
      continue; }
    const bg = getComputedStyle(c).backgroundImage.match(/url\(["']?([^"')]+)["']?\)/), r = c.getBoundingClientRect();
    if (bg && r.width > 600 && r.height > 260 && /^https?:/.test(abs(bg[1])) && !/\.(svg|gif)(\?|$)/i.test(bg[1]) && !/pattern|texture|gradient/i.test(bg[1]))
      say({ t: 'img', src: abs(bg[1]), w: Math.round(r.width), h: Math.round(r.height), alt: '' });
    walk(c); } };
  const root = document.querySelector('main, [role=main], article, #content, .content, #main, .main');
  walk(root && root.innerText.length > total * 0.35 ? root : document.body);
  const h1 = document.querySelector('h1');
  return { title: document.title, h1: h1 ? clean(h1.innerText).slice(0, 140) : '', flow: out };
}"""

# Menu entries that are not pages of the business's own story.
NOT_A_PAGE = re.compile(r"^(en|bg|de|ru|fr|es|it|ro|tr|el|english|български|deutsch|русский|français)$|"
                        r"^(home|homepage|welcome|start|начало|начална страница)$|log ?in|sign ?in|register|account|"
                        r"cart|basket|checkout|search|privacy|cookie|terms|sitemap|blog|news|новини|блог|статии|вход|"
                        r"регистрация|количка|търсене|поверителност|общи условия|кариери|careers|tender|procurement|покана|"
                        r"обществен|обява|gdpr|legal|imprint", re.I)
KINDS = (("contact", r"contact|get in touch|find us|контакт|връзка"),
         ("about", r"about|who we are|our story|company|за нас|за фирмата|за компанията|история|кои сме"),
         ("gallery", r"gallery|portfolio|projects|our work|case stud|галерия|проекти|обекти|портфолио|референции|реализирани"),
         ("services", r"services|what we do|treatments|услуги|дейност"),
         ("prices", r"pric|fees|цени|ценоразпис"), ("team", r"team|staff|doctors|екип"), ("faq", r"faq|questions|въпроси"))


def page_kind(label: str, url: str) -> str:
    # By what the menu calls it. The address only decides when the label says nothing: "/services/taxation" is
    # a page about taxation, not a second services page.
    last = unquote(urlparse(url).path).rstrip("/").rsplit("/", 1)[-1]
    for text in (label.lower(), last.lower()):
        kind = next((kind for kind, pattern in KINDS if re.search(pattern, text)), "")
        if kind:
            return kind
    return "page"


def site_pages(nav: list[dict], home: str, limit: int) -> list[dict]:
    """Which of the menu's pages to read: top-level entries first, then sub-pages, never another language's copy."""
    lang = re.match(r"/([a-z]{2})(?:/|$)", urlparse(home).path)
    out = []
    for link in sorted(nav, key=lambda l: l["sub"]):       # stable: the menu's own order within each level
        other = re.match(r"/([a-z]{2})(?:/|$)", link["path"])
        if NOT_A_PAGE.search(link["label"]) or (other and (not lang or other.group(1) != lang.group(1))):
            continue
        if any(x["href"] == link["href"] or x["label"].lower() == link["label"].lower() for x in out):
            continue
        out.append(link)
    return out[:max(0, limit)]


BAD_MAIL = re.compile(r"sentry|wixpress|example\.|\.png|\.jpg|\.webp|\.svg|noreply|no-reply|@2x|godaddy|domain\.com$", re.I)

CATEGORIES = {  # id: (name a business owner understands, weight in the overall score)
    "mobile": ("On a phone", 25), "speed": ("Speed", 15), "trust": ("Trust and security", 15),
    "google": ("Being found on Google", 15), "enquiries": ("Turning visitors into enquiries", 20),
    "design": ("Look and feel", 10),
}


def _checks(d: dict, m: dict, https: bool) -> list[dict]:
    """Every problem found, in plain words: what it is, why it costs customers, what fixes it."""
    year = datetime.now().year
    load, lcp, mb = d["load"] / 1000, d["lcp"] / 1000, d["bytes"] / 1e6
    tiny = m["tinyTaps"] / max(m["taps"], 1)
    rows = [
        ("mobile", 60, not m["viewport"], "The site is not built for phones",
         "On a phone it shows as a shrunken desktop page, so people have to pinch and zoom to read or tap anything.",
         "Rebuild the layout so it fits any screen."),
        ("mobile", 30, m["viewport"] and not m["overflow"] and m["cutOff"] >= 3, "Parts of the page are cut off on a phone",
         "Text and pictures run off the edge of the screen, so phone visitors cannot see or reach them.",
         "Make every section fit the width of the screen."),
        ("mobile", 25, m["viewport"] and m["overflow"], "The page is wider than a phone screen",
         "Visitors on phones have to scroll sideways and parts of the page are cut off.",
         "Fix the elements that are wider than the screen."),
        ("mobile", 15, m["viewport"] and m["taps"] >= 8 and tiny > 0.35, f"{round(tiny * 100)}% of links and buttons are too small to tap",
         "Small targets are hard to hit with a thumb, so people tap the wrong thing and give up.",
         "Make every button and link at least a thumb wide."),
        ("mobile", 15, m["viewport"] and m["smallText"] > 0.3, "Much of the text is too small to read on a phone",
         "Text under 13 pixels is tiring to read on a small screen.", "Use 16 pixel body text on phones."),
        ("speed", 35, load > 6, f"Slow to load: {load:.1f} seconds",
         "People leave a page that keeps them waiting, before they have seen what you offer.",
         "Compress images, remove unused scripts and load the important content first."),
        ("speed", 18, 3.5 < load <= 6, f"Takes {load:.1f} seconds to load",
         "A few seconds of waiting is enough for some visitors to go back to the search results.",
         "Compress images and load the important content first."),
        ("speed", 22, lcp > 4, f"The main content takes {lcp:.1f} seconds to appear",
         "Visitors look at an empty or half-drawn page for that long.", "Load the main picture and headline first."),
        ("speed", 25, mb > 5, f"Heavy page: {mb:.1f} MB to download",
         "On mobile data this is slow and uses up visitors' allowance.", "Resize and compress the images."),
        ("speed", 12, 2.5 < mb <= 5, f"The page is {mb:.1f} MB", "Heavier than it needs to be, which slows it on mobile data.",
         "Resize and compress the images."),
        ("speed", 12, d["imgsOversized"] >= 3, f"{d['imgsOversized']} pictures are far larger than they are shown",
         "The browser downloads big files and then shrinks them, which wastes time.", "Serve pictures at the size they are displayed."),
        ("speed", 10, d["cls"] > 0.25, "The page jumps around while it loads",
         "Content moves under the visitor's finger, so they tap the wrong thing.", "Reserve space for images and banners."),
        ("trust", 50, not https, "No secure connection (HTTPS)",
         "Browsers label the site 'Not secure' next to the address, which puts people off contacting you.",
         "Install a certificate (free with most hosts) and redirect to https."),
        ("trust", 15, d["mixed"] > 0, "Some content loads over an insecure connection",
         "Browsers can block it or show a warning.", "Load every file over https."),
        ("trust", 20, bool(d["copyrightYear"]) and d["copyrightYear"] <= year - 2, f"The footer still says © {d['copyrightYear']}",
         "It makes the business look inactive: visitors wonder whether you are still trading.", "Update it, or make it update itself."),
        ("trust", 15, d["imgsBroken"] > 0, f"{d['imgsBroken']} broken picture(s)",
         "Missing pictures make a site look abandoned.", "Replace or remove them."),
        ("trust", 5, not d["favicon"], "No icon in the browser tab", "A small detail that makes the site look unfinished.", "Add a favicon."),
        ("trust", 10, d["plugins"] > 0, "Uses old embedded plug-ins", "Modern browsers no longer show them.", "Replace them with standard web content."),
        ("google", 40, d["noindex"], "The page tells Google not to list it", "It cannot appear in search results at all.", "Remove the noindex setting."),
        ("google", 20, len(d["title"]) < 12, "No proper page title", "The title is the blue link people see on Google.", "Write a title with what you do and where."),
        ("google", 20, not d["description"], "No description for Google",
         "Google has to guess the text shown under your link, and it is rarely the best pitch.", "Write a one-sentence description."),
        ("google", 15, d["h1"] == 0, "No main heading", "Search engines and visitors cannot tell at a glance what the page is about.", "Add one clear main heading."),
        ("google", 15, not d["localSchema"], "No business details for Google",
         "Google is not told your address, hours and phone in the form it reads best for local results.", "Add local business structured data."),
        ("google", 10, d["imgs"] >= 4 and d["imgsNoAlt"] / max(d["imgs"], 1) > 0.5, "Most pictures have no description",
         "Search engines and screen readers cannot tell what they show.", "Describe each picture in a few words."),
        ("google", 10, d["words"] < 150, "Very little text on the page", "There is not much for Google to match to what people search for.", "Say what you do, for whom and where."),
        ("google", 5, not d["og"], "No preview when the site is shared", "A link shared on Facebook or WhatsApp shows without picture or title.", "Add sharing tags."),
        ("enquiries", 25, not d["cta"], "No clear next step near the top",
         "A visitor who is ready to get in touch has to hunt for how.", "Put one obvious button at the top: call, book or get a quote."),
        ("enquiries", 20, d["phoneInText"] and not d["telLinks"], "The phone number cannot be tapped to call",
         "On a phone people expect to tap a number; here they must copy it by hand.", "Make the number a tap-to-call link."),
        ("enquiries", 15, not d["forms"] and not d["mailLinks"], "No contact form and no email link",
         "People who prefer not to phone have no easy way to reach you.", "Add a short enquiry form."),
        ("enquiries", 10, not d["reviews"], "No customer reviews shown",
         "New visitors look for proof that others were happy before they get in touch.", "Show a few real reviews."),
        ("enquiries", 5, not d["map"], "No map or directions", "Local customers want to see where you are.", "Add a map or a directions link."),
        ("design", 30, d["layoutTables"] > 0 or d["oldTags"] > 2, "Built with outdated techniques",
         "The page uses layout methods from the 2000s, which is why it looks dated and is hard to adapt to phones.", "Rebuild it on a modern layout."),
        ("design", 20, d["lowContrast"] > 0.2, f"{round(d['lowContrast'] * 100)}% of the text is hard to read against its background",
         "Low contrast text strains the eyes, especially outdoors on a phone.", "Darken the text or lighten the background."),
        ("design", 10, len(d["families"]) > 4, f"{len(d['families'])} different typefaces", "Too many typefaces make a page look messy.", "Use one or two."),
        ("design", 15, d["imgs"] == 0, "No pictures at all", "Pictures of your work, team or premises build trust quickly.", "Add real photos."),
    ]
    return [{"area": a, "points": p, "title": t, "why": w, "fix": f} for a, p, cond, t, w, f in rows if cond]


def score(findings: list[dict]) -> dict:
    """Health per area and overall, 0 to 100 (higher is a better site)."""
    areas = {a: max(0, 100 - sum(f["points"] for f in findings if f["area"] == a)) for a in CATEGORIES}
    total = sum(w for _, w in CATEGORIES.values())
    return {"areas": areas, "health": round(sum(areas[a] * w for a, (_, w) in CATEGORIES.items()) / total)}


def _load(page, url: str, timeout: int = 30000) -> float:
    t0 = time.time()
    try:
        page.goto(url, wait_until="load", timeout=timeout)
    except Exception as e:  # noqa: BLE001  (a slow third-party script must not sink the audit)
        if "net::ERR_" in str(e):                          # no such address, refused, bad certificate: there is no page
            raise
        page.wait_for_load_state("domcontentloaded", timeout=5000)
    return time.time() - t0


def _settle(page, budget: int, cdp=None, touch: bool = False, record: Path | None = None) -> dict:
    """Wait for the page to finish and walk all of it (SETTLE). A page that breaks the walk is read as it stands.

    First a real gesture, as a visitor's hand would make: many sites hold their pictures and scripts back until the
    first wheel, touch or key event that comes from the browser itself, and a scripted scroll is not one."""
    raw = getattr(page, "value", page)
    try:
        raw.mouse.move(180, 320)
        raw.mouse.wheel(0, 420)
        if touch and cdp is not None:                      # a phone has no wheel: a short swipe up the screen
            for kind, points in (("touchStart", [{"x": 190, "y": 620}]), ("touchMove", [{"x": 190, "y": 330}]), ("touchEnd", [])):
                cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})
        page.wait_for_timeout(450)
    except Exception as e:  # noqa: BLE001  (no pointer to move in this browser: the walk still happens)
        if type(e).__name__ == "Cancelled":
            raise
    if record is not None:
        record.unlink(missing_ok=True)                     # the picture of an earlier audit's notice
        try:                                               # the first screen as a visitor meets it, notice and all
            page.evaluate("window.scrollTo(0, 0)")         # (the gesture above moved the page a little)
            page.wait_for_timeout(700)                     # pop-ups and notices take a moment to slide in
            if cdp is not None and page.evaluate(NOTICES):
                _shot(cdp, record, 70)
        except Exception as e:  # noqa: BLE001
            if type(e).__name__ == "Cancelled":
                raise
    try:
        return page.evaluate(SETTLE, {"budget": budget}) or {}
    except Exception as e:  # noqa: BLE001  (a page that navigates away mid-walk, or kills its own scripts)
        if type(e).__name__ == "Cancelled":
            raise
        log.warning("could not settle the page: %s", str(e)[:160])
        try:
            page.wait_for_timeout(900)
        except Exception:  # noqa: BLE001
            pass
        return {}


def _shot(cdp, path: Path, quality: int = 78, clip: dict | None = None) -> None:
    """A screenshot of the emulated screen. Playwright's own would use the window's size, not the phone's."""
    args = {"format": "jpeg", "quality": quality}
    if clip:
        args.update(clip=clip, captureBeyondViewport=True)
    path.write_bytes(base64.b64decode(cdp.send("Page.captureScreenshot", args)["data"]))


def inspect(page, url: str, out: Path, deep: bool = True) -> dict | None:
    """Measure and read one site. `page` is the research browser's page (wrapped or not). None = did not load."""
    raw = getattr(page, "value", page)
    cdp = raw.context.new_cdp_session(raw)
    out.mkdir(parents=True, exist_ok=True)
    # Page weight from the network itself: the page's own timing entries report 0 bytes for other sites' files.
    net = {"bytes": 0, "files": 0}

    def finished(event) -> None:
        net["bytes"] += event.get("encodedDataLength", 0)
        net["files"] += 1
    cdp.on("Network.loadingFinished", finished)
    try:
        cdp.send("Network.enable")
        cdp.send("Emulation.setDeviceMetricsOverride", DESKTOP)
        try:
            wall = _load(page, url)
        except Exception:  # noqa: BLE001
            return None
        # Chrome's own "site can't be reached" page is not their site. Ask the document itself where it is: right
        # after a failed load the tab still reports the address of the page that was open before.
        if not str(page.evaluate("location.href")).startswith("http"):
            return None
        settled = _settle(page, 15000, cdp, record=out / "notices-desktop.jpg")
        d = page.evaluate(PROBE)
        d["settled"] = settled                             # how much of the page was really seen, and how long it took to finish
        if d["words"] < 20:
            return None
        if not d["load"]:
            d["load"] = int(wall * 1000)
        if net["bytes"] > d["bytes"]:
            d["bytes"], d["requests"] = int(net["bytes"]), net["files"]
        content = page.evaluate(EXTRACT)
        final = page.url
        _shot(cdp, out / "before-desktop.jpg")
        try:
            _shot(cdp, out / "before-full.jpg", 60, {"x": 0, "y": 0, "width": 1440, "scale": 1,
                                                     "height": min(max(int(d["pageHeight"]), int(settled.get("height") or 0)), 9000)})
        except Exception:  # noqa: BLE001
            pass
        content["flow"] = page.evaluate(FLOW)["flow"]
        content["site"] = []
        if deep:                                           # the rest of the site, through its own menu
            links = site_pages(content.get("navLinks", []), final, int(config.get("leads.redesign.max_pages", 8)))
            if not links:                                  # no readable menu: the pages every site has
                links = [{"label": k.title(), "href": v} for k, v in content["links"].items() if v]
            for link in links:
                if link["href"].rstrip("/") == final.rstrip("/"):
                    continue
                more = read = None
                for again in (False, True):                # one more try: a page that stalls once usually loads the next time
                    try:
                        _load(page, link["href"], 20000)
                        _settle(page, 7000)                # its pictures must have arrived: the reader keeps only those it can measure
                        more, read = page.evaluate(EXTRACT), page.evaluate(FLOW)
                        break
                    except Exception as e:  # noqa: BLE001
                        if type(e).__name__ == "Cancelled":
                            raise
                        log.warning("could not read %s (%s): %s", link["href"], "second try" if again else "first try", str(e)[:200])
                if not read:
                    content.setdefault("unread", []).append(link["label"])
                    continue
                for k in ("cards", "lists", "quotes", "images", "emails", "phones", "hours", "footerText"):
                    content[k] = content[k] + [x for x in more[k] if x not in content[k]]
                content["address"] = content["address"] or more["address"]
                content["site"].append({"label": link["label"], "url": page.url, "kind": page_kind(link["label"], page.url),
                                        "title": read["title"], "h1": read["h1"], "flow": read["flow"]})
        cdp.send("Emulation.setDeviceMetricsOverride", PHONE)
        try:
            _load(page, final)
            phone = _settle(page, 10000, cdp, touch=True, record=out / "notices-mobile.jpg")   # its own pictures load further down
            m = page.evaluate(PROBE)
            m["settled"] = phone
            _shot(cdp, out / "before-mobile.jpg")
        except Exception:  # noqa: BLE001  (the phone pass failing must not lose the desktop audit)
            m = dict(d)
    finally:
        try:
            cdp.send("Emulation.clearDeviceMetricsOverride")
            cdp.detach()
        except Exception:  # noqa: BLE001
            pass
    content["emails"] = [e for e in content["emails"] if not BAD_MAIL.search(e)][:3]
    content["url"], content["domain"] = final, (urlparse(final).netloc or "").lower().removeprefix("www.")
    https = final.startswith("https://")
    findings = sorted(_checks(d, m, https), key=lambda f: -f["points"])
    # A lapsed domain that someone else bought shows gambling adverts under the old business's name.
    taken = d["gambling"] >= 6 and d["gambling"] > d["words"] / 400
    if taken:
        findings.insert(0, {"area": "trust", "points": 100, "title": "This address now shows gambling content",
                            "why": "The domain appears to have lapsed and been taken over, so anyone looking for the "
                                   "business finds betting adverts under its name.",
                            "fix": "Recover the domain if possible, or move to a new address and update every listing."})
    result = {"url": final, "https": https, "when": datetime.now().isoformat(timespec="minutes"), "taken_over": taken,
              "facts": {"desktop": d, "phone": dict({k: m[k] for k in ("viewport", "overflow", "cutOff", "taps", "tinyTaps", "smallText", "load")},
                                                     settled=m.get("settled") or {})},
              "content": content, "findings": findings, "scores": score(findings)}
    save(out, result)
    return result


def save(out: Path, result: dict) -> None:
    (out / "audit.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")


def load(out: Path) -> dict | None:
    try:
        return json.loads((out / "audit.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _original(src: str) -> str:
    """The full-size file behind a resized one, on the platforms that keep both (Wix, WordPress)."""
    src = re.sub(r"(https://static\.wixstatic\.com/media/[^/]+)/v1/.*$", r"\1", src)
    return re.sub(r"-\d{2,4}x\d{2,4}(\.(?:jpe?g|png|webp))(\?.*)?$", r"\1", src, flags=re.I)


def fetch_images(page, content: dict, out: Path, limit: int = 0) -> None:
    """Save the site's own logo and photos next to the redesign, so the preview needs nothing from their server.

    Fetched through the research browser itself (same visible Chrome, same cookies). Fills content["files"]:
    the picture's address on their site -> {"file", "w", "h"} of the saved copy.
    """
    from PIL import Image, ImageStat
    assets = out / "redesign" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    raw = getattr(page, "value", page)

    def grab(src: str) -> bytes | None:
        for url in dict.fromkeys((_original(src), src)):
            data = fetch(url)
            if data:
                return data
        return None

    def fetch(src: str) -> bytes | None:
        try:
            r = raw.context.request.get(src, timeout=15000, headers={"Referer": content["url"]})
            return r.body() if r.ok else None
        except Exception:  # noqa: BLE001
            return None

    logo = content.get("logo")
    if logo and logo.get("src"):
        data = grab(logo["src"])
        if data:
            if re.search(r"\.svg(\?|$)", logo["src"], re.I) or data[:200].lstrip().startswith((b"<svg", b"<?xml")):
                (assets / "logo.svg").write_bytes(data)
                logo["file"] = "assets/logo.svg"
                fills = re.findall(rb"(?:fill|stop-color)\s*[:=]\s*[\"']?\s*(#[0-9a-fA-F]{3,6}|white|black)", data)
                logo["light"] = bool(fills) and all(f.lower() in (b"#fff", b"#ffffff", b"white") for f in fills)
            else:
                try:
                    im = Image.open(io.BytesIO(data))
                    im.load()
                    im.thumbnail((640, 240))
                    im = im.convert("RGBA")
                    im.save(assets / "logo.png")
                    logo["file"], logo["w"], logo["h"] = "assets/logo.png", im.width, im.height
                    solid = [(r + g + b) / 765 for r, g, b, a in im.getdata() if a > 128]
                    boxed = len(solid) > im.width * im.height * 0.97          # no transparency: it brings its own box
                    logo["light"] = not boxed and bool(solid) and sum(solid) / len(solid) > 0.8
                except Exception:  # noqa: BLE001
                    pass
    # Which pictures: each page's own first, in turn, so every page of the new site has its photos; then the rest.
    queues = [[b for b in content.get("flow", []) if b["t"] == "img"]]
    queues += [[b for b in pg["flow"] if b["t"] == "img"] for pg in content.get("site", [])]
    queues.append(sorted(content.get("images", []), key=lambda i: -(min(i["w"], 2000) * min(i["h"], 1400))))
    order = []
    for turn in range(max(len(q) for q in queues)):
        order += [q[turn] for q in queues if turn < len(q)]
    limit = limit or int(config.get("leads.redesign.max_photos", 24))
    files = content["files"] = {}
    seen: dict[str, dict] = {}
    for img in order:
        key = re.sub(r"[-_]\d{2,4}x\d{2,4}(?=\.)|\?.*$", "", img["src"])     # the same photo at another size
        if key in seen:
            if seen[key]:
                files[img["src"]] = seen[key]
            continue
        seen[key] = {}
        if len(files) >= limit:
            continue
        data = grab(img["src"])
        if not data or len(data) < 12000:
            continue
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
            if im.width < 480 or im.height < 280:
                continue
            small = im.convert("RGBA").resize((64, 64))
            clear = sum(1 for a in small.getchannel("A").getdata() if a < 200)
            # A cut-out made for their old background, or a flat colour panel, is not a photograph.
            if clear > 64 * 64 * 0.03 or ImageStat.Stat(small.convert("L")).stddev[0] < 22:
                continue
            im = im.convert("RGB")
            im.thumbnail((1800, 1800))
            name = f"photo-{len(set(f['file'] for f in files.values())) + 1}.jpg"
            im.save(assets / name, quality=84, optimize=True)
            seen[key] = files[img["src"]] = {"file": f"assets/{name}", "w": im.width, "h": im.height}
        except Exception:  # noqa: BLE001
            continue
    # The small pictures on cards (portraits of the team, a picture per service): kept small, and counted apart.
    for old in assets.glob("card-*.jpg"):
        old.unlink()
    cards = [c for pg in [content] + content.get("site", []) for b in pg.get("flow", []) if b["t"] == "cards" for c in b["items"]]
    for n, c in enumerate(cards[:int(config.get("leads.redesign.max_cards", 48))], 1):
        if c["src"] in files:
            continue
        data = grab(c["src"])
        if not data or len(data) < 1500:
            continue
        try:
            im = Image.open(io.BytesIO(data))
            im.load()
            if im.width < 90 or im.height < 90:
                continue
            im = im.convert("RGB")
            im.thumbnail((720, 720))
            im.save(assets / f"card-{n}.jpg", quality=84, optimize=True)
            files[c["src"]] = {"file": f"assets/card-{n}.jpg", "w": im.width, "h": im.height}
        except Exception:  # noqa: BLE001
            continue
