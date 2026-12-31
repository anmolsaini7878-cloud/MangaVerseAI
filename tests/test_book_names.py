"""Books: character-name pronunciation (R2). Names come from how the book
itself capitalises them; their origin needs evidence; the owner's entries win;
the Hindi translation gets the same spellings (Gemini mocked — no requests)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import book_names as bn
from backend import book_translation as bt
from backend import books
from backend import main as mm


XIANXIA = "\n\n".join([
    "Chapter 1",
    "Fang Yue looked at the mountain. The Silver Moth moved in his hand.",
    "\u201cBrother,\u201d Fang Zhong said, \u201cthe clan elder Gu Yuan Bo is waiting.\u201d",
    "Fang Yue smiled coldly. Xiao Lan walked past them and Fang Zhong bowed.",
    "In spring the village of Qing Shan held its ceremony. Fang Yue and Fang Zhong stood with Xiao Lan.",
    "Later Gu Yuan Bo called for Fang Yue again, and Xiao Lan followed Fang Zhong to the hall.",
] * 3)
ENGLISH = "\n\n".join([
    "Chapter 1",
    "Harry looked at the castle. Hermione said that Ron was late again.",
    "In the morning Harry and Ron walked to the lake where Hermione waited for them.",
    "Harry smiled. Ron laughed. Hermione rolled her eyes at Harry and Ron.",
] * 3)

LIGHT_NOVEL = "\n\n".join([
    "Chapter 1",
    "\u201cGood morning, Sasuke-kun,\u201d Tomoe said. Sasuke looked at the Chinese teacher by the door.",
    "Tomoe-san laughed. Ryuu and Sasuke walked to school while Tomoe waited by the gate.",
    "The Chinese teacher nodded at Ryuu. Sasuke smiled and Tomoe followed Ryuu and Sasuke into the hall.",
] * 3)


class Unit(unittest.TestCase):
    def test_candidates_use_the_books_own_capitalisation(self):
        names = [w for w, _ in bn.candidates(XIANXIA, min_count=3)]
        for n in ("Fang", "Yuan", "Zhong", "Xiao", "Lan"):
            self.assertIn(n, names)
        self.assertNotIn("Brother", names, "sentence-initial only")
        self.assertNotIn("Chapter", names)

    def test_origin_needs_evidence(self):
        names = [w for w, _ in bn.candidates(XIANXIA, min_count=3)]
        self.assertEqual(bn.names_origin({}, names, XIANXIA)[0], "zh")
        en = [w for w, _ in bn.candidates(ENGLISH, min_count=3)]
        self.assertIsNone(bn.names_origin({}, en, ENGLISH)[0], "English names are not given a Chinese reading")
        self.assertEqual(bn.names_origin({}, en, ENGLISH + " Yui-san Yui-san Yui-san Yui-san Yui-san")[0], "ja")


class Api(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._p = mock.patch.object(books, "BOOKS_DIR", Path(self._tmp.name) / "books")
        self._p.start()
        self.c = TestClient(mm.app)
        self.book = books.store_book(books.parse_text(XIANXIA, "Gu"), XIANXIA.encode(), "txt", "gu.txt")[0]["book_id"]

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def test_auto_names_and_owner_override(self):
        r = self.c.get(f"/api/books/{self.book}/pronunciations").json()
        auto = {e["term"]: e["say_as"] for e in r["auto"]}
        self.assertEqual(r["source_language"], "zh")
        self.assertEqual(auto.get("Fang Yue"), "फ़ांग युए")
        self.assertNotIn("Silver", auto)
        en = {e["term"]: e["say_as"] for e in r["auto_en"]}
        self.assertEqual(en.get("Fang Yue"), "Fahng Yoo-eh", "English voice gets an English-letter respelling")
        self.assertNotIn("Silver", en)
        self.assertFalse(any(any("\u0900" <= ch <= "\u097f" for ch in v) for v in en.values()),
                         "no Devanagari ever goes to the English voice")
        a = self.c.post(f"/api/books/{self.book}/pronunciations", json={"term": "Fang Yue", "say_as": "फंग युवे"})
        self.assertEqual(a.status_code, 201)
        eff = {e["term"]: e["say_as"] for e in bn.effective(self.book)}
        self.assertEqual(eff["Fang Yue"], "फंग युवे", "the owner's entry wins")
        self.assertEqual(self.c.delete(f"/api/books/{self.book}/pronunciations/{a.json()['id']}").status_code, 200)
        self.assertEqual(self.c.post(f"/api/books/{self.book}/pronunciations", json={"term": "", "say_as": "x"}).status_code, 422)
        self.assertEqual(self.c.get("/api/books/..%2Fx/pronunciations").status_code in (404, 422), True)

    def test_owner_entries_per_voice(self):
        post = lambda **b: self.c.post(f"/api/books/{self.book}/pronunciations", json=b)  # noqa: E731
        self.assertEqual(post(term="Fang Yue", say_as="फंग युवे").status_code, 201)          # no voice: Devanagari -> hi only
        self.assertEqual(post(term="Fang Yue", say_as="Fong Yoo-ay", voice="en").status_code, 201)
        self.assertEqual(post(term="Xiao Lan", say_as="Xiao Lan").status_code, 201)            # keep as written: both voices
        self.assertEqual(post(term="X", say_as="Y", voice="fr").status_code, 422)
        hi = {e["term"]: e["say_as"] for e in bn.effective(self.book, "hi")}
        en = {e["term"]: e["say_as"] for e in bn.effective(self.book, "en")}
        self.assertEqual((hi["Fang Yue"], en["Fang Yue"]), ("फंग युवे", "Fong Yoo-ay"))
        self.assertEqual((hi["Xiao Lan"], en["Xiao Lan"]), ("Xiao Lan", "Xiao Lan"), "kept original wins over both autos")
        self.assertEqual(len(bn.user_entries(self.book)), 3, "the hi and en entries for one name both stay")

    def test_english_voice_japanese_names_need_evidence(self):
        jb = books.store_book(books.parse_text(LIGHT_NOVEL, "LN"), LIGHT_NOVEL.encode(), "txt", "ln.txt")[0]["book_id"]
        r = self.c.get(f"/api/books/{jb}/pronunciations").json()
        self.assertEqual(r["source_language"], "ja")
        en = {e["term"]: e["say_as"] for e in r["auto_en"]}
        self.assertEqual(en.get("Sasuke"), "Sasukeh", "used with -kun: a name, so the final e is respelt")
        self.assertEqual(en.get("Tomoe"), "Tomo-eh")
        self.assertEqual(en.get("Ryuu"), "Ryoo", "long vowel respelt (no honorific needed)")
        self.assertNotIn("Chinese", en, "an English word is never respelt")

    def test_hindi_translation_prompt_gets_the_same_spellings(self):
        prompts: list[str] = []

        def fake(prompt, api_key, model):
            prompts.append(prompt)
            items = json.loads(prompt[prompt.index("Paragraphs (JSON):") + len("Paragraphs (JSON):"):].strip())
            return {"ok": True, "text": json.dumps({"paragraphs": ["हिंदी " + "वाक्य " * len(x["text"].split()) for x in items]},
                                                   ensure_ascii=False), "usage": {}}
        settings = SimpleNamespace(gemini_api_key="k", gemini_enabled=True, gemini_model="m1")
        with mock.patch.object(bt, "settings_service", SimpleNamespace(get=lambda: settings)), \
                mock.patch.object(bt.ss, "GEMINI_AVAILABLE", True), \
                mock.patch.object(bt.gemini_quota, "status", return_value={"state": "ok"}), \
                mock.patch.object(bt, "_call", side_effect=fake):
            res = bt.translate_section(self.book, 0, "hi")
        self.assertTrue(res["ok"], res)
        self.assertIn("Fang Yue → फ़ांग युए", prompts[0])
        self.assertNotIn("Silver →", prompts[0])



if __name__ == "__main__":
    unittest.main()
