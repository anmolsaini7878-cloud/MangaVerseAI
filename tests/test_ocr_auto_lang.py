"""Manga Reader "Auto-detect" OCR language (audit 2026-12-14, R5).

The page's script from Tesseract OSD is used only when OSD is sure
(confidence >= 1) and the script is one this app reads; otherwise the old
default (English + Hindi) with a note. Measured basis: see
OcrService.SCRIPT_LANGS. No network; isolated data dir.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest
from pathlib import Path
from unittest import mock

import pytesseract
from PIL import Image

from backend import ocr
from backend import ocr_service as osm
from backend.ocr_service import ocr_service

HAVE = ocr.tesseract_available() and "osd" in ocr.available_languages()
IMG = Image.new("RGB", (400, 600), "white")


def osd(script, conf):
    return mock.patch.object(pytesseract, "image_to_osd",
                             lambda *a, **k: {"script": script, "script_conf": conf, "rotate": 0, "orientation_conf": 5})


@unittest.skipUnless(HAVE, "Tesseract OSD not installed")
class Rules(unittest.TestCase):
    def test_sure_scripts_map_to_their_language(self):
        for script, conf, want in (("Japanese", 3.2, "jpn"), ("Hangul", 2.0, "kor"), ("Han", 1.5, "chi_sim"),
                                   ("Latin", 4.7, "eng+hin")):
            with self.subTest(script), osd(script, conf):
                lang, note = ocr_service.auto_lang(IMG)
            self.assertEqual(lang, want)
            self.assertIn("Auto-detected" if script != "Latin" else "Script detected: Latin", note)

    def test_latin_script_is_never_labelled_english(self):
        """Wording fix (2026-12-14): Latin is a script, not a language; OSD gave
        "Latin" 2.2 and 3.0 on Traditional Chinese pages. The OCR language
        (the safe English + Hindi fallback) is unchanged, only the note."""
        for conf in (1.0, 2.22, 2.96, 4.7, 6.67):
            with self.subTest(conf=conf), osd("Latin", conf):
                lang, note = ocr_service.auto_lang(IMG)
            self.assertEqual(lang, "eng+hin")
            self.assertIn("Script detected: Latin", note)
            self.assertIn("language not confirmed", note)
            self.assertNotIn("English", note)
            self.assertNotIn("Auto-detected", note)

    def test_unsure_latin_keeps_the_not_sure_note(self):
        with osd("Latin", 0.99):
            lang, note = ocr_service.auto_lang(IMG)
        self.assertEqual(lang, "eng+hin")
        self.assertIn("not sure", note)

    def test_other_scripts_keep_their_auto_detected_wording(self):
        for script, conf, name in (("Japanese", 3.2, "Japanese"), ("Hangul", 2.0, "Korean"),
                                   ("Han", 1.5, "Chinese"), ("Devanagari", 2.0, "Hindi")):
            with self.subTest(script), osd(script, conf):
                note = ocr_service.auto_lang(IMG)[1]
            self.assertTrue(note.startswith(f"Auto-detected script: {name} "), note)

    def test_unsure_or_unknown_scripts_keep_the_old_default(self):
        for script, conf in (("Japanese", 0.04), ("Katakana", 0.0), ("Arabic", 1.33), ("Cyrillic", 5.0)):
            with self.subTest(script), osd(script, conf):
                lang, note = ocr_service.auto_lang(IMG)
            self.assertEqual(lang, "eng+hin")
            self.assertIn("not sure", note)

    def test_osd_error_keeps_the_old_default(self):
        def boom(*a, **k):
            raise pytesseract.TesseractError(1, "Too few characters")
        with mock.patch.object(pytesseract, "image_to_osd", boom):
            self.assertEqual(ocr_service.auto_lang(IMG)[0], "eng+hin")

    def test_osd_timeout_is_not_turned_into_a_guess(self):
        with mock.patch.object(osm, "tesseract_call", side_effect=ocr.OcrTimeout("stopped")):
            with self.assertRaises(ocr.OcrTimeout):
                ocr_service.auto_lang(IMG)


M = Path(_testenv.OWNER_ROOT) / "data/manga"
JP = M / "a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1" / "pages" / "page-0007.jpg"
EN = M / "b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2" / "pages" / "page-0007.jpg"
SIDE = M / "c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3" / "pages" / "page-0006.jpg"


@unittest.skipUnless(HAVE and JP.is_file() and EN.is_file() and SIDE.is_file(), "owner's real pages not on this machine")
class OwnersRealPages(unittest.TestCase):
    """Read-only: real pages are only opened."""

    def lang(self, p):
        with Image.open(p) as im:
            return ocr_service.auto_lang(im.convert("RGB"))[0]

    def test_japanese_raw_is_read_as_japanese(self):
        self.assertEqual(self.lang(JP), "jpn")

    def test_english_prose_keeps_english(self):
        self.assertEqual(self.lang(EN), "eng+hin")

    def test_sideways_page_falls_back_safely(self):
        self.assertEqual(self.lang(SIDE), "eng+hin")


if __name__ == "__main__":
    unittest.main()
