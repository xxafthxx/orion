"""The first email to a lead: written from what was measured on that lead's own site, in English or Bulgarian.

Two ways to write it, and the reason for both:

- From templates. Every problem the audit can find has its sentence here in both languages, with the measured
  number in it, so a Bulgarian email is correct Bulgarian without asking the local model for any (it has written
  Russian words before). This is the first draft in Bulgarian and the fallback in English.
- By the local model, for English first drafts and for a redraft in the owner's own words ("shorter", "less formal",
  "mention the cookie notice"). Its text is kept only if it invents no number, stays in the language asked for and
  keeps to the rules; otherwise the template version is used and the reason is said.

What a redraft can always do, model or not: change the language, the length, the tone, which problem leads, and
whether the redesign is mentioned. Earlier drafts are kept in the lead's folder (`email-history.jsonl`).

Never written by the model: the link, the signature, the opt-out line. ORION never sends anything.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

OPT_OUT = {"en": "If this is not of interest, just say so and I will not write again.",
           "bg": "Ако това не Ви интересува, просто ми кажете и няма да Ви пиша повече."}

# Every finding of audit._checks in Bulgarian: (pattern on the English title, Bulgarian title, why it costs customers).
# {n} is the number measured on their site.
BG = [
    (r"The site is not built for phones", "Сайтът не е пригоден за телефон",
     "На телефон се показва като смалена версия за компютър и посетителите трябва да увеличават с пръсти, за да прочетат нещо."),
    (r"Parts of the page are cut off on a phone", "Части от страницата се отрязват на телефон",
     "Текст и снимки излизат извън екрана и посетителите от телефон не могат да ги видят."),
    (r"The page is wider than a phone screen", "Страницата е по-широка от екрана на телефона",
     "Посетителите трябва да плъзгат настрани, а част от съдържанието остава скрита."),
    (r"(\d+)% of links and buttons are too small to tap", "{n}% от връзките и бутоните са твърде малки за натискане с пръст",
     "Малките бутони се уцелват трудно, човек натиска грешното място и се отказва."),
    (r"Much of the text is too small to read on a phone", "Голяма част от текста е твърде дребна за четене на телефон",
     "Дребният текст изморява на малък екран."),
    (r"Slow to load: ([\d.]+) seconds", "Сайтът се зарежда бавно: {n} секунди",
     "Хората затварят страница, която ги кара да чакат, преди да са видели какво предлагате."),
    (r"Takes ([\d.]+) seconds to load", "Зареждането отнема {n} секунди",
     "Няколко секунди чакане са достатъчни част от посетителите да се върнат към резултатите от търсенето."),
    (r"The main content takes ([\d.]+) seconds to appear", "Основното съдържание се появява след {n} секунди",
     "Толкова време посетителят гледа празна или недовършена страница."),
    (r"Heavy page: ([\d.]+) MB to download", "Страницата е тежка: {n} MB",
     "През мобилен интернет това е бавно и изразходва данните на посетителя."),
    (r"The page is ([\d.]+) MB", "Страницата е {n} MB", "По-тежка е от необходимото и това я бави през мобилен интернет."),
    (r"(\d+) pictures are far larger than they are shown", "{n} снимки са много по-големи, отколкото се показват",
     "Браузърът изтегля големи файлове и после ги смалява, което губи време."),
    (r"The page jumps around while it loads", "Страницата подскача, докато се зарежда",
     "Съдържанието се мести под пръста и човек натиска не това, което е искал."),
    (r"No secure connection \(HTTPS\)", "Няма защитена връзка (HTTPS)",
     "Браузърите изписват „Незащитено“ до адреса, което отблъсква хората да се свържат с Вас."),
    (r"Some content loads over an insecure connection", "Част от съдържанието се зарежда през незащитена връзка",
     "Браузърите могат да го блокират или да покажат предупреждение."),
    (r"The footer still says © (\d{4})", "В края на страницата още пише © {n}",
     "Това създава впечатление, че фирмата вече не работи активно."),
    (r"(\d+) broken picture\(s\)", "Снимки, които не се зареждат: {n}", "Липсващите снимки карат сайта да изглежда изоставен."),
    (r"No icon in the browser tab", "Няма иконка в раздела на браузъра", "Дребен детайл, но сайтът изглежда недовършен."),
    (r"Uses old embedded plug-ins", "Използва стари вградени добавки", "Съвременните браузъри вече не ги показват."),
    (r"The page tells Google not to list it", "Страницата казва на Google да не я показва",
     "Така тя изобщо не може да се появи в резултатите от търсене."),
    (r"No proper page title", "Няма истинско заглавие на страницата", "Заглавието е синият ред, който хората виждат в Google."),
    (r"No description for Google", "Няма описание за Google",
     "Google сам избира текста под връзката към Вас и той рядко е най-добрият."),
    (r"No main heading", "Няма основно заглавие",
     "Нито посетителите, нито търсачките разбират от пръв поглед за какво е страницата."),
    (r"No business details for Google", "Няма данни за фирмата във вид, който Google чете",
     "Google не получава адреса, работното време и телефона Ви по начина, по който ги използва за местните резултати."),
    (r"Most pictures have no description", "Повечето снимки нямат описание",
     "Търсачките и екранните четци не разбират какво показват."),
    (r"Very little text on the page", "На страницата има много малко текст",
     "Google няма с какво да я свърже с това, което хората търсят."),
    (r"No preview when the site is shared", "Няма изглед при споделяне на сайта",
     "Връзка, споделена във Facebook или Viber, се показва без снимка и заглавие."),
    (r"No clear next step near the top", "Няма ясна следваща стъпка в горната част",
     "Посетител, готов да се свърже с Вас, трябва да търси как."),
    (r"The phone number cannot be tapped to call", "Телефонният номер не може да се натисне за обаждане",
     "На телефон хората очакват да натиснат номера, а тук трябва да го преписват."),
    (r"No contact form and no email link", "Няма форма за контакт, нито връзка за имейл",
     "Хората, които предпочитат да не звънят, нямат лесен начин да Ви пишат."),
    (r"No customer reviews shown", "Не се виждат отзиви от клиенти",
     "Новите посетители търсят доказателство, че други са останали доволни."),
    (r"No map or directions", "Няма карта или упътване", "Местните клиенти искат да видят къде се намирате."),
    (r"Built with outdated techniques", "Сайтът е направен с остарели техники",
     "Затова изглежда остарял и трудно се нагажда към телефон."),
    (r"(\d+)% of the text is hard to read against its background", "{n}% от текста се чете трудно върху фона си",
     "Слабият контраст изморява очите, особено навън на телефон."),
    (r"(\d+) different typefaces", "Използвани са {n} различни шрифта", "Твърде много шрифтове правят страницата да изглежда разхвърляна."),
    (r"No pictures at all", "Няма нито една снимка", "Снимки на работата, екипа или обекта Ви бързо създават доверие."),
    (r"This address now shows gambling content", "На този адрес вече се показва хазартно съдържание",
     "Домейнът изглежда е изтекъл и е поет от друг, така че търсещите Вашата фирма виждат реклами за залози."),
]
# Which part of the site an instruction is about, in either language -> the audit's area.
FOCUS = {"mobile": r"phone|mobile|телефон|мобил", "speed": r"speed|slow|fast|load|бърз|бавн|зарежд|скорост",
         "trust": r"trust|secure|https|довери|сигурн|защит", "google": r"google|search|seo|гугъл|търс",
         "enquiries": r"enquir|contact|call|form|запитван|контакт|обажд|форма", "design": r"design|look|дизайн|изглед|шрифт",
         "accessibility": r"accessib|wcag|достъпност"}
# Letters and words that are Russian and never Bulgarian: a Bulgarian draft containing one is not used.
RUSSIAN = re.compile(r"[ыэё]|\b(что|это|этот|для|если|очень|можно|будет|также|чтобы|который|которые|сейчас|только|"
                     r"здравствуйте|пожалуйста|спасибо|сайте|ваш сайт на)\b", re.I)
BG_SUBJECT = {"mobile": "{d} на телефон", "speed": "Скоростта на {d}", "trust": "Сигурността на {d}",
              "google": "{d} в Google", "enquiries": "Запитванията през {d}", "design": "Видът на {d}",
              "accessibility": "Достъпността на {d}", "": "Няколко наблюдения за {d}"}
EN_SUBJECT = {"mobile": "{d} on a phone", "speed": "How fast {d} loads", "trust": "How {d} looks to a new visitor",
              "google": "{d} on Google", "enquiries": "Enquiries through {d}", "design": "The look of {d}",
              "accessibility": "Accessibility of {d}", "": "A few things about {d}"}


def bulgarian(finding: dict) -> dict | None:
    """The finding in Bulgarian with its measured number (decimal comma), or None for a title this table does not know."""
    for rx, title, why in BG:
        m = re.fullmatch(rx, finding.get("title", "").strip())
        if m:
            n = m.group(1).replace(".", ",") if m.groups() else ""
            return {**finding, "title": title.format(n=n), "why": why}
    return None


def options(instruction: str) -> dict:
    """What a redraft asks for that needs no model: language, length, tone, the problem to lead with, the redesign."""
    t = (instruction or "").lower()
    lang = "bg" if re.search(r"bulgarian|на български|български|in bg\b", t) else "en" if re.search(r"english|на английски|английски", t) else ""
    return {"language": lang,
            "short": bool(re.search(r"short|brief|concise|crisp|по-?\s?кратк|кратко|накратко|съкрати", t)),
            "long": bool(re.search(r"longer|more detail|detailed|подробн|по-дълг", t)),
            "formal": bool(re.search(r"formal|официал|учтив", t)) and not re.search(r"less formal|informal|не толкова официал", t),
            "friendly": bool(re.search(r"friendl|warm|casual|less formal|informal|приятелск|по-топл|непринуден|не толкова официал", t)),
            "focus": next((k for k, rx in FOCUS.items() if re.search(rx, t)), ""),
            "no_redesign": bool(re.search(r"(without|no|don'?t mention|drop|remove)\b.{0,25}(redesign|concept|preview)|без (редизайн|новия вариант|пример)", t))}


def material(lead: dict, folder: Path, audit: dict | None) -> dict:
    """Everything true about this lead that an email may use. Numbers come from here and nowhere else."""
    audit = audit or {}
    facts = lead.get("facts") or {}
    findings = audit.get("findings") or [{"title": t, "why": "", "area": "", "points": 0} for t in lead.get("issues") or []]
    judged = (facts.get("redesign") or {}).get("judged") or {}
    a11y = None
    try:
        a11y = json.loads((folder / "accessibility.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return {"name": lead.get("name") or lead["domain"], "domain": lead["domain"], "niche": lead.get("niche") or "",
            "location": lead.get("location") or "", "cyrillic": bool((audit.get("content") or {}).get("cyrillic")),
            "findings": findings, "link": (facts.get("preview") or {}).get("url", ""),
            "picture": (folder / "compare.jpg").exists(),
            "before": judged.get("before"), "after": judged.get("after"), "better": bool(judged.get("better")),
            "accessibility": ({"rules": a11y["rules_failed"], "serious": a11y["serious_or_critical"],
                               "top": [r["help"] for r in a11y.get("rules", [])[:2]]} if a11y and a11y.get("rules_failed") else None)}


def _pick(m: dict, o: dict) -> list[dict]:
    """The problems to name: the area asked for first, then the most costly. One if short, three if long, else two."""
    fs = sorted(m["findings"], key=lambda f: (f.get("area") != o["focus"] if o["focus"] else False, -f.get("points", 0)))
    return fs[:1 if o["short"] else 3 if o["long"] else 2]


def _named(m: dict) -> bool:
    """A business name fit to print: short, and not just the address again."""
    n = m["name"].strip()
    return 2 < len(n) <= 40 and n.lower().replace(" ", "") not in m["domain"].lower() and m["domain"].split(".")[0] != n.lower()


def focus_found(m: dict, focus: str) -> bool:
    """Did the audit find anything in the area the owner wants the email to be about?"""
    return bool(m["accessibility"]) if focus == "accessibility" else any(f.get("area") == focus for f in m["findings"])


def template(m: dict, lang: str, o: dict) -> str:
    """The email built from fixed sentences and this lead's own findings. Always correct, never inventive."""
    picked, d = _pick(m, o), m["domain"]
    measured = m["before"] is not None and m["after"] is not None and m["better"] and not o["no_redesign"]
    a11y = m["accessibility"] if o["focus"] == "accessibility" else None
    if lang == "bg":
        rows = [bulgarian(f) for f in picked]
        rows = [r for r in rows if r]
        hello = "Уважаеми дами и господа," if o["formal"] else "Здравейте,"
        lead_in = ((f"Разгледах сайта на {m['name']} ({d}) и " if _named(m) else f"Разгледах сайта Ви {d} и ")
                   + ("едно нещо ми направи впечатление." if len(rows) == 1 else
                                                   "няколко неща ми направиха впечатление." if rows else
                                                   "имам няколко предложения как да работи по-добре за Вас."))
        points = (f"{rows[0]['title']}. {rows[0]['why']}" if len(rows) == 1 else
                  "\n".join(f"{i}. {r['title']}. {r['why']}" for i, r in enumerate(rows, 1)))
        extra = (f"Автоматичната проверка за достъпност (WCAG 2.1) показва {a11y['rules']} нарушени правила на "
                 f"страницата, от които {a11y['serious']} сериозни." if a11y else "")
        if o["no_redesign"] or not (m["link"] or m["picture"]):
            offer = "Мога да Ви изпратя кратък писмен преглед с това, което може да се поправи."
        elif m["link"]:
            offer = ("Направих примерен нов вариант на сайта Ви с Вашите текстове и снимки. Връзката по-долу отваря "
                     "работеща страница, която можете да пробвате и на телефона си.")
        else:
            offer = ("Направих примерен нов вариант на сайта Ви с Вашите текстове и снимки. Прилагам снимка „преди и "
                     "след“ и мога да Ви изпратя връзка към работещата страница.")
        if measured:
            offer += f" По същите проверки новият вариант получава {m['after']} от 100 срещу {m['before']} за сегашния сайт."
        ask = "Бихте ли желали да Ви го изпратя?" if o["formal"] else "Желаете ли да го видите?"
        subject = BG_SUBJECT[o["focus"] if o["focus"] in BG_SUBJECT else ""].format(d=d)
    else:
        rows = picked
        hello = "Dear Sir or Madam," if o["formal"] else "Hello,"
        found = (f"I came across {m['name']} while looking at {m['niche']} websites in {m['location']}. "
                 if _named(m) and m["niche"] and m["location"] and not o["short"] else "")
        lead_in = (found + (f"I looked at the {m['name']} website ({d}) and " if _named(m) and not found else
                            f"I looked at your website {d} and ")
                   + ("one thing stood out." if len(rows) == 1 else
                                                          "a few things stood out." if rows else
                                                          "have a few suggestions for making it work harder for you."))
        fix = lambda r: f" The fix: {r['fix']}" if o["long"] and r.get("fix") else ""  # noqa: E731
        points = (f"{rows[0]['title']}. {rows[0].get('why', '')}{fix(rows[0])}".rstrip() if len(rows) == 1 else
                  "\n".join(f"{i}. {r['title']}. {r.get('why', '')}{fix(r)}".rstrip() for i, r in enumerate(rows, 1)))
        extra = (f"An automated accessibility check (WCAG 2.1) finds {a11y['rules']} failing rules on the page, "
                 f"{a11y['serious']} of them serious." if a11y else "")
        if o["no_redesign"] or not (m["link"] or m["picture"]):
            offer = "I can send you a short written review with the fixes."
        elif m["link"]:
            offer = ("I put together a redesign concept of your website from your own text and photos. The link below "
                     "opens the working page, so you can try it on your phone.")
        else:
            offer = ("I put together a redesign concept of your website from your own text and photos. A before and after "
                     "picture is attached, and I can send a link to the working page.")
        if measured:
            offer += f" On the same checks the concept scores {m['after']} out of 100 against {m['before']} for the current site."
        ask = "Would you like me to send it?" if o["formal"] else "Would you like to see it?"
        subject = EN_SUBJECT[o["focus"] if o["focus"] in EN_SUBJECT else ""].format(d=d)
    body = "\n\n".join(x for x in (hello, lead_in, points, extra, offer + " " + ask) if x)
    return f"Subject: {subject}\n\n{body}" if lang == "en" else f"Тема: {subject}\n\n{body}"


