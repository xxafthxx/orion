"""Authentication for the standalone Enterprise dashboard (`python -m enterprise dashboard`).

The dashboard can grant approvals and lift the stop switch, so a request is never trusted for what its headers
claim about itself. Every request must be authenticated:

- At startup the server makes a fresh random access key and saves it to `<data>/dashboard.key`, protected with
  user-scoped DPAPI on Windows (a 0600 file elsewhere). The launcher opens `http://127.0.0.1:<port>/#key=<key>`;
  the key rides in the URL *fragment*, which browsers never send to a server or put in a Referer.
- The page posts the key once to `/auth/session` and receives an HttpOnly, SameSite=Strict session cookie that is
  valid until the server stops. Scripts can instead send `Authorization: Bearer <key>`.
- Keys and sessions are compared in constant time. The Host header must name the loopback address and port the
  server is bound to (no DNS rebinding), the peer must be a loopback address, and every state-changing request
  must also carry a same-origin `Origin` header (CSRF protection on top of the SameSite cookie).

When ORION serves the same pages at /enterprise, ORION's own desktop-session gate has already run; it marks the
request scope with `orion.desktop_session`, which only server-side code can set.
"""
from __future__ import annotations

import ipaddress
import os
import secrets
from pathlib import Path

from .settings import cfg, data_dir

COOKIE = "enterprise_session"
KEY_FILE = "dashboard.key"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
ORION_SCOPE_FLAG = "orion.desktop_session"

_key: str | None = None
_session = secrets.token_urlsafe(48)          # a server restart signs every browser out


def _protect(raw: bytes) -> bytes:
    if os.name == "nt":
        import win32crypt
        return win32crypt.CryptProtectData(raw, "ORION Enterprise dashboard", None, None, None, 0)
    return raw


def _unprotect(raw: bytes) -> bytes:
    if os.name == "nt":
        import win32crypt
        return win32crypt.CryptUnprotectData(raw, None, None, None, 0)[1]
    return raw


def key_path() -> Path:
    return data_dir() / KEY_FILE


def rotate_key() -> str:
    """A new access key for this run of the server, written where only this Windows user can read it."""
    global _key
    value = secrets.token_urlsafe(32)
    path = key_path()
    tmp = path.with_suffix(".tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(_protect(value.encode("ascii")))
    os.replace(tmp, path)
    if os.name != "nt":
        os.chmod(path, 0o600)
    _key = value
    return value


def access_key() -> str:
    """The key of the running server (read from the protected file when another process made it)."""
    global _key
    if _key is None:
        path = key_path()
        _key = _unprotect(path.read_bytes()).decode("ascii") if path.exists() else rotate_key()
    return _key


def key_ok(value: str | None) -> bool:
    return bool(value) and secrets.compare_digest(value.encode(), access_key().encode())


def session_value() -> str:
    return _session


def session_ok(value: str | None) -> bool:
    return bool(value) and secrets.compare_digest(value.encode(), _session.encode())


def loopback(host: str | None) -> bool:
    if not host:
        return False
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def require_loopback_binding(host: str) -> None:
    if host.lower() == "localhost" or not loopback(host):
        raise RuntimeError("The Enterprise dashboard binds to a loopback address only (127.0.0.1 or ::1).")


def port() -> int:
    return int(cfg("server.port", 8795))


def bind_host() -> str:
    host = str(cfg("server.host", "127.0.0.1")).strip()
    require_loopback_binding(host)
    return host


def allowed_hosts() -> set[str]:
    host = bind_host()
    names = {f"[{host}]:{port()}" if ":" in host else f"{host}:{port()}", f"localhost:{port()}"}
    return {n.lower() for n in names}


def host_ok(host: str | None) -> bool:
    return bool(host) and host.lower() in allowed_hosts()


def origin_ok(origin: str | None) -> bool:
    return bool(origin) and origin.lower() in {f"http://{h}" for h in allowed_hosts()}


def bearer(header: str | None) -> str:
    if header and header[:7].lower() == "bearer ":
        return header[7:].strip()
    return ""


def dashboard_url(key: str | None = None) -> str:
    host = bind_host()
    shown = f"[{host}]" if ":" in host else host
    return f"http://{shown}:{port()}/#key={key or access_key()}"
