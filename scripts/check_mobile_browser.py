"""Real Chromium smoke test of the mobile page against a private, stubbed backend."""
import socket
import threading
import time
import re
import json
from pathlib import Path

from scripts.test_security import app, config, security
import uvicorn
from playwright.sync_api import sync_playwright, expect


def main():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        port = probe.getsockname()[1]
    config.CFG.setdefault('server', {})['port'] = port
    server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port, lifespan='off',
                                         proxy_headers=False, log_level='error'))
    worker = threading.Thread(target=server.run, daemon=True)
    worker.start()
    try:
        for _ in range(100):
            if server.started:
                break
            time.sleep(.05)
        origin = f'http://127.0.0.1:{port}'
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True, executable_path=config.chrome_path())
            try:
                context = browser.new_context(viewport={'width':390,'height':844},device_scale_factor=1,
                                              is_mobile=True,has_touch=True)
                context.add_cookies([{'name':security.COOKIE_NAME,'value':security.session_value(),
                                      'url':origin,'httpOnly':True,'sameSite':'Strict'}])
                page = context.new_page()
                errors = []
                page.on('pageerror',lambda error: errors.append(str(error)))
                page.goto(origin+'/mobile')
                expect(page.locator('#link')).to_have_text('Connected')
                assert page.title() == 'ORION'
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.get_by_role('button',name='Generate pairing code').click()
                expect(page.locator('#pair-code')).to_have_text(re.compile('^[A-F0-9]{10}$'))
                # Never include a pairing credential in screenshots or test output.
                page.evaluate("document.getElementById('pair-code').textContent = '••••••••••'")
                page.locator('#text').fill('What are you working on?')
                page.get_by_role('button',name='Send',exact=True).click()
                expect(page.locator('#text')).to_have_value('')
                from scripts.test_security import commands
                assert ('ask','What are you working on?','text') in commands
                page.screenshot(path='data/mobile-browser.png',full_page=True)
                page.set_viewport_size({'width':320,'height':740})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.set_viewport_size({'width':1280,'height':900})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                # Exercise the real dialog with a simulated remote challenge, while API tests above
                # independently verify that the backend gates actual commands on the nonce.
                sent = []
                def remote_socket(route):
                    def incoming(raw):
                        m = json.loads(raw)
                        sent.append(m)
                        if m['type'] == 'user_text':
                            route.send(json.dumps({'type':'remote_confirmation','token':'test-nonce',
                                                   'text':m['text']}))
                    route.on_message(incoming)
                    route.send(json.dumps({'type':'hello','boot':'browser-test','chat':[], 'tasks':[], 'feed':[]}))
                page.route_web_socket('**/ws',remote_socket)
                page.reload()
                expect(page.locator('#link')).to_have_text('Connected')
                page.locator('#text').fill('Review this instruction')
                page.get_by_role('button',name='Send',exact=True).click()
                expect(page.locator('#confirm')).to_be_visible()
                expect(page.locator('#confirm-text')).to_have_text('Review this instruction')
                page.get_by_role('button',name='Approve once').click()
                expect(page.locator('#confirm')).not_to_be_visible()
                assert any(m == {'type':'confirm_remote','token':'test-nonce'} for m in sent)
                assert not errors, errors
                print('PASS Chromium: authenticated connection, pairing UI, command delivery, confirmation dialog, 320/390/1280px layouts, no JS errors')
            finally:
                browser.close()
    finally:
        server.should_exit = True
        worker.join(10)


if __name__ == '__main__':
    main()
