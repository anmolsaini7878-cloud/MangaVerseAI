"""Books Reader: EPUB footnotes. The note marker is not read in the middle of
the sentence; the note text is kept and read after the chapter."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest

from backend import books
from fixtures_reading import epub  # noqa: E402

BODY = (
    '<html xmlns:epub="http://www.idpf.org/2007/ops"><body><h1>Chapter 1</h1>'
    '<p>The river god<a epub:type="noteref" href="#n1"><sup>1</sup></a> slept under the bridge.</p>'
    '<p>Rain fell on the town<sup><a role="doc-noteref" href="#n2">[2]</a></sup> all night.</p>'
    '<aside epub:type="footnote" id="n1"><p><a href="#r1">1</a> A local spirit, not a real god.</p></aside>'
    '<aside role="doc-footnote" id="n2"><p>[2] It rained for <em>forty</em> days. ↩</p></aside>'
    '<p>Morning came.</p></body></html>'
)


class Footnotes(unittest.TestCase):
    def test_markers_not_spoken_notes_after_chapter(self):
        ch = books.parse_epub(epub([BODY], {}, title="Notes"))["chapters"][0]
        p = ch["paragraphs"]
        self.assertEqual(p[0], "The river god slept under the bridge.")
        self.assertEqual(p[1], "Rain fell on the town all night.")
        self.assertEqual(p[2], "Morning came.")
        self.assertEqual(p[3:], ["Note: A local spirit, not a real god.", "Note: It rained for forty days."])

    def test_books_without_notes_unchanged(self):
        plain = '<html><body><h1>Chapter 1</h1><p>One.</p><aside><p>A sidebar.</p></aside><p>Two<sup>2</sup>.</p></body></html>'
        p = books.parse_epub(epub([plain], {}, title="Plain"))["chapters"][0]["paragraphs"]
        self.assertEqual(p, ["One.", "A sidebar.", "Two2."], "only marked notes are moved; ordinary <sup>/<aside> kept")


if __name__ == "__main__":
    unittest.main()
