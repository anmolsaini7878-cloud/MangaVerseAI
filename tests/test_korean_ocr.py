"""Korean OCR (kor.traineddata, owner-approved download 2026-12-12): a real
Tesseract run on a rendered Korean manga-style line. Skipped honestly when
Tesseract, the Korean data or a Korean font is not on this machine."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from backend import ocr
from backend.config import SUPPORTED_OCR_LANGS
from backend.translation import _normalize_lang

FONT = Path(r"C:\Windows\Fonts\malgun.ttf")


class KoreanOcr(unittest.TestCase):
    def test_language_registered(self):
        self.assertIn("kor", SUPPORTED_OCR_LANGS)
        self.assertEqual(_normalize_lang("ko"), "ko")
        self.assertEqual(_normalize_lang("kor"), "ko")

    @unittest.skipUnless(FONT.is_file(), "no Korean font")
    def test_reads_korean_text(self):
        if not ocr.find_tesseract() or "kor" not in ocr.available_languages():
            self.skipTest("Tesseract or kor.traineddata not installed")
        img = Image.new("RGB", (1100, 260), "white")
        d = ImageDraw.Draw(img)
        f = ImageFont.truetype(str(FONT), 64)
        d.text((40, 40), "안녕하세요 여러분", fill="black", font=f)
        d.text((40, 140), "오늘은 비가 온다", fill="black", font=f)
        text, lang, _notes = ocr.ocr_image(img, "kor")
        self.assertEqual(lang, "kor")
        flat = "".join(text.split())
        for word in ("안녕하세요", "여러분", "오늘은", "비가", "온다"):
            self.assertIn(word, flat, text)


if __name__ == "__main__":
    unittest.main()


class SingleBubbleOnDarkArt(unittest.TestCase):
    """20 Dec regression (a real Korean webtoon): a tall
    picture of dark art with ONE speech bubble was saved as "no text" because
    the bubble pass needed two bubbles. Rendered stand-in of that shape (no
    copyrighted page is stored)."""

    def page(self, bubbles):
        import random

        rnd = random.Random(7)
        # Like the real picture: a white strip with the bubble, then a dark
        # textured art panel below it.
        img = Image.new("RGB", (860, 2000), "white")
        d = ImageDraw.Draw(img)
        d.rectangle((0, 1200, 860, 2000), fill=(40, 44, 52))
        for _ in range(900):  # textured dark art
            x, y = rnd.randrange(860), rnd.randrange(1200, 2000)
            g = rnd.randrange(20, 120)
            d.line((x, y, x + rnd.randrange(-60, 60), y + rnd.randrange(-60, 60)), fill=(g, g, g + 10), width=3)
        f = ImageFont.truetype(str(FONT), 40)
        for (x, y, lines) in bubbles:
            d.ellipse((x, y, x + 330, y + 260), fill="white", outline="black", width=4)
            for i, line in enumerate(lines):
                d.text((x + 70, y + 80 + i * 56), line, fill="black", font=f)
        return img

    @unittest.skipUnless(FONT.is_file(), "no Korean font")
    def test_one_bubble_is_read(self):
        if not ocr.find_tesseract() or "kor" not in ocr.available_languages():
            self.skipTest("Tesseract or kor.traineddata not installed")
        import tempfile

        from backend.ocr_service import ocr_service

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "page.png"
            self.page([(250, 200, ["존경합니다!"])]).save(p)
            self.assertIn("존경합니다", "".join(ocr_service.ocr_image_file(p, lang="kor", strict=True).text.split()))
            with unittest.mock.patch.dict("os.environ", {"MANGAVERSE_LINE_OCR": "0"}):  # Tesseract alone, too
                r = ocr_service.ocr_image_file(p, lang="kor", strict=True)
        self.assertIn("존경합니다", "".join((r.text or "").split()), r.text)
        # Recovered by the block-mode fallback or the bubble pass (both 20 Dec).
        self.assertTrue(any("speech bubble" in n or "block mode" in n for n in r.notes), r.notes)

    @unittest.skipUnless(FONT.is_file(), "no Korean font")
    def test_art_only_page_stays_empty(self):
        if not ocr.find_tesseract() or "kor" not in ocr.available_languages():
            self.skipTest("Tesseract or kor.traineddata not installed")
        import tempfile

        from backend.ocr_service import ocr_service

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "art.png"
            self.page([]).save(p)
            r = ocr_service.ocr_image_file(p, lang="kor", strict=True)
        self.assertEqual("".join(c for c in (r.text or "") if "\uac00" <= c <= "\ud7a3"), "", r.text)


class MagicReasons(unittest.TestCase):
    """20 Dec (real report: AI off, Hindi narration):
    each picture says WHY it was not read aloud, and readable Korean text is
    never called unreadable."""

    def run_it(self, ocr_result, ocr_lang="kor", lang="hi"):
        from unittest import mock

        from backend import magic_paste as mp

        s = {"blocks": [{"id": "b1", "kind": "image"}], "reconstruction": {}}
        with mock.patch.object(mp, "load", return_value=s), \
             mock.patch.object(mp, "_block", return_value=s["blocks"][0]), \
             mock.patch.object(mp, "image_ocr", return_value=ocr_result):
            return mp._narrate_image("sid", "b1", lang, ai=False, ocr_lang=ocr_lang)  # noqa: SLF001

    def test_read_korean_needs_translation_not_unreadable(self):
        r = self.run_it({"text": "그런 일이 있었군.", "lang": "kor"})
        self.assertEqual((r["error_code"], r["reason"]), ("needs_ai", "translation_required"))
        self.assertIn("Korean text was read", r["error"])
        self.assertIn("Hindi", r["error"])
        self.assertNotIn("no text", r["error"].lower())

    def test_no_text_names_the_recognition_language(self):
        r = self.run_it({"text": "", "lang": "kor"})
        self.assertEqual(r["reason"], "no_text")
        self.assertIn("Korean text recognition", r["error"])

    def test_missing_model_is_not_no_text(self):
        r = self.run_it({"text": "", "lang": "eng"})  # Tesseract fell back to English
        self.assertEqual((r["error_code"], r["reason"]), ("ocr_model_missing", "ocr_model_missing"))
        self.assertIn("kor.traineddata", r["error"])


class BlueSystemWindow(unittest.TestCase):
    """20 Dec (a real webtoon: white words in a blue system
    window was saved as "no text"): light text on blue is read through the red
    channel. Rendered stand-in."""

    @unittest.skipUnless(FONT.is_file(), "no Korean font")
    def test_blue_window_is_read(self):
        if not ocr.find_tesseract() or "kor" not in ocr.available_languages():
            self.skipTest("Tesseract or kor.traineddata not installed")
        import tempfile

        from backend.ocr_service import ocr_service

        img = Image.new("RGB", (860, 2000), (20, 22, 30))
        d = ImageDraw.Draw(img)
        d.rectangle((80, 700, 780, 1100), fill=(40, 150, 235), outline=(170, 230, 255), width=6)
        f = ImageFont.truetype(str(FONT), 44)
        d.text((130, 780), "새로운 시나리오 시작", fill=(235, 245, 255), font=f)
        d.text((130, 880), "폭풍 속에서 살아남으시오", fill=(235, 245, 255), font=f)
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "window.png"
            img.save(p)
            r = ocr_service.ocr_image_file(p, lang="kor", strict=True)
        flat = "".join((r.text or "").split())
        self.assertIn("시나리오", flat, r.text)
        self.assertIn("살아남", flat, r.text)
