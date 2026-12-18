"""From what the crawl read to the pages of the new site.

Every inner page is the business's own words and photos in a better layout: nothing here goes through the language
model, so nothing here can be invented or come out in the wrong language. Only the home page's headline and
summaries are written by the model (`design.write_copy`), and those are checked.
"""
from __future__ import annotations

import re

MORE = re.compile(r"\s*(виж повече|научи повече|прочети повече|read more|learn more|find out more|see more)\s*[.»>→]*\s*$", re.I)
NOT_HERO = re.compile(r"label|certificat|cert[-_.]|diploma|licen[sc]e|sertifikat|сертификат|map|qr|banner[-_]?text|chart|plan[-_.]|"
                      r"scheme|diagram|award|badge", re.I)
TRANSLIT = dict(zip("абвгдежзийклмнопрстуфхцчшщъьюя", ("a", "b", "v", "g", "d", "e", "zh", "z", "i", "y", "k", "l", "m", "n",
                                                        "o", "p", "r", "s", "t", "u", "f", "h", "ts", "ch", "sh", "sht", "a",
                                                        "", "yu", "ya")))
SLUG = {"about": "about", "contact": "contact", "services": "services", "gallery": "work", "prices": "prices",
        "team": "team", "faq": "faq"}


def tidy(text: str) -> str:
    """A heading or sentence as it should be set: no trailing 'read more', no SHOUTING."""
    text = MORE.sub("", re.sub(r"\s+", " ", text or "")).strip(" :-–|")
    letters = [c for c in text if c.isalpha()]
    if len(letters) > 3 and all(c.isupper() for c in letters):         # "ЗА НАС" -> "За нас"
        text = text.capitalize()
    return text


def _name(text: str) -> str:
    """A card's title as typed, but not shouted: "DR. HEATHER CALLABY" is a name, so every word keeps its capital."""
    text = MORE.sub("", re.sub(r"\s+", " ", text or "")).strip(" :-–|")
    letters = [c for c in text if c.isalpha()]
    return text.title() if len(letters) > 3 and all(c.isupper() for c in letters) else text


def unshout(text: str) -> str:
    """A paragraph typed in capitals, set in sentence case. Names lose their capitals; the reader gets their eyes back."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 20 or sum(c.isupper() for c in letters) / len(letters) < 0.8:
        return text
    return re.sub(r"(^|[.!?]\s+)(\w)", lambda m: m.group(1) + m.group(2).upper(), text.lower())


def slug(label: str) -> str:
    text = "".join(TRANSLIT.get(c, c) for c in label.lower())
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40]


def _is_text(p: str) -> bool:
    """A paragraph, not a row of leftover link labels."""
    return len(p) >= 80 or bool(re.search(r"[.!?,:;]", p))


def sections(flow: list[dict]) -> list[dict]:
    """Group a page's blocks under their headings. A small label right above a real heading is dropped."""
    out, cur = [], None

    def new(heading: str = "", level: int = 0) -> dict:
        return {"heading": heading, "level": level, "paras": [], "lists": [], "images": [], "quotes": [], "tables": [],
                "cards": [], "ordered": False}

    def has(s: dict) -> bool:
        return bool(s["paras"] or s["lists"] or s["images"] or s["quotes"] or s["tables"] or s["cards"])

    # Cards with the picture above the title read as img, heading, img, heading. Grouped naively, each picture
    # lands under the previous title and the last title is left with nothing. That ending is how we know.
    ahead = bool(flow) and flow[-1]["t"] == "h" and sum(
        a["t"] == "img" and b["t"] == "h" for a, b in zip(flow, flow[1:])) >= 2
    cur, waiting = new(), []
    for n, b in enumerate(flow):
        if ahead and b["t"] == "img" and n + 1 < len(flow) and flow[n + 1]["t"] == "h":
            waiting.append(b)
            continue
        if b["t"] == "h":
            if has(cur):
                out.append(cur)
            cur = new(tidy(b["text"]), b["level"])         # an empty section's heading is simply replaced by this one
            cur["images"], waiting = waiting, []
        elif b["t"] == "p":
            text = unshout(MORE.sub("", b["text"]).strip())
            if _is_text(text):
                cur["paras"].append(text)
        elif b["t"] == "ul":
            rows = [tidy(i) for i in b["items"] if len(i) > 1]
            if len(rows) >= 2:
                cur["lists"].append(rows)
                cur["ordered"] = cur["ordered"] or bool(b.get("ordered"))
        elif b["t"] == "img":
            cur["images"].append(b)
        elif b["t"] == "table":
            cur["tables"].append([[unshout(c) for c in row] for row in b["rows"]])
        elif b["t"] == "quote":
            cur["quotes"].append({"text": b["text"], "author": tidy(b.get("by", ""))})
        elif b["t"] == "cards":                            # a team, a row of services: a picture, a name, a few lines each
            cur["cards"] += [{"title": _name(c["title"]), "lines": [unshout(x) for x in c.get("lines", [])], "src": c["src"],
                              "w": c.get("w", 0), "h": c.get("h", 0), "alt": c.get("alt", "")} for c in b["items"] if c.get("title")]
    if has(cur):
        out.append(cur)
    return out


