"""Magic Copy-Paste (R4): pasted web HTML keeps its headings, paragraphs and
chapters when opened as a book. Nothing in the HTML is fetched or executed."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend import books
from backend import main as mm

PAGE = """<html><head><title>Site</title><style>p{color:red}</style><script>alert(1)</script></head><body>
<nav>Home | Prev | Next</nav>
<h1>The Lantern Road</h1>
<h2>Chapter 1: The Spring</h2><p>Fang Yue looked&nbsp;at the <b>mountain</b>.</p>
<p>&ldquo;Brother,&rdquo; Fang Zhong said.</p>
<h2>Chapter 2: The Clan</h2><div>Gu Yuan Bo waited.</div><p>Line one<br>line two</p>
<form><button>Subscribe</button></form>
</body></html>"""


class ParseHtml(unittest.TestCase):
    def test_headings_paragraphs_chapters(self):
        b = books.parse_html(PAGE)
        self.assertEqual(b["title"], "The Lantern Road", "a single top heading is the title")
        self.assertEqual([c["title"] for c in b["chapters"]], ["Chapter 1: The Spring", "Chapter 2: The Clan"])
        self.assertEqual(b["chapters"][0]["paragraphs"],
                         ["Fang Yue looked at the mountain.", "“Brother,” Fang Zhong said."])
        self.assertEqual(b["chapters"][1]["paragraphs"], ["Gu Yuan Bo waited.", "Line one", "line two"])

    def test_nothing_from_scripts_styles_navigation_or_forms(self):
        joined = repr(books.parse_html(PAGE))
        for junk in ("alert", "color:red", "Prev", "Subscribe", "Site"):
            self.assertNotIn(junk, joined)

    def test_headings_without_chapter_words_still_split(self):
        b = books.parse_html("<h2>The Spring</h2><p>A.</p><h2>The Clan</h2><p>B.</p>")
        self.assertEqual([c["title"] for c in b["chapters"]], ["The Spring", "The Clan"])

    def test_chapter_lines_in_paragraphs_split(self):
        b = books.parse_html("<p>Chapter 1</p><p>A.</p><p>第2章</p><p>B.</p>")
        self.assertEqual([c["title"] for c in b["chapters"]], ["Chapter 1", "第2章"])

    def test_no_structure_falls_back(self):
        self.assertIsNone(books.parse_html(""))
        self.assertIsNone(books.parse_html("<h1>Only a heading</h1>"))


class Api(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._p = mock.patch.object(books, "BOOKS_DIR", Path(self._tmp.name) / "books")
        self._p.start()
        self.c = TestClient(mm.app)

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def test_import_text_uses_html_structure(self):
        plain = "The Lantern Road Chapter 1: The Spring Fang Yue looked at the mountain."
        r = self.c.post("/api/books/import-text", json={"text": plain, "title": "", "html": PAGE})
        self.assertEqual(r.status_code, 201, r.text)
        book = self.c.get(f"/api/books/{r.json()['book_id']}").json()
        self.assertEqual(len(book["chapters"]), 2)
        self.assertEqual(book["title"], "The Lantern Road")

    def test_plain_text_still_works(self):
        r = self.c.post("/api/books/import-text", json={"text": "Chapter 1\n\nHello there.\n\nChapter 2\n\nBye.", "title": "T"})
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual(len(self.c.get(f"/api/books/{r.json()['book_id']}").json()["chapters"]), 2)


if __name__ == "__main__":
    unittest.main()
