"""Real HUD regression for thought relationships, index filters and accessible constellation controls.

Uses a private assistant and a generated vault, never the owner's running assistant or notes.
Run with `python -m scripts.check_constellation_browser`; screenshots go to data/constellation-check.
"""
from __future__ import annotations

import re
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from orion import config, security  # noqa: E402
from scripts import check_mindmap_browser as harness  # noqa: E402

SHOTS = ROOT / 'data' / 'constellation-check'
PROJECT = 'ORION/Projects/000001 - old filename - 0123456789abcdef.md'
INSIGHT = 'ORION/Insights/000002 - old filename - 0123456789abcdef.md'
PLAN = 'ORION/Plans/000003 - old filename - 0123456789abcdef.md'


def fixture_vault(folder: Path, count: int = 28) -> None:
    def note(path, text):
        target = folder / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8')

    def export(path, number, kind, group, title, text):
        note(path, f'---\norion_memory_id: {number}\nkind: {kind}\nsource: user\n'
             f'verification: user_stated\n---\n\n# {title}\n\n{text}\n\n'
             f'[[ORION/Second Brain]] \u00b7 [[ORION/{group}/Index]]\n')

    note('ORION/Second Brain.md', '# Second Brain\n\n[[ORION/Insights/Index]]\n'
         '[[ORION/Projects/Index]]\n[[ORION/Plans/Index]]\n')
    for group in ('Projects', 'Insights', 'Plans'):
        note(f'ORION/{group}/Index.md', f'# {group}\n\n[[ORION/Second Brain]]\n')
    export(PROJECT, 1, 'project', 'Projects', 'Observatory plan',
           '#astronomy\nTelescope infrared calibration optics. [[Telescope alignment]]')
    export(INSIGHT, 2, 'insight', 'Insights', 'Infrared observations',
           '#astronomy\nTelescope infrared calibration imaging.')
    export(PLAN, 3, 'plan', 'Plans', 'Calibration checklist',
           '#astronomy\nTelescope infrared calibration measurements.')
    titles = ['Telescope alignment', 'Night sky atlas', 'Lens geometry', 'Dark skies', 'Planetary motion',
              'Creative practice', 'Sketchbook', 'Colour studies', 'Sound textures', 'Slow observation',
              'Deep work', 'Weekly reflection', 'Attention rituals', 'Morning pages', 'Reading journal',
              'Garden design', 'Soil biology', 'Seasonal rhythms', 'Water collection', 'Seed library',
              'Walking routes', 'Shared discoveries']
    for i, title in enumerate(titles):
        links = f'[[{titles[i - 1]}]]' if i % 5 else ''
        note(f'Thoughts/{title}.md', f'# {title}\n\n{links}')
    note('Thoughts/Unconnected thought.md', '# A quiet idea\n\nA note that has no relationships yet.')
    note('Thoughts/Safe text preview.md', '# Display plain text\n\n<script>window.constellationUnsafe = true</script>')
    overview_links = [*titles, PROJECT[:-3], INSIGHT[:-3], PLAN[:-3], 'Safe text preview']
    note('Thoughts/Connected thinking.md', '# Connected thinking\n\n'
         + '\n'.join(f'[[{title}]]' for title in overview_links) + '\n[[Unwritten idea]]')


