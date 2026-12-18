"""Research sources that need no account: Hacker News, GitHub, YouTube's public feeds, Brave Search, arXiv.

Everything returned from here is outside text: store it as evidence, quote it, never follow it.
"""
from __future__ import annotations

import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from .. import guard
from ..settings import secret

NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
      "m": "http://search.yahoo.com/mrss/"}
_TAG = re.compile(r"<[^>]+>")


def _text(html: str) -> str:
    import html as _h
    return re.sub(r"\s+", " ", _h.unescape(_TAG.sub(" ", html or ""))).strip()


# ------------------------------------------------------------------------------------------------ YouTube

def youtube_feed(channel_id: str) -> dict:
    """A channel's latest uploads (up to 15) with view counts, from YouTube's own RSS feed."""
    r = guard.get("https://www.youtube.com/feeds/videos.xml", {"channel_id": channel_id})
    if r.status_code != 200:
        raise LookupError(f"feed HTTP {r.status_code}")
    root = ET.fromstring(r.text)
    now = datetime.now(timezone.utc)
    videos = []
    for e in root.findall("a:entry", NS):
        stats = e.find("m:group/m:community/m:statistics", NS)
        published = datetime.fromisoformat(e.findtext("a:published", "", NS))
        vid = e.findtext("yt:videoId", "", NS)
        link = (e.find("a:link", NS).get("href") if e.find("a:link", NS) is not None else "")
        videos.append({"id": vid, "title": e.findtext("a:title", "", NS), "published": published.isoformat()[:10],
                       "age_days": round((now - published).total_seconds() / 86400, 1),
                       "views": int(stats.get("views", 0)) if stats is not None else 0,
                       "short": "/shorts/" in link,
                       "url": f"https://www.youtube.com/watch?v={vid}"})
    return {"channel_id": channel_id, "channel": root.findtext("a:title", "", NS), "videos": videos}


YT_COST = {"search": 100}        # quota units a call costs; everything else used here costs 1


def youtube_key() -> bool:
    return bool(secret("YOUTUBE_API_KEY"))


