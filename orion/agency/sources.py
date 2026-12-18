"""Find businesses of a type in a place from OpenStreetMap: free, open data, no key and no credits.

Nominatim turns the place into a bounding box and Overpass lists the businesses in it with the contact details
mappers recorded (website, phone, email, address). Coverage is uneven, so the caller tops the list up from web search.
"""
from __future__ import annotations

import json
import re
import time

import httpx

from .. import config, control
from . import LEADS

UA = {"User-Agent": "local-business-research/1.0"}
OVERPASS = ("https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter")

# What a person says -> OpenStreetMap tags. A word that is not here is searched by name instead.
TAGS: dict[str, list[tuple[str, str]]] = {
    "dentist": [("amenity", "dentist"), ("healthcare", "dentist")],
    "doctor": [("amenity", "doctors"), ("amenity", "clinic")],
    "clinic": [("amenity", "clinic"), ("healthcare", "clinic")],
    "physiotherapist": [("healthcare", "physiotherapist")],
    "chiropractor": [("healthcare", "chiropractor")],
    "optician": [("shop", "optician"), ("healthcare", "optometrist")],
    "vet": [("amenity", "veterinary")],
    "lawyer": [("office", "lawyer")],
    "solicitor": [("office", "lawyer")],
    "accountant": [("office", "accountant"), ("office", "tax_advisor")],
    "estate agent": [("office", "estate_agent")],
    "architect": [("office", "architect")],
    "plumber": [("craft", "plumber")],
    "electrician": [("craft", "electrician")],
    "roofer": [("craft", "roofer")],
    "builder": [("craft", "builder"), ("office", "construction_company")],
    "construction company": [("office", "construction_company"), ("craft", "builder")],
    "carpenter": [("craft", "carpenter"), ("craft", "joiner")],
    "painter": [("craft", "painter")],
    "gardener": [("craft", "gardener")],
    "landscaper": [("craft", "gardener")],
    "locksmith": [("craft", "locksmith"), ("shop", "locksmith")],
    "hvac": [("craft", "hvac")],
    "garage": [("shop", "car_repair")],
    "car repair": [("shop", "car_repair")],
    "mechanic": [("shop", "car_repair")],
    "hairdresser": [("shop", "hairdresser")],
    "barber": [("shop", "hairdresser")],
    "beauty salon": [("shop", "beauty")],
    "spa": [("leisure", "spa"), ("shop", "massage")],
    "gym": [("leisure", "fitness_centre")],
    "restaurant": [("amenity", "restaurant")],
    "cafe": [("amenity", "cafe")],
    "hotel": [("tourism", "hotel")],
    "guest house": [("tourism", "guest_house")],
    "boutique hotel": [("tourism", "hotel"), ("tourism", "guest_house")],
    "florist": [("shop", "florist")],
    "bakery": [("shop", "bakery")],
    "funeral director": [("shop", "funeral_directors")],
    "driving school": [("amenity", "driving_school")],
    "nursery": [("amenity", "kindergarten")],
    "photographer": [("craft", "photographer")],
    "removals": [("office", "moving_company")],
    "cleaner": [("craft", "cleaning")],
}


def tags_for(niche: str) -> list[tuple[str, str]]:
    n = re.sub(r"s\b", "", niche.lower().strip())          # "dentists" -> "dentist"
    for key in sorted(TAGS, key=len, reverse=True):
        if key in n or n in key:
            return TAGS[key]
    return []


def _get(url: str, **kw) -> httpx.Response:
    control.check()
    return httpx.request(kw.pop("method", "GET"), url, headers=UA, timeout=kw.pop("timeout", 30), **kw)


def businesses(niche: str, location: str, limit: int = 60) -> list[dict]:
    """Businesses of this type in this place, those with a website first. Empty when the place is not found."""
    place = _get("https://nominatim.openstreetmap.org/search",
                 params={"q": location, "format": "json", "limit": 1}).json()
    if not place:
        return []
    s, n, w, e = place[0]["boundingbox"]
    box = f"({s},{w},{n},{e})"
    tags = tags_for(niche)
    if tags:
        parts = "".join(f'nwr["{k}"="{v}"]["name"]{box};' for k, v in tags)
    else:                                                  # unknown type: businesses with the word in their name
        word = re.sub(r'[^\w ]', "", niche)[:40]
        parts = f'nwr["name"~"{word}",i]["website"]{box};nwr["name"~"{word}",i]["contact:website"]{box};'
    query = f"[out:json][timeout:80];({parts});out tags center {int(limit) * 3};"
    # The public servers are shared and slow (45 s is normal), so one answer is kept for a week.
    cache = LEADS / "_osm" / (re.sub(r"[^\w]+", "-", f"{niche}-{location}".lower()).strip("-")[:80] + ".json")
    data = None
    if cache.exists() and time.time() - cache.stat().st_mtime < 7 * 86400:
        try:
            data = json.loads(cache.read_text(encoding="utf-8"))
        except ValueError:
            data = None
    for host in ([] if data else config.get("leads.overpass", list(OVERPASS))):
        try:
            r = _get(host, method="POST", data={"data": query}, timeout=100)
            if r.status_code == 200:
                data = r.json()
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(data), encoding="utf-8")
                break
        except (httpx.HTTPError, ValueError):
            continue
    if data is None:
        raise RuntimeError("OpenStreetMap did not answer in time (its public servers are busy).")
    out, seen = [], set()
    for el in data.get("elements", []):
        t = el.get("tags", {})
        name = (t.get("name") or "").strip()
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        site = (t.get("website") or t.get("contact:website") or t.get("url") or "").strip()
        if site and not site.startswith("http"):
            site = "http://" + site
        addr = ", ".join(x for x in (" ".join(x for x in (t.get("addr:housenumber"), t.get("addr:street")) if x),
                                     t.get("addr:city"), t.get("addr:postcode")) if x)
        out.append({"name": name, "url": site, "phone": t.get("phone") or t.get("contact:phone") or "",
                    "email": (t.get("email") or t.get("contact:email") or "").lower(), "address": addr,
                    "hours": t.get("opening_hours", "")})
    out.sort(key=lambda b: (not b["url"], not b["email"]))
    return out[:limit]
