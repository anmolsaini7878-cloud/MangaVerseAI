"""Automatic Japanese name pronunciation for the Hindi voice (Part 8)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend import name_pronunciation as npn
from backend import main as mm

MID = "a" * 32


class Romaji(unittest.TestCase):
    def test_names(self):
        cases = {"Makoto": "माकोतो", "Minami": "मिनामी", "Tomoe": "तोमोए", "Mio": "मिओ", "Shiro": "शिरो",
                 "Kenji": "केंजी", "Hattori": "हात्तोरी", "Shin": "शिन", "Tokyo": "तोक्यो", "Kyouko": "क्योको",
                 "Mitsunori": "मित्सुनोरी", "Fuyu": "फ़ुयु"}
        for w, dev in cases.items():
            self.assertEqual(npn.romaji_to_devanagari(w), dev, w)

    def test_long_vowels_and_the_syllable_n(self):
        """28 Dec: names written with a long vowel or an apostrophe were never found at all."""
        for a, b in {"Tōru": "तोरु", "Gojō": "गोजो", "Yūji": "यूजी", "Kyōko": "क्योको", "Ōkami": "ओकामी", "Ryūnosuke": "र्यूनोसुके",
                     "Jun'ichi": "जुनइची", "Ken’ichi": "केनइची"}.items():
            self.assertEqual(npn.romaji_to_devanagari(a), b)
            self.assertEqual(npn._NAME_TOKEN.findall(f"({a}, {a}-san)"), [a, a])  # noqa: SLF001
        self.assertIsNone(npn.romaji_to_devanagari("it's"))

    def test_not_romaji_stays_unchanged(self):
        for w in ("Root", "Dancer", "Sofia", "Blonde", "Sith", "Tim", "Wounded", "Cobra", "Brenna", "X", "Mc-Kay", "Élan"):
            self.assertIsNone(npn.romaji_to_devanagari(w), w)


class AutoEntries(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data = Path(self._tmp.name)
        self._p = mock.patch.object(npn, "DATA_DIR", self.data)
        self._p.start()
        self.c = TestClient(mm.app)

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def story(self, items):
        d = self.data / "story" / MID
        d.mkdir(parents=True)
        (d / "ai_narration_hi.json").write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")

    def test_only_names_the_narration_marks_and_only_japanese_books(self):
        items = [{"page_number": 1, "dialogue": "Minami Makoto: 港町の少年。\nBoot: 竜。",
                  "characters": ["boy with lamp (Makoto)", "Tomoe"],
                  "script": [{"speaker": None, "text": "Makoto Sushi Tanaka आए।"}, {"speaker": "Shiro", "text": "…"}]}]
        self.story(items)
        terms = {e["term"]: e["say_as"] for e in npn.auto_entries(MID)}
        self.assertEqual(terms, {"Makoto": "माकोतो", "Minami": "मिनामी", "Tomoe": "तोमोए", "Shiro": "शिरो"},
                         "Boot is not romaji; Sushi/Tanaka appear only in prose, so they are not used")
        r = self.c.get(f"/api/pronunciations/auto?manga_id={MID}&lang=hi").json()
        self.assertEqual(len(r["entries"]), 4)
        en = self.c.get(f"/api/pronunciations/auto?manga_id={MID}&lang=en").json()
        # English voice: only names English spelling would misread (silent final e);
        # Makoto/Minami/Shiro read fine as written and are left alone.
        self.assertEqual({e["term"]: e["say_as"] for e in en["entries"]}, {"Tomoe": "Tomo-eh"})
        self.assertEqual(en["voice"], "en")
        self.assertEqual(self.c.get(f"/api/pronunciations/auto?manga_id={MID}&lang=fr").json()["entries"], [])
        self.assertEqual(self.c.get("/api/pronunciations/auto?manga_id=../x&lang=hi").status_code, 422)

    def test_non_japanese_book_gets_nothing(self):
        self.story([{"page_number": 1, "dialogue": "Mike: hello", "characters": ["Mike", "Tomoe"], "script": []}])
        self.assertEqual(npn.auto_entries(MID), [])

    def test_english_edition_names_decide_together(self):
        """28 Dec: an English edition of a Japanese manga (its pages show no
        Japanese at all) kept every name in Latin letters for the Hindi voice."""
        self.story([{"page_number": 1, "dialogue": "", "script": [],
                     "characters": ["Makoto", "Hikari", "Mitsunori", "Tomoe", "Dancer"]}])
        got = {e["term"]: e["say_as"] for e in npn.auto_entries(MID)}
        self.assertEqual(got, {"Makoto": "माकोतो", "Hikari": "हिकारी", "Mitsunori": "मित्सुनोरी", "Tomoe": "तोमोए"})

    def test_western_names_are_not_taken_for_asian_ones(self):
        for names in (["Eren", "Mikasa", "Armin", "Levi"], ["Carlos", "Mateo", "Sofia"], ["Kael", "Lyra", "Lena"]):
            with mock.patch.object(npn, "character_names", return_value=names):
                self.assertEqual(npn.auto_entries(MID), [], names)

    def test_japanese_from_ocr_language(self):
        self.story([{"page_number": 1, "dialogue": "", "characters": ["Makoto"], "script": []}])
        self.assertEqual(npn.auto_entries(MID), [])
        ocr = self.data / "manga" / MID / "ocr"
        ocr.mkdir(parents=True)
        (ocr / "page-0001.json").write_text(json.dumps({"lang": "jpn+jpn_vert", "text": ""}), encoding="utf-8")
        self.assertEqual([e["term"] for e in npn.auto_entries(MID)], ["Makoto"])

    def test_chinese_names_from_chinese_ocr(self):
        self.story([{"page_number": 1, "dialogue": "", "characters": ["Fang Yue", "Master"], "script": []}])
        ocr = self.data / "manga" / MID / "ocr"
        ocr.mkdir(parents=True)
        (ocr / "page-0001.json").write_text(json.dumps({"lang": "chi_sim", "text": ""}), encoding="utf-8")
        terms = {e["term"]: e["say_as"] for e in npn.auto_entries(MID)}
        self.assertEqual(terms, {"Fang": "फ़ांग", "Yue": "युए"}, "'Master' is not pinyin and stays as it is")

    def test_korean_names_from_hangul_page_text(self):
        self.story([{"page_number": 1, "dialogue": "Jinwoo: 일어나.", "characters": ["Jinwoo", "Hunter"], "script": []}])
        terms = {e["term"]: e["say_as"] for e in npn.auto_entries(MID)}
        self.assertEqual(terms, {"Jinwoo": "जिनवू"})
        self.assertEqual(self.c.get(f"/api/pronunciations/auto?manga_id={MID}&lang=hi").json()["source_language"], "ko")


if __name__ == "__main__":
    unittest.main()
