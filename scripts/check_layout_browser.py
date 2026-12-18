"""Real HUD in headless Chromium: hideable side panels and the full-height core (dock over the stage's bottom).

Reuses check_mindmap_browser.start_copy (private ORION copy, test mode, temporary data, port 8792). Screenshots go to
data/layout-check/. Exit code 0 means every check passed.
"""
from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))
from orion import config, security  # noqa: E402
from check_mindmap_browser import PORT, start_copy  # noqa: E402

SHOTS = ROOT / 'data' / 'layout-check'


def run() -> None:
    from playwright.sync_api import sync_playwright, expect
    SHOTS.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='orion-layout-check-'))
    proc = start_copy(work, 20)
    try:
        key = security.read_access_key(work / 'data' / security.KEY_FILE)
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(),
                                         args=['--enable-unsafe-swiftshader'])
            page = browser.new_context(viewport={'width': 1600, 'height': 950}).new_page()
            errors = []
            page.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
            page.on('console', lambda m: m.type == 'error' and errors.append(f'console: {m.text}'))
            page.goto(f'http://127.0.0.1:{PORT}/#orion-key={key}')
            expect(page.locator('#chip-link')).to_have_class(re.compile('(^| )ok( |$)'), timeout=30000)
            errors.clear()
            page.evaluate("localStorage.removeItem('orion.layout'); localStorage.setItem('orion.style', 'panels')")   # this check covers the classic side panels
            page.reload()
            expect(page.locator('#chip-link')).to_have_class(re.compile('(^| )ok( |$)'), timeout=30000)
            errors.clear()
            page.wait_for_timeout(1200)
            box = lambda s: page.locator(s).bounding_box()
            visible = lambda s: page.locator(s).is_visible()
            assert page.title() == 'ORION', page.title()

            stage, centre, dock = box('#stage'), box('.col.centre'), box('#dock')
            assert abs((stage['y'] + stage['height']) - (centre['y'] + centre['height'])) < 2, (stage, centre)
            assert abs((dock['y'] + dock['height']) - (stage['y'] + stage['height'])) < 2, (dock, stage)
            assert dock['y'] > stage['y'] + stage['height'] * 0.6, 'dock should only cover the bottom of the core'
            def row_ok(label: str) -> float:
                """NET and DISK sit on the state line's level, beside it; the state is centred over the voice bar."""
                st, bar, br, bl = box('.dock-row .state'), box('.voicebar'), box('.readout.br'), box('.readout.bl')
                for r in (bl, br):
                    assert abs((r['y'] + r['height']) - (st['y'] + st['height'])) < 8, (label, r, st)
                    assert r['y'] + r['height'] <= bar['y'] + 1, (label, 'readout over the voice bar', r, bar)
                assert bl['x'] + bl['width'] <= st['x'] + 1 and br['x'] >= st['x'] + st['width'] - 1, (label, bl, st, br)
                mid_st, mid_bar = st['x'] + st['width'] / 2, bar['x'] + bar['width'] / 2
                assert abs(mid_st - mid_bar) < 3, (label, 'state not centred over the bar', mid_st, mid_bar)
                return bar['width']

            br, bl = box('.readout.br'), box('.readout.bl')
            normal_bar = row_ok('normal')
            normal_w = stage['width']
            page.screenshot(path=str(SHOTS / '0-normal.png'))
            print(f'PASS normal layout: core reaches the bottom, dock over its lower edge, NET/DISK beside the state '
                  f'line, voice bar {normal_bar:.0f} px')

            page.locator('#toggle-left').click()
            page.wait_for_timeout(250)
            mid_w = box('#stage')['width']
            page.screenshot(path=str(SHOTS / '1a-left-hiding.png'))
            page.wait_for_timeout(600)
            assert not visible('#col-left') and visible('#col-right')
            assert page.locator('#toggle-left').get_attribute('aria-expanded') == 'false'
            left_w = box('#stage')['width']
            assert left_w > normal_w + 250, (left_w, normal_w)
            assert normal_w + 20 < mid_w < left_w - 20, ('stage should grow gradually', normal_w, mid_w, left_w)
            assert abs(row_ok('left hidden') - normal_bar) < 2, 'voice bar must keep its width'
            page.screenshot(path=str(SHOTS / '1-left-hidden.png'))
            page.locator('#toggle-right').click()
            page.wait_for_timeout(850)
            assert not visible('#col-right')
            full = box('#stage')
            assert full['width'] > 1600 - 40, full
            assert abs(row_ok('full core') - normal_bar) < 2, 'voice bar must keep its width'
            expect(page.locator('#full-core')).to_have_text('Panels')
            page.screenshot(path=str(SHOTS / '2-full-core.png'))
            print(f'PASS buttons, animated: stage width {normal_w:.0f} -> {mid_w:.0f} (mid) -> {left_w:.0f} -> '
                  f'{full["width"]:.0f} px; voice bar stays {normal_bar:.0f} px')

            page.locator('#full-core').click()
            page.wait_for_timeout(250)
            mid_back = box('#stage')['width']
            page.screenshot(path=str(SHOTS / '2a-panels-returning.png'))
            page.wait_for_timeout(600)
            assert normal_w + 20 < mid_back < full['width'] - 20, ('panels should return gradually', mid_back)
            assert abs(box('#stage')['width'] - normal_w) < 2 and visible('#col-left') and visible('#col-right')
            print(f'PASS panels return animated: {full["width"]:.0f} -> {mid_back:.0f} (mid) -> {normal_w:.0f} px')
            page.locator('#full-core').click()
            page.wait_for_timeout(850)

            page.reload()
            expect(page.locator('#chip-link')).to_have_class(re.compile('(^| )ok( |$)'), timeout=30000)
            page.wait_for_timeout(500)
            assert not visible('#col-left') and not visible('#col-right'), 'layout not remembered'
            assert box('#stage')['width'] > 1600 - 40, 'remembered layout should apply at once on load'
            print('PASS layout remembered after reload')

            page.locator('body').click(position={'x': 5, 'y': 30})
            page.keyboard.press('[')
            page.wait_for_timeout(800)
            assert visible('#col-left') and not visible('#col-right')
            page.keyboard.press('Backslash')
            page.wait_for_timeout(800)
            assert not visible('#col-left') and not visible('#col-right')
            page.keyboard.press('Backslash')
            page.wait_for_timeout(800)
            assert visible('#col-left') and visible('#col-right')
            page.locator('#text').click()
            page.keyboard.type('[x]')
            assert visible('#col-left') and visible('#col-right'), 'typing brackets must not toggle panels'
            assert page.locator('#text').input_value() == '[x]'
            page.locator('#text').fill('')
            print('PASS keys [ ] and backslash toggle; typing in the box does not')

            page.locator('#full-core').click()
            page.wait_for_timeout(800)
            assert not visible('#col-left') and not visible('#col-right')
            page.locator('#full-core').click()
            page.wait_for_timeout(800)
            assert visible('#col-left') and visible('#col-right')
            print('PASS header Full core link')

            page.set_viewport_size({'width': 1000, 'height': 800})
            page.wait_for_timeout(800)
            assert visible('#col-left') and not visible('#col-right') and not visible('#toggle-right')
            page.locator('#toggle-left').click()
            page.wait_for_timeout(800)
            assert box('#stage')['width'] > 1000 - 40
            page.locator('#toggle-left').click()
            page.screenshot(path=str(SHOTS / '3-narrow.png'))
            page.set_viewport_size({'width': 420, 'height': 860})
            page.wait_for_timeout(400)
            assert visible('#col-left') and visible('.voicebar') and not visible('#toggle-left')
            page.screenshot(path=str(SHOTS / '4-phone.png'), full_page=True)
            print('PASS narrow and phone widths')
            assert not errors, errors
            print('PASS no page or console errors')
            browser.close()
    finally:
        proc.kill()
        proc.wait(10)
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    run()
    print('ALL LAYOUT CHECKS PASSED')
