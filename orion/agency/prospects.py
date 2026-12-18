"""Who is worth pitching: which kind of business to look for, and how good a prospect each one found is.

Two judgements, both from things that can be counted, none from the language model:

  the sphere    when the owner names no business type, the one with the best expected return is chosen: what one
                customer is worth in that trade, how much its customers choose by the website, how often its sites
                are dated, how reachable its owners are, corrected by ORION's own record (how many of the sites it
                audited in that trade needed work, had an email, answered, became clients) and by how much of that
                trade in that place has been looked at already.

  the business  three scores from its own website and listing: NEED (the audit: how much is wrong), MEANS (signs it
                can afford the work: the trade, a team, years trading, accreditations, prices, several branches) and
                REACH (an email a person reads, or only a phone). FIT combines them, with the reasons in plain words.

MEANS is an estimate from public signs, not a credit check, and the answer to the owner says so.
"""
from __future__ import annotations

import re
from datetime import datetime

from .. import config, store
from . import LEADS, audit

# name (a business type the finder knows), what one customer is worth, how much customers choose by the website,
# how often the trade's sites are dated, how reachable the owner is by email: each 1 to 5. Then why, in a sentence.
SPHERES = [
    ("roofer", 5, 5, 4, 3, "a roof is a job of thousands and people compare a few websites before they ring anyone"),
    ("builder", 5, 4, 4, 3, "extensions and renovations are large jobs given to whoever looks most trustworthy"),
    ("dentist", 5, 5, 3, 4, "a private patient is worth a great deal over the years and chooses a practice largely by its website"),
    ("solicitor", 5, 4, 3, 4, "one client is worth thousands and looks the firm up before calling"),
    ("landscaper", 4, 4, 4, 3, "garden projects are large, visual jobs sold by pictures of past work"),
    ("architect", 4, 4, 3, 4, "commissions are large and the website is the portfolio"),
    ("boutique hotel", 4, 5, 3, 4, "every direct booking saves a booking-site commission, which a better site earns back quickly"),
    ("accountant", 4, 3, 4, 5, "a client stays for years, and accountants read and answer their email"),
    ("hvac", 4, 3, 4, 3, "heating and cooling installs are costly jobs won on enquiries"),
    ("funeral director", 4, 3, 4, 4, "families choose quickly and by the look of the website, and the sites are often very old"),
    ("vet", 4, 3, 3, 4, "clients stay for the life of the animal and search locally"),
    ("estate agent", 4, 4, 2, 4, "each instruction is worth a lot, though most agents already have modern sites"),
    ("guest house", 3, 5, 4, 4, "bookings come through the website, and many are years out of date"),
    ("plumber", 3, 4, 4, 3, "people pick from the first sites that look reliable, and the sites are often dated"),
    ("electrician", 3, 4, 4, 3, "work is won on enquiries from local search"),
    ("physiotherapist", 3, 4, 3, 4, "patients book a course of visits and look the clinic up first"),
    ("garage", 3, 3, 4, 3, "repeat customers and steady work, with sites that are often neglected"),
    ("optician", 3, 3, 3, 4, "repeat customers who search locally"),
    ("gym", 3, 4, 3, 3, "memberships are sold on first impressions"),
    ("beauty salon", 2, 4, 3, 3, "bookings are frequent but each is small"),
    ("driving school", 2, 3, 4, 3, "a steady stream of new pupils who search online"),
    ("restaurant", 2, 4, 3, 2, "the website matters, but margins are thin and owners are hard to reach"),
    ("hairdresser", 2, 3, 3, 2, "many small bookings and little budget for a website"),
    ("florist", 2, 3, 3, 3, "small orders and thin margins"),
    ("cafe", 1, 3, 3, 2, "small sales and little to spend on a website"),
]
BY_NAME = {s[0]: s for s in SPHERES}
# What the owner or the map calls a trade, to the sphere it is judged as.
ALIASES = {"construction company": "builder", "construction": "builder", "lawyer": "solicitor", "law firm": "solicitor", "hotel": "boutique hotel",
           "gardener": "landscaper", "car repair": "garage", "mechanic": "garage", "barber": "hairdresser", "spa": "beauty salon",
           "clinic": "physiotherapist", "chiropractor": "physiotherapist", "doctor": "physiotherapist", "carpenter": "builder",
           "painter": "builder", "locksmith": "plumber", "bakery": "cafe"}

