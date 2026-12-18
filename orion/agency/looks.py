"""The design library: nine looks, each a set of type, shape and layout choices over the same page parts.

A look is data, not a template. The parts it chooses between live in `templates/site.css` and the three page
templates: eight ways to open the home page, four to present what the business offers, two for the about text,
three closing bands. That is what lets two plumbers in the same town get sites that do not look alike, while every
combination is one that was drawn and tested on purpose (`scripts/test_agency.py` builds them all).

Which look a business gets: its trade narrows the field, its address picks one of those (always the same one for
the same business), and "redesign it in another look" moves to the next.
"""
from __future__ import annotations

import re
import zlib

# css family -> (file prefix in agency/fonts, [(weight, style)]). All have Latin and Cyrillic, all are OFL.
FONTS = {
    "Manrope": ("manrope", [(400, "normal"), (500, "normal"), (600, "normal"), (700, "normal"), (800, "normal")]),
    "Playfair Display": ("playfair-display", [(500, "normal"), (600, "normal"), (500, "italic")]),
    "Onest": ("onest", [(400, "normal"), (500, "normal"), (700, "normal")]),
    "Golos Text": ("golos-text", [(400, "normal"), (500, "normal"), (700, "normal")]),
    "Unbounded": ("unbounded", [(500, "normal"), (700, "normal")]),
    "Oswald": ("oswald", [(500, "normal"), (700, "normal")]),
    "Cormorant Garamond": ("cormorant-garamond", [(500, "normal"), (600, "normal"), (500, "italic")]),
    "Literata": ("literata", [(400, "normal"), (600, "normal"), (400, "italic")]),
    "Jost": ("jost", [(400, "normal"), (500, "normal"), (600, "normal")]),
    "Bitter": ("bitter", [(500, "normal"), (700, "normal")]),
}
SERIF = ("Playfair Display", "Cormorant Garamond", "Literata", "Bitter")