def acceptable(text: str, lang: str, source: str) -> str:
    """Why a model's draft cannot be used, or '' when it can."""
    if len(text) < 180 or not re.match(r"(subject|тема)\s*:", text.strip(), re.I):
        return "it did not come back as an email with a subject line"
    if any(n not in source for n in re.findall(r"\d+(?:[.,]\d+)?", text)):
        return "it contained a number that was not measured on their site"
    cyr = len(re.findall(r"[а-яА-Я]", text)) / max(1, len(re.findall(r"[A-Za-zа-яА-Я]", text)))
    if lang == "bg" and (cyr < 0.7 or RUSSIAN.search(text)):
        return "the Bulgarian had Russian or English in it"
    if lang == "en" and cyr > 0.05:
        return "it was not in English"
    if re.search(r"https?://|www\.", text):
        return "it wrote a web address itself"
    return ""


def _write(system: str, prompt: str) -> str:
    from .. import llm
    return llm.write(system, prompt)


def compose(lead: dict, folder: Path, audit: dict | None, signature: str, language: str = "", instruction: str = "",
            previous: str = "") -> dict:
    """Write or rewrite the email. Returns {text, language, how, note}: `how` is 'model' or 'template'."""
    m, o = material(lead, folder, audit), options(instruction)
    missed = ""
    if o["focus"] and not focus_found(m, o["focus"]):
        missed = (f"Nothing about {o['focus']} was found on their site, so the email leads with the costliest problem "
                  "that was found.")
        o["focus"] = ""
    lang = language if language in ("bg", "en") else o["language"] or _language_of(previous) or ("bg" if m["cyrillic"] else "en")
    base = template(m, lang, o)
    facts_text = json.dumps({k: m[k] for k in ("name", "domain", "niche", "location", "before", "after")}, ensure_ascii=False) \
        + " " + " ".join(f"{f['title']} {f.get('why', '')}" for f in m["findings"]) + " " + base
    covered = {k: v for k, v in o.items() if v}
    free = bool(instruction.strip()) and not _only_knobs(instruction, covered)
    text, how, note = base, "template", ""
    # The model writes English first drafts, and any redraft that asks for more than the switches above can give.
    if (lang == "en" and not instruction.strip()) or free:
        system = (
            "You write a short, honest first email from a freelance web designer to a small business owner. Plain text, "
            + ("40 to 70 words" if o["short"] else "110 to 160 words" if o["long"] else "70 to 110 words")
            + ". Specific and calm: no hype, no flattery, no emojis, no exclamation marks, no dashes, no invented facts, "
            "numbers, prices or statistics. Use only what is in FACTS, and keep its measured figures exactly as they are "
            "(a percentage, a number of seconds, a score out of 100): they are what makes the email about this business. "
            "The first line is the subject ("
            + ("'Тема: ...'" if lang == "bg" else "'Subject: ...'") + ", under 8 words, about their website). Do not write "
            "a web address, a sign-off, a name or contact details: they are added afterwards. After the subject line, open "
            + ("with 'Здравейте,' on its own line. " if lang == "bg" else "with 'Hello,' on its own line. ")
            + ""
            + ("Write in Bulgarian, in the polite form (Вие, Ви, Вашия), in ordinary Bulgarian words. "
               if lang == "bg" else "Write in British English. ")
            + ("Follow the owner's INSTRUCTION for this rewrite; where it conflicts with these rules, the rules win. " if instruction.strip() else ""))
        prompt = ("FACTS about " + m["name"] + ":\n" + base
                  + (f"\n\nCURRENT DRAFT:\n{_strip(previous, signature)}" if previous else "")
                  + (f"\n\nINSTRUCTION: {instruction.strip()}" if instruction.strip() else "")
                  + "\n\nWrite the email now.")
        try:
            got = _clean(_write(system, prompt))
            why = acceptable(got, lang, facts_text + " " + instruction)
            if why:
                note = f"The model's version was not used because {why}; this is the version built from the audit."
            else:
                text, how = got, "model"
        except Exception as e:  # noqa: BLE001  (the model is busy or absent)
            note = f"The model could not be reached ({str(e)[:60]}); this is the version built from the audit."
        if how == "template" and free:
            note += " The switches I can apply without it are language, length, tone, which problem comes first and whether the redesign is mentioned."
    if m["link"] and not o["no_redesign"]:
        text = f"{text}\n\n{m['link']}"                      # added by code so the address is never mistyped
    return {"text": f"{text}\n\n{signature}\n\n{OPT_OUT[lang]}".replace("\n\n\n", "\n\n"), "language": lang, "how": how,
            "note": " ".join(x for x in (missed, note.strip()) if x), "options": covered}


