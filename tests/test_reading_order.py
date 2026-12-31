"""Reading order of extracted text blocks (synthetic layouts, no OCR engine)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import random
import unittest

from backend.ocr_service import OcrWord, japanese_reading_order, order_text_boxes, reading_order_text


def W(text, l, t, w, h, block, line=1, conf=90.0):
    return OcrWord(text=text, confidence=conf, left=l, top=t, width=w, height=h, block=block, line=line)


def jcol(chars, x, y, blk):
    return [W(c, x, y + i * 30, 28, 28, blk) for i, c in enumerate(chars)]


class MangaPanelOrder(unittest.TestCase):
    def test_rtl_side_by_side_panels_with_staggered_bubbles(self):
        # Right panel's bubble sits a little LOWER than the left panel's
        # (40% overlap): RTL still reads the right panel first. Was B, A, C.
        ws = [W("A-right", 600, 160, 200, 100, 1), W("B-left", 150, 100, 200, 100, 2),
              W("C-bottom", 400, 600, 200, 100, 3)]
        self.assertEqual(reading_order_text(ws, "rtl").split("\n\n"), ["A-right", "B-left", "C-bottom"])

    def test_ltr_comic_reads_left_panel_first(self):
        ws = [W("A-right", 600, 160, 200, 100, 1), W("B-left", 150, 100, 200, 100, 2)]
        self.assertEqual(reading_order_text(ws, "ltr").split("\n\n"), ["B-left", "A-right"])

    def test_multiple_panels_and_bubbles_tall_panel_first(self):
        # Tall right panel (two bubbles) beside two stacked left panels.
        ws = [W("R1", 650, 100, 150, 120, 1), W("R2", 650, 400, 150, 120, 2),
              W("L1", 150, 120, 200, 80, 3), W("L2", 150, 450, 200, 80, 4),
              W("BOTTOM", 300, 800, 300, 80, 5)]
        # R1/L1 and R2/L2 overlap vertically, so each pair is read right then left.
        self.assertEqual(reading_order_text(ws, "rtl").split("\n\n"), ["R1", "L1", "R2", "L2", "BOTTOM"])

    def test_japanese_rtl_bubbles_in_staggered_panels(self):
        ws = jcol("みぎのせりふ", 700, 230, 1) + jcol("ひだりのせりふ", 200, 120, 2)
        self.assertEqual(japanese_reading_order(ws).split("\n"), ["みぎのせりふ", "ひだりのせりふ"])

    def test_japanese_vertical_columns_right_to_left(self):
        # One bubble, two vertical columns: right column first, each top to bottom.
        ws = jcol("はじめまして", 300, 100, 1) + jcol("つぎのぎょう", 260, 100, 1)
        self.assertEqual(japanese_reading_order(ws), "はじめましてつぎのぎょう")


class NovelAndMixedOrder(unittest.TestCase):
    def test_light_novel_paragraphs_keep_order(self):
        paras = ["Chapter 3", "Rain fell on the old town.", '"Are you coming?" she asked.',
                 "He nodded, and they walked on."]
        ws = [W(p, 80, 100 + i * 120, 700, 60, i + 1) for i, p in enumerate(paras)]
        self.assertEqual(reading_order_text(ws, "ltr").split("\n\n"), paras)
        self.assertEqual(reading_order_text(ws, "rtl").split("\n\n"), paras)

    def test_mixed_caption_dialogue_and_sfx_on_one_page(self):
        ws = [W("Caption: Tokyo, 1999", 50, 40, 400, 50, 1),          # narration box, top
              W('"Wait!"', 600, 200, 150, 60, 2),                      # right panel dialogue
              W("(I can't stop now)", 150, 230, 200, 60, 3),           # left panel thought
              W("BOOM", 350, 600, 200, 80, 4)]                         # sfx, bottom panel
        self.assertEqual(reading_order_text(ws, "rtl").split("\n\n"),
                         ["Caption: Tokyo, 1999", '"Wait!"', "(I can't stop now)", "BOOM"])


class NoDuplicatesNoMissing(unittest.TestCase):
    def test_every_block_exactly_once_on_random_layouts(self):
        rnd = random.Random(7)
        for _ in range(300):
            boxes = []
            for i in range(rnd.randint(1, 14)):
                l, t = rnd.randint(0, 900), rnd.randint(0, 1300)
                boxes.append({"l": l, "t": t, "r": l + rnd.randint(10, 300), "b": t + rnd.randint(10, 300), "id": i})
            for rtl in (True, False):
                ids = [b["id"] for b in order_text_boxes(boxes, rtl)]
                self.assertEqual(sorted(ids), list(range(len(boxes))))  # none missing, none twice

    def test_text_is_not_merged_or_dropped(self):
        ws = [W(f"line {i}", 100 + (i % 2) * 400, 100 + (i // 2) * 150, 200, 60, i + 1) for i in range(8)]
        out = reading_order_text(ws, "rtl").split("\n\n")
        self.assertEqual(sorted(out), sorted(f"line {i}" for i in range(8)))
        self.assertEqual(len(out), 8)


if __name__ == "__main__":
    unittest.main()


class LtrComicOrder(unittest.TestCase):
    """English/Western comics: left-to-right panel order, only with clear evidence."""
    from backend.ocr_service import ltr_comic_order_text as _f  # noqa: E402

    def order(self, ws):
        from backend.ocr_service import ltr_comic_order_text
        out = ltr_comic_order_text(ws)
        return out.split("\n\n") if out else None

    def test_panels_of_different_heights(self):
        # Tall left panel (two bubbles) beside a short right panel; wide bottom panel.
        ws = [W("L-top", 50, 100, 250, 80, 1), W("R-short", 600, 120, 250, 80, 2),
              W("L-low", 50, 420, 250, 80, 3), W("Bottom", 300, 800, 250, 80, 4)]
        self.assertEqual(self.order(ws), ["L-top", "R-short", "L-low", "Bottom"])

    def test_staggered_bubbles_left_panel_first(self):
        # Right panel's bubble sits HIGHER (40% overlap): left panel still first.
        ws = [W("Left", 100, 160, 250, 100, 1), W("Right", 600, 100, 250, 100, 2),
              W("Next row", 100, 500, 250, 100, 3)]
        self.assertEqual(self.order(ws), ["Left", "Right", "Next row"])

    def test_three_tall_panels_with_staggered_bubbles(self):
        # Three side-by-side tall panels; bubbles step down across the columns so
        # the page has no full-width gap: read column by column, top to bottom.
        ws = [W("Caption", 40, 30, 300, 50, 1),
              W("A1", 40, 200, 200, 60, 2), W("B1", 380, 240, 200, 60, 3), W("C1", 720, 280, 200, 60, 4),
              W("A2", 40, 320, 200, 60, 5), W("B2", 380, 360, 200, 60, 6), W("C2", 720, 400, 200, 60, 7),
              W("BOOM", 400, 700, 200, 80, 8)]
        self.assertEqual(self.order(ws), ["Caption", "A1", "A2", "B1", "B2", "C1", "C2", "BOOM"])

    def test_three_columns_joined_by_a_tall_bubble(self):
        ws = [W("Caption", 40, 30, 300, 50, 1),
              W("A1", 40, 200, 200, 60, 2), W("B1", 380, 230, 200, 190, 3), W("C1", 720, 210, 200, 60, 4),
              W("A2", 40, 330, 200, 60, 5), W("C2", 720, 360, 200, 60, 6),
              W("BOOM", 400, 700, 200, 80, 7)]
        self.assertEqual(self.order(ws), ["Caption", "A1", "A2", "B1", "C1", "C2", "BOOM"])

    def test_column_or_row_ambiguity_keeps_ocr_order(self):
        # The ORIGINAL three-column geometry: a 40 px full-width gap splits the
        # bubbles into two rows in the same columns. Three tall panels (A1 A2 B1
        # C1 C2) and two panel rows (A1 B1 C1 A2 C2) fit equally well, so the
        # page must not be reordered (it was read row by row before this fix).
        ws = [W("Caption", 40, 30, 300, 50, 1),
              W("A1", 40, 200, 200, 60, 2), W("B1", 380, 230, 200, 60, 3), W("C1", 720, 210, 200, 60, 4),
              W("A2", 40, 330, 200, 60, 5), W("C2", 720, 360, 200, 60, 6),
              W("BOOM", 400, 700, 200, 80, 7)]
        self.assertIsNone(self.order(ws))

    def test_two_clear_panel_rows_are_still_reordered(self):
        # Rows far apart (gutter larger than a bubble): reading row by row is reliable.
        ws = [W("R1-left", 60, 100, 250, 80, 1), W("R1-right", 560, 130, 250, 80, 2),
              W("R2-left", 60, 520, 250, 80, 3), W("R2-right", 560, 490, 250, 80, 4)]
        self.assertEqual(self.order(ws), ["R1-left", "R1-right", "R2-left", "R2-right"])

    def test_light_novel_paragraphs_are_never_reordered(self):
        paras = ["Chapter 3", "Rain fell on the old town, soaking every street.", '"Are you coming?"',
                 "He nodded, and they walked on together.", '"Yes."']
        ws = [W(p, 80, 100 + i * 120, 700 if len(p) > 20 else 160, 60, i + 1) for i, p in enumerate(paras)]
        self.assertIsNone(self.order(ws))  # original OCR order kept

    def test_two_column_novel_paragraphs_are_not_treated_as_comic(self):
        ws = [W(f"para {i}", 60 + (i % 2) * 460, 100 + (i // 2) * 200, 420, 150, i + 1) for i in range(6)]
        self.assertIsNone(self.order(ws))  # wide paragraph blocks: not bubble-sized

    def test_ambiguous_overlapping_bubbles_fall_back(self):
        ws = [W("A", 100, 100, 250, 100, 1), W("B", 300, 150, 250, 100, 2),  # overlap both ways
              W("C", 700, 120, 200, 80, 3), W("D", 100, 600, 200, 80, 4)]
        self.assertIsNone(self.order(ws))

    def test_rtl_and_japanese_unchanged(self):
        ws = [W("A-right", 600, 160, 200, 100, 1), W("B-left", 150, 100, 200, 100, 2),
              W("C-bottom", 400, 600, 200, 100, 3)]
        self.assertEqual(reading_order_text(ws, "rtl").split("\n\n"), ["A-right", "B-left", "C-bottom"])
        jp = jcol("みぎのせりふ", 700, 230, 1) + jcol("ひだりのせりふ", 200, 120, 2)
        self.assertEqual(japanese_reading_order(jp).split("\n"), ["みぎのせりふ", "ひだりのせりふ"])

    def test_every_block_exactly_once_when_reordered(self):
        from backend.ocr_service import ltr_comic_order_text
        rnd = random.Random(11)
        applied = 0
        for _ in range(400):
            ws = []
            for i in range(rnd.randint(3, 10)):
                ws.append(W(f"b{i}", rnd.randint(0, 900), rnd.randint(0, 1300), rnd.randint(60, 220),
                            rnd.randint(30, 120), i + 1))
            out = ltr_comic_order_text(ws)
            if out:
                applied += 1
                self.assertEqual(sorted(out.split("\n\n")), sorted(w.text for w in ws))
        self.assertGreater(applied, 10)

    def test_ocr_page_marks_only_reordered_ltr_pages(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from backend import ocr_service as o
        comic = [W("Left", 100, 160, 250, 100, 1), W("Right", 600, 100, 250, 100, 2), W("Next row", 100, 500, 250, 100, 3)]
        novel = [W("A long opening paragraph of the chapter", 80, 100, 700, 60, 1), W("Another paragraph", 80, 220, 700, 60, 2),
                 W("A third paragraph here", 80, 340, 700, 60, 3)]
        for words, marked in ((comic, True), (novel, False)):
            fake = o.OcrPageResult(page_number=0, text="TESSERACT ORDER", lang="eng", confidence=90.0, words=words)
            with tempfile.TemporaryDirectory() as tmp:
                img = Path(tmp) / "p.png"
                img.write_bytes(b"x")
                with mock.patch.object(o.ocr_service, "ocr_image_file", return_value=fake), \
                        mock.patch.object(o.ocr_service, "_save_cache"):
                    res = o.ocr_service.ocr_page("a" * 32, 1, img, use_cache=False, reading_direction="ltr")
            self.assertEqual(o.ORDER_NOTE in res.notes, marked)
            if not marked:
                self.assertEqual(res.text, "TESSERACT ORDER")