# hero: the openings this look may use, its classic first. "full" and "glass" need a photograph at least 1300 px
#   wide, "slides" two of them, "duo" two photographs, "collage" three, "frame" and "half" one wide one; "type" and
#   "glow" are for when there is nothing to show; the others draw something of their own when there is none.
#   svc: rows | cols | ledger, and about: split | statement, are this look's own way of setting out the offer and
#   the account of the business; sections.py lets them take turns with the library's other designs.
#   close: dark | accent | tint. top: bar | pill (a floating rounded header). topline: a strip of hours and email
#   above the header. fx: how a button answers the pointer (lift | sweep | shine). foot_word: the name set very
#   large across the footer.
LOOKS = {
    # Trades. Dark, heavy, the phone number is the hero.
    "foreman": dict(head="Manrope", body="Manrope", hw=800, track="-.032em", case="none", h1=1.0, hlh=1.03, r=6, rl=8,
                    btn_r="6px", btn_case="uppercase", btn_ls=".04em", hero=("diagonal", "half", "glass", "glow"), fx="sweep", topline=True, svc="rows", about="split",
                    close="dark", foot="dark", phead="dark", dark_top=True, emph=False, quote="card", warm=False,
                    says="dark and heavy, the photograph cut on a diagonal"),
    # Industry and construction. Condensed capitals, square corners, the photograph across the whole screen.
    "depot": dict(head="Oswald", body="Onest", hw=700, track=".005em", case="uppercase", h1=1.08, hlh=1.0, r=0, rl=2,
                  btn_r="0", btn_case="uppercase", btn_ls=".06em", hero=("full", "slides", "band", "half", "glow"), fx="sweep", topline=True, foot_word=True, svc="ledger", about="split",
                  close="accent", foot="dark", phead="dark", dark_top=True, emph=False, quote="card", warm=False,
                  says="condensed capitals and square corners, the photograph across the whole screen"),
    # Modern local services. Wide display type on a band of the brand colour, generous rounding.
    "bold": dict(head="Unbounded", body="Onest", hw=700, track="-.03em", case="none", h1=0.78, hlh=1.08, r=16, rl=28,
                 btn_r="999px", btn_case="none", btn_ls="0", hero=("band", "collage", "half", "type", "glow"), top="pill", fx="shine", foot_word=True, svc="rows", about="statement",
                 close="accent", foot="dark", phead="accent", dark_top=False, emph=False, quote="card", warm=False,
                 says="wide display type on a band of their colour, rounded and confident"),
    # Care and beauty. Editorial serif, the photograph under an arch.
    "atelier": dict(head="Playfair Display", body="Manrope", hw=500, track="-.012em", case="none", h1=1.0, hlh=1.04, r=3, rl=4,
                    btn_r="999px", btn_case="none", btn_ls=".01em", hero=("arch", "collage", "half"), svc="rows", about="split",
                    close="dark", foot="dark", phead="paper", dark_top=False, emph=True, quote="plain", warm=False,
                    says="editorial serif, the photograph under an arch"),
    # Clinics, studios, architects. Geometric, quiet, a great deal of white.
    "nordic": dict(head="Jost", body="Jost", hw=500, track="-.02em", case="none", h1=1.04, hlh=1.04, r=2, rl=2,
                   btn_r="999px", btn_case="none", btn_ls=".01em", hero=("duo", "frame", "collage", "type"), svc="cols", about="statement",
                   close="tint", foot="light", phead="paper", dark_top=False, emph=False, quote="plain", warm=False,
                   cyrillic=dict(head="Golos Text", body="Golos Text", track="-.024em"),
                   says="geometric and quiet, a great deal of white"),
    # The professions and anything else. Light, rounded, the photograph on an offset block of colour.
    "studio": dict(head="Manrope", body="Manrope", hw=700, track="-.022em", case="none", h1=1.0, hlh=1.05, r=14, rl=24,
                   btn_r="14px", btn_case="none", btn_ls="0", hero=("offset", "collage", "half"), top="pill", fx="shine", svc="rows", about="split",
                   close="tint", foot="light", phead="tint", dark_top=False, emph=False, quote="card", warm=False,
                   says="light and rounded, the photograph on an offset block of colour"),
    # Law, accountancy, hotels. A newspaper's manners: tall serif capitals, thin rules, a framed photograph.
    "gazette": dict(head="Cormorant Garamond", body="Literata", hw=600, track="-.01em", case="none", h1=1.16, hlh=1.0, r=0, rl=0,
                    btn_r="0", btn_case="uppercase", btn_ls=".12em", hero=("frame", "half", "type"), fx="sweep", topline=True, svc="cols", about="statement",
                    close="dark", foot="dark", phead="paper", dark_top=False, emph=True, quote="plain", warm=True,
                    cyrillic=dict(head="Playfair Display", hw=500, h1=0.98, hlh=1.06),
                    says="tall serif headlines, thin rules and a framed photograph, like a good newspaper"),
    # Accountants, insurers, schools. Slab headings, an orderly grid, facts set out like a ledger.
    "ledger": dict(head="Bitter", body="Golos Text", hw=700, track="-.018em", case="none", h1=0.96, hlh=1.08, r=4, rl=6,
                   btn_r="4px", btn_case="none", btn_ls="0", hero=("offset", "half", "type"), topline=True, svc="ledger", about="split",
                   close="dark", foot="dark", phead="tint", dark_top=False, emph=False, quote="card", warm=False,
                   says="slab headings and an orderly grid, set out like a ledger"),
    # Restaurants, guest houses, makers. Warm paper, a bookish serif, the photograph across the whole screen.
    "terra": dict(head="Literata", body="Onest", hw=600, track="-.018em", case="none", h1=0.98, hlh=1.06, r=8, rl=12,
                  btn_r="8px", btn_case="none", btn_ls="0", hero=("full", "slides", "arch", "glass"), fx="shine", foot_word=True, svc="rows", about="split",
                  close="dark", foot="dark", phead="tint", dark_top=False, emph=True, quote="plain", warm=True,
                  says="warm paper and a bookish serif, the photograph across the whole screen"),
}

