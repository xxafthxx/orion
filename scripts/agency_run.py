"""Audit one website and build its redesign without ORION running: the same code the tools use.

    .venv\\Scripts\\python.exe scripts\\agency_run.py https://example.co.uk --niche plumber --location "Leeds UK"
    .venv\\Scripts\\python.exe scripts\\agency_run.py https://example.co.uk --out C:\\temp\\try   # anywhere but data/leads

Opens its own visible Chrome with a throwaway profile (ORION's research window keeps its own) and closes it.
"""
import argparse
import json
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("url")
    ap.add_argument("--niche", default="")
    ap.add_argument("--location", default="")
    ap.add_argument("--out", default="")
    ap.add_argument("--audit-only", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")     # a Windows console cannot print Cyrillic otherwise
    from playwright.sync_api import sync_playwright
    from orion.agency import folder, pipeline
    url = a.url if a.url.startswith("http") else "https://" + a.url
    domain = (urlparse(url).netloc or "").lower().removeprefix("www.")
    out = Path(a.out) if a.out else folder(domain)
    with tempfile.TemporaryDirectory(prefix="orion-agency-") as profile, sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(profile, channel="chrome", headless=False, no_viewport=True,
                                                   args=["--window-size=1280,900", "--no-first-run"])
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            run = lambda fn: fn(page)  # noqa: E731
            result = pipeline.audit_site(run, url, out)
            if not result:
                print("The site did not load.")
                return 1
            print(f"Health {result['scores']['health']}/100", result["scores"]["areas"])
            for f in result["findings"]:
                print(f"  [{f['area']}] -{f['points']}: {f['title']}")
            if not a.audit_only:
                meta = pipeline.redesign(run, out, a.niche, a.location, say=print)
                print(json.dumps(meta, ensure_ascii=False, indent=1))
        finally:
            ctx.close()
    print("Folder:", out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