# What each trade is called where the owner mostly works, for the web search that tops up the map's list: a search
# for "roofer Sofia" in English finds directories, one in Bulgarian finds roofers.
BULGARIAN = {"roofer": "ремонт на покриви фирма", "builder": "строителна фирма", "dentist": "дентална клиника", "solicitor": "адвокатска кантора",
             "landscaper": "озеленяване фирма", "architect": "архитектурно бюро", "boutique hotel": "бутиков хотел", "accountant": "счетоводна кантора",
             "hvac": "климатици монтаж фирма", "funeral director": "погребална агенция", "vet": "ветеринарна клиника",
             "estate agent": "агенция за недвижими имоти", "guest house": "къща за гости", "plumber": "водопроводчик ВиК услуги",
             "electrician": "електроуслуги фирма", "physiotherapist": "физиотерапия център", "garage": "автосервиз", "optician": "оптика",
             "gym": "фитнес зала", "beauty salon": "салон за красота", "driving school": "автошкола", "restaurant": "ресторант",
             "hairdresser": "фризьорски салон", "florist": "цветарски магазин", "cafe": "кафене"}
IN_BULGARIA = re.compile(r"bulgaria|българия|sofia|софия|plovdiv|пловдив|varna|варна|burgas|бургас|ruse|русе|stara zagora|стара загора|"
                         r"pleven|плевен|veliko|велико|blagoevgrad|благоевград|[а-я]{4,}", re.I)


def local_name(niche: str, location: str) -> str:
    """The trade in the language of the place, for searching there; '' when ORION has no word for it."""
    s = sphere_of(niche)
    return BULGARIAN.get(s[0], "") if s and IN_BULGARIA.search(location or "") else ""


ACCREDITED = re.compile(r"\b(iso\s?\d{4,5}|gas safe|niceic|napit|trustmark|fmb|federation of master builders|checkatrade|which\? trusted|"
                        r"cqc|gdc|bda|riba|rics|acca|icaew|aat|sra|law society|chas|constructionline|safe contractor|abta|"
                        r"камара на|сертификат|лиценз)\b", re.I)
COMPANY = re.compile(r"\b(ltd|limited|llp|plc|gmbh|inc|оод|еоод|ад|ет)\b\.?", re.I)
HIRING = re.compile(r"\b(careers|vacanc|we are hiring|we're hiring|join our team|кариери|работа при нас)\b", re.I)
SINCE = re.compile(r"\b(?:since|est\.?|established(?: in)?|founded(?: in)?|от|основана(?: през)?)\s+((?:19|20)\d\d)\b", re.I)
YEARS = re.compile(r"\b(?:over|more than|nearly|almost|над|повече от)?\s*(\d{1,3})\+?\s+(?:years|год(?:ини)?)\b", re.I)
PRICE = re.compile(r"(?:£|€|\$)\s?(\d[\d,]*)|(\d[\d ,.]*)\s?(?:лв|bgn|eur|gbp)\b", re.I)
CHEAP = re.compile(r"wix|weebly|godaddy|site123|jimdo|webnode|business\.site|wordpress\.com", re.I)
# Not a local business at all: a directory or a company-data seller that a web search turned up for the trade's name.
LISTING = re.compile(r"\b(business directory|company directory|companies in|list of companies|company database|b2b data|contact data|"
                     r"company profiles?|company data|data platform|business information|sales intelligence|lead generation|yellow pages|find a (?:builder|tradesman|dentist)|"
                     r"compare quotes|каталог на фирми|бизнес каталог|списък (?:на|с) фирми|фирми в)\b", re.I)
# Too big to buy a website from one person: it has a marketing department and a procurement process.
GROUP = re.compile(r"\b(worldwide|global leader|international group|group of companies|subsidiar(?:y|ies)|holding|холдинг|"
                   r"in \d{2,} countries|в \d{2,} държави|\d{1,3}[ ,.]?\d{3}\+? employees|над \d{3,} служители)\b", re.I)
GENERIC = re.compile(r"^(info|office|hello|contact|enquir\w*|admin|mail|sales|reception|support|team|booking\w*)@", re.I)


def sphere_of(niche: str) -> tuple | None:
    key = (niche or "").strip().lower()
    key = ALIASES.get(key, key)
    if key in BY_NAME:
        return BY_NAME[key]
    return next((s for name, s in BY_NAME.items() if name in key or key in name), None) if len(key) >= 4 else None


