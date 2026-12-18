"""Ollama client shared by the brain and by tools that need a bit of writing."""
from __future__ import annotations

import asyncio
import queue
import threading
import time

import ollama

from . import config, control

client = ollama.Client(host=config.get("llm.host", "http://localhost:11434"))
_requests = set()
_lock = threading.Lock()


def cancel_all():
    with _lock:
        for token in _requests:
            token.cancel()


def chat(*, request_timeout_s=None, **kwargs):
    """A request-owned async connection; stop closes it even before the first token."""
    token = control.current() or control.Token()
    token.check()
    streaming = kwargs.get("stream", False)
    request_timeout = float(config.get("llm.timeout_s", 120) if request_timeout_s is None else request_timeout_s)
    if request_timeout <= 0:
        raise TimeoutError("Local model request has no time budget remaining.")

    def iterate():
        started = time.monotonic()
        first = None
        output = queue.Queue()
        stop = threading.Event()
        with _lock:
            _requests.add(token)

        async def request():
            api = ollama.AsyncClient(host=config.get("llm.host", "http://localhost:11434"))

            async def produce():
                stream = None
                try:
                    result = await api.chat(**kwargs)
                    if streaming:
                        stream = result
                        async for chunk in stream:
                            output.put(("value", chunk))
                    else:
                        output.put(("value", result))
                finally:
                    if stream is not None:
                        await stream.aclose()

            work = asyncio.create_task(produce())
            try:
                while not work.done():
                    if stop.is_set() or token.event.is_set():
                        work.cancel()
                        break
                    await asyncio.wait({work}, timeout=0.05)
                await work
            except asyncio.CancelledError:
                pass
            except Exception as e:
                output.put(("error", e))
            finally:
                await api._client.aclose()

        def worker():
            try:
                asyncio.run(request())
            except Exception as e:
                output.put(("error", e))
            finally:
                output.put(("end", None))

        thread = threading.Thread(target=worker, daemon=True, name="orion-model-request")
        thread.start()
        try:
            while True:
                token.check()
                if time.monotonic() - started > request_timeout:
                    raise TimeoutError("Local model request exceeded its time budget.")
                try:
                    kind, value = output.get(timeout=0.1)
                except queue.Empty:
                    continue
                token.check()
                if kind == "end":
                    return
                if kind == "error":
                    raise value
                if first is None:
                    first = time.monotonic() - started
                yield value
        finally:
            stop.set()
            thread.join(timeout=5)
            with _lock:
                _requests.discard(token)
            from . import reliability
            reliability.record("inference", elapsed=time.monotonic() - started, first_chunk_s=first,
                               model=kwargs.get("model", ""))

    if streaming:
        return iterate()
    stream = iterate()
    try:
        return next(stream)
    finally:
        stream.close()


def model() -> str:
    return config.get("llm.model", "gemma4:12b")


def options(**over) -> dict:
    o = {"temperature": config.get("llm.temperature", 0.4), "num_ctx": config.get("llm.num_ctx", 8192)}
    o.update(over)
    return o


def write(system: str, prompt: str, temperature: float = 0.6) -> str:
    r = chat(model=model(), think=False, keep_alive=config.get("llm.keep_alive", "30m"),
                    messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                    options=options(temperature=temperature))
    return (r.message.content or "").strip()


def check() -> tuple[bool, str]:
    try:
        names = [m.model for m in client.list().models]
    except Exception as e:  # noqa: BLE001
        return False, f"Ollama is not reachable: {e}"
    if model() not in names:
        return False, f"Model {model()} is not pulled. Run: ollama pull {model()}"
    return True, model()
