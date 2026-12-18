"""Opt-in private HUD image upload/vision browser test; no production restart."""
import base64
import os
import re
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import httpx
from playwright.sync_api import sync_playwright, expect
from orion import config, security


def main():
    fixture=Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix='orion-image-live-') as tmp:
        data=Path(tmp)
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0)); port=sock.getsockname()[1]
        origin=f'http://127.0.0.1:{port}'
        env={**os.environ,'ORION_TEST':'1','ORION_PORT':str(port),'ORION_DATA_DIR':str(data),'PYTHONIOENCODING':'utf-8'}
        with (config.DATA/'image-live-test.log').open('w',encoding='utf-8') as log:
            proc=subprocess.Popen([sys.executable,'-m','orion','--no-window'],cwd=config.ROOT,env=env,
                stdout=log,stderr=subprocess.STDOUT,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                for _ in range(100):
                    if proc.poll() is not None: raise RuntimeError('Private test server exited')
                    try:
                        if httpx.get(origin,timeout=1,trust_env=False).status_code==200: break
                    except httpx.HTTPError: pass
                    time.sleep(.3)
                else: raise RuntimeError('Private test server did not start')
                key=security.read_access_key(data/security.KEY_FILE)
                with sync_playwright() as p:
                    browser=p.chromium.launch(executable_path=config.chrome_path(),headless=True)
                    try:
                        page=browser.new_page(viewport={'width':1440,'height':1000})
                        errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
                        page.goto(origin+'/#orion-key='+key)
                        expect(page.locator("#state-text")).not_to_have_text("CONNECTING",timeout=30000)
                        page.locator('#image-files').set_input_files(str(fixture))
                        expect(page.locator("#image-tray img")).to_have_count(1)
                        raw=base64.b64encode(fixture.read_bytes()).decode()
                        for event,count in [('paste',2),('drop',3)]:
                            page.evaluate('''({raw,event}) => {
                              const bytes=Uint8Array.from(atob(raw),c=>c.charCodeAt(0));
                              const dt=new DataTransfer();dt.items.add(new File([bytes],'reference.png',{type:'image/png'}));
                              window.dispatchEvent(event==='paste'?new ClipboardEvent('paste',{clipboardData:dt,cancelable:true}):
                                new DragEvent('drop',{dataTransfer:dt,cancelable:true}));
                            }''',{'raw':raw,'event':event})
                            expect(page.locator("#image-tray img")).to_have_count(count)
                        page.locator('#image-tray button').last.click()
                        page.locator('#image-tray button').last.click()
                        page.locator('#text').fill('What object is shown in this attached image, and what color is it? Answer briefly; do not generate or change anything.')
                        page.locator('#send').click()
                        expect(page.locator(".msg.user img")).to_have_count(1,timeout=30000)
                        expect(page.locator(".msg:not(.user)").last).to_contain_text(re.compile("teapot",re.I),timeout=180000)
                        expect(page.locator(".msg:not(.user)").last).to_contain_text(re.compile("orange",re.I))
                        reply=page.locator('.msg:not(.user)').last.inner_text()
                        page.screenshot(path=str(config.DATA/'image-chat-test.png'))
                        page.reload()
                        expect(page.locator(".msg.user img")).to_have_count(1,timeout=30000)
                        page.get_by_role('button',name='USE IMAGE',exact=True).first.click()
                        expect(page.locator("#image-tray img")).to_have_count(1)
                        assert not errors,errors
                        print('PASS file selection, paste, drop, send, real vision, history reload and image reuse.')
                        print('Actual reply:',reply)
                    finally: browser.close()
            finally:
                proc.terminate()
                try: proc.wait(15)
                except subprocess.TimeoutExpired: proc.kill();proc.wait(5)

if __name__=='__main__': main()
