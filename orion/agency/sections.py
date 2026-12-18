"""The section library: what a page's content becomes, and which design each piece gets.

`pages.py` reads a business's page into plain sections (a heading with its paragraphs, lists, tables, pictures,
quotes, cards). Here each becomes a typed BLOCK (a team, a price list, steps, questions and answers, a gallery…)
with one of several designs (templates/sections.html, sections.css). The look decides which designs it prefers,
the business's address picks among them, and neighbours are given different grounds so a page has a rhythm.

Nothing is written here. A block is the business's own words and pictures; the only things added are sections made
from its OTHER pages (links to them, a patient's or client's quote, figures its own text states).
"""
from __future__ import annotations

import re
import zlib

# The three temperaments the nine looks fall into; a design is preferred by temperament.
FAMILY = {"foreman": "bold", "depot": "bold", "bold": "bold", "atelier": "editorial", "gazette": "editorial", "studio": "editorial",
          "nordic": "soft", "ledger": "soft", "terra": "soft"}
# type -> temperament -> designs, best first. "*" serves every temperament. A design is only given to content it
# suits (NEEDS), and a page gets each heavy effect once (EFFECT), so the list is where a choice starts, not ends.
DESIGNS: dict[str, dict[str, list[str]]] = {
    "prose": {"bold": ["column", "aside", "card"], "editorial": ["statement", "drop", "aside"], "soft": ["centered", "card", "column", "aside"]},
    "media": {"bold": ["overlap", "bleed", "tilt", "parallax", "split"], "editorial": ["framed", "arch", "sticky", "zoom", "split"],
              "soft": ["split", "framed", "over", "arch", "parallax"]},
    "list": {"bold": ["ticks", "chips", "big", "marquee"], "editorial": ["columns", "grid", "ticks", "big"], "soft": ["chips", "grid", "ticks"]},
    "groups": {"bold": ["cards", "tabs"], "editorial": ["ledger", "accordion"], "soft": ["cards", "tabs", "ledger"]},
    "features": {"bold": ["numbered", "bento", "stack", "spot", "zigzag"], "editorial": ["rows", "split", "tabs", "zigzag", "accordion"],
                 "soft": ["cards", "bento", "slider", "split"]},
    "steps": {"bold": ["row", "cards", "chevrons", "pin"], "editorial": ["rail", "timeline"], "soft": ["rail", "cards", "timeline", "row"]},
    "people": {"bold": ["portraits", "hover", "lead"], "editorial": ["portraits", "lead"], "soft": ["round", "portraits", "slider"]},
    "cards": {"bold": ["cards", "overlay", "bento", "stack"], "editorial": ["rows", "cards", "tilt"], "soft": ["cards", "slider", "tilt"]},
    "tiles": {"bold": ["expand", "tiles"], "editorial": ["tiles", "slider"], "soft": ["tiles", "expand"]},
    "quotes": {"bold": ["feature", "grid", "marquee"], "editorial": ["slider", "grid"], "soft": ["bubbles", "slider", "grid"]},
    "prices": {"bold": ["list", "cards", "striped"], "editorial": ["leaders", "tabs"], "soft": ["list", "cards", "leaders", "striped"]},
    "table": {"bold": ["striped", "table"], "editorial": ["table"], "soft": ["striped", "table", "cards"]},
    "faq": {"bold": ["accordion", "cards", "split"], "editorial": ["open", "split", "accordion"], "soft": ["accordion", "cards"]},
    "gallery": {"bold": ["mosaic", "pin", "slider", "marquee"], "editorial": ["grid", "masonry", "film", "duo"],
                "soft": ["strip", "stack", "masonry", "slider"]},
    "stats": {"bold": ["band", "row"], "editorial": ["row", "band"], "soft": ["cards", "band"]},
    "related": {"bold": ["cards", "tiles", "follow"], "editorial": ["rows", "follow", "tiles"], "soft": ["cards", "slider", "rows"]},
    # the home page's own
    "offer": {"bold": ["bento", "rows", "story", "expand", "pics"], "editorial": ["index", "cols", "follow", "tabs", "pics"],
              "soft": ["bento", "index", "slider", "ledger", "pics"]},
    "about": {"bold": ["split", "card", "sticky"], "editorial": ["statement", "sticky", "card"], "soft": ["split", "card", "statement"]},
    "cta": {"bold": ["band", "marquee", "split"], "editorial": ["split", "card"], "soft": ["card", "band"]},
    "marquee": {"bold": ["ribbon", "tilt", "duo"], "editorial": ["outline", "ribbon"], "soft": ["ribbon", "outline"]},
    "hours": {"*": ["table", "cards"]},
    "timeline": {"*": ["line", "cards"]},
    "contact": {"bold": ["panel", "split"], "editorial": ["split", "cards"], "soft": ["cards", "panel"]},
}
# Every design there is, for the library and the tests (some are only ever chosen by the shape of the content, and a
# few wait for content the reader does not collect yet: a photograph behind a call to action, partners' marks).
ALL = {t: list(dict.fromkeys(v for prefs in fam.values() for v in prefs)) for t, fam in DESIGNS.items()}
ALL["prose"] += ["fill"]
ALL["quotes"] = ["single", "grid", "wall", "band", "feature", "bubbles", "slider", "marquee"]
ALL["people"] = ["portraits", "round", "roster", "hover", "lead", "slider"]
ALL["stats"] += ["split"]
ALL["cta"] += ["photo"]
ALL["logos"] = ["row", "marquee"]


