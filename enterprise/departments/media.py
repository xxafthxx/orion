"""ORION Media, SCOUT: which videos beat their own channel by a wide margin, and what subject did it?

Outlier theory (from the Jake Bryant interview in the owner's notes): a video that does several times its channel's
usual views shows a subject or a framing people wanted, independent of the channel's size. The scout measures; the
STRATEGIST (a model or the owner) reads the outliers and proposes an original concept. Nothing is copied.

Limits, stated: the public feed carries only a channel's latest 15 uploads and no subscriber count, so "small
channel" cannot be judged without a YouTube Data API key, and the seed list in config.yaml decides what is seen.
"""
from __future__ import annotations

import json
import math
import statistics

from .. import db, guard, registry
from ..connectors import sources
from ..settings import cfg, data_dir


def known_channels() -> dict[str, list[tuple[str, str, str]]]:
    """niche -> [(label, channel id, source)]: the seeds in config.yaml plus channels the scout found itself."""
    out = {n: [(h, cid, "seed") for h, cid in chans.items()] for n, chans in cfg("media.channels", {}).items()}
    seen = {cid for lst in out.values() for _, cid, _ in lst}
    for c in db.rows("SELECT * FROM channels WHERE source='discovered' ORDER BY first_seen"):
        if c["channel_id"] not in seen and c["niche"] in out:
            out[c["niche"]].append((c["title"] or c["channel_id"], c["channel_id"], "discovered"))
    return out


def discover() -> dict:
    """Meet channels the scout does not know yet (needs the YouTube key).

    For each niche, search recent long videos for a few phrases, most viewed first, and keep the channels behind them
    that are small enough to be outsiders and old enough to have a usual audience. Costs 100 quota units a search.
    """
    d = cfg("media.discover")
    known = {cid for lst in known_channels().values() for _, cid, _ in lst}
    out = {}
    for niche, queries in d["queries"].items():
        have = db.one("SELECT COUNT(*) n FROM channels WHERE source='discovered' AND niche=?", niche)["n"]
        room = int(d.get("max_per_niche", 75)) - have
        if room <= 0:                     # the list is long enough: reading it twice a day has a cost too
            out[niche] = {"searched": 0, "candidates": 0, "kept": 0, "smallest": [], "full": True}
            continue
        found: dict[str, dict] = {}
        for q in queries:
            for v in sources.youtube_search_videos(q):
                if v["channel_id"] not in known:
                    found.setdefault(v["channel_id"], v)
        info = sources.youtube_channels(list(found)) if found else []
        keep = [c for c in info if c["subs"] is not None and d["min_subs"] <= c["subs"] <= d["max_subs"]
                and c["video_count"] >= d["min_videos"]]
        keep = sorted(keep, key=lambda c: c["subs"])[:min(room, int(d["max_new_per_niche"]))]
        with db.conn() as c:
            for ch in keep:
                c.execute("INSERT OR IGNORE INTO channels (channel_id, title, niche, subs, video_count, country, source, "
                          "first_seen, checked_at) VALUES (?,?,?,?,?,?,?,?,?)",
                          (ch["channel_id"], ch["title"], niche, ch["subs"], ch["video_count"], ch["country"],
                           "discovered", db.now(), db.now()))
                known.add(ch["channel_id"])
        out[niche] = {"searched": len(queries), "candidates": len(found), "kept": len(keep),
                      "smallest": [(c["title"], c["subs"]) for c in keep[:5]]}
    return out