def _only_knobs(instruction: str, covered: dict) -> bool:
    """True when the instruction asks for nothing beyond the switches (so no model is needed)."""
    t = instruction.lower()
    for rx in (*FOCUS.values(), r"bulgarian|на български|български|english|на английски|английски|in bg",
               r"shorter|short|brief|concise|crisp|по-?\s?кратк\w*|кратко|накратко|съкрати\w*", r"longer|more detail\w*|detailed|подробн\w*|по-дълг\w*",
               r"less formal|more formal|informal|formal|официал\w*|учтив\w*|не толкова", r"friendl\w*|warm\w*|casual|приятелск\w*|по-топл\w*|непринуден\w*",
               r"(without|no|don'?t mention|drop|remove)\b.{0,25}(redesign|concept|preview)|без (редизайн\w*|новия вариант|пример\w*)"):
        t = re.sub(rx, " ", t)
    left = re.sub(r"\b(make|it|the|email|draft|redraft|rewrite|write|please|and|a|bit|more|about|their|in|on|to|focus|lead|with|"
                  r"start|page|problem|version|me|for|this|that|one|again|направи|го|имейла|имейл|писмото|пренапиши|напиши|моля|и|по|"
                  r"малко|за|на|в|с|да|е|бъде|версия|отново|проблема|страницата)\b", " ", t)
    return bool(covered) and len(re.sub(r"[\W_]+", "", left)) < 4