def _n(b: dict) -> int:
    return len(b.get("items") or [])


def _longest(b: dict, key: str = "") -> int:
    return max((len(i[key] if key else i) for i in b.get("items") or []), default=0)


def _photos(b: dict) -> int:
    return sum(bool(i.get("photo")) for i in b.get("items") or [])


def _said(b: dict) -> int:
    return len(" ".join(b.get("paras") or []).split())


def _wide(ph: dict | None, least: int = 0) -> bool:
    return bool(ph) and ph["w"] >= ph["h"] * 1.1 and ph["w"] >= least


# (type, design) -> does this block suit it? A design with no entry suits anything of its type.
NEEDS = {
    ("prose", "drop"): lambda b: _said(b) >= 70, ("prose", "aside"): lambda b: bool(b["heading"]) and len(b.get("paras") or []) >= 2,
    ("prose", "card"): lambda b: bool(b["heading"]) and _said(b) <= 220, ("prose", "centered"): lambda b: _said(b) <= 160,
    ("media", "sticky"): lambda b: _said(b) >= 130, ("media", "over"): lambda b: _wide(b["photo"], 1000) and _said(b) <= 150,
    ("media", "bleed"): lambda b: _wide(b["photo"], 900), ("media", "parallax"): lambda b: _wide(b["photo"], 900),
    ("media", "zoom"): lambda b: _wide(b["photo"], 900), ("media", "tilt"): lambda b: _wide(b["photo"]),
    ("media", "overlap"): lambda b: _wide(b["photo"]),
    ("list", "chips"): lambda b: _longest(b) <= 46, ("list", "big"): lambda b: _n(b) <= 8 and _longest(b) <= 28,
    ("list", "marquee"): lambda b: 5 <= _n(b) <= 14 and _longest(b) <= 24, ("list", "grid"): lambda b: _n(b) >= 4 and _longest(b) <= 60,
    ("list", "columns"): lambda b: _longest(b) <= 60,
    ("groups", "tabs"): lambda b: 2 <= _n(b) <= 6 and _longest(b, "title") <= 22,
    ("features", "bento"): lambda b: 3 <= _n(b) <= 6, ("features", "stack"): lambda b: 3 <= _n(b) <= 5,
    ("features", "tabs"): lambda b: 3 <= _n(b) <= 7 and _longest(b, "title") <= 40, ("features", "slider"): lambda b: _n(b) >= 4,
    ("features", "zigzag"): lambda b: _n(b) <= 5, ("features", "accordion"): lambda b: _n(b) >= 4, ("features", "spot"): lambda b: _n(b) >= 3,
    ("steps", "chevrons"): lambda b: 3 <= _n(b) <= 5 and _longest(b) <= 70, ("steps", "pin"): lambda b: _n(b) >= 4,
    ("steps", "timeline"): lambda b: _n(b) >= 3, ("steps", "row"): lambda b: _n(b) <= 6, ("steps", "cards"): lambda b: _longest(b) <= 160,
    ("people", "hover"): lambda b: _photos(b) == _n(b), ("people", "lead"): lambda b: _n(b) >= 4 and bool(b["items"][0].get("photo")),
    ("people", "slider"): lambda b: _n(b) >= 5,
    ("cards", "overlay"): lambda b: _photos(b) == _n(b), ("cards", "bento"): lambda b: _n(b) >= 3 and bool(b["items"][0].get("photo")),
    ("cards", "stack"): lambda b: 3 <= _n(b) <= 5 and _photos(b) == _n(b), ("cards", "slider"): lambda b: _n(b) >= 4,
    ("cards", "rows"): lambda b: _photos(b) == _n(b), ("cards", "tilt"): lambda b: _n(b) <= 6,
    ("tiles", "expand"): lambda b: 3 <= _n(b) <= 5, ("tiles", "slider"): lambda b: _n(b) >= 4,
    ("quotes", "grid"): lambda b: _n(b) <= 3, ("quotes", "feature"): lambda b: 2 <= _n(b) <= 4 and len(b["items"][0]["text"]) <= 380,
    ("quotes", "marquee"): lambda b: _n(b) >= 4 and _longest(b, "text") <= 420, ("quotes", "slider"): lambda b: _n(b) >= 2 and _longest(b, "text") <= 420,
    ("quotes", "bubbles"): lambda b: _longest(b, "text") <= 420,
    ("prices", "cards"): lambda b: len(b["rows"]) >= 2, ("prices", "tabs"): lambda b: 2 <= len(b["rows"]) <= 6 and all(g["group"] for g in b["rows"]),
    ("table", "cards"): lambda b: len(b["rows"]) <= 8 and all(len(r) == 2 for r in b["rows"]),
    ("faq", "split"): lambda b: bool(b["heading"]), ("faq", "cards"): lambda b: _n(b) >= 4,
    ("faq", "open"): lambda b: _n(b) <= 6 and all(len(" ".join(i["a"])) <= 400 for i in b["items"]),
    ("gallery", "pin"): lambda b: _n(b) >= 4, ("gallery", "slider"): lambda b: _n(b) >= 3, ("gallery", "marquee"): lambda b: _n(b) >= 5,
    ("gallery", "masonry"): lambda b: _n(b) >= 4, ("gallery", "film"): lambda b: 3 <= _n(b) <= 8, ("gallery", "duo"): lambda b: _n(b) >= 4,
    ("gallery", "stack"): lambda b: 3 <= _n(b) <= 6, ("gallery", "strip"): lambda b: _n(b) >= 3,
    ("related", "tiles"): lambda b: _photos(b) >= max(2, _n(b) - 1), ("related", "follow"): lambda b: _n(b) >= 3 and _photos(b) >= 2,
    ("related", "slider"): lambda b: _n(b) >= 4,
    ("offer", "pics"): lambda b: 2 <= _n(b) <= 6 and _photos(b) == _n(b), ("offer", "expand"): lambda b: 3 <= _n(b) <= 5 and _photos(b) == _n(b),
    ("offer", "story"): lambda b: 3 <= _n(b) <= 5 and all(i["text"] for i in b["items"]), ("offer", "bento"): lambda b: 3 <= _n(b) <= 6,
    ("offer", "tabs"): lambda b: 3 <= _n(b) <= 6 and _longest(b, "heading") <= 26 and all(i["text"] for i in b["items"]),
    ("offer", "slider"): lambda b: _n(b) >= 4, ("offer", "follow"): lambda b: _n(b) >= 3 and _photos(b) >= 2, ("offer", "index"): lambda b: _n(b) >= 4,
    ("about", "card"): lambda b: not b.get("photo") or _wide(b["photo"], 900), ("about", "sticky"): lambda b: bool(b.get("reasons")) or len((b.get("text") or "").split()) >= 30,
    ("cta", "marquee"): lambda b: len(b["heading"]) <= 34, ("cta", "photo"): lambda b: bool(b.get("photo")),
    ("hours", "cards"): lambda b: _n(b) <= 4,
    ("timeline", "cards"): lambda b: _n(b) >= 4,
}
# Effects a visitor notices as an effect. A page uses each at most this many times, however many sections ask for it.
EFFECT = {"pin": ("pin", 1), "stack": ("held", 1), "story": ("held", 1), "sticky": ("held", 1), "marquee": ("ribbon", 1), "slider": ("slider", 2),
          "tabs": ("tabs", 2), "follow": ("follow", 1), "expand": ("expand", 1), "fill": ("fill", 1), "film": ("tabs", 2), "duo": ("drift", 1),
          "parallax": ("drift", 2), "zoom": ("drift", 2), "over": ("drift", 2)}


