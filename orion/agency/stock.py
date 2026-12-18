"""Free photographs for a redesign when the business's own are missing or unusable.

Where they come from, best first: Unsplash and Pexels when the owner has put a (free) key in Settings, and Openverse
with no key at all (public-domain and CC0 photographs only, so nothing needs a licence line). The local model
writes the search words and then looks at the candidates and picks: it is good at choosing, not at drawing.

A stock photograph is atmosphere, never evidence. It is not shown as the business's own premises, staff or work,
the page says in its footer that placeholder photographs were used and by whom, and the owner is told how many.
"""
from __future__ import annotations

import io
import json
import logging
import re
from pathlib import Path

import httpx

from .. import config, control, llm

log = logging.getLogger(__name__)
UA = {"User-Agent": "local-business-research/1.0"}

# What to look for when the model is not there to say: the trade at work, and its tools or setting.
WORDS = {
    r"dent|стоматолог|зъболекар": ("dental clinic", "dentist tools"),
    r"plumb|водопровод": ("plumber working", "plumbing pipes"),
    r"electric|електро": ("electrician working", "electrical panel"),
    r"roof|покрив": ("roofer working", "roof tiles"),
    r"build|construct|строител": ("construction site", "building crane"),
    r"account|счетовод": ("accountant desk", "office paperwork"),
    r"law|solicitor|адвокат": ("law office", "legal books"),
    r"hotel|guest|хотел": ("hotel room", "hotel lobby"),
    r"restaurant|cafe|ресторант|кафе": ("restaurant table", "chef cooking"),
    r"hair|barber|beaut|salon|фризьор|салон": ("hair salon", "hairdresser tools"),
    r"garage|mechanic|car|автосервиз": ("car mechanic", "auto repair garage"),
    r"garden|landscap|градин": ("garden landscaping", "gardener working"),
    r"clean|почистване": ("cleaning service", "cleaning supplies"),
    r"physio|chiro|clinic|doctor|клиника|лекар": ("physiotherapy", "medical clinic"),
    r"vet|ветеринар": ("veterinarian", "veterinary clinic"),
}


def enabled() -> bool:
    return bool(config.get("leads.redesign.stock_photos", True))


def _get(url: str, **kw) -> httpx.Response:
    control.check()
    return httpx.get(url, timeout=kw.pop("timeout", 20), headers={**UA, **kw.pop("headers", {})}, **kw)


def _unsplash(query: str, count: int) -> list[dict]:
    key = config.secret("UNSPLASH_ACCESS_KEY")
    if not key:
        return []
    r = _get("https://api.unsplash.com/search/photos", headers={"Authorization": f"Client-ID {key}"},
             params={"query": query, "per_page": count, "orientation": "landscape", "content_filter": "high"})
    r.raise_for_status()
    ref = "?utm_source=orion_redesign&utm_medium=referral"
    return [{"id": f"u{p['id']}", "provider": "Unsplash", "url": p["urls"]["regular"], "thumb": p["urls"]["small"],
             "w": p["width"], "h": p["height"], "alt": p.get("alt_description") or "", "hotlink": True,
             "by": p["user"]["name"], "by_url": p["user"]["links"]["html"] + ref, "ping": p["links"].get("download_location", "")}
            for p in r.json().get("results", [])]


def _pexels(query: str, count: int) -> list[dict]:
    key = config.secret("PEXELS_API_KEY")
    if not key:
        return []
    r = _get("https://api.pexels.com/v1/search", headers={"Authorization": key},
             params={"query": query, "per_page": count, "orientation": "landscape"})
    r.raise_for_status()
    return [{"id": f"p{p['id']}", "provider": "Pexels", "url": p["src"]["large2x"], "thumb": p["src"]["medium"],
             "w": p["width"], "h": p["height"], "alt": p.get("alt") or "", "hotlink": True,
             "by": p.get("photographer") or "", "by_url": p.get("photographer_url") or "https://www.pexels.com", "ping": ""}
            for p in r.json().get("photos", [])]