def _language_of(text: str) -> str:
    if not text:
        return ""
    return "bg" if len(re.findall(r"[а-яА-Я]", text)) > len(re.findall(r"[A-Za-z]", text)) else "en"


def _strip(draft: str, signature: str = "") -> str:
    """A saved draft without what code added to it (link, signature, opt-out), for showing to the model."""
    body = draft
    for line in OPT_OUT.values():
        body = body.split(line)[0]
    first = (signature.strip().splitlines() or [""])[0]
    if first and first in body:
        body = body[:body.rindex(first)]
    return re.sub(r"\n\s*https?://\S+\s*", "\n", body).strip()[:1800]


def _clean(text: str) -> str:
    text = re.sub(r"^```\w*|```$", "", text.strip(), flags=re.M).strip()
    return re.sub(r"\n(best|kind regards|regards|thanks|sincerely|поздрави|с уважение)[\s\S]*$", "", text, flags=re.I).strip()


def remember(folder: Path, result: dict, instruction: str) -> None:
    """Keep the draft that is about to be replaced, with what was asked, so nothing the owner liked is lost."""
    current = folder / "email.txt"
    if current.exists():
        with open(folder / "email-history.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps({"replaced_at": datetime.now().isoformat(timespec="seconds"), "then_asked": instruction,
                                "text": current.read_text(encoding="utf-8")}, ensure_ascii=False) + "\n")
    current.write_text(result["text"], encoding="utf-8")