def _suits(b: dict, design: str) -> bool:
    need = NEEDS.get((b["type"], design))
    try:
        return need is None or bool(need(b))
    except (KeyError, IndexError, TypeError):               # a block without the field this design needs
        return False


def choose(b: dict, look: str, key: str, used: dict | None = None) -> str:
    """The design for a block: the look's preferences, starting from the one the business's address picks, the first
    that suits the content and whose effect the page has not used up. `used` counts effects across one page."""
    prefs = DESIGNS[b["type"]].get(FAMILY.get(look, "soft")) or DESIGNS[b["type"]]["*"]
    start = zlib.crc32(key.encode("utf-8")) % len(prefs)
    for design in prefs[start:] + prefs[:start]:
        effect, most = EFFECT.get(design, ("", 0))
        if _suits(b, design) and not (used is not None and effect and used.get(effect, 0) >= most):
            break
    else:
        # nothing the look prefers suits (two pictures, say): the first design of any temperament that does
        design = next((d for d in ALL[b["type"]] if _suits(b, d) and d not in EFFECT), prefs[0])
    if used is not None and design in EFFECT:
        used[EFFECT[design][0]] = used.get(EFFECT[design][0], 0) + 1
    return design


MONEY = re.compile(r"[£$€]|\b(лв|bgn|eur|gbp|usd|from|от)\b|\d[\d.,]*\s?(?:лв|€|£)", re.I)
STEP = re.compile(r"^\s*(?:step\s*)?\d{1,2}[.):\s]", re.I)
# Figures a business states about itself. Only with one of these nouns, so a house number never becomes a statistic.
COUNTED = (r"years?|год(?:ини)?|clients?|customers?|patients?|projects?|homes?|houses?|buildings?|apartments?|employees?|staff|"
           r"engineers?|rooms?|branches|offices?|locations?|countries|cities|сгради|апартамент[аи]?|клиент[аи]?|пациент[аи]?|"
           r"проект[аи]?|обект[аи]?|служител[яи]?|специалист[аи]?|офис[аи]?|държави|града")
