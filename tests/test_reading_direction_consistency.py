"""Vertical CJK direction and Manga Reader / Magic consistency (audit 2026-12-14, R3/R4).

- The vertical-writing vote counts text-like boxes only: art fragments read
  as many low-confidence horizontal boxes used to outvote the dialogue, so
  vertical Traditional Chinese was read left to right.
- Magic lets Japanese imply right-to-left like the Manga Reader unless the
  chapter's own evidence (or the user) decided the direction, or it is a
  vertical strip.
No network; isolated data dir.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend import magic_paste as mp
from backend import main as mm
from backend import ocr_service as osm
from backend.ocr import available_languages
from backend.ocr_service import OcrWord, page_layout

APP = "http://127.0.0.1:5173"


def column(text, x, y, size=40, conf=92.0):
    return [OcrWord(ch, conf, x, y + i * size, size, size, 1, 1) for i, ch in enumerate(text)]


def noise(n=10, conf=21.0):
    """Wide, low-confidence fragments like those Tesseract reads out of line art."""
    return [OcrWord("ーニ", conf, 80 + (i % 5) * 200, 1200 + (i // 5) * 160, 90, 30, 9, 9) for i in range(n)]


class VerticalVote(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, d, True)
        im = Image.new("RGB", (1200, 1700), "white")
        ImageDraw.Draw(im).rectangle((30, 30, 1170, 1670), outline="black", width=5)
        self.path = d / "page.png"; im.save(self.path)

    def order(self, words, lang, implies=True, direction="ltr"):
        lay = page_layout(self.path, words, lang, direction, lang_implies_rtl=implies)
        return lay["direction"], [b["text"] for b in lay["blocks"] if len(b["text"]) >= 3]

    def test_vertical_traditional_chinese_reads_right_to_left_despite_art_noise(self):
        words = column("你要去哪裡", 900, 100) + column("我要去找他", 400, 100) + noise()
        direction, texts = self.order(words, "chi_tra")
        self.assertEqual(direction, "rtl")
        self.assertEqual(texts, ["你要去哪裡", "我要去找他"])

    def test_horizontal_chinese_stays_left_to_right(self):
        words = [OcrWord(ch, 92.0, 100 + i * 40, 100, 40, 40, 1, 1) for i, ch in enumerate("你要去哪里")]
        words += [OcrWord(ch, 92.0, 100 + i * 40, 400, 40, 40, 2, 1) for i, ch in enumerate("我要去找他")]
        direction, texts = self.order(words + noise(), "chi_sim")
        self.assertEqual(direction, "ltr")
        self.assertEqual(texts, ["你要去哪里", "我要去找他"])

    def test_english_unchanged(self):
        words = [OcrWord("WHERE", 95.0, 100, 100, 160, 40, 1, 1), OcrWord("NOW?", 95.0, 280, 100, 120, 40, 1, 1),
                 OcrWord("WAIT!", 95.0, 700, 900, 160, 40, 2, 1)]
        lay = page_layout(self.path, words, "eng", "ltr", lang_implies_rtl=False)
        self.assertEqual(lay["direction"], "ltr")

    def test_all_noise_falls_back_to_all_boxes(self):
        direction, _ = self.order(noise(), "chi_tra")
        self.assertEqual(direction, "ltr")


class MagicUsesTheReaderRuleWhenEvidenceIsWeak(unittest.TestCase):
    def setUp(self):
        if "jpn" not in available_languages():
            self.skipTest("Japanese OCR data (jpn) is not installed; image_ocr stops before the page is laid out")
        self.c = TestClient(mm.app)
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.addCleanup(shutil.rmtree, mp.MAGIC_DIR / self.sid, True)
        b = io.BytesIO(); Image.new("RGB", (900, 1300), "white").save(b, "PNG")
        self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": 1})},
                    files=[("files", ("p1.png", b.getvalue(), "image/png"))], headers={"Origin": APP})
        self.bid = next(x["id"] for x in mp.load(self.sid)["blocks"] if x["kind"] == "image")

    def implies(self, **layout):
        s = mp.load(self.sid)
        s.setdefault("reconstruction", {}).setdefault("layout", {}).update(layout)
        mp.save(s)
        with mock.patch.object(osm, "page_layout", return_value=None) as pl:
            mp.image_ocr(self.sid, self.bid, "jpn", force=True)
        return pl.call_args.kwargs["lang_implies_rtl"]

    def test_weak_direction_evidence_uses_the_manga_reader_rule(self):
        self.assertTrue(self.implies(direction="ltr", direction_confidence=0.4, view="pages"))

    def test_decided_direction_is_respected(self):
        self.assertFalse(self.implies(direction="ltr", direction_confidence=0.9, view="pages"))

    def test_users_choice_is_respected(self):
        self.assertFalse(self.implies(direction="ltr", direction_confidence=1.0, direction_set_by_user=True, view="pages"))

    def test_vertical_strip_never_implies_right_to_left(self):
        self.assertFalse(self.implies(direction="ltr", direction_confidence=0.2, view="strip"))


if __name__ == "__main__":
    unittest.main()
