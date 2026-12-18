"""Outreach emails: every audit finding has its Bulgarian sentence, redrafts obey, the model cannot invent.

Run: .venv\\Scripts\\python.exe scripts\\test_outreach.py
No model, no network, no lead database: the model call is stubbed and the lead is made here.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("ORION_TEST", "1")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from orion.agency import audit, outreach  # noqa: E402

D = dict(load=7000, lcp=5000, bytes=6e6, imgsOversized=3, cls=0.3, mixed=1, copyrightYear=2019, imgsBroken=2, favicon=False,
         plugins=1, noindex=True, title="x", description="", h1=0, localSchema=False, imgs=4, imgsNoAlt=3, words=100, og=False,
         cta=False, phoneInText=True, telLinks=0, forms=0, mailLinks=0, reviews=False, map=False, layoutTables=1, oldTags=0,
         lowContrast=0.25, families=["a", "b", "c", "d", "e"], gambling=0)
M = dict(viewport=False, overflow=False, cutOff=0, taps=10, tinyTaps=5, smallText=0.4)
SIG = "Alex Example\nalex@example.com"


def lead(tmp: Path, **facts) -> tuple[dict, dict]:
    findings = audit._checks(dict(D, load=4000, lcp=1000, bytes=3.7e6), dict(M, viewport=True), True)
    l = {"id": 1, "domain": "primer.bg", "name": "Пример ООД", "niche": "construction company", "location": "Sofia",
         "issues": [], "facts": facts, "outreach": ""}
    return l, {"findings": sorted(findings, key=lambda f: -f["points"]), "content": {"cyrillic": True}}


class Bulgarian(unittest.TestCase):
    def test_every_problem_the_audit_can_find_has_its_bulgarian_sentence_with_the_number_in_it(self):
        found = {}
        for d, m, https in ((D, M, False), (dict(D, load=4000, bytes=3e6, imgs=0), dict(M, viewport=True, cutOff=3), True),
                            (D, dict(M, viewport=True, overflow=True), True)):
            for f in audit._checks(d, m, https):
                found[f["title"]] = f
        found["This address now shows gambling content"] = {"title": "This address now shows gambling content", "why": ""}
        self.assertGreaterEqual(len(found), 36)                           # every row of the audit was produced
        missing = [t for t, f in found.items() if not outreach.bulgarian(f)]
        self.assertEqual(missing, [])
        slow = outreach.bulgarian(found["Slow to load: 7.0 seconds"])
        self.assertEqual(slow["title"], "Сайтът се зарежда бавно: 7,0 секунди")          # decimal comma
        self.assertIn("50%", outreach.bulgarian(found["50% of links and buttons are too small to tap"])["title"])
        for f in found.values():
            self.assertFalse(outreach.RUSSIAN.search(outreach.bulgarian(f)["title"] + " " + outreach.bulgarian(f)["why"]))


class Redrafts(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.real = outreach._write
        self.calls = []

    def tearDown(self):
        outreach._write = self.real

    def model(self, answer: str):
        def write(system, prompt):
            self.calls.append((system, prompt))
            return answer
        outreach._write = write

    def test_a_bulgarian_first_draft_needs_no_model_and_names_their_own_problems(self):
        l, a = lead(self.tmp)
        self.model("should never be asked")
        r = outreach.compose(l, self.tmp, a, SIG)
        self.assertEqual((r["language"], r["how"], self.calls), ("bg", "template", []))
        self.assertTrue(r["text"].startswith("Тема: Няколко наблюдения за primer.bg"))
        self.assertIn("Разгледах сайта на Пример ООД (primer.bg)", r["text"])
        self.assertIn("Страницата казва на Google да не я показва", r["text"])       # their costliest problem comes first
        speed = outreach.template(outreach.material(l, self.tmp, a), "bg", outreach.options("за скоростта, по-подробно"))
        self.assertIn("Зареждането отнема 4,0 секунди", speed)                     # with the number measured on their site
        self.assertTrue(r["text"].rstrip().endswith(outreach.OPT_OUT["bg"]))
        self.assertIn(SIG, r["text"])

    def test_language_length_tone_and_focus_change_without_a_model_in_either_language(self):
        l, a = lead(self.tmp)
        self.model("should never be asked")
        first = outreach.compose(l, self.tmp, a, SIG)["text"]
        en = outreach.compose(l, self.tmp, a, SIG, instruction="in English, shorter and more formal, about speed", previous=first)
        self.assertEqual((en["language"], en["how"], self.calls), ("en", "template", []))
        self.assertTrue(en["text"].startswith("Subject: How fast primer.bg loads"))
        self.assertIn("Dear Sir or Madam,", en["text"])
        self.assertIn("Takes 4.0 seconds to load", en["text"])             # the speed problem leads, with its number
        self.assertNotIn("\n2. ", en["text"])                              # short: one problem
        bg = outreach.compose(l, self.tmp, a, SIG, instruction="по-кратко и официално, за скоростта", previous=first)
        self.assertEqual((bg["language"], bg["how"]), ("bg", "template"))
        self.assertIn("Уважаеми дами и господа,", bg["text"])
        self.assertTrue(bg["text"].startswith("Тема: Скоростта на primer.bg"))
        same = outreach.compose(l, self.tmp, a, SIG, instruction="shorter", previous=first)
        self.assertEqual(same["language"], "bg")                           # a redraft keeps the draft's language
        nothing = outreach.compose(l, self.tmp, a, SIG, instruction="make it about accessibility", previous=first)
        self.assertIn("Nothing about accessibility was found", nothing["note"])
        self.assertTrue(nothing["text"].startswith("Тема: Няколко наблюдения"))   # and does not pretend otherwise

    def test_a_free_instruction_goes_to_the_model_and_its_text_is_used_only_if_it_is_sound(self):
        l, a = lead(self.tmp)
        first = outreach.compose(l, self.tmp, a, SIG)["text"]
        good = ("Тема: Наблюдения за сайта на Пример\n\nЗдравейте,\n\nТъй като сме от един и същи град, исках да споделя с Вас "
                "няколко наблюдения за сайта Ви. В горната част липсва ясна следваща стъпка за посетителя, а част от "
                "текста се чете трудно върху фона си.\n\nПодготвих примерен вариант с Вашите текстове и снимки. Желаете ли да го видите?")
        self.model(good)
        r = outreach.compose(l, self.tmp, a, SIG, instruction="започни с това, че сме от същия град", previous=first)
        self.assertEqual((r["how"], r["note"]), ("model", ""))
        self.assertIn("CURRENT DRAFT", self.calls[0][1])
        self.assertNotIn(SIG.splitlines()[0], self.calls[0][1])            # the model is not shown the signature
        for bad, why in ((good.replace("няколко наблюдения", "97 наблюдения"), "a number that was not measured"),
                         (good.replace("исках да споделя", "я хочу сказать что это"), "Russian or English"),
                         (good + " Вижте https://primer.bg/novo", "a web address"),
                         ("Sure! Here is a draft.", "not come back as an email")):
            self.model(bad)
            r = outreach.compose(l, self.tmp, a, SIG, instruction="започни с това, че сме от същия град", previous=first)
            self.assertEqual(r["how"], "template")
            self.assertIn(why, r["note"])
            self.assertIn("Разгледах сайта на Пример ООД", r["text"])      # the sound version is what is kept

    def test_the_link_is_added_by_code_the_measured_score_is_quoted_and_old_drafts_are_kept(self):
        l, a = lead(self.tmp, preview={"url": "https://dimov.example/p/primer"},
                    redesign={"judged": {"before": 78, "after": 97, "better": True}})
        (self.tmp / "compare.jpg").write_bytes(b"x")
        self.model("should never be asked")
        r = outreach.compose(l, self.tmp, a, SIG)
        self.assertIn("получава 97 от 100 срещу 78", r["text"])
        self.assertEqual(r["text"].count("https://dimov.example/p/primer"), 1)
        without = outreach.compose(l, self.tmp, a, SIG, instruction="without the redesign", previous=r["text"])
        self.assertNotIn("https://", without["text"])
        self.assertNotIn("97", without["text"])
        outreach.remember(self.tmp, r, "")
        outreach.remember(self.tmp, without, "without the redesign")
        kept = [json.loads(x) for x in (self.tmp / "email-history.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual((len(kept), kept[0]["text"], kept[0]["then_asked"]), (1, r["text"], "without the redesign"))
        self.assertEqual((self.tmp / "email.txt").read_text(encoding="utf-8"), without["text"])


if __name__ == "__main__":
    unittest.main()