FIGURE = re.compile(rf"(?<![\d.,/-])(\d{{1,3}}(?:[ ,.]?\d{{3}})*\+?)\s+((?:[^\W\d]+\s+){{0,2}}?(?:{COUNTED}))\b", re.I)


def _pick(kind: str, look: str, key: str) -> str:
    prefs = DESIGNS[kind].get(FAMILY.get(look, "soft")) or DESIGNS[kind]["*"]
    return prefs[zlib.crc32(key.encode("utf-8")) % len(prefs)]


def _words(sec: dict) -> int:
    return sum(len(p.split()) for p in sec["paras"]) + sum(len(i.split()) for rows in sec["lists"] for i in rows)


def _only(sec: dict, *fields: str) -> bool:
    """This section has content in these fields and in no other."""
    every = ("paras", "lists", "images", "quotes", "tables", "cards", "tiles")
    return all(sec.get(f) for f in fields) and not any(sec.get(f) for f in every if f not in fields)


def _run(secs: list[dict], start: int, test) -> list[dict]:
    out = []
    for s in secs[start:]:
        if not test(s):
            break
        out.append(s)
    return out


def _price_rows(rows: list[list[str]]) -> list[dict]:
    """A table as a price list in groups: [{"group": its heading or "", "rows": [{"name", "note", "price"}]}].
    A row with one filled cell is a heading; so is a first row that names the columns ("Treatment", "Fee")."""
    out = [{"group": "", "rows": []}]
    for n, row in enumerate(rows):
        cells = [c for c in row if c.strip()]
        if not cells:
            continue
        if len(cells) == 1:
            out.append({"group": cells[0], "rows": []})
        elif n == 0 and not MONEY.search(cells[-1]) and not re.search(r"\d", cells[-1]):
            continue                                       # the table's own column titles
        else:
            out[-1]["rows"].append({"name": cells[0], "note": " · ".join(cells[1:-1]), "price": cells[-1]})
    return [g for g in out if g["rows"]]


def _is_prices(rows: list[list[str]], kind: str) -> bool:
    last = [r[-1] for r in rows if len([c for c in r if c.strip()]) >= 2]
    priced = sum(bool(MONEY.search(c) or re.fullmatch(r"\s*\d[\d.,\s]*", c)) for c in last)
    return len(last) >= 3 and (priced >= len(last) * 0.6 or (kind == "prices" and priced >= len(last) * 0.3))


def _is_people(cards: list[dict], kind: str) -> bool:
    if kind == "team":
        return True
    named = sum(bool(re.match(r"^(dr\.?|д-р|инж\.|prof\.?|mr\.?|mrs\.?|ms\.?)\s", c["title"], re.I)) or
                (2 <= len(c["title"].split()) <= 4 and c["title"].replace(".", "").replace("-", " ").replace(" ", "").isalpha()
                 and all(w[:1].isupper() for w in c["title"].split())) for c in cards)
    return named >= len(cards) * 0.7


def figures(texts: list[str]) -> list[dict]:
    """Counts the business states in its own text: [{"value", "label"}], each noun once, largest claims first."""
    found, seen = [], set()
    for text in texts:
        for value, label in FIGURE.findall(text):
            noun = label.split()[-1].lower()
            digits = int(re.sub(r"\D", "", value) or 0)
            if noun in seen or digits < 2 or (1900 <= digits <= 2100 and "+" not in value):
                continue
            seen.add(noun)
            found.append({"value": value.replace(" ", " "), "label": label.strip(), "n": digits})
    return found[:4]


def _taste(page: dict) -> str:
    """A line of a page's own content to show on a link to it: its opening, else what it lists, else what was said."""
    said = page["lead"] or next((x for s in page["sections"] for x in s["paras"]), "")
    if not said:
        rows = ([r for s in page["sections"] for rows in s["lists"] for r in rows] or [c["title"] for s in page["sections"] for c in s.get("cards") or []]
                or [t["heading"] for s in page["sections"] for t in s.get("tiles") or []])
        said = " · ".join(rows[:6])
    if not said:
        said = next((q["text"] for s in page["sections"] for q in s["quotes"]), "")
    return said if len(said) <= 150 else said[:150].rsplit(" ", 1)[0] + "…"


def _face(page: dict) -> dict | None:
    """A picture to stand for a page on a link to it: its own at the top, else the first landscape one it shows."""
    if page.get("photo"):
        return page["photo"]
    found = [i for s in page["sections"] for i in s["images"]] + [t["photo"] for s in page["sections"] for t in s.get("tiles") or []]
    return next((i for i in found if i and i["w"] >= i["h"]), None)


