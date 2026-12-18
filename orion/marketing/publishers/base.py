from __future__ import annotations

from dataclasses import dataclass


@dataclass
class PublishResult:
    ok: bool
    url: str = ""
    screenshot: str = ""
    message: str = ""


class PublishError(RuntimeError):
    def __init__(self, message: str, screenshot: str = ""):
        super().__init__(message)
        self.screenshot = screenshot


def compose_text(post: dict) -> str:
    """The exact text that goes out: body, link, hashtags."""
    parts = [post["text"].strip()]
    if post.get("link"):
        parts.append(post["link"])
    if post.get("hashtags"):
        parts.append(post["hashtags"].strip())
    return "\n\n".join(p for p in parts if p)


def images_of(post: dict) -> list[str]:
    return [p for p in (post.get("image_path") or "").splitlines() if p.strip()]


class Publisher:
    """Publish one post. Raise PublishError on failure (with a screenshot path if possible)."""

    name = "base"

    def publish(self, post: dict, channel_cfg: dict, dry_run: bool = False) -> PublishResult:
        raise NotImplementedError
