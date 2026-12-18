"""Private, short-lived static browser smoke check, owned by the coding job process tree."""
import argparse
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading


def check(root: Path, report: Path):
    from playwright.sync_api import sync_playwright
    from .config import chrome_path

    class Quiet(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    report.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(Quiet, directory=str(root)))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    errors, views = [], []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(executable_path=chrome_path(), headless=True)
            try:
                page = browser.new_page(reduced_motion="reduce")
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("response", lambda response: errors.append(f"HTTP {response.status}: {response.url}")
                        if response.status >= 400 and "127.0.0.1" in response.url else None)
                for width in (390, 768, 1440):
                    page.set_viewport_size({"width": width, "height": 900})
                    page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="networkidle", timeout=25000)
                    metrics = page.evaluate("""() => ({
                        text: document.body.innerText.trim().length,
                        overflow: document.documentElement.scrollWidth > innerWidth + 2,
                        headings: document.querySelectorAll('h1').length,
                        overflowElements: [...document.querySelectorAll('body *')].map(e => {
                            const r = e.getBoundingClientRect(), s = getComputedStyle(e);
                            return {element: e.tagName.toLowerCase() + (e.className && typeof e.className === 'string'
                                ? '.' + e.className.trim().replace(/\s+/g, '.') : ''),
                                width: Math.round(r.width), right: Math.round(r.right),
                                paddingLeft: s.paddingLeft, paddingRight: s.paddingRight};
                        }).filter(e => e.width > innerWidth + 2 || e.right > innerWidth + 2).slice(0, 3),
                        brokenAnchors: [...document.querySelectorAll('a[href^="#"]')]
                            .filter(a => a.getAttribute('href').length > 1 &&
                                !document.getElementById(decodeURIComponent(a.getAttribute('href').slice(1))))
                            .map(a => a.getAttribute('href')),
                        brokenImages: [...document.images].filter(i => i.complete && !i.naturalWidth).length,
                        inaccessibleNav: [...document.querySelectorAll('nav')].some(nav => {
                            const visible = el => el.getClientRects().length && getComputedStyle(el).visibility !== 'hidden';
                            const links = [...nav.querySelectorAll('a')];
                            return links.length > 2 && links.filter(visible).length < 2 &&
                                ![...(nav.closest('header') || nav).querySelectorAll('button')].some(visible);
                        })
                    })""")
                    page.screenshot(path=str(report / f"{width}.png"), full_page=True)
                    views.append({"width": width, **metrics})
                    if metrics["overflow"]:
                        errors.append(f"Horizontal overflow at {width}px; fix responsible width/padding, not just overflow hiding: "
                                      + json.dumps(metrics["overflowElements"]))
                    if metrics["brokenAnchors"]:
                        errors.append(f"Broken section links: {metrics['brokenAnchors']}")
                    if metrics["brokenImages"]:
                        errors.append(f"Broken images at {width}px")
                    if metrics["inaccessibleNav"]:
                        errors.append(f"Navigation links are hidden with no visible menu button at {width}px")
                    if metrics["text"] < 20:
                        errors.append(f"Empty or near-empty page at {width}px")
            finally:
                browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
    result = {"ok": not errors, "errors": sorted(set(errors)), "views": views,
              "screenshots": str(report), "scope": "runtime, visible text, horizontal overflow; not design approval"}
    (report / "report.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    result = check(args.root.resolve(), args.report)
    print(json.dumps(result if result["ok"] else {"ok": False, "errors": result["errors"],
                                                "report": result["screenshots"]}))
    raise SystemExit(0 if result["ok"] else 1)
