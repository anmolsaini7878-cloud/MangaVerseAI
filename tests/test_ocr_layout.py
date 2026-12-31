"""OCR layout: orientation detection (Tesseract OSD) and manga reading order.

Pure tests for the box mapping and block ordering, plus real Tesseract runs on
generated pages (skipped when Tesseract or its 'osd' data is missing).
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from backend.ocr import available_languages, tesseract_available  # noqa: E402
from backend.ocr_service import OcrWord, _map_box_back, ocr_service, reading_order_text  # noqa: E402


def _forward(box, rotate, w, h):
    """Where a box on the original page lands after turning it clockwise."""
    l, t, bw, bh = box
    pts = []
    for x, y in [(l, t), (l + bw, t + bh)]:
        if rotate == 90:
            pts.append((h - y, x))
        elif rotate == 180:
            pts.append((w - x, h - y))
        elif rotate == 270:
            pts.append((y, w - x))
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


def _font(size):
    for f in ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"):
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default()


class TestBoxMapping(unittest.TestCase):
    def test_round_trip_for_every_rotation(self):
        w, h, box = 200, 100, (10, 20, 30, 40)
        for rot in (90, 180, 270):
            self.assertEqual(_map_box_back(_forward(box, rot, w, h), rot, w, h), box, rot)

    def test_no_rotation_is_identity(self):
        self.assertEqual(_map_box_back((1, 2, 3, 4), 0, 50, 50), (1, 2, 3, 4))


class TestReadingOrder(unittest.TestCase):
    def setUp(self):
        def w(text, left, top, block, line=1):
            return OcrWord(text=text, confidence=90, left=left, top=top, width=40, height=20, block=block, line=line)
        # Two speech bubbles side by side at the top, one below.
        self.words = [
            w("LEFT", 10, 10, 1), w("BUBBLE", 60, 10, 1),
            w("RIGHT", 300, 12, 2), w("BUBBLE", 350, 12, 2),
            w("BOTTOM", 10, 300, 3), w("LINE", 10, 330, 3, line=2),
        ]

    def test_rtl_reads_right_bubble_first(self):
        self.assertEqual(reading_order_text(self.words, "rtl"), "RIGHT BUBBLE\n\nLEFT BUBBLE\n\nBOTTOM\nLINE")

    def test_ltr_reads_left_bubble_first(self):
        self.assertEqual(reading_order_text(self.words, "ltr"), "LEFT BUBBLE\n\nRIGHT BUBBLE\n\nBOTTOM\nLINE")

    def test_old_cache_words_without_layout_are_left_alone(self):
        old = [OcrWord(text="x", confidence=90, left=0, top=0, width=5, height=5)]
        self.assertIsNone(reading_order_text(old, "rtl"))


@unittest.skipUnless(tesseract_available(), "Tesseract not installed")
class TestRealTesseract(unittest.TestCase):
    def _page(self, lines, size=(1000, 1300)):
        img = Image.new("RGB", size, "white")
        d = ImageDraw.Draw(img)
        y = 60
        for line in lines:
            d.text((60, y), line, fill="black", font=_font(48))
            y += 90
        return img

    @unittest.skipUnless("osd" in available_languages(), "Tesseract 'osd' data not installed")
    def test_sideways_page_is_read_upright_and_boxes_stay_on_the_page(self):
        lines = ["THE OLD GATE OPENS AT NIGHT", "KAEL WAITS WITH A LANTERN", "MIRA RUNS DOWN THE ROAD",
                 "THEY LEAVE THE CITY BEHIND", "NOBODY SEES THEM GO", "THE RIVER IS COLD AND DARK"]
        upright = self._page(lines)
        sideways = upright.rotate(90, expand=True)  # turned left: needs 90° clockwise
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "side.png"
            sideways.save(p)
            r = ocr_service.ocr_image_file(p, lang="eng")
        self.assertIn("KAEL", r.text.upper())
        self.assertTrue(any("rotated" in n for n in r.notes), r.notes)
        W, H = sideways.size
        for w in r.words:
            self.assertTrue(0 <= w.left <= W and 0 <= w.top <= H and w.left + w.width <= W + 2 and w.top + w.height <= H + 2)

    def test_upright_page_is_not_rotated(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "up.png"
            self._page(["HELLO KAEL", "WE LEAVE AT DAWN", "THE GATE IS OPEN"]).save(p)
            r = ocr_service.ocr_image_file(p, lang="eng")
        self.assertIn("HELLO", r.text.upper())
        self.assertFalse(any("rotated" in n for n in r.notes), r.notes)
        self.assertTrue(all(w.block > 0 for w in r.words))


if __name__ == "__main__":
    unittest.main()
