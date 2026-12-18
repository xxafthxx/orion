"""Take screenshots of live web pages (desktop or phone), with a small cache."""
from __future__ import annotations

import hashlib
import logging
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

from ..config import DATA, settings

log = logging.getLogger(__name__)
CACHE = DATA / "media" / "cache"
SHOTS = DATA / "media" / "screenshots"

DEVICES = {
    "desktop": {"viewport": {"width": 1440, "height": 900}, "device_scale_factor": 1},
    "phone": {"viewport": {"width": 390, "height": 844}, "device_scale_factor": 2, "is_mobile": True,
              "has_touch": True,
              "user_agent": "Mozilla/5.0 (Linux; Android 14; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/126.0 Mobile Safari/537.36"},
}


def screenshot(url: str, device: str = "desktop", full_page: bool = False, out: Path | None = None,
               max_age_days: float | None = None) -> Path:
    """Screenshot a page. With max_age_days, reuse a cached shot younger than that."""
    if device not in DEVICES:
        raise ValueError(f"device must be one of {list(DEVICES)}")
    key = hashlib.sha1(f"{url}|{device}|{full_page}".encode()).hexdigest()[:16]
    if out is None:
        CACHE.mkdir(parents=True, exist_ok=True)
        out = CACHE / f"{key}-{device}.png"
        if max_age_days is not None and out.exists() and time.time() - out.stat().st_mtime < max_age_days * 86400:
            return out
    out.parent.mkdir(parents=True, exist_ok=True)
    channel = settings()["browser"].get("channel") or None
    with sync_playwright() as p:
        browser = p.chromium.launch(channel=channel, headless=True)
        try:
            ctx = browser.new_context(**DEVICES[device])
            page = ctx.new_page()
            page.goto(url, wait_until="networkidle", timeout=45000)
            # Nudge lazy-loaded images, then return to the top.
            page.evaluate("""async () => {
                document.documentElement.style.scrollBehavior = 'auto';
                for (let y = 0; y < document.body.scrollHeight; y += 600) {
                    window.scrollTo({top: y, behavior: 'instant'}); await new Promise(r => setTimeout(r, 120)); }
                window.scrollTo({top: 0, behavior: 'instant'}); }""")
            page.wait_for_timeout(1200)
            page.evaluate("window.scrollTo({top: 0, behavior: 'instant'})")
            page.screenshot(path=str(out), full_page=full_page)
        finally:
            browser.close()
    log.info("Screenshot %s (%s) -> %s", url, device, out)
    return out


def capture_for_post(url: str, device: str, post_id: int) -> Path:
    SHOTS.mkdir(parents=True, exist_ok=True)
    return screenshot(url, device, out=SHOTS / f"post{post_id}-{device}-{datetime.now():%Y%m%d-%H%M%S}.png")