def _lead(text: str, limit: int = 260) -> str:
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    stop = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:stop + 1] if stop > 80 else cut.rsplit(" ", 1)[0] + "…"


def _one_address(text: str) -> str:
    """One address to show. Several branches in one line ("Адрес 1: … Адрес 2: …") give the first; a label in front
    ("Registered Company Address: …") is dropped."""
    first = next((p for p in re.split(r"\s*(?:address|адрес)\s*\d+\s*:\s*", text, flags=re.I) if p.strip()), text)
    return re.sub(r"^[^:,]{0,40}(address|адрес)\s*:\s*", "", first, flags=re.I).strip(" ,;")


def find_address(content: dict) -> str:
    """The street address, when the site only wrote it as a line of text on its contact page."""
    street = re.compile(r"(бул\.|ул\.|пл\.|ж\.\s?к\.|кв\.|\b(street|road|avenue|lane|drive|way|square|court|close|park)\b|"
                        r"\b[A-Z]{1,2}\d{1,2}[A-Z]?\s?\d[A-Z]{2}\b)", re.I)
    # What the site marks up as its address is believed when it reads like one. A sentence ("The company has a
    # fleet of brand new trucks and experienced drivers…") in that place is not an address, whatever the tag says.
    given = _one_address(content.get("address") or "")
    if given and len(given.split()) <= 18 and (street.search(given) or re.search(r"\d", given)):
        return given
    pages = sorted(content.get("site", []), key=lambda p: p["kind"] != "contact")
    for pg in pages:
        for b in pg["flow"]:
            if b["t"] == "p" and len(b["text"]) < 140 and len(b["text"].split()) <= 16 and street.search(b["text"]) and re.search(r"\d", b["text"]):
                return _one_address(b["text"])
    return ""


def home_sections(content: dict, services: list[dict], taken: set[str]) -> list[dict]:
    """The home page's own content as sections, for the new home page to keep: what the business says on its front
    page is the first thing a redesign must not lose. Left out: a line that only pointed at something else ("Latest
    news…"), a service's teaser when the services are shown anyway, and pictures the opening already uses."""
    offered = {s["heading"].lower() for s in services}
    out = []
    for s in sections(content.get("flow", [])):
        s["images"] = [p for p in (photo(content, i) for i in s["images"]) if p and p["file"] not in taken]
        for c in s["cards"]:
            c["photo"] = photo(content, c)
        said = " ".join(s["paras"])
        if not _has(s):
            continue
        teaser = (len(said) < 80 and not re.match(r"\s*(19|20)\d{2}", s["heading"])        # (a year and its line are their history)
                  and not (s["lists"] or s["images"] or s["quotes"] or s["tables"] or s["cards"]))
        if teaser or (s["heading"].lower() in offered and len(said) < 220 and not s["images"]):
            continue
        if s["paras"] and all(len(p) < 140 and re.search(r"@|\+?\d[\d ()-]{7,}", p) for p in s["paras"]) and not s["lists"]:
            continue                                       # a row of contact details: the close of the page has them
        out.append(s)
    return _cards(out)


def photo(content: dict, img: dict | None) -> dict | None:
    """The saved copy of a picture the crawl saw, or None when it was not kept."""
    saved = (content.get("files") or {}).get((img or {}).get("src", ""))
    return dict(img, **saved) if saved else None


def usable(img: dict) -> bool:
    """Good enough to lead a page: a photograph, not a certificate, a map or a label."""
    return not NOT_HERO.search(img.get("src", "") + " " + img.get("alt", ""))


def _has(s: dict) -> bool:
    return bool(s["paras"] or s["lists"] or s["images"] or s["quotes"] or s["tables"] or s.get("tiles") or s.get("cards"))


