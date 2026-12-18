"""Thin wrapper around the local Ollama server."""
from __future__ import annotations

import json
import logging
import re

import ollama

from .config import settings

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    pass


def _client() -> ollama.Client:
    return ollama.Client(host=settings()["llm"]["host"])


def check() -> tuple[bool, str]:
    """Is Ollama running and is the configured model installed?"""
    model = settings()["llm"]["model"]
    try:
        names = [m.model for m in _client().list().models]
    except Exception as e:  # noqa: BLE001
        return False, f"Ollama is not reachable at {settings()['llm']['host']} ({e}). Start Ollama."
    if not any(n == model or n.split(":")[0] == model for n in names):
        return False, f"Model '{model}' is not installed. Run: ollama pull {model}"
    return True, model


def _stream(messages, schema, opts, model, on_delta, think: bool):
    """Like chat(), but calls on_delta(everything written so far) as the answer arrives."""
    content = ""
    kw = {"think": False} if think else {}
    for part in _client().chat(model=model, messages=messages, format=schema, options=opts, stream=True, **kw):
        content += part.message.content or ""
        try:
            on_delta(content)
        except Exception:  # noqa: BLE001  (a display problem must not stop the writing)
            pass
    return content


def chat_json(system: str, user: str, schema: dict, temperature: float | None = None, on_delta=None) -> dict:
    cfg = settings()["llm"]
    opts = {"temperature": cfg["temperature"] if temperature is None else temperature, "num_ctx": cfg["num_ctx"]}
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    last_err = None
    for attempt in range(3):
        try:
            try:
                if on_delta:
                    content = _stream(messages, schema, opts, cfg["model"], on_delta, think=True)
                else:
                    content = _client().chat(model=cfg["model"], messages=messages, format=schema, options=opts,
                                             think=False).message.content or ""
            except (TypeError, ollama.ResponseError) as e:
                if "think" not in str(e).lower():
                    raise
                if on_delta:
                    content = _stream(messages, schema, opts, cfg["model"], on_delta, think=False)
                else:
                    content = _client().chat(model=cfg["model"], messages=messages, format=schema,
                                             options=opts).message.content or ""
            content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
            return json.loads(content)
        except json.JSONDecodeError as e:
            last_err = e
            log.warning("LLM returned invalid JSON (attempt %s): %s", attempt + 1, e)
        except ollama.ResponseError as e:
            raise LLMError(f"Ollama error: {e}") from e
        except Exception as e:  # connection errors etc.
            raise LLMError(f"Could not reach Ollama: {e}") from e
    raise LLMError(f"Model kept returning invalid JSON: {last_err}")
