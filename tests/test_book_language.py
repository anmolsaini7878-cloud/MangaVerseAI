"""Per-book source language (universal engine step 1, 2026-12-14).

The owner's choice for a book, or the book's own Japanese/Korean/Chinese
language evidence, decides Auto OCR and the book Re-run OCR; Latin text is
never taken as English; with no evidence everything behaves as before.
Isolated data dir; Tesseract is mocked where only the chosen language matters.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image

from backend import book_language, main as mm, user_data
from backend.ocr_service import OcrPageResult, ocr_service

ORIGIN = {"Origin": "http://127.0.0.1:5173"}


def png() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (300, 400), "white").save(b, "PNG")
    return b.getvalue()


class Resolve(unittest.TestCase):
    def setUp(self):
        self.mid = "a" * 32
        user_data.delete_book(self.mid)

    def test_no_evidence_means_no_book_language(self):
        self.assertIsNone(book_language.resolve(self.mid, None))
        self.assertIsNone(book_language.resolve(self.mid, {}))

    def test_latin_or_devanagari_evidence_is_not_a_language(self):
        # classification "en" can come from Latin letters alone: not English.
        for lang in ("en", "hi", "fr", "es"):
            with self.subTest(lang):
                self.assertIsNone(book_language.resolve(self.mid, {"language": lang}))

    def test_book_evidence_for_cjk(self):
        for cl, code, ocr in (({"language": "ja"}, "ja", "jpn"), ({"language": "ko"}, "ko", "kor"),
                              ({"language": "zh", "chinese_script": {"variant": "traditional"}}, "zh-Hant", "chi_tra"),
                              ({"language": "zh", "chinese_script": {"variant": "simplified"}}, "zh-Hans", "chi_sim")):
            with self.subTest(code):
                r = book_language.resolve(self.mid, cl)
                self.assertEqual((r["code"], r["ocr_lang"], r["source"], r["exact"]), (code, ocr, "book", False))

    def test_chinese_without_variant_says_so(self):
        r = book_language.resolve(self.mid, {"language": "zh"})
        # Round 34: neither script is assumed; both models read together.
        self.assertEqual(r["ocr_lang"], "chi_sim+chi_tra")
        self.assertIn("not confirmed", r["note"])

    def test_owner_choice_wins_and_is_exact(self):
        book_language.set_choice(self.mid, "zh-Hant")
        r = book_language.resolve(self.mid, {"language": "ja"})
        self.assertEqual((r["code"], r["ocr_lang"], r["source"], r["exact"]), ("zh-Hant", "chi_tra", "you", True))
        self.assertIn("set by you", r["note"])
        book_language.set_choice(self.mid, None)
        self.assertIsNone(book_language.get_choice(self.mid))

    def test_unknown_code_is_refused(self):
        with self.assertRaises(user_data.UserDataError):
            book_language.set_choice(self.mid, "xx")

    def test_reading_never_creates_personal_data(self):
        p = user_data._book_path(self.mid)  # noqa: SLF001
        book_language.resolve(self.mid, {"language": "ja"})
        self.assertFalse(p.exists())


class Api(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(mm.app)
        r = cls.c.post("/api/library/import", files=[("files", ("lang_test.png", png(), "image/png"))], headers=ORIGIN)
        r.raise_for_status()
        cls.mid = r.json()["manga_id"]

    def setUp(self):
        user_data.delete_book(self.mid)

    def ocr_auto(self):
        seen = {}

        def fake(manga_id, page, img, lang=None, **k):
            seen["lang"] = lang
            return OcrPageResult(page_number=page, text="", source="ocr", lang=lang)
        with mock.patch.object(ocr_service, "tesseract_available", return_value=True), \
             mock.patch.object(ocr_service, "ocr_page", side_effect=fake), \
             mock.patch.object(ocr_service, "auto_lang", return_value=("eng+hin", "OSD note")) as osd:
            r = self.c.post(f"/api/library/{self.mid}/pages/1/ocr?lang=auto&force=true", headers=ORIGIN)
        r.raise_for_status()
        return seen["lang"], r.json()["notes"], osd.called

    def test_get_and_put(self):
        d = self.c.get(f"/api/library/{self.mid}/language").json()
        self.assertIsNone(d["choice"])
        self.assertIsNone(d["resolved"])
        self.assertEqual([o["code"] for o in d["options"]], ["ja", "zh-Hans", "zh-Hant", "ko", "en", "es", "hi"])
        d = self.c.put(f"/api/library/{self.mid}/language", json={"language": "ko"}, headers=ORIGIN).json()
        self.assertEqual((d["choice"], d["resolved"]["ocr_lang"]), ("ko", "kor"))
        d = self.c.put(f"/api/library/{self.mid}/language", json={"language": None}, headers=ORIGIN).json()
        self.assertIsNone(d["choice"])

    def test_bad_code_is_400_and_unknown_book_404(self):
        self.assertEqual(self.c.put(f"/api/library/{self.mid}/language", json={"language": "xx"},
                                    headers=ORIGIN).status_code, 400)
        self.assertEqual(self.c.get("/api/library/" + "0" * 32 + "/language").status_code, 404)

    def test_auto_without_book_language_keeps_the_page_script_check(self):
        lang, notes, osd_called = self.ocr_auto()
        self.assertTrue(osd_called)
        self.assertEqual(lang, "eng+hin")
        self.assertIn("OSD note", notes)

    def test_auto_uses_the_owners_book_language(self):
        for code, ocr in (("ko", "kor"), ("zh-Hant", "chi_tra"), ("ja", "jpn"), ("en", "eng")):
            with self.subTest(code):
                book_language.set_choice(self.mid, code)
                lang, notes, osd_called = self.ocr_auto()
                self.assertFalse(osd_called)
                self.assertEqual(lang, ocr)
                self.assertTrue(any("set by you" in n for n in notes))

    def test_explicit_page_choice_still_wins(self):
        book_language.set_choice(self.mid, "ko")
        seen = {}

        def fake(manga_id, page, img, lang=None, **k):
            seen["lang"] = lang
            return OcrPageResult(page_number=page, text="", source="ocr", lang=lang)
        with mock.patch.object(ocr_service, "tesseract_available", return_value=True), \
             mock.patch.object(ocr_service, "ocr_page", side_effect=fake):
            self.c.post(f"/api/library/{self.mid}/pages/1/ocr?lang=jpn&exact=true&force=true",
                        headers=ORIGIN).raise_for_status()
        self.assertEqual(seen["lang"], "jpn")

    def rerun_lang(self):
        from backend import ocr_rerun
        with mock.patch.object(ocr_service, "tesseract_available", return_value=True), \
             mock.patch.object(ocr_rerun, "start", return_value={"state": "running"}) as st:
            self.c.post(f"/api/library/{self.mid}/ocr/rerun", headers=ORIGIN).raise_for_status()
        return st.call_args.kwargs["lang"]

    def test_rerun_uses_the_book_language_else_settings(self):
        from backend.settings import settings_service
        self.assertEqual(self.rerun_lang(), settings_service.get().ocr_language or "eng+hin")
        book_language.set_choice(self.mid, "zh-Hant")
        self.assertEqual(self.rerun_lang(), "chi_tra")


if __name__ == "__main__":
    unittest.main()