def prior(s: tuple) -> float:
    """0 to 100: how promising the trade is before ORION has any experience of it."""
    _, ticket, web, dated, reach, _ = s
    return (ticket * 0.40 + web * 0.25 + dated * 0.20 + reach * 0.15) / 5 * 100


def record(niche: str, leads: list[dict]) -> dict:
    """ORION's own experience of a trade: how its audited sites turned out."""
    floor = int(config.get("leads.min_opportunity", 35))
    mine = [l for l in leads if sphere_of(l.get("niche") or "") == sphere_of(niche)]
    n = len(mine)
    return {"audited": n, "needed": sum(l["score"] >= floor for l in mine), "email": sum(bool(l["emails"]) for l in mine),
            "answered": sum(l["status"] in ("replied", "won") for l in mine), "won": sum(l["status"] == "won" for l in mine)}


def rank(location: str = "", leads: list[dict] | None = None) -> list[dict]:
    """Every sphere with its expected worth here and now, best first."""
    leads = store.list_leads(limit=2000) + store.list_leads("dismissed", 2000) if leads is None else leads
    place = (location or "").strip().lower()
    out = []
    for s in SPHERES:
        r = record(s[0], leads)
        worth = prior(s)
        if r["audited"] >= 4:                              # enough of its own experience to weigh against the prior
            seen = (r["needed"] / r["audited"]) * 60 + (r["email"] / r["audited"]) * 40
            worth = worth * 0.6 + seen * 0.4 + min(15, r["answered"] * 5 + r["won"] * 10)
        here = sum(1 for l in leads if sphere_of(l.get("niche") or "") == s and place and place.split(",")[0] in (l.get("location") or "").lower())
        out.append({"niche": s[0], "worth": round(worth - min(40, here * 5), 1), "prior": round(prior(s), 1), "why": s[5], "record": r, "here": here})
    return sorted(out, key=lambda x: -x["worth"])


def choose(location: str = "", leads: list[dict] | None = None) -> dict:
    """The sphere to look in when the owner named none, with the reason in a sentence he can repeat."""
    best = rank(location, leads)[0]
    r, said = best["record"], f"I chose {best['niche']}s: {best['why']}."
    if r["audited"] >= 4:
        said += f" Of the {r['audited']} I have audited before, {r['needed']} needed real work and {r['email']} had a public email."
    if best["here"]:
        said += f" ({best['here']} here are already saved, so this run looks for the ones not yet seen.)"
    return dict(best, said=said)


def where(leads: list[dict] | None = None) -> str:
    """Where to look when the owner named no place: his setting, else the place most of his leads are in."""
    fixed = str(config.get("leads.default_location", "") or "").strip()
    if fixed:
        return fixed
    leads = store.list_leads(limit=500) if leads is None else leads
    places = [l["location"] for l in leads if l.get("location")]
    return max(set(places), key=places.count) if places else ""


def _text(domain: str) -> tuple[dict, str]:
    """A saved site's content and all its words in one string."""
    c = (audit.load(LEADS / domain) or {}).get("content") or {}
    return c, words_of(c)


def words_of(c: dict) -> str:
    words = [c.get("title", "")] + list(c.get("footerText") or [])
    for pg in [c] + list(c.get("site") or []):
        for b in pg.get("flow") or []:
            words.append(b.get("text") or "")
            words += [x.get("title", "") + " " + " ".join(x.get("lines", [])) for x in b.get("items", []) if isinstance(x, dict)]
            words += [x for x in b.get("items", []) if isinstance(x, str)]
    return " ".join(w for w in words if w)


