"""Turn a business's own website into a redesigned one: every page of theirs, in a better design.

The design is not generated: it is one of three hand-built art directions (`templates/`), coloured from the
business's own brand colour and filled with its own words and photos. That is what makes the result dependable
on a small local model. The inner pages never pass through the model at all (`pages.py`). On the home page the
model may tighten the headline and summaries, and it is not trusted: a sentence with a number the site never
stated, in the wrong language (Russian on a Bulgarian site), or made of words the site does not use is thrown
away and the site's own text is used.
"""
from __future__ import annotations

import colorsys
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup, escape

from .. import config, llm
from . import HERE, looks, pages, pictures, stock, sections

ENV = Environment(loader=FileSystemLoader(str(HERE / "templates")), autoescape=select_autoescape(["html"]),
                  trim_blocks=True, lstrip_blocks=True)



def _emph(text, n: int = 2):
    """Set the last words of a headline in italics (the editorial theme's one flourish)."""
    words = str(text).split()
    if len(words) < 4:
        return escape(text)
    return Markup(f"{escape(' '.join(words[:-n]))} <em>{escape(' '.join(words[-n:]))}</em>")


ENV.filters["emph"] = _emph

FRAMEWORK_BLUES = {"#0088cc", "#337ab7", "#428bca", "#007bff", "#0d6efd", "#0073aa", "#1e73be"}   # Bootstrap, WordPress
FALLBACK_HUE = {"foreman": "#e2591b", "depot": "#d9480f", "bold": "#5b3df5", "atelier": "#1f6f6a", "nordic": "#3d6b5c",
                "studio": "#2f5bea", "gazette": "#7a2e2e", "ledger": "#1f4f8f", "terra": "#a4532a"}

LABELS = {
    "en": {"prev": "Previous", "next": "Next", "to_top": "Back to the top", "read_more": "Read more", "prices": "Prices",
           "explore": "Everything on this site", "also": "Also on this site", "services": "Services", "services_title": "What we do", "all_services": "All services", "about": "About",
           "about_title": "About us", "more_about": "More about us", "gallery": "Our work", "see_all": "See more",
           "reviews": "Reviews", "reviews_title": "What our customers say", "contact": "Contact",
           "contact_title": "Get in touch", "write_us": "Send us a message", "call": "Call", "call_us": "Call us",
           "phone": "Phone", "email": "Email", "address": "Address", "hours": "Opening hours",
           "directions": "Get directions", "on_map": "Find us on the map", "form_name": "Your name", "form_contact": "Phone or email",
           "form_msg": "How can we help?", "form_send": "Send enquiry", "see_services": "See our services", "stock": "Placeholder photographs:",
           "made": "Some pictures are illustrations generated for this proposal, not photographs of the business.",
           "rated": "Rated", "reviews_n": "reviews", "home": "Home", "menu": "Menu", "skip": "Skip to the content",
           "you_are_here": "You are here",
           "concept": "Concept redesign. This is a design proposal, not the live website."},
    "bg": {"prev": "Назад", "next": "Напред", "to_top": "Към началото", "read_more": "Научете повече", "prices": "Цени",
           "explore": "Всичко в сайта", "also": "Още от сайта", "services": "Услуги", "services_title": "Какво предлагаме", "all_services": "Всички услуги", "about": "За нас",
           "about_title": "За нас", "more_about": "Повече за нас", "gallery": "Нашата работа", "see_all": "Вижте още",
           "reviews": "Отзиви", "reviews_title": "Какво казват клиентите", "contact": "Контакти",
           "contact_title": "Свържете се с нас", "write_us": "Пишете ни", "call": "Обадете се",
           "call_us": "Обадете ни се", "phone": "Телефон", "email": "Имейл", "address": "Адрес",
           "hours": "Работно време", "directions": "Вижте на картата", "on_map": "Намерете ни на картата", "form_name": "Вашето име",
           "form_contact": "Телефон или имейл", "form_msg": "С какво можем да помогнем?",
           "form_send": "Изпратете запитване", "see_services": "Вижте услугите", "stock": "Примерни снимки:",
           "made": "Някои изображения са илюстрации, генерирани за това предложение, а не снимки на фирмата.", "rated": "Оценка",
           "reviews_n": "отзива", "home": "Начало", "menu": "Меню", "skip": "Към съдържанието",
           "you_are_here": "Намирате се тук",
           "concept": "Концепция за нов дизайн. Това е предложение, а не действащият сайт."},
}


# ---- colour --------------------------------------------------------------------------------

def _rgb(text: str) -> tuple[int, int, int] | None:
    text = (text or "").strip()
    m = re.match(r"#([0-9a-f]{6})$", text, re.I) or re.match(r"#([0-9a-f]{3})$", text, re.I)
    if m:
        h = m.group(1)
        h = "".join(c * 2 for c in h) if len(h) == 3 else h
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    m = re.match(r"rgba?\(([^)]+)\)", text)
    if not m:
        return None
    p = [float(x) for x in re.split(r"[ ,/]+", m.group(1).strip()) if x][:4]
    if len(p) < 3 or (len(p) == 4 and p[3] < 0.6):
        return None
    return int(p[0]), int(p[1]), int(p[2])