def scan() -> dict:
    """Read every known channel and compute each video's multiple of its channel's median.

    With a YouTube key: 30 uploads a channel, exact lengths (Shorts dropped by length) and subscriber counts.
    Without one: the public feed's latest 15, and no subscriber counts.
    """
    min_age, threshold = float(cfg("media.min_age_days", 3)), float(cfg("media.outlier_multiplier", 3))
    small = int(cfg("media.small_channel_subs", 250000))
    known = known_channels()
    api, info = sources.youtube_key(), {}
    if api:
        try:
            info = {c["channel_id"]: c for c in sources.youtube_channels([cid for lst in known.values() for _, cid, _ in lst])}
            with db.conn() as c:
                for niche, lst in known.items():
                    for label, cid, source in lst:
                        ch = info.get(cid)
                        if ch:
                            c.execute("INSERT INTO channels (channel_id, title, niche, subs, video_count, country, source, "
                                      "first_seen, checked_at) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(channel_id) DO UPDATE "
                                      "SET subs=excluded.subs, video_count=excluded.video_count, title=excluded.title, "
                                      "checked_at=excluded.checked_at",
                                      (cid, ch["title"], niche, ch["subs"], ch["video_count"], ch["country"], source,
                                       db.now(), db.now()))
        except guard.Stopped:
            raise
        except Exception:  # noqa: BLE001  quota used up or the API unreachable: the public feeds still work
            api, info = False, {}
    niches: dict = {}
    for niche, channels in known.items():
        rows, seen, failed = [], 0, []
        for label, cid, source in channels:
            try:
                if api:
                    raw, name = sources.youtube_latest(cid, int(cfg("media.uploads_per_channel", 30))), \
                        (info.get(cid) or {}).get("title") or label
                else:
                    feed = sources.youtube_feed(cid)
                    raw, name = feed["videos"], feed["channel"]
            except guard.Stopped:
                raise
            except Exception as e:  # noqa: BLE001
                failed.append(f"{label}: {str(e)[:60]}")
                continue
            vids = [v for v in raw if not v["short"] and v["age_days"] >= min_age and v["views"] > 0]
            if len(vids) < 5:
                continue
            seen += 1
            subs = (info.get(cid) or {}).get("subs")
            for v in vids:
                median = statistics.median(o["views"] for o in vids if o["id"] != v["id"])
                # Age adjustment (an assumption, shown beside the raw figure): a long video is taken to collect
                # its views as 1 - exp(-age/14 days), so a 5-day-old video is credited with what it is on course for.
                share = 1 - math.exp(-v["age_days"] / 14)
                rows.append({"niche": niche, "channel": name, "handle": label, "title": v["title"], "url": v["url"],
                             "views": v["views"], "age_days": v["age_days"], "channel_median": int(median),
                             "multiple": round(v["views"] / median, 2),
                             "multiple_age_adjusted": round(v["views"] / share / median, 2),
                             "subs": subs, "small_channel": subs is not None and subs <= small, "found": source})
        rows.sort(key=lambda r: -r["multiple"])
        medians = sorted({r["handle"]: r["channel_median"] for r in rows}.items(), key=lambda kv: kv[1])
        niches[niche] = {"method": "YouTube Data API" if api else "public RSS feeds", "channels_read": seen,
                         "videos": len(rows), "failed": failed,
                         "outliers": [r for r in rows if r["multiple"] >= threshold],
                         "top": rows[:12], "channel_medians": dict(medians), "all": rows}
    out = data_dir() / "media"
    out.mkdir(exist_ok=True)
    (out / f"scan-{db.now()[:10]}.json").write_text(json.dumps(niches, ensure_ascii=False, indent=1), encoding="utf-8")
    return niches


def register(niches: dict, actor: str = "media.scout") -> list[dict]:
    """One opportunity per niche, with the measurement attached and a first demand score derived from it."""
    made = []
    for niche, n in niches.items():
        if not n["videos"]:
            continue
        opp = registry.create(f"Faceless documentary channel: {niche.replace('_', ' ')}", "media",
                              f"Original, researched long-form videos in {niche.replace('_', ' ')} can reach an audience "
                              "without an existing following, because single videos there regularly beat their "
                              "channel's usual views several times over.", actor, slug=f"media-{niche}")
        share = len(n["outliers"]) / n["videos"]
        top = "; ".join(f"{r['multiple']}x {r['channel']}: {r['title'][:70]}" for r in n["top"][:5])
        eid = registry.add_evidence(
            opp["id"], "measurement", "A", "YouTube, " + n.get("method", "public RSS feeds"),
            f"{n['channels_read']} channels, {n['videos']} long videos older than {cfg('media.min_age_days')} days: "
            f"{len(n['outliers'])} ({share:.0%}) did at least {cfg('media.outlier_multiplier')}x their channel's "
            f"median. Strongest: {top}", actor, "https://www.youtube.com/feeds/videos.xml",
            {"outliers": n["outliers"][:25], "channel_medians": n["channel_medians"]})
        # Demand from data alone: how often outliers happen and how large the watched channels' usual audience is.
        typical = statistics.median(n["channel_medians"].values())
        demand = min(5.0, 1.5 + 12 * share + (1.0 if typical >= 200_000 else 0.5 if typical >= 50_000 else 0))
        made.append({"slug": opp["slug"], "evidence": eid, "outliers": len(n["outliers"]), "videos": n["videos"]})
        if registry.get(opp["id"])["stage"] != "discovery":
            continue                      # once a researcher has scored it, a new scan adds evidence, not a score
        registry.set_scores(opp["id"], {"demand": {
            "score": round(demand, 1), "evidence": [eid],
            "why": f"{share:.0%} of recent long videos are outliers; the watched channels' typical video does "
                   f"{int(typical):,} views. Measures the audience for the subject, not for a new channel."}}, actor)
    return made