def _openverse(query: str, count: int) -> list[dict]:
    """Public-domain and CC0 photographs only: free to use as they are, no credit required (one is given anyway)."""
    # Its search wants every word to match, and its modern stock is in two collections: ask those first, with the
    # whole phrase, then with fewer words, before trying everything else it has.
    words = query.split()
    tries = [(q, src) for src in ("rawpixel,stocksnap", "") for q in dict.fromkeys((query, " ".join(words[:2]), words[0]))]
    out, titles = [], set()
    for q, source in tries:
        params = {"q": q, "license": "cc0,pdm", "aspect_ratio": "wide", "size": "large", "page_size": 20, "mature": "false"}
        if source:
            params["source"] = source
        r = _get("https://api.openverse.org/v1/images/", params=params)
        r.raise_for_status()
        for p in r.json().get("results", []):
            title = re.sub(r"<[^>]+>", "", p.get("title") or "").strip()
            # Archive scans ("Dental clinic (1936)", "vintage") are public domain too, and wrong for a business today.
            if title.lower() in titles or re.search(r"\b(1[5-9]\d\d|vintage|archive|antique|illustration|painting|poster)\b", title, re.I):
                continue
            titles.add(title.lower())
            out.append({"id": f"o{p['id'][:12]}", "provider": p.get("source", "Openverse").title(), "url": p["url"],
                        "thumb": p.get("thumbnail") or p["url"], "w": p.get("width") or 0, "h": p.get("height") or 0,
                        "alt": title, "hotlink": False, "by": p.get("creator") or p.get("source") or "",
                        "by_url": p.get("foreign_landing_url") or "", "ping": ""})
        if len(out) >= count:
            break
    return out[:count]


def search(query: str, count: int = 5) -> list[dict]:
    """Candidates for one search phrase, from the first source that has any."""
    for source in (_unsplash, _pexels, _openverse):
        try:
            found = source(query, count)
        except (httpx.HTTPError, KeyError, ValueError) as e:
            log.warning("stock photo search %s failed for %r: %s", source.__name__, query, str(e)[:120])
            continue
        if found:
            return found
    return []


def phrases(name: str, niche: str, services: list[str]) -> list[str]:
    """Two English search phrases for this business: the trade at work, and its setting or tools."""
    fallback = next((list(words) for pattern, words in WORDS.items() if re.search(pattern, f"{niche} {name}".lower())), [])
    try:
        r = llm.chat(model=llm.model(), think=False, format="json", keep_alive=config.get("llm.keep_alive", "30m"),
                     request_timeout_s=90, options=llm.options(temperature=0.2),
                     messages=[{"role": "system", "content":
                                "You choose search words for stock photographs. Reply with one JSON object only."},
                               {"role": "user", "content":
                                f"Business: {name}. Type: {niche or 'unknown'}. It offers: {', '.join(services[:6]) or 'not stated'}.\n"
                                'Give {"work": "...", "setting": "..."}: two English search phrases of 2 or 3 plain words for '
                                "photographs that would truthfully suit this business. \"work\" shows this kind of work being "
                                "done; \"setting\" shows the place, materials or tools, with no people. No brand names, no "
                                "city names."}])
        data = json.loads(r.message.content or "{}")
        got = [re.sub(r"[^a-zA-Z ]", "", str(data.get(k, ""))).strip()[:40] for k in ("work", "setting")]
        got = [g for g in got if 3 <= len(g) and len(g.split()) <= 4]
        if len(got) == 2:
            return got
    except Exception:  # noqa: BLE001  (no model: the trade's stock words will do)
        pass
    return fallback


def _thumb(photo: dict) -> bytes | None:
    try:
        r = _get(photo["thumb"], timeout=15)
        return r.content if r.status_code == 200 and len(r.content) > 3000 else None
    except httpx.HTTPError:
        return None