def loose(secs: list[dict]) -> list[int]:
    """Which of a page's sections will stand as plain text (the ones a picture could sit beside): not those that
    `blocks` gathers into questions, headed lists, short points or a history, and not those with pictures, cards,
    tables or quotes of their own. The same tests as `blocks`, in the same order."""
    out, i = [], 0
    while i < len(secs):
        runs = (
            (_run(secs, i, lambda x: bool(YEAR.match(x["heading"])) and not (x["tables"] or x.get("cards") or x.get("tiles"))), 3),
            (_run(secs, i, lambda x: x["heading"].rstrip().endswith("?") and _only(x, "paras")), 2),
            (_run(secs, i, lambda x: bool(x["heading"]) and _only(x, "lists")), 2),
            (_run(secs, i, lambda x: bool(x["heading"]) and not YEAR.match(x["heading"]) and _only(x, "paras") and len(" ".join(x["paras"])) <= 420), 3))
        run = next((r for r, least in runs if len(r) >= least), None)
        if run:
            i += len(run)
            continue
        s = secs[i]
        if s["paras"] and not (s["images"] or s.get("cards") or s.get("tiles") or s["tables"] or s["quotes"]):
            out.append(i)
        i += 1
    return out


YEAR = re.compile(r"^\s*((?:19|20)\d{2})(?:\s*[-–—:.]\s*|\s+|$)")


def blocks(page: dict, look: str, domain: str, used: dict | None = None) -> list[dict]:
    """A page's own sections as typed blocks, in reading order. `used` carries the effects the page has spent."""
    secs, kind, out, i = page["sections"], page["kind"], [], 0
    key = f"{domain}|{page['file']}"
    used = {} if used is None else used

    def add(type_: str, design: str = "", **data) -> dict:
        b = {"type": type_, "design": design, "heading": "", "intro": [], **data}
        b["design"] = design or choose(b, look, f"{key}|{type_}|{len(out)}", used)
        out.append(b)
        return b

    while i < len(secs):
        s = secs[i]
        dated = _run(secs, i, lambda x: bool(YEAR.match(x["heading"])) and not (x["tables"] or x.get("cards") or x.get("tiles")))
        if len(dated) >= 3:                                # the firm's history, a year to a heading
            add("timeline", items=[{"year": YEAR.match(x["heading"]).group(1), "title": YEAR.sub("", x["heading"]).strip(),
                                    "text": x["paras"] + [r for rows in x["lists"] for r in rows]} for x in dated])
            i += len(dated)
            continue
        asked = _run(secs, i, lambda x: x["heading"].rstrip().endswith("?") and _only(x, "paras"))
        if len(asked) >= 2:                                # questions and their answers
            add("faq", items=[{"q": x["heading"], "a": x["paras"]} for x in asked])
            i += len(asked)
            continue
        listed = _run(secs, i, lambda x: bool(x["heading"]) and _only(x, "lists"))
        if len(listed) >= 2:                               # several headed lists side by side (kinds of treatment, of work)
            add("groups", items=[{"title": x["heading"], "rows": [r for rows in x["lists"] for r in rows]} for x in listed])
            i += len(listed)
            continue
        short = _run(secs, i, lambda x: bool(x["heading"]) and not YEAR.match(x["heading"]) and _only(x, "paras") and len(" ".join(x["paras"])) <= 420)
        if len(short) >= 3:                                # several short headed points ("why choose us")
            add("features", items=[{"title": x["heading"], "text": x["paras"]} for x in short])
            i += len(short)
            continue
        i += 1
        first = len(out)
        if s["heading"] and LOGOS.search(s["heading"]) and _only(s, "images"):
            add("logos", "marquee" if len(s["images"]) > 6 else "row", items=s["images"], heading=s["heading"])
            continue
        text = {"paras": s["paras"], "lists": s["lists"]}
        if s.get("cards"):
            people = _is_people(s["cards"], kind)
            with_photo = sum(bool(c.get("photo")) for c in s["cards"])
            add("people" if people else "cards", "roster" if people and with_photo < len(s["cards"]) * 0.5 else "",
                intro=s["paras"], items=s["cards"])
            text = {"paras": [], "lists": s["lists"]}
        elif s.get("tiles"):
            add("tiles", items=s["tiles"])
            text = {"paras": [], "lists": []}
        if text["paras"] or (text["lists"] and s["images"]):
            if s["images"]:
                add("media", photo=s["images"][0], flip=sum(b["type"] == "media" for b in out) % 2 == 1, heading=s["heading"], **text)
            else:
                short_text = len(" ".join(text["paras"]).split()) <= 60 and not text["lists"]
                add("prose", "statement" if short_text and not s["heading"] else "", heading=s["heading"], **text)
        elif text["lists"]:
            rows = [r for rows in text["lists"] for r in rows]
            if s.get("ordered") or sum(bool(STEP.match(r)) for r in rows) >= len(rows) * 0.6:
                add("steps", items=[STEP.sub("", r).strip() or r for r in rows])
            else:
                add("list", items=rows)
        for rows in s["tables"]:
            if _is_prices(rows, kind):
                add("prices", rows=_price_rows(rows))
            else:
                add("table", rows=rows)
        if s["quotes"]:
            n = len(s["quotes"])               # one stands alone; a long one, or many, need a wall; else the look's way
            add("quotes", "single" if n == 1 else "wall" if n > 8 or any(len(q["text"]) >= 700 for q in s["quotes"]) else "",
                items=s["quotes"])
        rest = s["images"][1:] if any(b["type"] == "media" for b in out[first:]) else s["images"]
        if rest:
            add("gallery", items=rest)
        if s["heading"]:
            for b in out[first + 1:]:                      # the heading is said once, over the section's first block
                if b.get("heading") == s["heading"]:
                    b["heading"] = ""
            if len(out) > first:
                out[first]["heading"] = s["heading"]
            else:
                add("prose", "column", paras=[], lists=[], heading=s["heading"])
    return out


