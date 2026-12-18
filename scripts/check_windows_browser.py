"""Real HUD in headless Chromium: floating windows and the Coding link (ui/js/windows.js, ui/js/codelink.js).

A fake coding session is injected into the page's WebSocket (no engineer runs, nothing is spent). Reuses
check_mindmap_browser.start_copy (private ORION copy, test mode, temporary data, port 8792). Screenshots go to
data/windows-check/. Exit code 0 means every check passed.
"""
from __future__ import annotations

import json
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

SHOTS = ROOT / 'data' / 'windows-check'
TASK = 'a1b2c3d4'
SESSION = [
    {'lane': 'orion', 'kind': 'note', 'text': 'Engineer: Claude Code'},
    {'lane': 'orion', 'kind': 'brief', 'to': 'Claude Code',
     'text': 'You are working on ORION.\n' + '\n'.join(f'Requirement line {i}' for i in range(30))},
    {'lane': 'engineer', 'kind': 'say', 'text': 'I will read the HUD code first. <img src=x onerror="window.__xss=1">'},
    {'lane': 'engineer', 'kind': 'tool', 'text': 'Read C:/orion/ui/js/app.js'},
    {'lane': 'engineer', 'kind': 'tool', 'text': 'Edit C:/orion/orion/tools/coin.py'},
    {'lane': 'engineer', 'kind': 'edit', 'file': 'C:/orion/orion/tools/coin.py', 'new': False,
     'removed': 'return "Heads."', 'added': 'side = random.choice(("Heads", "Tails"))\nreturn side + "."'},
    {'lane': 'engineer', 'kind': 'tool', 'text': 'Bash .venv\\Scripts\\python.exe scripts\\selftest.py'},
    {'lane': 'engineer', 'kind': 'output', 'ok': False, 'text': 'FAIL coin_flip: NameError: random'},
    {'lane': 'engineer', 'kind': 'edit', 'file': 'C:/orion/orion/tools/coin.py', 'new': False,
     'removed': '', 'added': 'import random'},
    {'lane': 'engineer', 'kind': 'output', 'ok': True, 'text': '212 passed, 0 failed'},
    {'lane': 'orion', 'kind': 'note', 'text': 'Running isolated tests'},
]


def studio_fixture() -> dict:
    """What /api/marketing/studio returns, with one post of every kind around a fixed Wednesday."""
    post = lambda id_, status, day, time, **kw: {
        'id': id_, 'brand': 'siteaudit', 'kind': 'tip', 'topic': f'Topic of post {id_}', 'status': status, 'media': 'image',
        'text': f'Body of post {id_}.', 'hashtags': '#one #two', 'link': '', 'angle': '', 'error': '', 'day': day,
        'time': time, 'when': f'{day} {time}', 'post_url': '', 'has_media': True, **kw}
    posts = [post(1, 'draft', '2026-11-27', '09:00', media='video', text='Draft body <img src=x onerror="window.__xss=2">'),
             post(2, 'draft', '', '', has_media=False),
             post(3, 'scheduled', '2026-11-26', '18:30', kind='offer'),
             post(4, 'failed', '2026-11-24', '12:00', error='Facebook did not accept the picture.'),
             post(5, 'posted', '2026-11-23', '13:42', post_url='https://www.facebook.com/example'),
             post(6, 'posted', '2026-11-18', '10:00')]
    return {'running': False, 'counts': {'draft': 2, 'approved': 0, 'scheduled': 1, 'failed': 1}, 'posted_last_7_days': 2,
            'today': '2026-11-25', 'week_start': '2026-11-23', 'brands': ['siteaudit'], 'posts': posts}


