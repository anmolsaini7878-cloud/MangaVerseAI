"""Regression tests for the single page-image pipeline used by reader + AI.

These run against REAL PDFs rendered by pypdfium2 (no mocks of the renderer) and
cover the failure modes that produced blank interior pages and the assistant's
"page image could not be rendered" message:

* a catalogue page count that is stale/short (e.g. 1 for a 30-page volume),
* a page image the reader never rasterized,
* a truncated/corrupt cached page image,
* out-of-range page numbers,
* a missing stored PDF.

Only files created by the test are removed afterwards.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import io
import shutil
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(PROJECT_ROOT / "tests"))

import pypdf  # noqa: E402
from PIL import Image  # noqa: E402

from make_test_pdfs import build_text_pdf  # noqa: E402

from backend.library import MANGA_DIR  # noqa: E402
from backend.page_images import (  # noqa: E402
    PageImageError,
    effective_page_count,
    ensure_page_image,
    page_image_for_ai,
    validate_page_file,
)
from backend.pdf_engine import renderer_available  # noqa: E402


def _entry(manga_id: str, pdf_path: Path, page_count: int):
    return SimpleNamespace(
        manga_id=manga_id,
        source_type="pdf",
        stored_path=str(pdf_path),
        page_count=page_count,
        meta={},
    )


@unittest.skipUnless(renderer_available()[0], "local PDF renderer unavailable")
class TestPageImages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="mv-pages-"))
        cls.pdf_path = cls.tmp / "multi.pdf"
        cls.pdf_path.write_bytes(
            build_text_pdf([f"Page {n} of the pipeline test." for n in range(1, 5)], title="Page Pipeline Test")
        )
        with cls.pdf_path.open("rb") as f:
            cls.real_count = len(pypdf.PdfReader(f).pages)
        cls.real_count = max(cls.real_count, 4)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def setUp(self):
        self.manga_id = uuid.uuid4().hex
        self.manga_dir = MANGA_DIR / self.manga_id
        shutil.rmtree(self.manga_dir, ignore_errors=True)

    def tearDown(self):
        shutil.rmtree(self.manga_dir, ignore_errors=True)

    # -- page count ---------------------------------------------------------
    def test_stale_page_count_is_healed_from_the_pdf(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=1)
        self.assertEqual(effective_page_count(entry), self.real_count)
        self.assertEqual(entry.page_count, self.real_count)

    def test_unknown_page_count_is_healed_from_the_pdf(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=0)
        self.assertEqual(effective_page_count(entry), self.real_count)

    def test_overstated_page_count_is_healed_from_the_pdf(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=self.real_count + 7)
        self.assertEqual(effective_page_count(entry), self.real_count)

    # -- image production ---------------------------------------------------
    def test_interior_page_is_rendered_and_cached(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=1)  # stale count
        path = ensure_page_image(entry, 3)
        self.assertTrue(path.is_file())
        ok, width, height = validate_page_file(path)
        self.assertTrue(ok, "rendered page is not a decodable image")
        self.assertGreater(width, 100)
        self.assertGreater(height, 100)
        with Image.open(path) as im:
            shades = im.convert("L").getcolors(maxcolors=256) or []
            self.assertGreater(len(shades), 8, "page looks blank")

    def test_cached_page_is_reused_without_rerendering(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=self.real_count)
        first = ensure_page_image(entry, 2)
        mtime = first.stat().st_mtime_ns
        size = first.stat().st_size
        second = ensure_page_image(entry, 2)
        self.assertEqual(first, second)
        self.assertEqual(second.stat().st_mtime_ns, mtime)
        self.assertEqual(second.stat().st_size, size)

    def test_corrupt_cached_page_is_regenerated(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=self.real_count)
        target = MANGA_DIR / self.manga_id / "pages" / "page-0004.jpg"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 4096)  # truncated rubbish
        self.assertFalse(validate_page_file(target)[0])

        path = ensure_page_image(entry, 4)
        self.assertEqual(path, target)
        ok, width, height = validate_page_file(path)
        self.assertTrue(ok)
        self.assertGreater(width, 100)
        self.assertGreater(height, 100)

    def test_tiny_cached_page_is_regenerated(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=self.real_count)
        target = MANGA_DIR / self.manga_id / "pages" / "page-0001.jpg"
        target.parent.mkdir(parents=True, exist_ok=True)
        buf = io.BytesIO()
        Image.new("RGB", (4, 4), (255, 255, 255)).save(buf, "JPEG")
        target.write_bytes(buf.getvalue())

        ensure_page_image(entry, 1)
        ok, width, height = validate_page_file(target)
        self.assertTrue(ok)
        self.assertGreater(width, 100)
        self.assertGreater(height, 100)

    def test_page_image_for_ai_matches_the_reader_cache(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=self.real_count)
        reader_path = ensure_page_image(entry, 2)
        res = page_image_for_ai(entry, 2)
        self.assertTrue(res["ok"], res.get("error"))
        self.assertEqual(res["path"], str(reader_path))
        self.assertEqual(res["bytes"], reader_path.read_bytes())
        self.assertEqual(res["mime_type"], "image/jpeg")
        self.assertGreater(res["width"], 100)
        self.assertGreater(res["height"], 100)

    def test_concurrent_renders_all_produce_real_pages(self):
        """PDFium is not thread-safe: parallel page requests must not blank out."""
        import concurrent.futures

        entry = _entry(self.manga_id, self.pdf_path, page_count=self.real_count)
        wanted = list(range(1, self.real_count + 1)) * 2  # 8 renders, 4 pages
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            paths = list(pool.map(lambda n: ensure_page_image(entry, n), wanted))
        seen = set()
        for path in paths:
            ok, width, height = validate_page_file(path)
            self.assertTrue(ok, f"{path.name} is unreadable after a concurrent render")
            self.assertGreater(width, 100)
            self.assertGreater(height, 100)
            seen.add(path.name)
        self.assertEqual(len(seen), self.real_count)

    def test_windows_replace_refused_while_other_render_holds_the_page(self):
        """WinError 5 race: the page another request just finished is used."""
        from unittest import mock

        entry = _entry(self.manga_id, self.pdf_path, page_count=self.real_count)
        first = ensure_page_image(entry, 1)  # the "other request" finished first
        first.unlink()  # force a new render below...
        def refuse(self_, target):
            # ...but the other request's copy lands just before ours.
            Path(target).write_bytes(Path(self_).read_bytes())
            raise PermissionError(5, "Access is denied")

        with mock.patch.object(Path, "replace", refuse):
            path = ensure_page_image(entry, 1)
        ok, w, h = validate_page_file(path)
        self.assertTrue(ok and w > 100 and h > 100)
        self.assertEqual(list(path.parent.glob("*.tmp")), [], "no temp files left behind")

    def test_replace_refused_without_a_valid_page_still_fails_honestly(self):
        from unittest import mock

        entry = _entry(self.manga_id, self.pdf_path, page_count=self.real_count)
        target = ensure_page_image(entry, 2)
        target.unlink()

        def refuse(self_, t):
            raise PermissionError(5, "Access is denied")

        with mock.patch.object(Path, "replace", refuse), self.assertRaises(PageImageError) as ctx:
            ensure_page_image(entry, 2)
        self.assertEqual(ctx.exception.status, 500)

    # -- honest failures ----------------------------------------------------
    def test_page_beyond_the_document_is_a_clear_404(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=1)
        with self.assertRaises(PageImageError) as ctx:
            ensure_page_image(entry, self.real_count + 5)
        self.assertEqual(ctx.exception.status, 404)
        self.assertIn(str(self.real_count), str(ctx.exception))

    def test_page_zero_is_rejected(self):
        entry = _entry(self.manga_id, self.pdf_path, page_count=self.real_count)
        with self.assertRaises(PageImageError) as ctx:
            ensure_page_image(entry, 0)
        self.assertEqual(ctx.exception.status, 404)

    def test_missing_pdf_reports_the_missing_file(self):
        entry = _entry(self.manga_id, self.tmp / "gone.pdf", page_count=3)
        with self.assertRaises(PageImageError) as ctx:
            ensure_page_image(entry, 1)
        self.assertEqual(ctx.exception.status, 410)
        self.assertIn("gone.pdf", str(ctx.exception))

    def test_ai_resolution_reports_a_reason_instead_of_none(self):
        entry = _entry(self.manga_id, self.tmp / "gone.pdf", page_count=3)
        res = page_image_for_ai(entry, 2)
        self.assertFalse(res["ok"])
        self.assertTrue(res["error"])


if __name__ == "__main__":
    unittest.main()
