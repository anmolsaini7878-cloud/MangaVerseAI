"""Universal import (gap audit A): the content decides the reader. Real sample
files are built here (text-PDF novel with wrapped lines, page numbers and a
running header; picture-only PDF; comic EPUB; illustrated novel EPUB; .txt)
and imported through the real API in an isolated temp data dir."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image

from backend import books
from backend import main as mm
from backend import content_classifier as cc
from backend import universal_import as ui  # noqa: F401

from fixtures_reading import (  # noqa: E402
    comic_epub, illustrated_novel_epub, novel_pages, novel_pdf, picture_pdf, png,
)

REAL_EPUB = _testenv.OWNER_EPUB


class Classifier(unittest.TestCase):
    def test_pdf_kinds(self):
        self.assertEqual(cc.classify(cc.facts_from_pdf(io.BytesIO(novel_pdf(novel_pages()))))["reader"], "books")
        self.assertEqual(cc.classify(cc.facts_from_pdf(io.BytesIO(picture_pdf())))["reader"], "manga")

    def test_epub_kinds(self):
        c = cc.classify(cc.facts_from_epub(comic_epub()))
        self.assertEqual((c["reader"], c["level"]), ("manga", "high"))
        self.assertEqual(cc.classify(cc.facts_from_epub(illustrated_novel_epub()))["reader"], "books")

    @unittest.skipUnless(REAL_EPUB.exists(), "owner's EPUB not on this machine")
    def test_owner_real_epub_is_a_book(self):
        c = cc.classify(cc.facts_from_epub(REAL_EPUB.read_bytes()))
        self.assertEqual(c["reader"], "books")
        self.assertIn(c["kind"], ("novel", "web_novel", "light_novel"), c["evidence"])

    def test_pdf_paragraphs_headers_footers_and_cross_page(self):
        text = books.pdf_text_to_book_text(books._pdf_page_lines(  # noqa: SLF001
            __import__("pypdf").PdfReader(io.BytesIO(novel_pdf(novel_pages())))))
        self.assertNotIn("THE RIVER BOOK", text, "running header removed")
        paras = text.split("\n\n")
        self.assertFalse(any(p.strip().isdigit() for p in paras), "page numbers removed")
        self.assertIn("Chapter 2: The Bridge", paras)
        self.assertTrue(any("the long road home that waited" in p for p in paras), "paragraph joined across the page break")
        self.assertTrue(any(p.startswith("The rain had not stopped") and p.endswith("page 1 part 0.") for p in paras),
                        "wrapped lines joined into one paragraph")


class Api(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._p = mock.patch.object(books, "BOOKS_DIR", Path(self._tmp.name) / "books")
        self._p.start()
        self.c = TestClient(mm.app)

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def post(self, name, data, **q):
        url = "/api/import" + ("?" + "&".join(f"{k}={v}" for k, v in q.items()) if q else "")
        r = self.c.post(url, files=[("files", (name, data, "application/octet-stream"))])
        if r.status_code == 201 and r.json()["reader"] == "manga":
            self.addCleanup(lambda mid=r.json()["id"]: self.c.delete(f"/api/library/{mid}"))
        return r

    def test_text_pdf_opens_in_books_with_chapters(self):
        r = self.post("river.pdf", novel_pdf(novel_pages()))
        self.assertEqual(r.status_code, 201, r.text)
        b = r.json()
        self.assertEqual(b["reader"], "books")
        self.assertTrue(b["other_reader_available"])
        book = self.c.get(f"/api/books/{b['id']}").json()
        titles = [c["title"] for c in book["chapters"]]
        self.assertEqual(titles, ["Chapter 1: Rain", "Chapter 2: The Bridge"])

    def test_picture_pdf_stays_manga(self):
        r = self.post("scan.pdf", picture_pdf())
        self.assertEqual(r.status_code, 201, r.text)
        self.assertEqual((r.json()["reader"], r.json()["import"]["total_pages"]), ("manga", 3))

    def test_comic_epub_becomes_manga_pages_in_order(self):
        r = self.post("comic.epub", comic_epub())
        self.assertEqual(r.status_code, 201, r.text)
        j = r.json()
        self.assertEqual((j["reader"], j["import"]["total_pages"], j["title"]), ("manga", 3, "Comic Vol 1"))
        pages = sorted((mm._manga_dir(j["id"]) / "pages").glob("page-*"))  # noqa: SLF001
        self.assertEqual([p.read_bytes() for p in pages], [png((30 * i, 10, 10)) for i in range(1, 4)])

    def test_novel_epub_and_txt_open_in_books(self):
        r = self.post("novel.epub", illustrated_novel_epub())
        self.assertEqual((r.status_code, r.json()["reader"]), (201, "books"))
        t = self.post("web.txt", "Chapter 1\n\nHello.\n\nChapter 2\n\nBye.".encode("utf-8"))
        self.assertEqual((t.status_code, t.json()["reader"]), (201, "books"))
        self.assertEqual(self.post("bin.txt", b"\x00\x01binary\x00").status_code, 422)

    def test_override_and_switch_reader(self):
        r = self.post("river.pdf", novel_pdf(novel_pages()), as_kind="manga")
        self.assertEqual(r.json()["reader"], "manga")
        s = self.c.post("/api/import/switch", json={"kind": "manga", "item_id": r.json()["id"]})
        self.assertEqual((s.status_code, s.json()["reader"]), (201, "books"), s.text)
        back = self.c.post("/api/import/switch", json={"kind": "book", "item_id": s.json()["id"]})
        self.assertEqual((back.status_code, back.json()["reader"]), (201, "manga"), back.text)
        self.addCleanup(lambda: self.c.delete(f"/api/library/{back.json()['id']}"))

    def test_existing_formats_and_rejections_unchanged(self):
        self.assertEqual(self.post("x.exe", b"MZ\x90\x00").status_code, 415)
        self.assertEqual(self.post("fake.pdf", b"MZ\x90\x00" * 50).status_code, 422)
        self.assertEqual(self.post("bad.epub", b"PK\x03\x04junk").status_code, 422)
        r = self.post("p.png", png((9, 9, 9)))
        self.assertEqual((r.status_code, r.json()["reader"]), (201, "manga"))

    def test_everything_else_is_answered_while_a_large_book_is_read(self):
        """26 Dec: a large EPUB or text held up every other answer until it was read."""
        import asyncio
        import time

        def slowly(*_a, **_k):
            time.sleep(0.6)
            raise books.BookError("stop here")

        async def run(name, data, what):
            up = mm.UploadFile(io.BytesIO(data), filename=name)
            with mock.patch.object(books, what, slowly), mock.patch.object(ui, "_classify", lambda *_a: {"reader": "books"}):
                job = asyncio.create_task(ui.universal_import(files=[up], allow_duplicate=False, import_id=None, as_kind=None))
                longest, last = 0.0, time.perf_counter()
                while not job.done():
                    await asyncio.sleep(0.01)
                    longest, last = max(longest, time.perf_counter() - last), time.perf_counter()
                self.assertEqual(getattr(job.exception(), "status_code", None), 422)
            return longest
        for name, data, what in (("a.epub", b"x", "store_epub"), ("a.txt", b"x", "parse_text")):
            with self.subTest(name):
                self.assertLess(asyncio.run(run(name, data, what)), 0.4)


if __name__ == "__main__":
    unittest.main()
