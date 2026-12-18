"""Photograph the redesign and make the things the owner sends: the before/after picture and the audit report.

Only local files are opened here (the redesign and the report ORION itself wrote), so this uses headless Chrome,
like the marketing renderer. The business's live site is never opened headless: that is `audit.inspect`.
"""
from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path

from .. import config
from ..config import chrome_path
from . import audit as audit_mod
from markupsafe import escape

from .design import ENV

SIZES = {"desktop": ({"width": 1440, "height": 900}, 1), "mobile": ({"width": 390, "height": 844}, 2)}

CHECK = """() => ({
  overflow: document.documentElement.scrollWidth > innerWidth + 2,
  broken: [...document.images].filter(i => i.complete && i.naturalWidth === 0).map(i => i.getAttribute('src')),
  h1: document.querySelectorAll('h1').length,
  text: document.body.innerText.trim().length,
  clipped: [...document.querySelectorAll('h1, h2, h3, .btn')].filter(e => e.scrollWidth > e.clientWidth + 2).length,
})"""


def _apart(fn):
    """Run fn on a thread of its own: Playwright's sync API refuses to start on a thread that already drives one."""
    box: dict = {}

    def work():
        try:
            box["value"] = fn()
        except BaseException as e:  # noqa: BLE001
            box["error"] = e
    t = threading.Thread(target=work, name="orion-agency-render")
    t.start()
    t.join()
    if "error" in box:
        raise box["error"]
    return box["value"]