def compose(page: dict, pages: list[dict], content: dict, look: str, domain: str) -> list[dict]:
    """The blocks of a page as it will be built: its own, then what the rest of the site lends it, then the grounds."""
    used: dict = {}
    out = blocks(page, look, domain, used)
    key = f"{domain}|{page['file']}"
    if page["kind"] != "contact":
        if page["kind"] == "about":
            found = figures([p for pg in pages if pg["kind"] == "about" for s in pg["sections"] for p in s["paras"]]
                            + [b["text"] for b in content.get("flow", []) if b["t"] == "p"])
            if len(found) >= 2:
                stat = {"type": "stats", "design": "", "heading": "", "intro": [], "items": found}
                stat["design"] = choose(stat, look, key + "|stats")
                out.insert(min(1, len(out)), stat)
        said = [q for pg in pages for s in pg["sections"] for q in s["quotes"]] + \
               [{"text": q["text"], "author": q.get("author", "")} for q in content.get("quotes", [])]
        brief = [q for q in said if 20 <= len(q["text"]) <= 380]
        # Each such quote is lent to one page only: the same sentence in a band on every page reads as padding.
        takers = [p["file"] for p in pages if p["kind"] != "contact" and not any(sec["quotes"] for sec in p["sections"])]
        turn = takers.index(page["file"]) if page["file"] in takers else len(brief)
        if turn < len(brief) and not any(b["type"] == "quotes" for b in out):
            out.append({"type": "quotes", "design": "band", "heading": "", "intro": [], "items": [brief[turn]]})
        others = [p for p in pages if p["file"] != page["file"] and p["kind"] != "contact" and p["sections"]]
        if others:
            start = zlib.crc32(key.encode("utf-8")) % len(others)
            turn = (others[start:] + others[:start])[:3]
            rel = {"type": "related", "design": "", "heading": "", "intro": [], "items": _doors(turn)}
            rel["design"] = choose(rel, look, key + "|related", used)
            out.append(rel)
    return _grounds(out)


def _doors(pages: list[dict]) -> list[dict]:
    """Links to pages, each with a line of its own content and a picture of its own. A picture stands for one page
    only: the same banner on five cards says less than no picture."""
    out, shown = [], set()
    for p in pages:
        face = _face(p)
        if face and face["file"] in shown:
            face = None
        if face:
            shown.add(face["file"])
        out.append({"file": p["file"], "label": p["label"], "photo": face, "text": _taste(p)})
    return out


def _grounds(out: list[dict], after: str = "paper") -> list[dict]:
    """Give each block its ground: cards on the tinted one, a quote alone or a row of figures on the dark one, and
    no two neighbours on the same ground unless it is plain paper."""
    wants = {"groups": "tint", "features": "tint", "people": "tint", "cards": "tint", "faq": "tint", "stats": "dark", "hours": "tint"}
    by_design = {("quotes", "band"): "dark", ("features", "rows"): "paper", ("features", "split"): "paper", ("features", "zigzag"): "paper",
                 ("features", "tabs"): "paper", ("features", "spot"): "dark", ("stats", "row"): "paper", ("stats", "cards"): "tint",
                 ("stats", "split"): "paper", ("cta", "band"): "accent", ("cta", "split"): "dark", ("cta", "photo"): "dark",
                 ("cta", "marquee"): "tint", ("faq", "open"): "paper", ("faq", "split"): "paper", ("quotes", "marquee"): "tint",
                 ("quotes", "bubbles"): "tint", ("quotes", "slider"): "tint", ("groups", "ledger"): "paper", ("groups", "accordion"): "paper",
                 ("groups", "tabs"): "paper", ("cards", "rows"): "paper", ("cards", "overlay"): "paper", ("people", "hover"): "paper",
                 ("offer", "bento"): "tint", ("offer", "slider"): "tint", ("offer", "story"): "paper", ("steps", "cards"): "tint",
                 ("steps", "pin"): "tint", ("steps", "timeline"): "tint", ("prices", "cards"): "tint", ("prices", "striped"): "tint",
                 ("table", "striped"): "tint", ("table", "cards"): "tint", ("gallery", "stack"): "tint", ("timeline", "cards"): "tint",
                 ("prose", "card"): "tint", ("list", "chips"): "paper"}
    last = after
    for n, b in enumerate(out):
        tone = by_design.get((b["type"], b["design"]), wants.get(b["type"], "paper"))
        if b["type"] == "marquee":                         # a ribbon is its own band of colour, and parts two dark grounds
            b["tone"] = "dark" if last == "accent" else "accent"
            b.setdefault("id", f"s{n + 1}")
            last = "ribbon"
            continue
        if tone != "paper" and (tone == last or (n == 0 and after == "paper" and b["type"] not in ("stats", "cta"))):
            tone = "paper"
        b["tone"], last = tone, tone
        b.setdefault("id", f"s{n + 1}")
    return out


