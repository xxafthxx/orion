"""Read-only public YouTube research for Music Studio."""
from datetime import datetime, timedelta, timezone
from statistics import median

import httpx

from . import config


def opportunity(query, region="US"):
    query, region = query.strip(), region.strip().upper()
    if not 1 <= len(query) <= 150 or len(region) != 2 or not region.isascii() or not region.isalpha():
        raise ValueError("Provide a search phrase and a two-letter region code.")
    key = config.secret("ORION_YOUTUBE_DATA_API_KEY")
    if not key:
        raise ValueError("The Orion environment needs ORION_YOUTUBE_DATA_API_KEY for public YouTube research.")

    def get(conn, path, **params):
        try:
            answer = conn.get(path, params=params)
            answer.raise_for_status()
            return answer.json().get("items", [])
        except httpx.HTTPError as exc:
            code = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None
            raise RuntimeError(f"YouTube returned HTTP {code}." if code else "YouTube was unreachable.") from None

    now = datetime.now(timezone.utc)
    with httpx.Client(base_url="https://youtube.googleapis.com/youtube/v3/", timeout=15,
                      headers={"X-Goog-Api-Key": key}) as conn:
        results = get(conn, "search", part="snippet", type="video", q=query, regionCode=region, maxResults=25,
                      videoCategoryId=10, publishedAfter=(now - timedelta(days=180)).isoformat())
        ids = [row["id"]["videoId"] for row in results if "videoId" in row.get("id", {})]
        if not ids:
            return {"query": query, "region": region, "as_of": now.isoformat(), "videos": []}
        videos = get(conn, "videos", part="snippet,statistics,contentDetails", id=",".join(ids))
        channel_ids = sorted({row["snippet"]["channelId"] for row in videos})
        channels = get(conn, "channels", part="statistics", id=",".join(channel_ids)) if channel_ids else []
    size = {row["id"]: int(row["statistics"]["subscriberCount"]) for row in channels
            if row["statistics"].get("subscriberCount") is not None
            and not row["statistics"].get("hiddenSubscriberCount")}
    rows = []
    for video in videos:
        snippet, stats = video["snippet"], video["statistics"]
        if "viewCount" not in stats:
            continue
        published = datetime.fromisoformat(snippet["publishedAt"].replace("Z", "+00:00"))
        age = max(1, (now - published).total_seconds() / 86400)
        views = int(stats["viewCount"])
        rows.append({"title": snippet["title"], "channel": snippet["channelTitle"],
                     "url": "https://www.youtube.com/watch?v=" + video["id"],
                     "published": snippet["publishedAt"], "duration": video["contentDetails"]["duration"],
                     "views": views, "views_per_day_estimate": round(views / age, 1),
                     "likes": int(stats["likeCount"]) if "likeCount" in stats else None,
                     "comments": int(stats["commentCount"]) if "commentCount" in stats else None,
                     "subscribers_rounded": size.get(snippet["channelId"]),
                     "thumbnail": snippet.get("thumbnails", {}).get("medium", {}).get("url")})
    baseline = median(row["views_per_day_estimate"] for row in rows) if rows else 0
    for row in rows:
        row["speed_relative_to_search_median"] = round(row["views_per_day_estimate"] / baseline, 2) if baseline else None
    rows.sort(key=lambda row: row["views_per_day_estimate"], reverse=True)
    return {"query": query, "region": region, "as_of": now.isoformat(), "videos": rows,
            "basis": "Public Music category matches over 180 days. View speed is an estimate based on age. "
                     "Relative speed compares this search sample only."}