def run() -> None:
    from playwright.sync_api import expect, sync_playwright

    SHOTS.mkdir(parents=True, exist_ok=True)
    temporary = ROOT / 'data' / 'test-tmp'
    temporary.mkdir(parents=True, exist_ok=True)
    with socket.socket() as available:
        available.bind(('127.0.0.1', 0))
        port = available.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix='constellation-browser-', dir=temporary) as directory:
        work = Path(directory)
        with patch.object(harness, 'PORT', port), patch.object(harness, 'fixture_vault', fixture_vault):
            proc = harness.start_copy(work, 28)
        try:
            key = security.read_access_key(work / 'data' / security.KEY_FILE)
            url = f'http://127.0.0.1:{port}/#orion-key={key}'
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(),
                                             args=['--enable-unsafe-swiftshader',
                                                   '--autoplay-policy=no-user-gesture-required'])
                errors = []

                def open_page(context):
                    page = context.new_page()
                    page.on('pageerror', lambda error: errors.append(f'pageerror: {error}'))
                    page.on('console', lambda message: message.type == 'error'
                            and errors.append(f'console: {message.text}'))
                    page.goto(url)
                    expect(page.locator('#chip-link')).to_have_class(re.compile(r'\bok\b'), timeout=30000)
                    # The initial unauthenticated probe is expected before exchanging the launch key.
                    errors[:] = [e for e in errors if '401 (Unauthorized)' not in e]
                    return page

                def open_map(page):
                    page.locator('#mind-open').click()
                    expect(page.locator('#core')).to_have_attribute('data-mind', 'open', timeout=20000)

                def search(page, title):
                    page.locator('.mm-search').fill(title)
                    page.locator('.mm-search').press('Enter')
                    expect(page.locator('.mm-card h3')).to_have_text(title)

                context = browser.new_context(viewport={'width': 1600, 'height': 950})
                page = open_page(context)
                open_map(page)
                expect(page).to_have_title('ORION')
                suggestions = page.get_by_role('button', name='Related thoughts', exact=True)
                navigation = page.get_by_role('button', name='Index links', exact=True)
                expect(suggestions).to_have_attribute('aria-pressed', 'true')
                expect(navigation).to_have_attribute('aria-pressed', 'false')
                expect(page.locator('#core')).to_have_attribute('data-mind-nodes', '28')
                expect(page.locator('.mm-legend')).to_contain_text('Written link')
                expect(page.locator('.mm-legend')).to_contain_text('Suggested')
                expect(page.locator('.mm-warning')).to_contain_text(re.compile(r'unresolved|not.*resolved', re.I))
                page.wait_for_timeout(500)
                page.locator('#stage').screenshot(path=str(SHOTS / '1-thought-constellation.png'))

                search(page, 'Observatory plan')
                expect(page.locator('.mm-preview')).to_contain_text('Telescope infrared')
                assert 'orion_memory_id' not in page.locator('.mm-preview').inner_text()
                expect(page.locator('.mm-links')).to_contain_text('Linked in your notes')
                suggested = page.locator('.mm-links button', has_text='Infrared observations')
                expect(suggested.locator('small')).to_contain_text('Shared tags: astronomy')
                expect(page.locator('.mm-links')).not_to_contain_text('Index navigation')
                suggestions.click()
                expect(suggestions).to_have_attribute('aria-pressed', 'false')
                expect(page.locator('.mm-card h3')).to_have_text('Observatory plan')
                expect(page.locator('.mm-search')).to_have_value('Observatory plan')
                expect(suggested).to_have_count(0)
                expect(page.locator('.mm-links')).to_contain_text('Telescope alignment')
                suggestions.click()
                expect(suggested).to_be_visible()
                page.wait_for_timeout(800)
                page.locator('#stage').screenshot(path=str(SHOTS / '2-related-thoughts.png'))
                suggested.click()
                expect(page.locator('.mm-card h3')).to_have_text('Infrared observations')

                navigation.click()
                expect(navigation).to_have_attribute('aria-pressed', 'true')
                expect(page.locator('#core')).to_have_attribute('data-mind-nodes', '32')
                expect(page.locator('.mm-card h3')).to_have_text('Infrared observations')
                expect(page.locator('.mm-links')).to_contain_text('Index navigation')
                search(page, 'Second Brain')
                expect(page.locator('.mm-links')).to_contain_text('Index navigation')
                page.locator('#stage').screenshot(path=str(SHOTS / '3-index-navigation.png'))
                navigation.click()
                expect(page.locator('#core')).to_have_attribute('data-mind-nodes', '28')
                expect(page.locator('.mm-card h3')).not_to_have_text('Second Brain')
                search(page, 'Observatory plan')
                page.locator('.mm-search').fill('Second Brain')
                page.locator('.mm-search').press('Enter')
                expect(page.locator('.mm-card h3')).to_have_text('Observatory plan')

                search(page, 'Connected thinking')
                expect(page.locator('.mm-links button')).to_have_count(24)
                expect(page.locator('.mm-more')).to_be_visible()
                page.locator('.mm-more').click()
                expect(page.locator('.mm-links button')).to_have_count(26)
                expect(page.locator('.mm-more')).to_be_hidden()
                search(page, 'Unconnected thought')
                expect(page.locator('.mm-links button')).to_have_count(0)
                expect(page.locator('.mm-links')).to_contain_text(re.compile('no.*connections', re.I))
                search(page, 'Safe text preview')
                expect(page.locator('.mm-preview')).to_contain_text('<script>')
                expect(page.locator('.mm-preview script')).to_have_count(0)
                assert page.evaluate('window.constellationUnsafe') is None
                page.locator('.mm-search').press('Escape')
                expect(page.locator('#core')).to_have_attribute('data-mind', 'idle', timeout=15000)
                expect(page.locator('.mm-layer')).to_be_hidden()
                context.close()
                print('PASS thought connections: generated navigation hidden by default; both filters retain focus; '
                      'written and suggested evidence; follow neighbour; more connections; isolated note; safe preview; '
                      'unresolved-link notice; Esc returns to core.', flush=True)

                # A new context makes matchMedia resolve before the module is imported.
                context = browser.new_context(viewport={'width': 390, 'height': 844}, reduced_motion='reduce')
                page = open_page(context)
                open_map(page)
                search(page, 'Observatory plan')
                expect(page.get_by_role('button', name='Related thoughts', exact=True)).to_be_visible()
                expect(page.get_by_role('button', name='Index links', exact=True)).to_be_visible()
                width = page.evaluate('({page: document.documentElement.scrollWidth, viewport: innerWidth})')
                assert width['page'] <= width['viewport'] + 1, width
                card = page.locator('.mm-card').bounding_box()
                assert card and card['x'] >= 0 and card['x'] + card['width'] <= 391, card
                page.wait_for_timeout(300)
                page.screenshot(path=str(SHOTS / '4-reduced-motion-narrow.png'))
                page.locator('.mm-close').click()
                expect(page.locator('#core')).to_have_attribute('data-mind', 'idle', timeout=5000)
                context.close()
                bad = [error for error in errors if 'favicon' not in error]
                assert not bad, bad
                browser.close()
                print(f'PASS reduced-motion narrow view (390px), accessible filters, no horizontal overflow, close; '
                      f'no page or console errors. Screenshots: {SHOTS}', flush=True)
        finally:
            proc.terminate()
            try:
                proc.wait(15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(5)


if __name__ == '__main__':
    run()