def studio_checks(page, expect, sent, push) -> None:
    """Marketing studio against a fixture (the agent's real database is never touched by this check)."""
    png = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010806000000'
                        '1f15c4890000000d49444154789c6360f8cfc0f01f00050001ff'
                        'a9e6d6590000000049454e44ae426082')
    # The real endpoints first (read-only; they need the HUD's session), then a fixture for exact checks.
    real = page.evaluate("fetch('/api/marketing/studio').then(async r => [r.status, Object.keys(await r.json())])")
    assert real[0] == 200 and {'posts', 'counts', 'week_start', 'today'} <= set(real[1]), real
    assert page.request.get(f'http://127.0.0.1:{PORT}/api/marketing/media/99999999').status == 404
    anon = page.context.browser.new_context()
    try:
        for path in ('/api/marketing/studio', '/api/marketing/media/1', '/marketing/', '/marketing/post/1'):
            assert anon.request.get(f'http://127.0.0.1:{PORT}{path}').status == 401, path
    finally:
        anon.close()
    calls = []
    page.route('**/api/marketing/studio', lambda r: (calls.append(1), r.fulfill(json=studio_fixture())))
    page.route('**/api/marketing/media/*', lambda r: r.fulfill(body=png, content_type='image/png'))
    win = page.locator('#win-marketing')
    assert not win.is_visible()
    push('hud_layout', action='marketing_window')
    expect(win).to_be_visible()
    expect(win.locator('.ms-day')).to_have_count(21)
    expect(win).to_have_class(re.compile(r'(^| )fail( |$)'))
    expect(win.locator('header .meta')).to_have_text('AGENT OFFLINE')
    assert win.locator('.counts b').all_inner_texts() == ['2', '1', '1', '2']
    assert win.locator('.ms-chip').count() == 5 and win.locator('.ms-day.today i').inner_text() == '25'
    assert win.locator('.ms-day.today').locator('xpath=preceding-sibling::div').count() == 9, 'today is the third day of week two'
    assert win.locator('.ms-tabs .cl-tab').all_inner_texts() == ['APPROVAL 2', 'QUEUED 1', 'FAILED 1', 'POSTED 2']
    assert win.locator('.ms-row').count() == 2, 'opens on what is waiting for approval'
    expect(win.locator('.ms-detail h3')).to_have_text('Topic of post 1')
    assert win.locator('.ms-detail video.ms-media').count() == 1 and 'onerror' in win.locator('.ms-text').inner_text()
    assert page.evaluate('window.__xss') is None and win.locator('.ms-detail img').count() == 0
    labels = [b.upper() for b in win.locator('button').all_inner_texts()]
    assert not any(word in label for label in labels for word in ('APPROVE', 'PUBLISH', 'POST NOW', 'SCHEDULE')), labels
    assert 'START AGENT' in labels and 'OPEN FOR REVIEW' in labels
    page.wait_for_timeout(500)
    page.screenshot(path=str(SHOTS / '4-studio.png'))

    sent.clear()
    win.get_by_role('button', name='OPEN FOR REVIEW').click()
    frame = page.locator('#win-review iframe')
    expect(page.locator('#win-review')).to_be_visible()
    assert frame.get_attribute('src') == '/marketing/post/1', 'review opens inside the HUD, not in another browser'
    page.locator('#win-review .win-x').click()
    expect(page.locator('#win-review')).to_be_hidden()
    win.locator('.ms-chip.failed').click()
    expect(win.locator('.ms-error')).to_have_text('Facebook did not accept the picture.')
    assert win.locator('.ms-tabs .cl-tab.on').inner_text() == 'FAILED 1' and win.locator('.ms-detail img.ms-media').count() == 1
    win.locator('.ms-tabs .cl-tab', has_text='POSTED').click()
    win.locator('.ms-row').first.click()
    win.get_by_role('button', name='VIEW ON FACEBOOK').click()
    page.wait_for_timeout(200)
    opened = [json.loads(m)['target'] for m in sent if '"type":"open"' in m]
    assert opened == ['https://www.facebook.com/example'], opened
    assert all(json.loads(m)['type'] == 'open' for m in sent), ('the studio only ever asks to open pages', sent)
    n = len(calls)
    push('marketing', running=True, counts={'draft': 2, 'approved': 0, 'scheduled': 1, 'failed': 1}, posted_last_7_days=2)
    page.wait_for_timeout(400)
    assert len(calls) == n + 1, 'a queue change refreshes the open studio'
    print('PASS Marketing studio: 3-week calendar, tabs, preview with picture or reel, failure text; no approve or '
          'publish control exists; buttons only open the dashboard or the post')
    win.locator('.win-x').click()
    expect(win).to_be_hidden()