# Which looks suit which trade, in the order they are tried.
POOLS = (
    (r"construct|build|scaffold|pav|demolit|steel|concrete|crane|logist|transport|warehouse|manufactur|engineer|quarr|"
     r"строител|инженер|производ|транспорт", ("depot", "foreman", "ledger", "bold")),
    (r"plumb|electric|roof|carpent|joiner|paint|decorat|garden|landscap|locksmith|hvac|heating|boiler|garage|car |mechanic|"
     r"mot|removal|clean|drive|fenc|tree|glaz|tiler|plaster|водопровод|ремонт|автосервиз|почистване",
     ("foreman", "bold", "depot", "ledger")),
    (r"restaurant|cafe|bistro|baker|hotel|guest|b&b|inn|farm|winer|brewer|florist|wedding|ресторант|кафе|хотел|къща за гости|пекарн",
     ("terra", "gazette", "atelier", "bold")),
    (r"law|solicitor|notary|barrister|account|tax|insur|financ|surveyor|estate agent|адвокат|нотариус|счетовод|застрах",
     ("gazette", "ledger", "studio", "nordic")),
    (r"dent|clinic|doctor|medic|physio|chiro|optic|vet|therap|pharm|стоматолог|зъболекар|клиника|лекар|ветеринар",
     ("atelier", "nordic", "studio", "ledger")),
    (r"beaut|salon|hair|barber|spa|massage|nail|yoga|pilates|фризьор|салон|козметик", ("atelier", "nordic", "bold", "terra")),
    (r"architect|design|photograph|studio|gallery|agency|архитект|дизайн|фото", ("nordic", "gazette", "studio", "bold")),
)
ANY = ("studio", "nordic", "ledger", "bold", "gazette")


def pool(trade: str) -> tuple[str, ...]:
    text = f" {trade.lower()} "
    return next((looks for pattern, looks in POOLS if re.search(pattern, text)), ANY)


def choose(trade: str, domain: str, asked: str = "", previous: str = "") -> str:
    """The look for this business. `asked` is a look's name, or "next" / "another" to move on from `previous`."""
    asked = (asked or "").strip().lower()
    if asked in LOOKS:
        return asked
    looks = pool(trade)
    if asked in ("next", "another", "different", "other") and previous:
        every = list(looks) + [l for l in LOOKS if l not in looks]
        return every[(every.index(previous) + 1) % len(every)] if previous in every else every[0]
    return looks[zlib.crc32(domain.encode("utf-8")) % len(looks)]


def tokens(name: str, cyrillic: bool) -> dict:
    """A look's settings for one site. In Cyrillic two things change: Jost and Cormorant draw л and д as triangles,
    which reads as a mistake to most Bulgarian readers, so those looks take a conventional typeface; and a word in
    italics turns into handwriting shapes (т like m, и like u), so nothing is set in italics."""
    k = dict(LOOKS[name])
    if cyrillic:
        k.update(k.get("cyrillic", {}), emph=False)
        if k["quote"] == "plain":
            k["quote"] = "upright"
    k.pop("cyrillic", None)
    for name_, default in (("top", "bar"), ("fx", "lift"), ("topline", False), ("foot_word", False)):
        k.setdefault(name_, default)
    return dict(k, head_stack=stack(k["head"]), body_stack=stack(k["body"]))


DARK_OPENINGS = ("diagonal", "full", "slides", "glass", "glow", "stage")


def hero(look: dict, photos: list[dict], key: str = "") -> str:
    """The opening this look uses, given the photographs there are to lead with. With a `key` (the business's
    address) the choice is among all the openings that fit; without, it is the first that fits."""
    wide = [p for p in photos if p["w"] >= p["h"] * 1.1]
    big = [p for p in wide if p["w"] >= 1300]

    def fits(kind: str) -> bool:
        if kind in ("full", "glass"):
            return bool(big)
        if kind == "slides":
            return len(big) >= 2
        if kind == "duo":
            return len(photos) >= 2
        if kind == "collage":
            return len(photos) >= 3
        if kind in ("frame", "half"):
            return bool(wide)
        if kind in ("type", "glow"):
            return not wide                                # the plain openings are for when there is nothing to show
        return True
    can = [kind for kind in look["hero"] if fits(kind)] or ["type"]
    return can[zlib.crc32(key.encode("utf-8")) % len(can)] if key else can[0]


def faces(look: dict) -> list[dict]:
    """The font files this look needs, for the stylesheet and for copying next to the page."""
    out = []
    for family in dict.fromkeys((look["head"], look["body"])):
        prefix, cuts = FONTS[family]
        out += [{"family": family, "file": prefix, "weight": w, "style": s} for w, s in cuts]
    return out


def stack(family: str) -> str:
    generic = 'Georgia,"Times New Roman",serif' if family in SERIF else 'system-ui,-apple-system,"Segoe UI",Roboto,sans-serif'
    return f'"{family}",{generic}'