def _cards(secs: list[dict]) -> list[dict]:
    """Runs of 'a title and its one picture' become one row of photo cards instead of stranded little sections."""
    out = []
    for s in secs:
        card = bool(s["heading"]) and len(s["images"]) == 1 and not (s["paras"] or s["lists"] or s["quotes"] or s["tables"] or s.get("cards"))
        if card and out and out[-1].get("tiles"):
            out[-1]["tiles"].append({"heading": s["heading"], "photo": s["images"][0]})
        elif card:
            out.append({"heading": "", "level": 0, "paras": [], "lists": [], "images": [], "quotes": [], "tables": [], "cards": [],
                        "ordered": False, "tiles": [{"heading": s["heading"], "photo": s["images"][0]}]})
        else:
            out.append(s)
    for s in out:                                          # one card alone is just a section with a picture
        if len(s.get("tiles") or []) == 1:
            s["heading"], s["images"], s["tiles"] = s["tiles"][0]["heading"], [s["tiles"][0]["photo"]], []
    return out


def build(content: dict, labels: dict) -> list[dict]:
    """The inner pages of the new site, in menu order. A contact page is always there."""
    pages, taken = [], {"index"}
    said = [tidy(pg["h1"]).lower() for pg in content.get("site", []) if pg["h1"]]
    for n, pg in enumerate(content.get("site", []), 1):
        secs = sections(pg["flow"])
        for s in secs:
            s["images"] = [p for p in (photo(content, i) for i in s["images"]) if p]
            for c in s["cards"]:                           # a card keeps its words even when its picture was not saved
                c["photo"] = photo(content, c)
        secs = [s for s in secs if _has(s)]
        if not secs and pg["kind"] != "contact":
            continue                                       # a page we could read nothing from is not worth a link
        name = SLUG.get(pg["kind"], "")
        if not name or name in taken:                      # a second page of a kind is named after its own label
            name = slug(pg["label"]) or f"page-{n}"
        while name in taken:
            name = f"{name}-{n}"
        taken.add(name)
        label = tidy(pg["label"])
        # A menu made of pictures leaves only the address to name a page by ("about.html"). On a Cyrillic site that
        # English word is not theirs: the page gets the usual name for its kind in their language.
        if content.get("cyrillic") and label.isascii() and labels.get(pg["kind"]):
            label = labels[pg["kind"]]
        # Some sites put one heading on every page (for search engines). Then the menu's name is the page's title.
        title = tidy(pg["h1"]) if pg["h1"] and said.count(tidy(pg["h1"]).lower()) == 1 else label
        first = next((p for s in secs for p in s["paras"]), "")
        lead = _lead(first) if first else ""
        if lead.endswith("…"):                             # no sentence end to cut at: keep the paragraph whole instead
            lead = ""
        if lead:                                           # shown in the page's head, so not again below it
            for s in secs:
                if s["paras"] and s["paras"][0] == first:
                    rest = first[len(lead):].strip()
                    left = ([rest] if len(rest) >= 40 else []) + s["paras"][1:]
                    if s["heading"] and not (left or s["lists"] or s["images"] or s["quotes"] or s["tables"] or s["cards"]):
                        lead = ""                          # it is all that section has (a service and its one line)
                    else:
                        s["paras"] = left
                    break
        if secs and secs[0]["heading"] and secs[0]["heading"].lower() == title.lower():
            secs[0]["heading"] = ""
        # The photo at the top of the page: one whose section keeps something when it is taken (a title with only
        # its picture is a card, and must keep it).
        head = next((i for s in secs if s["paras"] or s["lists"] or len(s["images"]) > 1 or not s["heading"]
                     for i in s["images"] if i["w"] >= i["h"] * 1.1 and usable(i)), None)
        if head:                                           # shown once, at the top
            for s in secs:
                s["images"] = [i for i in s["images"] if i is not head]
        secs = _cards([s for s in secs if _has(s)])
        if pg["kind"] == "contact":                        # the details are set out properly below; no need to repeat them
            lead, address = "", content.get("address", "")
            for s in secs:
                s["paras"] = [p for p in s["paras"] if p != address and not (len(p) < 140 and re.search(r"@|\+?\d[\d ()-]{7,}", p))]
            secs = [s for s in secs if _has(s)]
        pages.append({"file": f"{name}.html", "label": label, "kind": pg["kind"], "title": title, "lead": lead,
                      "photo": head, "sections": secs, "source": pg["url"]})
    if not any(p["kind"] == "contact" for p in pages):
        pages.append({"file": "contact.html", "label": labels["contact"], "kind": "contact", "title": labels["contact_title"],
                      "lead": "", "photo": None, "sections": [], "source": ""})
    return pages