def transmission_checks(page, expect, sent, push) -> None:
    """Transmission: a post going out, fed by fake `publish` events (the studio's media routes are still mocked)."""
    post = {**studio_fixture()['posts'][2], 'status': 'scheduled', 'text': 'Line one of the post. ' * 12}
    png = bytes.fromhex('89504e470d0a1a0a0000000d4948445200000001000000010806000000'
                        '1f15c4890000000d49444154789c6360f8cfc0f01f00050001ff'
                        'a9e6d6590000000049454e44ae426082')
    page.route('**/api/marketing/shot/*', lambda r: r.fulfill(body=png, content_type='image/png'))
    win = page.locator('#win-publish')
    step =lambda i: win.locator('.tx-step').nth(i).get_attribute('class')
    say = lambda stage, events, **more: push('publish', post={**post, **more}, stage=stage, channel='facebook_page',
                                             has_shot=stage == 'posted', events=events)
    assert not win.is_visible()
    say('queued', [{'ts': '10:00:00', 'level': 'info', 'text': 'Post now requested'}])
    expect(win).to_be_visible()
    expect(win.locator('.tx-head b')).to_have_text('→ FACEBOOK PAGE')
    assert 'on' in step(0) and win.locator('.tx-text').inner_text() == '', 'queued: nothing is typed yet'
    expect(page.locator('#labels .sat-label', has_text=re.compile('publishing', re.I))).to_have_count(1)
    say('posting', [{'ts': '10:00:00', 'level': 'info', 'text': 'Post now requested'}])
    expect(win).to_have_class(re.compile(r'(^| )live( |$)'))
    page.wait_for_timeout(350)
    part = len(win.locator('.tx-text').inner_text())
    assert 'done' in step(0) and 'on' in step(1) and 0 < part < len(post['text']), ('the text types out while it is sent', part)
    assert 'posting' in win.locator('.tx-view').get_attribute('class') and win.locator('.tx-view img').count() == 1
    page.screenshot(path=str(SHOTS / '7-transmitting.png'))
    say('posted', [{'ts': '10:00:00', 'level': 'info', 'text': 'Post now requested'},
                   {'ts': '10:01:02', 'level': 'info', 'text': 'Posted.'}], post_url='https://www.facebook.com/example', time='10:01')
    expect(win).to_have_class(re.compile(r'(^| )ok( |$)'))
    expect(win.locator('.tx-step.done')).to_have_count(3)
    expect(win.locator('.tx-view em')).to_have_text('PROOF · AGENT SCREENSHOT')
    assert win.locator('.tx-view img').get_attribute('src') == f'/api/marketing/shot/{post["id"]}'
    assert win.locator('.tx-text').inner_text().strip().endswith('#one #two') and win.locator('.tx-log .fl').count() == 2
    labels = [b.upper() for b in win.locator('button').all_inner_texts()]
    assert not any(word in label for label in labels for word in ('APPROVE', 'PUBLISH', 'POST NOW', 'SEND')), labels
    sent.clear()
    win.get_by_role('button', name='VIEW POST').click()
    page.wait_for_timeout(200)
    assert [json.loads(m) for m in sent] == [{'type': 'open', 'target': 'https://www.facebook.com/example'}], sent
    page.screenshot(path=str(SHOTS / '8-live.png'))
    say('failed', [{'ts': '10:05:00', 'level': 'error', 'text': 'Checkpoint: log in again'}], id=4, error='Checkpoint: log in again')
    expect(win).to_have_class(re.compile(r'(^| )fail( |$)'))
    assert 'bad' in step(1) and win.locator('.tx-step').nth(2).inner_text() == 'FAILED'
    expect(win.get_by_role('button', name='OPEN FOR REVIEW')).to_be_visible()
    # A reel plays silently while it is sent, is not restarted by each step, and stops when the window closes.
    reel = {'ts': '10:06:00', 'level': 'info', 'text': 'Facebook: uploading the Reel'}
    say('posting', [reel], id=1, media='video')
    expect(win.locator('.tx-view video')).to_have_count(1)
    state = "(() => { const v = document.querySelector('#win-publish video'); return [v.muted, v.volume, v.controls, !!v.__same]; })()"
    assert page.evaluate(state) == [True, 0, False, False], 'the reel must be silent while it is sent'
    page.evaluate("const v = document.querySelector('#win-publish video'); v.__same = true; v.pause = () => { window.__paused = true; }")
    say('posting', [reel, {**reel, 'text': 'Facebook: publishing the Reel'}], id=1, media='video')
    expect(win.locator('.tx-log .fl')).to_have_count(2)
    assert page.evaluate(state) == [True, 0, False, True], 'a new step must not rebuild (and restart) the reel'
    win.locator('.win-x').click()
    expect(win).to_be_hidden()
    assert page.evaluate('window.__paused') is True, 'closing the window must stop the reel'
    page.locator('#open-publish').click()
    expect(win).to_be_visible()
    print('PASS Transmission: opens by itself when a post is queued, types the text while it is sent, ends on the '
          'proof screenshot and the link; a failure shows red with the reason; it has no control that publishes')
    win.locator('.win-x').click()
    expect(win).to_be_hidden()


