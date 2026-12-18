"""The section library, laid out to look through: every design of every kind of section, in one place.

`build()` writes data/library/index.html (a list of kinds, the look, the brand colour and the screen width to see
them in) and data/library/pages/<kind>.html (each design under a label that names it and says when ORION uses it).
The pages are built by the same templates and stylesheet a client's redesign is, so what is seen here is what a
site gets. The content is a made-up firm, "Sample & Sons": a real site only ever gets its own words and pictures.

`catalogue()` is the same designs on one page in one look, for the tests and for a quick look.
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path
from unittest import mock

from .. import config
from . import HERE, design, looks, sections

ROOT = config.DATA / "library"
BRANDS = ("#0b6a9b", "#d9480f", "#1f6f6a", "#7a2e2e", "#5b3df5", "#2e7d32", "#e0b100")
CSS_NAMES = {"accent": "--accent", "on_accent": "--on-accent", "accent_text": "--accent-text", "accent_on_dark": "--accent-on-dark",
             "tint": "--tint", "tint_2": "--tint-2", "ink": "--ink", "ink_2": "--ink-2", "paper": "--paper", "line": "--line",
             "dark": "--dark", "dark_2": "--dark-2", "on_dark": "--on-dark", "on_dark_2": "--on-dark-2", "dark_line": "--dark-line"}

LOREM = ("We have looked after homes and businesses in the city since the firm was founded, and most of our work still comes "
         "from people who were told about us by a neighbour.")
MORE = ("Every job starts with a visit and a written price. The person who gives you the price is the person who does the work, "
        "and we tell you before anything changes.")
THIRD = ("We keep our vans stocked so that most repairs are finished on the first visit, and we clear up before we leave. "
         "If a job needs a second day we say so at the start, not at the end.")
QUOTES = [{"text": "They turned up when they said they would, explained what was wrong in plain words and left the place cleaner than they found it.", "author": "Margaret Holt"},
          {"text": "Fair price, tidy work, no fuss.", "author": "D. Okafor"},
          {"text": "I have used them for three properties now and would not ring anyone else. The written quote matched the bill to the penny, which in my experience is rare.", "author": "James Whitaker"},
          {"text": "Came out on a Sunday evening and had the heating back on within the hour.", "author": ""},
          {"text": "Recommended by my sister, and now recommended by me.", "author": "Priya Shah"},
          {"text": "The only firm that rang back the same day. The work was done within the week.", "author": "Tomasz Nowak"}]

# What each design is, in a line, for the label above it. (type, design) -> words.
NOTES = {
    ("prose", "column"): "The heading on the left, the text beside it.",
    ("prose", "statement"): "A short passage set large, the rest in columns beneath. Used for a few sentences with no heading.",
    ("prose", "centered"): "A short passage centred under a small rule.",
    ("prose", "drop"): "A drop capital and two columns, as a magazine opens a piece. For 70 words or more.",
    ("prose", "aside"): "The heading and the opening sentence large on the left, the rest beside a rule.",
    ("prose", "fill"): "A statement whose words light up one by one as it is scrolled through.",
    ("prose", "card"): "The text on a raised card with a bar of the brand colour.",
    ("media", "split"): "Words and a photograph side by side; the photograph is unveiled from the top.",
    ("media", "overlap"): "The photograph over a block of the brand colour.",
    ("media", "framed"): "The photograph in a white mount.",
    ("media", "bleed"): "The photograph runs to the edge of the screen.",
    ("media", "parallax"): "The photograph moves a little slower than the page, inside its frame.",
    ("media", "sticky"): "The photograph stays in place while a long text scrolls past it.",
    ("media", "tilt"): "The photograph set at a slight angle on an outlined frame; it swings into place.",
    ("media", "zoom"): "The photograph draws back as the page is scrolled.",
    ("media", "arch"): "The photograph under an arch.",
    ("media", "over"): "The photograph across the page, the words on a card over its lower edge.",
    ("list", "ticks"): "A ticked list in columns. For long items.",
    ("list", "chips"): "Short items as pills.",
    ("list", "columns"): "A numbered list in three columns.",
    ("list", "marquee"): "The items run across the page for ever in very large type. For 5 to 14 short items.",
    ("list", "grid"): "Numbered cells on a ruled grid.",
    ("list", "big"): "Each item a line of large type. For up to 8 short items.",
    ("groups", "cards"): "Several headed lists as cards.",
    ("groups", "ledger"): "Several headed lists as ruled columns.",
    ("groups", "tabs"): "One list at a time, chosen from a row of tabs.",
    ("groups", "accordion"): "Each list opens under its heading.",
    ("features", "numbered"): "Short points as cards with large numerals.",
    ("features", "cards"): "Short points as quiet cards.",
    ("features", "rows"): "Short points as ruled rows.",
    ("features", "bento"): "Uneven cards, the first in the brand colour. For 3 to 6 points.",
    ("features", "spot"): "Cards lit by a glow that follows the pointer.",
    ("features", "zigzag"): "Each point beside a very large outlined numeral, left and right in turn.",
    ("features", "stack"): "Cards that slide up over one another as the page is scrolled. For 3 to 5 points.",
    ("features", "tabs"): "The titles down the left; the one under the pointer is read on the right.",
    ("features", "slider"): "Cards in a row to drag or step through.",
    ("features", "accordion"): "Each point opens under its title.",
    ("features", "split"): "The heading holds its place on the left while the points run down the right.",
    ("steps", "rail"): "Steps down a rail.",
    ("steps", "row"): "Steps across the page, joined by a line.",
    ("steps", "cards"): "Steps as cards with ghosted numerals.",
    ("steps", "chevrons"): "Steps as a row of arrows. For 3 to 5 short steps.",
    ("steps", "timeline"): "A line down the middle draws itself as the page is scrolled, a step to each side in turn.",
    ("steps", "pin"): "The page holds still while the steps pass sideways. For 4 steps or more.",
    ("timeline", "line"): "The firm's history, a year to a row, on a line that draws itself.",
    ("timeline", "cards"): "The firm's history as cards to step through.",
    ("people", "portraits"): "Portraits on cards.",
    ("people", "round"): "Round portraits, centred.",
    ("people", "roster"): "Names and roles as a ruled list. Used when most have no portrait.",
    ("people", "hover"): "Portraits with the name over them; the details rise under the pointer.",
    ("people", "lead"): "The first person large, the rest beside.",
    ("people", "slider"): "Portraits in a row to drag or step through.",
    ("cards", "cards"): "A picture, a title and a few lines each.",
    ("cards", "overlay"): "The title over the picture; the lines rise under the pointer.",
    ("cards", "rows"): "Ruled rows, the picture small on the left.",
    ("cards", "tilt"): "Cards that lean towards the pointer.",
    ("cards", "bento"): "The first card large, the rest beside it.",
    ("cards", "slider"): "Cards in a row to drag or step through.",
    ("cards", "stack"): "Wide cards that slide up over one another as the page is scrolled.",
    ("tiles", "tiles"): "Photographs with their titles over them.",
    ("tiles", "expand"): "Panels side by side; the one under the pointer opens wide.",
    ("tiles", "slider"): "Photographs in a row to drag or step through.",
    ("quotes", "single"): "One customer's words, large and centred.",
    ("quotes", "grid"): "Two or three reviews as cards.",
    ("quotes", "wall"): "Many reviews, or long ones, in two columns.",
    ("quotes", "band"): "One review on a dark band between sections.",
    ("quotes", "feature"): "One review large in the brand colour, the others beside it.",
    ("quotes", "bubbles"): "Reviews as speech bubbles, each with its author's initial.",
    ("quotes", "slider"): "One review at a time; they change by themselves, by the dots, or by dragging.",
    ("quotes", "marquee"): "Two rows of reviews drifting past each other. For 4 or more.",
    ("prices", "list"): "A price list in two columns.",
    ("prices", "leaders"): "A price list with dotted leaders, like a menu.",
    ("prices", "cards"): "A card for each group of prices.",
    ("prices", "striped"): "A banded price table.",
    ("prices", "tabs"): "One group of prices at a time, chosen from tabs.",
    ("table", "table"): "A plain ruled table.",
    ("table", "striped"): "A banded table on a card.",
    ("table", "cards"): "Each row a small card. For short two-column tables.",
    ("hours", "table"): "Opening hours beside their heading and the address.",
    ("hours", "cards"): "Opening hours as cards.",
    ("faq", "accordion"): "Questions that open to their answers.",
    ("faq", "cards"): "Questions as cards, two to a row.",
    ("faq", "split"): "The heading holds its place on the left, the questions on the right.",
    ("faq", "open"): "Every answer in sight: question on the left, answer on the right.",
    ("gallery", "mosaic"): "The first photograph large, the rest around it.",
    ("gallery", "grid"): "An even grid.",
    ("gallery", "strip"): "A row to swipe through.",
    ("gallery", "masonry"): "Photographs at their own shapes, packed in columns.",
    ("gallery", "stack"): "Prints scattered at slight angles; each straightens under the pointer.",
    ("gallery", "duo"): "Two columns that drift past each other as the page is scrolled.",
    ("gallery", "slider"): "One photograph at a time, large, with its neighbours dimmed.",
    ("gallery", "marquee"): "A row of photographs that runs across the page for ever.",
    ("gallery", "pin"): "The page holds still while the photographs pass sideways.",
    ("gallery", "film"): "One photograph large, the rest as a row to choose from.",
    ("logos", "row"): "Partners' and accreditations' marks, grey until pointed at. (Waits for the reader to collect them.)",
    ("logos", "marquee"): "The marks as a slow ribbon. (Waits for the reader to collect them.)",
    ("stats", "band"): "Figures the business states, on a dark band. They count up.",
    ("stats", "cards"): "The figures as cards.",
    ("stats", "row"): "The figures in a row with rules between.",
    ("stats", "split"): "The figures beside a heading that holds its place.",
    ("cta", "band"): "An invitation on a band of the brand colour.",
    ("cta", "split"): "The invitation on the left, the phone number large on the right.",
    ("cta", "card"): "A dark card with a glow of the brand colour.",
    ("cta", "marquee"): "The invitation itself runs across the page in very large type.",
    ("cta", "photo"): "The invitation over a photograph that moves with the page. (Used once the reader picks a photograph for it.)",
    ("contact", "split"): "The phone number and details on the left, the form on the right.",
    ("contact", "cards"): "Each way of reaching them on a card of its own, the form beneath.",
    ("contact", "panel"): "The form wide, the details in a dark column beside it.",
    ("related", "cards"): "Links to the site's other pages, each with its own picture and a line of its own text.",
    ("related", "rows"): "The links as ruled rows.",
    ("related", "tiles"): "The links as photographs with the page's name over them.",
    ("related", "follow"): "The links as a list in large type; each page's picture follows the pointer.",
    ("related", "slider"): "The links as cards in a row to step through.",
    ("offer", "rows"): "What they offer as ruled rows that step aside under the pointer.",
    ("offer", "cols"): "What they offer as short columns under a rule.",
    ("offer", "ledger"): "The heading holds its place on the left while the list runs down the right.",
    ("offer", "pics"): "Their own photographs of each service, as tiles. Used whenever every service has one.",
    ("offer", "bento"): "Uneven cards, the first in the brand colour, lit under the pointer.",
    ("offer", "index"): "A numbered index, two to a row; a line fills under the one pointed at.",
    ("offer", "slider"): "Cards in a row to drag or step through.",
    ("offer", "follow"): "A list in large type; each service's photograph follows the pointer.",
    ("offer", "expand"): "Photographs as panels; the one under the pointer opens wide.",
    ("offer", "story"): "The services pass on the left while one panel stays in place and changes with them.",
    ("offer", "tabs"): "One service at a time, chosen from a row of tabs.",
    ("about", "split"): "Their photograph beside their account of themselves and the reasons to choose them.",
    ("about", "statement"): "Their account set large, the reasons in a row beneath.",
    ("about", "card"): "The photograph wide, the account on a card over its edge, the reasons beneath.",
    ("about", "sticky"): "The heading holds its place; the account lights up as it is read and the reasons follow.",
    ("marquee", "ribbon"): "A ribbon of what they do, in the brand colour.",
    ("marquee", "outline"): "The same in very large outlined type.",
    ("marquee", "duo"): "Two ribbons running opposite ways.",
    ("marquee", "tilt"): "Two crossed ribbons at an angle.",
}
MOVES = {"fill", "parallax", "sticky", "tilt", "zoom", "over", "marquee", "stack", "tabs", "slider", "timeline", "pin", "hover", "overlay", "expand",
         "duo", "film", "follow", "story", "spot", "accordion", "line", "bubbles"}
MOVING = {("about", "sticky"), ("about", "card"), ("stats", "band"), ("stats", "cards"), ("stats", "row"), ("stats", "split"), ("marquee", "ribbon"),
          ("marquee", "outline"), ("marquee", "duo"), ("marquee", "tilt"), ("offer", "bento"), ("offer", "index"), ("cta", "photo"), ("cta", "card"),
          ("timeline", "cards"), ("gallery", "stack"), ("cards", "tilt"), ("faq", "cards"), ("faq", "split"), ("faq", "open"), ("media", "split")}
STILL = {("quotes", "bubbles"), ("people", "roster")}

# The kinds, in the order the library lists them: (id, title, what it is, [section types]).
CATEGORIES = (
    ("openings", "Openings", "The first screen of the home page. The look offers several; the business's photographs decide which fit, and its address picks one.", []),
    ("frame", "Header, page head, close, footer", "The parts every page shares.", []),
    ("ribbons", "Ribbons", "A band of moving words between two sections: what the business does, in its own words.", ["marquee"]),
    ("offer", "What they offer", "The services on the home page. Each links to its own page when the business has one.", ["offer"]),
    ("about", "About the business", "Their own account of themselves on the home page, with the reasons the facts state.", ["about"]),
    ("words", "Words", "A heading and its paragraphs.", ["prose"]),
    ("media", "Words beside a photograph", "A section that has a picture of its own.", ["media"]),
    ("lists", "Lists", "One list, or several headed lists side by side.", ["list", "groups"]),
    ("points", "Short points", "Three or more short headed points: reasons, values, what is included.", ["features"]),
    ("steps", "Steps and history", "A numbered process, or the years of a firm's history.", ["steps", "timeline"]),
    ("people", "People", "A team: portraits, names, roles.", ["people"]),
    ("cards", "Cards and tiles", "Things with a picture and a title: projects, products, kinds of work.", ["cards", "tiles"]),
    ("reviews", "Reviews", "What customers said, quoted as it stands.", ["quotes"]),
    ("prices", "Prices, tables, hours", "Anything set out in rows.", ["prices", "table", "hours"]),
    ("questions", "Questions", "Questions and their answers.", ["faq"]),
    ("pictures", "Pictures", "Photographs of the work. Each opens large when clicked.", ["gallery", "logos"]),
    ("figures", "Figures", "Counts the business states about itself. They count up as they come into view.", ["stats"]),
    ("ask", "Calls to action", "An invitation to get in touch, part way down a long page.", ["cta"]),
    ("contact", "Contact", "The contact page's details and enquiry form.", ["contact"]),
    ("onward", "Ways to other pages", "Links to the rest of the site, lent to pages that would otherwise end abruptly.", ["related"]),
    ("elements", "Elements and motion", "The small parts sections are made of, and every kind of movement the library uses.", []),
)


def picture(path: Path, size: tuple[int, int], hue: int) -> dict:
    """A stand-in photograph: soft colour fields, so a design shows how pictures sit without borrowing anyone's."""
    from PIL import Image, ImageDraw, ImageFilter
    w, h = size
    im = Image.new("RGB", (w // 8, h // 8))
    px = im.load()
    for y in range(im.height):
        for x in range(im.width):
            t, u = x / im.width, y / im.height
            px[x, y] = Image.new("HSV", (1, 1), ((hue + int(40 * t)) % 256, int(70 + 60 * u), int(210 - 110 * u * (0.5 + t / 2)))).convert("RGB").getpixel((0, 0))
    im = im.resize((w, h), Image.BICUBIC).filter(ImageFilter.GaussianBlur(6))
    d = ImageDraw.Draw(im)
    d.ellipse((w * 0.55, h * 0.18, w * 0.95, h * 0.18 + w * 0.4), fill=tuple(min(255, c + 34) for c in im.getpixel((w // 2, h // 3))))
    d.rectangle((0, h * 0.72, w, h), fill=tuple(max(0, c - 40) for c in im.getpixel((w // 2, int(h * 0.9)))))
    im.save(path, quality=82)
    return {"file": f"assets/{path.name}", "w": w, "h": h, "alt": ""}


def stand_ins(assets: Path) -> tuple[list[dict], list[dict]]:
    photos = [picture(assets / f"cat-{i}.jpg", (1600, 1000), hue) for i, hue in enumerate((18, 150, 96, 204, 232, 40, 120, 180))]
    faces = [picture(assets / f"cat-face-{i}.jpg", (640, 700), hue) for i, hue in enumerate((24, 140, 200))]
    return photos, faces


def real_photos(root: Path) -> tuple[list[dict], list[dict], list[dict]]:
    """Photographs for the library from the free stock sources ORION already uses, chosen once and remembered in
    data/library/photos.json. (photos, faces, credits); empty lists when there is no key or no network."""
    from . import stock
    note = root / "photos.json"
    try:
        kept = json.loads(note.read_text(encoding="utf-8"))
        if len(kept.get("photos", [])) >= 8 and len(kept.get("faces", [])) >= 3:
            return kept["photos"], kept["faces"], kept["credits"]
    except (OSError, ValueError):
        pass
    if not stock.enabled():
        return [], [], []
    photos, faces, credits, seen = [], [], [], set()

    def take(query: str, into: list, most: int, wide: bool) -> None:
        for c in stock.search(query, 6):
            if len(into) >= most or c["id"] in seen or not c.get("hotlink"):
                continue
            if wide != (c["w"] >= c["h"] * 1.2) or c["w"] < 1300:
                continue
            seen.add(c["id"])
            into.append({"file": c["url"], "w": c["w"], "h": c["h"], "alt": ""})
            credits.append({"by": c["by"], "by_url": c["by_url"], "provider": c["provider"]})
    try:
        for n, q in enumerate(("craftsman workshop tools", "modern house architecture exterior", "bright kitchen interior", "construction site crane",
                               "carpenter working wood", "office meeting daylight", "garden landscape house", "tiled bathroom interior")):
            take(q, photos, n + 1, True)
        for q in ("portrait woman professional", "portrait man workshop", "portrait smiling person studio"):
            got: list = []
            for c in stock.search(q, 8):                   # the search is asked for landscapes; a face crops well from one
                if c["id"] not in seen and c.get("hotlink") and c["w"] >= 1000:
                    seen.add(c["id"])
                    got.append({"file": c["url"], "w": c["w"], "h": c["h"], "alt": ""})
                    credits.append({"by": c["by"], "by_url": c["by_url"], "provider": c["provider"]})
                    break
            faces += got
    except Exception:  # noqa: BLE001  (no key, no network: the stand-ins serve)
        return [], [], []
    if len(photos) < 8 or len(faces) < 3:
        return [], [], []
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(json.dumps({"photos": photos, "faces": faces, "credits": credits}, ensure_ascii=False, indent=1), encoding="utf-8")
    return photos, faces, credits


def samples(photos: list[dict], faces: list[dict]) -> dict[str, dict]:
    """Made-up content for every kind of section."""
    people = [{"title": n, "lines": l, "photo": faces[i % len(faces)]} for i, (n, l) in enumerate([
        ("Dr Anna Reyes", ["Principal dentist", "BDS Leeds 2009"]), ("Tom Ashby", ["Senior engineer", "With us since 2011"]),
        ("Mira Kovač", ["Practice manager"]), ("Samuel Odei", ["Apprentice"]), ("Helen Marsh", ["Reception"]), ("Ivo Petrov", ["Site foreman", "NVQ level 3"])])]
    services = [{"heading": h, "text": t, "photo": photos[i % len(photos)], "file": "#"} for i, (h, t) in enumerate([
        ("Boiler repairs", "Gas Safe engineers for every make of boiler, usually the same day."),
        ("Bathroom fitting", "From a new tap to a full refit, with a written quote first."),
        ("Blocked drains", "Cleared the same day in most cases, with no call-out charge."),
        ("Central heating", "New systems designed, fitted and guaranteed in writing."),
        ("Landlord certificates", "Annual gas safety checks, with the certificate by email.")])]
    things = [("Kitchen extensions", "From drawings to the last coat of paint."), ("Loft conversions", "A new room without moving house."),
              ("Garden rooms", "Insulated, wired and ready to work in."), ("Period repairs", "Lime plaster, sash windows, slate roofs."),
              ("Shop fitting", "Out of hours, so trade carries on.")]
    points = [{"title": "A written price first", "text": ["You know the cost before we start, and it does not change without your say."]},
              {"title": "The same person throughout", "text": ["Whoever prices the job does the job."]},
              {"title": "Guaranteed in writing", "text": ["Every repair carries a twelve-month guarantee."]},
              {"title": "Tidy by habit", "text": ["Dust sheets down before the tools come out, and the place swept before we go."]},
              {"title": "Reachable", "text": ["A person answers the phone from eight until six."]}]
    return {
        "prose": {"paras": [LOREM, MORE, THIRD], "lists": [["Written prices", "No call-out charge", "Work guaranteed in writing"]]},
        "media": {"paras": [LOREM, MORE], "lists": [], "photo": photos[0]},
        "list": {"items": ["Boiler servicing", "Leak repairs", "Bathroom fitting", "Radiators", "Power flushing", "Gas safety checks", "Landlord certificates", "Emergency call-outs"]},
        "groups": {"items": [{"title": "Heating", "rows": ["Boiler servicing", "Radiators and valves", "Power flushing"]},
                             {"title": "Plumbing", "rows": ["Leak repairs", "Taps and toilets", "Burst pipes", "Water pressure"]},
                             {"title": "Bathrooms", "rows": ["Design and fitting", "Showers", "Tiling"]}]},
        "features": {"items": points},
        "steps": {"items": ["Ring or write and tell us what is wrong.", "We visit, look and give you a written price.", "We do the work on the day agreed.", "You pay when you are satisfied."]},
        "timeline": {"items": [{"year": "1991", "title": "One van", "text": ["Founded by two brothers with a single van and a rented lock-up."]},
                               {"year": "2004", "title": "The workshop", "text": ["We moved to our own workshop and took on our first apprentices."]},
                               {"year": "2013", "title": "Commercial work", "text": ["Shops, schools and surgeries joined the homes we look after."]},
                               {"year": "2022", "title": "A second generation", "text": ["The founders' children now run the firm day to day."]}]},
        "people": {"items": people, "intro": ["The people you will meet, and what each of them does."]},
        "cards": {"items": [{"title": t, "lines": [l], "photo": photos[i % len(photos)]} for i, (t, l) in enumerate(things)]},
        "tiles": {"items": [{"heading": h, "photo": photos[(i + 2) % len(photos)]} for i, h in enumerate(["Homes", "Offices", "Shops", "Schools"])]},
        "quotes": {"items": QUOTES},
        "prices": {"rows": sections._price_rows([["Examinations"], ["New patient examination", "includes two X-rays", "£55"], ["Routine examination", "£38"], ["Emergency appointment", "£70"],
                                                 ["Hygiene"], ["Scale and polish", "30 minutes", "£62"], ["Air polish", "£75"],
                                                 ["Whitening"], ["Home whitening kit", "from £290"], ["Top-up gel", "£35"]])},
        "table": {"rows": [["Monday to Friday", "8:00 to 18:00"], ["Saturday", "9:00 to 13:00"], ["Sunday", "Emergencies only"]]},
        "hours": {"items": [{"day": "Monday to Friday", "time": "8:00 to 18:00"}, {"day": "Saturday", "time": "9:00 to 13:00"}, {"day": "Sunday", "time": "Emergencies only"}],
                  "address": "1 High Street, Leeds LS1 1AA", "more": {"file": "#", "label": "Get directions"}},
        "faq": {"items": [{"q": "Do you charge for a visit?", "a": ["No. We look, we price, and you decide."]},
                          {"q": "How soon can you come?", "a": ["Usually within two working days, and the same day for a leak."]},
                          {"q": "Is the work guaranteed?", "a": ["Yes, in writing, for twelve months."]},
                          {"q": "Do you work on Saturdays?", "a": ["Mornings, by appointment."]}]},
        "gallery": {"items": photos[:6]},
        "logos": {"items": photos[:5]},
        "stats": {"items": [{"value": "41", "label": "buildings finished"}, {"value": "1 600+", "label": "apartments"}, {"value": "34", "label": "years in the trade"}],
                  "intro": ["Counted from our own records."]},
        "related": {"items": [{"file": "#", "label": "Services", "photo": photos[1], "text": "Everything we do, with what each job involves."},
                              {"file": "#", "label": "Prices", "photo": photos[2], "text": "What things cost, kept up to date."},
                              {"file": "#", "label": "About us", "photo": photos[3], "text": "Who we are and how we work."},
                              {"file": "#", "label": "Our work", "photo": photos[4], "text": "Jobs we have finished, in photographs."}]},
        "offer": {"items": services, "fallback": "#", "more": {"file": "#", "label": "All services"}},
        "about": {"text": LOREM + " " + MORE, "photo": photos[5], "more": {"file": "#", "label": "More about us"},
                  "reasons": [{"heading": p["title"], "text": p["text"][0]} for p in points[:3]]},
        "cta": {"text": "Tell us what needs doing and we will ring you back the same day.", "phone": "0113 496 0000", "tel": "01134960000",
                "file": "#", "label": "Send us a message", "photo": photos[3]},
        "marquee": {"items": [s["heading"] for s in services]},
        "contact": {},
    }


HEADINGS = {"prose": "How we work", "media": "A family firm", "list": "What we fix", "groups": "Everything we do", "features": "Why people ring us",
            "steps": "How it works", "timeline": "Our history", "people": "Meet the team", "cards": "Kinds of work", "tiles": "Where we work",
            "quotes": "What our customers say", "prices": "Fees", "table": "When we are open", "hours": "Opening hours", "faq": "Questions we are asked",
            "gallery": "Our work", "logos": "Accredited by", "stats": "In numbers", "related": "Also on this site", "offer": "What we do",
            "about": "About Sample & Sons", "cta": "Shall we take a look?", "marquee": "What we do", "contact": ""}


def block(kind: str, design: str, data: dict, n: int = 0) -> dict:
    """One sample block of this kind in this design, on the ground it would be given on a real page."""
    b = {"type": kind, "design": design, "heading": HEADINGS[kind], "intro": [], "id": f"{kind}-{design}", "flip": bool(n % 2), **data[kind]}
    if kind == "quotes":
        b["items"] = QUOTES[:1] if design in ("single", "band") else QUOTES[:3] if design in ("grid", "feature", "bubbles") else QUOTES
    if kind == "offer" and design in ("rows", "cols", "ledger", "bento", "index", "slider"):
        b["items"] = [dict(i, photo=None) for i in b["items"]]
    if kind == "people" and design == "roster":
        b["items"] = [dict(i, photo=None) for i in b["items"]]
    if kind == "gallery" and design in ("grid", "mosaic"):
        b["items"] = b["items"][:5]
    if kind in ("stats", "features") and design != "split":
        b["intro"] = []
    sections._grounds([{"type": "prose", "design": "column"}, b])        # as the second section of a page, not its first
    b["id"] = f"{kind}-{design}"
    return b


def tags(kind: str, design: str) -> list[str]:
    out = []
    if ((kind, design) in MOVING or design in MOVES) and (kind, design) not in STILL:
        out.append("moves")
    if kind in ("media", "gallery", "tiles") or design in ("pics", "expand", "overlay", "tiles", "follow", "photo", "hover", "lead"):
        out.append("needs photographs")
    return out


def _site(look: str, out: Path, also, cyrillic: bool = False) -> None:
    """Build the sample firm's site in a look, and let `also` add pages in the same dress."""
    content = {"url": "https://sample.example/", "domain": "sample.example", "title": "Sample & Sons", "lang": "en", "phones": ["0113 496 0000"],
               "emails": ["office@sample.example"], "address": "1 High Street, Leeds LS1 1AA", "hours": ["Mon to Fri 8:00 to 18:00", "Sat 9:00 to 13:00"],
               "flow": [{"t": "h", "level": 1, "text": "Plumbers in Leeds who turn up when they say"}], "images": [], "navLinks": [], "footerText": [LOREM],
               "quotes": [], "files": {}, "site": [
                   {"url": "https://sample.example/about", "label": "About", "kind": "about", "h1": "About", "flow": [{"t": "p", "text": LOREM}]},
                   {"url": "https://sample.example/services", "label": "Services", "kind": "services", "h1": "Services", "flow": [
                       {"t": "h", "level": 2, "text": "Boiler repairs"}, {"t": "p", "text": "Gas Safe engineers for every make of boiler, usually the same day."},
                       {"t": "h", "level": 2, "text": "Bathroom fitting"}, {"t": "p", "text": "From a new tap to a full refit, with a written quote first."},
                       {"t": "h", "level": 2, "text": "Blocked drains"}, {"t": "p", "text": "Cleared the same day in most cases, with no call-out charge."}]}]}
    with mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")), mock.patch.object(design.stock, "enabled", return_value=False):
        design.build({"content": content, "findings": [], "scores": {"health": 60, "areas": {}}, "url": content["url"]}, out, "plumber", "Leeds",
                     "Sample & Sons", look=look, also=also)


def catalogue(look: str, out: Path) -> Path:
    """Every section design on one page in one look: out/redesign/catalogue.html."""
    made = {}

    def also(site: dict, target: Path) -> None:
        photos, faces = stand_ins(target / "assets")
        data = samples(photos, faces)
        blocks = [block(kind, name, data, n) for kind, designs in sections.ALL.items() for n, name in enumerate(designs)]
        for b in blocks:
            b["heading"] = f"{b['type']} · {b['design']}" if b["type"] != "contact" else ""
        pg = {"file": "catalogue.html", "label": "Section library", "kind": "page", "title": f"Section library in the look “{look}”", "head": "",
              "lead": f"{len(blocks)} designs of {len(sections.ALL)} kinds of section. A site is given the ones its own content calls for.",
              "photo": None, "sections": [], "blocks": blocks}
        (target / "catalogue.html").write_text(design.ENV.get_template("page.html").render(s=site, pg=pg), encoding="utf-8")
        made["file"] = target / "catalogue.html"
    _site(look, out, also)
    return made["file"]


def _elements(site: dict, photos: list[dict]) -> list[dict]:
    """The small parts, and one of each kind of movement, written out by hand."""
    arrow = ('<svg class="ic" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
             'stroke-linejoin="round" aria-hidden="true"><path d="M5 12h14M13 6l6 6-6 6"/></svg>')
    p0, p1, p2 = (f'<img src="{p["file"]}" alt="" width="{p["w"]}" height="{p["h"]}" loading="lazy">' for p in photos[:3])
    return [
        ("buttons", "Buttons", "The filled button, the outline, the small one, and the text link. How the filled one answers the pointer is the look's: it lifts, a "
         "dark sheet sweeps up it, or a light crosses it. Change the look to see each.", [],
         f'<div class="rowx"><a class="btn" href="#">Call 0113 496 0000</a><a class="btn" href="#">Get in touch{arrow}</a><a class="btn ghost" href="#">See our services</a>'
         f'<a class="btn sm" href="#">Small</a><a class="link" href="#" style="margin-top:0">A text link{arrow}</a></div>'),
        ("magnet", "A button that leans to the pointer", "The main button of an opening or a close moves a little towards the pointer.", ["moves"],
         f'<div class="rowx" style="padding:20px 0"><a class="btn" href="#" data-magnet>Send us a message{arrow}</a></div>'),
        ("entrances", "Entrances", "How a part comes into view, once: rise, fade, from the left, from the right, grow, unveil, swing. Press “Replay motion” to see them again.", ["moves"],
         '<div class="gridx">' + "".join(f'<div class="boxx" data-rv="{k}" style="--i:{n}"><b>{k}</b><div class="cap">data-rv="{k}"</div></div>'
                                         for n, k in enumerate(("up", "fade", "left", "right", "zoom", "tilt"))) +
         f'<figure data-rv="clip" style="aspect-ratio:4/3;overflow:hidden;border-radius:var(--r-lg)">{p0}</figure></div>'),
        ("words", "A heading that rises word by word", "Every page's main heading does this.", ["moves"],
         '<h2 data-rv="words" style="font-size:calc(clamp(2rem,5vw,4rem)*var(--h1));max-width:18ch">Plumbers in Leeds who turn up when they say</h2>'),
        ("counter", "A figure that counts up", "Used wherever the business states a count. It ends as exactly what the business wrote.", ["moves"],
         '<dl class="stats n3" data-rv-each><div><dt>years in the trade</dt><dd data-count>34</dd></div><div><dt>apartments</dt><dd data-count>1 600+</dd></div>'
         '<div><dt>buildings finished</dt><dd data-count>41</dd></div></dl>'),
        ("ribbon", "A ribbon", "Words that run for ever and stop while pointed at.", ["moves"],
         '<div class="mq ribbon" data-speed="60" style="background:var(--accent);color:var(--on-accent);border-radius:var(--r)"><ul class="mq-track">'
         + "".join(f"<li>{w}</li>" for w in ("Boiler repairs", "Bathroom fitting", "Blocked drains", "Central heating")) + "</ul></div>"),
        ("spot", "A card lit under the pointer", "A glow of the brand colour follows the pointer across the card.", ["moves"],
         '<div class="gridx">' + "".join(f'<div class="boxx" data-spot style="min-height:150px"><h3>{t}</h3></div>' for t in ("Written prices", "One person", "Guaranteed")) + "</div>"),
        ("tilt", "A card that leans", "The card turns a few degrees towards the pointer.", ["moves"],
         '<div class="gridx">' + "".join(f'<div class="boxx" data-tilt="7" style="min-height:150px"><h3>{t}</h3></div>' for t in ("Homes", "Offices", "Shops")) + "</div>"),
        ("parallax", "A photograph that moves with the page", "Slower than the page, inside its frame (left); drawing back as it passes (right).", ["moves", "needs photographs"],
         f'<div class="gridx"><figure class="par" data-p="view" style="aspect-ratio:4/3;border-radius:var(--r-lg)">{p1}</figure>'
         f'<figure class="zoomer" data-p="view" style="aspect-ratio:4/3;border-radius:var(--r-lg)">{p2}</figure></div>'),
        ("compare", "Before and after", "Two photographs under one handle to drag. Kept for sites that show their work this way.", ["moves", "needs photographs"],
         f'<div class="compare" data-compare style="max-width:860px">{p0}{p1}<input type="range" min="0" max="100" value="50" aria-label="Before and after"></div>'),
        ("lightbox", "Photographs that open large", "Every gallery does this: click, then the arrows or Esc.", ["moves", "needs photographs"],
         f'<ul class="gal n3" data-lightbox><li>{p0}</li><li>{p1}</li><li>{p2}</li></ul>'),
        ("tabs", "Tabs", "Arrow keys move between them.", ["moves"],
         '<div class="tabs" data-tabs><div class="tablist" role="tablist"><button type="button" role="tab" id="el-t1" aria-controls="el-p1">Heating</button>'
         '<button type="button" role="tab" id="el-t2" aria-controls="el-p2">Plumbing</button><button type="button" role="tab" id="el-t3" aria-controls="el-p3">Bathrooms</button></div>'
         + "".join(f'<div class="tabpanel" role="tabpanel" id="el-p{n}" aria-labelledby="el-t{n}"><p>{t}</p></div>' for n, t in enumerate((LOREM, MORE, THIRD), 1)) + "</div>"),
        ("accordion", "Questions that open", "They open and close smoothly where the browser can do it.", ["moves"],
         '<div class="faq"><details open><summary><h3>Do you charge for a visit?</h3><span class="mark" aria-hidden="true"></span></summary><div class="prose"><p>No. We look, we price, and you decide.</p></div></details>'
         '<details><summary><h3>Is the work guaranteed?</h3><span class="mark" aria-hidden="true"></span></summary><div class="prose"><p>Yes, in writing, for twelve months.</p></div></details></div>'),
        ("chips", "Pills, ticks and numbered rows", "Three ways to set a short list.", [],
         '<ul class="chips"><li>Boiler servicing</li><li>Leak repairs</li><li>Radiators</li><li>Power flushing</li></ul>'
         '<ul class="ticks"><li><svg class="ic" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg><span>Written prices</span></li>'
         '<li><svg class="ic" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12.5l4.5 4.5L19 7.5"/></svg><span>No call-out charge</span></li></ul>'
         '<ol class="rowlist"><li><span class="n">01</span><span>Ring us</span></li><li><span class="n">02</span><span>We visit</span></li><li><span class="n">03</span><span>We do the work</span></li></ol>'),
        ("form", "The enquiry form", "Three fields and one button. In a proposal it sends nothing.", [],
         '<form class="form" onsubmit="return false" style="max-width:36rem"><label>Your name<input type="text" autocomplete="name"></label><label>Phone or email<input type="text"></label>'
         f'<label>How can we help?<textarea></textarea></label><button class="btn" type="submit">Send enquiry{arrow}</button></form>'),
        ("outline", "Outlined and filled display type", "Used by ribbons and the zigzag numerals.", [],
         '<p style="font:var(--hw) clamp(3rem,9vw,7rem)/1 var(--head);color:transparent;-webkit-text-stroke:1.5px var(--ink)">Since 1991</p>'),
        ("page", "What every page carries", "A bar across the top that fills as the page is read, a header that tightens once the page has moved, a button back to the top, "
         "and pages that cross-fade into each other. Open any redesign to see them; they have nothing to show inside this frame.", ["moves"],
         '<p class="lead">See them on a built site: <code>data/leads/&lt;site&gt;/redesign/index.html</code>.</p>'),
    ]


def build(root: Path = ROOT, look: str = "studio", photos: bool = True, say=lambda text: None) -> Path:
    """Write the library to look through and return its front door (root/index.html)."""
    root.mkdir(parents=True, exist_ok=True)
    work = root / "_build"
    shutil.rmtree(work, ignore_errors=True)
    made: dict = {}
    real, real_faces, credits = real_photos(root) if photos else ([], [], [])

    def also(site: dict, target: Path) -> None:
        stand, stand_faces = stand_ins(target / "assets")
        pics, faces = (real, real_faces) if real else (stand, stand_faces)
        data = samples(pics, faces)
        wide = [dict(p) for p in pics]
        cats = []
        for cid, title, about, kinds in CATEGORIES:
            items = [{"kind": "block", "id": f"i-{kind}-{name}", "name": f"{kind} · {name}", "note": NOTES.get((kind, name), ""), "tags": tags(kind, name),
                      "block": block(kind, name, data, n), "wrap": ""} for kind in kinds for n, name in enumerate(sections.ALL[kind])]
            if cid == "openings":
                for kind, note in (("diagonal", "Dark, the photograph cut on a diagonal (stripes of the brand colour when there is none)."),
                                   ("full", "The photograph across the whole screen, the words at its foot. Needs one at least 1300 px wide."),
                                   ("slides", "The same, with two to four photographs that take turns, each drifting slowly."),
                                   ("glass", "The photograph across the screen, the words on a pane of frosted glass."),
                                   ("half", "Two halves: the words on a ground of colour, the photograph to the edge of the screen."),
                                   ("band", "A band of the brand colour, the photograph breaking out of its lower edge."),
                                   ("offset", "Light, the photograph on an offset block of colour."),
                                   ("arch", "Editorial, the photograph under an arch, the opening hours on a card."),
                                   ("duo", "Two photographs, one tall and one tucked into its corner."),
                                   ("collage", "Three photographs that drift apart as the page is scrolled."),
                                   ("frame", "The words set like a front page, a wide photograph beneath."),
                                   ("type", "Nothing to show, so the headline is the picture."),
                                   ("glow", "Nothing to show: the headline centred on a slow glow of the brand colour.")):
                    shown = dict(site, hero_kind=kind, hero=None if kind in ("type", "glow") else wide[0], hero2=wide[1], hero3=wide[2], hero_turns=wide[:3],
                                 services=data["offer"]["items"], services_file="#")
                    items.append({"kind": "hero", "id": f"i-hero-{kind}", "name": f"opening · {kind}", "note": note, "site": shown,
                                  "tags": (["moves"] if kind in ("slides", "collage", "glow") else []) + ([] if kind in ("type", "glow") else ["needs photographs"]),
                                  "wrap": f"hero-{kind}" + (" hero-full" if kind in ("slides", "glass") else "")})
                items.append({"kind": "html", "id": "i-hero-stage", "name": "opening · stage (3D)", "tags": ["moves"], "wrap": "",
                              "note": "One 3D model on a lit stage; it stays while the opening words and three services pass over it. Asked for with “redesign it in 3D”.",
                              "html": '<p class="lead">Needs the 3D engine and a model, so it is not drawn here. A built one: <code>data/leads/_samples/dentist-3d-local</code>.</p>'})
            if cid == "frame":
                for cls, name, note, extra in (("", "header · bar", "The business's logo and its own menu; the bar tightens once the page has moved.", {}),
                                               ("top-dark", "header · dark", "The same on the dark ground, for a white logo.", {}),
                                               ("top-pill", "header · pill", "A rounded bar that floats over the page.", {}),
                                               ("", "header · with a strip above", "Hours, email and place in a strip above the header.", {"topline": True})):
                    items.append({"kind": "header", "id": "i-" + name.replace(" · ", "-").replace(" ", "-"), "name": name, "note": note, "tags": [],
                                  "site": dict(site, place="Leeds"), "wrap": cls, **extra})
                page = {"label": "Services", "title": "Services", "lead": "Everything we do, with what each job involves.", "photo": None, "head": ""}
                for cls, name, note, pg in (("phead-tint", "page head · tint", "The page's title on a tinted ground.", page),
                                            ("phead-dark", "page head · dark", "On the dark ground.", page),
                                            ("phead-accent", "page head · brand colour", "On the brand colour.", page),
                                            ("phead-paper", "page head · paper", "On plain paper over a rule.", page),
                                            ("phead-tint", "page head · with a photograph", "The page's own photograph beside its title.", dict(page, photo=wide[1])),
                                            ("phead-tint", "page head · cover", "The photograph behind the title. Needs one 1300 px wide.", dict(page, photo=wide[2], head="cover")),
                                            ("phead-paper", "page head · big", "A short title set very large.", dict(page, head="big"))):
                    items.append({"kind": "phead", "id": "i-" + name.replace(" · ", "-").replace(" ", "-"), "name": name, "note": note,
                                  "tags": ["needs photographs"] if pg["photo"] else [], "site": site, "pg": pg, "wrap": cls})
                for cls, name, note in (("close-dark", "close · dark", "One clear way to get in touch, at the foot of every page."),
                                        ("close-accent", "close · brand colour", "The same on the brand colour."), ("close-tint", "close · tint", "The same on a tinted ground.")):
                    items.append({"kind": "close", "id": "i-" + name.replace(" · ", "-").replace(" ", "-"), "name": name, "note": note, "tags": [], "site": site, "wrap": cls})
                for cls, name, note, word in (("foot-dark", "footer · dark", "Name, every page, contact details.", False), ("foot-light", "footer · light", "The same on paper.", False),
                                              ("foot-dark", "footer · with the name very large", "The business's name across the footer.", True)):
                    items.append({"kind": "footer", "id": "i-" + name.replace(" · ", "-").replace(" ", "-"), "name": name, "note": note, "tags": [],
                                  "site": dict(site, k=dict(site["k"], foot_word=word)), "wrap": cls})
            if cid == "elements":
                items += [{"kind": "html", "id": f"i-el-{eid}", "name": name, "note": note, "tags": t, "html": html, "wrap": ""}
                          for eid, name, note, t, html in _elements(site, pics)]
            cats.append({"id": cid, "title": title, "about": about, "items": items})
        # every look's stylesheet and typefaces, and the brand colours to try them in
        skins = {}
        for name in looks.LOOKS:
            k = looks.tokens(name, False)
            skins[name] = f"quote-{k['quote']} fx-{k['fx']}"
            (target / "assets" / f"look-{name}.css").write_text(design.ENV.get_template("site.css").render(
                p=design.palette(design.FALLBACK_HUE[name]), k=k, faces=looks.faces(k), plain_cyrillic=True), encoding="utf-8")
        for f in (HERE / "fonts").glob("*.woff2"):
            if not (target / "assets" / "fonts" / f.name).exists():
                shutil.copy2(f, target / "assets" / "fonts" / f.name)
        (target / "assets" / "brands.css").write_text("\n".join(
            f'html[data-brand="{n}"]{{' + ";".join(f"{CSS_NAMES[key]}:{value}" for key, value in design.palette(c).items() if key in CSS_NAMES) + "}"
            for n, c in enumerate(BRANDS, 1)), encoding="utf-8")
        page = design.ENV.get_template("_library_page.html")
        for cat in cats:
            (target / f"{cat['id']}.html").write_text(page.render(s=site, pg={"title": "Sample & Sons"}, cat=cat, look=look, skins=skins), encoding="utf-8")
        made["cats"] = [{"id": c["id"], "title": c["title"], "items": [{"id": i["id"], "name": i["name"], "note": i["note"], "tags": i["tags"]} for i in c["items"]]}
                        for c in cats]
        made["target"] = target

    say("Building the section library")
    _site(look, work, also)
    pages = root / "pages"
    shutil.rmtree(pages, ignore_errors=True)
    for f in made["target"].glob("*.html"):                # the sample firm's own pages are not part of the library
        if f.stem not in {c["id"] for c in made["cats"]}:
            f.unlink()
    shutil.move(str(made["target"]), str(pages))
    shutil.rmtree(work, ignore_errors=True)
    total = sum(len(c["items"]) for c in made["cats"])
    (root / "index.html").write_text(design.ENV.get_template("_library.html").render(
        cats=made["cats"], total=total, kinds=len(made["cats"]), look=look, brands=BRANDS, built=datetime.now().strftime("%d %b %Y").lstrip("0"),
        credits=list({c["by"]: c for c in credits}.values()),
        looks=[(name, v["says"]) for name, v in looks.LOOKS.items()]), encoding="utf-8")
    (root / "library.json").write_text(json.dumps({"designs": total, "kinds": len(made["cats"]), "built": datetime.now().isoformat(timespec="minutes"),
                                                   "photographs": credits}, ensure_ascii=False, indent=1), encoding="utf-8")
    return root / "index.html"


def stale(root: Path = ROOT) -> bool:
    """True when the library on disk is older than the templates it is built from (or is not there)."""
    front = root / "index.html"
    if not front.exists():
        return True
    newest = max(f.stat().st_mtime for f in list((HERE / "templates").glob("*")) + [Path(__file__), HERE / "sections.py", HERE / "looks.py"])
    return front.stat().st_mtime < newest


def count() -> int:
    """How many designs the library holds (sections only; the openings and frame parts are counted when it is built)."""
    return sum(len(v) for v in sections.ALL.values())
