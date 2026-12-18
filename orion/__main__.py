"""python -m orion  ->  start the server and open the HUD in its own Chrome app window."""
from __future__ import annotations

import logging
import json
import secrets
import urllib.request
import socket
import subprocess
import sys
import threading
import time

from . import config, security


def open_hud(url: str) -> None:
    # URL fragments are not sent to the HTTP server or Referer. The HUD exchanges
    # this launcher-only secret for an HttpOnly, SameSite=Strict session cookie.
    url += "#orion-key=" + security.access_key()
    exe = config.chrome_path()
    if not exe:
        import webbrowser
        webbrowser.open(url)
        return
    # Dedicated profile so the microphone permission is remembered and ORION may speak without a click.
    subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={config.DATA / 'ui-profile'}", "--start-maximized",
                      "--autoplay-policy=no-user-gesture-required", "--no-first-run", "--no-default-browser-check"])


def port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def verified_running_server(host: str, port: int) -> bool:
    """Do not give the bootstrap key to an unrelated process occupying ORION's port."""
    challenge = secrets.token_hex(16)
    url = f"http://{security.expected_host()}/api/health?challenge={challenge}"
    try:
        # Never route localhost credentials or health checks through a proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(url, timeout=1) as resp:
            data = json.load(resp)
        proof = security.health_proof(challenge)
        return data.get("orion") is True and secrets.compare_digest(str(data.get("proof", "")), proof)
    except (OSError, ValueError, TypeError):
        return False


def main() -> None:
    config.ensure_dirs()
    if sys.stderr is None or sys.stdout is None:      # started with pythonw (no console): log to a file
        sys.stdout = sys.stderr = open(config.DATA / "orion.log", "a", encoding="utf-8", buffering=1)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    host, port = config.get("server.host", "127.0.0.1"), int(config.get("server.port", 8790))
    security.require_loopback_binding(str(host))
    security.access_key()
    url = f"http://{security.expected_host()}/"
    window = "--no-window" not in sys.argv
    if port_open(host, port):               # already running: verify before handing a browser any credential
        if not verified_running_server(host, port):
            raise SystemExit(f"Port {port} is occupied by an unverified service; refusing to launch HUD")
        if window:
            open_hud(url)
        return

    def later() -> None:
        for _ in range(60):
            if port_open(host, port) and verified_running_server(host, port):
                open_hud(url)
                return
            time.sleep(0.5)

    if window:
        threading.Thread(target=later, daemon=True).start()
    import uvicorn
    uvicorn.run("orion.server:app", host=host, port=port, log_level="warning",
                proxy_headers=False,  # retain the actual loopback peer behind Tailscale Serve
                ws_max_size=64 * 1024, ws_max_queue=8, timeout_keep_alive=5)


if __name__ == "__main__":
    main()
