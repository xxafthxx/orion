"""Phone HUD in Chromium; HTTPS transport routed to real isolated FastAPI security routes."""
import json
from contextlib import ExitStack
from unittest.mock import patch

from scripts.test_security import app, commands, config, security
from orion import mobile
from fastapi.testclient import TestClient
from playwright.sync_api import sync_playwright, expect


def main():
    hostname = 'orion-pc.tailnet-example.ts.net'
    origin = 'https://' + hostname
    with patch.dict(config.CFG, {'mobile': {'hostname': hostname}}), ExitStack() as stack:
        client = TestClient(app, base_url=origin, client=('127.0.0.1', 1234))
        stack.callback(client.close)
        playwright = stack.enter_context(sync_playwright())
        browser = playwright.chromium.launch(headless=True, executable_path=config.chrome_path())
        stack.callback(browser.close)
        context = browser.new_context(viewport={'width':390, 'height':844}, is_mobile=True, has_touch=True)
        errors = []
        page = context.new_page()
        page.on('pageerror', lambda error: errors.append(str(error)))

        def http(route):
            request = route.request
            headers = dict(request.headers)
            headers['host'] = hostname
            # Browser cookie jar is authoritative, never TestClient's persistent jar.
            client.cookies.clear()
            response = client.request(request.method, request.url, headers=headers, content=request.post_data_buffer)
            route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

        def socket(route):
            cookies = context.cookies(origin)
            cookie = '; '.join(c['name'] + '=' + c['value'] for c in cookies)
            backend = stack.enter_context(client.websocket_connect('/ws', headers={
                'host': hostname, 'origin': origin, 'cookie': cookie}))
            route.send(backend.receive_text())

            def incoming(raw):
                message = json.loads(raw)
                backend.send_text(raw)
                if message['type'] in ('user_text', 'coding_control', 'cancel_task'):
                    route.send(backend.receive_text())
            route.on_message(incoming)

        page.route(origin + '/**', http)
        page.route_web_socket('**/ws', socket)
        page.goto(origin + '/')
        expect(page.locator('#phone-pair')).to_be_visible()
        page.locator('#phone-code').fill('WRONG')
        page.get_by_role('button', name='Pair phone', exact=True).click()
        expect(page.locator('#pair-notice')).to_contain_text('Invalid or expired')
        page.locator('#phone-code').fill(mobile.issue_code())
        page.get_by_role('button', name='Pair phone', exact=True).click()
        expect(page.locator('#phone-pair')).to_be_hidden()
        expect(page.locator('#chip-link')).to_have_class('chip ok')
        assert page.title() == 'ORION'
        commands.clear()
        page.locator('#text').fill('Tell me an interesting fact')
        page.locator('#send').click()
        expect(page.locator('#remote-confirm')).to_be_visible()
        assert not commands, commands
        page.locator('#remote-decline').click()
        assert not commands, commands
        page.locator('#text').fill('Tell me an interesting fact')
        page.locator('#send').click()
        expect(page.locator('#remote-review')).to_have_text('Tell me an interesting fact')
        page.locator('#remote-approve').click()
        expect(page.locator('#remote-confirm')).to_be_hidden()
        # Synchronize through a later server challenge before checking execution.
        page.locator('#text').fill('Second request')
        page.locator('#send').click()
        expect(page.locator('#remote-review')).to_have_text('Second request')
        assert commands == [('ask', 'Tell me an interesting fact', 'text')], commands
        page.keyboard.press('Escape')
        expect(page.locator('#remote-confirm')).to_be_hidden()
        for width, height in [(320,740), (390,844), (844,390), (1280,900)]:
            page.set_viewport_size({'width':width, 'height':height})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth'), width
            for selector in ['#core', '#form', '#p-chat', '#p-mission']:
                expect(page.locator(selector)).to_be_visible()
            if width <= 900:
                assert page.locator('#chat').bounding_box()['height'] >= 200
                for selector in ['#p-system', '#p-marketing', '#p-reminders', '#p-leads', '#p-feed']:
                    expect(page.locator(selector)).to_be_visible()
                    assert page.locator(selector).bounding_box()['height'] >= 50
        page.set_viewport_size({'width':390, 'height':844})
        page.screenshot(path='data/dashboard-phone.png', full_page=True)
        assert not errors, errors
        print('PASS root HUD: real pairing, rejected code, confirmation before dispatch, cancel/Escape, '
              'one approved command, core/all panels, 320/390/844/1280px, no JS errors')


if __name__ == '__main__':
    main()
