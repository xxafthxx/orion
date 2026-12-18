"""Short-lived phone pairing. Codes and credentials never enter chat or persistent storage."""
import secrets
import threading
import time

from . import security

_lock = threading.Lock()
_code = ""
_expires = 0.0
_attempts = 0


def issue_code() -> str:
    global _code, _expires, _attempts
    with _lock:
        _code = secrets.token_hex(5).upper()
        _expires = time.monotonic() + 300
        _attempts = 0
        return _code


def redeem_code(value: str) -> str | None:
    global _code, _attempts
    with _lock:
        if not _code or time.monotonic() >= _expires or _attempts >= 5:
            return None
        _attempts += 1
        if not value.isascii() or not secrets.compare_digest(value.strip().upper(), _code):
            return None
        _code = ""
        return security.new_mobile_session()
