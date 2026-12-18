"""Pluggable publishers. One module per channel/method; register it in PUBLISHERS.

To add a channel (e.g. Instagram): write publishers/instagram_browser.py with a class that
subclasses Publisher, add it below, and reference it from a brand profile:
    channels:
      instagram:
        publisher: instagram_browser
"""
from __future__ import annotations

from .base import Publisher, PublishError, PublishResult, compose_text  # noqa: F401


def get_publisher(name: str) -> Publisher:
    if name == "facebook_browser":
        from .facebook_browser import FacebookBrowserPublisher
        return FacebookBrowserPublisher()
    if name == "linkedin_api":
        from .linkedin_api import LinkedInApiPublisher
        return LinkedInApiPublisher()
    if name == "facebook_api":
        from .meta_api import FacebookApiPublisher
        return FacebookApiPublisher()
    if name == "instagram_api":
        from .meta_api import InstagramApiPublisher
        return InstagramApiPublisher()
    raise KeyError(f"Unknown publisher '{name}'")