def home(content: dict, pages: list[dict], look: str, domain: str, labels: dict, gallery: list[dict], gallery_file: str = "",
         used: dict | None = None) -> tuple[list[dict], list[dict]]:
    """What the home page shows from the rest of the site: (right under the opening, after the about text).

    The home page is the site's front door, so it gets a taste of each thing the site has: the figures the business
    states, some of its people, its work, what clients said, questions it answers, and a way to every page. All of
    it is the business's own, shown with a link to the page it comes from."""
    key = f"{domain}|index.html"

    def block(type_: str, id_: str, design: str = "", **data) -> dict:
        b = {"type": type_, "design": design, "heading": "", "intro": [], "id": id_, **data}
        b["design"] = design or choose(b, look, f"{key}|{type_}", used)
        return b

    def more(page: dict) -> dict:
        return {"file": page["file"], "label": labels["see_all"]}

    top, rest = [], []
    used = {} if used is None else used
    found = figures([b["text"] for b in content.get("flow", []) if b["t"] == "p"]
                    + [p for pg in pages if pg["kind"] == "about" for sec in pg["sections"] for p in sec["paras"]])
    if len(found) >= 2:
        top.append(block("stats", "figures", items=found))
    team = next(((pg, sec) for pg in pages for sec in pg["sections"]
                 if len(sec.get("cards") or []) >= 3 and _is_people(sec["cards"], pg["kind"])), None)
    if team:
        pg, sec = team
        faces = sorted(sec["cards"], key=lambda c: not c.get("photo"))[:5]         # stable: those with a portrait first, in their order
        rest.append(block("people", "team", "roster" if not faces[0].get("photo") else "portraits" if len(faces) < 4 else "", heading=pg["label"], items=faces,
                          more=more(pg) if len(sec["cards"]) > len(faces) else None))
    if gallery:
        rest.append(block("gallery", "work", heading=labels["gallery"], items=gallery,
                          more={"file": gallery_file, "label": labels["see_all"]} if gallery_file else None))
    said, seen = [], set()
    for q in [q for pg in pages for sec in pg["sections"] for q in sec["quotes"]] + \
             [{"text": q["text"], "author": q.get("author", "")} for q in content.get("quotes", [])]:
        if 20 <= len(q["text"]) <= 420 and q["text"] not in seen:
            seen.add(q["text"])
            said.append(q)
    if said:
        source = next((pg for pg in pages if any(sec["quotes"] for sec in pg["sections"])), None)
        rest.append(block("quotes", "reviews", "single" if len(said) == 1 else "", heading=labels["reviews_title"], items=said[:3],
                          more=more(source) if source and sum(len(sec["quotes"]) for sec in source["sections"]) > len(said[:3]) else None))
    for pg in pages:
        asked = next((b for b in blocks(pg, look, domain) if b["type"] == "faq"), None)
        if asked:
            rest.append(block("faq", "faq", heading=pg["label"], items=asked["items"][:4],
                              more=more(pg) if len(asked["items"]) > 4 else None))
            break
    doors = [pg for pg in pages if pg["kind"] != "contact" and pg["sections"]][:6]
    if len(doors) >= 2:
        rest.append(block("related", "pages", heading=labels["explore"], items=_doors(doors)))
    return _grounds(top, after="dark"), _grounds(rest, after="tint")


DAY = re.compile(r"^(.*?[^\d\s:.,-])[\s:.,-]*(\d.*)$")


def hours_rows(lines: list[str]) -> list[dict]:
    """Opening hours as the site wrote them, split where the days end and the times begin."""
    out = []
    for line in lines:
        m = DAY.match(line.strip())
        if m and len(m.group(1)) <= 40:
            out.append({"day": m.group(1).strip(), "time": m.group(2).strip()})
        elif re.search(r"closed|почив|затворено", line, re.I) and len(line) <= 60:
            day, _, rest = line.partition(":")
            out.append({"day": day.strip(), "time": rest.strip() or "–"}) if rest.strip() else None
    return out


LENT = ("features", "steps", "groups", "timeline", "cards", "tiles", "prices", "list")


