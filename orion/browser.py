"""ORION's own visible Chrome window for research (Playwright, dedicated profile in data/chrome-research).

A real, visible Chrome at a normal pace: no stealth, no fingerprint tricks, no captcha bypass.
All Playwright calls run on one dedicated thread, because its sync API is bound to the thread that started it.
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor

from .config import DATA
from . import control
from .tools import windows

log = logging.getLogger(__name__)


class _Page:
    """Gate each browser operation, including mouse/locator calls, on the owning task."""
    def __init__(self, value):
        self.value = value

    @staticmethod
    def wrap(value):
        return _Page(value) if type(value).__module__.startswith("playwright.") else value

    def __getattr__(self, name):
        control.check()
        value = getattr(self.value, name)
        if not callable(value):
            return self.wrap(value)
        def call(*args, **kwargs):
            control.check()
            result = value(*args, **kwargs)
            control.check()
            return self.wrap(result)
        return call


class ResearchBrowser:
    def __init__(self) -> None:
        self._ex = ThreadPoolExecutor(max_workers=1, thread_name_prefix="orion-browser")
        self._pw = None
        self._ctx = None
        self._page = None

    def run(self, fn):
        """Run fn(page) on the browser thread and return its result."""
        token = control.current()
        def work():
            with control.use(token):
                control.check()
                page = self._ensure()
                page.set_default_timeout(5000)
                page.set_default_navigation_timeout(10000)
                control.check()
                try:
                    result = fn(_Page(page))
                    control.check()
                    return result
                except control.Cancelled:
                    self._close()
                    raise
        return self._ex.submit(work).result()

    def _ensure(self):
        if self._page is not None:
            try:
                self._page.title()
                return self._page
            except Exception:  # noqa: BLE001  (window was closed by hand)
                self._close()
        from playwright.sync_api import sync_playwright
        x, y, w, h = windows.right_pane()
        self._pw = sync_playwright().start()
        self._ctx = self._pw.chromium.launch_persistent_context(
            str(DATA / "chrome-research"), channel="chrome", headless=False, no_viewport=True,
            args=[f"--window-position={x},{y}", f"--window-size={w},{h}", "--no-first-run",
                  "--no-default-browser-check"])
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self._page

    def _close(self) -> None:
        for obj, meth in ((self._ctx, "close"), (self._pw, "stop")):
            try:
                if obj:
                    getattr(obj, meth)()
            except Exception:  # noqa: BLE001
                pass
        self._pw = self._ctx = self._page = None

    def close(self) -> None:
        try:
            self._ex.submit(self._close).result(timeout=15)
        except Exception:  # noqa: BLE001
            pass


research = ResearchBrowser()