def production_checks(page, expect, sent, push) -> None:
    """Production: a week being made, fed by fake `mk_gen` events; then the Review window with the real pages."""
    win = page.locator('#win-production')
    gen = lambda ev, **d: push('mk_gen', ev=ev, ts='10:00:00', **d)
    thumb = ('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR4nGNg+M/A8B8ABQAB/6nm1lkAAAAA'
             'SUVORK5CYII=')
    assert not win.is_visible()
    gen('plan', brand='siteaudit', name='Dimov Site Audit', week='2026-W48', channels=['facebook_page', 'linkedin'],
        slots=[{'i': 0, 'kind': 'tip', 'angle': 'Tap targets', 'when': 'Tue 24 Nov 10:30'},
               {'i': 1, 'kind': 'offer', 'angle': '', 'when': 'Thu 26 Nov 18:10'}],
        say='Planning 2 posts for Dimov Site Audit, week 2026-W48. Each one is written separately for Facebook and LinkedIn.')
    expect(win).to_be_visible()
    expect(win).to_have_class(re.compile(r'(^| )live( |$)'))
    expect(win.locator('.pd-slot')).to_have_count(2)
    expect(win.locator('.pd-caption')).to_contain_text('Planning 2 posts')
    gen('topics', topics=['Are your buttons big enough?', 'Free scores, then a redesign'], say='Topics chosen. Writing begins.')
    gen('write_start', i=0, channel='facebook_page', kind='tip', topic='Are your buttons big enough?', first=True,
        say='Writing the tip post for Facebook: Are your buttons big enough?')
    gen('delta', i=0, channel='facebook_page', text='Tiny buttons frustrate <b>visitors</b>')
    expect(win.locator('.pd-text')).to_have_text('Tiny buttons frustrate <b>visitors</b>')
    assert win.locator('.pd-text b').count() == 0 and 'typing' in win.locator('.pd-text').get_attribute('class')
    expect(win.locator('.pd-slot').first.locator('em.writing')).to_have_text('FACEBOOK')
    expect(win.locator('.pd-script h3')).to_have_text('Are your buttons big enough?')
    gen('written', i=0, channel='facebook_page', post_id=1, text='Tiny buttons frustrate visitors. Test with one thumb.',
        words=8, hashtags='#ux', say='Text finished, 8 words. It is saved as a draft.')
    gen('visual_start', i=0, channel='facebook_page', post_id=1, template='tip_reel', label='tip reel', video=True,
        say='Drawing the tip reel frame by frame in the brand\'s colours, then adding music and sound effects.')
    gen('frame', i=120, n=300, img=thumb)
    expect(win.locator('.pd-render > span')).to_have_text('FRAME 120 / 300')
    assert win.locator('.pd-frame').get_attribute('src') == thumb and 'rendering' in win.locator('.pd-bay').get_attribute('class')
    assert win.locator('.pd-bar i').evaluate('e => e.style.width') == '40%'
    page.wait_for_timeout(400)
    page.screenshot(path=str(SHOTS / '9-production.png'))
    gen('visual_done', i=0, channel='facebook_page', post_id=1, media='video', themes=['paper', 'night'], say='The visual is ready.')
    gen('post_done', i=0, channel='facebook_page', post_id=1)
    expect(win.locator('.pd-bay video')).to_have_count(1)
    assert page.evaluate("(() => { const v = document.querySelector('#win-production video'); return [v.muted, v.volume]; })()") == [True, 0]
    expect(win.locator('.pd-slot').first.locator('em.done')).to_have_text('FACEBOOK')
    expect(win.locator('.pd-head span')).to_have_text('1 of 4 drafts')

    sent.clear()
    win.get_by_role('button', name='NARRATE').click()
    page.wait_for_timeout(200)
    assert [json.loads(m) for m in sent] == [{'type': 'narrate', 'on': True}], sent
    gen('narrate', on=True)
    expect(win.get_by_role('button', name='NARRATE')).to_have_attribute('aria-pressed', 'true')
    assert win.get_by_role('button', name='REVIEW THE DRAFTS').count() == 0, 'no review button while the week is being made'
    gen('done', ids=[1], count=1, brand='siteaudit', say='The week is ready: 1 draft waiting for your approval.')
    expect(win).to_have_class(re.compile(r'(^| )ok( |$)'))
    expect(win.locator('.pd-caption')).to_contain_text('The week is ready')
    win.get_by_role('button', name='REVIEW THE DRAFTS').click()
    review = page.locator('#win-review')
    expect(review).to_be_visible()
    assert review.locator('iframe').get_attribute('src') == '/marketing/brand/siteaudit'
    inner = page.frame_locator('#win-review iframe')
    expect(inner.locator('body')).to_contain_text('Dimov Site Audit', timeout=20000)
    assert inner.locator('a[href^="/marketing/"]').count() > 0, 'the pages link inside /marketing'
    assert inner.locator('a[href^="/brand"], a[href^="/post"], form[action^="/post"], form[action^="/brand"]').count() == 0
    page.screenshot(path=str(SHOTS / '10-review.png'))
    # The confirm card: a prepared delete / approve waits for the owner's word or click; the click only sends a message.
    push('marketing_confirm', id='tok123', action='delete', what='delete 10 posts', seconds=120, total=10,
         posts=[{'id': i, 'label': f'#{i} linkedin tip: Topic {i}', 'status': 'draft'} for i in range(1, 9)])
    card = page.locator('#mk-confirm')
    expect(card).to_be_visible()
    expect(card.locator('p')).to_have_text('ORION is ready to delete 10 posts.')
    assert card.locator('li').count() == 9 and card.locator('li').last.inner_text() == 'and 2 more'
    sent.clear()
    card.get_by_role('button', name='CONFIRM').click()
    page.wait_for_timeout(200)
    assert [json.loads(m) for m in sent] == [{'type': 'marketing_confirm', 'id': 'tok123', 'ok': True}], sent
    push('marketing_confirm_done', result='done', text='Deleted 10 posts.')
    expect(card).to_have_count(0)
    print('PASS Production: opens when a week starts, shows topics, text as it is written, reel frames with a counter, '
          'the finished reel muted, narration switch, and ends at the Review window with the real pages inside the HUD')
    review.locator('.win-x').click()
    win.locator('.win-x').click()
    expect(win).to_be_hidden()


def until(page, js: str, seconds: float = 15) -> None:
    """Wait for a page expression to become true (page.wait_for_function needs eval, which the HUD's CSP refuses)."""
    import time
    end = time.time() + seconds
    while time.time() < end:
        if page.evaluate(js):
            return
        page.wait_for_timeout(100)
    raise AssertionError('never became true: ' + js)