# The last two let a headless Chrome draw WebGL (the 3D client builds) on a PC whose graphics driver it distrusts.
ARGS = ["--allow-file-access-from-files", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"]


def _browser(p):
    try:
        return p.chromium.launch(executable_path=chrome_path(), headless=True, args=ARGS)
    except Exception:  # noqa: BLE001  (no Chrome found: Playwright's own Chromium, if installed)
        return p.chromium.launch(headless=True, args=ARGS)


def shoot(out: Path) -> dict:
    """Screenshots of every page of out/redesign at desktop and phone size, plus a check that each holds together.

    The home page's pictures are after-<size>.jpg (used by the comparison and the report); the others are in pages/.
    """
    return _apart(lambda: _shoot(out))


def _shoot(out: Path) -> dict:
    from playwright.sync_api import sync_playwright
    site = out / "redesign"
    files = sorted(site.glob("*.html"), key=lambda f: (f.name != "index.html", f.name))
    (out / "pages").mkdir(exist_ok=True)
    for old in (out / "pages").glob("*.jpg"):              # pictures of an earlier build's pages
        old.unlink()
    problems: list[str] = []
    with sync_playwright() as p:
        browser = _browser(p)
        try:
            for name, (viewport, scale) in SIZES.items():
                page = browser.new_page(viewport=viewport, device_scale_factor=scale, reduced_motion="reduce")
                for f in files:
                    home, where = f.name == "index.html", f"{f.stem} on {name}"
                    page.goto(f.as_uri(), wait_until="load", timeout=30000)
                    # Pictures further down are lazy on the real page; a screenshot does not scroll, so load them now.
                    page.evaluate("""async () => { await document.fonts.ready;
                        const imgs = [...document.images]; imgs.forEach(i => { i.loading = 'eager'; });
                        await Promise.all(imgs.map(i => i.complete ? 0 : new Promise(r => { i.onload = i.onerror = r; setTimeout(r, 4000); }))); }""")
                    page.wait_for_timeout(200)
                    if home and "o3d-showpiece" in f.read_text(encoding="utf-8", errors="replace"):
                        try:                               # a 3D opening: wait until its model is on the stage
                            page.wait_for_function("document.documentElement.classList.contains('o3d-model') || "
                                                   "document.documentElement.classList.contains('no-3d')", timeout=25000)
                            page.wait_for_timeout(900)
                        except Exception:  # noqa: BLE001
                            problems.append(f"{where}: the 3D opening did not start")
                    facts = page.evaluate(CHECK)
                    if facts["overflow"]:
                        problems.append(f"{where}: wider than the screen")
                    if facts["broken"]:
                        problems.append(f"{where}: {len(facts['broken'])} picture(s) did not load")
                    if facts["h1"] != 1 or facts["text"] < 120:
                        problems.append(f"{where}: page is missing its heading or text")
                    if facts["clipped"]:
                        problems.append(f"{where}: {facts['clipped']} heading(s) or button(s) cut off")
                    page.add_style_tag(content=".concept{display:none!important}")
                    if home:
                        page.screenshot(path=str(out / f"after-{name}.jpg"), type="jpeg", quality=86)
                    page.add_style_tag(content=".callbar{display:none!important}.top{position:static!important}")
                    height = min(int(page.evaluate("document.documentElement.scrollHeight")), 9000)
                    target = out / f"after-{name}-full.jpg" if home else out / "pages" / f"{f.stem}-{name}.jpg"
                    page.screenshot(path=str(target), type="jpeg", quality=80 if home else 70, full_page=True,
                                    clip={"x": 0, "y": 0, "width": viewport["width"], "height": height})
                page.close()
        finally:
            browser.close()
    return {"problems": problems, "pages": len(files)}


FOOTER = ('<div style="width:100%%;font:7.5pt Segoe UI,Arial,sans-serif;color:#8a8f98;padding:0 17mm;display:flex;'
          'justify-content:space-between"><span>%s</span><span>%s · <span class="pageNumber"></span> / '
          '<span class="totalPages"></span></span></div>')


def _render(html: str, out: Path, name: str, size: tuple[int, int] | None, pdf: bool = False,
            foot: tuple[str, str] = ("", "")) -> Path:
    """Render one of our own templates (written next to its pictures so relative links work)."""
    return _apart(lambda: _render_now(html, out, name, size, pdf, foot))


def _render_now(html: str, out: Path, name: str, size: tuple[int, int] | None, pdf: bool, foot: tuple[str, str]) -> Path:
    from playwright.sync_api import sync_playwright
    src = out / f"{name}.html"
    src.write_text(html, encoding="utf-8")
    with sync_playwright() as p:
        browser = _browser(p)
        try:
            page = browser.new_page(viewport={"width": (size or (1000, 1400))[0], "height": (size or (1000, 1400))[1]},
                                    device_scale_factor=1)
            page.goto(src.as_uri(), wait_until="load", timeout=30000)
            page.evaluate("document.fonts.ready")
            page.wait_for_timeout(200)
            if pdf:
                target = out / f"{name}.pdf"
                page.pdf(path=str(target), format="A4", print_background=True, display_header_footer=True,
                         header_template="<span></span>", footer_template=FOOTER % (escape(foot[0]), escape(foot[1])),
                         margin={"top": "15mm", "bottom": "17mm", "left": "17mm", "right": "17mm"})
            else:
                target = out / f"{name}.jpg"
                page.screenshot(path=str(target), type="jpeg", quality=88)
        finally:
            browser.close()
    return target


def _business() -> dict:
    b = dict(config.get("leads.business", {}) or {})
    b.setdefault("name", config.get("owner.name", ""))
    return b


def compare(out: Path, name: str, domain: str, stock: bool = False, judged: dict | None = None) -> Path:
    """One picture to attach to an email: their site now beside the proposal, desktop and phone, each with the score
    the same checks gave it (shown only when the proposal measured better: the picture is an argument, not a boast)."""
    html = ENV.get_template("compare.html").render(name=name, domain=domain, me=_business(), judged=judged if (judged or {}).get("better") else None,
                                                   mobile=(out / "before-mobile.jpg").exists(), stock=stock)
    return _render(html, out, "compare", (1600, 730))


def report(out: Path, audit: dict, name: str, redesign: bool) -> Path:
    """The audit as a document the owner can send: scores, every finding with why it matters, the proposal."""
    cats = [{"id": a, "name": n, "score": audit["scores"]["areas"][a],
             "findings": [f for f in audit["findings"] if f["area"] == a]} for a, (n, _) in audit_mod.CATEGORIES.items()]
    d = audit["facts"]["desktop"]
    html = ENV.get_template("report.html").render(
        name=name, url=audit["url"], domain=audit["content"]["domain"], health=audit["scores"]["health"], cats=cats,
        top=audit["findings"][:3], count=len(audit["findings"]), redesign=redesign, me=_business(),
        date=datetime.now().strftime("%d %B %Y").lstrip("0"), mobile=(out / "before-mobile.jpg").exists(),
        measured={"load": f"{d['load'] / 1000:.1f} s", "requests": d["requests"],
                  "weight": f"{d['bytes'] / 1e6:.1f} MB" if d["bytes"] > 20000 else ""})
    me = _business()
    return _render(html, out, "report", None, pdf=True,
                   foot=(" · ".join(x for x in (me.get("name"), me.get("website")) if x), audit["content"]["domain"]))
