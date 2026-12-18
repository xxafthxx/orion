"""The mind map inside the real HUD: fly-in, morph, interaction and the reverse zoom, in headless Chromium.

Starts a private ORION copy (test mode, temporary data folder, generated fixture vault) on port 8792, opens the real
HUD, clicks Mind map, and checks the transition phases, hover/click/neighbour/search/orbit/zoom, Esc back to the core,
the old /mindmap.html bookmark hand-off, and that no page or console errors happened. Screenshots of each stage go to
data/mindmap-check/. With --live it also says "Show me the mind map" through the real language model and checks that
the voice tool opens the map in the HUD, then "close the mind map" closes it.

    .venv\\Scripts\\python.exe -m scripts.check_mindmap_browser [--live]
"""
from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config, security  # noqa: E402

PORT = 8792
SHOTS = ROOT / 'data' / 'mindmap-check'
FOLDERS = ['Projects', 'Ideas', 'Learning', 'Health', 'People']


def fixture_vault(folder: Path, count: int = 140) -> None:
    """`count` notes in five folders, wikilinks between them and shared tags (for suggested relationships)."""
    for i in range(count):
        f = FOLDERS[i % len(FOLDERS)]
        links = {(i * 7 + 3) % count, (i // 5) * 5 % count}
        if i % 3 == 0:
            links.add((i + 11) % count)
        body = ' '.join(f'[[Note {j:03d}]]' for j in sorted(links) if j != i)
        tag = f'#topic{i % 9}' if i % 4 == 0 else ''
        (folder / f).mkdir(parents=True, exist_ok=True)
        (folder / f / f'Note {i:03d}.md').write_text(f'{tag}\nA {f.lower()} memory number {i}.\n{body}\n', encoding='utf-8')
    (folder / 'Design.md').write_text('[[Learning]] [[Projects/Note 000]]\nA glowing constellation.', encoding='utf-8')
    (folder / 'Learning.md').write_text('[[Design]]\n<script>alert("unsafe")</script>', encoding='utf-8')


def start_copy(work: Path, count: int = 140) -> subprocess.Popen:
    data = work / 'data'
    data.mkdir(parents=True)
    vault = work / 'Vault'
    fixture_vault(vault, count)
    env = {**os.environ, 'ORION_PORT': str(PORT), 'ORION_TEST': '1', 'ORION_DATA_DIR': str(data),
           'ORION_MODELS_DIR': str(config.MODELS), 'PYTHONIOENCODING': 'utf-8'}
    subprocess.run([sys.executable, '-c', f'from orion import store; store.init(); store.kv_set("mind_map_vault", {str(vault)!r})'],
                   cwd=str(ROOT), env=env, check=True)
    log = open(work / 'instance.log', 'w', encoding='utf-8')
    proc = subprocess.Popen([sys.executable, '-m', 'orion', '--no-window'], cwd=str(ROOT), env=env, stdout=log,
                            stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    for _ in range(160):
        try:
            socket.create_connection(('127.0.0.1', PORT), 0.5).close()
            return proc
        except OSError:
            if proc.poll() is not None:
                break
            time.sleep(0.5)
    proc.kill()
    raise RuntimeError('The private ORION copy did not start; see ' + str(work / 'instance.log'))


def mean_diff(a: Path, b: Path) -> float:
    from PIL import Image, ImageChops, ImageStat
    def core(p):                                  # the core's own square; Aria walks around outside it
        im = Image.open(p).convert('L')
        w, h = im.size
        return im.crop((int(w * .3), int(h * .28), int(w * .7), int(h * .68))).resize((160, 160))
    x, y = core(a), core(b)
    return ImageStat.Stat(ImageChops.difference(x, y)).mean[0]


def run(live: bool, count: int = 140) -> None:
    from playwright.sync_api import sync_playwright, expect
    SHOTS.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='orion-mindmap-check-'))
    proc = start_copy(work, count)
    try:
        key = security.read_access_key(work / 'data' / security.KEY_FILE)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(),
                                         args=['--enable-unsafe-swiftshader', '--autoplay-policy=no-user-gesture-required'])
            context = browser.new_context(viewport={'width': 1600, 'height': 950})
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
            page.on('console', lambda m: m.type == 'error' and errors.append(f'console: {m.text}'))
            # idle=0: the body stands still in its T-pose, so two screenshots of it match (the idle clip shifts its weight)
            page.goto(f'http://127.0.0.1:{PORT}/?idle=0#orion-key={key}')
            expect(page.locator('#chip-link')).to_have_class(__import__('re').compile(r'\bok\b'), timeout=30000)
            errors.clear()          # the HUD's first session probe answers 401 before it signs in; that is expected
            stage = page.locator('#stage')
            canvas = page.locator('#core')
            mind = lambda: canvas.get_attribute('data-mind')
            k = lambda: float(canvas.get_attribute('data-mind-k') or 0)

            def at(cond: str, timeout=20000):
                page.wait_for_function(f'() => {{ const c = document.querySelector("#core"); const k = +(c.dataset.mindK || 0); '
                                       f'const m = c.dataset.mind; return {cond}; }}', timeout=timeout)

            # the body forms out of the core and greets once; both "home" shots wait until it stands idle (or until the
            # plain core is back when the body is switched off), so they do not depend on how fast the page loaded
            settled = '() => ["idle", "core"].includes(document.querySelector("#core").dataset.figure)'
            page.wait_for_function(settled, timeout=60000)
            page.wait_for_timeout(500)
            stage.screenshot(path=str(SHOTS / '0-core.png'))
            page.locator('#mind-open').click()
            at('m === "opening"')
            for name, cond in [('1-open-early', 'k >= 0.12'), ('2-open-middle', 'k >= 0.45'), ('3-open-late', 'k >= 0.8')]:
                at(f'm === "open" || {cond}')
                stage.screenshot(path=str(SHOTS / f'{name}.png'))
            at('m === "open"')
            page.wait_for_timeout(700)
            stage.screenshot(path=str(SHOTS / '4-map.png'))
            assert page.title() == 'ORION', page.title()
            expect(page.locator('.mm-count')).to_contain_text(f'{count + 2} notes')
            fps = page.evaluate('''() => new Promise(r => { let n = 0; const t0 = performance.now();
                const f = () => { n++; if (performance.now() - t0 < 2000) requestAnimationFrame(f); else r(n / 2); };
                requestAnimationFrame(f); })''')

            box = canvas.bounding_box()
            labels = page.locator('.mm-label:not([hidden])')
            assert labels.count() >= 5, labels.count()
            def pos(loc):
                return float(loc.get_attribute('data-x')), float(loc.get_attribute('data-y'))
            first = labels.first
            title, (x, y) = first.text_content(), pos(first)
            page.mouse.move(box['x'] + x, box['y'] + y)
            expect(page.locator('.mm-tip.on b')).to_have_text(title, timeout=5000)
            stage.screenshot(path=str(SHOTS / '5-hover.png'))
            page.mouse.click(box['x'] + x, box['y'] + y)
            expect(page.locator('.mm-card h3')).to_have_text(title)
            expect(page.locator('.mm-links button').first).to_be_visible()
            page.wait_for_timeout(1600)                      # the camera glides to the focused note
            stage.screenshot(path=str(SHOTS / '6-focus.png'))
            neighbour = page.locator('.mm-links button').first
            other = neighbour.evaluate('b => b.firstChild.textContent')
            neighbour.click()
            expect(page.locator('.mm-card h3')).to_have_text(other)

            # orbit and zoom move the projected stars
            page.mouse.click(box['x'] + 30, box['y'] + box['height'] - 120)   # empty space clears the focus
            page.wait_for_timeout(1200)
            before = page.evaluate('() => [...document.querySelectorAll(".mm-label:not([hidden])")].map(l => [l.dataset.id, +l.dataset.x, +l.dataset.y])')
            cx, cy = box['x'] + box['width'] / 2, box['y'] + box['height'] / 2
            page.mouse.move(cx, cy)
            page.mouse.down()
            page.mouse.move(cx + 160, cy + 40, steps=10)
            page.mouse.up()
            page.mouse.wheel(0, -500)
            page.wait_for_timeout(1200)
            after = dict((i, (x, y)) for i, x, y in page.evaluate('() => [...document.querySelectorAll(".mm-label:not([hidden])")].map(l => [l.dataset.id, +l.dataset.x, +l.dataset.y])'))
            moved = [abs(after[i][0] - x) + abs(after[i][1] - y) for i, x, y in before if i in after]
            assert moved and max(moved) > 30, moved
            stage.screenshot(path=str(SHOTS / '7-orbit-zoom.png'))

            # search, safe preview text, suggestion evidence
            page.locator('.mm-search').fill('Learning')
            page.locator('.mm-search').press('Enter')
            expect(page.locator('.mm-card h3')).to_have_text('Learning')
            expect(page.locator('.mm-preview')).to_contain_text('<script>')
            page.locator('.mm-search').fill('Note 000')
            page.locator('.mm-search').press('Enter')
            expect(page.locator('.mm-links')).to_contain_text('Linked in your notes')
            page.locator('.mm-search').fill('')
            page.locator('.mm-search').blur()

            # a resize while the map is open must keep it working
            page.set_viewport_size({'width': 1200, 'height': 800})
            page.wait_for_timeout(400)
            page.set_viewport_size({'width': 1600, 'height': 950})
            page.wait_for_timeout(400)

            page.keyboard.press('Escape')
            at('m === "closing"')
            for name, cond in [('8-close-early', 'k <= 0.8'), ('9-close-middle', 'k <= 0.5'), ('10-close-late', 'k <= 0.15')]:
                at(f'm === "idle" || {cond}')
                stage.screenshot(path=str(SHOTS / f'{name}.png'))
            at('m === "idle"')
            page.wait_for_function(settled, timeout=60000)
            page.wait_for_timeout(500)
            stage.screenshot(path=str(SHOTS / '11-core-again.png'))
            assert page.locator('.mm-layer').evaluate('e => e.hidden')
            home, back, away = (mean_diff(SHOTS / '0-core.png', SHOTS / n) for n in ('0-core.png', '11-core-again.png', '4-map.png'))
            assert back < away * 0.6, (back, away)

            # the old bookmark page hands off to this HUD instead of opening a second viewer
            old = context.new_page()
            old.goto(f'http://127.0.0.1:{PORT}/mindmap.html')
            page.bring_to_front()                       # a background tab pauses its animation frames
            at('m === "opening" || m === "open"')
            at('m === "open"')
            page.locator('.mm-close').click()
            at('m === "idle"')

            if live:
                sys.path.insert(0, str(ROOT / 'scripts'))
                from concurrent.futures import ThreadPoolExecutor
                from scripts.ask import ask as ask_async

                def ask(text, **kw):          # Playwright's sync API owns this thread's event loop
                    with ThreadPoolExecutor(1) as pool:
                        return pool.submit(lambda: asyncio.run(ask_async(text, **kw))).result()
                result = ask('Show me the mind map', port=PORT, data_dir=work / 'data', quiet=True)
                print('LIVE open:', [(t['name'], t['ok']) for t in result['tools']], '|', ' '.join(r['text'] for r in result['replies'])[:300])
                assert any(t['name'] == 'mind_map' and t['ok'] for t in result['tools']), result
                at('m === "open"', timeout=30000)
                stage.screenshot(path=str(SHOTS / '12-live-open.png'))
                result = ask('Close the mind map', port=PORT, data_dir=work / 'data', quiet=True)
                print('LIVE close:', [(t['name'], t['ok']) for t in result['tools']], '|', ' '.join(r['text'] for r in result['replies'])[:300])
                assert any(t['name'] == 'mind_map' and t['ok'] for t in result['tools']), result
                at('m === "idle"', timeout=30000)

            # A link error is expected only if the private copy restarts; anything else fails the check.
            bad = [e for e in errors if 'favicon' not in e]
            assert not bad, bad
            browser.close()
        print(f'PASS: in-HUD mind map; fly-in/morph phases, hover tip, click focus, neighbour, search, safe preview, '
              f'orbit/zoom, resize, Esc reverse zoom back to the core (diff {back:.1f} vs map {away:.1f}), old bookmark '
              f'hand-off{", live voice open/close" if live else ""}; {fps:.0f} fps in headless SwiftShader with {count + 2} notes; no page errors. '
              f'Screenshots: {SHOTS}', flush=True)
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--live', action='store_true', help='also open and close it by asking the real language model')
    ap.add_argument('--notes', type=int, default=140, help='fixture size; large values check frame rate and caps')
    args = ap.parse_args()
    run(args.live, args.notes)