def settings_checks(page, expect, push, work: Path) -> None:
    """Settings window against the private copy: it writes to copies in the copy's own data folder, so the owner's
    config.yaml and .env are only ever read here. The browser has Chrome's fake microphones."""
    from orion import settings
    real_cfg, real_env = ROOT / 'config.yaml', ROOT / '.env'
    before = real_cfg.read_bytes()
    env_stat = (real_env.stat().st_mtime_ns, real_env.stat().st_size) if real_env.exists() else None
    win = page.locator('#win-settings')
    assert not win.is_visible()
    push('hud_layout', action='settings_window')                       # what "open settings" does
    expect(win).to_be_visible()
    expect(win.locator('.st-field[data-field]')).to_have_count(len(settings.FIELDS))
    assert win.locator('.st-group').count() == len(settings.GROUPS) + 2      # + microphone and keys
    assert win.locator('.st-key').count() == len(settings.SECRETS)

    # Microphone: the devices are listed, the meter moves (the fake device beeps), a choice is used and remembered.
    expect(win.locator('#st-mic option')).not_to_have_count(1, timeout=15000)
    options = win.locator('#st-mic option').all_inner_texts()
    assert options[0] == 'System default' and len(options) >= 2, options
    until(page, "parseFloat(document.querySelector('#st-meter i').style.width) > 3")
    chosen = win.locator('#st-mic option').nth(len(options) - 1).get_attribute('value')
    win.locator('#st-mic').select_option(chosen)
    until(page, "(JSON.parse(localStorage.getItem('orion.mic') || '{}').id || '') !== ''")
    stored = page.evaluate("JSON.parse(localStorage.getItem('orion.mic'))")
    assert stored['id'] == chosen and stored['label'] == options[-1], stored
    expect(win.locator('#st-mic-note')).to_contain_text('In use:')
    until(page, "parseFloat(document.querySelector('#st-meter i').style.width) > 3")

    # A valid change is saved and said to be in effect; the file keeps its comments.
    pause = win.locator('[data-key="voice.end_of_turn.pause_ms"]')
    assert win.locator('#st-save').is_disabled()
    pause.fill('1500')
    expect(win.locator('#st-save')).to_be_enabled()
    win.locator('[data-key="voice.tts.speed"]').fill('9')              # out of range
    win.locator('[data-key="voice.stt.model"]').select_option('base')  # needs a restart
    win.locator('#st-save').click()
    expect(win.locator('#st-status')).to_contain_text('In effect now: Pause that ends a finished sentence.')
    expect(win.locator('#st-status')).to_contain_text('used after a restart: Speech recognition model')
    expect(win.locator('#st-status')).to_contain_text('1 not saved')
    expect(win.locator('.st-field[data-field="voice.tts.speed"] .st-error')).to_contain_text('Between 0.7 and 1.5')
    expect(win.locator('#st-restart')).to_be_visible()
    copy = (work / 'data' / 'config.test.yaml').read_text(encoding='utf-8')
    assert 'pause_ms: 1500' in copy and '# a pause this long ends a request that sounds finished' in copy
    assert 'model: base ' in copy and 'speed: 1.08' in copy, 'the refused value must not be written'
    assert page.evaluate("fetch('/api/settings').then(r => r.json()).then(s => s.groups[0].fields[0].value)") == 1500
    win.locator('#st-revert').click()
    assert win.locator('[data-key="voice.tts.speed"]').input_value() == '1.08'

    # A key: typed, saved, shown only as SET; the typed value is nowhere on the page or in the service's answers.
    secret = 'browser-check-secret-4417'
    row = win.locator('.st-key[data-secret="PREVIEW_FTP_PASSWORD"]')
    row.locator('input').fill(secret)
    row.locator('button', has_text=re.compile('SAVE|REPLACE')).click()
    expect(win.locator('#st-status')).to_contain_text('Preview upload: FTP password: saved')
    row = win.locator('.st-key[data-secret="PREVIEW_FTP_PASSWORD"]')
    expect(row.locator('.st-label em')).to_have_text('SET')
    assert row.locator('input').input_value() == ''
    assert secret not in page.content()
    assert secret not in page.evaluate("fetch('/api/settings').then(r => r.text())")
    assert secret in (work / 'data' / 'test.env').read_text(encoding='utf-8')
    row.locator('button', has_text='REMOVE').click()
    row.locator('button', has_text='CLICK AGAIN TO REMOVE').click()
    expect(win.locator('.st-key[data-secret="PREVIEW_FTP_PASSWORD"] .st-label em')).to_have_text('NOT SET')
    assert secret not in (work / 'data' / 'test.env').read_text(encoding='utf-8')

    # Nothing of the owner's was written, and a browser without the HUD's session gets nothing.
    assert real_cfg.read_bytes() == before, 'the real config.yaml changed'
    if env_stat:
        assert (real_env.stat().st_mtime_ns, real_env.stat().st_size) == env_stat, 'the real .env changed'
    anon = page.context.browser.new_context()
    try:
        assert anon.request.get(f'http://127.0.0.1:{PORT}/api/settings').status == 401
    finally:
        anon.close()
    page.wait_for_timeout(400)
    page.screenshot(path=str(SHOTS / '6-settings.png'))
    win.locator('.st-body').evaluate('el => el.scrollTo(0, el.scrollHeight)')
    page.wait_for_timeout(200)
    page.screenshot(path=str(SHOTS / '7-settings-keys.png'))
    assert page.title() == 'ORION'
    win.locator('.win-x').click()
    expect(win).to_be_hidden()
    page.locator('#settings-open').click()                              # the header link opens it too
    expect(win).to_be_visible()
    assert win.locator('#st-mic').input_value() == chosen, 'the chosen microphone is still selected'
    page.locator('#settings-pill').click()
    expect(win).to_be_hidden()
    print('PASS Settings: fake microphones listed, level meter moves, the choice is remembered; a setting is saved '
          'with its comment kept, a bad value is refused in place, restart-only settings say so; a key is stored '
          'and shown only as SET; the real config.yaml and .env were not touched')


