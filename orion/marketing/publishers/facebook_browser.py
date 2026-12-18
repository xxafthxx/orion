"""Facebook Page publisher that drives a real, visible Chrome with Playwright.

Uses a dedicated persistent Chrome profile (data/chrome-profile) where you logged in once with
login_facebook.bat. It moves at a normal human pace and does nothing to hide that it is
automated: no stealth plugins, no fingerprint changes, no captcha solving. If Facebook shows a
checkpoint or captcha, the post fails with a screenshot and you handle it by hand.

Works with the Facebook interface in English or Bulgarian (see LABELS).
"""
from __future__ import annotations

import logging
import random
import re
import threading
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import Page, TimeoutError as PWTimeout, sync_playwright

from ..config import ROOT, SCREENSHOTS, settings
from .base import Publisher, PublishError, PublishResult, compose_text, images_of

log = logging.getLogger(__name__)

# One browser at a time: the Chrome profile can only be opened by one process/context.
BROWSER_LOCK = threading.Lock()


def profile_dir() -> Path:
    p = Path(settings()["browser"]["profile_dir"])
    return p if p.is_absolute() else ROOT / p


def pause(a: float = 0.8, b: float = 2.2) -> None:
    time.sleep(random.uniform(a, b))


def open_context(p):
    cfg = settings()["browser"]
    profile_dir().mkdir(parents=True, exist_ok=True)
    return p.chromium.launch_persistent_context(
        str(profile_dir()),
        channel=cfg.get("channel") or None,
        headless=False,
        viewport=None,
        args=["--start-maximized"],
    )


def login_session() -> None:
    """Open the dedicated profile on facebook.com so you can log in once. Close the window when done."""
    with BROWSER_LOCK, sync_playwright() as p:
        ctx = open_context(p)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://www.facebook.com/")
        print("Log in to Facebook in the Chrome window (tick 'remember me' if asked).")
        print("Then open your Page once and switch to it if Facebook offers. Close the window when done.")
        try:
            while ctx.pages:
                time.sleep(1)
        except Exception:  # noqa: BLE001
            pass
        try:
            ctx.close()
        except Exception:  # noqa: BLE001
            pass


