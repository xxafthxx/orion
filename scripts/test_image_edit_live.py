"""Opt-in private browser test of selection painting and local-model editing dispatch."""
import io
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import httpx
import numpy as np
from PIL import Image, ImageDraw
from playwright.sync_api import sync_playwright, expect
from orion import config, security


def main():
    with tempfile.TemporaryDirectory(prefix='orion-edit-live-') as tmp:
        data=Path(tmp)
        fixture=data/'fixture.png'
        im=Image.new('RGB',(256,256),(235,225,210));d=ImageDraw.Draw(im)
        d.rectangle((60,80,196,245),fill=(128,128,128));d.ellipse((95,15,160,80),fill=(180,130,100));im.save(fixture)
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        origin=f'http://127.0.0.1:{port}'
        env={**os.environ,'ORION_TEST':'1','ORION_PORT':str(port),'ORION_DATA_DIR':str(data),'PYTHONIOENCODING':'utf-8'}
        with (config.DATA/'image-edit-live.log').open('w',encoding='utf-8') as log:
            proc=subprocess.Popen([sys.executable,'-m','orion','--no-window'],cwd=config.ROOT,env=env,stdout=log,stderr=log,
                                  creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            try:
                with httpx.Client(timeout=10,trust_env=False) as api:
                    for _ in range(100):
                        if proc.poll() is not None:raise RuntimeError('Private server exited')
                        try:
                            if api.get(origin).status_code==200:break
                        except httpx.HTTPError:pass
                        time.sleep(.5)
                    key=security.read_access_key(data/security.KEY_FILE)
                    with sync_playwright() as p:
                        browser=p.chromium.launch(channel="chrome", headless=True)
                        page=browser.new_page(viewport={'width':1440,'height':1000})
                        sent=[];page.on('websocket',lambda ws:ws.on('framesent',lambda payload:sent.append(payload)))
                        errors=[];page.on('pageerror',lambda error:errors.append(str(error)))
                        page.goto(origin+'/#orion-key='+key)
                        expect(page.locator('#state-text')).not_to_have_text('CONNECTING',timeout=30000)
                        page.locator('#image-files').set_input_files(str(fixture))
                        page.locator('#image-tray').get_by_role('button',name='SELECT AREA').click()
                        dialog=page.locator('dialog.image-editor');expect(dialog).to_be_visible()
                        page.keyboard.press('Escape');expect(dialog).to_have_count(0)
                        assert not any('"type":"stop"' in message for message in sent),'Escape stopped unrelated tasks'
                        page.locator('#image-tray').get_by_role('button',name='SELECT AREA').click()
                        expect(dialog).to_be_visible()
                        for width in (320,390,1440):
                            page.set_viewport_size({'width':width,'height':1000})
                            bounds=dialog.bounding_box()
                            assert bounds['x']>=0 and bounds['x']+bounds['width']<=width+1,'Selection overflows viewport'
                        dialog.get_by_role('button',name='Invert',exact=True).click()
                        dialog.get_by_role('button',name='Clear',exact=True).click()
                        dialog.get_by_role('button',name='Use selection').click()
                        expect(dialog.locator('.selection-status')).to_contain_text('Paint an area')
                        canvas=dialog.locator('canvas');bounds=canvas.bounding_box()
                        x=bounds['x']+bounds['width']/2;y=bounds['y']+bounds['height']*.65
                        page.mouse.move(x,y);page.mouse.down();page.mouse.move(x+10,y+10,steps=3);page.mouse.up()
                        page.screenshot(path=str(config.DATA/'image-selection-test.png'))
                        dialog.get_by_role('button',name='Use selection').click()
                        expect(dialog).to_have_count(0,timeout=20000)
                        expect(page.locator('#image-tray img')).to_have_count(2)
                        page.locator('#text').fill('Change only the selected area to blue. Keep everything else exactly the same. Use recolor mode.')
                        page.locator('#send').click()
                        output=page.locator('.msg:not(.user) img.chat-image').last
                        expect(output).to_be_visible(timeout=180000)
                        response=page.request.get(origin+output.get_attribute('src'));assert response.ok
                        edited=np.asarray(Image.open(io.BytesIO(response.body())).convert('RGB'))
                        originals=np.asarray(im)
                        masks=page.locator('.msg.user img.chat-image')
                        assert masks.count()==2
                        response=page.request.get(origin+masks.nth(1).get_attribute('src'))
                        selected=np.asarray(Image.open(io.BytesIO(response.body())).convert('L'))
                        assert np.array_equal(edited[selected==0],originals[selected==0]),'Protected pixels changed'
                        assert np.any(edited[selected==255]!=originals[selected==255]),'Selected pixels unchanged'
                        assert edited[170,128,2]>edited[170,128,0],'Selection was not recolored blue'
                        page.locator('#text').fill('Actually make the same selected area green instead. Use recolor mode with the same original photo and selection.')
                        page.locator('#send').click()
                        expect(page.locator('.msg:not(.user) img.chat-image')).to_have_count(2,timeout=180000)
                        response=page.request.get(origin+output.get_attribute('src'))
                        followup=np.asarray(Image.open(io.BytesIO(response.body())).convert('RGB'))
                        assert np.array_equal(followup[selected==0],originals[selected==0])
                        assert followup[170,128,1]>followup[170,128,2],'Follow-up did not apply green'
                        # Reattach the original and exercise cutout through the real local model.
                        page.locator('#image-files').set_input_files(str(fixture))
                        page.locator('#image-tray').get_by_role('button',name='SELECT AREA').click()
                        expect(dialog).to_be_visible()
                        bounds=dialog.locator('canvas').bounding_box()
                        x=bounds['x']+bounds['width']/2;y=bounds['y']+bounds['height']*.65
                        page.mouse.click(x,y)
                        dialog.get_by_role('button',name='Eraser: off',exact=True).click()
                        page.mouse.click(x,y)
                        dialog.get_by_role('button',name='Clear',exact=True).click()
                        dialog.get_by_role('button',name='Use selection').click()
                        expect(dialog.locator('.selection-status')).to_contain_text('Paint an area')
                        dialog.get_by_role('button',name='Eraser: on',exact=True).click()
                        page.mouse.click(x,y)
                        dialog.get_by_role('button',name='Use selection').click()
                        expect(dialog).to_have_count(0,timeout=20000)
                        expect(page.locator('#image-tray img')).to_have_count(2)
                        page.locator('#text').fill('Remove the background. Keep only the selected subject with transparency. Use cutout mode.')
                        page.locator('#send').click()
                        expect(page.locator('.msg:not(.user) img.chat-image')).to_have_count(3,timeout=180000)
                        response=page.request.get(origin+output.get_attribute('src'));assert response.ok
                        cutout=np.asarray(Image.open(io.BytesIO(response.body())).convert('RGBA'))
                        masks=page.locator('.msg.user img.chat-image')
                        response=page.request.get(origin+masks.last.get_attribute('src'))
                        selected=np.asarray(Image.open(io.BytesIO(response.body())).convert('L'))
                        assert np.array_equal(cutout[:,:,:3],originals),'Cutout altered subject RGB'
                        assert np.array_equal(cutout[:,:,3],selected),'Cutout alpha differs from selection'
                        assert (cutout[:,:,3]==0).any() and (cutout[:,:,3]==255).any()
                        assert not errors,errors
                        page.screenshot(path=str(config.DATA/'image-edit-chat-test.png'))
                        print('PASS private browser: upload, empty selection rejection, brush, mask attachment, real model recolor dispatch, output, exact protected pixels, cutout transparency, no-attachment color follow-up, Escape isolation and phone selection layout')
                        browser.close()
            finally:
                proc.terminate()
                try:proc.wait(10)
                except subprocess.TimeoutExpired:proc.kill();proc.wait()

if __name__=='__main__':main()
