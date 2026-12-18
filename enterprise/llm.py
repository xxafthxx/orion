"""Model routing, v1: the local model for bulk reading. Deep work is done by an agent session through the CLI.

Only localhost is spoken to. Outside text must arrive already fenced by `guard.untrusted`.
"""
from __future__ import annotations

import json

import httpx

from . import guard
from .settings import cfg


def ask(system: str, user: str, as_json: bool = False) -> str:
    guard.check()
    host = cfg("llm.host", "http://localhost:11434")
    if not host.startswith(("http://localhost", "http://127.0.0.1")):
        raise guard.Refused("The engine's model must be local.")
    body = {"model": cfg("llm.model"), "stream": False, "keep_alive": "30m", "think": False,
            "options": {"num_ctx": cfg("llm.num_ctx", 24576), "temperature": 0.1},
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    if as_json:
        body["format"] = "json"
    r = httpx.post(f"{host}/api/chat", json=body, timeout=cfg("llm.timeout_s", 120))
    r.raise_for_status()
    return r.json()["message"]["content"]


def ask_json(system: str, user: str) -> dict:
    out = json.loads(ask(system, user, as_json=True))
    return out if isinstance(out, dict) else {}
