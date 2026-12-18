"""Shared by the official-API publishers (LinkedIn, Facebook Page, Instagram).

Tokens are read from `.env` in the project root (never from code or the brand profile). Every step is written to
the post's event log, so the dashboard and ORION's Transmission window show what is really happening.
"""
from __future__ import annotations

import os
from pathlib import Path

import httpx

from .. import db
from ..config import ROOT
from .base import PublishError, images_of

TIMEOUT = httpx.Timeout(60.0, read=300.0, write=300.0)
VIDEO = (".mp4", ".mov")
# Tests swap this for httpx.MockTransport; None means the real network.
TRANSPORT: httpx.BaseTransport | None = None


def secret(name: str) -> str:
    """A token from the environment or `.env` (KEY=value lines). Raises with setup help if it is missing."""
    value = os.environ.get(name, "")
    env = ROOT / ".env"
    if not value and env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            key, sep, rest = line.partition("=")
            if sep and key.strip() == name and not line.lstrip().startswith("#"):
                value = rest.strip().strip('"').strip("'")
    if not value:
        raise PublishError(f"{name} is not set. Add it to .env in the Marketing Agent folder (see README, "
                           "'Publishing through the official APIs').")
    return value


def client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, transport=TRANSPORT, follow_redirects=False)


def step(post: dict, text: str) -> None:
    """One line in the post's log per real step (shown live while it publishes)."""
    if post.get("id") is not None:
        db.log(post["id"], "info", text)


def media_of(post: dict) -> tuple[Path | None, bool]:
    """(the post's first media file, whether it is a video). A missing file is an error, not a silent text post."""
    files = images_of(post)
    if not files:
        return None, False
    f = Path(files[0])
    if not f.is_file():
        raise PublishError(f"The post's media file is missing: {f.name}")
    return f, f.suffix.lower() in VIDEO


def check(r: httpx.Response, what: str) -> httpx.Response:
    """Raise a readable PublishError for an API failure. Tokens never appear in the message."""
    if r.status_code < 400:
        return r
    try:
        body = r.json()
        err = body.get("error") if isinstance(body, dict) else None
        detail = (err.get("message") if isinstance(err, dict) else None) or body.get("message") or str(body)
        code = (err.get("code") if isinstance(err, dict) else None) or body.get("code") or body.get("serviceErrorCode")
    except ValueError:
        detail, code = r.text, None
    hint = ""
    if r.status_code in (401, 403) or code in (190, 200, 10):
        hint = " The token is missing a permission, has expired, or the account has no role on the page."
    elif r.status_code == 429 or code in (4, 17, 32, 613):
        hint = " The service is rate-limiting; try again later."
    raise PublishError(f"{what} failed ({r.status_code}{f', code {code}' if code else ''}): {str(detail)[:300]}{hint}")
