"""Web tools: Brave Search, opening sites in your Chrome, music, reading a page."""
from __future__ import annotations

from .. import control

import re
import threading
import time
from pathlib import Path
from urllib.parse import quote_plus

import httpx

from .. import config
from ..hub import hub
from . import Ctx, tool, windows

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/130.0 Safari/537.36"}
_brave_lock = threading.Lock()
_brave_last = [0.0]


def brave(endpoint: str, **params) -> dict:
    """Call the Brave Search API (free plan: 1 request per second)."""
    key = config.secret("BRAVE_API_KEY")
    if not key:
        raise RuntimeError("BRAVE_API_KEY is missing from .env")
    with _brave_lock:
        wait = 1.15 - (time.time() - _brave_last[0])
        if wait > 0:
            control.sleep(wait)
        try:
            r = httpx.get(f"https://api.search.brave.com/res/v1/{endpoint}", params=params, timeout=20,
                          headers={"X-Subscription-Token": key, "Accept": "application/json"})
        finally:
            _brave_last[0] = time.time()
    if r.status_code == 429:
        raise RuntimeError("Brave Search rate limit or monthly quota reached.")
    if r.status_code in (401, 403):
        raise RuntimeError("Brave Search rejected the API key.")
    r.raise_for_status()
    return r.json()


def web_results(query: str, count: int = 10, country: str | None = None) -> list[dict]:
    p = {"q": query, "count": min(count, 20)}
    if country:
        p["country"] = country
    data = brave("web/search", **p)
    return [{"title": re.sub(r"<[^>]+>", "", x.get("title", "")), "url": x.get("url", ""),
             "snippet": re.sub(r"<[^>]+>", "", x.get("description", ""))[:220]}
            for x in (data.get("web", {}) or {}).get("results", [])]


def shortcuts() -> dict[str, str]:
    s = {k.lower(): v for k, v in (config.get("shortcuts", {}) or {}).items()}
    from .marketing import dashboard_url, page_urls
    s["marketing dashboard"] = dashboard_url()
    for slug, url in page_urls().items():
        s[f"{slug} facebook page"] = url
        s.setdefault("my facebook page", url)
    return s


@tool("web_search", "Search the web (Brave Search) and return the top results with titles, links and snippets. "
      "Use for facts, news, prices, research, anything you do not know.",
      {"query": {"type": "string"}}, ["query"], label="web search")
def web_search(ctx: Ctx, query: str) -> list[dict] | str:
    ctx.progress(f"Searching: {query}")
    try:
        res = web_results(query, 8)
    except Exception as e:  # noqa: BLE001
        return f"Search failed: {e}"
    hub.emit("results", title=f"Search: {query}", items=res[:8])
    return res[:6]


@tool("open_url", "Open a website in the user's own Chrome (their logins), in a new window placed beside ORION. "
      "Accepts a full URL or one of the known shortcut names from the system prompt (e.g. 'facebook', "
      "'my facebook page', 'marketing dashboard', 'site admin', 'reels').",
      {"target": {"type": "string", "description": "URL or shortcut name"}}, ["target"], label="open in chrome")
def open_url(ctx: Ctx, target: str) -> str:
    t = target.strip()
    sc = shortcuts()
    url = sc.get(t.lower())
    if not url:
        if re.match(r"^https?://", t):
            url = t
        elif re.match(r"^[\w.-]+\.[a-z]{2,}(/.*)?$", t, re.I):
            url = "https://" + t
        else:
            near = [k for k in sc if t.lower() in k or k in t.lower()]
            url = sc[near[0]] if near else "https://search.brave.com/search?q=" + quote_plus(t)
    if "127.0.0.1:8765" in url:
        from .marketing import ensure_running
        ctx.progress("Starting the marketing agent")
        ensure_running()
    ctx.progress(f"Opening {url}")
    windows.open_in_chrome(url)
    return f"Opened {url} in Chrome."


@tool("play_music", "Play music: a song, artist, genre or mood. Plays a local file from the Music folder when one "
      "matches, otherwise the best match on YouTube in Chrome.",
      {"query": {"type": "string", "description": "What to play, e.g. 'Hans Zimmer Time' or 'lofi focus mix'"}},
      ["query"], label="play music")
def play_music(ctx: Ctx, query: str) -> str:
    q = query.strip()
    words = [w for w in re.split(r"\W+", q.lower()) if len(w) > 2]
    music = Path.home() / "Music"
    if music.exists() and words:
        for f in music.rglob("*"):
            if f.suffix.lower() in (".mp3", ".flac", ".m4a", ".wav", ".ogg") and all(w in f.stem.lower() for w in words):
                import os
                ctx.progress(f"Playing local file {f.name}")
                os.startfile(str(f))
                return f"Playing {f.stem} from your Music folder."
    ctx.progress(f"Finding '{q}' on YouTube")
    url, title = None, None
    try:
        data = brave("videos/search", q=q + " youtube", count=10)
        for v in data.get("results", []):
            if re.search(r"youtube\.com/watch\?v=", v.get("url", "")):
                url, title = v["url"], re.sub(r"<[^>]+>", "", v.get("title", ""))
                break
    except Exception as e:  # noqa: BLE001
        ctx.progress(f"Video search unavailable ({e}); opening YouTube search")
    if not url:
        windows.open_in_chrome("https://www.youtube.com/results?search_query=" + quote_plus(q))
        return f"I opened YouTube results for '{q}'; pick one to start it."
    ctx.progress(f"Playing: {title}")
    windows.open_in_chrome(url)
    return f"Now playing '{title}' on YouTube."


def fetch_text(url: str, limit: int = 6000) -> str:
    r = httpx.get(url, headers=UA, timeout=20, follow_redirects=True)
    html = r.text
    html = re.sub(r"(?is)<(script|style|noscript|svg|head)[^>]*>.*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    text = re.sub(r"&nbsp;|&#160;", " ", text)
    return re.sub(r"\s+", " ", text).strip()[:limit]


@tool("read_page", "Fetch a web page and return its readable text (to summarise an article or check a site).",
      {"url": {"type": "string"}}, ["url"], label="read page")
def read_page(ctx: Ctx, url: str) -> str:
    ctx.progress(f"Reading {url}")
    try:
        return fetch_text(url)
    except Exception as e:  # noqa: BLE001
        return f"Could not read the page: {e}"