def evaluate(lead: dict, content: dict | None = None, text: str | None = None) -> dict:
    """How good a prospect this business is: {"fit", "need", "means", "reach", "verdict", "reasons"}.

    verdict: "pitch" (worth a redesign and an email), "maybe" (worth a look by the owner), "skip" (and why)."""
    if content is None or text is None:
        content, text = _text(lead["domain"])
    facts, now = lead.get("facts") or {}, datetime.now().year
    floor = int(config.get("leads.min_opportunity", 35))
    need = int(lead.get("score") or 0)
    why_need = list(lead.get("issues") or [])[:2]
    if facts.get("copyrightYear") and now - int(facts["copyrightYear"]) >= 4:
        why_need.append(f"the site still says © {facts['copyrightYear']}")

    s = sphere_of(lead.get("niche") or "")
    # The trade sets where a business starts (22 to 62); what its own site shows moves it from there. Started higher,
    # every roofer came out between 71 and 95 and the score told two of them apart no better than a coin.
    means, signs = (22 + s[1] * 8 if s else 40), []
    if s:
        signs.append({5: "a high-value trade", 4: "a well-paid trade", 3: "a mid-value trade"}.get(s[1], "a low-margin trade"))
    people = max((len(b["items"]) for pg in [content] + list(content.get("site") or []) for b in pg.get("flow") or []
                  if b["t"] == "cards" and pg.get("kind") == "team"), default=0)
    if people >= 3:
        means += 14 if people >= 8 else 8
        signs.append(f"a team of {people} on the site")
    pages = len(content.get("site") or [])
    if pages >= 6:
        means += 5
        signs.append(f"a {pages + 1} page site already")
    founded = [int(y) for y in SINCE.findall(text)]
    years = max([now - min(founded)] if founded else [0]) or max((int(n) for n in YEARS.findall(text) if 3 <= int(n) <= 200), default=0)
    if years >= 10:
        means += 8
        signs.append(f"trading about {years} years")
    seals = list(dict.fromkeys(m.group(0).upper() if len(m.group(0)) <= 6 else m.group(0).title() for m in ACCREDITED.finditer(text)))
    if seals:
        means += 5
        signs.append("accredited (" + ", ".join(seals[:3]) + ")")
    if COMPANY.search(lead.get("name") or "") or COMPANY.search(" ".join(content.get("footerText") or [])):
        means += 4
        signs.append("a registered company")
    if len(lead.get("phones") or []) >= 2:
        means += 4
        signs.append("more than one phone line")
    if HIRING.search(text) or any(HIRING.search(l.get("label", "")) for l in content.get("navLinks") or []):
        means += 5
        signs.append("hiring")
    prices = [int(re.sub(r"\D", "", a or b) or 0) for a, b in PRICE.findall(text)]
    top = max((p for p in prices if p < 200_000), default=0)
    if top >= 1000:
        means += 8
        signs.append(f"sells work priced up to {top:,}")
    elif top >= 300:
        means += 4
    rating = content.get("rating") or {}
    if int(rating.get("count") or 0) >= 50:
        means += 6
        signs.append(f"{rating['count']} reviews")
    if CHEAP.search(str(facts.get("generator") or "") + " " + lead.get("domain", "")):
        means -= 8
        signs.append("built on a free site builder, so little has been spent on it so far")
    means = max(5, min(95, means))

    emails = lead.get("emails") or []
    named = [e for e in emails if not GENERIC.search(e)]
    reach, how = (88, f"a named email ({named[0]})") if named else (70, f"a public email ({emails[0]})") if emails else \
                 (40, "a phone number only, so it has to be a call") if lead.get("phones") else (10, "no email or phone found")

    fit = round(need * 0.45 + means * 0.35 + reach * 0.20)
    head = " ".join([lead.get("name") or "", content.get("title", ""), text[:1500]])
    if LISTING.search(head):
        verdict, lead_reason = "skip", "this looks like a directory or a company-data site, not a business of this kind"
    elif len(GROUP.findall(text)) >= 2 or re.search(r"\b(group|holding|холдинг|груп)\b", lead.get("name") or "", re.I) and GROUP.search(text):
        verdict, lead_reason = "maybe", "a large group: it buys through a marketing department, not from one designer"
    elif facts.get("taken_over"):
        verdict, lead_reason = "maybe", "their address now shows something else entirely: ring them, there is no site of theirs to redesign"
    elif need < floor:
        verdict, lead_reason = "skip", f"their site is in good shape (need {need} of 100), so there is little to offer"
    elif reach < 40:
        verdict, lead_reason = "skip", "there is no way to reach them"
    elif fit >= 55 and means >= 45:
        verdict, lead_reason = "pitch", ""
    else:
        verdict, lead_reason = "maybe", "" if means >= 45 else "few signs that they would spend on a website"
    reasons = ([lead_reason] if lead_reason else []) + \
              ([f"needs it: {'; '.join(why_need)}"] if why_need and verdict != "skip" else []) + \
              ([f"can likely pay: {', '.join(signs[:4])}"] if signs else ["nothing on the site says how big they are"]) + [f"reach: {how}"]
    return {"fit": fit, "need": need, "means": means, "reach": reach, "verdict": verdict, "reasons": reasons}
