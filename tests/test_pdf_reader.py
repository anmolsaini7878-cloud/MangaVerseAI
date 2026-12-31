"""End-to-end regression tests for multi-page PDF import + page rendering.

Runs a REAL uvicorn server on its own port, imports a REAL multi-page PDF built
by the project's own PDF writer, and checks the endpoints the Reader uses:

- the stored page count equals the PDF's actual page count (read with pypdf)
- the dashboard listing (/api/library) reports the manga and its real page count
- page 1 and the LAST page return real, decodable images (not placeholders)
- invalid page numbers return a useful 404
- page images were really rasterized onto disk

Only data created by this test is removed afterwards.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import io
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from backend import config as _CFG  # isolated data dir (see tests/__init__.py)
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

import pypdf  # noqa: E402

from make_test_pdfs import build_text_pdf  # noqa: E402

VENV_PY = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
PYTHON = str(VENV_PY) if VENV_PY.exists() else sys.executable
PORT = int(os.environ.get("MANGAVERSE_PDF_TEST_PORT", "8767"))
BASE = f"http://127.0.0.1:{PORT}"
UPLOADS = _CFG.UPLOAD_DIR
MANGA_DIR = _CFG.DATA_DIR / "manga"

PAGE_COUNT = 6  # arbitrary on purpose: the test reads the real value from the PDF


def _multipart(field: str, filename: str, content_type: str, data: bytes) -> tuple[bytes, str]:
    import uuid

    boundary = "----mvpdf" + uuid.uuid4().hex
    crlf = b"\r\n"
    body = (
        b"--" + boundary.encode() + crlf
        + f'Content-Disposition: form-data; name="{field}"; filename="{filename}"'.encode() + crlf
        + f"Content-Type: {content_type}".encode() + crlf + crlf
        + data + crlf
        + b"--" + boundary.encode() + b"--" + crlf
    )
    return body, boundary


def _request(method: str, path: str, data: bytes | None = None, headers: dict | None = None, timeout=120):
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers or {})


def _json(raw: bytes):
    return json.loads(raw.decode("utf-8")) if raw else None


class TestPdfImportAndPageRendering(unittest.TestCase):
    server: subprocess.Popen | None = None
    pdf_path: Path | None = None
    manga_id: str | None = None

    @classmethod
    def setUpClass(cls):
        cls.pdf_path = _CFG.DATA_DIR / "_test_multipage_reader.pdf"
        cls.pdf_path.parent.mkdir(parents=True, exist_ok=True)
        pages = [
            f"MangaVerse multi-page PDF page {i}. This text exists on page {i} only."
            for i in range(1, PAGE_COUNT + 1)
        ]
        cls.pdf_path.write_bytes(build_text_pdf(pages, title="Multi Page Reader Test"))

        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        cls.server = subprocess.Popen(
            [PYTHON, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
            cwd=str(PROJECT_ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        deadline = time.time() + 60
        while time.time() < deadline:
            if cls.server.poll() is not None:
                out = cls.server.stdout.read().decode("utf-8", "replace") if cls.server.stdout else ""
                raise RuntimeError(f"uvicorn exited early:\n{out}")
            try:
                status, _, _ = _request("GET", "/api/health", timeout=5)
                if status == 200:
                    return
            except Exception:
                time.sleep(0.3)
        raise RuntimeError("uvicorn did not become healthy in time")

    @classmethod
    def tearDownClass(cls):
        if cls.manga_id:
            try:
                _request("DELETE", f"/api/library/{cls.manga_id}")
            except Exception:
                pass
            import shutil

            mdir = MANGA_DIR / cls.manga_id
            if mdir.is_dir():
                shutil.rmtree(mdir, ignore_errors=True)
            for suffix in (".pdf", ".json"):
                p = UPLOADS / f"{cls.manga_id}{suffix}"
                try:
                    p.unlink(missing_ok=True)
                except OSError:
                    pass
        if cls.pdf_path and cls.pdf_path.is_file():
            cls.pdf_path.unlink(missing_ok=True)
        if cls.server and cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.server.kill()

    def test_01_import_reports_real_page_count(self):
        assert self.pdf_path is not None
        pdf_bytes = self.pdf_path.read_bytes()

        # Ground truth straight from the PDF file.
        real_count = len(pypdf.PdfReader(io.BytesIO(pdf_bytes)).pages)
        self.assertEqual(real_count, PAGE_COUNT)

        body, boundary = _multipart("files", "multi_page_reader_test.pdf", "application/pdf", pdf_bytes)
        status, raw, _ = _request(
            "POST", "/api/library/import", data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        self.assertEqual(status, 201, raw[:500])
        result = _json(raw)
        type(self).manga_id = result["manga_id"]

        self.assertEqual(result["format"], "pdf")
        self.assertEqual(result["total_pages"], real_count)
        self.assertEqual(len(result["pages"]), real_count)
        self.assertEqual(result["chapters"][0]["page_count"], real_count)

        # Page images must have been rasterized at import time.
        pages_dir = MANGA_DIR / result["manga_id"] / "pages"
        self.assertTrue((pages_dir / "page-0001.jpg").is_file())
        self.assertTrue((pages_dir / f"page-{real_count:04d}.jpg").is_file())

        # Dashboard/listing must show the manga with the real page count.
        status, raw, _ = _request("GET", "/api/library")
        self.assertEqual(status, 200)
        listing = _json(raw)
        item = next((m for m in listing if m["manga_id"] == result["manga_id"]), None)
        self.assertIsNotNone(item, "imported PDF missing from /api/library")
        self.assertEqual(item["total_pages"], real_count)
        self.assertIsNotNone(item["cover_url"])

        # Detail endpoint used by the Reader.
        status, raw, _ = _request("GET", f"/api/library/{result['manga_id']}")
        self.assertEqual(status, 200)
        detail = _json(raw)
        self.assertEqual(detail["total_pages"], real_count)
        self.assertEqual(len(detail["pages"]), real_count)
        self.assertEqual([p["page_number"] for p in detail["pages"]], list(range(1, real_count + 1)))

        # Reader chapter page list uses the same real count.
        chapter_id = detail["chapters"][0]["chapter_id"]
        status, raw, _ = _request("GET", f"/api/library/{result['manga_id']}/chapters/{chapter_id}/pages")
        self.assertEqual(status, 200)
        self.assertEqual(len(_json(raw)), real_count)

    def test_02_page_one_and_last_page_images_render(self):
        self.assertIsNotNone(self.manga_id)
        assert self.manga_id is not None

        from PIL import Image

        for page_number in (1, PAGE_COUNT):
            with self.subTest(page=page_number):
                status, raw, headers = _request(
                    "GET", f"/api/library/{self.manga_id}/pages/{page_number}/image"
                )
                self.assertEqual(status, 200, raw[:300])
                self.assertEqual(headers.get("content-type"), "image/jpeg")
                self.assertGreater(len(raw), 1000)
                self.assertTrue(raw.startswith(b"\xff\xd8\xff"), "not a real JPEG")
                with Image.open(io.BytesIO(raw)) as img:
                    img.load()
                    self.assertGreater(img.width, 100)
                    self.assertGreater(img.height, 100)

    def test_03_invalid_page_numbers_return_useful_errors(self):
        self.assertIsNotNone(self.manga_id)
        assert self.manga_id is not None

        for page_number in (0, PAGE_COUNT + 1, 999):
            with self.subTest(page=page_number):
                status, raw, _ = _request(
                    "GET", f"/api/library/{self.manga_id}/pages/{page_number}/image"
                )
                self.assertEqual(status, 404, raw[:300])
                detail = _json(raw)
                self.assertIn("detail", detail)
                self.assertIn(str(page_number), detail["detail"])

    def test_04_unknown_manga_returns_404(self):
        status, raw, _ = _request("GET", f"/api/library/{'0' * 32}/pages/1/image")
        self.assertEqual(status, 404)
        self.assertEqual(_json(raw)["detail"], "Manga not found")

    def test_05_reading_progress_persists_and_reaches_library(self):
        """Progress saved by the reader must survive and show up in the listing."""
        self.assertIsNotNone(self.manga_id)
        assert self.manga_id is not None

        payload = json.dumps({
            "chapter_id": None,
            "page_number": PAGE_COUNT - 1,
            "percent": 0.0,
            "reading_direction": "ltr",
            "completed": False,
        }).encode("utf-8")
        status, raw, _ = _request(
            "POST", f"/api/progress/{self.manga_id}", data=payload,
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(status, 200, raw[:300])
        saved = _json(raw)
        self.assertEqual(saved["page_number"], PAGE_COUNT - 1)
        # Percent is computed from the real page count when not supplied.
        self.assertAlmostEqual(saved["percent"], round(100.0 * (PAGE_COUNT - 1) / PAGE_COUNT, 2), places=1)

        status, raw, _ = _request("GET", f"/api/progress/{self.manga_id}")
        self.assertEqual(status, 200)
        self.assertEqual(_json(raw)["page_number"], PAGE_COUNT - 1)

        # The library card must reflect that position (it used to always say 0).
        status, raw, _ = _request("GET", "/api/library")
        self.assertEqual(status, 200)
        item = next(m for m in _json(raw) if m["manga_id"] == self.manga_id)
        self.assertEqual(item["current_page"], PAGE_COUNT - 1)
        self.assertGreater(item["progress_percent"], 0)


class TestPdfRendererAvailable(unittest.TestCase):
    def test_renderer_is_real(self):
        """Rasterizing must produce a decodable image or an explicit error."""
        from backend.pdf_engine import PdfEngineError, render_page_image, renderer_available

        available, reason = renderer_available()
        sample = PROJECT_ROOT / "samples" / "test_english_text.pdf"
        if not sample.is_file():
            self.skipTest("sample PDF missing")
        if not available:
            # Honest environment limitation, not a silent pass.
            self.skipTest(f"PDF renderer unavailable: {reason}")

        data, width, height = render_page_image(sample, 1)
        self.assertGreater(len(data), 1000)
        self.assertGreater(width, 100)
        self.assertGreater(height, 100)
        with self.assertRaises(PdfEngineError):
            render_page_image(sample, 99)


if __name__ == "__main__":
    unittest.main()
