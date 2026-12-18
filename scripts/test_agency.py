"""The client pipeline without the web: scoring, colour, the no-invented-facts guard, and the redesign itself.

Run: .venv\\Scripts\\python.exe -m unittest scripts.test_agency -v
The page test builds all three art directions from a made-up business and opens each in headless Chrome at desktop
and phone size: a redesign that overflows, loses its heading or cuts off a button fails here, not at a client.
"""
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from orion.agency import audit, builds, design, looks, models3d, pages, prospects, publish, render, sections, stock  # noqa: E402
from orion.tools import leads  # noqa: E402

DESKTOP = {"title": "Smith Plumbing | Leeds", "description": "", "lang": "en", "viewport": True, "cutOff": 0,
           "generator": "", "noindex": False, "og": False, "ogImage": False, "favicon": True, "h1": 1, "h1text": "Welcome",
           "h2": 2, "copyrightYear": 2019, "layoutTables": 0, "oldTags": 0, "plugins": 0, "imgs": 6, "imgsNoAlt": 5,
           "imgsBroken": 0, "imgsOversized": 0, "cta": False, "telLinks": 0, "phoneInText": True, "mailLinks": 0,
           "forms": 0, "reviews": False, "localSchema": False, "analytics": False, "map": False, "mixed": 0, "words": 400,
           "gambling": 0, "lowContrast": 0.05, "smallText": 0.1, "families": ["arial"], "taps": 20, "tinyTaps": 2,
           "overflow": False, "pageHeight": 3000, "ttfb": 200, "dcl": 900, "load": 7400, "lcp": 2100, "cls": 0.02,
           "requests": 40, "bytes": 1_200_000, "imgBytes": 800_000}

_real_search = stock.search


def setUpModule():
    """No test here goes to the internet for photographs: the search finds nothing unless a test says otherwise."""
    stock.search = lambda query, count=5: []


def tearDownModule():
    stock.search = _real_search


def h(level, text):
    return {"t": "h", "level": level, "text": text}


def para(text):
    return {"t": "p", "text": text}


ABOUT = ("Smith & Sons Plumbing has looked after homes in Leeds since 1998. We repair boilers, fit bathrooms and clear "
         "drains, and we always give a written quote before any work starts.")
CONTENT = {
    "siteName": "", "title": "Home | Smith & Sons Plumbing", "lang": "en", "cyrillic": False, "domain": "smith.example",
    "url": "https://smith.example/", "logo": None, "colors": [{"c": "rgb(20, 90, 200)", "w": 300, "role": "button"},
                                                              {"c": "rgb(0, 0, 0)", "w": 900, "role": "header"}],
    "flow": [h(1, "Plumbers in Leeds since 1998"), para("Family firm. Call 0113 496 0000 for a free written quote today.")],
    "footerText": [], "cards": [], "lists": [], "images": [], "files": {},
    "quotes": [{"text": "Turned up on time and fixed the leak in half an hour. Would use again.", "author": "J. Patel"}],
    "phones": ["0113 496 0000"], "emails": ["office@smith.example"], "address": "1 High Street, Leeds LS1 1AA",
    "hours": ["Mon to Fri 8:00 to 18:00"], "rating": None,
    "site": [
        {"label": "ABOUT US", "url": "https://smith.example/about", "kind": "about", "title": "About", "h1": "Plumbers in Leeds",
         "flow": [h(6, "ABOUT US"), h(2, "A family firm"), para(ABOUT), h(2, "Accreditations"),
                  {"t": "ul", "items": ["Gas Safe registered", "Fully insured"]}]},
        {"label": "Services", "url": "https://smith.example/services", "kind": "services", "title": "Services", "h1": "Plumbers in Leeds",
         "flow": [h(3, "Boiler repairs"), para("Gas Safe engineers for every make of boiler, usually the same day."),
                  h(3, "Bathroom fitting"), para("From a new tap to a full refit, with a written quote first."),
                  h(3, "Blocked drains"), para("Cleared the same day in most cases, with no call-out charge.")]},
        {"label": "Prices", "url": "https://smith.example/prices", "kind": "prices", "title": "Prices", "h1": "Plumbers in Leeds",
         "flow": [h(2, "Our prices"), para("ALL PRICES INCLUDE VAT. A WRITTEN QUOTE IS GIVEN BEFORE ANY WORK STARTS."),
                  {"t": "table", "rows": [["Boiler service", "£80"], ["Tap replaced", "£60"]], "text": "x"}]},
    ],
}


def site(content=None):
    """The inner pages and services of the fixture, as build() works them out."""
    c = content or CONTENT
    labels = design.LABELS["en"]
    inner = pages.build(c, labels)
    return c, inner, design.home_services(c, inner), labels


class Scoring(unittest.TestCase):
    def test_findings_are_plain_and_scored(self):
        phone = dict(DESKTOP, viewport=False)
        found = audit._checks(DESKTOP, phone, https=False)
        titles = [f["title"] for f in found]
        self.assertIn("The site is not built for phones", titles)
        self.assertIn("No secure connection (HTTPS)", titles)
        self.assertIn("The phone number cannot be tapped to call", titles)
        self.assertTrue(any("7.4 seconds" in t for t in titles))
        self.assertTrue(all(f["why"] and f["fix"] for f in found))
        scores = audit.score(found)
        self.assertEqual(scores["areas"]["mobile"], 40)
        self.assertLess(scores["health"], 60)
        self.assertGreater(leads.opportunity(found), 60)

    def test_a_sound_site_is_not_a_prospect(self):
        good = dict(DESKTOP, description="Plumbers in Leeds", og=True, copyrightYear=None, imgsNoAlt=0, cta=True,
                    telLinks=2, forms=1, reviews=True, localSchema=True, map=True, load=1500)
        found = audit._checks(good, good, https=True)
        self.assertEqual(found, [])
        self.assertEqual(audit.score(found)["health"], 100)
        self.assertLess(leads.opportunity(found), int(35))