class FacebookBrowserPublisher(Publisher):
    name = "facebook_browser"

    def publish(self, post: dict, channel_cfg: dict, dry_run: bool = False) -> PublishResult:
        page_url = (channel_cfg.get("page_url") or "").strip()
        if not page_url:
            raise PublishError("No page_url set for facebook_page in the brand profile.")
        dry_run = dry_run or bool(settings()["browser"].get("dry_run"))
        if not BROWSER_LOCK.acquire(timeout=600):
            raise PublishError("Browser is busy (another post or login is using it).")
        try:
            with sync_playwright() as p:
                ctx = open_context(p)
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.set_default_timeout(20000)
                try:
                    return self._run(page, post, channel_cfg, page_url, dry_run)
                except PublishError as e:
                    if not e.screenshot:
                        e.screenshot = shot(page, post, "error")
                    raise
                except Exception as e:  # noqa: BLE001
                    raise PublishError(f"{type(e).__name__}: {e}", shot(page, post, "error")) from e
                finally:
                    pause(1.5, 3)
                    try:
                        ctx.close()
                    except Exception:  # noqa: BLE001
                        pass
        finally:
            BROWSER_LOCK.release()

    # ------------------------------------------------------------------------------------

    def _run(self, page: Page, post: dict, cfg: dict, page_url: str, dry_run: bool) -> PublishResult:
        L = labels(cfg)
        page_name = (cfg.get("page_name") or "").strip()
        page.goto(page_url, wait_until="domcontentloaded")
        pause(2.5, 4.5)
        check_logged_in(page)

        # New Pages experience: switch from your profile to the Page if Facebook offers it.
        switch = page.get_by_role("button", name=L["switch"])
        if visible(switch):
            log.info("Switching to the Page profile")
            switch.first.click()
            pause(1.5, 3)
            confirm = page.get_by_role("dialog").get_by_role("button", name=L["switch_confirm"])
            if visible(confirm):
                confirm.first.click()
            page.wait_for_load_state("domcontentloaded")
            pause(4, 6)
            page.goto(page_url, wait_until="domcontentloaded")
            pause(2.5, 4.5)
            check_logged_in(page)
            if visible(page.get_by_role("button", name=L["switch"])):
                raise PublishError("Could not switch to acting as the Page.")

        # Open the composer (it may be below the fold; clicking scrolls to it).
        opener = page.get_by_role("button", name=L["composer"])
        if not visible(opener, 8000):
            raise PublishError("Could not find the Page's post composer "
                               "(What's on your mind? / За какво си мислите?).")
        opener.first.scroll_into_view_if_needed()
        pause(0.5, 1.2)
        opener.first.click()
        pause(1.5, 3)

        dialog = composer_dialog(page)
        try:
            dialog.wait_for(state="visible", timeout=15000)
        except PWTimeout as e:
            raise PublishError("The 'Create post' dialog did not open.") from e

        # Safety: make sure we post as the Page, not as the personal profile.
        if page_name and page_name.lower() not in dialog.inner_text().lower():
            raise PublishError(f"Composer is not posting as '{page_name}'. Aborted before typing anything.")

        box = dialog.get_by_role("textbox").first
        box.click()
        pause(0.4, 0.9)
        # Facebook can restore an unsent draft: clear anything already in the box.
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        pause(0.4, 0.9)
        type_human(page, compose_text(post))
        pause(1, 2)

        imgs = images_of(post)
        if imgs:
            missing = [i for i in imgs if not Path(i).exists()]
            if missing:
                raise PublishError(f"Media file not found: {missing[0]}")
            file_input = dialog.locator('input[type="file"]')
            if file_input.count() == 0:
                btn = dialog.get_by_role("button", name=L["photo"])
                if not visible(btn):
                    raise PublishError("Could not find the Photo/video button.")
                btn.first.click()
                pause(1, 2)
                file_input = dialog.locator('input[type="file"]')
            if file_input.count() == 0:
                raise PublishError("Could not find where to attach the image/video.")
            file_input.first.set_input_files(imgs)
            videos = [i for i in imgs if Path(i).suffix.lower() in (".mp4", ".mov", ".webm")]
            pause(3 + 2 * len(imgs) + 10 * len(videos), 5 + 2 * len(imgs) + 15 * len(videos))
        has_video = any(Path(i).suffix.lower() in (".mp4", ".mov", ".webm") for i in imgs)
        wait_secs = 300 if has_video else 60  # uploads must finish before Next/Post enables

        # Photo/text posts: "Next" -> "Post settings" -> "Post". Videos become reels:
        # "Next" -> "Edit reel" -> "Next" -> reel settings -> "Post". Older flow: "Post" in the composer.
        post_btn = page.get_by_role("dialog").get_by_role("button", name=L["post"])
        for _ in range(4):
            if visible(post_btn, 1500):
                break
            nxt = page.get_by_role("dialog").get_by_role("button", name=L["next"])
            if not visible(nxt, 4000):
                break
            wait_enabled(nxt.last, wait_secs)
            pause(0.8, 1.6)
            nxt.last.click()
            pause(2, 3.5)
        if not visible(post_btn, 8000):
            raise PublishError("Could not find the Post button.")
        wait_enabled(post_btn.last, wait_secs)

        if dry_run:
            screenshot = shot(page, post, "dryrun")
            close_composer(page, L)
            return PublishResult(True, page_url, screenshot, "Dry run: everything filled in, Post not clicked.")

        pause(1, 2.5)
        post_btn.last.click()
        log.info("Clicked Post for post %s", post["id"])
        try:
            page.wait_for_function(
                "re => ![...document.querySelectorAll('[role=dialog]')]"
                ".some(d => new RegExp(re, 'i').test(d.getAttribute('aria-label') || ''))",
                arg=L["dialogs"].pattern, timeout=120000)
        except PWTimeout as e:
            raise PublishError("Clicked Post, but the composer did not close within 2 minutes. "
                               "Check the Page before retrying (it may or may not have posted).") from e
        pause(4, 6)
        return PublishResult(True, page_url, shot(page, post, "posted"), "Posted.")


