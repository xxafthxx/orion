"""Approve a draft by clicking the real button on the review pages inside the HUD, in headless Chromium.

Regression for 24 Nov 2026: every Approve click answered {"error": "Forbidden origin"}, because the pages were sent
with Referrer-Policy: no-referrer, which makes a browser put "Origin: null" on an HTML form POST.

Uses a private ORION copy (test mode, temporary data folder) and a temporary COPY of the marketing queue: the real
queue is counted before and after and must not change. Nothing is posted (a test copy has no runner).

    .venv\\Scripts\\python.exe -m scripts.check_review_approve_browser
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import unquote
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config, security  # noqa: E402

SKIP = shutil.ignore_patterns('__pycache__', '.venv', 'venv', '*.log', 'tests', '.git', 'chrome-profile', 'browser')


def counts(marketing: Path) -> dict:
    """Posts per status, read straight from that queue's own database file (read-only)."""
    import sqlite3
    from contextlib import closing
    with closing(sqlite3.connect((marketing / 'data' / 'agent.db').as_uri() + '?mode=ro', uri=True)) as c:
        return dict(c.execute('SELECT status, COUNT(*) FROM posts GROUP BY status').fetchall())


def run() -> None:
    from playwright.sync_api import sync_playwright
    from orion.marketing import config as mconfig
    real_before = counts(mconfig.ROOT)
    work = Path(tempfile.mkdtemp(prefix='orion-approve-check-'))
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    proc = None
    try:
        queue = work / 'marketing'
        shutil.copytree(mconfig.ROOT, queue, ignore=SKIP)
        before = counts(queue)
        assert before.get('draft', 0) > 0, f'the copied queue has no draft to approve: {before}'
        data = work / 'data'
        data.mkdir()
        env = {**os.environ, 'ORION_PORT': str(port), 'ORION_TEST': '1', 'ORION_DATA_DIR': str(data),
               'ORION_MODELS_DIR': str(config.MODELS), 'ORION_MARKETING_PATH': str(queue), 'PYTHONIOENCODING': 'utf-8'}
        log = open(work / 'instance.log', 'w', encoding='utf-8')
        proc = subprocess.Popen([sys.executable, '-m', 'orion', '--no-window'], cwd=str(ROOT), env=env, stdout=log,
                                stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        for _ in range(160):
            try:
                socket.create_connection(('127.0.0.1', port), 0.5).close()
                break
            except OSError:
                assert proc.poll() is None, 'the private copy exited: ' + (work / 'instance.log').read_text(errors='replace')[-600:]
                time.sleep(0.5)
        key = security.read_access_key(data / security.KEY_FILE)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=config.chrome_path())
            page = browser.new_page(viewport={'width': 1500, 'height': 900})
            page.goto(f'http://127.0.0.1:{port}/#orion-key={key}')
            page.wait_for_function("document.title === 'ORION'")
            page.wait_for_timeout(1500)
            # The Review window is a same-origin iframe on the HUD page; this is that situation exactly.
            page.evaluate("""() => { const f = document.createElement('iframe'); f.id = 'approve-check';
                f.src = '/marketing/'; f.style.cssText = 'position:fixed;inset:60px;width:90%;height:80%;z-index:9999';
                document.body.append(f); }""")
            frame = page.frame_locator('#approve-check')
            button = frame.locator('form[action$="/approve"] button').first
            try:
                button.wait_for(timeout=8000)             # drafts are listed on the first page, or one brand deeper
            except Exception:  # noqa: BLE001
                links = frame.locator('a[href*="/brand/"]')
                assert links.count(), 'no Approve button and no brand page: ' + frame.locator('body').inner_text()[:300]
                links.first.click()
                button.wait_for(timeout=15000)
            with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith('/approve')) as sent:
                button.click()
            response = sent.value
            origin = response.request.headers.get('origin')
            assert response.status != 403, f'Approve was refused ({response.status}); the browser sent Origin: {origin}'
            page.wait_for_timeout(1500)
            body = frame.locator('body').inner_text()
            flash = unquote((response.headers.get('location') or '').partition('?')[2]).replace('msg=', '').replace('err=', 'refused: ')
            assert 'Forbidden origin' not in body, body[:200]
            browser.close()
        after = counts(queue)
        # The click must reach the approve handler: the draft is approved, or the page explains why it was not.
        refused = flash if flash.startswith('refused') else ''
        assert after.get('draft', 0) == before['draft'] - 1 or refused, f'nothing happened: {before} -> {after}'
        real_after = counts(mconfig.ROOT)
        assert real_after == real_before, f'the REAL queue changed: {real_before} -> {real_after}'
        print(f"PASS Approve click inside the HUD: Origin {origin}, status {response.status}; "
              f"answer '{flash[:60]}'; copied queue drafts {before['draft']} -> {after.get('draft', 0)}"
              + (f" ({refused[:160]})" if refused else "")
              + f"; real queue untouched {real_after}")
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(15)
            except Exception:  # noqa: BLE001
                proc.kill()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    run()
