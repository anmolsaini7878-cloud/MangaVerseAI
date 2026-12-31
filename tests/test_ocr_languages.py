"""Real OCR per installed language (Tesseract, no mocks).

Each sample is rendered with a real Windows font, OCR'd with the matching
Tesseract language, and compared character-by-character with the source text
(whitespace ignored). Japanese vertical text is drawn top-to-bottom in
right-to-left columns and read with ``jpn_vert``. A language whose data is not
installed is SKIPPED, never passed.

These are clean rendered samples, not scanned manga pages: they prove the
language data is installed, loadable and correct, not how well it reads every
real book.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import difflib
import re
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from backend.ocr import available_languages, tesseract_available  # noqa: E402
from backend.ocr_service import ocr_service  # noqa: E402

FONTS = "C:/Windows/Fonts/"
MIN_ACCURACY = 0.85

SAMPLES = {
    "eng": ("arial.ttf", ["The old gate opens at night.", "Kael waits with a lantern."]),
    "hin": ("Nirmala.ttc", ["मेरा नाम राम है।", "यह घर बहुत बड़ा है।"]),
    "spa": ("arial.ttf", ["El niño espera en la estación.", "¿Dónde está la señal del tren?"]),
    "jpn": ("msgothic.ttc", ["私は学校へ行きます。", "今日はとても良い天気です。"]),
    "chi_sim": ("msyh.ttc", ["我们明天去北京学习。", "这本书非常有意思。"]),
    "chi_tra": ("msjh.ttc", ["我們明天去台灣學習。", "這本書非常有意思。"]),
    "kor": ("malgun.ttf", ["우리는 내일 서울에 갑니다.", "이 책은 정말 재미있다."]),
}
# 20 Dec: vertical Chinese (manhua columns) and mixed Chinese + English.
VERTICAL_CHI = {"chi_sim_vert": ("msyh.ttc", ["我们明天去北京", "这本书很有意思"]),
                "chi_tra_vert": ("msjh.ttc", ["我們明天去台灣", "這本書很有意思"])}
VERTICAL_JPN = ["私は学校へ行きます", "今日は良い天気です"]  # columns, read right to left

RESULTS: dict[str, float] = {}


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _accuracy(expected: str, got: str) -> float:
    return difflib.SequenceMatcher(None, _norm(expected), _norm(got)).ratio()


def _font(name: str, size: int):
    return ImageFont.truetype(FONTS + name, size)


def _horizontal(font: str, lines: list[str]) -> Image.Image:
    img = Image.new("RGB", (1600, 140 + 120 * len(lines)), "white")
    d = ImageDraw.Draw(img)
    f = _font(font, 64)
    for i, line in enumerate(lines):
        d.text((60, 60 + 120 * i), line, fill="black", font=f)
    return img


def _vertical(columns: list[str], font: str = "msgothic.ttc") -> Image.Image:
    size, gap = 64, 40
    height = 120 + max(len(c) for c in columns) * (size + 8)
    width = 120 + len(columns) * (size + gap)
    img = Image.new("RGB", (width, height), "white")
    d = ImageDraw.Draw(img)
    f = _font(font, size)
    for ci, col in enumerate(columns):  # first column on the RIGHT
        x = width - 60 - (ci + 1) * (size + gap) + gap
        for ri, ch in enumerate(col):
            d.text((x, 60 + ri * (size + 8)), ch, fill="black", font=f)
    return img


def _ocr(img: Image.Image, lang: str) -> str:
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "sample.png"
        img.save(p)
        r = ocr_service.ocr_image_file(p, lang=lang)
    if r.lang != lang:
        raise AssertionError(f"Tesseract used {r.lang!r} instead of {lang!r}: {r.notes}")
    return r.text


@unittest.skipUnless(tesseract_available(), "Tesseract not installed")
class TestOcrLanguages(unittest.TestCase):
    def _check(self, lang: str):
        if lang not in available_languages():
            self.skipTest(f"{lang} not installed")
        font, lines = SAMPLES[lang]
        if not Path(FONTS + font).exists():
            self.skipTest(f"font {font} missing")
        text = _ocr(_horizontal(font, lines), lang)
        acc = _accuracy("".join(lines), text)
        RESULTS[lang] = acc
        self.assertGreaterEqual(acc, MIN_ACCURACY, f"{lang}: {acc:.2f} accuracy; OCR said {text!r}")

    def test_english(self):
        self._check("eng")

    def test_hindi(self):
        self._check("hin")

    def test_spanish(self):
        self._check("spa")

    def test_japanese(self):
        self._check("jpn")

    def test_chinese_simplified(self):
        self._check("chi_sim")

    def test_chinese_traditional(self):
        self._check("chi_tra")

    def test_korean(self):
        self._check("kor")

    def _check_vertical(self, lang: str):
        if lang not in available_languages():
            self.skipTest(f"{lang} not installed")
        font, cols = VERTICAL_CHI[lang]
        if not Path(FONTS + font).exists():
            self.skipTest(f"font {font} missing")
        text = _ocr(_vertical(cols, font), lang)
        acc = _accuracy("".join(cols), text)
        RESULTS[lang] = acc
        self.assertGreaterEqual(acc, MIN_ACCURACY, f"{lang}: {acc:.2f}; OCR said {text!r}")
        self.assertLess(_norm(text).find(cols[0][:2]), _norm(text).find(cols[1][:2]), "right column first")

    def test_chinese_simplified_vertical(self):
        self._check_vertical("chi_sim_vert")

    def test_chinese_traditional_vertical(self):
        self._check_vertical("chi_tra_vert")

    def test_mixed_chinese_and_english(self):
        if not {"chi_sim", "eng"} <= set(available_languages()):
            self.skipTest("chi_sim or eng not installed")
        img = Image.new("RGB", (1600, 260), "white")
        d = ImageDraw.Draw(img)
        d.text((60, 60), "我们明天去 Tokyo 学习。", fill="black", font=_font("msyh.ttc", 64))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mixed.png"
            img.save(p)
            r = ocr_service.ocr_image_file(p, lang="chi_sim+eng")
        acc = _accuracy("我们明天去Tokyo学习。", r.text)
        RESULTS["chi_sim+eng"] = acc
        self.assertGreaterEqual(acc, MIN_ACCURACY, f"mixed: {acc:.2f}; OCR said {r.text!r}")

    def test_japanese_vertical(self):
        if "jpn_vert" not in available_languages():
            self.skipTest("jpn_vert not installed")
        text = _ocr(_vertical(VERTICAL_JPN), "jpn_vert")
        acc = _accuracy("".join(VERTICAL_JPN), text)
        RESULTS["jpn_vert"] = acc
        self.assertGreaterEqual(acc, MIN_ACCURACY, f"jpn_vert: {acc:.2f}; OCR said {text!r}")
        # Reading order: the right-hand column comes first.
        self.assertLess(_norm(text).find("学校"), _norm(text).find("天気"))

    @classmethod
    def tearDownClass(cls):
        if RESULTS:
            print("\nOCR accuracy: " + ", ".join(f"{k} {v:.0%}" for k, v in sorted(RESULTS.items())))


if __name__ == "__main__":
    unittest.main()
