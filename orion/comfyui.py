"""Local FLUX.2 Klein API integration using the installed ComfyUI core workflow."""
import random
import subprocess
import threading
import time
import uuid
from pathlib import Path
import httpx
from . import config, control, images

_lock = threading.Lock()
_server = None


def client():
    # This integration is intentionally localhost-only.
    return httpx.Client(base_url='http://127.0.0.1:8188', timeout=15, trust_env=False)


def ensure(ctx, api):
    global _server
    try:
        api.get('/system_stats').raise_for_status()
        return
    except httpx.HTTPError:
        pass
    if not config.get('comfyui.auto_start', True):
        raise RuntimeError('Start your ComfyUI server on port 8188 first.')
    root = Path(config.get('comfyui.root', 'ComfyUI_windows_portable')).resolve()
    exe, main = root/'python_embeded/python.exe', root/'ComfyUI/main.py'
    if not exe.is_file() or not main.is_file():
        raise RuntimeError('ComfyUI portable installation not found; check comfyui.root.')
    if _server is None or _server.poll() is not None:
        logs = config.DATA / 'comfyui'; logs.mkdir(parents=True, exist_ok=True)
        with (logs/'server.log').open('ab') as log:
            _server = subprocess.Popen([str(exe), '-s', str(main), '--windows-standalone-build',
                '--listen', '127.0.0.1', '--port', '8188', '--disable-auto-launch', '--lowvram'],
                cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            _pidfile().parent.mkdir(parents=True, exist_ok=True)
            _pidfile().write_text(str(_server.pid))        # so that ORION, and only ORION, can shut it down again
    ctx.stage('starting ComfyUI', 'Loading the local image server')
    for _ in range(90):
        control.sleep(1)
        if _server.poll() is not None:
            raise RuntimeError('ComfyUI exited during startup; see data/comfyui/server.log.')
        try:
            api.get('/system_stats').raise_for_status()
            return
        except httpx.HTTPError:
            pass
    raise RuntimeError('ComfyUI did not start within 90 seconds; see data/comfyui/server.log.')


def workflow(prompt, width, height, seed, reference=None, editing=False):
    def n(kind, **inputs): return {'class_type':kind, 'inputs':inputs}
    graph = {
        '1': n('UNETLoader', unet_name=config.get('comfyui.model','flux-2-klein-base-4b.safetensors'), weight_dtype='default'),
        '2': n('CLIPLoader', clip_name=config.get('comfyui.encoder','qwen_3_4b.safetensors'), type='flux2', device='default'),
        '3': n('VAELoader', vae_name=config.get('comfyui.vae','flux2-vae.safetensors')),
        '4': n('CLIPTextEncode', text=prompt, clip=['2',0]),
        '5': n('CLIPTextEncode', text='', clip=['2',0]),
        '6': n('CFGGuider', model=['1',0], positive=['4',0], negative=['5',0], cfg=5.0),
        '7': n('RandomNoise', noise_seed=seed),
        '8': n('KSamplerSelect', sampler_name='euler'),
        '9': n('Flux2Scheduler', steps=20, width=width, height=height),
        '10': n('EmptyFlux2LatentImage', width=width, height=height, batch_size=1),
        '11': n('SamplerCustomAdvanced', noise=['7',0], guider=['6',0], sampler=['8',0], sigmas=['9',0], latent_image=['10',0]),
        '12': n('VAEDecode', samples=['11',0], vae=['3',0]),
        '13': n('SaveImage', images=['12',0], filename_prefix='ORION/generated'),
    }
    if reference:
        graph['14'] = n('LoadImage', image=reference)
        graph['15'] = n('ImageScale', image=['14',0], upscale_method='lanczos', width=width, height=height, crop='center')
        graph['16'] = n('VAEEncode', pixels=['15',0], vae=['3',0])
        if editing:
            graph['15']['inputs']['crop'] = 'disabled'
            graph['17'] = n('ReferenceLatent', conditioning=['4',0], latent=['16',0])
            graph['18'] = n('ReferenceLatent', conditioning=['5',0], latent=['16',0])
            graph['6']['inputs'].update(positive=['17',0], negative=['18',0])
        else:
            graph['17'] = n('SplitSigmas', sigmas=['9',0], step=7)
            graph['11']['inputs'].update(latent_image=['16',0], sigmas=['17',1])
    return graph


def cancel_prompt(api, prompt_id):
    # Targeted interrupt is supported by this installed ComfyUI. Never interrupt another user's job.
    api.post('/queue', json={'delete':[prompt_id]}).raise_for_status()
    api.post('/interrupt', json={'prompt_id':prompt_id}).raise_for_status()
    deadline = time.monotonic()+30
    while time.monotonic()<deadline:
        state = api.get('/queue'); state.raise_for_status(); queues = state.json()
        owned = any(len(item)>1 and item[1]==prompt_id for key in ('queue_running','queue_pending')
                    for item in queues.get(key, []))
        if not owned:
            return
        time.sleep(0.2)
    raise control.ProcessCleanupError('ComfyUI has not confirmed that prompt '+prompt_id+' stopped.')


def _pidfile() -> Path:
    return config.ROOT / 'data' / 'comfyui' / 'server.pid'      # one for every copy of ORION on this PC: there is one server


def _ours():
    """The ComfyUI process an ORION started (None if it is gone, or the number now belongs to something else)."""
    import psutil
    try:
        proc = psutil.Process(int(_pidfile().read_text().strip()))
        line = ' '.join(proc.cmdline()).replace('\\', '/').lower()
        return proc if 'comfyui' in line and 'main.py' in line else None
    except (OSError, ValueError, psutil.Error):
        return None


def stop(reason: str = '') -> bool:
    """Shut the image server down if ORION started it and it is doing nothing. It keeps about 12 GB of memory and
    several of the graphics card while it idles; the next picture simply starts it again (about half a minute).
    A server the owner started himself is never touched."""
    global _server, _timer
    import psutil
    if _timer:
        _timer.cancel()
        _timer = None
    proc = _ours()
    if not proc:
        return False
    if not _lock.acquire(blocking=False):
        return False                                       # a picture is being made right now
    try:
        try:
            with client() as api:
                state = api.get('/queue').json()
                if state.get('queue_running') or state.get('queue_pending'):
                    return False                           # someone else's job is in it
        except httpx.HTTPError:
            pass                                           # not answering: nothing in it to lose
        for p in proc.children(recursive=True) + [proc]:
            try:
                p.terminate()
            except psutil.Error:
                pass
        psutil.wait_procs([proc], timeout=15)
        if proc.is_running():
            proc.kill()
        _pidfile().unlink(missing_ok=True)
        _server = None
        return True
    finally:
        _lock.release()


_timer = None


def stop_later():
    """After a picture: give the owner a few minutes to ask for another, then let the memory go."""
    global _timer
    minutes = float(config.get('comfyui.stop_after_idle_minutes', 5) or 0)
    if _timer:
        _timer.cancel()
    if minutes <= 0:
        return
    _timer = threading.Timer(minutes * 60, stop)
    _timer.daemon = True
    _timer.start()


def release_idle():
    """Release cached models after our work; never clear or interrupt another job."""
    if not config.get('comfyui.release_idle_models', True):
        return
    try:
        with client() as api:
            response = api.get('/queue'); response.raise_for_status()
            state = response.json()
            if not state.get('queue_running') and not state.get('queue_pending'):
                api.post('/free', json={'unload_models':True,'free_memory':True}).raise_for_status()
    except httpx.HTTPError:
        pass  # Cache cleanup cannot turn a completed image into a failed task.


def generate(ctx, prompt, width=768, height=768, image_id='', editing=False):
    control.check()
    if not isinstance(prompt,str) or not 1 <= len(prompt.strip()) <= 6000:
        raise RuntimeError('Supply an image prompt of 1–6000 characters.')
    if any(type(v) is not int or v < 256 or v > 1024 or v % 64 for v in (width,height)):
        raise RuntimeError('Image dimensions must be multiples of 64 between 256 and 1024.')
    if editing and not image_id: raise ValueError('Editing requires a source image.')
    reference_path = images.path(image_id) if image_id else None
    while not _lock.acquire(timeout=0.2):
        ctx.check()
    prompt_id = None
    try:
        with client() as api:
            ensure(ctx, api)
            reference = None
            if reference_path:
                r = api.post('/upload/image', files={'image':('orion-'+image_id+'.png',reference_path.read_bytes(),'image/png')}, data={'overwrite':'false'})
                r.raise_for_status(); item=r.json()
                reference = (item.get('subfolder','').rstrip('/')+'/' if item.get('subfolder') else '')+item['name']
            seed = random.SystemRandom().randrange(2**32)
            ctx.check()
            prompt_id = str(uuid.uuid4())
            deadline = time.monotonic()+float(config.get('comfyui.timeout_minutes',20))*60
            try:
                result = api.post('/prompt', json={'prompt':workflow(prompt,width,height,seed,reference,editing),
                    'prompt_id':prompt_id,'client_id':uuid.uuid4().hex})
                if result.status_code != 200:
                    raise RuntimeError('ComfyUI rejected the workflow: '+result.text[:900])
                if result.json().get('prompt_id') != prompt_id:
                    raise RuntimeError('ComfyUI returned an unexpected job ID.')
                ctx.stage('generating image', 'FLUX.2 Klein: queued or rendering in local ComfyUI')
                while time.monotonic()<deadline:
                    control.sleep(1)
                    r=api.get('/history/'+prompt_id); r.raise_for_status()
                    record=r.json().get(prompt_id)
                    if not record:
                        continue
                    if record.get('status',{}).get('status_str')=='error':
                        raise RuntimeError('ComfyUI generation failed: '+str(record.get('status',{}).get('messages',[]))[-900:])
                    outputs=[im for node in record.get('outputs',{}).values() for im in node.get('images',[]) if im.get('type')=='output']
                    if outputs:
                        ctx.check()
                        item=outputs[0]
                        with api.stream('GET','/view',params={k:item[k] for k in ('filename','subfolder','type') if k in item}) as download:
                            download.raise_for_status(); raw=bytearray()
                            for chunk in download.iter_bytes():
                                ctx.check(); raw.extend(chunk)
                                if len(raw)>images.MAX_BYTES: raise RuntimeError('Generated image exceeds 12 MB.')
                        artifact=images.save(bytes(raw),'FLUX generated image',kind='generated')
                        return {**artifact,'seed':seed,'prompt_id':prompt_id}
                    if record.get('status',{}).get('completed'):
                        raise RuntimeError('ComfyUI finished without an output image.')
                raise TimeoutError('Image generation exceeded its time budget.')
            except BaseException:
                try:
                    cancel_prompt(api,prompt_id)
                except httpx.HTTPError as exc:
                    raise RuntimeError('Could not confirm ComfyUI cancellation; check prompt '+prompt_id) from exc
                raise
    finally:
        release_idle()
        _lock.release()
        stop_later()