def floating_checks(page, expect, push, box) -> None:
    """The floating style: side panels live in windows, the columns fold away, and the classic style is one click away."""
    parent = lambda sel: page.evaluate(f"document.querySelector('{sel}').parentNode.closest('[id]').id")
    is_open = lambda id_: page.locator(f'#win-{id_}').is_visible()
    settle = lambda: page.wait_for_timeout(450)
    panel_ids = ('tasks', 'chat', 'system', 'reminders', 'leads', 'feed')
    assert page.evaluate("document.body.classList.contains('floating')"), 'a wide screen starts in the floating style'
    assert [i for i in panel_ids if is_open(i)] == ['tasks', 'chat', 'system'], 'three windows open the first time'
    assert parent('#p-mission') == 'win-tasks' and parent('#p-leads') == 'win-leads' and parent('#p-marketing') == 'col-right'
    assert not page.locator('#col-left').is_visible() and not page.locator('#toggle-left').is_visible()
    stage = box('#stage')
    assert stage['width'] > 1600 - 40, ('the core has the whole width', stage)
    # thirteen windows since the business dashboard got its own (29 Nov 2026)
    assert page.locator('.win-pill').count() == 13 and page.locator('.win-pill.on').count() == 3
    assert page.locator('.win-pill', has_text='BUSINESS').count() == 1, 'the business dashboard has a window'
    for id_ in ('tasks', 'chat', 'system'):
        w = box(f'#win-{id_}')
        assert w['x'] >= 0 and w['y'] >= 0 and w['x'] + w['width'] <= 1600 and w['y'] + w['height'] <= 950, (id_, w)
    core_x = stage['x'] + stage['width'] / 2
    assert box('#win-chat')['x'] + box('#win-chat')['width'] < core_x - 150 < core_x + 150 < box('#win-system')['x'], 'core left clear'
    expect(page.locator('#win-tasks > header .meta')).to_have_text('0 ACTIVE')
    assert page.locator('#win-system .gauge').count() == 4 and page.locator('#win-chat #chat').is_visible()
    page.screenshot(path=str(SHOTS / '6-floating.png'))

    page.locator('#open-leads').click()
    expect(page.locator('#win-leads')).to_be_visible()
    page.locator('#open-leads').click()
    expect(page.locator('#win-leads')).to_be_hidden()
    page.locator('body').click(position={'x': 800, 'y': 30})
    page.keyboard.press('[')
    settle()
    assert not is_open('tasks') and not is_open('chat') and is_open('system')
    page.keyboard.press('[')
    settle()
    assert is_open('tasks') and is_open('chat')
    push('hud_layout', action='full')
    settle()
    assert not any(is_open(i) for i in panel_ids), 'full clears the screen'
    push('hud_layout', action='panels')
    settle()
    assert [i for i in panel_ids if is_open(i)] == ['tasks', 'chat', 'system']
    push('node_start', id='feed0001', name='web_search', label='web search', detail='windows', background=False)
    expect(page.locator('#win-tasks .task')).to_have_count(1)
    expect(page.locator('#win-tasks > header .meta')).to_have_text('1 ACTIVE')
    push('node_end', id='feed0001', ok=True, summary='done')
    print('PASS floating style: Mission control, Conversation and System open as windows beside a full-width core; '
          'pills, the [ key and the layout actions show and hide them; panels keep working inside')

    page.locator('#mode-toggle').click()
    settle()
    assert not page.evaluate("document.body.classList.contains('floating')")
    assert page.evaluate("[...document.querySelectorAll('#col-left > .panel')].map(e => e.id)") == ['p-mission', 'p-chat']
    assert page.evaluate("[...document.querySelectorAll('#col-right > .panel')].map(e => e.id)") == [
        'p-system', 'p-marketing', 'p-reminders', 'p-leads', 'p-feed'], 'panels return to their old order'
    assert page.locator('#col-left').is_visible() and page.locator('#p-mission > header').is_visible()
    assert not any(is_open(i) for i in panel_ids) and page.locator('#open-tasks').is_hidden()
    assert page.locator('#code-open').is_visible() and page.locator('#toggle-left').is_visible()
    expect(page.locator('#mode-toggle')).to_have_text('Floating windows')
    page.reload()
    expect(page.locator('#chip-tools')).to_have_class(re.compile('(^| )ok( |$)'), timeout=60000)
    assert not page.evaluate("document.body.classList.contains('floating')"), 'the chosen style is remembered'
    push('hud_layout', action='floating_windows')
    settle()
    assert [i for i in panel_ids if is_open(i)] == ['tasks', 'chat', 'system'], 'the windows come back as they were'
    print('PASS classic panels: one click (or "classic panels") puts every panel back in its column in order, the '
          'choice survives a reload, and "floating windows" restores the windows')