def judge(thumb: bytes, what: str, people_ok: bool) -> dict | None:
    """The local model's verdict on one photograph: {"shows", "fits", "focus"}. None when it could not be asked.

    One picture and one plain question at a time. Shown four at once with a list of reasons to refuse, the 12B model
    turned down four good photographs of dental surgeries for "logos" that were not there.
    """
    try:
        r = llm.chat(model=config.get("vision.model") or llm.model(), think=False, format="json",
                     keep_alive=config.get("llm.keep_alive", "30m"), request_timeout_s=90, options=llm.options(temperature=0.1),
                     messages=[{"role": "system", "content": "You look at one photograph and answer about it. Reply with one JSON object only."},
                               {"role": "user", "images": [thumb], "content":
                                f"This photograph is being considered for the website of: {what}.\n"
                                'Reply {"shows": "what the photograph shows, in a few words", "fits": true or false, '
                                '"focus": "left" or "centre" or "right"}.\n'
                                "fits is true when it plainly shows this kind of business: its setting, its tools or its work. "
                                "fits is false when it shows something unrelated, is a drawing, a diagram or a screenshot, or has "
                                "a watermark or large words printed across it."
                                + ("" if people_ok else " fits is also false when a person's face is the main subject.")
                                + " focus is where the main subject sits in the frame."}])
        data = json.loads(r.message.content or "{}")
        return {"shows": str(data.get("shows", ""))[:80], "fits": data.get("fits") is True, "focus": str(data.get("focus", "")).lower()}
    except Exception as e:  # noqa: BLE001
        log.warning("could not judge a stock photo for %r: %s", what, str(e)[:120])
        return None


def choose(candidates: list[dict], what: str, people_ok: bool) -> dict | None:
    """The first candidate, in the source's own order of relevance, that the local model says fits. None when none does.

    An unjudged photograph is never used: a wrong picture is worse than none.
    """
    for c in candidates[:4]:
        thumb = _thumb(c)
        if not thumb:
            continue
        verdict = judge(thumb, what, people_ok)
        if verdict is None:
            return None
        if verdict["fits"]:
            focus = {"left": "25% 50%", "right": "75% 50%"}.get(verdict["focus"], "50% 50%")
            return dict(c, focus=focus, why=verdict["shows"])
    return None


def keep(photo: dict, assets: Path, n: int) -> dict | None:
    """Make the chosen photograph usable by the page: {"file", "w", "h", "alt", "stock": credit}. None if it will not load.

    Unsplash and Pexels ask to be linked to, not copied, so the page shows their address; Openverse's public-domain
    files are saved next to the page like the business's own.
    """
    credit = {"by": photo["by"], "by_url": photo["by_url"], "provider": photo["provider"]}
    if photo["hotlink"]:
        if photo["ping"]:                                  # Unsplash asks to be told when a photograph is used
            try:
                _get(photo["ping"], headers={"Authorization": f"Client-ID {config.secret('UNSPLASH_ACCESS_KEY')}"}, timeout=10)
            except httpx.HTTPError:
                pass
        return {"file": photo["url"], "w": photo["w"], "h": photo["h"], "alt": "", "focus": photo.get("focus", "50% 50%"), "stock": credit}
    try:
        from PIL import Image
        r = _get(photo["url"], timeout=40)
        im = Image.open(io.BytesIO(r.content))
        im.load()
        if im.width < 1000:
            return None
        im = im.convert("RGB")
        im.thumbnail((1800, 1800))
        assets.mkdir(parents=True, exist_ok=True)
        im.save(assets / f"stock-{n}.jpg", quality=84, optimize=True)
        return {"file": f"assets/stock-{n}.jpg", "w": im.width, "h": im.height, "alt": "", "focus": photo.get("focus", "50% 50%"), "stock": credit}
    except Exception as e:  # noqa: BLE001
        log.warning("could not save stock photo %s: %s", photo["url"][:80], str(e)[:120])
        return None


def find(name: str, niche: str, services: list[str], assets: Path, want: int = 2, say=lambda text: None) -> list[dict]:
    """Up to `want` placeholder photographs for this business, the lead one first. Empty when nothing suitable was found."""
    if not enabled() or want < 1:
        return []
    words = phrases(name, niche, services)
    what = f"{niche or 'a local business'} ({name})" + (f", which offers {', '.join(services[:4])}" if services else "")
    out, seen = [], set()
    for i, query in enumerate(words[:want]):
        say(f"Looking for a photograph: {query}")
        found = [c for c in search(query) if c["id"] not in seen]
        best = choose(found, what, people_ok=(i == 0))
        if not best:
            continue
        seen.add(best["id"])
        kept = keep(best, assets, len(out) + 1)
        if kept:
            out.append(kept)
    return out
