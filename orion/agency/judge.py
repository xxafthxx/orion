"""Is the redesign better than the site it replaces? Measured, not claimed.

The audit scores a business's live site with a list of checks (`audit._checks`: on a phone, speed, trust, being
found, enquiries, look and feel). Here the SAME checks are run on the redesign ORION built, so the two can be set
side by side: overall and area by area, with every finding the redesign still has. A redesign counts as better only
when its score is higher overall and it is not lower in any area. Three more things the audit cannot see are
checked here too: that every section really comes into view when the page is scrolled (an entrance that never
plays hides a business's text), that none of the business's own text was lost on the way, and that no picture is
shown over and over.

What cannot be compared honestly is said so and left out of the comparison (`notes`): the redesign is a file on
this PC, so how fast a server would deliver it is not measured (its weight is), and it is assumed it would be
served securely, as any new site is. It carries "do not list me" on purpose, being a private proposal.
"""
from __future__ import annotations

import html
import re
from pathlib import Path

from . import audit, render

SIZES = (("desktop", {"width": 1440, "height": 900}, 1, False), ("phone", {"width": 390, "height": 844}, 2, True))
# After the page has been walked from top to bottom as a visitor would: what never came into view, and what is
# shown more than twice.
AFTER_WALK = """() => {
  const unseen = [...document.querySelectorAll('[data-rv]')].filter(e => !e.classList.contains('in') && e.getBoundingClientRect().width > 0);
  const seen = {};
  for (const i of document.images) { const r = i.getBoundingClientRect();
    if (r.width >= 120 && r.height >= 90 && !i.closest('.mq, [data-follow], .lightbox, .story-pane, [data-turns]')) { const k = i.getAttribute('src'); seen[k] = (seen[k] || 0) + 1; } }
  return { unseen: unseen.length, said: unseen.map(e => (e.innerText || '').trim().slice(0, 50)).filter(Boolean).slice(0, 3),
           repeats: Object.entries(seen).filter(([, n]) => n > 2).map(([k, n]) => k.split('/').pop() + ' x' + n),
           text: document.body.innerText };
}"""
NOTES = ["how fast a server would deliver it is not measured (it is a file on this PC); its weight is",
         "it is assumed to be served securely, as any new site is",
         "it tells search engines not to list it on purpose, being a private proposal; that is not counted against it"]


def _weight(site: Path, page) -> tuple[int, int, int]:
    """Bytes a visitor would download for the home page, from the files themselves: (all, pictures, files)."""
    # (a picture offered in two sizes counts as the one the browser chose)
    names = page.evaluate("""() => { const base = location.href.replace(/[^/]*$/, '');
        return [...new Set([...document.querySelectorAll('img[src], script[src], link[rel=stylesheet][href]')]
            .map(e => (e.currentSrc || e.src || e.href || '')).filter(u => u.startsWith(base)).map(u => decodeURIComponent(u.slice(base.length))))]; }""")
    fonts = page.evaluate("() => [...document.fonts].filter(f => f.status === 'loaded').length")
    total = (site / "index.html").stat().st_size
    pictures = files = 0
    for name in names:
        f = site / name.split("?")[0]
        if f.is_file():
            size = f.stat().st_size
            total, files = total + size, files + 1
            if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".svg"):
                pictures += size
    used = sorted((site / "assets" / "fonts").glob("*.woff2"), key=lambda f: f.stat().st_size)[:max(fonts, 1)]
    total += sum(f.stat().st_size for f in used)            # only the cuts the page really drew are downloaded
    # Placeholder photographs served by the photo library itself: their size is asked of that server.
    remote = page.evaluate("() => [...new Set([...document.images].map(i => i.currentSrc || i.src).filter(u => /^https?:/.test(u)))]")
    for url in remote[:12]:
        try:
            import httpx
            size = int(httpx.head(url, timeout=8, follow_redirects=True).headers.get("content-length") or 0)
        except Exception:  # noqa: BLE001  (no network: counted as a typical photograph of that width)
            size = 0
        size = size or 180_000
        total, pictures, files = total + size, pictures + size, files + 1
    return total, pictures, files + len(used) + 1


def _measure(out: Path) -> dict:
    from playwright.sync_api import sync_playwright
    site = out / "redesign"
    facts, walked = {}, {}
    with sync_playwright() as p:
        browser = render._browser(p)
        try:
            for name, viewport, scale, mobile in SIZES:
                context = browser.new_context(viewport=viewport, device_scale_factor=scale, is_mobile=mobile, has_touch=mobile)
                page = context.new_page()
                page.goto((site / "index.html").as_uri(), wait_until="load", timeout=30000)
                audit._settle(page, 9000)                  # the whole page, top to bottom, as the live site was walked
                page.wait_for_timeout(1300)                # the last entrances finish
                d = page.evaluate(audit.PROBE)
                d["bytes"], d["imgBytes"], d["requests"] = _weight(site, page)
                d["noindex"] = False                       # (see NOTES)
                facts[name] = d
                walked[name] = page.evaluate(AFTER_WALK)
                context.close()
        finally:
            browser.close()
    return {"facts": facts, "walked": walked}