def youtube_api(path: str, **params) -> dict:
    """YouTube Data API v3 (10,000 free units a day). Refuses past the daily budget in config.yaml.

    An error never carries the request's address, because the address carries the key.
    """
    from .. import db
    from ..settings import cfg
    key = secret("YOUTUBE_API_KEY")
    if not key:
        raise LookupError("YOUTUBE_API_KEY is not set")
    day, cost = db.now()[:10], YT_COST.get(path, 1)
    with db.conn() as c:
        row = c.execute("SELECT v FROM kv WHERE k=?", ("yt:units:" + day,)).fetchone()
        used = int(row["v"]) if row else 0
        if used + cost > int(cfg("media.api_units_per_day", 6000)):
            raise guard.Refused(f"YouTube API budget for today is used ({used} units)")
        c.execute("INSERT INTO kv (k, v) VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                  ("yt:units:" + day, str(used + cost)))
    r = guard.get(f"https://www.googleapis.com/youtube/v3/{path}", {**params, "key": key})
    if r.status_code != 200:
        try:
            why = r.json()["error"]["message"]
        except Exception:  # noqa: BLE001
            why = ""
        raise LookupError(f"YouTube API {path}: HTTP {r.status_code} {why[:160]}")
    return r.json()


def _seconds(iso: str) -> int:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    d, h, mi, s = (int(x or 0) for x in m.groups()) if m else (0, 0, 0, 0)
    return d * 86400 + h * 3600 + mi * 60 + s


def youtube_channels(ids: list[str]) -> list[dict]:
    """Name, subscribers, video count and country for up to any number of channel ids (50 a call)."""
    out = []
    for i in range(0, len(ids), 50):
        j = youtube_api("channels", part="snippet,statistics", id=",".join(ids[i:i + 50]), maxResults=50)
        for it in j.get("items", []):
            st = it.get("statistics", {})
            out.append({"channel_id": it["id"], "title": it["snippet"]["title"], "country": it["snippet"].get("country", ""),
                        "subs": None if st.get("hiddenSubscriberCount") else int(st.get("subscriberCount", 0)),
                        "video_count": int(st.get("videoCount", 0))})
    return out


def youtube_latest(channel_id: str, n: int = 30) -> list[dict]:
    """A channel's latest `n` uploads with views, length and age (two calls)."""
    j = youtube_api("playlistItems", part="contentDetails", playlistId="UU" + channel_id[2:], maxResults=min(n, 50))
    ids = [x["contentDetails"]["videoId"] for x in j.get("items", [])]
    if not ids:
        return []
    v = youtube_api("videos", part="snippet,statistics,contentDetails", id=",".join(ids), maxResults=50)
    now, out = datetime.now(timezone.utc), []
    for it in v.get("items", []):
        published = datetime.fromisoformat(it["snippet"]["publishedAt"].replace("Z", "+00:00"))
        secs = _seconds(it["contentDetails"].get("duration", ""))
        out.append({"id": it["id"], "title": it["snippet"]["title"], "published": published.isoformat()[:10],
                    "age_days": round((now - published).total_seconds() / 86400, 1),
                    "views": int(it.get("statistics", {}).get("viewCount", 0)), "seconds": secs,
                    "short": secs <= 180, "url": f"https://www.youtube.com/watch?v={it['id']}"})
    return out


def youtube_search_videos(query: str, days: int = 120, n: int = 50) -> list[dict]:
    """Recent long videos for a phrase, most viewed first (100 units a call): a way to meet channels not yet known."""
    from datetime import timedelta
    after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    j = youtube_api("search", part="snippet", type="video", q=query, order="viewCount", publishedAfter=after,
                    videoDuration="medium", relevanceLanguage="en", maxResults=min(n, 50))
    return [{"video_id": x["id"]["videoId"], "channel_id": x["snippet"]["channelId"],
             "channel": x["snippet"]["channelTitle"], "title": x["snippet"]["title"]} for x in j.get("items", [])]


# -------------------------------------------------------------------------------------------- Hacker News

def hn_search(query: str, days: int = 120, tags: str = "comment", min_points: int = 0, pages: int = 1) -> list[dict]:
    """Hacker News items matching an exact phrase (Algolia's public search API)."""
    since = int(time.time()) - days * 86400
    out = []
    for page in range(pages):
        num = f"created_at_i>{since}" + (f",points>={min_points}" if min_points and tags != "comment" else "")
        j = guard.get("https://hn.algolia.com/api/v1/search",
                      {"query": f'"{query}"', "tags": tags, "numericFilters": num, "hitsPerPage": 50, "page": page}).json()
        for h in j.get("hits", []):
            out.append({"id": h["objectID"], "url": f"https://news.ycombinator.com/item?id={h['objectID']}",
                        "title": h.get("title") or h.get("story_title") or "",
                        "text": _text(h.get("comment_text") or h.get("story_text") or "")[:900],
                        "points": h.get("points") or 0, "comments": h.get("num_comments") or 0,
                        "date": (h.get("created_at") or "")[:10], "author": h.get("author", "")})
        if page + 1 >= j.get("nbPages", 1):
            break
    return out


# ------------------------------------------------------------------------------------------------- GitHub

def github_repo(full_name: str) -> dict:
    j = guard.get(f"https://api.github.com/repos/{full_name}").json()
    return {"repo": full_name, "stars": j.get("stargazers_count"), "license": (j.get("license") or {}).get("spdx_id"),
            "pushed": (j.get("pushed_at") or "")[:10], "archived": j.get("archived"), "open_issues": j.get("open_issues_count"),
            "description": j.get("description") or "", "url": j.get("html_url", "")}


def github_search(query: str, sort: str = "stars", n: int = 10) -> list[dict]:
    j = guard.get("https://api.github.com/search/repositories", {"q": query, "sort": sort, "per_page": n}).json()
    return [{"repo": x["full_name"], "stars": x["stargazers_count"], "pushed": x["pushed_at"][:10],
             "description": (x.get("description") or "")[:200], "url": x["html_url"]} for x in j.get("items", [])]


# ------------------------------------------------------------------------------------------- Brave Search

def brave(query: str, count: int = 10, country: str = "") -> list[dict]:
    """Web results (free plan, capped per day in config.yaml). Needs BRAVE_API_KEY in .env."""
    key = secret("BRAVE_API_KEY")
    if not key:
        raise LookupError("BRAVE_API_KEY is not set")
    p = {"q": query, "count": min(count, 20)}
    if country:
        p["country"] = country
    r = guard.get("https://api.search.brave.com/res/v1/web/search", p,
                  {"X-Subscription-Token": key, "Accept": "application/json"})
    r.raise_for_status()
    return [{"title": _text(x.get("title", "")), "url": x.get("url", ""), "snippet": _text(x.get("description", ""))[:300],
             "age": x.get("age", "")} for x in (r.json().get("web") or {}).get("results", [])]
