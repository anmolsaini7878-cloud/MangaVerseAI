"""Multi-signal content classification (R5) on representative sample files.

Pages are rendered with real fonts and real scripts (Japanese vertical
bubbles, Korean/Chinese/English horizontal bubbles), real panel gutters,
screentone, colour and black-and-white versions, tall and cut-up webtoon
strips, text-PDF novels, scanned text, EPUB light novels, web-novel TXT and
technical documents. Owner rules checked explicitly:
- colour never decides manga vs manhwa;
- language alone never decides an origin;
- uncertain results are recommendations, and switching never re-uploads.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import tempfile
import unittest

from PIL import Image
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

import fixtures_reading as fx
from backend import books
from backend import content_classifier as cc
from backend import main as mm
from backend import universal_import as ui


def pages(lang, vertical, colour, n=6, seed=0):
    return [fx.comic_page(lang, vertical_text=vertical, colour=colour, seed=seed + i) for i in range(n)]


def run(facts):
    return cc.classify(facts)


@unittest.skipUnless(fx.fonts_available(), "Windows CJK fonts needed to render samples")
class PageContent(unittest.TestCase):
    def check(self, r, reader, kind, mode, direction=None):
        got = (r["reader"], r["kind"], r["reading_mode"])
        self.assertEqual(got, (reader, kind, mode), [e["detail"] for e in r["evidence"]])
        if direction is not None:
            self.assertEqual(r["direction"], direction)
        self.assertTrue(r["evidence"], "every decision lists its evidence")

    def test_japanese_manga_rtl(self):
        r = run(cc.facts_from_archive(fx.cbz(pages("ja", True, False), fx.comicinfo("ja", "YesAndRightToLeft"))))
        self.check(r, "manga", "manga", "paged", "rtl")
        self.assertTrue(r["auto_selected"])

    def test_korean_manhwa_pages(self):
        self.check(run(cc.facts_from_archive(fx.cbz(pages("ko", False, False, seed=20), fx.comicinfo("ko")))),
                   "manga", "manhwa", "paged", "ltr")

    def test_chinese_manhua_pages(self):
        self.check(run(cc.facts_from_archive(fx.cbz(pages("zh", False, True, seed=30), fx.comicinfo("zh")))),
                   "manga", "manhua", "paged", "ltr")

    def test_korean_webtoon_cut_into_pieces(self):
        strip = fx.webtoon_strip("ko", colour=True, seed=40, panels=10)
        r = run(cc.facts_from_archive(fx.cbz(fx.cut_strip(strip), fx.comicinfo("ko"))))
        self.check(r, "manga", "manhwa", "vertical", "ttb")
        self.assertIn("seamless_join", [e["signal"] for e in r["evidence"]])

    def test_tall_webtoon_without_language(self):
        r = run(cc.facts_from_archive(fx.cbz([fx.webtoon_strip("zh", colour=False, seed=50 + i) for i in range(4)])))
        self.check(r, "manga", "webtoon", "vertical")

    def test_western_comic(self):
        self.check(run(cc.facts_from_archive(fx.cbz(pages("en", False, True, seed=60), fx.comicinfo("en", "No")))),
                   "manga", "western_comic", "paged", "ltr")

    def test_colour_does_not_decide_origin(self):
        colour_manga = run(cc.facts_from_archive(fx.cbz(pages("ja", True, True, seed=10), fx.comicinfo("ja"))))
        bw_manhwa = run(cc.facts_from_archive(fx.cbz(pages("ko", False, False, seed=20), fx.comicinfo("ko"))))
        self.assertEqual((colour_manga["kind"], bw_manhwa["kind"]), ("manga", "manhwa"))
        self.assertFalse(any("colour" in e["signal"] for e in colour_manga["evidence"] + bw_manhwa["evidence"]))

    def test_language_alone_does_not_decide_origin(self):
        # Declared Korean, but the pages are right-to-left vertical-text pages:
        # the signals disagree, so no origin is claimed.
        r = run(cc.facts_from_archive(fx.cbz(pages("ja", True, False, seed=80), fx.comicinfo("ko"))))
        self.assertEqual((r["reader"], r["kind"]), ("manga", "comic"))

    def test_no_metadata_still_reads_layout(self):
        r = run(cc.facts_from_archive(fx.cbz(pages("ja", True, False, seed=70))))
        self.check(r, "manga", "comic", "paged", "rtl")  # vertical text → RTL, origin not claimed

    def test_picture_pdf_without_metadata(self):
        self.check(run(cc.facts_from_pdf(io.BytesIO(fx.manga_pdf_rtl()))), "manga", "comic", "paged", "rtl")


class TextContent(unittest.TestCase):
    def test_novel_pdf(self):
        r = run(cc.facts_from_pdf(io.BytesIO(fx.novel_pdf(fx.novel_pages()))))
        self.assertEqual((r["reader"], r["kind"], r["reading_mode"]), ("books", "novel", "text"))

    @unittest.skipUnless(fx.fonts_available(), "fonts")
    def test_scanned_text_book_is_text_without_text_layer(self):
        r = run(cc.facts_from_pdf(io.BytesIO(fx.scanned_text_pdf())))
        self.assertEqual(r["reader"], "books")
        self.assertIn("text_pages", [e["signal"] for e in r["evidence"]])

    def test_light_novel_needs_more_than_pictures(self):
        r = run(cc.facts_from_epub(fx.light_novel_epub()))
        self.assertEqual((r["reader"], r["kind"]), ("books", "light_novel"))
        sig = [e["signal"] for e in r["evidence"]]
        self.assertIn("honorifics", sig)
        # The same pictures without any Japanese-origin evidence: not a light novel.
        r2 = run(cc.facts_from_epub(fx.illustrated_novel_epub()))
        self.assertNotEqual(r2["kind"], "light_novel")

    def test_web_novel_and_document(self):
        wn = "\n\n".join(f"Chapter {i}\n\n“Hello,” he said.\n\nShe walked on. " + "Words go on. " * 300
                         + ("\n\nTL Note: thanks Patreon." if i % 5 == 0 else "") for i in range(1, 41))
        self.assertEqual(run(cc.facts_from_text(wn))["kind"], "web_novel")
        doc = "Abstract\n\nIntroduction\n\n" + "\n\n".join(
            f"{i}. Section {i}\n\n{i}.1 Detail\n\nThe system shall record the value. Table {i} lists results."
            for i in range(1, 15))
        self.assertEqual(run(cc.facts_from_text(doc))["kind"], "document")

    def test_comic_epub(self):
        r = run(cc.facts_from_epub(fx.comic_epub()))
        self.assertEqual((r["reader"], r["reading_mode"]), ("manga", "paged"))


@unittest.skipUnless(fx.fonts_available(), "fonts")
class ImportFlow(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self._ps = [mock.patch.object(books, "BOOKS_DIR", root / "books"),
                    mock.patch.object(ui, "LINKS_FILE", root / "links.json"),
                    mock.patch.object(ui, "SOURCES_DIR", root / "sources")]
        for p in self._ps:
            p.start()
        self.c = TestClient(mm.app)

    def tearDown(self):
        for p in self._ps:
            p.stop()
        self._tmp.cleanup()

    def post(self, name, data):
        r = self.c.post("/api/import", files=[("files", (name, data, "application/octet-stream"))])
        self.assertEqual(r.status_code, 201, r.text)
        if r.json()["reader"] == "manga":
            self.addCleanup(lambda mid=r.json()["id"]: self.c.delete(f"/api/library/{mid}"))
        return r.json()

    def test_webtoon_opens_in_vertical_mode(self):
        strip = fx.webtoon_strip("ko", colour=True, seed=40, panels=10)
        j = self.post("webtoon.cbz", fx.cbz(fx.cut_strip(strip), fx.comicinfo("ko")))
        m = self.c.get(f"/api/library/{j['id']}").json()
        self.assertEqual((m["content_kind"], m["recommended_mode"]), ("manhwa", "vertical"))

    def test_a_very_tall_manga_picture_is_scrolled_not_squeezed(self):
        """31 Dec: one picture 8 times as high as wide with Japanese columns opened as one page, too small to read."""
        page = fx.comic_page("ja", vertical_text=True, colour=False, seed=7)
        tall = Image.new("RGB", (page.width, page.height * 5), "white")
        for i in range(5):
            tall.paste(page, (0, i * page.height))
        j = self.post("tall.cbz", fx.cbz([tall], fx.comicinfo("ja", "YesAndRightToLeft")))
        m = self.c.get(f"/api/library/{j['id']}").json()
        self.assertEqual((m["recommended_mode"], m["reading_direction"]), ("vertical", "rtl"))
        # Only the view: how the page is read (order of its text) is decided as before.
        self.assertNotEqual(j["classification"]["reading_mode"], "vertical")
        j = self.post("flat.cbz", fx.cbz([page], fx.comicinfo("ja", "YesAndRightToLeft")))
        self.assertEqual(self.c.get(f"/api/library/{j['id']}").json()["recommended_mode"], "paged")

    def test_manga_direction_applied(self):
        j = self.post("manga.cbz", fx.cbz(pages("ja", True, False), fx.comicinfo("ja", "YesAndRightToLeft")))
        m = self.c.get(f"/api/library/{j['id']}").json()
        self.assertEqual((m["reading_direction"], m["content_kind"]), ("rtl", "manga"))

    def test_scanned_book_opens_as_pages_with_recommendation(self):
        j = self.post("scan.pdf", fx.scanned_text_pdf())
        self.assertEqual(j["reader"], "manga")
        self.assertFalse(j["classification"]["auto_selected"])
        self.assertIn("scanned text book", j["classification"]["recommendation"])
        self.assertFalse(j["other_reader_available"], "no text layer: the Books Reader is not offered")

    def test_switch_twice_reuses_the_same_view(self):
        j = self.post("river.pdf", fx.novel_pdf(fx.novel_pages()))
        a = self.c.post("/api/import/switch", json={"kind": "book", "item_id": j["id"]}).json()
        self.addCleanup(lambda: self.c.delete(f"/api/library/{a['id']}"))
        b = self.c.post("/api/import/switch", json={"kind": "book", "item_id": j["id"]}).json()
        self.assertEqual((a["reused"], b["reused"], b["id"]), (False, True, a["id"]))
        back = self.c.post("/api/import/switch", json={"kind": "manga", "item_id": a["id"]}).json()
        self.assertEqual((back["reader"], back["id"], back["reused"]), ("books", j["id"], True))


if __name__ == "__main__":
    unittest.main()