def taste(pages: list[dict], look: str, domain: str, labels: dict, used: dict, shown: set[str], most: int) -> list[dict]:
    """Up to `most` sections borrowed from the inner pages for a home page that would otherwise be short: the most
    showable thing each page has (its points, its steps, its lists), cut to a few items, with a link to the rest."""
    out = []
    for pg in pages:
        if len(out) >= most or pg["kind"] == "contact" or pg["file"] in shown:
            continue
        found = blocks(pg, look, domain)
        pick = next((b for kind in LENT for b in found if b["type"] == kind), None)
        if not pick:
            continue
        b = dict(pick, heading=pick["heading"] or pg["label"], id=f"from-{pg['file'].split('.')[0]}", more={"file": pg["file"], "label": labels["see_all"]})
        if b["type"] == "prices":
            b["rows"] = [dict(g, rows=g["rows"][:5]) for g in b["rows"][:2]]
        elif b.get("items"):
            b["items"] = b["items"][:8 if b["type"] == "list" else 4]
        b["design"] = choose(b, look, f"{domain}|index.html|lent|{pg['file']}", used)
        out.append(b)
    return out


LOGOS = re.compile(r"partner|client|accredit|member|certif|trusted|партньор|клиент|сертификат|членува", re.I)


def front(site: dict, content: dict, pages: list[dict], look: str, domain: str, labels: dict, svc: str, about_design: str,
          dark_opening: bool, own: list[dict] | None = None, keep_about: bool = True) -> list[dict]:
    """The whole home page under its opening, in order: a ribbon of what they do, the figures they state, what they
    offer, their account of themselves, a taste of each other page, their hours, an invitation part way down, and a
    way to every page. Each is a section of the library; nothing in any of them was written here."""
    key, used = f"{domain}|index.html", {}

    def block(type_: str, id_: str, design: str = "", **data) -> dict:
        b = {"type": type_, "design": design, "heading": "", "intro": [], "id": id_, **data}
        b["design"] = design or choose(b, look, f"{key}|{type_}", used)
        return b

    out: list[dict] = []
    services, t = site["services"], site["t"]
    names = [x["heading"] for x in services if len(x["heading"]) <= 30]
    if len(names) >= 3:
        out.append(block("marquee", "ribbon", heading=labels["services_title"], items=names))
    top, rest = home(content, pages, look, domain, labels, site["gallery"], site["gallery_file"], used)
    out += top
    if services:
        offer = block("offer", "services", "x", heading=labels["services_title"], items=services, fallback=site["services_file"] or site["contact_file"],
                      more={"file": site["services_file"], "label": labels["all_services"]} if site["services_file"] else None)
        # Photographs of every service win, as before. Otherwise the look's own way (rows, columns, a ledger) takes
        # its turn with the newer designs, the business's address deciding.
        with_pics = len(services) >= 2 and all(x["photo"] for x in services)
        prefs = (["pics", "expand", "story", "tabs"] if with_pics else [svc] + [d for d in DESIGNS["offer"][FAMILY.get(look, "soft")] if d != "pics"])
        prefs = [d for d in dict.fromkeys(prefs) if _suits(offer, d) and not (d in EFFECT and used.get(EFFECT[d][0], 0) >= EFFECT[d][1])] or [svc]
        offer["design"] = prefs[zlib.crc32((key + "|offer").encode("utf-8")) % len(prefs)]
        if offer["design"] in EFFECT:
            used[EFFECT[offer["design"]][0]] = used.get(EFFECT[offer["design"]][0], 0) + 1
        out.append(offer)
    mine = blocks({"file": "index.html", "kind": "home", "sections": own or []}, look, domain, used)
    for n, b in enumerate(mine):
        b["id"] = f"home-{n + 1}"
    out += mine                                            # what their own front page says, kept
    if keep_about and (t.get("about_text") or t.get("reasons")):
        about = block("about", "about", "x", heading=t.get("about_title") or labels["about_title"], text=t.get("about_text") or "",
                      photo=site["about_photo"], reasons=t.get("reasons") or [],
                      more={"file": site["about_file"], "label": labels["more_about"]} if site["about_file"] else None)
        prefs = [d for d in dict.fromkeys([about_design] + DESIGNS["about"][FAMILY.get(look, "soft")]) if _suits(about, d)
                 and not (d in EFFECT and used.get(EFFECT[d][0], 0) >= EFFECT[d][1])] or [about_design]
        about["design"] = prefs[zlib.crc32((key + "|about").encode("utf-8")) % len(prefs)]
        out.append(about)
    doors = [b for b in rest if b["type"] == "related"]
    rest = [b for b in rest if b["type"] != "related"]
    out += rest
    rows = hours_rows(site["hours"])
    if len(rows) >= 2:
        out.append(block("hours", "hours", heading=labels["hours"], items=rows, address=site["address"],
                         more={"file": site["contact_file"], "label": labels["directions"]} if site["address"] else None))
    if len(out) < 5:                                       # a short front page borrows from the pages behind it
        out += taste(pages, look, domain, labels, used, {b["more"]["file"] for b in out if b.get("more")}, 5 - len(out))
    if len(out) >= 4:                                      # a long page asks once on the way down, not only at the end
        ask = block("cta", "ask", heading=t.get("cta_title") or labels["contact_title"], text=t.get("cta_text") or "", phone=site["phone"],
                    tel=site["tel"], file=site["contact_file"], label=labels["write_us"], photo=None)
        out.insert(min(len(out), 4), ask)
    out += doors
    return _grounds(out, after="dark" if dark_opening else "paper")