# ---- interface labels ------------------------------------------------------------------
# Facebook shows its interface in the account's language (and sometimes mixes English in).
# Each entry matches English and Bulgarian; add another language with channels.<name>.labels
# in the brand profile, e.g. labels: {composer: "Was machst du gerade"}.
LABELS = {
    "composer": r"What.s on your mind|Create post|За какво си мислите|Създаване на публикация|Създайте публикация",
    "photo": r"^(Photo/video|Photo/Video|Снимка/видеоклип|Снимка/видео)$",
    "next": r"^(Next|Напред|Следващ)$",
    "post": r"^(Post|Публикация|Публикуване|Публикувай)$",
    "back": r"^(Back|Назад)$",
    "close": r"^(Close composer dialog|Close|Затваряне)$",
    "discard": r"^(Discard|Leave|Leave page|Отхвърляне|Напускане|Изтриване|Да, отхвърли)",
    "switch": r"^(Switch( now)?|Превключване( сега)?|Превключете( сега)?)$",
    "switch_confirm": r"^(Switch|Превключване|Превключете)$",
    "dialogs": r"^(Create post|Post settings|Създаване на публикация|Настройки на публикацията)$",
}


def labels(cfg: dict) -> dict:
    out = {}
    extra = cfg.get("labels") or {}
    for k, pat in LABELS.items():
        if extra.get(k):
            pat = f"{pat}|{extra[k]}"
        out[k] = re.compile(pat, re.I)
    return out


def composer_dialog(page: Page):
    """The 'Create post' dialog is the one that holds the text box."""
    return page.get_by_role("dialog").filter(has=page.get_by_role("textbox")).last


def close_composer(page: Page, L: dict) -> None:
    """Leave the composer without posting and discard the draft."""
    for _ in range(4):
        back = page.get_by_role("dialog").get_by_role("button", name=L["back"])
        if visible(back, 800):
            back.last.click()
            pause(0.8, 1.4)
            continue
        close = page.get_by_role("dialog").get_by_role("button", name=L["close"])
        if visible(close, 800):
            close.last.click()
            pause(0.8, 1.4)
        discard = page.get_by_role("button", name=L["discard"])
        if visible(discard, 1500):
            discard.last.click()
            pause(0.8, 1.4)
        if not visible(composer_dialog(page), 800):
            return
    log.warning("Composer did not close cleanly after the dry run")


# ---- helpers ---------------------------------------------------------------------------

def visible(loc, timeout: float = 2500) -> bool:
    try:
        loc.first.wait_for(state="visible", timeout=timeout)
        return True
    except Exception:  # noqa: BLE001
        return False


def wait_enabled(loc, seconds: int) -> None:
    end = time.time() + seconds
    while time.time() < end:
        if loc.get_attribute("aria-disabled") != "true" and loc.is_enabled():
            return
        time.sleep(1)
    raise PublishError("The Post button stayed disabled (image upload stuck or text rejected?).")


def check_logged_in(page: Page) -> None:
    url = page.url.lower()
    if "checkpoint" in url or "captcha" in url:
        raise PublishError("Facebook is showing a security checkpoint. Open Chrome with login_facebook.bat and resolve it by hand.")
    if "/login" in url or page.locator('input[name="email"]').count() > 0 and page.locator('input[name="pass"]').count() > 0:
        raise PublishError("Not logged in to Facebook in the agent's Chrome profile. Run login_facebook.bat.")


def type_human(page: Page, text: str) -> None:
    """Type like a person: per-character delay with some variation, Enter for new lines."""
    lines = text.split("\n")
    for i, line in enumerate(lines):
        for chunk in re.findall(r"\S+\s*|\s+", line):
            page.keyboard.type(chunk, delay=random.randint(25, 70))
            if random.random() < 0.08:
                pause(0.3, 0.9)
        if i < len(lines) - 1:
            page.keyboard.press("Enter")
            time.sleep(random.uniform(0.1, 0.35))


def shot(page: Page, post: dict, tag: str) -> str:
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)
    path = SCREENSHOTS / f"post{post.get('id', 0)}-{datetime.now():%Y%m%d-%H%M%S}-{tag}.png"
    try:
        page.screenshot(path=str(path), full_page=False)
        return str(path)
    except Exception as e:  # noqa: BLE001
        log.warning("Screenshot failed: %s", e)
        return ""