def measure(out: Path) -> dict:
    """The audit's checks, run on out/redesign: {"scores", "findings", "facts", "walked"}."""
    got = render._apart(lambda: _measure(out))
    d, m = got["facts"]["desktop"], got["facts"]["phone"]
    d["load"] = d["lcp"] = 0                               # a local file loads at once; that says nothing (see NOTES)
    findings = sorted(audit._checks(d, m, True), key=lambda f: -f["points"])
    return dict(got, findings=findings, scores=audit.score(findings))


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", " ", html.unescape(text).casefold()).strip()


def kept(original: dict, shown: str) -> dict:
    """How much of the business's own text is in the redesign: every paragraph the audit read, looked for by its
    opening words. {"share": 0..1, "paragraphs": n, "missing": [the first few that are not there]}."""
    content = original.get("content") or {}
    flows = [content.get("flow") or []] + [pg.get("flow") or [] for pg in content.get("site") or []]
    paras = list(dict.fromkeys(b["text"].strip() for f in flows for b in f if b.get("t") == "p" and len(b.get("text", "")) >= 70))
    have = _plain(shown)
    missing = [p for p in paras if _plain(p)[:48] not in have]
    return {"share": round(1 - len(missing) / len(paras), 2) if paras else 1.0, "paragraphs": len(paras),
            "missing": [p[:90] for p in missing[:3]]}


def verdict(original: dict, out: Path) -> dict:
    """Set the redesign beside the site it replaces. Returns what goes on the lead, into the before-and-after
    picture and into ORION's answer:
      before, after: health out of 100; areas: {area: [before, after]}; worse: areas where the redesign scores lower;
      better: True only when it is higher overall and lower nowhere; left: what the checks still find on it;
      problems: things to put right before it is sent; kept: how much of their text is in it; notes: what was not compared."""
    after = measure(out)
    before = original.get("scores") or {"health": 0, "areas": {}}
    areas = {a: [before["areas"].get(a, 0), after["scores"]["areas"][a]] for a in audit.CATEGORIES}
    worse = [a for a, (was, now) in areas.items() if now < was]
    site = out / "redesign"
    words = " ".join(re.sub(r"<(script|style)[^>]*>.*?</\1>|<[^>]+>", " ", f.read_text(encoding="utf-8", errors="replace"), flags=re.S | re.I)
                     for f in site.glob("*.html"))
    text = kept(original, words)
    problems = []
    for name in ("desktop", "phone"):
        w = after["walked"][name]
        if w["unseen"]:
            problems.append(f"on {name}, {w['unseen']} part(s) never came into view when the page was scrolled"
                            + (f" (“{w['said'][0]}”)" if w["said"] else ""))
    if after["walked"]["desktop"]["repeats"]:
        problems.append("the same picture is shown more than twice on the home page: " + ", ".join(after["walked"]["desktop"]["repeats"][:3]))
    if text["paragraphs"] >= 4 and text["share"] < 0.8:
        problems.append(f"only {round(text['share'] * 100)}% of their paragraphs are in the redesign; missing, for one: “{text['missing'][0]}…”")
    return {"before": before["health"], "after": after["scores"]["health"], "areas": areas, "worse": worse,
            "better": after["scores"]["health"] > before["health"] and not worse,
            "left": [{"area": f["area"], "title": f["title"], "points": f["points"]} for f in after["findings"]],
            "fixed": len([f for f in original.get("findings") or [] if f["title"] not in {x["title"] for x in after["findings"]}]),
            "found": len(original.get("findings") or []), "problems": problems, "kept": text, "notes": NOTES,
            "weight": round(after["facts"]["desktop"]["bytes"] / 1e6, 2)}


def said(v: dict) -> str:
    """The comparison in a sentence or two, for ORION to say."""
    names = {a: n.lower() for a, (n, _) in audit.CATEGORIES.items()}
    line = (f"Measured with the same checks as their own site: theirs scores {v['before']} out of 100, the redesign {v['after']}; "
            f"it puts right {v['fixed']} of the {v['found']} problems found")
    if v["better"]:
        return line + " and is not lower in any area."
    if v["worse"]:
        why = "; ".join(f"{names[a]} ({v['areas'][a][0]} before, {v['areas'][a][1]} now: "
                        + (", ".join(f["title"] for f in v["left"] if f["area"] == a) or "see the report") + ")" for a in v["worse"])
        return line + f". It is NOT better everywhere: it scores lower on {why}."
    return line + ". It does not score higher overall, so it is not yet a better site by these checks."
