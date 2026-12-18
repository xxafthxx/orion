"""Build ORION's section library to look through: every design of every kind of section, in one place.

    .venv\\Scripts\\python.exe scripts\\section_catalogue.py                  # -> data\\library\\index.html (open it in a browser)
    .venv\\Scripts\\python.exe scripts\\section_catalogue.py --open           # ... and open it
    .venv\\Scripts\\python.exe scripts\\section_catalogue.py --offline        # drawn stand-ins instead of stock photographs
    .venv\\Scripts\\python.exe scripts\\section_catalogue.py --shots words reviews   # also photograph these pages, desktop and phone
    .venv\\Scripts\\python.exe scripts\\section_catalogue.py --one depot --out C:\\temp\\cat   # every design on one page in one look

The library itself is orion/agency/library.py (ORION opens it with "show me the section library"). Its content is a
made-up firm, "Sample & Sons", there to show the designs; a real site only ever gets its own words and pictures.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from orion.agency import library, looks  # noqa: E402


def build(look: str, out: Path) -> Path:
    """Every design on one page in one look (out/redesign/catalogue.html). The tests use this."""
    return library.catalogue(look, out)


def shots(page: Path, look: str = "", motion: bool = False) -> list[Path]:
    """Photograph a page at desktop and phone width, in slices, beside it. With `motion` the page is scrolled first,
    as a visitor would, so what is photographed is what has come into view."""
    from playwright.sync_api import sync_playwright
    from orion.agency import render
    out = []
    with sync_playwright() as p:
        b = render._browser(p)
        for name, width in (("desktop", 1440), ("phone", 390)):
            pg = b.new_page(viewport={"width": width, "height": 900}, device_scale_factor=1, reduced_motion="no-preference" if motion else "reduce")
            pg.goto(page.as_uri() + (f"#look={look}" if look else ""), wait_until="load")
            pg.evaluate("""async () => { await document.fonts.ready; const imgs = [...document.images]; imgs.forEach(i => { i.loading = 'eager'; });
                await Promise.all(imgs.map(i => i.complete ? 0 : new Promise(r => { i.onload = i.onerror = r; setTimeout(r, 6000); }))); }""")
            pg.add_style_tag(content=".concept{display:none!important}")
            pg.wait_for_timeout(400)
            height = int(pg.evaluate("document.documentElement.scrollHeight"))
            wide = bool(pg.evaluate("document.documentElement.scrollWidth > innerWidth + 2"))
            errors = pg.evaluate("window.__errors || []")
            step = 3600
            for n, top in enumerate(range(0, height, step)):
                f = page.parent / f"{page.stem}-{look or 'look'}-{name}-{n + 1}.jpg"
                pg.screenshot(path=str(f), type="jpeg", quality=80, full_page=True, clip={"x": 0, "y": top, "width": width, "height": min(step, height - top)})
                out.append(f)
            print(f"  {page.stem} {name}: {height} px tall{' — SCROLLS SIDEWAYS' if wide else ''}{' — script errors: ' + str(errors) if errors else ''}")
            pg.close()
        b.close()
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="", help="where to write (default data/library)")
    ap.add_argument("--look", default="studio", help="the look the library opens in")
    ap.add_argument("--offline", action="store_true", help="drawn stand-ins instead of stock photographs")
    ap.add_argument("--open", action="store_true")
    ap.add_argument("--one", default="", help="instead: every design on one page in this look")
    ap.add_argument("--shots", nargs="*", default=None, help="photograph these library pages (all when none is named)")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if a.one:
        page = build(a.one, Path(a.out) if a.out else ROOT / "data" / "leads" / "_samples" / "sections" / a.one)
        print(a.one, "->", page)
        if a.shots is not None:
            shots(page)
        sys.exit(0)
    assert a.look in looks.LOOKS, f"no such look: {a.look}"
    front = library.build(Path(a.out) if a.out else library.ROOT, a.look, photos=not a.offline, say=print)
    print("library ->", front)
    if a.shots is not None:
        for f in sorted((front.parent / "pages").glob("*.html")):
            if not a.shots or f.stem in a.shots:
                shots(f, a.look)
    if a.open:
        import webbrowser
        webbrowser.open(front.as_uri())