def run() -> None:
    from playwright.sync_api import sync_playwright, expect
    SHOTS.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='orion-windows-check-'))
    proc = start_copy(work, 20)
    try:
        key = security.read_access_key(work / 'data' / security.KEY_FILE)
        with sync_playwright() as pw:
            # Fake microphones (Chrome's own test devices) for the settings window; nothing listens to the room.
            browser = pw.chromium.launch(headless=True, executable_path=config.chrome_path(),
                                         args=['--enable-unsafe-swiftshader', '--use-fake-ui-for-media-stream',
                                               '--use-fake-device-for-media-stream'])
            page = browser.new_context(viewport={'width': 1600, 'height': 950}, permissions=['microphone']).new_page()
            errors, sockets, sent = [], [], []
            page.on('pageerror', lambda e: errors.append(f'pageerror: {e}'))
            page.on('console', lambda m: m.type == 'error' and errors.append(f'console: {m.text}'))

            def bridge(ws):                       # pass everything through, remember the page's own messages
                server = ws.connect_to_server()
                # `open` would start the owner's real Chrome from the test copy: record it, do not pass it on.
                ws.on_message(lambda msg: (sent.append(msg), '"type":"open"' in msg or server.send(msg)))
                sockets.append(ws)
            page.route_web_socket(re.compile(r'/ws$'), bridge)
            push = lambda type_, **data: sockets[-1].send(json.dumps({'type': type_, **data}))
            # #chip-tools turns ok on `hello`, which rebuilds the page's state: inject only after it.
            ready = lambda: expect(page.locator('#chip-tools')).to_have_class(re.compile('(^| )ok( |$)'), timeout=60000)
            box = lambda s: page.locator(s).bounding_box()
            win = page.locator('#win-coding')

            page.goto(f'http://127.0.0.1:{PORT}/#orion-key={key}')
            ready()
            page.evaluate("for (const k of Object.keys(localStorage)) if (k.startsWith('orion.win.')) localStorage.removeItem(k)")
            page.evaluate("sessionStorage.removeItem('orion.codelink'); localStorage.removeItem('orion.layout')")
            page.reload()
            ready()
            errors.clear()
            page.wait_for_timeout(800)
            assert page.title() == 'ORION', page.title()
            assert not win.is_visible(), 'the window must start closed'
            floating_checks(page, expect, push, box)

            page.locator('#code-open').click()
            expect(win).to_be_visible()
            expect(win.locator('.cl-log .empty')).to_be_visible()
            page.wait_for_timeout(600)
            w, stage = box('#win-coding'), box('#stage')
            assert w['x'] >= 0 and w['y'] >= 0 and w['x'] + w['width'] <= 1600 and w['y'] + w['height'] <= 950, w
            assert w['x'] > stage['x'] + stage['width'] / 2, ('opens to the right of the core', w, stage)
            assert page.locator('.win-strands path').first.get_attribute('d'), 'a strand ties the window to the core'
            page.screenshot(path=str(SHOTS / '0-empty.png'))
            win.locator('.win-x').click()
            expect(win).to_be_hidden()
            print('PASS header link opens the window beside the core with a strand; × closes it')

            push('node_start', id=TASK, name='develop_orion', label='self-development', detail='coin flip', background=True)
            push('node_identity', id=TASK, project='orion', cwd='C:/orion', engineer='claude', model='claude-opus-5-5')
            for i, ev in enumerate(SESSION):
                push('code_stream', id=TASK, ts=f'12:00:{i:02d}', **ev)
            expect(win).to_be_visible()
            expect(win).to_have_class(re.compile(r'\blive\b'))
            expect(win.locator('.cl-ev')).to_have_count(len(SESSION))
            page.wait_for_timeout(600)
            lanes = (win.locator('.cl-ev.orion').count(), win.locator('.cl-ev.eng').count())
            assert lanes == (3, len(SESSION) - 3), lanes
            expect(win.locator('.cl-lane.eng b')).to_have_text('CLAUDE CODE')
            expect(win.locator('.cl-lane.eng span')).to_contain_text('claude-opus-5-5')
            expect(win.locator('header .meta')).to_have_text('LIVE · ORION')
            assert win.locator('.cl-files span').all_inner_texts() == ['coin.py'], 'one chip per edited file'
            assert win.locator('.cl-diff .del').count() == 1 and win.locator('.cl-diff .add').count() == 3
            assert win.locator('.k-output.bad').count() == 1
            assert win.locator('.k-brief .cl-text.folded').count() == 1, 'a long brief starts folded'
            win.locator('.k-brief .cl-more').click()
            assert win.locator('.k-brief .cl-text.folded').count() == 0
            assert 'onerror' in win.locator('.k-say .cl-text').inner_text() and win.locator('.cl-log img').count() == 0
            assert page.evaluate('window.__xss') is None, 'engineer text must stay text'
            expect(page.locator('#code-open')).to_have_class(re.compile(r'\blive\b'))
            page.screenshot(path=str(SHOTS / '1-live-session.png'))
            print(f'PASS a coding task opens the window by itself; {len(SESSION)} events on two lanes, diff, failed '
                  'output, file chip, folded brief; markup in engineer text is not executed')

            sent.clear()
            win.locator('.cl-controls input').fill('Use secrets.choice instead')
            win.locator('.cl-controls button[type=submit]').click()
            win.get_by_role('button', name='PAUSE').click()
            page.wait_for_timeout(300)
            msgs = [json.loads(m) for m in sent]
            assert {'type': 'coding_control', 'action': 'revise', 'task': TASK,
                    'instruction': 'Use secrets.choice instead'} in msgs, msgs
            assert {'type': 'coding_control', 'action': 'pause', 'task': TASK} in msgs, msgs
            assert win.locator('.cl-controls input').input_value() == ''
            print('PASS REVISE sends the typed correction for this task; PAUSE sends pause')

            page.evaluate("document.querySelector('#alerts').replaceChildren()")   # the test copy's reply to PAUSE
            before = box('#win-coding')
            head = box('#win-coding > header')
            page.mouse.move(head['x'] + 80, head['y'] + 12)
            page.mouse.down()
            page.mouse.move(head['x'] - 120, head['y'] + 72, steps=6)
            page.mouse.up()
            moved = box('#win-coding')
            assert abs(moved['x'] - (before['x'] - 200)) < 3 and abs(moved['y'] - (before['y'] + 60)) < 3, (before, moved)
            page.mouse.move(moved['x'] + moved['width'] - 5, moved['y'] + moved['height'] - 5)
            page.mouse.down()
            page.mouse.move(moved['x'] + moved['width'] - 85, moved['y'] + moved['height'] - 105, steps=6)
            page.mouse.up()
            sized = box('#win-coding')
            assert abs(sized['width'] - (moved['width'] - 80)) < 3 and abs(sized['height'] - (moved['height'] - 100)) < 3
            page.mouse.move(sized['x'] + 80, sized['y'] + 12)
            page.mouse.down()
            page.mouse.move(-400, -400, steps=4)
            page.mouse.up()
            edge = box('#win-coding')
            assert edge['x'] >= 0 and edge['y'] >= 0, ('a window cannot be dragged off the screen', edge)
            page.mouse.move(edge['x'] + 80, edge['y'] + 12)
            page.mouse.down()
            page.mouse.move(sized['x'] + 80, sized['y'] + 12, steps=4)
            page.mouse.up()
            print(f'PASS drag moves, the corner resizes ({moved["width"]:.0f}x{moved["height"]:.0f} -> '
                  f'{sized["width"]:.0f}x{sized["height"]:.0f}), and it stays on the screen')

            push('node_end', id=TASK, ok=True, summary='done')
            expect(win).to_have_class(re.compile(r'\bok\b'))
            expect(win.locator('.cl-controls')).to_be_hidden()
            expect(win.locator('.k-note.good')).to_have_text(re.compile('Finished'))
            expect(win.locator('header .meta')).to_have_text('DONE · ORION')
            assert 'live' not in (page.locator('#code-open').get_attribute('class') or '')
            page.screenshot(path=str(SHOTS / '2-finished.png'))
            print('PASS the end of the task turns the window green and removes the controls')

            page.reload()
            ready()
            page.wait_for_timeout(900)
            again = box('#win-coding')
            assert again and abs(again['x'] - sized['x']) < 3 and abs(again['width'] - sized['width']) < 3, (again, sized)
            assert win.locator('.cl-ev').count() == len(SESSION) + 1, 'the session survives the reload after a restart'
            print('PASS after a reload the window is back in its place with the finished session')

            push('hud_layout', action='close_windows')
            expect(win).to_be_hidden()
            push('hud_layout', action='coding_window')
            expect(win).to_be_visible()
            push('node_start', id='ffff0000', name='web_search', label='web search', detail='x', background=False)
            page.wait_for_timeout(200)
            assert win.locator('.cl-tab').count() == 0, 'ordinary tools do not appear in the Coding link'
            print('PASS voice actions coding_window / close_windows; other tools stay out of it')

            studio_checks(page, expect, sent, push)
            transmission_checks(page, expect, sent, push)
            production_checks(page, expect, sent, push)
            settings_checks(page, expect, push, work)

            wide_stage = box('#stage')
            push('hud_layout', action='classic_panels')      # the stage shrinks between the columns
            page.wait_for_timeout(900)
            d = page.locator('.win-strands path.ok[d^=M]').first.get_attribute('d')
            c = box('#stage')
            assert c['width'] < wide_stage['width'] - 400, (c, wide_stage)
            assert d and abs(float(d[1:].split()[0]) - (c['x'] + c['width'] / 2)) < 2, 'the strand follows the core'
            push('hud_layout', action='floating_windows')
            page.wait_for_timeout(900)

            page.set_viewport_size({'width': 800, 'height': 900})
            page.wait_for_timeout(500)
            assert not page.evaluate("document.body.classList.contains('floating')"), 'narrow screens keep the panels'
            assert page.evaluate("document.querySelector('#p-chat').parentNode.id") == 'col-left'
            assert page.locator('#open-tasks').is_hidden() and page.locator('#code-open').is_visible()
            sheet = box('#win-coding')
            assert sheet['x'] >= 0 and sheet['x'] + sheet['width'] <= 800 and sheet['width'] > 700, sheet
            page.locator('#win-coding .win-x').click()
            page.locator('#market-open').click()
            expect(page.locator('#win-marketing .ms-media')).to_be_visible()
            sheet = box('#win-marketing')
            assert sheet['x'] >= 0 and sheet['x'] + sheet['width'] <= 800, sheet
            page.screenshot(path=str(SHOTS / '5-studio-narrow.png'))
            page.screenshot(path=str(SHOTS / '3-narrow.png'))
            print('PASS the strand follows the core when panels slide; narrow screens get one full-width sheet')

            assert not errors, errors
            browser.close()
        print('ALL WINDOW CHECKS PASSED; screenshots in', SHOTS)
    finally:
        proc.terminate()
        try:
            proc.wait(15)
        except Exception:  # noqa: BLE001
            proc.kill()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == '__main__':
    run()
