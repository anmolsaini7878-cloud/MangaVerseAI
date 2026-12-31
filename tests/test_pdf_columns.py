"""Books Reader: two-column PDF pages are read column by column, even when the
PDF draws the text row by row across both columns. Single-column pages are
read exactly as before."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import unittest

import pypdf

from backend import books
from fixtures_reading import novel_pages, novel_pdf, two_column_pdf  # noqa: E402

L = [f"Left column line {i} of the story goes on" for i in range(1, 9)]
R = [f"Right column line {i} continues the tale" for i in range(1, 9)]


def lines(pdf: bytes) -> list[str]:
    return books._pdf_page_lines(pypdf.PdfReader(io.BytesIO(pdf)))[0]  # noqa: SLF001


class Columns(unittest.TestCase):
    def test_row_by_row_drawing_is_read_column_by_column(self):
        got = [x for x in lines(two_column_pdf(L, R, interleave=True)) if x]
        self.assertEqual(got, L + R)

    def test_column_by_column_drawing_unchanged(self):
        got = [x for x in lines(two_column_pdf(L, R, interleave=False)) if x]
        self.assertEqual(got, L + R)

    def test_full_width_title_above_columns_kept_first(self):
        got = [x for x in lines(two_column_pdf(L, R, title_line="THE TWO RIVERS")) if x]
        self.assertEqual(got, ["THE TWO RIVERS"] + L + R)

    def test_single_column_novel_not_touched(self):
        r = pypdf.PdfReader(io.BytesIO(novel_pdf(novel_pages())))
        self.assertIsNone(books._column_lines(r.pages[0]))  # noqa: SLF001
        self.assertEqual(books._pdf_page_lines(r)[0], [ln.rstrip() for ln in r.pages[0].extract_text().split("\n")])  # noqa: SLF001


if __name__ == "__main__":
    unittest.main()