class Colour(unittest.TestCase):
    def test_every_palette_is_readable(self):
        for brand in ("#e60a0a", "#ffd400", "#0b1f3a", "#7fffd4", "#6c276a", "#2e7d32", "#ff7a00"):
            p = design.palette(brand)
            rgb = design._rgb
            self.assertGreaterEqual(design.contrast(rgb(p["accent"]), rgb(p["on_accent"])), 4.5, brand)
            self.assertGreaterEqual(design.contrast(rgb(p["accent_text"]), rgb(p["paper"])), 4.5, brand)
            self.assertGreaterEqual(design.contrast(rgb(p["accent_on_dark"]), rgb(p["dark"])), 4.5, brand)
            self.assertGreaterEqual(design.contrast(rgb(p["ink_2"]), rgb(p["paper"])), 4.5, brand)

    def test_brand_colour_is_theirs_not_the_browsers(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(design.brand_colour(CONTENT, Path(d), "foreman"), ("#145ac8", "site"))
            plain = dict(CONTENT, colors=[{"c": "rgb(0, 136, 204)", "w": 50, "role": "text"}])
            self.assertEqual(design.brand_colour(plain, Path(d), "atelier"), (design.FALLBACK_HUE["atelier"], "default"))

    def test_theme_follows_the_trade(self):
        self.assertIn(design.pick_theme("plumber", "a.example"), ("foreman", "bold", "depot", "ledger"))
        self.assertIn(design.pick_theme("dentist", "a.example"), ("atelier", "nordic", "studio", "ledger"))
        self.assertEqual(design.pick_theme("dentist", "a.example"), design.pick_theme("dentist", "a.example"))
        self.assertEqual(design.pick_theme("plumber", "a.example", "gazette"), "gazette")


class Honesty(unittest.TestCase):
    def test_invented_numbers_are_refused(self):
        self.assertTrue(design._grounded("Looking after Leeds since 1998", "since 1998"))
        self.assertFalse(design._grounded("Over 25 years and 4,000 happy customers", "since 1998"))

    def test_russian_is_not_bulgarian(self):
        self.assertFalse(design._right_language("О нас и нашия опит", "bg"))          # what the local model wrote
        self.assertFalse(design._right_language("Мы работаем для вас", "bg"))
        self.assertTrue(design._right_language("За нас и нашия опит", "bg"))
        self.assertTrue(design._right_language("Изграждаме жилищни и промишлени сгради", "bg"))
        self.assertFalse(design._right_language("We build homes", "bg"))
        self.assertFalse(design._right_language("Строим дома", "en"))

    def test_words_the_site_never_used_are_made_up(self):
        self.assertTrue(design._supported("Boiler repairs and bathroom fitting in Leeds", ABOUT + " boiler repairs bathroom fitting"))
        self.assertFalse(design._supported("Award winning luxury kitchen showroom", ABOUT))

    def test_copy_falls_back_to_their_own_words(self):
        c, inner, services, labels = site()
        with mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")):
            copy, source = design.write_copy(c, inner, services, "Smith & Sons Plumbing", "plumber", "Leeds", "en", labels)
        self.assertEqual(source, "site text")
        self.assertEqual(copy["headline"], "Plumbers in Leeds since 1998")
        self.assertIn("since 1998", copy["about_text"])
        self.assertEqual([x["heading"] for x in services], ["Boiler repairs", "Bathroom fitting", "Blocked drains"])

    def reply(self, text):
        r = mock.Mock()
        r.message.content = text
        return r

    def test_a_made_up_claim_from_the_model_is_dropped(self):
        c, inner, services, labels = site()
        text = ('{"headline": "Trusted by 5000 homes in Leeds", "subhead": "Boilers, bathrooms and drains for homes in Leeds.", '
                '"about_title": "A family firm", "about_text": "Smith and Sons has looked after homes in Leeds since 1998 and '
                'gives a written quote before work starts.", "cta_title": "Ask for a free quote", "cta_text": "Call us.", '
                '"reasons": [{"title": "Award winning", "text": "Voted number 1 in 2024."}], '
                '"service_texts": ["Luxury marble wetrooms designed by architects.", "", ""]}')
        with mock.patch.object(design.llm, "chat", return_value=self.reply(text)):
            copy, source = design.write_copy(c, inner, services, "Smith & Sons Plumbing", "plumber", "Leeds", "en", labels)
        self.assertEqual(source, "model")
        self.assertEqual(copy["headline"], "Plumbers in Leeds since 1998")       # "5000 homes" was never on the site
        self.assertEqual(copy["subhead"], "Boilers, bathrooms and drains for homes in Leeds.")
        self.assertEqual(copy["reasons"], [])
        self.assertNotIn("marble", services[0]["text"])                           # their own sentence stays

    def test_outside_english_the_model_only_writes_short_phrases(self):
        bg = dict(CONTENT, lang="bg", cyrillic=True, flow=[h(1, "Водопроводни услуги в София"), para(
            "Фирмата работи в София от 1998 година и извършва ремонт на бойлери, монтаж на бани и отпушване на канали. "
            "Екипът идва в уговорения час, дава писмена оферта преди започване на работа и почиства след себе си. "
            "Обслужваме домове, офиси и магазини в цяла София и околните села.")],
            site=[], footerText=[])
        c, inner, services, labels = site(bg)
        text = ('{"headline": "Ремонт на бойлери и монтаж на бани", "subhead": "Мы работаем для вас в София.", '
                '"about_title": "О нас", "about_text": "Фирмата предлага ремонт както монтаж.", "cta_title": "Обадете се", '
                '"cta_text": "x", "reasons": [{"title": "Опит", "text": "Работим от 1998 година."}]}')
        with mock.patch.object(design.llm, "chat", return_value=self.reply(text)):
            copy, _ = design.write_copy(c, inner, services, "Смит", "водопроводчик", "София", "bg", labels)
        self.assertEqual(copy["headline"], "Ремонт на бойлери и монтаж на бани")
        self.assertIn("от 1998 година", copy["subhead"])                          # their sentence, not the model's
        self.assertEqual(copy["about_title"], "")                                 # "О нас" is Russian
        self.assertEqual(copy["reasons"], [])

    def test_a_site_with_nothing_to_read_gets_nothing_invented(self):
        bare = dict(CONTENT, flow=[], site=[], footerText=[], quotes=[])
        c, inner, services, labels = site(bare)
        with mock.patch.object(design.llm, "chat", side_effect=AssertionError("the model must not be asked")):
            copy, source = design.write_copy(c, inner, services, "Smith & Sons", "plumber", "Leeds", "en", labels)
        self.assertEqual((source, copy["headline"], services), ("site text", "Smith & Sons", []))

    def test_the_email_never_goes_out_without_who_and_how_to_stop(self):
        lead = {"domain": "smith.example", "name": "Smith & Sons", "niche": "plumber", "location": "Leeds",
                "issues": ["The site is not built for phones", "No secure connection (HTTPS)"]}
        with mock.patch.object(leads.llm, "write", return_value="Subject: Hi\n\nYou lose 53% of visitors!"):
            text = leads._draft(lead)                      # an invented statistic: the plain template is used instead
        self.assertNotIn("53", text)
        self.assertIn("not built for phones", text)
        self.assertIn(leads.OPT_OUT["en"], text)
        self.assertIn("hello@", text)


class Reading(unittest.TestCase):
    def test_a_label_above_a_heading_is_dropped_and_capitals_are_calmed(self):
        secs = pages.sections(CONTENT["site"][0]["flow"])
        self.assertEqual([x["heading"] for x in secs], ["A family firm", "Accreditations"])
        self.assertEqual(pages.tidy("ЗА НАС"), "За нас")
        self.assertEqual(pages.tidy("Примерстрой започва своята дейност. Виж повече"), "Примерстрой започва своята дейност.")
        self.assertTrue(pages.unshout("ALL PRICES INCLUDE VAT. A WRITTEN QUOTE IS GIVEN.").startswith("All prices include vat. A written"))

    def test_a_picture_above_its_title_stays_with_that_title(self):
        img = lambda n: {"t": "img", "src": f"https://x/{n}.jpg", "w": 900, "h": 600, "alt": ""}  # noqa: E731
        flow = [h(4, "Our work:"), img(1), h(5, "Tall buildings"), img(2), h(5, "Roads"), img(3), h(5, "Quarries")]
        secs = pages.sections(flow)
        self.assertEqual([(x["heading"], x["images"][0]["src"][-5:]) for x in secs],
                         [("Tall buildings", "1.jpg"), ("Roads", "2.jpg"), ("Quarries", "3.jpg")])

    def test_one_heading_on_every_page_does_not_title_every_page(self):
        inner = pages.build(CONTENT, design.LABELS["en"])
        self.assertEqual([(p["file"], p["title"]) for p in inner],
                         [("about.html", "About us"), ("services.html", "Services"), ("prices.html", "Prices"),
                          ("contact.html", "Get in touch")])

    def test_which_menu_entries_are_pages(self):
        nav = [{"label": l, "href": f"https://x.bg{p}", "path": p, "sub": s} for l, p, s in (
            ("Начало", "/bg/home", False), ("За нас", "/bg/za-nas", False), ("EN", "/en/", False), ("About", "/en/about", False),
            ("Услуги", "/bg/uslugi", False), ("Ремонт", "/bg/uslugi/remont", True), ("Политика за поверителност", "/bg/gdpr", False),
            ("Блог", "/bg/blog", False), ("Контакти", "/bg/kontakti", False))]
        self.assertEqual([l["label"] for l in audit.site_pages(nav, "https://x.bg/bg/", 8)], ["За нас", "Услуги", "Контакти", "Ремонт"])
        self.assertEqual(audit.page_kind("Taxation", "https://x.uk/services/taxation"), "page")
        self.assertEqual(audit.page_kind("Контакти", "https://x.bg/bg/x"), "contact")


class Page(unittest.TestCase):
    def test_all_three_designs_build_a_whole_site_that_holds_together(self):
        result = {"content": CONTENT, "findings": [], "scores": {"health": 60, "areas": {}}, "url": CONTENT["url"]}
        for theme in design.looks.LOOKS:
            with tempfile.TemporaryDirectory() as d, mock.patch.object(design, "pick_theme", return_value=theme), \
                    mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")):
                meta = design.build(result, Path(d), "plumber", "Leeds")
                site_dir = Path(d) / "redesign"
                self.assertEqual(meta["pages"], ["index.html", "about.html", "services.html", "prices.html", "contact.html"])
                home = (site_dir / "index.html").read_text(encoding="utf-8")
                self.assertIn("Plumbers in Leeds since 1998", home)
                self.assertIn('href="tel:01134960000"', home)
                self.assertIn("J. Patel", home)
                self.assertIn('href="services.html"', home)
                prices = (site_dir / "prices.html").read_text(encoding="utf-8")
                self.assertRegex(prices, r"Boiler service</(?:th|dt)>\s*<(?:td|dd)>£80<")       # their table, as a table or as cards
                self.assertIn("All prices include vat.", prices)
                self.assertIn("<form", (site_dir / "contact.html").read_text(encoding="utf-8"))
                for f in site_dir.glob("*.html"):
                    self.assertIn("noindex", f.read_text(encoding="utf-8"), f.name)       # a private proposal
                self.assertIn('"locl" 0 !important', (site_dir / "assets" / "site.css").read_text(encoding="utf-8"))
                shot = render.shoot(Path(d))
                self.assertEqual((shot["problems"], shot["pages"]), ([], 5), theme)
                self.assertTrue((Path(d) / "after-mobile.jpg").stat().st_size > 20000)
                self.assertTrue((Path(d) / "pages" / "prices-desktop.jpg").exists())

    def test_bulgarian_is_set_in_ordinary_cyrillic(self):
        """With lang="bg" the typefaces offer special letter shapes that read as a jumble; they must stay off."""
        from playwright.sync_api import sync_playwright
        bg = dict(CONTENT, lang="bg", cyrillic=True, site=[], flow=[h(1, "Водопроводни услуги в София")])
        with tempfile.TemporaryDirectory() as d, mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")):
            design.build({"content": bg}, Path(d), "водопроводчик", "София")
            with sync_playwright() as p:
                browser = render._browser(p)
                page = browser.new_page()
                page.goto((Path(d) / "redesign" / "index.html").as_uri())
                widths = page.evaluate("""async () => { await document.fonts.ready; const w = lang => { const e = document.createElement('h2');
                    e.lang = lang; e.textContent = 'вгдтклжзипцш'; e.style.cssText = 'position:absolute;white-space:nowrap';
                    document.body.append(e); const r = e.getBoundingClientRect().width; e.remove(); return r; };
                    return [document.documentElement.lang, w('bg'), w('ru')]; }""")
                browser.close()
        self.assertEqual(widths[0], "bg")
        self.assertAlmostEqual(widths[1], widths[2], delta=0.5)


class Build(unittest.TestCase):
    """The project ORION prepares for Claude Code: the client's own material, the rules, the skills."""

    def prepared(self, d: str, commands: bool, notes: str = "", gate_as_known: bool = True, style: str = ""):
        leads_dir, store, root = Path(d) / "leads", Path(d) / "skills", Path(d) / "projects"
        out = leads_dir / "smith.example"
        out.mkdir(parents=True, exist_ok=True)
        root.mkdir()
        gate = store / "design-taste-frontend" / "scripts"
        gate.mkdir(parents=True)
        (gate / "gate.mjs").write_text(                    # the two lines of the real gate that ORION's edit hangs on
            "const dotOf = d => path.join(d, '.taste-skill');\n" + (
                "const argv = [target, ...(opts.primary ? ['--primary', opts.primary] : [])];\n" if gate_as_known else
                "const argv = [target];\n"), encoding="utf-8")
        for name in builds.SKILLS:
            (store / name).mkdir(parents=True, exist_ok=True)
            (store / name / "SKILL.md").write_text(
                f"---\nname: {name}\nhooks:\n  Stop:\n    - hooks:\n        - type: command\n          command: 'node gate.mjs'\n"
                "---\n\n# The skill\n", encoding="utf-8")
        result = {"content": dict(CONTENT), "findings": [{"title": "Not built for phones", "why": "People pinch and zoom.", "fix": "x"}],
                  "scores": {"health": 60, "areas": {}}, "url": CONTENT["url"]}
        with mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")):
            design.build(result, out, "plumber", "Leeds")
        audit.save(out, result)
        lead = {"domain": "smith.example", "name": "Smith & Sons Plumbing", "niche": "plumber", "location": "Leeds"}
        with mock.patch.object(builds, "LEADS", leads_dir), mock.patch.object(builds, "STORE", store), \
                mock.patch.object(builds.config, "get", lambda key, default=None: commands if key == "claude.website_commands" else default):
            return builds.prepare(lead, root, notes, style), store

    def test_the_brief_gives_the_real_business_and_outranks_the_skills(self):
        with tempfile.TemporaryDirectory() as d:
            (project, task), store = self.prepared(d, commands=False, notes="Keep it blue.")
            brief = (project / "brief" / "BRIEF.md").read_text(encoding="utf-8")
            self.assertEqual(project.name, "smith-sons-plumbing-website")
            for must in ("0113 496 0000", "office@smith.example", "1 High Street, Leeds LS1 1AA", "Nothing invented",
                         "Never placeholder contacts", "this brief wins", "Not built for phones", "Keep it blue.",
                         "`prices.html`", "You cannot run shell commands"):
                self.assertIn(must, brief)
            self.assertEqual(sorted(f.name for f in (project / "brief" / "content").iterdir()),
                             ["about.md", "contact.md", "index.md", "prices.md", "services.md"])
            prices = (project / "brief" / "content" / "prices.md").read_text(encoding="utf-8")
            self.assertIn("| Boiler service | £80 |", prices)
            self.assertIn("design-taste-frontend", task)
            for name in builds.SKILLS:                     # installed in this project only; nothing runs by itself
                text = (project / ".claude" / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
                self.assertNotIn("hooks:", text)
                self.assertIn("# The skill", text)
                self.assertIn("hooks:", (store / name / "SKILL.md").read_text(encoding="utf-8"))

    def test_the_clients_real_contacts_pass_the_skills_checker(self):
        """Taste fails a page for a real phone number or address; its checker can be told the brief's contacts, but
        its gate does not pass them on. ORION writes them down and teaches this project's copy of the gate."""
        with tempfile.TemporaryDirectory() as d:
            (project, _), store = self.prepared(d, commands=True)
            allow = (project / ".taste-skill" / "address-allow.txt").read_text(encoding="utf-8")
            self.assertEqual(allow, "0113 496 0000|office@smith.example|1 High Street, Leeds LS1 1AA")
            gate = (project / ".claude" / "skills" / "design-taste-frontend" / "scripts" / "gate.mjs").read_text(encoding="utf-8")
            self.assertIn("...(opts.primary ? ['--primary', opts.primary] : []), ...orionContacts(proj)];", gate)
            self.assertEqual(gate.count("const orionContacts"), 1)
            self.assertNotIn("orionContacts", (store / "design-taste-frontend" / "scripts" / "gate.mjs").read_text(encoding="utf-8"))
            brief = (project / "brief" / "BRIEF.md").read_text(encoding="utf-8")
            self.assertIn("already allows them", brief)
            self.assertIn('--address-allow "0113 496 0000|office@smith.example|1 High Street, Leeds LS1 1AA"', brief)
            self.assertIn("Never remove or disguise a contact", brief)
            self.assertIs(json.loads((project / ".impeccable" / "config.json").read_text(encoding="utf-8"))["telemetry"], False)
            content = {"phones": ["0113 496 0000"], "emails": [], "address": "1 High Street"}
            self.assertEqual(builds.allow_contacts(project, content), ("0113 496 0000|1 High Street", True))       # again: no second edit
            self.assertEqual((project / ".claude" / "skills" / "design-taste-frontend" / "scripts" / "gate.mjs")
                             .read_text(encoding="utf-8").count("orionContacts(proj)"), 1)

    def test_a_changed_gate_is_left_alone_and_the_agent_is_told(self):
        with tempfile.TemporaryDirectory() as d:
            (project, _), _ = self.prepared(d, commands=True, gate_as_known=False)
            gate = (project / ".claude" / "skills" / "design-taste-frontend" / "scripts" / "gate.mjs").read_text(encoding="utf-8")
            self.assertNotIn("orionContacts", gate)
            brief = (project / "brief" / "BRIEF.md").read_text(encoding="utf-8")
            self.assertIn("cannot be told about them in this version", brief)
            self.assertIn("waive that finding", brief)

    def test_impeccable_settings_already_there_are_kept(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = Path(d) / ".impeccable" / "config.json"
            cfg.parent.mkdir()
            cfg.write_text('{"hook": {"enabled": false}}', encoding="utf-8")
            builds.quiet_impeccable(Path(d))
            self.assertEqual(json.loads(cfg.read_text(encoding="utf-8")), {"hook": {"enabled": False}, "telemetry": False})

    def test_with_leave_to_run_commands_the_skills_keep_their_checker(self):
        with tempfile.TemporaryDirectory() as d:
            (project, _), _ = self.prepared(d, commands=True)
            self.assertIn("hooks:", (project / ".claude" / "skills" / "impeccable" / "SKILL.md").read_text(encoding="utf-8"))
            self.assertIn("You may run the skills' own scripts", (project / "brief" / "BRIEF.md").read_text(encoding="utf-8"))


class ThreeD(unittest.TestCase):
    """The 3D build: ORION's own engine and skill go into the project, and the review looks at the page shot by shot."""

    def test_the_engine_is_one_local_script_with_its_licence(self):
        dist = builds.KIT / "dist"
        script = (dist / builds.MARK).read_text(encoding="utf-8")
        self.assertTrue(script.startswith("/* ORION3D"))
        self.assertIn("MIT licence", script[:200])
        self.assertIn("var ORION3D=", script[:400])                               # a classic script: opens from disk, no modules
        self.assertTrue((dist / "LICENSE-three.txt").exists())
        self.assertNotIn("import ", (builds.KIT / "skill" / "example" / "scene.js").read_text(encoding="utf-8"))
        skill = (builds.KIT / "skill" / "SKILL.md").read_text(encoding="utf-8")
        for fn in ("chapters", "onFrame", "pick", "sky", "terrain", "particles", "glow", "instances", "photo", "grid", "lights", "contact"):
            self.assertIn(f"stage.{fn}", skill, fn)                               # the skill documents what the engine has

    def test_an_ordinary_build_gets_none_of_it(self):
        with tempfile.TemporaryDirectory() as d:
            (project, task), _ = Build().prepared(d, commands=False)
            self.assertFalse((project / "assets" / "3d").exists())
            self.assertFalse((project / ".claude" / "skills" / "immersive-3d").exists())
            self.assertNotIn("3D", (project / "brief" / "BRIEF.md").read_text(encoding="utf-8"))
            self.assertNotIn("3D", task)

    def test_a_3d_build_gets_the_engine_the_skill_and_its_own_folder(self):
        with tempfile.TemporaryDirectory() as d:
            (project, task), _ = Build().prepared(d, commands=False, style="3d")
            self.assertEqual(project.name, "smith-sons-plumbing-3d-website")         # beside the ordinary build, not over it
            for f in (builds.MARK, "orion3d.css", "LICENSE-three.txt", "photos.js", "models.js"):
                self.assertTrue((project / "assets" / "3d" / f).exists(), f)
            self.assertIn("there are no model files", (project / "brief" / "BRIEF.md").read_text(encoding="utf-8"))
            (project / "assets" / "models" / "crane.glb").write_bytes(b"glTF" + bytes(40))   # the owner drops a model in, and asks again
            self.assertEqual(builds.kit_into(project)[1], ["crane.glb"])
            self.assertIn('"crane.glb": "data:model/gltf-binary;base64,Z2xURg', (project / "assets" / "3d" / "models.js").read_text(encoding="utf-8"))
            self.assertTrue((project / "assets" / "3d" / "photos.js").read_text(encoding="utf-8").startswith("// Written by ORION"))
            skill = project / ".claude" / "skills" / "immersive-3d"
            self.assertTrue((skill / "SKILL.md").exists() and (skill / "example" / "scene.js").exists())
            brief = (project / "brief" / "BRIEF.md").read_text(encoding="utf-8")
            for must in ("## This build is 3D", "immersive-3d/SKILL.md", "no `import`", "Nothing invented", "0113 496 0000",
                         "Their photographs still appear in the HTML"):
                self.assertIn(must, brief)
            self.assertIn("This is the 3D build", task)
            for name in builds.SKILLS:                                            # the three design skills are still there
                self.assertTrue((project / ".claude" / "skills" / name / "SKILL.md").exists())

    def test_the_review_photographs_every_shot_and_finds_nothing_wrong_with_the_example(self):
        with tempfile.TemporaryDirectory() as d:
            site = Path(d)
            (site / "assets" / "3d").mkdir(parents=True)
            example = builds.KIT / "skill" / "example"
            (site / "index.html").write_text((example / "index.html").read_text(encoding="utf-8"), encoding="utf-8")
            for f in ("site.css", "scene.js"):
                (site / "assets" / f).write_text((example / f).read_text(encoding="utf-8"), encoding="utf-8")
            for f in (builds.KIT / "dist").iterdir():
                (site / "assets" / "3d" / f.name).write_bytes(f.read_bytes())
            self.assertTrue(builds.uses_3d(site / "index.html"))
            problems, shots = builds.review(site)
            self.assertEqual([p for p in problems if "missing file" not in p], [])
            self.assertIn("logo.png", " ".join(problems))                         # the example's pictures are not in this folder, and it says so
            self.assertEqual(len(shots), 16)                                      # eight shots, at desktop and phone width
            self.assertTrue(all((site / s).stat().st_size > 15000 for s in shots))
            self.assertIn("still from a film", builds.review_task(problems, shots))
            self.assertIn("new pictures", builds.review_task(problems, shots, again=True))

    def test_a_scene_that_breaks_is_reported_in_plain_words(self):
        with tempfile.TemporaryDirectory() as d:
            site = Path(d)
            (site / "assets" / "3d").mkdir(parents=True)
            for f in (builds.KIT / "dist").iterdir():
                (site / "assets" / "3d" / f.name).write_bytes(f.read_bytes())
            (site / "index.html").write_text(
                '<!doctype html><html lang="en"><head><meta charset="utf-8"><link rel="stylesheet" href="assets/3d/orion3d.css"></head><body>'
                '<canvas id="stage"></canvas><div class="o3d-page"><section id="a" style="height:150vh"><h1>One</h1></section>'
                '<section id="b" style="height:150vh;display:grid;align-items:center"><h2 data-reveal style="opacity:0 !important">Never shown</h2></section></div>'
                '<script src="assets/3d/orion3d.min.js"></script><script>const s = ORION3D.create({ canvas: "#stage" });'
                's.chapters([{ el: "#a", pos: [0, 2, 10], look: [0, 0, 0] }, { el: "#b", pos: [0, 2, 12], look: [0, 0, 0] }]);'
                's.start(); notAFunction();</script></body></html>', encoding="utf-8")
            problems, shots = builds.review(site)
            text = " | ".join(problems)
            self.assertIn("notAFunction", text)                                   # the script error, as the browser said it
            self.assertIn("one flat colour", text)                                # an empty scene
            self.assertIn("'Never shown' never appears", text)

    def test_surfaces_fighting_for_the_same_depth_are_caught(self):
        """Two walls of different colours in the same place: every pixel is a coin toss between them."""
        with tempfile.TemporaryDirectory() as d:
            site = Path(d)
            (site / "assets" / "3d").mkdir(parents=True)
            for f in (builds.KIT / "dist").iterdir():
                (site / "assets" / "3d" / f.name).write_bytes(f.read_bytes())
            page = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><link rel="stylesheet" href="assets/3d/orion3d.css"></head><body>'
                    '<canvas id="stage"></canvas><div class="o3d-page"><section id="a" style="height:150vh"><h1>One</h1></section>'
                    '<section id="b" style="height:150vh"><h2>Two</h2></section></div><script src="assets/3d/orion3d.min.js"></script><script>'
                    'const T = ORION3D.THREE, s = ORION3D.create({ canvas: "#stage", far: 4000, near: 0.01, bloom: false, grain: 0 });'
                    'const wall = (c, z) => { const m = new T.Mesh(new T.PlaneGeometry(260, 160), new T.MeshBasicMaterial({ color: c })); m.position.z = z; m.rotation.y = 0.4; s.scene.add(m); };'
                    'wall(0xffffff, 0); wall(0x000000, GAP);'
                    's.chapters([{ el: "#a", pos: [0, 0, 400], look: [0, 0, 0] }, { el: "#b", pos: [20, 0, 400], look: [0, 0, 0] }]); s.start();</script></body></html>')
            (site / "index.html").write_text(page.replace("GAP", "0.002"), encoding="utf-8")
            self.assertIn("flickers when the camera moves", " | ".join(builds.review(site)[0]))
            (site / "index.html").write_text(page.replace("GAP", "30"), encoding="utf-8")       # clearly apart: steady
            self.assertNotIn("flickers", " | ".join(builds.review(site)[0]))


class Looks(unittest.TestCase):
    def test_the_trade_narrows_the_field_and_the_business_picks(self):
        self.assertEqual(looks.pool("plumber")[0], "foreman")
        self.assertEqual(looks.pool("construction company")[0], "depot")
        self.assertEqual(looks.pool("строителна компания")[0], "depot")
        self.assertEqual(looks.pool("dentist")[0], "atelier")
        self.assertEqual(looks.pool("solicitor")[0], "gazette")
        self.assertEqual(looks.pool("restaurant")[0], "terra")
        self.assertEqual(looks.pool("something else"), looks.ANY)
        got = {looks.choose("plumber", f"plumber{n}.example") for n in range(40)}
        self.assertEqual(got, set(looks.pool("plumber")))                       # the same trade, different sites
        self.assertEqual(looks.choose("plumber", "a.example"), looks.choose("plumber", "a.example"))

    def test_another_look_moves_on_and_comes_round(self):
        seen, look = [], looks.choose("dentist", "a.example")
        for _ in range(len(looks.LOOKS)):
            seen.append(look)
            look = looks.choose("dentist", "a.example", "another", look)
        self.assertEqual(sorted(seen), sorted(looks.LOOKS))                      # every look once before any repeats
        self.assertEqual(look, seen[0])
        self.assertEqual(looks.choose("dentist", "a.example", "gazette"), "gazette")

    def test_every_look_has_its_typefaces_on_disk(self):
        fonts = Path(design.HERE) / "fonts"
        for name in looks.LOOKS:
            for cyr in (False, True):
                k = looks.tokens(name, cyr)
                for f in looks.faces(k):
                    for sub in ("latin", "cyrillic"):
                        self.assertTrue((fonts / f"{f['file']}-{sub}-{f['weight']}-{f['style']}.woff2").exists(), (name, f, sub))

    def test_cyrillic_gets_conventional_letters_and_no_italics(self):
        self.assertEqual(looks.tokens("nordic", False)["head"], "Jost")
        self.assertEqual(looks.tokens("nordic", True)["head"], "Golos Text")      # Jost draws л and д as triangles
        self.assertEqual(looks.tokens("gazette", True)["head"], "Playfair Display")
        for name in looks.LOOKS:
            self.assertFalse(looks.tokens(name, True)["emph"], name)
            self.assertNotIn(looks.tokens(name, True)["head"], ("Jost", "Cormorant Garamond"), name)

    def test_the_opening_fits_the_photographs_there_are(self):
        wide, small = {"w": 1600, "h": 1000}, {"w": 1000, "h": 700}
        self.assertEqual(looks.hero(looks.LOOKS["depot"], [wide]), "full")
        self.assertEqual(looks.hero(looks.LOOKS["depot"], [small]), "band")      # too small to fill the screen
        self.assertEqual(looks.hero(looks.LOOKS["nordic"], [wide, small]), "duo")
        self.assertEqual(looks.hero(looks.LOOKS["nordic"], [wide]), "frame")
        self.assertEqual(looks.hero(looks.LOOKS["nordic"], []), "type")
        self.assertEqual(looks.hero(looks.LOOKS["atelier"], []), "arch")


class Placeholders(unittest.TestCase):
    PHOTO = {"id": "o1", "provider": "Rawpixel", "url": "https://x/1.jpg", "thumb": "https://x/1t.jpg", "w": 1024, "h": 683,
             "alt": "Dental clinic", "hotlink": False, "by": "rawpixel", "by_url": "https://rawpixel.example/1", "ping": ""}

    def test_archive_scans_are_not_offered(self):
        page = {"results": [{"id": "a" * 14, "title": "Dental clinic (1936)", "url": "u", "width": 3000, "height": 2000, "source": "rawpixel"},
                            {"id": "b" * 14, "title": "Vintage dentist chair", "url": "u", "width": 3000, "height": 2000, "source": "rawpixel"},
                            {"id": "c" * 14, "title": "Dental clinic", "url": "u", "width": 3000, "height": 2000, "source": "rawpixel"}]}
        reply = mock.Mock(status_code=200, json=lambda: page, raise_for_status=lambda: None)
        with mock.patch.object(stock, "_get", return_value=reply):
            self.assertEqual([p["alt"] for p in stock._openverse("dental clinic", 5)], ["Dental clinic"])

    def test_an_unjudged_photograph_is_not_used(self):
        with mock.patch.object(stock, "_thumb", return_value=b"x" * 5000), \
                mock.patch.object(stock.llm, "chat", side_effect=RuntimeError("no model")):
            self.assertIsNone(stock.choose([self.PHOTO], "a dentist", True))
        reply = mock.Mock()
        reply.message.content = '{"shows": "a kitchen", "fits": false, "focus": "centre"}'
        with mock.patch.object(stock, "_thumb", return_value=b"x" * 5000), mock.patch.object(stock.llm, "chat", return_value=reply) as asked:
            self.assertIsNone(stock.choose([self.PHOTO, dict(self.PHOTO, id="o2")], "a dentist", True))
            self.assertEqual(asked.call_count, 2)                                 # each looked at on its own
            self.assertEqual(len(asked.call_args.kwargs["messages"][1]["images"]), 1)
        reply.message.content = '{"shows": "a treatment room", "fits": true, "focus": "left"}'
        with mock.patch.object(stock, "_thumb", return_value=b"x" * 5000), mock.patch.object(stock.llm, "chat", return_value=reply):
            picked = stock.choose([self.PHOTO], "a dentist", True)
            self.assertEqual((picked["focus"], picked["why"]), ("25% 50%", "a treatment room"))

    def test_a_site_with_no_photographs_gets_a_credited_placeholder_and_one_with_its_own_gets_none(self):
        kept = {"file": "https://images.example/room.jpg", "w": 1600, "h": 1000, "alt": "", "focus": "50% 50%",
                "stock": {"by": "Ana Photo", "by_url": "https://u.example/ana", "provider": "Unsplash"}}
        result = {"content": dict(CONTENT), "findings": [], "scores": {"health": 60, "areas": {}}, "url": CONTENT["url"]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(design, "pick_theme", return_value="studio"), \
                mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")), \
                mock.patch.object(design.stock, "find", return_value=[kept]) as find:
            meta = design.build(result, Path(d), "plumber", "Leeds")
            self.assertEqual((meta["stock"], meta["credits"][0]["by"]), (1, "Ana Photo"))
            self.assertEqual(find.call_args.args[4], 2)                          # one to lead, one beside the about text
            home = (Path(d) / "redesign" / "index.html").read_text(encoding="utf-8")
            self.assertIn('src="https://images.example/room.jpg"', home)
            self.assertIn("Placeholder photographs:", home)
            self.assertIn('href="https://u.example/ana"', home)
            self.assertNotIn("id=\"work\"", home)                               # never in the gallery of their work
        with tempfile.TemporaryDirectory() as d, mock.patch.object(design.stock, "enabled", return_value=False), \
                mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")), \
                mock.patch.object(design.stock, "find", side_effect=AssertionError("switched off")):
            meta = design.build(result, Path(d), "plumber", "Leeds")
            self.assertEqual(meta["stock"], 0)
            self.assertNotIn("Placeholder photographs:", (Path(d) / "redesign" / "index.html").read_text(encoding="utf-8"))


def sec(heading="", **kw):
    base = {"heading": heading, "level": 2, "paras": [], "lists": [], "images": [], "quotes": [], "tables": [], "cards": [], "ordered": False}
    return dict(base, **kw)


class Settling(unittest.TestCase):
    """Before a site is read or photographed it is allowed to finish, and all of it is walked."""

    PAGE = """<!doctype html><html><head><meta charset="utf-8"><style>
      body{margin:0;font:16px sans-serif} section{height:1400px;padding:20px} img{display:block;width:600px;height:300px;background:#ddd}
      #veil{position:fixed;inset:0;background:#123;z-index:99} .reveal{opacity:0;transition:opacity .4s} .reveal.in{opacity:1}
      #late{animation:rise 1.2s both} @keyframes rise{from{opacity:0;transform:translateY(40px)}to{opacity:1;transform:none}}
      #spin{animation:turn 1s linear infinite} @keyframes turn{to{transform:rotate(360deg)}}</style></head><body>
      <div id="veil" class="preloader">Loading</div>
      <header id="menu" style="position:fixed;top:0;left:0;right:0;height:40px;background:#fff"><nav>Home About Contact</nav></header>
      <div id="bar" class="cookie-notice" style="position:fixed;bottom:0;left:0;right:0;padding:20px;background:#222;color:#fff">We use cookies. <button>OK</button></div>
      <div id="plain" style="position:fixed;top:60px;right:10px;width:300px;padding:16px;background:#fff">Този сайт използва бисквитки. <a href="#">Приемам</a></div>
      <p id="story" class="cookie-recipes">Our cookies are baked every morning.</p>
      <div id="pop" class="modal fade in" role="dialog" style="position:fixed;top:100px;left:300px;width:500px;padding:30px;background:#fff;z-index:1050">We now have a waiting list. <button>x</button></div>
      <div id="dim" class="modal-backdrop" style="position:fixed;inset:0;background:rgba(0,0,0,.5);z-index:1040"></div>
      <section><h1 id="late">A slow site</h1><div id="spin">o</div><img id="hero" src="/slow.png?n=1" alt=""></section>
      <section><img loading="lazy" src="/slow.png?n=2" alt=""><p class="reveal">Shown on scroll one.</p></section>
      <section><img data-src="/slow.png?n=3" alt="" class="lazyjs"><p class="reveal">Shown on scroll two.</p></section>
      <section><img id="held" data-held="/slow.png?n=5" alt=""></section>
      <section id="last"><p class="reveal">The end, until the page grows.</p></section>
      <script>
        setTimeout(() => document.getElementById('veil').remove(), 1300);
        const io = new IntersectionObserver(es => es.forEach(e => { if (!e.isIntersecting) return; e.target.classList.add('in');
          if (e.target.dataset.src) e.target.src = e.target.dataset.src; }), { rootMargin: '100px' });
        document.querySelectorAll('.reveal, .lazyjs').forEach(e => io.observe(e));
        // held back until a gesture that really comes from the browser, as "delay until interaction" plugins do
        addEventListener('wheel', e => { if (e.isTrusted) { const i = document.getElementById('held'); i.src = i.dataset.held; } }, { once: true, passive: true });
        let grown = false; addEventListener('scroll', () => { if (!grown && scrollY + innerHeight > document.body.scrollHeight - 300) { grown = true;
          const more = document.createElement('section'); more.id = 'more'; more.innerHTML = '<img src="/slow.png?n=4" alt=""><p class="reveal">Added while scrolling.</p>';
          document.body.append(more); more.querySelectorAll('.reveal').forEach(e => io.observe(e)); } });
      </script></body></html>"""

    def test_a_slow_page_is_waited_for_and_walked_to_its_end(self):
        import http.server
        import io
        import threading
        from PIL import Image
        png = io.BytesIO()
        Image.new("RGB", (600, 300), (30, 120, 90)).save(png, "PNG")
        page_html, picture = self.PAGE.encode("utf-8"), png.getvalue()

        class Slow(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path.startswith("/slow.png"):
                    time.sleep(0.7)                                                   # every picture takes its time
                    body, kind = picture, "image/png"
                else:
                    body, kind = page_html, "text/html; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Slow)
        threading.Thread(target=server.serve_forever, daemon=True).start()

        folder = tempfile.TemporaryDirectory()
        keep = Path(folder.name) / "notices-desktop.jpg"

        def look():
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                browser = render._browser(p)
                try:
                    page = browser.new_page(viewport={"width": 1280, "height": 800})
                    page.goto(f"http://127.0.0.1:{server.server_address[1]}/", wait_until="load")
                    early = page.evaluate("({ veil: !!document.getElementById('veil'), loaded: [...document.images].filter(i => i.complete && i.naturalWidth > 0).length })")
                    got = audit._settle(page, 15000, page.context.new_cdp_session(page), record=keep)
                    after = page.evaluate("""({ veil: !!document.getElementById('veil'), y: scrollY, more: !!document.getElementById('more'),
                        loaded: [...document.images].filter(i => i.complete && i.naturalWidth > 0).length, images: document.images.length,
                        shown: [...document.querySelectorAll('.reveal')].every(e => e.classList.contains('in')),
                        title: getComputedStyle(document.getElementById('late')).opacity,
                        gone: ['bar', 'plain', 'pop', 'dim'].map(i => getComputedStyle(document.getElementById(i)).display),
                        kept: ['menu', 'story'].map(i => getComputedStyle(document.getElementById(i)).display) })""")
                    return early, got, after
                finally:
                    browser.close()
        try:
            early, got, after = render._apart(look)
        finally:
            server.shutdown()
        self.assertTrue(early["veil"])                                                # at "loaded" the loading screen is still up
        self.assertLess(early["loaded"], 3)                                           # and most pictures have not arrived
        self.assertFalse(after["veil"])
        self.assertEqual((after["loaded"], after["images"]), (5, 5))                  # the lazy one, the scripted one, the one held back
                                                                                      # until a real gesture, and the one added while scrolling
        self.assertTrue(after["more"])                                                # the page grew, and the walk went on to its new end
        self.assertTrue(got["whole"])
        self.assertGreaterEqual(got["height"], 6900)
        self.assertTrue(after["shown"])                                               # everything that appears on scroll has appeared
        self.assertEqual(after["y"], 0)                                               # back at the top for the picture
        self.assertEqual(after["title"], "1")                                         # the heading's entrance has finished
        self.assertEqual(after["gone"], ["none"] * 4)                                 # cookie notices, a pop-up and its dimmed sheet: out of the picture
        self.assertEqual([n["text"] for n in got["notices"] if n["kind"] == "popup"], ["We now have a waiting list. x"])
        got["notices"] = [n for n in got["notices"] if n["kind"] == "cookies"]
        said = sorted(got["notices"], key=lambda n: n["where"])                       # and on the record: what, how much, where
        self.assertEqual([(n["text"][:14], n["where"]) for n in said], [("We use cookies", "bottom"), ("Този сайт изпо", "top")])
        self.assertIn("бисквитки", said[1]["text"])
        self.assertTrue(all(1 <= n["covers"] <= 40 for n in said))
        self.assertGreater(keep.stat().st_size, 5000)                                 # with a picture of the first screen as a visitor meets it
        folder.cleanup()
        self.assertNotIn("none", after["kept"])                                       # the site's own menu, and a page that talks about cookies, stay
        self.assertLess(got["ms"], 15000)                                             # and an animation that never ends did not hold it up

    def test_a_page_that_breaks_the_walk_is_read_as_it_stands(self):
        class Broken:
            mouse = property(lambda self: (_ for _ in ()).throw(RuntimeError("no pointer here")))
            def evaluate(self, *a): raise RuntimeError("Execution context was destroyed")
            def wait_for_timeout(self, ms): self.waited = ms
        page = Broken()
        self.assertEqual(audit._settle(page, 5000), {})
        self.assertEqual(page.waited, 900)


class Campaign(unittest.TestCase):
    """What one real campaign got wrong, kept from happening again."""

    def test_a_slogan_is_not_a_name_and_contact_lines_are_not_copy(self):
        self.assertEqual(design.business_name({"title": "Ремонти в София на добри цени", "domain": "remonta.bg"}), "Remonta")
        self.assertEqual(design.business_name({"title": "Ремонти в София на добри цени", "domain": "remonta.bg", "logo": {"alt": "Remonta.bg"}}), "Remonta.bg")
        self.assertEqual(design.business_name({"title": "Leeds Family Dental Practice", "domain": "lfdp.co.uk"}), "Leeds Family Dental Practice")
        self.assertEqual(design.business_name({"title": "Слав Покрив | Ремонт на покриви", "domain": "slavpokriv.bg"}), "Слав Покрив")
        self.assertFalse(design.says_something("Адрес 1: град София, бул.Черни Връх Адрес 2: град Пазарджик, Петър Бонев 98 Адрес 3: град Пловдив"))
        self.assertFalse(design.says_something("Tel: 0113 496 0000, 0113 496 0001, mobile 07700 900123"))
        self.assertTrue(design.says_something("С над 20 години опит изпълняваме вътрешни и външни ремонти в цялата страна."))
        self.assertEqual(pages.find_address({"address": "Адрес 1: град София, Гео Милев ул. Светлоструй 4 Адрес 2: град Пазарджик, Петър Бонев 98"}),
                         "град София, Гео Милев ул. Светлоструй 4")
        self.assertEqual(pages.find_address({"address": "Registered Company Address: 55 Fountain Street, Leeds"}), "55 Fountain Street, Leeds")
        found = pages.find_address({"site": [{"kind": "contact", "flow": [{"t": "p", "text": "Адрес 1: град София, ул. Светлоструй 4 Адрес 2: град Пловдив"}]}]})
        self.assertEqual(found, "град София, ул. Светлоструй 4")                                  # also when it is only written on the contact page
        site = {"cyrillic": True, "files": {}, "site": [
            {"url": "https://x.bg/about.html", "label": "About", "kind": "about", "h1": "", "flow": [{"t": "p", "text": "Фирмата изпълнява хидроизолации от 1995 година."}]},
            {"url": "https://x.bg/obekti.html", "label": "Обекти", "kind": "gallery", "h1": "", "flow": [{"t": "p", "text": "Изпълнени обекти в цялата страна."}]}]}
        made = pages.build(site, dict(design.LABELS["en"], **design.LABELS["bg"]))
        self.assertEqual([p_["label"] for p_ in made[:2]], ["За нас", "Обекти"])                       # a page named only by its address gets their language


class Sections(unittest.TestCase):
    """The section library: a page's content becomes typed sections, each in a design, with the site lending to thin pages."""

    def kinds(self, secs, kind="page", look="depot"):
        return [(b["type"], b["design"]) for b in sections.blocks({"file": "x.html", "kind": kind, "sections": secs}, look, "a.example")]

    def test_content_becomes_the_right_kind_of_section(self):
        photo = {"file": "assets/photo-1.jpg", "w": 1200, "h": 800, "alt": ""}
        self.assertEqual(self.kinds([sec("Do you charge for a visit?", paras=["No."]), sec("Is it guaranteed?", paras=["Yes, in writing."])])[0][0], "faq")
        self.assertEqual(self.kinds([sec("Heating", lists=[["Boilers", "Radiators"]]), sec("Plumbing", lists=[["Leaks", "Taps"]])])[0][0], "groups")
        self.assertEqual(self.kinds([sec(h, paras=["One short point about it."]) for h in ("Written prices", "One person", "Guaranteed")])[0][0], "features")
        self.assertEqual(self.kinds([sec("How it works", lists=[["Ring us", "We visit", "We do the work"]], ordered=True)])[0][0], "steps")
        fixes = self.kinds([sec("What we fix", lists=[["Leaks", "Taps", "Boilers"]])])
        self.assertEqual((fixes[0][0], fixes[0][1] in sections.ALL["list"]), ("list", True))
        people = [{"title": n, "lines": ["Dentist"], "photo": photo} for n in ("Dr Anna Reyes", "Tom Ashby", "Mira Kovac")]
        self.assertEqual(self.kinds([sec(cards=people)], kind="team")[0][0], "people")
        self.assertEqual(self.kinds([sec(cards=people)])[0][0], "people")                                 # named like people on any page
        things = [{"title": t_, "lines": ["From drawings to paint."], "photo": photo} for t_ in ("Kitchen extensions", "Loft conversions", "Garden rooms")]
        self.assertEqual(self.kinds([sec(cards=things)])[0][0], "cards")
        self.assertEqual(self.kinds([sec(cards=[dict(p, photo=None) for p in people])], kind="team")[0], ("people", "roster"))   # no portraits: a list
        fees = [["Treatment", "Fee"], ["Examination", "£38"], ["Scale and polish", "£62"], ["Whitening", "from £290"]]
        got = sections.blocks({"file": "p.html", "kind": "prices", "sections": [sec("Fees", tables=[fees])]}, "depot", "a.example")[0]
        self.assertEqual((got["type"], got["heading"]), ("prices", "Fees"))
        self.assertEqual([r["name"] for g in got["rows"] for r in g["rows"]], ["Examination", "Scale and polish", "Whitening"])   # the column titles are not a price
        self.assertEqual(self.kinds([sec("Hours", tables=[[["Monday", "9 to 5"], ["Sunday", "closed"]]])])[0][0], "table")
        self.assertEqual(self.kinds([sec(quotes=[{"text": "Fair and tidy.", "author": "D. O."}])])[0], ("quotes", "single"))
        self.assertEqual(self.kinds([sec(quotes=[{"text": "x" * 900, "author": ""}, {"text": "Good.", "author": ""}])])[0], ("quotes", "wall"))
        self.assertEqual([k for k, _ in self.kinds([sec("About", paras=["We build."], images=[photo, photo, photo])])], ["media", "gallery"])
        self.assertEqual(self.kinds([sec("Our work", images=[photo, photo])])[0][0], "gallery")

    def test_only_figures_the_business_states_become_statistics(self):
        got = sections.figures(["Зад гърба си имаме 41 жилищни сгради с над 1600 апартамента.", "We are at 58 Brudenell Road since 1991.",
                                "Over 50 years of caring, and 12 staff."])
        self.assertEqual([(f["value"], f["label"].split()[-1]) for f in got], [("41", "сгради"), ("1600", "апартамента"), ("50", "years"), ("12", "staff")])

    def test_a_thin_page_is_lent_the_rest_of_the_site_and_nothing_is_written(self):
        team = {"file": "team.html", "label": "Team", "kind": "team", "lead": "", "photo": None, "sections": [sec(paras=["All our dentists are registered."])]}
        reviews = {"file": "reviews.html", "label": "Reviews", "kind": "page", "lead": "", "photo": None,
                   "sections": [sec(quotes=[{"text": "Two root canals and no pain.", "author": "Anonymous"}])]}
        services = {"file": "services.html", "label": "Treatments", "kind": "services", "lead": "", "photo": None, "sections": [sec("Cosmetic", lists=[["Bridges", "Crowns"]])]}
        contact = {"file": "contact.html", "label": "Contact", "kind": "contact", "lead": "", "photo": None, "sections": []}
        site = [team, reviews, services, contact]
        got = sections.compose(team, site, {"flow": [], "quotes": []}, "nordic", "a.example")
        self.assertEqual([b["type"] for b in got], ["prose", "quotes", "related"])
        self.assertEqual(got[1]["items"][0]["text"], "Two root canals and no pain.")                      # a patient's own words
        links = {i["label"]: i["text"] for i in got[2]["items"]}
        self.assertEqual(links, {"Reviews": "Two root canals and no pain.", "Treatments": "Bridges · Crowns"})   # never the contact page, never itself
        self.assertEqual([b["type"] for b in sections.compose(reviews, site, {"flow": [], "quotes": []}, "nordic", "a.example")], ["quotes", "related"])
        self.assertEqual(sections.compose(contact, site, {"flow": [], "quotes": []}, "nordic", "a.example"), [])
        # one short quote on the site: one page borrows it, the next does not repeat it
        self.assertEqual([b["type"] for b in sections.compose(services, site, {"flow": [], "quotes": []}, "nordic", "a.example")], ["list", "related"])
        tones = [b["tone"] for b in got]
        self.assertEqual(tones[0], "paper")
        self.assertTrue(all(a_ == "paper" or a_ != b_ for a_, b_ in zip(tones, tones[1:])))

    def test_the_home_page_shows_a_taste_of_the_rest_of_the_site(self):
        photo = {"file": "assets/card-1.jpg", "w": 270, "h": 258, "alt": ""}
        people = [{"title": n, "lines": ["Dentist"], "photo": photo if i else None} for i, n in enumerate(
            ("Dr Anna Reyes", "Tom Ashby", "Mira Kovac", "Sam Odei", "Helen Marsh", "Ivo Petrov", "Lena Fox"))]
        pages_ = [{"file": "team.html", "label": "Meet the Team", "kind": "team", "lead": "", "photo": None, "sections": [sec(cards=people)]},
                  {"file": "reviews.html", "label": "Reviews", "kind": "page", "lead": "", "photo": None,
                   "sections": [sec(quotes=[{"text": "Two root canals and no pain.", "author": "Anonymous"}, {"text": "y" * 900, "author": "L. C."}])]},
                  {"file": "about.html", "label": "About", "kind": "about", "lead": "", "photo": None,
                   "sections": [sec(paras=["We have built 41 buildings with 1600 apartments."])]},
                  {"file": "contact.html", "label": "Contact", "kind": "contact", "lead": "", "photo": None, "sections": []}]
        labels = dict(design.LABELS["en"])
        top, rest = sections.home({"flow": [], "quotes": []}, pages_, "nordic", "a.example", labels, [])
        self.assertEqual([(b["type"], b["id"]) for b in top], [("stats", "figures")])
        self.assertEqual([(b["type"], b["id"]) for b in rest], [("people", "team"), ("quotes", "reviews"), ("related", "pages")])
        team = rest[0]
        self.assertEqual((team["heading"], len(team["items"]), team["more"]["file"]), ("Meet the Team", 5, "team.html"))
        self.assertTrue(all(c["photo"] for c in team["items"]))                       # those with a portrait first
        self.assertEqual([q["text"] for q in rest[1]["items"]], ["Two root canals and no pain."])   # the long one stays on its page
        self.assertEqual(rest[1]["more"]["file"], "reviews.html")
        self.assertEqual([i["label"] for i in rest[2]["items"]], ["Meet the Team", "Reviews", "About"])
        self.assertEqual(sections.home({"flow": [], "quotes": []}, pages_[3:], "nordic", "a.example", labels, []), ([], []))   # a site with nothing more

    def test_every_design_renders_in_every_look(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import section_catalogue
        with tempfile.TemporaryDirectory() as d:
            for look in looks.LOOKS:
                html = section_catalogue.build(look, Path(d) / look).read_text(encoding="utf-8")
                for kind, designs in sections.ALL.items():
                    for name in designs:
                        self.assertRegex(html, rf'class="[^"]*sx-{kind}[^"]* v-{name}[ "]', (look, kind, name))
                self.assertEqual(html.count("<h1"), 1)
                self.assertNotIn("Undefined", html)
            css = (Path(d) / "depot" / "redesign" / "assets" / "site.css").read_text(encoding="utf-8")
            self.assertIn(".sx-people", css.replace(".v-portraits .people", ".sx-people"))
            self.assertNotIn("transition:all", css)

    def test_the_reader_finds_cards_reviews_and_loose_text(self):
        """A site built from bare text and line breaks, as many old ones are: no paragraph or heading tags to go by."""
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            for n in range(4):
                Image.new("RGB", (270, 258), (40 * n, 90, 120)).save(Path(d) / f"face-{n}.jpg")
            people = "".join(f'<div class="span3"><a class="team{" lead" if n == 0 else ""}" href="#"><div class="team-pic"><img src="face-{n}.jpg" alt="{name}"></div> {name} '
                             f'<span>{role}<br>GDC No. {1000 + n}</span></a></div>' for n, (name, role) in enumerate(
                                 [("DR. ANNA REYES", "BDS Leeds 2009"), ("Tom Ashby", "Dental Nurse"), ("Mira Kovac", "Practice Manager"), ("Sam Odei", "Receptionist")]))
            (Path(d) / "page.html").write_text(f"""<!doctype html><html><body><article><h1>Meet the Team</h1>
                <div class="intro">All our dentists follow the rules of the General Dental Council.</div>
                <div class="row">{people}</div>
                <div itemscope itemtype="http://schema.org/Review"><div itemprop="reviewBody">Two root canals and no pain.</div>
                  <div itemprop="author"><span itemprop="name"><strong>Anonymous</strong></span></div></div>
                <div class="long">First paragraph of a long letter from a patient about their care.<br><br>Second paragraph, set apart only by blank lines.</div>
                <div>Copyright © Smile Ltd. All rights reserved.</div></article></body></html>""", encoding="utf-8")

            def read():
                from playwright.sync_api import sync_playwright
                with sync_playwright() as p:
                    browser = render._browser(p)
                    try:
                        page = browser.new_page()
                        page.goto((Path(d) / "page.html").as_uri(), wait_until="load")
                        return page.evaluate(audit.FLOW)["flow"]
                    finally:
                        browser.close()
            flow = render._apart(read)
            cards = next(b for b in flow if b["t"] == "cards")["items"]
            self.assertEqual([c["title"] for c in cards], ["DR. ANNA REYES", "Tom Ashby", "Mira Kovac", "Sam Odei"])    # one group, in order
            self.assertEqual(cards[0]["lines"], ["BDS Leeds 2009", "GDC No. 1000"])
            quote = next(b for b in flow if b["t"] == "quote")
            self.assertEqual((quote["text"], quote["by"]), ("Two root canals and no pain.", "Anonymous"))
            words = [b["text"] for b in flow if b["t"] == "p"]
            self.assertEqual(words, ["All our dentists follow the rules of the General Dental Council.",
                                     "First paragraph of a long letter from a patient about their care.",
                                     "Second paragraph, set apart only by blank lines."])                           # and no copyright line
            secs = pages.sections(flow)
            self.assertEqual([c["title"] for s_ in secs for c in s_["cards"]][0], "Dr. Anna Reyes")                 # a name keeps its capitals
            self.assertEqual([q["author"] for s_ in secs for q in s_["quotes"]], ["Anonymous"])


def prospect(**kw):
    base = {"id": 1, "domain": "x.example", "name": "X", "niche": "roofer", "location": "Leeds UK", "emails": ["jane@x.example"], "phones": ["0113 496 0000"],
            "score": 62, "issues": ["Not built for phones", "No way to enquire"], "facts": {"copyrightYear": 2016}, "status": "new"}
    return dict(base, **kw)


class Library(unittest.TestCase):
    """The library to look through, and the rules by which a design is given to content."""

    def test_the_library_is_one_place_with_every_design_named_and_explained(self):
        from orion.agency import library
        with tempfile.TemporaryDirectory() as d:
            front = library.build(Path(d), photos=False)
            shell = front.read_text(encoding="utf-8")
            made = sorted(f.stem for f in (Path(d) / "pages").glob("*.html"))
            self.assertEqual(made, sorted(c[0] for c in library.CATEGORIES))
            everything = "".join((Path(d) / "pages" / f"{name}.html").read_text(encoding="utf-8") for name in made)
            for kind, designs in sections.ALL.items():
                for name in designs:
                    self.assertIn(f'id="i-{kind}-{name}"', everything, (kind, name))
                    self.assertTrue(library.NOTES.get((kind, name)), f"{kind} {name} has no line saying what it is")
            self.assertNotIn("Undefined", everything)
            facts = json.loads((Path(d) / "library.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(facts["designs"], 170)
            self.assertIn(f"{facts['designs']} designs", shell)
            for look in looks.LOOKS:                       # every look's stylesheet is there to switch to
                self.assertTrue((Path(d) / "pages" / "assets" / f"look-{look}.css").stat().st_size > 50000, look)
            self.assertIn('html[data-brand="1"]', (Path(d) / "pages" / "assets" / "brands.css").read_text(encoding="utf-8"))
            self.assertFalse(library.stale(Path(d)))

    def test_a_design_is_only_given_to_content_it_suits(self):
        photo = {"file": "assets/photo-1.jpg", "w": 1600, "h": 1000, "alt": ""}
        long_items = {"type": "list", "heading": "", "items": ["A sentence that is much too long to be set as a pill or in very large type"] * 3}
        for look in looks.LOOKS:
            self.assertIn(sections.choose(long_items, look, "k"), ("ticks",), look)
            two = {"type": "features", "heading": "", "items": [{"title": "A", "text": ["x"]}, {"title": "B", "text": ["y"]}]}
            self.assertNotIn(sections.choose(two, look, "k"), ("bento", "stack", "tabs", "slider", "accordion", "spot"), look)
            few = {"type": "gallery", "heading": "", "items": [photo, photo]}
            self.assertNotIn(sections.choose(few, look, "k"), ("pin", "slider", "marquee", "masonry", "film", "duo", "stack", "strip"), look)
            faces = {"type": "people", "heading": "", "items": [{"title": "Ann Lee", "lines": [], "photo": None}] * 4}
            self.assertNotIn(sections.choose(faces, look, "k"), ("hover", "lead"), look)
        # one heavy effect a page: the second list that would run across the screen does not
        used: dict = {}
        short = {"type": "list", "heading": "", "items": ["Leaks", "Taps", "Boilers", "Drains", "Showers", "Radiators"]}
        picks = [sections.choose(dict(short), "depot", f"k{n}", used) for n in range(8)]
        self.assertLessEqual(picks.count("marquee"), 1)
        self.assertTrue(all(sections._suits(dict(short), d) for d in picks))

    def test_the_opening_is_chosen_among_those_the_photographs_allow(self):
        wide, small = {"w": 1600, "h": 1000}, {"w": 1000, "h": 700}
        for name, look in looks.LOOKS.items():
            for key in ("a.example", "b.example", "c.example", "d.example"):
                self.assertNotIn(looks.hero(look, [], key), ("full", "slides", "glass", "duo", "collage", "frame", "half"), name)
                self.assertNotIn(looks.hero(look, [wide], key), ("slides", "duo", "collage", "type", "glow"), name)
                self.assertNotIn(looks.hero(look, [small, small], key), ("full", "slides", "glass", "collage", "type", "glow"), name)
                self.assertEqual(looks.hero(look, [wide, small], key), looks.hero(look, [wide, small], key))   # the same business, the same opening
        self.assertGreater(len({looks.hero(looks.LOOKS["depot"], [wide, wide, wide], f"{n}.example") for n in range(40)}), 2)

    def test_the_home_page_keeps_what_their_front_page_says(self):
        said = ("We repair boilers of every make and fit bathrooms from a single tap to a full refit, and every job starts with a "
                "visit and a written price, so there is nothing to argue about at the end.")
        home = dict(CONTENT, flow=[h(1, "Plumbers in Leeds since 1998"), para("Family firm. Call 0113 496 0000 for a free written quote today."),
                                   h(2, "How we work"), para(said), h(2, "Latest news"), para("Read our latest news."),
                                   h(2, "2001"), para("We took on our first apprentice."), h(2, "2010"), para("We moved to the workshop on Kirkstall Road."),
                                   h(2, "2019"), para("The founder's daughter joined the firm.")])
        result = {"content": home, "findings": [], "scores": {"health": 60, "areas": {}}, "url": home["url"]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")):
            meta = design.build(result, Path(d), "plumber", "Leeds")
            page = (Path(d) / "redesign" / "index.html").read_text(encoding="utf-8")
        self.assertIn("nothing to argue about at the end", page)                    # their own words, kept
        self.assertNotIn("Read our latest news", page)                              # a line that only pointed elsewhere is not a section
        self.assertIn("timeline:", " ".join(meta["sections"]))                      # years as headings: their history
        self.assertIn("first apprentice", page)
        self.assertIn('"@type": "LocalBusiness"', page)                             # and what a search engine reads
        self.assertIn('property="og:title"', page)
        self.assertRegex(page, r'<link rel="icon" href="data:image/svg\+xml,')
        services = design.home_services(home, pages.build(home, design.LABELS["en"]))
        self.assertEqual([s_["heading"] for s_ in services], ["Boiler repairs", "Bathroom fitting", "Blocked drains"])
        self.assertEqual(pages.find_address({"address": "The company has a fleet of brand new trucks and experienced drivers. Holds License № 22678 "
                                                        "for international road transport of goods.", "site": []}), "")   # a sentence is not an address


class Pictures(unittest.TestCase):
    """Text sections with no picture of their own are given one: found in the free libraries, or made on this PC."""

    LONG = "We repair boilers of every make and fit bathrooms from a single tap to a full refit, and every job starts with a visit and a written price."

    def page(self, n):                                  # sections long enough to stand as text (three short ones in a row are "points")
        return [sec(f"Heading {i}", paras=[self.LONG, self.LONG, self.LONG, self.LONG]) for i in range(n)]

    def test_every_other_text_section_and_the_pages_take_turns(self):
        from orion.agency import pictures
        about, services = self.page(6), self.page(2)
        points = [sec(h_, paras=["One short point about it."]) for h_ in ("Written prices", "One person", "Guaranteed")]
        got = pictures.slots([("about.html", about), ("services.html", services), ("why.html", points)], sections.loose, 10)
        self.assertEqual([(f, s_["heading"]) for f, s_ in got], [("about.html", "Heading 0"), ("services.html", "Heading 0"),
                                                               ("about.html", "Heading 2"), ("about.html", "Heading 4")])
        self.assertEqual(len(pictures.slots([("about.html", about)], sections.loose, 2)), 2)             # the budget for the whole site
        photo = {"file": "assets/photo-1.jpg", "w": 1200, "h": 800, "alt": ""}
        beside = [sec("Has its own", paras=[self.LONG] * 4, images=[photo])] + self.page(3)
        self.assertEqual([s_["heading"] for _, s_ in pictures.slots([("a.html", beside)], sections.loose, 10)], ["Heading 1"])   # not right after a picture
        self.assertEqual(pictures.slots([("a.html", [sec("Short", paras=["Too little to sit beside a picture."])])], sections.loose, 10), [])
        self.assertEqual(sections.loose(points), [])                                                   # a row of short points stays a row of points

    def test_found_photographs_are_placed_credited_and_remembered(self):
        from orion.agency import pictures
        told = [" ".join(self.LONG.replace("boilers", word) for _ in range(4)) for word in ("boilers", "radiators", "cylinders")]
        long_site = dict(CONTENT, site=[dict(CONTENT["site"][0], flow=[h(2, "A family firm"), para(ABOUT), para(told[0]), h(2, "How we work"), para(told[1]),
                                                                        h(2, "Our promise"), para(told[2])])] + CONTENT["site"][1:])
        result = {"content": long_site, "findings": [], "scores": {"health": 60, "areas": {}}, "url": long_site["url"]}
        asked = []

        def photograph(brief, what, assets, n, seen):
            asked.append(what)
            return {"file": f"https://images.example/{n}.jpg", "w": 1600, "h": 1000, "alt": "", "focus": "50% 50%",
                    "stock": {"by": f"Photographer {n}", "by_url": "https://example.org/p", "provider": "Unsplash"}}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")), \
                mock.patch.object(pictures, "_photograph", side_effect=photograph):
            meta = design.build(result, Path(d), "plumber", "Leeds")
            about = (Path(d) / "redesign" / "about.html").read_text(encoding="utf-8")
            self.assertEqual(about.count("https://images.example/"), 2)                                # every other text section of the page
            self.assertIn("sx-media", about)
            self.assertIn("Photographer 1", about)                                                    # credited in the footer, on every page
            self.assertIn("Placeholder photographs:", (Path(d) / "redesign" / "index.html").read_text(encoding="utf-8"))
            self.assertIn("beside a section about: A family firm", asked[0])
            self.assertEqual((meta["stock"], meta["generated"]), (len(asked), 0))
            self.assertNotIn("images.example", (Path(d) / "redesign" / "contact.html").read_text(encoding="utf-8").split("<footer")[0])
            first = len(asked)
            again = design.build(result, Path(d), "plumber", "Leeds", look="another")                 # another look: the same pictures, nothing asked again
            self.assertEqual((len(asked), again["stock"]), (first, first))
            with mock.patch.object(pictures, "most", return_value=0):                                 # switched off in Settings
                self.assertEqual(design.build(result, Path(d), "plumber", "Leeds")["stock"], 0)

    def test_where_no_photograph_fits_one_is_made_and_said_to_be(self):
        from orion.agency import pictures
        from PIL import Image
        result = {"content": CONTENT, "findings": [], "scores": {"health": 60, "areas": {}}, "url": CONTENT["url"]}
        made, freed = [], []

        def make(ctx, brief, assets, n):
            assets.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (1024, 768), (90, 120, 150)).save(assets / f"made-{n}.jpg")
            made.append(brief["scene"])
            return assets / f"made-{n}.jpg"
        verdicts = iter([{"shows": "a van outside a house", "fits": True, "focus": "centre"}, {"shows": "a cat", "fits": False, "focus": "centre"}])
        with tempfile.TemporaryDirectory() as d, mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")), \
                mock.patch.object(pictures, "_photograph", return_value=None), mock.patch.object(pictures, "_make", side_effect=make), \
                mock.patch.object(pictures, "_card_to_the_generator", side_effect=lambda: freed.append(1)), \
                mock.patch.object(pictures.config, "TEST", False), mock.patch.object(pictures, "generated", return_value=2), \
                mock.patch.object(pictures.stock, "judge", side_effect=lambda *a, **k: next(verdicts, None)):
            none = design.build(result, Path(d), "plumber", "Leeds")                                  # no running tool to generate for: text stays text
            self.assertEqual((none["generated"], made), (0, []))
            meta = design.build(result, Path(d), "plumber", "Leeds", ctx=object())
            self.assertEqual(len(freed), 1)                                                           # the generator is given the card once, for the batch
            self.assertEqual((meta["generated"], meta["stock"]), (1, 0))                              # one kept; the one the model refused is not used
            pages_ = "".join(f.read_text(encoding="utf-8") for f in (Path(d) / "redesign").glob("*.html"))
            self.assertEqual((Path(d) / "redesign" / "about.html").read_text(encoding="utf-8").split("sx-related")[0].count('src="assets/made-'), 1)
            self.assertIn("illustrations generated for this proposal", pages_)
            self.assertEqual(len(list((Path(d) / "redesign" / "assets").glob("made-*.jpg"))), 1)       # the refused one was deleted
            count = len(made)
            design.build(result, Path(d), "plumber", "Leeds", ctx=object())                           # neither is made again
            self.assertEqual(len(made), count)


class Judging(unittest.TestCase):
    """The redesign is set beside the site it replaces by the audit's own checks."""

    def test_the_redesign_is_measured_with_the_checks_their_site_was(self):
        from orion.agency import judge
        before = {"mobile": 40, "speed": 82, "trust": 80, "google": 45, "enquiries": 55, "design": 70}
        original = {"content": CONTENT, "url": CONTENT["url"], "scores": {"health": 58, "areas": before},
                    "findings": [{"area": "mobile", "points": 60, "title": "The site is not built for phones"},
                                 {"area": "google", "points": 20, "title": "No description for Google"}],
                    "facts": {"desktop": {"map": False}}}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")):
            design.build(original, Path(d), "plumber", "Leeds")
            v = judge.verdict(original, Path(d))
            self.assertEqual(v["problems"], [])                                     # every section came into view when the page was scrolled
            self.assertTrue(v["better"], v)
            self.assertGreaterEqual(v["after"], 90)
            self.assertEqual(v["worse"], [])
            self.assertEqual((v["fixed"], v["found"]), (2, 2))
            self.assertEqual(v["kept"]["share"], 1.0)                               # none of their text was lost
            self.assertLess(v["weight"], 1.0)
            self.assertIn("58 out of 100", judge.said(v))
            self.assertIn("not lower in any area", judge.said(v))
            # a site that already passes everything is not beaten, and that is said
            sound = dict(original, scores={"health": 100, "areas": {a: 100 for a in before}}, findings=[])
            w = judge.verdict(sound, Path(d))
            self.assertFalse(w["better"])
            self.assertRegex(judge.said(w), "NOT better everywhere|does not score higher")
            # an entrance that never plays is a section a visitor never sees: found, and named
            js = Path(d) / "redesign" / "assets" / "site.js"
            js.write_text("window.__orion = 1;", encoding="utf-8")
            broken = judge.verdict(original, Path(d))
            self.assertTrue(any("never came into view" in x for x in broken["problems"]), broken["problems"])

    def test_text_that_went_missing_is_counted(self):
        from orion.agency import judge
        flows = {"content": {"flow": [para("A" * 30 + " this paragraph is long enough to be counted as one of theirs, certainly so.")],
                             "site": [{"flow": [para("Another paragraph of theirs which the new site does not carry, alas, at all whatsoever.")]}]}}
        got = judge.kept(flows, "<p>" + "a" * 30 + " THIS paragraph is long enough to be counted as one of theirs, certainly so.</p>")
        self.assertEqual((got["share"], got["paragraphs"], len(got["missing"])), (0.5, 2, 1))


class Prospects(unittest.TestCase):
    """Which kind of business to look for, and how good a prospect each one is: counted, not guessed."""

    def test_with_no_record_the_best_paying_trade_is_chosen_and_explained(self):
        pick = prospects.choose("Leeds UK", [])
        self.assertEqual(pick["niche"], "roofer")
        self.assertIn("I chose roofers:", pick["said"])
        self.assertLess(prospects.rank("Leeds UK", [])[-1]["worth"], 50)                      # a cafe is not where the money is
        self.assertEqual([prospects.sphere_of(n)[0] for n in ("construction company", "Lawyer", "hotel", "dentist")],
                         ["builder", "solicitor", "boutique hotel", "dentist"])
        self.assertIsNone(prospects.sphere_of("llama farm"))
        self.assertEqual(prospects.local_name("roofer", "Sofia, Bulgaria"), "ремонт на покриви фирма")   # searched for in the place's language
        self.assertEqual(prospects.local_name("construction company", "Пловдив"), "строителна фирма")
        self.assertEqual(prospects.local_name("roofer", "Leeds UK"), "")
        self.assertEqual(prospects.local_name("llama farm", "Sofia"), "")

    def test_its_own_record_and_what_it_has_already_seen_move_the_choice(self):
        seen = [prospect(id=n, domain=f"r{n}.example") for n in range(9)]                     # nine roofers in Leeds already saved
        self.assertNotEqual(prospects.choose("Leeds UK", seen)["niche"], "roofer")
        self.assertEqual(prospects.choose("Manchester UK", [])["niche"], "roofer")            # another town is fresh ground
        tidy = [prospect(id=n, domain=f"d{n}.example", niche="dentist", location="York", score=8, emails=[]) for n in range(6)]
        with mock.patch.object(prospects.config, "get", lambda k, d=None: d):
            before = next(r for r in prospects.rank("Leeds UK", []) if r["niche"] == "dentist")["worth"]
            after = next(r for r in prospects.rank("Leeds UK", tidy) if r["niche"] == "dentist")["worth"]
        self.assertLess(after, before - 10)                                                   # six dental sites in good shape: dentists drop
        self.assertEqual(prospects.where([prospect(location="York"), prospect(location="Leeds UK"), prospect(location="Leeds UK")]), "Leeds UK")

    def test_a_business_is_judged_on_need_means_and_reach(self):
        words = ("Smith Roofing Ltd. Established 1987. Members of the Federation of Master Builders and TrustMark. "
                 "New roofs from £6,500. We are hiring roofers.")
        content = {"footerText": ["Smith Roofing Ltd"], "navLinks": [], "site": [{"kind": "team", "flow": [
            {"t": "cards", "items": [{"title": n, "lines": []} for n in "abcd"]}]}], "flow": []}
        with mock.patch.object(prospects.config, "get", lambda k, d=None: d):
            good = prospects.evaluate(prospect(name="Smith Roofing Ltd"), content, words)
            self.assertEqual(good["verdict"], "pitch")
            self.assertGreaterEqual(good["means"], 80)
            bare = prospects.evaluate(prospect(), {"site": [], "flow": [], "footerText": [], "navLinks": []}, "We fix roofs.")
            self.assertEqual(bare["means"], 62)                                               # the trade alone: room above it for what a site shows
            said = " | ".join(good["reasons"])
            for must in ("needs it: Not built for phones", "© 2016", "a high-value trade", "a team of 4", "trading about", "accredited", "a named email (jane@x.example)"):
                self.assertIn(must, said)
            fine = prospects.evaluate(prospect(score=12), content, words)                     # a modern site: nothing to sell
            self.assertEqual((fine["verdict"], fine["reasons"][0][:27]), ("skip", "their site is in good shape"))
            mute = prospects.evaluate(prospect(emails=[], phones=[]), content, words)
            self.assertEqual((mute["verdict"], mute["reach"]), ("skip", 10))
            call = prospects.evaluate(prospect(emails=[]), content, words)
            self.assertEqual(call["reach"], 40)
            self.assertIn("it has to be a call", " | ".join(call["reasons"]))
            small = prospects.evaluate(prospect(niche="cafe", name="Corner Cafe", emails=["info@x.example"], facts={"generator": "Wix.com Website Builder"}),
                                       {"site": [], "flow": [], "footerText": [], "navLinks": []}, "Coffee and cake.")
            self.assertEqual(small["verdict"], "maybe")                                       # needs it, but few signs it would pay
            self.assertIn("few signs that they would spend", small["reasons"][0])
            self.assertLess(small["means"], 45)
            gone = prospects.evaluate(prospect(facts={"taken_over": True}), content, words)
            self.assertEqual(gone["verdict"], "maybe")
            lists = prospects.evaluate(prospect(name="BuildFinder"), content, "The business directory of roofers. Compare quotes from companies in Leeds.")
            self.assertEqual((lists["verdict"], lists["reasons"][0][:33]), ("skip", "this looks like a directory or a "))
            giant = prospects.evaluate(prospect(name="Lindner Group"), content, "A global leader with subsidiaries worldwide and 7,500 employees.")
            self.assertEqual(giant["verdict"], "maybe")
            self.assertIn("a large group", giant["reasons"][0])

    def test_the_image_server_is_shut_only_when_it_is_orions_and_idle(self):
        from orion import comfyui
        import psutil

        class Proc:
            def __init__(self, line): self.line, self.ended = line, False
            def cmdline(self): return self.line
            def children(self, recursive=True): return []
            def terminate(self): self.ended = True
            def is_running(self): return not self.ended
            def kill(self): self.ended = True

        class Api:
            def __init__(self, busy): self.busy = busy
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def get(self, url): return mock.Mock(json=lambda: {"queue_running": [1] if self.busy else [], "queue_pending": []})

        with tempfile.TemporaryDirectory() as d:
            pid = Path(d) / "server.pid"
            ours = Proc(["C:/ComfyUI_windows_portable/python_embeded/python.exe", "-s", "C:/ComfyUI_windows_portable/ComfyUI/main.py"])
            with mock.patch.object(comfyui, "_pidfile", lambda: pid), mock.patch.object(psutil, "wait_procs", lambda procs, timeout=0: None):
                self.assertFalse(comfyui.stop())                                              # no record of having started one: nothing is touched
                pid.write_text("4242")
                with mock.patch.object(psutil, "Process", lambda n: Proc(["C:/Windows/notepad.exe"])):
                    self.assertFalse(comfyui.stop())                                          # that number is some other program now
                with mock.patch.object(psutil, "Process", lambda n: ours), mock.patch.object(comfyui, "client", lambda: Api(busy=True)):
                    self.assertFalse(comfyui.stop())                                          # a job is in it
                    self.assertFalse(ours.ended)
                with mock.patch.object(psutil, "Process", lambda n: ours), mock.patch.object(comfyui, "client", lambda: Api(busy=False)):
                    self.assertTrue(comfyui.stop())
                    self.assertTrue(ours.ended)
                    self.assertFalse(pid.exists())


class Models(unittest.TestCase):
    """3D models made on this PC, and the 3D opening of the local redesign that shows one."""

    class Quiet:
        def progress(self, text): pass
        def stage(self, *a): pass
        def check(self): pass

    def test_names_survive_any_alphabet(self):
        self.assertEqual(models3d.slug("Примерстрой 2000 АД"), "primerstroy-2000-ad")
        self.assertEqual(models3d.slug("Smith & Sons!"), "smith-sons")
        self.assertEqual(models3d._colour("red; rm -rf"), "#c8ccd2")           # only a colour is ever passed on

    def test_blender_sets_a_name_in_letters(self):
        try:
            models3d.blender_exe()
        except RuntimeError:
            self.skipTest("Blender is not installed on this PC")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(models3d, "LIB", Path(d)):
            meta = models3d.wordmark("Примерстрой", "steel", "#00adee")
            glb = Path(meta["file"]).read_bytes()
            self.assertEqual(glb[:4], b"glTF")
            self.assertGreater(len(glb), 20000)
            self.assertGreater(Path(meta["preview"]).stat().st_size, 3000)
            self.assertEqual((meta["kind"], meta["text"]), ("wordmark", "Примерстрой"))
            self.assertGreater(meta["size"][0], meta["size"][2] * 3)                 # wider than tall: the letters stand in a row
            self.assertEqual([m["name"] for m in models3d.library()], ["wordmark-primerstroy"])
            self.assertEqual(sorted(f.suffix for f in Path(d).iterdir() if f.is_file()), [".glb", ".json", ".png"])   # nothing left behind

    def test_a_lead_gets_its_trades_object_or_its_own_name(self):
        tooth = {"name": "human-molar-tooth", "subject": "human molar tooth", "judged": {"recognisable": True, "shows": "a tooth"}}
        blob = {"name": "blob", "subject": "desk calculator", "judged": {"recognisable": False, "shows": "a lump"}}
        word = {"name": "wordmark-x", "text": "X"}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(models3d, "LEADS", Path(d)), mock.patch.object(models3d, "attach") as attach, \
                mock.patch.object(models3d.config, "TEST", False), mock.patch.object(models3d, "library", return_value=[]), \
                mock.patch.object(models3d, "wordmark", return_value=word) as letters:
            with mock.patch.object(models3d, "generate", return_value=tooth) as made:
                self.assertEqual(models3d.for_lead(self.Quiet(), {"domain": "a.example", "name": "Smile", "niche": "dentist"}), tooth)
                self.assertEqual(made.call_args.args[1:], ("human molar tooth", "porcelain", "#f4f1ea"))
            with mock.patch.object(models3d, "generate", return_value=blob):        # not recognisable: never shown
                self.assertEqual(models3d.for_lead(self.Quiet(), {"domain": "b.example", "name": "Sums Ltd", "niche": "accountant"}), word)
            with mock.patch.object(models3d, "generate", side_effect=RuntimeError("no graphics memory")):
                self.assertEqual(models3d.for_lead(self.Quiet(), {"domain": "c.example", "name": "Pipes", "niche": "plumber"}), word)
            with mock.patch.object(models3d, "generate", side_effect=AssertionError("no object stands for this trade")):
                self.assertEqual(models3d.for_lead(self.Quiet(), {"domain": "d.example", "name": "Nine Yards", "niche": "consultancy"}), word)
            self.assertEqual(letters.call_args.args[0], "Nine Yards")
            self.assertEqual(attach.call_count, 4)

    def test_the_3d_opening_is_asked_for_kept_and_taken_off(self):
        result = {"content": dict(CONTENT), "findings": [], "scores": {"health": 60, "areas": {}}, "url": CONTENT["url"]}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(design.llm, "chat", side_effect=RuntimeError("no model")):
            out = Path(d)
            flat = design.build(result, out, "plumber", "Leeds")
            self.assertNotEqual(flat["hero"], "stage")
            self.assertEqual(design.build(result, out, "plumber", "Leeds", look="3d")["hero"], flat["hero"])     # no model: nothing to show
            (out / "models").mkdir()
            (out / "models" / "wrench.glb").write_bytes(b"glTF" + bytes(64))
            meta = design.build(result, out, "plumber", "Leeds", look="3d")
            self.assertEqual((meta["hero"], meta["model"], meta["theme"]), ("stage", "wrench", flat["theme"]))    # the look is kept
            home = (out / "redesign" / "index.html").read_text(encoding="utf-8")
            self.assertIn('data-o3d-showpiece data-model="assets/models/wrench.glb"', home)
            self.assertEqual(home.count("<h1"), 1)
            self.assertIn("assets/3d/showpiece.js", home)
            for f in ("3d/orion3d.min.js", "3d/showpiece.js", "3d/models.js", "models/wrench.glb"):
                self.assertTrue((out / "redesign" / "assets" / f).exists(), f)
            self.assertFalse((out / "redesign" / ".claude").exists())               # the skill is for Claude's builds, not this
            self.assertEqual(design.build(result, out, "plumber", "Leeds", look="another")["hero"], "stage")      # kept across looks
            off = design.build(result, out, "plumber", "Leeds", look="flat")
            self.assertNotEqual(off["hero"], "stage")
            self.assertFalse((out / "redesign" / "assets" / "3d").exists())
            self.assertNotIn("orion3d", (out / "redesign" / "index.html").read_text(encoding="utf-8"))

    def test_a_3d_build_is_given_the_leads_models(self):
        with tempfile.TemporaryDirectory() as d:
            models = Path(d) / "leads" / "smith.example" / "models"
            models.mkdir(parents=True)
            (models / "adjustable-pipe-wrench.glb").write_bytes(b"glTF" + bytes(64))
            (project, _), _ = Build().prepared(d, commands=False, style="3d")
            self.assertTrue((project / "assets" / "models" / "adjustable-pipe-wrench.glb").exists())
            brief = (project / "brief" / "BRIEF.md").read_text(encoding="utf-8")
            self.assertIn("`adjustable-pipe-wrench.glb`", brief)
            self.assertIn("never shown as its own products", brief)


class FakeFTP:
    """A hosting account in memory: just enough FTP to prove what gets written and deleted where."""

    def __init__(self, tree: dict):
        self.tree, self.at = tree, []

    def _dir(self, path=None) -> dict:
        d = self.tree
        for part in (self.at if path is None else path):
            d = d[part]
        return d

    def pwd(self):
        return "/" + "/".join(self.at)

    def cwd(self, name):
        if name.startswith("/"):
            self.at = [x for x in name.split("/") if x]
        elif name == "..":
            self.at = self.at[:-1]
        elif isinstance(self._dir().get(name), dict):
            self.at = self.at + [name]
        else:
            raise publish.ftplib.error_perm("550 no such folder")

    def mkd(self, name):
        self._dir()[name] = {}

    def nlst(self):
        return list(self._dir())

    def storbinary(self, cmd, fh):
        self._dir()[cmd.split(" ", 1)[1]] = fh.read()

    def delete(self, name):
        if isinstance(self._dir()[name], dict):
            raise publish.ftplib.error_perm("550 is a folder")
        del self._dir()[name]

    def rmd(self, name):
        assert self._dir()[name] == {}, "folder not empty"
        del self._dir()[name]

    def quit(self):
        pass


class Preview(unittest.TestCase):
    SETTINGS = {"host": "h", "port": 21, "tls": True, "tls_name": "", "remote_dir": "public_html/preview",
                "base_url": "https://me.example/preview", "user": "u", "password": "p"}

    def site(self, d: str) -> Path:
        folder = Path(d) / "redesign"
        (folder / "assets" / "fonts").mkdir(parents=True)
        (folder / "index.html").write_text("<html>page</html>", encoding="utf-8")
        (folder / "assets" / "photo-1.jpg").write_bytes(b"jpg")
        (folder / "assets" / "fonts" / "a.woff2").write_bytes(b"font")
        return folder

    def test_upload_then_remove_touches_only_its_own_folder(self):
        tree = {"public_html": {"index.php": b"the real site", "preview": {"someone-else-12345678": {"index.html": b"x"}}}}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(publish, "_connect", lambda s: FakeFTP(tree)):
            slug = publish.new_slug("Smith & Sons Plumbing")
            self.assertRegex(slug, r"^smith-sons-plumbing-[0-9a-f]{8}$")
            self.assertEqual(publish.upload(self.site(d), slug, self.SETTINGS), 3)
            previews = tree["public_html"]["preview"]
            self.assertEqual(previews[slug]["index.html"], b"<html>page</html>")
            self.assertEqual(previews[slug]["assets"]["fonts"]["a.woff2"], b"font")
            self.assertEqual(previews["index.html"], publish.BLANK)          # the folder cannot be listed
            self.assertEqual(publish.remove(slug, self.SETTINGS), 3)
            self.assertNotIn(slug, previews)
            self.assertEqual(tree["public_html"]["index.php"], b"the real site")
            self.assertIn("someone-else-12345678", previews)
            for bad in ("", "..", "../public_html", "a/b", "short"):
                with self.assertRaises(RuntimeError):
                    publish.remove(bad, self.SETTINGS)

    def test_no_password_goes_out_unencrypted(self):
        with self.assertRaises(RuntimeError):
            publish._connect(dict(self.SETTINGS, tls=False, host="ftp.example.com"))

    def test_setup_is_explained_when_missing(self):
        with mock.patch.object(publish.config, "secret", return_value=""), self.assertRaises(RuntimeError) as e:
            publish.settings()
        self.assertIn("PREVIEW_FTP_PASSWORD", str(e.exception))

    def test_the_draft_carries_the_link_once_a_preview_is_online(self):
        url = "https://me.example/preview/smith-sons-1a2b3c4d/"
        lead = {"domain": "smith.example", "name": "Smith & Sons", "niche": "plumber", "location": "Leeds",
                "issues": ["The site is not built for phones"], "facts": {"preview": {"slug": "x", "url": url}}}
        with mock.patch.object(leads.llm, "write", side_effect=RuntimeError("no model")):
            text = leads._draft(lead)
        self.assertEqual(text.count(url), 1)
        self.assertLess(text.index(url), text.index(leads.OPT_OUT["en"]))


if __name__ == "__main__":
    unittest.main()
