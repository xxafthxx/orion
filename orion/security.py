"""Security boundary for the local HUD.

The browser gets an HttpOnly session cookie only after proving it was opened by
ORION's launcher. The launcher supplies the access key in a URL *fragment* (never
sent to HTTP servers or included in normal Referer headers).

Windows keys are protected at rest with user-scoped DPAPI; POSIX keys live in a
0600 file. Local malware running as the same user remains outside this boundary.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import os
import secrets
import socket
import time
import re
from pathlib import Path

from . import config

COOKIE_NAME = "orion_session"
KEY_FILE = ".orion-access-key"
_SESSION = secrets.token_urlsafe(48)  # invalidate all browser sessions on service restart
_key: str | None = None
_mobile_sessions: dict[str, float] = {}


def _key_path() -> Path:
    return config.DATA / KEY_FILE


def _protect(raw: bytes) -> bytes:
    if os.name == "nt":
        try:
            import win32crypt
        except ImportError as exc:
            raise RuntimeError("ORION authentication requires pywin32 on Windows") from exc
        return win32crypt.CryptProtectData(raw, "ORION local authentication", None, None, None, 0)
    return raw


def _unprotect(raw: bytes) -> bytes:
    if os.name == "nt":
        try:
            import win32crypt
        except ImportError as exc:
            raise RuntimeError("ORION authentication requires pywin32 on Windows") from exc
        return win32crypt.CryptUnprotectData(raw, None, None, None, 0)[1]
    return raw


def read_access_key(path: Path) -> str:
    value = _unprotect(path.read_bytes()).decode("ascii")
    if len(value) < 40 or not value.isascii():
        raise RuntimeError("ORION access key is invalid; stop the server and rotate the key")
    return value


def access_key() -> str:
    """Create/read the installation-specific bootstrap key. Never log or return it in HTTP."""
    global _key
    if _key is not None:
        return _key
    config.DATA.mkdir(parents=True, exist_ok=True)
    path = _key_path()
    if not path.exists():
        value = secrets.token_urlsafe(48)
        protected_value = _protect(value.encode("ascii"))  # fail before creating a file if DPAPI is unavailable
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        try:
            fd = os.open(path, flags, 0o600)
        except FileExistsError:
            pass  # another ORION process created it first
        else:
            with os.fdopen(fd, "wb") as f:
                f.write(protected_value)
    if os.name != "nt":
        os.chmod(path, 0o600)
    # An autostart and a manual launch can race while the key is being created.
    for attempt in range(10):
        try:
            value = read_access_key(path)
            break
        except (RuntimeError, UnicodeDecodeError):
            if attempt == 9:
                raise
            time.sleep(0.05)
    _key = value
    return value


def authorized_key(value: str | None) -> bool:
    return bool(value) and secrets.compare_digest(value, access_key())


def session_value() -> str:
    return _SESSION


def authorized_session(value: str | None) -> bool:
    return bool(value) and (secrets.compare_digest(value, _SESSION)
                            or _mobile_sessions.get(value, 0) > time.monotonic())


def new_mobile_session() -> str:
    for key, expiry in list(_mobile_sessions.items()):
        if expiry <= time.monotonic():
            _mobile_sessions.pop(key, None)
    if len(_mobile_sessions) >= 6:
        _mobile_sessions.pop(next(iter(_mobile_sessions)))
    value = secrets.token_urlsafe(48)
    _mobile_sessions[value] = time.monotonic() + 604800
    return value


def _loopback(host: str) -> bool:
    if host.lower() == "localhost":
        try:
            addresses = socket.getaddrinfo("localhost", None, proto=socket.IPPROTO_TCP)
            return bool(addresses) and all(ipaddress.ip_address(a[4][0]).is_loopback for a in addresses)
        except (OSError, ValueError):
            return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def require_loopback_binding(host: str) -> None:
    if not _loopback(host):
        raise RuntimeError("ORION refuses to bind outside loopback. Use 127.0.0.1 or ::1 (no public/LAN bind).")


def expected_host() -> str:
    host = str(config.get("server.host", "127.0.0.1")).strip()
    require_loopback_binding(host)
    port = int(config.get("server.port", 8790))
    if not 1 <= port <= 65535:
        raise RuntimeError("Invalid ORION port")
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def host_ok(host: str | None) -> bool:
    return bool(host) and host.lower() in (expected_host().lower(), remote_host())


def remote_host() -> str:
    """An explicit single Tailscale HTTPS hostname; never a wildcard or forwarded header."""
    value = str(config.get("mobile.hostname", "")).strip().lower()
    if re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.ts\.net", value):
        return value
    return ""


def origin_ok(origin: str | None) -> bool:
    # Missing Origin is NOT acceptable: browser requests and official CLI set it.
    return bool(origin) and (origin.lower() == f"http://{expected_host()}".lower()
                             or bool(remote_host()) and origin.lower() == f"https://{remote_host()}")


def remote_request(host: str | None, origin: str | None = None) -> bool:
    return bool(remote_host()) and ((host or "").lower() == remote_host()
                                    or (origin or "").lower() == f"https://{remote_host()}")


def request_origin_ok(host: str | None, origin: str | None) -> bool:
    if not host or not origin:
        return False
    expected = f"https://{remote_host()}" if host.lower() == remote_host() else f"http://{expected_host()}"
    return host_ok(host) and origin.lower() == expected.lower()


def client_ok(host: str | None) -> bool:
    return bool(host) and _loopback(host)


def health_proof(challenge: str) -> str:
    """Authenticated local-server identity check for the launcher, never an access token."""
    if len(challenge) != 32 or any(c not in "0123456789abcdef" for c in challenge):
        raise ValueError("Invalid challenge")
    return hmac.new(access_key().encode(), ("orion-health:" + challenge).encode(), hashlib.sha256).hexdigest()
