"""Slow work in `async` routes must not freeze the whole server.

Audit 2026-12-14: EPUB import, OCR upload, PDF upload and backup import were
`async def` routes that called slow synchronous code directly, so they ran ON
the event loop. Measured: /api/health waited 2.8 s during a 655 KB EPUB import
and 1.6 s during one OCR upload; Mithi voice clips and progress saves of a
reader in another tab waited the same way.

Each slow step is replaced by a 0.6 s time.sleep (deterministic), and a 10 ms
ticker on the event loop records the longest stall while the request runs.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import io
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import httpx
from PIL import Image

from backend import books, main, routes_v2

SLOW = 0.6
LIMIT = 0.25  # an event-loop stall longer than this means the slow step ran on the loop


def _slow(result):
    def f(*_a, **_k):
        time.sleep(SLOW)
        return result
    return f


async def _longest_stall(make_request) -> tuple[float, int]:
    stop, gaps = asyncio.Event(), []

    async def ticker():
        last = time.perf_counter()
        while not stop.is_set():
            await asyncio.sleep(0.01)
            now = time.perf_counter()
            gaps.append(now - last)
            last = now

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://127.0.0.1") as c:
        t = asyncio.create_task(ticker())
        r = await make_request(c)
        stop.set()
        await t
    return max(gaps), r.status_code


def _png() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(b, "PNG")
    return b.getvalue()


class EventLoopStaysFree(unittest.TestCase):
    def check(self, make_request, ok_status):
        stall, status = asyncio.run(_longest_stall(make_request))
        self.assertEqual(status, ok_status)
        self.assertLess(stall, LIMIT, f"event loop froze for {stall * 1000:.0f} ms during the request")

    def test_epub_import(self):
        with mock.patch.object(books, "store_epub", _slow(({"id": "x", "title": "t"}, True))):
            self.check(lambda c: c.post("/api/books/import", files={"file": ("b.epub", b"PK", "application/epub+zip")}), 201)

    def test_ocr_upload(self):
        with mock.patch.object(main, "tesseract_available", lambda: True), \
             mock.patch.object(main, "ocr_image_bytes", _slow(("text", "eng", []))):
            self.check(lambda c: c.post("/api/ocr?lang=eng", files={"file": ("p.png", _png(), "image/png")}), 200)

    def test_pdf_upload(self):
        stored = SimpleNamespace(doc_id="d1", original_filename="a.pdf", size_bytes=3,
                                 stored_path=None, meta_path=None)
        stored.stored_path = mock.MagicMock(name="stored_path")
        stored.stored_path.name = "a.pdf"
        with mock.patch.object(main, "store_pdf", _slow(stored)), \
             mock.patch.object(main, "page_count", _slow(1)), \
             mock.patch.object(main, "pdf_metadata", _slow({})):
            self.check(lambda c: c.post("/api/pdfs/upload", files={"file": ("a.pdf", b"%PDF", "application/pdf")}), 201)

    def test_backup_import(self):
        with mock.patch.object(routes_v2.backup_mod, "import_backup", _slow({"dry_run": True})):
            self.check(lambda c: c.post("/api/backup/import?dry_run=true", content=b"{}"), 200)


if __name__ == "__main__":
    unittest.main()
