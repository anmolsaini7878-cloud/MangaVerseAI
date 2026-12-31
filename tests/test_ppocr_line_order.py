"""Line-box reading order for PP-OCR output (stage 1, 2026-12-14).

Geometry is the exact PP-OCRv5 line boxes measured on two real pages
(a Japanese test book page 9, Japanese raw; an English comic page); the text is replaced by
labels so no book text is stored here. Labels are numbered in the true
reading order, read by eye from the pages. The Tesseract (word-box) path is
the default and must keep its old behaviour on the same input.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import re
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from backend.ocr_service import OcrWord, _line_block_boxes, cjk_bubble_boxes, page_layout

# (label, confidence, (x0, y0, x1, y1)) on a 2828 x 4000 page.
JA = [('.', 41.1, (2330, 3, 2400, 114)), ('列02', 99.9, (2100, 204, 2201, 725)), ('列01', 99.1, (2166, 199, 2286, 734)),
      ('列05', 100.0, (1194, 241, 1301, 588)), ('列04', 99.9, (1269, 240, 1378, 652)), ('列03', 100.0, (1347, 242, 1447, 708)),
      ('列07', 99.9, (366, 959, 467, 1425)), ('列08', 98.4, (288, 960, 402, 1278)), ('列06', 99.9, (435, 960, 545, 1427)),
      ('列12', 100.0, (1997, 1582, 2093, 1839)), ('列11', 100.0, (2059, 1581, 2170, 2119)), ('列10', 100.0, (2143, 1589, 2242, 1961)),
      ('列09', 99.7, (2214, 1592, 2314, 1995)), ('列14', 61.5, (328, 1875, 476, 2425)), ('列13', 87.9, (421, 1876, 568, 2362)),
      ('列22', 73.5, (1518, 2578, 1630, 2830)), ('列21', 99.9, (1830, 2578, 1937, 2934)), ('列20', 99.7, (1904, 2577, 2014, 3044)),
      ('列19', 99.6, (1983, 2580, 2082, 2987)), ('列18', 99.9, (2055, 2580, 2158, 2828)), ('列17', 100.0, (2123, 2577, 2232, 2993)),
      ('列16', 99.8, (2202, 2580, 2301, 2940)), ('列15', 100.0, (2280, 2582, 2375, 2835)), ('列23', 99.8, (1362, 2586, 1462, 2776)),
      ('列24', 98.0, (1111, 2887, 1221, 3113))]
# The captions of page 9, each read column by column right to left.
JA_CAPTIONS = [[1, 2], [3, 4, 5], [6, 7, 8], [9, 10, 11, 12], [13, 14], [15, 16, 17, 18, 19, 20, 21]]
# (on a 1191 x 1684 page)
EN = [('alpha one', 94.6, (41, 66, 489, 102)), ('bravo two', 97.3, (590, 163, 1119, 198)),
      ('bravo wrap', 98.7, (588, 187, 683, 220)), ('charlie three', 92.0, (71, 1376, 469, 1415)),
      ('delta caption', 95.9, (411, 1569, 779, 1600))]


def words(rows):
    return [OcrWord(text=t, confidence=c, left=x0, top=y0, width=x1 - x0, height=y1 - y0) for t, c, (x0, y0, x1, y1) in rows]


def labels(text):
    return [int(n) for n in re.findall(r"列(\d\d)", text)]


class Japanese(unittest.TestCase):
    def test_every_caption_is_read_column_by_column_right_to_left(self):
        boxes = cjk_bubble_boxes(words(JA), line_boxes=True)
        for cap in JA_CAPTIONS:
            box = [b for b in boxes if cap[0] in labels(b["text"])]
            self.assertEqual(len(box), 1, cap)
            self.assertEqual(labels(box[0]["text"]), cap)
            self.assertTrue(box[0]["vertical"], cap)

    def test_the_six_column_caption_was_reversed_in_word_box_mode(self):
        """The measured bug, kept as evidence that the fixture reproduces it,
        and that the default (Tesseract) path is unchanged."""
        boxes = cjk_bubble_boxes(words(JA))
        box = [b for b in boxes if 15 in labels(b["text"])][0]
        self.assertEqual(labels(box["text"]), [21, 20, 19, 18, 17, 16, 15])

    def test_whole_page_order_keeps_each_caption_in_order(self):
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / "p.png"
            Image.new("RGB", (2828, 4000), "white").save(img)
            lay = page_layout(img, words(JA), "jpn", "ltr", line_boxes=True)
        seq = labels(lay["text"])
        self.assertEqual(sorted(seq), list(range(1, 25)))
        for cap in JA_CAPTIONS:
            i = seq.index(cap[0])
            self.assertEqual(seq[i:i + len(cap)], cap)
        self.assertEqual(lay["direction"], "rtl")


class English(unittest.TestCase):
    def test_a_wrapped_line_stays_with_its_bubble(self):
        blocks = _line_block_boxes(words(EN))
        texts = [b["text"] for b in blocks]
        self.assertIn("bravo two\nbravo wrap", texts)
        self.assertEqual(len(blocks), 4)

    def test_whole_page_order(self):
        with tempfile.TemporaryDirectory() as d:
            img = Path(d) / "p.png"
            Image.new("RGB", (1191, 1684), "white").save(img)
            lay = page_layout(img, words(EN), "eng", "ltr", line_boxes=True)
            old = page_layout(img, words(EN), "eng", "ltr")
        order = [t for t in ("alpha one", "bravo two", "bravo wrap", "charlie three", "delta caption")]
        pos = [lay["text"].find(t) for t in order]
        self.assertTrue(all(p >= 0 for p in pos))
        self.assertEqual(pos, sorted(pos))
        # Word-box mode puts every PP line in one "line" sorted left to right.
        self.assertNotEqual([old["text"].find(t) for t in order], sorted(old["text"].find(t) for t in order))

    def test_lines_far_apart_or_of_different_size_stay_separate(self):
        ws = words([("big title", 90, (100, 100, 900, 200)), ("small text", 90, (100, 210, 400, 240)),
                    ("far below", 90, (100, 600, 400, 630))])
        self.assertEqual(len(_line_block_boxes(ws)), 3)


if __name__ == "__main__":
    unittest.main()