def _hex(c) -> str:
    return "#%02x%02x%02x" % tuple(max(0, min(255, round(v))) for v in c)


def _hls(c):
    return colorsys.rgb_to_hls(c[0] / 255, c[1] / 255, c[2] / 255)


def _from_hls(h, l, s):
    return tuple(v * 255 for v in colorsys.hls_to_rgb(h % 1, max(0, min(1, l)), max(0, min(1, s))))


def _lum(c) -> float:
    r, g, b = [(v / 255 / 12.92) if v / 255 <= 0.03928 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in c]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a, b) -> float:
    la, lb = _lum(a), _lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _toward(c, bg, want: float, darker: bool):
    """Move a colour's lightness until it reads on `bg` at the wanted contrast (keeps the hue)."""
    h, l, s = _hls(c)
    for _ in range(60):
        if contrast(_from_hls(h, l, s), bg) >= want:
            break
        l += -0.015 if darker else 0.015
    return _from_hls(h, l, s)


def brand_colour(content: dict, out: Path, theme: str) -> tuple[str, str]:
    """The business's own main colour and where it came from: 'site', 'logo' or 'default'."""
    def css(roles_out: tuple) -> str | None:
        buckets: dict[int, list] = {}
        for item in content.get("colors", []):
            c = _rgb(item["c"])
            if not c or item["role"] in roles_out or _hex(c) in FRAMEWORK_BLUES:
                continue
            h, l, s = _hls(c)
            if s < 0.28 or not 0.14 <= l <= 0.8:           # greys, near-black and near-white are not a brand colour
                continue
            b = buckets.setdefault(round(h * 24) % 24, [0.0, {}])
            b[0] += item["w"]
            b[1][c] = b[1].get(c, 0) + item["w"]
        if not buckets:
            return None
        best = max(buckets.values(), key=lambda b: b[0])[1]
        return _hex(max(best, key=best.get))

    painted = css(("text", "border"))                      # what they fill buttons, bars and banners with
    if painted:
        return painted, "site"
    # Sites that draw their header as pictures have no colour in their CSS: read it off the logo, then off the
    # top of the page as a visitor sees it.
    for source, path, box, floor, vivid in (("logo", out / "redesign" / "assets" / "logo.png", None, 0.04, 0.25),
                                            ("screenshot", out / "before-desktop.jpg", (0, 0, 1440, 420), 0.012, 0.45)):
        try:
            from PIL import Image
            im = Image.open(path).convert("RGBA")
            im = im.crop(box) if box else im
            im.thumbnail((160, 160))
            pixels = list(im.getdata())
            tally: dict[tuple, int] = {}
            for r, g, b, a in pixels:
                h, l, s = _hls((r, g, b))
                if a > 200 and s >= vivid and 0.2 <= l <= 0.62:
                    key = (r // 20 * 20 + 10, g // 20 * 20 + 10, b // 20 * 20 + 10)
                    tally[key] = tally.get(key, 0) + 1
            if tally and max(tally.values()) > len(pixels) * floor:
                return _hex(max(tally, key=tally.get)), source
        except Exception:  # noqa: BLE001
            pass
        if source == "logo":                               # after the logo, before the screenshot: their link colour
            linked = css(())
            if linked:
                return linked, "site"
    return FALLBACK_HUE[theme], "default"


def palette(brand: str) -> dict:
    """Every colour the page uses, derived from one brand colour and checked for readable contrast."""
    c = _rgb(brand)
    h, l, s = _hls(c)
    ink = _from_hls(h, 0.09, min(s, 0.3))
    paper = _from_hls(h, 0.975, min(s, 0.22))
    dark = _from_hls(h, 0.085, min(s, 0.35))
    white = (255, 255, 255)
    if contrast(c, ink) >= 8:                              # a light brand colour (yellow, lime): dark text on it
        accent, on_accent = c, ink
    else:
        accent, on_accent = _toward(c, white, 4.6, darker=True), white
    return {
        "brand": brand, "accent": _hex(accent), "on_accent": _hex(on_accent),
        "accent_text": _hex(_toward(c, paper, 5.2, darker=True)),
        "accent_on_dark": _hex(_toward(c, dark, 5.5, darker=False)),
        "tint": _hex(_from_hls(h, 0.94, min(s, 0.5))), "tint_2": _hex(_from_hls(h, 0.9, min(s, 0.45))),
        "ink": _hex(ink), "ink_2": _hex(_from_hls(h, 0.34, min(s, 0.14))), "paper": _hex(paper),
        "line": _hex(_from_hls(h, 0.88, min(s, 0.16))), "dark": _hex(dark),
        "dark_2": _hex(_from_hls(h, 0.14, min(s, 0.3))), "on_dark": _hex(_from_hls(h, 0.95, min(s, 0.15))),
        "on_dark_2": _hex(_from_hls(h, 0.72, min(s, 0.12))), "dark_line": _hex(_from_hls(h, 0.22, min(s, 0.25))),
    }


def pick_theme(trade: str, domain: str = "", asked: str = "", previous: str = "") -> str:
    """The look (orion/agency/looks.py) for this business; config can force one for every site."""
    forced = config.get("leads.redesign.theme")
    return forced if forced in looks.LOOKS and not asked else looks.choose(trade, domain, asked, previous)


# ---- copy ----------------------------------------------------------------------------------

# Words and letters Russian has and Bulgarian does not. The local model slips into Russian when asked for Bulgarian
# ("О нас" for "За нас"); any text that does is thrown away and the business's own words are used.
RUSSIAN = re.compile(r"[ыэё]|\b(что|это|этот|эта|для|чтобы|если|есть|мы|вы|они|о нас|также|только|очень|более|работаем|"
                     r"являемся|предоставляем|предлагаем|свяжитесь|можно|нужно|где|когда|уже|быть|наша компания)\b", re.I)


def _clean(text, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip().strip('"“”').replace("—", ", ").replace(" ,", ",")
    text = re.sub(r"[*_#`]+", "", text)
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def _grounded(text: str, source: str) -> bool:
    """False when the text states a number the site never did (years, prices, counts, ratings)."""
    return all(n in source for n in re.findall(r"\d+(?:[.,]\d+)?", text))


def _right_language(text: str, lang: str) -> bool:
    """False for Russian on a Bulgarian site, and for the wrong alphabet on any site."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return True
    cyrillic = sum("а" <= c.lower() <= "я" or c in "ѝЍ" for c in letters) / len(letters)
    if lang == "bg":
        return cyrillic > 0.6 and not RUSSIAN.search(text)
    return cyrillic < 0.2 if lang in ("en", "de", "fr", "es", "it", "nl", "pt", "ro", "tr", "pl") else True


def _supported(text: str, source: str, need: float = 0.5) -> bool:
    """False when most of the text's own words appear nowhere on the site: it was made up, not rewritten."""
    words = [w for w in re.findall(r"[^\W\d_]{5,}", text.lower())]
    if not words:
        return True
    low = source.lower()
    return sum(w[:5] in low for w in words) / len(words) >= need


def _ok(text: str, source: str, lang: str, need: float = 0.5) -> bool:
    return _grounded(text, source) and _right_language(text, lang) and _supported(text, source, need)


def business_name(content: dict, fallback: str = "") -> str:
    cand = content.get("siteName") or ""
    if re.fullmatch(r"[a-z0-9]+(?:[-_.][a-z0-9]+)+", cand):          # a site builder's slug, not a name
        cand = re.sub(r"[-_]", " ", cand).title()
    if not cand:
        parts = [p.strip() for p in re.split(r"\s+[|\-–—:·•]\s+", content.get("title") or "") if p.strip()]
        generic = re.compile(r"^(home|welcome|homepage|начало)$", re.I)
        parts = [p for p in parts if not generic.match(p)]
        cand = min(parts, key=len) if parts else ""
    # "Repairs in Sofia at good prices" is what the page says it sells, not what the business is called. Its logo's
    # description, or failing that its own address on the web, names it better.
    if len(cand.split()) >= 4 and SLOGAN.search(cand) and not re.search(r"\b(ltd|llp|plc|оод|еоод|ад)\b|&", cand, re.I):
        alt = ((content.get("logo") or {}).get("alt") or "").strip()
        stem = re.sub(r"\.(?:co\.uk|com|net|org|bg|eu|info|biz|uk|de)$", "", content.get("domain", ""))
        cand = alt if 2 < len(alt) <= 40 and not re.search(r"logo|лого", alt, re.I) else re.sub(r"[-_.]+", " ", stem).title()
    if len(cand) > 40:                                     # "Chartered accountants from Smith & Co Ltd, Leeds"
        cand = re.split(r"\s+(?:from|by|at)\s+", cand)[-1].split(",")[0]
    return (cand or fallback or content.get("domain", "")).strip()[:60]


SLOGAN = re.compile(r"\b(в|на|за|от|във|in|for|at|near|best|cheap|prices?|цени|евтин\w*|добри|качествен\w*)\b", re.I)
# A line of contact details, however long, is not a sentence about the business.
CONTACT_LINE = re.compile(r"\b(адрес|address|тел\.?|телефон|phone|tel\.?|e-?mail|имейл|работно време|opening hours)\s*\d*\s*:", re.I)


def says_something(text: str) -> bool:
    """Prose about the business: not its addresses, phone numbers or hours set out in a row."""
    digits = sum(c.isdigit() for c in text)
    return bool(text) and not CONTACT_LINE.search(text) and digits <= max(6, len(text) * 0.12)


NOT_A_SERVICE = re.compile(r"review|testimonial|patient|client|customer|career|job|faq|question|news|blog|gallery|price|fee|"
                           r"term|polic|team|staff|отзив|мнения|кариер|цени|екип|въпрос|галерия", re.I)


def home_services(content: dict, inner: list[dict]) -> list[dict]:
    """What the business offers, as its own site presents it: {heading, text, photo, file}.

    In order of trust: the headings of its services page, its own pages for single services, the cards on its
    home page, the best list. The model never adds to this list.
    """
    out, seen = [], set()
    # A heading that is a page's own name is that page: the service links there. One that is only a section label
    # ("What we do", "Services") is not one of the things they do.
    own = {t.lower(): pg["file"] for pg in inner if pg["kind"] in ("services", "page") for t in (pg["label"], pg["title"])}
    titles = {v.lower() for v in LABELS["en"].values()} | {v.lower() for v in LABELS["bg"].values()} | {"what we do", "our services", "нашите услуги"}

    def add(heading: str, text: str = "", photo: dict | None = None, file: str = "", own_page: bool = False) -> None:
        heading = _clean(pages.tidy(heading), 60)
        key = heading.lower()
        if key in titles and not own_page:
            return
        file = own.get(key, file)
        if len(heading) < 3 or key in seen or re.search(
                r"^(contact|about|testimonial|review|follow|news|blog|quick links|контакт|за нас|новини)", key):
            return
        seen.add(key)
        out.append({"heading": heading, "text": _clean(text, 150), "photo": photo, "file": file})

    for pg in inner:
        if pg["kind"] == "services":
            for sec in pg["sections"]:
                for tile in sec.get("tiles") or []:
                    add(tile["heading"], "", tile["photo"] if pages.usable(tile["photo"]) else None, pg["file"])
                if sec["heading"] and sec["heading"].lower() != pg["label"].lower():
                    add(sec["heading"], pages._lead(sec["paras"][0], 150) if sec["paras"] else "",
                        next((i for i in sec["images"] if pages.usable(i)), None), pg["file"])
    # A service is named in a few words. When the services page's headings are slogans ("Don't get penalised for
    # failing to file your returns on time!"), the menu names the services better: one page each.
    named = [s for s in out if len(s["heading"].split()) <= 5 and not re.search(r"[!?…]$", s["heading"])]
    own_page = [pg for pg in inner if pg["kind"] in ("services", "page") and not NOT_A_SERVICE.search(pg["label"])]
    several = sum(pg["kind"] == "services" for pg in inner) >= 2          # each service already has its own page
    if (several or len(named) < max(2, len(out) - 1)) and len(own_page) >= 2:
        out, seen = [], set()
        for pg in own_page:
            add(pg["label"], pg["lead"], pg["photo"], pg["file"], own_page=True)
    else:
        out = named if len(named) >= 2 else out
    if len(out) < 2:
        for c in content.get("cards", []):
            add(c["title"], c["text"])
    if len(out) < 2:
        lists = sorted(content.get("lists", []), key=lambda l: (not re.search(
            r"service|what we|treatment|offer|speciali|услуг|предлага|дейност", l["heading"], re.I), -len(l["items"])))
        for item in (lists[0]["items"] if lists else []):
            add(item)
    return out[:6]


def facts_sheet(content: dict, inner: list[dict], name: str, niche: str, location: str) -> str:
    """What the site says, for the model to rewrite from. The pages that describe the business come first."""
    lines = [f"Business: {name}", f"Type: {niche or 'local business'}", f"Area: {content.get('address') or location}"]
    for t in content.get("footerText", [])[:1]:
        lines.append("In their own words: " + t[:400])
    for sec in pages.sections(content.get("flow", []))[:6]:
        lines.append(f"[home] {sec['heading']}: {' '.join(sec['paras'])[:360]}")
    for pg in sorted(inner, key=lambda p: ("about", "services", "page").index(p["kind"]) if p["kind"] in ("about", "services", "page") else 9):
        if pg["lead"]:
            lines.append(f"[{pg['label']}] {pg['lead']}")
        for sec in pg["sections"][:6]:
            body = " ".join(sec["paras"])[:360] or "; ".join(r for rows in sec["lists"] for r in rows)[:300]
            if sec["heading"] or body:
                lines.append(f"[{pg['label']}] {sec['heading']}: {body}")
    return "\n".join(lines)[:6000]


def write_copy(content: dict, inner: list[dict], services: list[dict], name: str, niche: str, location: str,
               lang: str, labels: dict) -> tuple[dict, str]:
    """The home page's words. Returns (copy, 'model' | 'site text').

    Starts from the business's own sentences. The model may then improve the headline, the summaries and one
    line per service, and each thing it writes is kept only if it states no new number, is in the right
    language and is made of words the site itself uses.
    """
    sheet = facts_sheet(content, inner, name, niche, location)
    about = next((p for p in inner if p["kind"] == "about"), None)
    flows = [content.get("flow", [])] + [next((x["flow"] for x in content.get("site", []) if x["url"] == p["source"]), []) for p in inner]
    headings = [pages.tidy(b["text"]) for f in flows for b in f if b["t"] == "h" and b["level"] <= 3 and len(b["text"].split()) >= 3]
    paras = [b["text"] for f in flows for b in f if b["t"] == "p" and len(b["text"]) > 60 and says_something(b["text"])]
    own = pages.MORE.sub("", next((t for t in content.get("footerText") or [] if says_something(t)), ""))
    base = {
        "headline": _clean(headings[0], 90) if headings else name,
        "subhead": _clean(pages._lead(own or (about or {}).get("lead") or (paras[0] if paras else ""), 200), 210),
        "about_title": "", "about_text": _clean(pages._lead((about or {}).get("lead") or own or (max(paras, key=len) if paras else ""), 520), 540),
        "reasons": [], "cta_title": "", "cta_text": "",
    }
    told = len(sheet) - len("\n".join(sheet.split("\n")[:3]))
    if told < 250:                                         # next to nothing to rewrite: do not let the model fill the gap
        return base, "site text"
    language = {"bg": "Bulgarian (български език). Never use Russian words or Russian spellings",
                "en": "British English"}.get(lang, f"the language of the facts below (code {lang})")
    system = (
        "You are a senior copywriter for small business websites. You rewrite a business's own website text so it is "
        "clear, warm and specific. You never invent anything: no numbers, years, prices, awards, guarantees, reviews, "
        "staff names or services that are not in the facts. No hype words (leading, premier, world-class, best), no "
        "exclamation marks, no emojis, no dashes. Short plain sentences a customer would trust. "
        f"Write in {language}. Reply with one JSON object only.")
    titles = [s["heading"] for s in services]
    prompt = (
        f"FACTS FROM THEIR CURRENT WEBSITE\n{sheet}\n\n"
        "Write the copy for their new home page as JSON with exactly these keys:\n"
        '"headline": 4 to 9 words, what they do for a customer, no business name\n'
        '"subhead": one or two sentences, at most 30 words, what they do and for whom\n'
        '"about_title": 3 to 7 words\n'
        '"about_text": 40 to 75 words about the business, from the facts only\n'
        '"reasons": a list of 3 objects {"title", "text"}: reasons to choose them that the facts state; title 2 to 4 '
        "words, text at most 16 words\n"
        '"cta_title": 3 to 7 words inviting the customer to get in touch\n'
        '"cta_text": one sentence, at most 20 words\n'
        + (f'"service_texts": a list of {len(titles)} strings, one for each of these services in this order: '
           f'{json.dumps(titles, ensure_ascii=False)}. Each is one sentence of at most 18 words saying what the facts '
           "say about that service, or an empty string when the facts say nothing about it" if titles else ""))
    try:
        r = llm.chat(model=config.get("leads.writer_model") or llm.model(), think=False, format="json",
                     keep_alive=config.get("llm.keep_alive", "30m"), request_timeout_s=240,
                     messages=[{"role": "system", "content": system}, {"role": "user", "content": prompt}],
                     # The chat model's own context size: another size makes Ollama reload the model, and the
                     # conversation waits (measured: a spoken reply timed out behind that reload).
                     options=llm.options(temperature=0.5))
        data = json.loads(r.message.content or "{}")
    except Exception:  # noqa: BLE001  (no model, bad JSON, timeout: the site's own words still make a page)
        return base, "site text"
    source = sheet + " " + json.dumps(content.get("hours", []), ensure_ascii=False) + " " + " ".join(content.get("phones", []))
    # A 12B model writes sound English. In other languages its short phrases are fine and its sentences are not
    # (Bulgarian came out with Russian words and dropped conjunctions), so there it only supplies the short ones
    # and every sentence on the page stays the business's own.
    short = lang != "en" and not config.get("leads.redesign.model_sentences", False)
    used = 0
    for key, limit, need in (("headline", 90, 0.5), ("subhead", 210, 0.5), ("about_title", 60, 0.34), ("about_text", 560, 0.6),
                             ("cta_title", 60, 0), ("cta_text", 170, 0)):
        value = _clean(data.get(key), limit)
        if short and key in ("subhead", "about_text", "cta_text"):
            continue
        if len(value) >= 3 and _ok(value, source, lang, need):
            base[key] = value
            used += 1
    if short:
        base["cta_title"] = base["cta_title"] or labels["contact_title"]
        return base, ("model" if used >= 2 else "site text")
    for row in (data.get("reasons") or [])[:3]:
        if isinstance(row, dict):
            title, text = _clean(row.get("title"), 40), _clean(row.get("text"), 130)
            if len(title) >= 3 and _ok(f"{title} {text}", source, lang, 0.6):
                base["reasons"].append({"heading": title, "text": text})
    texts = data.get("service_texts") if isinstance(data.get("service_texts"), list) else []
    for service, text in zip(services, texts):
        text = _clean(text, 170)
        if not service["text"] and len(text) > 12 and _ok(text, source, lang, 0.6):
            service["text"] = text
    base["cta_title"] = base["cta_title"] or labels["contact_title"]
    return base, ("model" if used >= 3 else "site text")


# ---- the site ------------------------------------------------------------------------------

def _smaller(target: Path, photos: list[dict], width: int = 900) -> dict:
    """A copy 900 px wide of every photograph more than 1400 px wide, for the places a picture is shown small:
    {"assets/photo-3.jpg": "assets/photo-3-s.jpg"}. The original stays for the places it is shown large."""
    out = {}
    for ph in photos:
        src = target / ph["file"]
        if ph["w"] <= 1400 or not src.is_file() or src.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            continue
        small = src.with_name(f"{src.stem}-s.jpg")
        try:
            if not small.exists() or small.stat().st_mtime < src.stat().st_mtime:
                from PIL import Image
                im = Image.open(src).convert("RGB")
                im.thumbnail((width, width * 3))
                im.save(small, quality=82, optimize=True, progressive=True)
            out[ph["file"]] = f"assets/{small.name}"
        except Exception:  # noqa: BLE001  (a picture PIL cannot read is simply served as it is)
            continue
    return out


def _icon(letter: str, shades: dict) -> str:
    """A tab icon: the business's initial on its own colour, as an address the page carries inside itself."""
    from urllib.parse import quote
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="{shades["accent"]}"/>'
           f'<text x="32" y="45" font-family="Arial,Helvetica,sans-serif" font-size="38" font-weight="700" text-anchor="middle" '
           f'fill="{shades["on_accent"]}">{escape(letter)}</text></svg>')
    return "data:image/svg+xml," + quote(svg)


def _schema(site: dict, content: dict) -> str:
    """The business's own details as schema.org LocalBusiness. Only what the site states; nothing is filled in."""
    data = {"@context": "https://schema.org", "@type": "LocalBusiness", "name": site["name"], "url": content.get("url") or ""}
    if site["phone"]:
        data["telephone"] = site["phone"]
    if site["email"]:
        data["email"] = site["email"]
    if site["address"]:
        data["address"] = site["address"]
    if site["hours"]:
        data["openingHours"] = site["hours"]
    rating = site.get("rating") or {}
    if rating.get("value") and rating.get("count"):
        data["aggregateRating"] = {"@type": "AggregateRating", "ratingValue": rating["value"], "reviewCount": rating["count"]}
    return json.dumps(data, ensure_ascii=False).replace("</", "<\\/")


def _tel(phone: str) -> str:
    return re.sub(r"[^\d+]", "", phone or "")


def _same_script(text: str, lang: str) -> bool:
    return _right_language(text, lang) if lang == "bg" else not re.search(r"[а-яА-Я]", text)


def build(audit: dict, out: Path, niche: str = "", location: str = "", lead_name: str = "", look: str = "",
          say=lambda text: None, also=None, ctx=None) -> dict:
    """Write the whole site into out/redesign: index.html, one page for each page of theirs, contact, assets.

    Returns what was decided (theme, colour, where the copy came from, the pages).
    """
    content = audit["content"]
    lang = "bg" if content.get("cyrillic") or content.get("lang") == "bg" else (content.get("lang") or "en")
    labels = dict(LABELS["en"], **LABELS.get(lang, {}))
    name = lead_name or business_name(content)          # the lead's name is the map listing's when there is one
    # Asked for by address alone ("redesign example.co.uk") there is no trade: read it off the site's own title and menu.
    trade = niche or " ".join([content.get("title", "")] + [l["label"] for l in content.get("navLinks", [])[:8]])
    try:
        before = json.loads((out / "redesign.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = {}
    previous = before.get("theme", "")
    # "3d" and "flat" are about the opening, not the look: the site keeps the look it has.
    models = sorted((out / "models").glob("*.glb"), key=lambda f: f.stat().st_mtime, reverse=True)
    stage = bool(models) and (look == "3d" or (before.get("hero") == "stage" and look != "flat"))
    if look in ("3d", "flat"):
        look = previous
    theme = pick_theme(trade, content.get("domain", ""), look, previous)
    k = looks.tokens(theme, bool(content.get("cyrillic")) or lang in ("bg", "ru", "uk", "sr", "mk"))
    brand, colour_from = brand_colour(content, out, theme)
    content["address"] = pages.find_address(content)
    inner = pages.build(content, labels)
    services = home_services(content, inner)
    copy, copy_from = write_copy(content, inner, services, name, niche, location, lang, labels)

    # Photographs for the home page: one to lead, one beside the about text, the rest as their work. None twice.
    def saved(imgs: list[dict]) -> list[dict]:
        return [p for p in (pages.photo(content, i) for i in imgs) if p]
    pool = saved([b for b in content.get("flow", []) if b["t"] == "img"]) + saved(content.get("images", []))
    by_kind = {p["kind"]: p for p in reversed(inner)}
    rest = [i for pg in inner for i in ([pg["photo"]] if pg["photo"] else [])
            + [i for s in pg["sections"] for i in s["images"] + [t["photo"] for t in s.get("tiles") or []]]]
    every, taken = [], set()
    for i in pool + rest:
        if i["file"] not in taken:
            taken.add(i["file"])
            every.append(i)
    good = [i for i in every if pages.usable(i) and i["w"] >= i["h"] * 1.1]
    # A very wide banner loses half of itself in the hero's frame (one came out reading "axes"): prefer photo shapes.
    shaped = sorted(good, key=lambda i: (not 1.15 <= i["w"] / i["h"] <= 1.95, i["w"] < 1000))
    about_page = by_kind.get("about")
    # Where they have nothing to lead with, or nothing for the about text: free placeholder photographs, chosen by
    # the local model, credited in the footer, never shown as their own premises, people or work.
    for old in (out / "redesign" / "assets").glob("stock-*.jpg"):
        old.unlink()
    placeholders = []
    want = (not shaped) + (len(good) < 2 and not (about_page and about_page["photo"]))
    if want and stock.enabled():
        try:
            placeholders = stock.find(name, niche or trade[:60], [x["heading"] for x in services], out / "redesign" / "assets", want, say)
        except Exception:  # noqa: BLE001  (no network, no model: the site is built without them)
            placeholders = []
    lead = shaped + placeholders
    domain = content.get("domain", "")
    hero_kind = "stage" if stage else looks.hero(k, lead, domain or name)
    hero = lead[0] if lead and hero_kind not in ("type", "stage", "glow") else None
    hero2 = lead[1] if hero_kind in ("duo", "collage") else None
    hero3 = lead[2] if hero_kind == "collage" else None
    turns = [i for i in lead if i["w"] >= 1300][:4] if hero_kind == "slides" else []
    used = {i["file"] for i in (hero, hero2, hero3, *turns) if i}
    used |= {s["photo"]["file"] for s in services if s["photo"]}
    about_photo = next((i for i in ([about_page["photo"]] if about_page and about_page["photo"] else []) + good + placeholders
                        if i and i["file"] not in used and pages.usable(i)), None)
    used |= {about_photo["file"]} if about_photo else set()
    gallery_page = by_kind.get("gallery")
    work = [i for i in (saved([i for s in gallery_page["sections"] for i in s["images"]]) if gallery_page else [])
            + [i for i in every if pages.usable(i) and i["h"] <= i["w"] * 1.15] if i["file"] not in used]
    work = list({i["file"]: i for i in work}.values())
    work = work[:6] if len(work) >= 6 else work[:3]        # one large and two beside it, or that plus a row of three

    phone = (content.get("phones") or [""])[0]
    logo = content.get("logo") or {}
    place = content["address"] or (location if location and _same_script(location, lang) else "")
    contact = next(p for p in inner if p["kind"] == "contact")
    menu = [p for p in inner if p["kind"] != "contact"][:5] + [contact]
    pics = len(services) >= 2 and all(s["photo"] for s in services)
    site = {
        "lang": lang, "theme": theme, "k": k, "hero_kind": hero_kind, "hero2": hero2, "hero3": hero3, "hero_turns": turns,
        # "slides" and "glass" are the full-screen photograph with something added, so they wear its class too.
        "hero_classes": f"hero-{hero_kind}" + (" hero-full" if hero_kind in ("slides", "glass") else ""),
        "name": name, "labels": labels,
        "t": copy, "services": services,
        "credits": list({c["by"] + c["provider"]: c for c in (i["stock"] for i in (hero, hero2, about_photo) if i and i.get("stock"))}.values()),
        # A long headline, or one long word (German and Bulgarian have many), is set a size smaller so it fits.
        "long_headline": len(copy["headline"]) > 52 or max(len(w) for w in copy["headline"].split() or [""]) > 12,
        "services_pics": pics, "logo": logo.get("file"),
        # A mascot or emblem on its own does not say who they are: keep the name beside it.
        "logo_with_name": logo.get("w", 0) < logo.get("h", 1) * 1.7,
        # A white logo needs a dark header; a dark logo, or one on its own white box, needs a light one.
        "header_dark": bool(logo.get("light")) if logo.get("file") else k["dark_top"],
        "hero": hero, "about_photo": about_photo, "gallery": work if len(work) >= 3 else [],
        "quotes": content.get("quotes", [])[:3], "phone": phone, "tel": _tel(phone),
        "email": (content.get("emails") or [""])[0], "address": content["address"], "place": pages._lead(place, 70),
        "hours": content.get("hours", [])[:7], "rating": content.get("rating"), "year": datetime.now().year,
        "monogram": (re.sub(r"[^\w]", "", name) or "•")[0].upper(),
        "blurb": _clean(pages.MORE.sub("", (content.get("footerText") or [copy["subhead"]])[0]), 260),
        "nav": [{"file": p["file"], "label": p["label"]} for p in menu],
        "all_pages": [{"file": p["file"], "label": p["label"]} for p in inner],
        "contact_file": contact["file"], "about_file": about_page["file"] if about_page else "",
        "services_file": by_kind["services"]["file"] if "services" in by_kind else "",
        "gallery_file": gallery_page["file"] if gallery_page else "",
        "prepared_by": config.get("leads.business.name") or "",
    }
    shades = palette(brand)
    # The home page's own content, kept. Their account of themselves is theirs when the front page has one; the
    # photograph chosen for it then goes beside the first of their own sections that has no picture.
    own = pages.home_sections(content, services, used - ({about_photo["file"]} if about_photo else set()))
    own = [s for s in own if not (about_photo and len(s["images"]) == 1 and s["images"][0]["file"] == about_photo["file"] and not s["paras"])]
    told = sum(len(p.split()) for s in own for p in s["paras"])
    if told >= 60 and about_photo and not any(i["file"] == about_photo["file"] for s in own for i in s["images"]):
        first = next((s for s in own if s["paras"] and not s["images"]), None)
        if first:
            first["images"] = [about_photo]
    # Text sections that have no picture of their own are given one, found or made (pictures.py): placeholders,
    # credited in the footer like the photograph that leads the site.
    extra = pictures.fill(out, [("index.html", own)] + [(pg["file"], pg["sections"]) for pg in inner if pg["kind"] != "contact"],
                          sections.loose, name, niche or trade[:60], say, ctx)
    site["credits"] = list({c["by"] + c["provider"]: c for c in site["credits"] + [p["stock"] for p in extra if p.get("stock")]}.values())
    site["made"] = sum(bool(p.get("made")) for p in extra)
    site["home"] = sections.front(site, content, inner, theme, domain, labels, k["svc"], k["about"], hero_kind in looks.DARK_OPENINGS,
                                  own=own, keep_about=told < 60)
    contact_page = {"type": "contact", "heading": "", "items": []}
    site["contact_design"] = sections.choose(contact_page, theme, domain + "|contact")
    # What a browser tab, a shared link and a search engine read: an icon in their colour, a picture for the link,
    # and their name, phone, address and hours in the form search engines take local businesses in.
    # Where to find them: their address when the site gives one; when it only showed a map, their name and town.
    seen_map = bool(((audit.get("facts") or {}).get("desktop") or {}).get("map"))
    site["map_query"] = f"{name} {content['address']}" if content["address"] else (f"{name} {location}".strip() if seen_map else "")
    site["icon"] = _icon(site["monogram"], shades)
    site["share"] = hero["file"] if hero else (about_photo["file"] if about_photo else "")
    site["schema"] = _schema(site, content)
    if stage:
        site["stage"] = {"model": f"assets/models/{models[0].name}", "ground": shades["dark"], "accent": shades["accent_on_dark"]}
    target = out / "redesign"
    (target / "assets" / "fonts").mkdir(parents=True, exist_ok=True)
    faces = looks.faces(k)
    need = {f"{f['file']}-{sub}-{f['weight']}-{f['style']}.woff2" for f in faces for sub in ("latin", "cyrillic")}
    for f in (target / "assets" / "fonts").glob("*.woff2"):
        if f.name not in need:
            f.unlink()                                     # an earlier look's typefaces
    for name_ in need:
        if not (target / "assets" / "fonts" / name_).exists() and (HERE / "fonts" / name_).exists():
            shutil.copy2(HERE / "fonts" / name_, target / "assets" / "fonts" / name_)
    for old in target.glob("*.html"):                      # pages of an earlier build of this same preview
        old.unlink()
    for folder in ("3d", "models"):                        # the engine and model of an earlier 3D opening
        shutil.rmtree(target / "assets" / folder, ignore_errors=True)
    if stage:
        from . import builds                               # (builds imports this module, so not at the top)
        (target / "assets" / "models").mkdir()
        shutil.copy2(models[0], target / "assets" / "models" / models[0].name)
        builds.kit_into(target, skill=False)
    (target / "assets" / "site.js").write_text((HERE / "templates" / "site.js").read_text(encoding="utf-8"), encoding="utf-8")
    site["small"] = _smaller(target, every)
    (target / "assets" / "site.css").write_text(ENV.get_template("site.css").render(
        p=palette(brand), k=k, faces=faces,
        plain_cyrillic=not config.get("leads.redesign.bulgarian_letterforms", False)), encoding="utf-8")
    (target / "index.html").write_text(ENV.get_template("home.html").render(s=site), encoding="utf-8")
    for pg in inner:
        pg["blocks"] = sections.compose(pg, inner, content, theme, content.get("domain", ""))
        # How the page is headed: its photograph behind the title when it is wide enough to carry it, the title very
        # large when it is short and there is no photograph; otherwise the look's own page head.
        turn = sections.zlib.crc32(f"{domain}|{pg['file']}|head".encode("utf-8")) % 2
        pg["head"] = ("cover" if turn and pg["photo"] and pg["photo"]["w"] >= 1300 and pg["photo"]["w"] >= pg["photo"]["h"] * 1.3
                      else "big" if turn and not pg["photo"] and len(pg["title"]) <= 18 else "")
        (target / pg["file"]).write_text(ENV.get_template("page.html").render(s=site, pg=pg), encoding="utf-8")
    if also:                                               # more pages in the same dress (the section catalogue)
        also(site, target)
    kinds = [f"{b['type']}:{b['design']}" for b in site["home"]]
    meta = {"theme": theme, "brand": brand, "colour_from": colour_from, "copy_from": copy_from, "name": name, "sections": kinds,
            "model": models[0].stem if stage else "",
            "photos": len(every), "lang": lang, "headline": copy["headline"], "hero": hero_kind,
            "stock": sum(bool(i and i.get("stock")) for i in (hero, hero2, hero3, about_photo, *turns, *extra)), "generated": site["made"],
            "credits": site["credits"], "says": k["says"],
            "pages": ["index.html"] + [p["file"] for p in inner]}
    (out / "redesign.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return meta
