"""R3 — Chinese OCR: Simplified and Traditional, horizontal and vertical.

Real Tesseract (tessdata_best chi_sim, chi_tra, chi_sim_vert, chi_tra_vert)
on pages rendered with Windows' own Chinese fonts (Microsoft YaHei for
Simplified, Microsoft JhengHei for Traditional). Script choice (Simplified vs
Traditional) is tested from evidence only — OCR cannot tell them apart."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import difflib
import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from backend import zh_variant as zv
from backend import content_classifier as cc
from backend.ocr import available_languages, japanese_ocr_settings, tesseract_available

from fixtures_reading import FONTS, LINES, cbz, comic_page, comicinfo  # noqa: E402

SIM = ["我们今天去山上看月亮", "他说这个时候不要回来", "师父的剑已经断了"]
TRA = ["我們今天去山上看月亮", "他說這個時候不要回來", "師父的劍已經斷了"]
HAVE = tesseract_available() and {"chi_sim", "chi_tra", "chi_sim_vert", "chi_tra_vert"} <= set(available_languages())
FONTS_OK = Path(FONTS["zh"]).exists() and Path(FONTS["zh_tra"]).exists()


def text_page(lines: list[str], font: str, vertical: bool) -> Image.Image:
    f = ImageFont.truetype(font, 44)
    im = Image.new("RGB", (900, 1000), "white")
    d = ImageDraw.Draw(im)
    for i, ln in enumerate(lines):
        if vertical:  # columns right to left, characters top to bottom
            for j, ch in enumerate(ln):
                d.text((780 - i * 110, 60 + j * 58), ch, font=f, fill="black")
        else:
            d.text((60, 80 + i * 110), ln, font=f, fill="black")
    return im


def recall(got: str, want: str) -> float:
    g = "".join(got.split())
    return sum(1 for ch in want if ch in g) / len(want)


def in_order(got: str, want: str) -> float:
    return difflib.SequenceMatcher(None, "".join(got.split()), want).ratio()


class Script(unittest.TestCase):
    def test_language_tags(self):
        for tag in ("zh-Hant", "zh-TW", "zh_HK", "zh-Hant-TW", "zh-MO"):
            self.assertEqual(zv.from_tag(tag), "traditional", tag)
        for tag in ("zh-Hans", "zh-CN", "zh-SG"):
            self.assertEqual(zv.from_tag(tag), "simplified", tag)
        for tag in ("zh", "ja", "", None, "en-US"):
            self.assertIsNone(zv.from_tag(tag), tag)

    def test_text_needs_real_evidence(self):
        self.assertEqual(zv.from_text("".join(SIM))["variant"], "simplified")
        self.assertEqual(zv.from_text("".join(TRA))["variant"], "traditional")
        self.assertIsNone(zv.from_text("你好")["variant"], "shared characters only: unknown")
        self.assertIsNone(zv.from_text("这這说說")["variant"], "mixed evenly: no verdict")
        self.assertIsNone(zv.from_text("Hello world")["variant"])

    def test_detect_prefers_tag_and_says_why(self):
        d = zv.detect("zh-Hant", "".join(SIM))
        self.assertEqual((d["variant"], d["source"]), ("traditional", "language tag"))
        d = zv.detect("zh", "".join(TRA))
        self.assertEqual((d["variant"], d["source"]), ("traditional", "text"))
        self.assertIn("Traditional-only", d["detail"])
        self.assertIsNone(zv.detect("zh", "你好"))

    def test_adjust_only_swaps_the_other_script(self):
        trad = {"variant": "traditional", "detail": "language tag 'zh-TW'"}
        self.assertEqual(zv.adjust_ocr_lang("chi_sim", trad)[0], "chi_tra")
        self.assertEqual(zv.adjust_ocr_lang("eng+chi_sim_vert+chi_sim", trad)[0], "eng+chi_tra_vert+chi_tra")
        for lang in ("chi_tra", "jpn", "eng+hin", "chi_sim+chi_tra"):
            self.assertEqual(zv.adjust_ocr_lang(lang, trad), (lang, None), lang)
        self.assertEqual(zv.adjust_ocr_lang("chi_sim", None), ("chi_sim", None))
        new, note = zv.adjust_ocr_lang("chi_tra", {"variant": "simplified", "detail": "x"})
        self.assertEqual(new, "chi_sim")
        self.assertIn("Simplified", note)
        self.assertIn("override", note)


class Settings(unittest.TestCase):
    ALL = ("eng", "jpn", "jpn_vert", "chi_sim", "chi_tra", "chi_sim_vert", "chi_tra_vert")

    def test_chinese_loads_vertical_model_in_sparse_mode(self):
        self.assertEqual(japanese_ocr_settings("chi_sim", self.ALL), ("chi_sim+chi_sim_vert", "--psm 12"))
        self.assertEqual(japanese_ocr_settings("chi_tra", self.ALL), ("chi_tra+chi_tra_vert", "--psm 12"))
        self.assertEqual(japanese_ocr_settings("chi_sim_vert", self.ALL), ("chi_sim_vert+chi_sim", "--psm 12"))

    def test_japanese_and_others_unchanged(self):
        self.assertEqual(japanese_ocr_settings("jpn", self.ALL), ("jpn+jpn_vert", "--psm 12"))
        self.assertEqual(japanese_ocr_settings("eng", self.ALL), ("eng", ""))

    def test_missing_vertical_model_not_requested(self):
        self.assertEqual(japanese_ocr_settings("chi_sim", ("eng", "chi_sim")), ("chi_sim", "--psm 12"))


class Classifier(unittest.TestCase):
    @unittest.skipUnless(FONTS_OK, "Chinese fonts not installed")
    def test_comicinfo_tag_recorded_as_script_evidence(self):
        pages = [comic_page("zh_tra", vertical_text=True, colour=False, seed=s) for s in range(3)]
        c = cc.classify(cc.facts_from_archive(cbz(pages, comicinfo("zh-Hant", "YesAndRightToLeft"))))
        self.assertEqual(c["language"], "zh")
        self.assertEqual(c["chinese_script"]["variant"], "traditional")
        self.assertEqual(c["chinese_script"]["source"], "language tag")

    @unittest.skipUnless(FONTS_OK, "Chinese fonts not installed")
    def test_no_evidence_no_guess(self):
        pages = [comic_page("zh", vertical_text=False, colour=True, seed=s) for s in range(3)]
        c = cc.classify(cc.facts_from_archive(cbz(pages, comicinfo("zh"))))
        self.assertIsNone(c["chinese_script"], "a bare 'zh' tag and pictures only: unknown, not guessed")


@unittest.skipUnless(HAVE and FONTS_OK, "Tesseract Chinese data or fonts missing")
class RealOcr(unittest.TestCase):
    """Measured thresholds (2026-12-13): horizontal 100%, vertical >= 86%."""

    @classmethod
    def setUpClass(cls):
        from backend.ocr_service import OcrService, page_layout

        cls.svc, cls.layout = OcrService(), staticmethod(page_layout)
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def read(self, lines, font, vertical, lang):
        p = Path(self.tmp.name) / f"{lang}-{int(vertical)}.png"
        text_page(lines, font, vertical).save(p)
        r = self.svc.ocr_image_file(p, lang=lang)
        lay = self.layout(p, r.words, r.lang, "rtl" if vertical else "ltr")
        return r, lay

    def test_horizontal_simplified_and_traditional(self):
        for lines, font, lang in ((SIM, FONTS["zh"], "chi_sim"), (TRA, FONTS["zh_tra"], "chi_tra")):
            r, _ = self.read(lines, font, False, lang)
            self.assertGreaterEqual(recall(r.text, "".join(lines)), 0.97, (lang, r.text))
            self.assertGreaterEqual(in_order(r.text, "".join(lines)), 0.97, (lang, r.text))

    def test_vertical_columns_read_right_to_left(self):
        for lines, font, lang in ((SIM, FONTS["zh"], "chi_sim"), (TRA, FONTS["zh_tra"], "chi_tra")):
            r, lay = self.read(lines, font, True, lang)
            want = "".join(lines)
            self.assertGreaterEqual(recall(r.text, want), 0.82, (lang, r.text))
            # Column order: the right-most column (line 1) is read first.
            self.assertIsNotNone(lay)
            ordered = "".join(b["text"] for b in lay["blocks"])
            first = "".join(ordered.split())[:4]
            self.assertTrue(first and difflib.SequenceMatcher(None, first, lines[0][:4]).ratio() >= 0.5,
                            (lang, ordered))
            self.assertGreaterEqual(in_order(ordered, want), 0.8, (lang, ordered))

    def test_manhua_comic_page(self):
        for key, lang, vertical in (("zh", "chi_sim", False), ("zh_tra", "chi_tra", True)):
            p = Path(self.tmp.name) / f"comic-{key}.png"
            comic_page(key, vertical_text=vertical, colour=key == "zh", seed=3).save(p)
            r = self.svc.ocr_image_file(p, lang=lang)
            got = "".join(r.text.split())
            # the fixture puts lines 0..3 then line 0 again in its five panels
            found = sum(1 for ln in LINES[key] if difflib.SequenceMatcher(None, ln, got).find_longest_match(
                0, len(ln), 0, len(got)).size >= max(2, len(ln) - 1))
            self.assertGreaterEqual(found, 3, (key, r.text))


@unittest.skipUnless(HAVE and FONTS_OK, "Tesseract Chinese data or fonts missing")
class Api(unittest.TestCase):
    """Through the real import + OCR routes (isolated data dir)."""

    def test_tagged_traditional_book_is_read_as_traditional_unless_user_insists(self):
        from fastapi.testclient import TestClient
        from backend import main as mm

        c = TestClient(mm.app)
        pages = [comic_page("zh_tra", vertical_text=True, colour=False, seed=s) for s in range(3)]
        r = c.post("/api/import", files=[("files", ("manhua.cbz", cbz(pages, comicinfo("zh-TW", "YesAndRightToLeft")),
                                                    "application/octet-stream"))])
        self.assertEqual(r.status_code, 201, r.text)
        mid = r.json()["id"]
        self.addCleanup(lambda: c.delete(f"/api/library/{mid}"))
        self.assertEqual(r.json()["classification"]["chinese_script"]["variant"], "traditional")

        o = c.post(f"/api/library/{mid}/pages/1/ocr?lang=chi_sim&force=true").json()
        self.assertEqual(o["lang"], "chi_tra")
        self.assertTrue(any("Read as Traditional Chinese" in n and "zh-TW" in n for n in o["notes"]), o["notes"])
        got = "".join(o["text"].split())
        self.assertIn("快從這裡逃走", got)

        o = c.post(f"/api/library/{mid}/pages/1/ocr?lang=chi_sim&force=true&exact=true").json()
        self.assertEqual(o["lang"], "chi_sim", "the user's explicit choice is kept")
        self.assertFalse(any("Read as" in n for n in o["notes"]))
