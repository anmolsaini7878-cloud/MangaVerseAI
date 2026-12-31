"""In-page reading order (R5 part 2): panels from the page itself, block kinds
with confidences, uncertain spots listed instead of guessed silently.

``layout_page`` is drawn with known panels/bubbles; the order and kinds are
checked for RTL and LTR, with the fixture's boxes AND with real Tesseract OCR
boxes from the rendered page (skipped if Tesseract is not installed)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import difflib
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from backend import page_order as po
from backend.ocr_service import OcrService, page_layout

import fixtures_reading as fx  # noqa: E402

FONTS = fx.fonts_available()


def _boxes(info):
    return [{k: b[k] for k in ("text", "l", "t", "r", "b", "confidence")} for b in info["boxes"]]


@unittest.skipUnless(FONTS, "Windows fonts not available")
class Layout(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.img, cls.info = fx.layout_page()

    def test_panels_found_in_reading_order(self):
        self.assertEqual(len(po.panels(self.img, True)), 5)
        rtl, ltr = po.panels(self.img, True), po.panels(self.img, False)
        self.assertGreater(rtl[0][0], rtl[1][0], "RTL: the right panel of the top row first")
        self.assertLess(ltr[0][0], ltr[1][0], "LTR: the left panel first")

    def test_rtl_and_ltr_order_and_kinds(self):
        for rtl, key in ((True, "rtl"), (False, "ltr")):
            r = po.analyze(self.img, _boxes(self.info), rtl)
            self.assertEqual(r["method"], "panels")
            self.assertEqual([b["text"] for b in r["blocks"]], [b["text"] for b in self.info[key]], key)
            self.assertEqual([b["kind"] for b in r["blocks"]], [b["kind"] for b in self.info[key]], key)
            self.assertEqual(r["uncertain"], [])
            self.assertTrue(all(b["speaker"] is None for b in r["blocks"]), "no speaker is ever invented")

    def test_language_does_not_decide(self):
        # Same page, same direction: identical result whatever the text language.
        a = po.analyze(self.img, _boxes(self.info), True)
        boxes = _boxes(self.info)
        for b in boxes:
            b["text"] = "テキスト" if b["text"] != "BOOM" else b["text"]
        b2 = po.analyze(self.img, boxes, True)
        self.assertEqual([x["box"] for x in a["blocks"]], [x["box"] for x in b2["blocks"]])

    def test_overlapping_blocks_are_flagged_not_silently_guessed(self):
        boxes = [{"text": "ONE", "l": 100, "t": 100, "r": 300, "b": 160, "confidence": 90},
                 {"text": "TWO", "l": 200, "t": 120, "r": 400, "b": 180, "confidence": 90}]
        r = po.analyze(Image.new("RGB", (600, 400), "white"), boxes, False)
        self.assertEqual(len(r["uncertain"]), 1)
        self.assertLess(r["order_confidence"], 0.5)
        self.assertTrue(all(b["order_confidence"] <= 0.4 for b in r["blocks"]))

    def test_text_page_is_not_a_comic_layout(self):
        page = fx.text_scan_page(3)
        self.assertEqual(len(po.panels(page, False)), 1, "paragraph gaps are not panel gutters")
        boxes = [{"text": f"line {i} of the novel text here", "l": 90, "t": 90 + 36 * i, "r": 800,
                  "b": 115 + 36 * i, "confidence": 90} for i in range(5)]
        r = po.analyze(page, boxes, False)
        self.assertEqual(r["method"], "text-gaps")
        self.assertEqual([b["text"] for b in r["blocks"]], [b["text"] for b in boxes])
        self.assertTrue(all(b["kind"] == "narration" for b in r["blocks"]))

    def test_webtoon_strip_reads_top_to_bottom(self):
        strip = fx.webtoon_strip("ko", colour=True, seed=4, panels=4)
        pan = po.panels(strip, False)
        self.assertEqual(len(pan), 4)
        self.assertEqual([p[1] for p in pan], sorted(p[1] for p in pan))
        boxes = [{"text": f"panel {i}", "l": 300, "t": p[1] + 40, "r": 500, "b": p[1] + 80, "confidence": 90}
                 for i, p in reversed(list(enumerate(pan)))]
        r = po.analyze(strip, boxes, rtl=True, webtoon=True)
        self.assertEqual([b["text"] for b in r["blocks"]], [f"panel {i}" for i in range(4)])

    def test_text_crossing_a_panel_border_is_flagged(self):
        img = self.img.copy()
        boxes = _boxes(self.info) + [{"text": "ACROSS THE GUTTER", "l": 380, "t": 380, "r": 520, "b": 470,
                                       "confidence": 90}]
        r = po.analyze(img, boxes, False)
        flagged = [u for u in r["uncertain"] if "panel border" in u["why"]]
        self.assertEqual(len(flagged), 1)


@unittest.skipUnless(FONTS and OcrService().tesseract_available(), "Tesseract or fonts not available")
class RealOcr(unittest.TestCase):
    """Real Tesseract on the rendered page: its own boxes, then the layout."""

    def test_real_ocr_boxes_in_reading_order(self):
        img, info = fx.layout_page()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "page.png"
            img.save(path)
            res = OcrService().ocr_image_file(path, lang="eng")
            for direction, key in (("rtl", "rtl"), ("ltr", "ltr")):
                lay = page_layout(path, res.words, "eng", direction)
                self.assertIsNotNone(lay)
                self.assertEqual(lay["method"], "panels")
                got = [b["text"].replace("\n", " ") for b in lay["blocks"]]
                want = [b["text"] for b in info[key] if b["kind"] != "sfx"]

                def pos(t):
                    scores = [difflib.SequenceMatcher(None, t.upper(), g.upper()).ratio() for g in got]
                    best = max(range(len(got)), key=lambda i: scores[i])
                    return best if scores[best] >= 0.7 else None

                found = [pos(t) for t in want]
                self.assertTrue(all(p is not None for p in found), (direction, got))
                self.assertEqual(found, sorted(found), f"{direction}: OCR text read in panel order: {got}")
                kinds = {b["text"].replace("\n", " ").upper(): b["kind"] for b in lay["blocks"]}
                cap = next(k for t, k in kinds.items() if "MEANWHILE" in t)
                self.assertEqual(cap, "caption")


if __name__ == "__main__":
    unittest.main()


class Continuity(unittest.TestCase):
    def test_sentence_running_over_the_page_turn(self):
        from backend.page_order import continues_hint

        blk = lambda t, kind="dialogue", c=0.75: {"order": 1, "text": t, "kind": kind, "kind_confidence": c}
        self.assertEqual(continues_hint([blk("AND THEN WE WENT TO THE")])["block"], 1)
        self.assertIsNone(continues_hint([blk("WE WENT HOME.")]))
        self.assertIsNone(continues_hint([blk("我们回家了。")]))
        self.assertIsNotNone(continues_hint([blk("我们明天要去")]))
        self.assertIsNone(continues_hint([blk("BOOM", "sfx", 0.6)]), "sound effects say nothing about sentences")
        self.assertIsNone(continues_hint([blk("xx q", "dialogue", 0.2)]), "unsure OCR: no hint")
        self.assertIsNone(continues_hint([]))
