"""Vertical (CJK) speech bubbles keep their column order: right to left.

Review finding, confirmed (audit 2026-12-14): the bubble pass merged columns
right to left, but the page text was rebuilt by sorting each block's lines by
their TOP edge, so a shorter right-hand column that starts lower was read
after the left ones - the sentence came out reversed in the OCR cache that
narration and the reader use.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest

from backend.ocr_service import OcrWord, _block_boxes, _merge_vertical_columns, reading_order_text


def _psm5_bubble():
    # Tesseract psm 5: one "line" per column, characters top to bottom.
    def ch(t, x, y, line):
        return OcrWord(text=t, confidence=90, left=x, top=y, width=20, height=20, block=7, line=line)
    right = [ch("我", 300, 40, 1), ch("们", 300, 62, 1)]          # first column, starts 20 px lower
    middle = [ch("走", 200, 20, 2), ch("吧", 200, 42, 2), ch("，", 200, 64, 2)]
    left = [ch("快", 100, 20, 3), ch("点", 100, 42, 3), ch("。", 100, 64, 3)]
    return _merge_vertical_columns(right + middle + left, 10001)


class VerticalBubbleOrder(unittest.TestCase):
    def test_columns_are_merged_right_to_left(self):
        self.assertEqual([w.text for w in _psm5_bubble()], ["我们", "走吧，", "快点。"])

    def test_block_text_keeps_column_order(self):
        [box] = _block_boxes(_psm5_bubble())
        self.assertEqual(box["text"].split("\n"), ["我们", "走吧，", "快点。"])

    def test_reading_order_text_keeps_column_order(self):
        self.assertEqual(reading_order_text(_psm5_bubble(), "rtl").split("\n"), ["我们", "走吧，", "快点。"])

    def test_ordinary_lines_still_sorted_top_to_bottom(self):
        a = OcrWord(text="second", confidence=90, left=10, top=60, width=50, height=12, block=1, line=1)
        b = OcrWord(text="first", confidence=90, left=10, top=20, width=50, height=12, block=1, line=2)
        [box] = _block_boxes([a, b])
        self.assertEqual(box["text"], "first\nsecond")


if __name__ == "__main__":
    unittest.main()
