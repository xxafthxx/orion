"""Send one command to a running ORION over its WebSocket and print what happens (tool calls, progress, replies).

    .venv\\Scripts\\python.exe scripts\\ask.py "What time is it?"
    .venv\\Scripts\\python.exe scripts\\ask.py "Find clients: 2 plumbers in Leeds" --wait 5 --port 8791

Exit code 0 = ORION replied and no tool failed; 1 = a tool failed, the reply was an error, or nothing came back.
Used by scripts/selftest.py and by Claude Code to test a change through the real language model.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time

import inspect
from pathlib import Path

import websockets
import httpx

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from orion import security


async def ask(text: str, port: int = 8790, wait: float = 0.0, timeout: float = 240, quiet: bool = False,
              data_dir: Path | None = None) -> dict:
    """Returns {"replies": [...], "tools": [{name, ok, summary}], "ok": bool}."""
    out = {"replies": [], "tools": [], "speech": [], "ok": False}
    say = (lambda *a: None) if quiet else (lambda *a: print(*a, flush=True))
    origin = f"http://127.0.0.1:{port}"
    key = security.read_access_key(Path(data_dir) / security.KEY_FILE) if data_dir else security.access_key()
    async with httpx.AsyncClient(timeout=10, trust_env=False) as client:
        result = await client.post(f"{origin}/api/session", headers={"Origin": origin, "X-ORION-Setup": key})
        result.raise_for_status()
        cookie = client.cookies.get(security.COOKIE_NAME)
    if not cookie:
        raise RuntimeError("ORION refused authentication")
    headers = {"Cookie": f"{security.COOKIE_NAME}={cookie}"}
    # Support both websockets 13 and 14+ (the keyword was renamed).
    signature = inspect.signature(websockets.connect).parameters
    hdr_kw = "additional_headers" if "additional_headers" in signature else "extra_headers"
    opts = {hdr_kw: headers}
    if "proxy" in signature:
        opts["proxy"] = None  # local session cookies must not transit proxies
    async with websockets.connect(f"ws://127.0.0.1:{port}/ws", origin=origin,
                                  max_size=None, **opts) as ws:
        while json.loads(await ws.recv())["type"] != "hello":
            pass
        await ws.send(json.dumps({"type": "user_text", "text": text, "source": "text"}))
        t0, thinking, background, idle_at, names = time.time(), False, set(), None, {}
        while time.time() - t0 < timeout:
            try:
                m = json.loads(await asyncio.wait_for(ws.recv(), 1.0))
            except asyncio.TimeoutError:
                if idle_at and not background and time.time() - idle_at > 1.5 + wait:
                    break
                continue
            t, el = m["type"], f"{time.time() - t0:5.1f}s"
            if t == "reply" and m.get("final"):
                out["replies"].append({"text": m["text"], "error": bool(m.get("error"))})
                say(el, "REPLY:", m["text"], "[ERROR]" if m.get("error") else "")
            elif t == "speak":
                out["speech"].append({"text": m.get("text", ""), "cues": m.get("cues") or []})
                if m.get("cues"):
                    say(el, "  GESTURES:", ", ".join(f"{c['clip']}@{c['at']:.2f}" for c in m["cues"]), "| in:", (m.get("text") or "")[:90])
            elif t == "request_done":
                idle_at = time.time()  # direct control/status replies do not call the model
            elif t == "state":
                if m["state"] == "thinking":
                    thinking, idle_at = True, None
                elif thinking:
                    idle_at = time.time()
            elif t == "node_start":
                names[m["id"]] = m["name"]
                say(el, "TOOL >", m["name"], "|", m["detail"], "| background" if m["background"] else "")
                if m["background"]:
                    background.add(m["id"])
            elif t == "node_progress":
                say(el, "   ..", m["text"])
            elif t == "node_end":
                out["tools"].append({"name": names.get(m["id"], "?"), "ok": bool(m["ok"]), "summary": m["summary"]})
                say(el, "TOOL <", "ok" if m["ok"] else "FAIL", "|", m["summary"][:160])
                background.discard(m["id"])
            elif t == "alert":
                say(el, "ALERT:", m.get("title"), "-", m.get("text"))
    out["ok"] = bool(out["replies"]) and not any(r["error"] for r in out["replies"]) and all(t["ok"] for t in out["tools"])
    return out


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("text")
    ap.add_argument("--port", type=int, default=8790)
    ap.add_argument("--wait", type=float, default=0, help="extra seconds to keep listening after ORION goes idle")
    ap.add_argument("--timeout", type=float, default=240)
    a = ap.parse_args()
    try:
        r = asyncio.run(ask(a.text, a.port, a.wait, a.timeout))
    except OSError as e:
        print(f"Could not reach ORION on port {a.port}: {e}")
        return 1
    return 0 if r["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
