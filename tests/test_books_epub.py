"""Books Reader: EPUB parsing, safety limits, storage and API (temp data dir)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from backend import books

OPF = """<?xml version="1.0"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
 <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
  <dc:title>Test Book</dc:title><dc:creator>A. Writer</dc:creator><dc:language>en</dc:language>
 </metadata>
 <manifest>
  <item id="cover" href="Text/cover.xhtml" media-type="application/xhtml+xml"/>
  <item id="nav" href="Text/nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
  <item id="c1" href="Text/one.xhtml" media-type="application/xhtml+xml"/>
  <item id="c2" href="Text/two%20b.xhtml" media-type="application/xhtml+xml"/>
  <item id="css" href="style.css" media-type="text/css"/>
 </manifest>
 <spine><itemref idref="cover"/><itemref idref="nav"/><itemref idref="c2"/><itemref idref="c1"/></spine>
</package>"""

ONE = ("<html><head><title>ignored</title><style>p{}</style></head><body>"
       "<h1>Chapter 1: Start</h1><p><b>Chapter 1 \u2013 Start</b></p>"
       "<p>First   line.</p><script>alert(1)</script><p>Second &amp; last.</p></body></html>")
TWO = "<html><body><h2>Prologue</h2><p>Before it all.</p><div>Caf\u00e9 \x96 bad dash</div></body></html>"


def make_epub(extra: dict[str, bytes] | None = None, *, skip: tuple[str, ...] = (), opf: str = OPF) -> bytes:
    files: dict[str, bytes] = {
        "mimetype": b"application/epub+zip",
        "META-INF/container.xml": b'<container><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>',
        "OEBPS/book.opf": opf.encode(),
        "OEBPS/Text/cover.xhtml": b"<html><body><img src='c.jpg'/></body></html>",
        "OEBPS/Text/nav.xhtml": b"<html><body><nav><p>Chapter 1</p><p>Prologue</p></nav></body></html>",
        "OEBPS/Text/one.xhtml": ONE.encode("utf-8"),
        # UTF-8 text with one stray Windows-1252 byte (0x96 = en dash).
        "OEBPS/Text/two b.xhtml": TWO.encode("utf-8").replace("\x96".encode("utf-8"), b"\x96"),
        "OEBPS/style.css": b"p{}",
    }
    files.update(extra or {})
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            if name not in skip:
                # Fixed timestamp: the same content must give identical bytes
                # (books are identified by a hash of the file).
                z.writestr(zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0)), data,
                           compress_type=zipfile.ZIP_DEFLATED)
    return buf.getvalue()


class ParseEpub(unittest.TestCase):
    def test_spine_order_text_and_cleanup(self):
        b = books.parse_epub(make_epub())
        self.assertEqual((b["title"], b["author"], b["language"]), ("Test Book", "A. Writer", "en"))
        self.assertEqual([c["title"] for c in b["chapters"]], ["Prologue", "Chapter 1: Start"],
                         "spine order (not file order); cover and nav skipped")
        self.assertEqual(b["chapters"][1]["paragraphs"], ["First line.", "Second & last."],
                         "repeated heading read once; script/style dropped; whitespace collapsed")
        self.assertEqual(b["chapters"][0]["paragraphs"], ["Before it all.", "Caf\u00e9 \u2013 bad dash"],
                         "UTF-8 kept; the stray cp1252 byte becomes a dash, not \ufffd")

    def test_rejections(self):
        cases = {
            "not a zip": b"%PDF-1.4 not an epub",
            "no container": make_epub(skip=("META-INF/container.xml",)),
            "wrong mimetype": make_epub({"mimetype": b"application/zip"}),
            "program inside": make_epub({"OEBPS/run.exe": b"MZ"}),
            "traversal": make_epub({"../evil.xhtml": b"x"}),
            "drm": make_epub({"META-INF/encryption.xml": b"<encryption><EncryptedData/></encryption>"}),
            "entities": make_epub(opf='<!DOCTYPE x [<!ENTITY a "aaaa">]>' + OPF),
            "no text": make_epub(opf=OPF.replace('<itemref idref="c2"/><itemref idref="c1"/>', "")),
            "bomb": make_epub({"OEBPS/zeros.bin": b"\0" * 5_000_000}),
        }
        for label, data in cases.items():
            with self.subTest(label), self.assertRaises(books.BookError):
                books.parse_epub(data)

    def test_limits(self):
        with mock.patch.object(books, "MAX_EPUB_ENTRIES", 3), self.assertRaises(books.BookError):
            books.parse_epub(make_epub())
        with mock.patch.object(books, "MAX_DOC_BYTES", 10), self.assertRaises(books.BookError):
            books.parse_epub(make_epub())


class StorageAndApi(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(books, "BOOKS_DIR", Path(self._tmp.name) / "books")
        self._patch.start()
        from fastapi.testclient import TestClient
        from backend import main as mm
        self.c = TestClient(mm.app)

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def _import(self, data: bytes, name: str = "t.epub"):
        return self.c.post("/api/books/import", files={"file": (name, data, "application/epub+zip")})

    def test_import_read_progress_and_reimport(self):
        r = self._import(make_epub())
        self.assertEqual(r.status_code, 201, r.text)
        book = r.json()
        self.assertTrue(book["created"])
        self.assertEqual(book["chapter_count"], 2)
        bid = book["book_id"]
        self.assertEqual([b["book_id"] for b in self.c.get("/api/books").json()["books"]], [bid])
        detail = self.c.get(f"/api/books/{bid}").json()
        self.assertEqual([c["title"] for c in detail["chapters"]], ["Prologue", "Chapter 1: Start"])
        ch = self.c.get(f"/api/books/{bid}/chapters/1").json()
        self.assertEqual(ch["paragraphs"], ["First line.", "Second & last."])
        self.assertEqual(self.c.get(f"/api/books/{bid}/chapters/2").status_code, 404)
        p = self.c.put(f"/api/books/{bid}/progress", json={"chapter": 1, "paragraph": 99}).json()
        self.assertEqual((p["chapter"], p["paragraph"]), (1, 1), "paragraph clamped to the chapter")
        self.assertEqual(self.c.get(f"/api/books/{bid}").json()["progress"]["chapter"], 1)
        again = self._import(make_epub()).json()
        self.assertFalse(again["created"], "same file -> same stored book, not parsed again")
        self.assertEqual(again["progress"]["chapter"], 1, "progress kept on re-import")
        self.assertTrue((books.BOOKS_DIR / bid / "source.epub").exists(), "original kept")

    def test_rejected_uploads_store_nothing(self):
        self.assertEqual(self._import(make_epub(), "t.pdf").status_code, 415)
        self.assertEqual(self._import(b"MZ\x90\x00", "t.epub").status_code, 422)
        self.assertEqual(self._import(make_epub({"OEBPS/x.dll": b"MZ"})).status_code, 422)
        with mock.patch.object(books, "MAX_EPUB_BYTES", 100):
            self.assertEqual(self._import(make_epub()).status_code, 413)
        self.assertFalse(books.BOOKS_DIR.exists() and any(books.BOOKS_DIR.iterdir()))

    def test_ids_are_validated(self):
        for bad in ("../../settings", "x" * 32, "a" * 31):
            self.assertEqual(self.c.get(f"/api/books/{bad}").status_code, 404)
        self.assertEqual(self.c.put("/api/books/" + "a" * 32 + "/progress", json={"chapter": 0}).status_code, 404)

class PastedText(unittest.TestCase):
    def test_chapters_paragraphs_and_language(self):
        text = "My Novel\n\nChapter 1: Dawn\n\nShe woke.\nThe sun rose.\n\nHe said, \"Go.\"\n\nChapter 2: Dusk\n\nNight fell."
        b = books.parse_text(text, "")
        self.assertEqual(b["title"], "My Novel")
        self.assertEqual([c["title"] for c in b["chapters"]], ["Section 1", "Chapter 1: Dawn", "Chapter 2: Dusk"])
        self.assertEqual(b["chapters"][1]["paragraphs"], ["She woke. The sun rose.", "He said, \"Go.\""])
        self.assertEqual(b["language"], "en")

    def test_other_scripts_and_single_line_paragraphs(self):
        zh = books.parse_text("第1章 开始\n他走了。\n她笑了。\n第2章 结束\n完。", "T")
        self.assertEqual([c["title"] for c in zh["chapters"]], ["第1章 开始", "第2章 结束"])
        self.assertEqual(zh["chapters"][0]["paragraphs"], ["他走了。", "她笑了。"], "no blank lines: one line = one paragraph")
        self.assertEqual(zh["language"], "zh")
        self.assertEqual(books.parse_text("제1화 시작\n안녕하세요 여러분 반갑습니다", "")["language"], "ko")
        self.assertEqual(books.parse_text("寒そうだな斉藤……うんさっきまで外を見てたから", "")["language"], "ja")
        self.assertEqual(books.parse_text("अध्याय 1\nवो धीरे-धीरे आगे बढ़ा और दरवाज़ा खोला", "")["language"], "hi")
        with self.assertRaises(books.BookError):
            books.parse_text("   \n  ", "")


class PastedTextApi(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._patch = mock.patch.object(books, "BOOKS_DIR", Path(self._tmp.name) / "books")
        self._patch.start()
        from fastapi.testclient import TestClient
        from backend import main as mm
        self.c = TestClient(mm.app)

    def tearDown(self):
        self._patch.stop()
        self._tmp.cleanup()

    def test_import_text_once_then_reuse(self):
        body = {"text": "Chapter 1\n\nHello there.\n\nChapter 2\n\nBye.", "title": "Pasted"}
        r = self.c.post("/api/books/import-text", json=body)
        self.assertEqual(r.status_code, 201, r.text)
        self.assertTrue(r.json()["created"])
        self.assertEqual(r.json()["chapter_count"], 2)
        self.assertFalse(self.c.post("/api/books/import-text", json=body).json()["created"])
        bid = r.json()["book_id"]
        self.assertEqual(self.c.get(f"/api/books/{bid}/chapters/1").json()["paragraphs"], ["Bye."])
        self.assertEqual(self.c.post("/api/books/import-text", json={"text": "  "}).status_code, 422)


if __name__ == "__main__":
    unittest.main()
