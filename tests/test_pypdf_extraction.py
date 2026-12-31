"""Real pypdf extraction tests against real PDFs generated in samples/."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from backend import config as _CFG  # isolated data dir (see tests/__init__.py)

from backend import pdf_engine as pe  # noqa: E402

SAMPLES = PROJECT_ROOT / "samples"
ENGLISH = SAMPLES / "test_english_text.pdf"
SCANNED = SAMPLES / "test_scanned_english.pdf"


class TestPypdfExtraction(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Generate real test PDFs if missing.
        if not ENGLISH.exists() or not SCANNED.exists():
            sys.path.insert(0, str(PROJECT_ROOT / "tests"))
            import make_test_pdfs  # noqa: E402

            make_test_pdfs.main()

    def test_page_count(self):
        self.assertEqual(pe.page_count(ENGLISH), 2)

    def test_page_wise_extraction(self):
        p1 = pe.extract_page_text(ENGLISH, 1)
        p2 = pe.extract_page_text(ENGLISH, 2)
        self.assertIn("test page one", p1)
        self.assertIn("Page two", p2)
        self.assertNotIn("Page two", p1)  # page-wise, not whole-doc dump

    def test_extract_all_text(self):
        pages = pe.extract_all_text(ENGLISH)
        self.assertEqual(len(pages), 2)
        self.assertIn("test page one", pages[0])

    def test_metadata(self):
        m = pe.metadata(ENGLISH)
        self.assertEqual(m["page_count"], 2)
        self.assertEqual(m["title"], "MangaVerse English Test")
        self.assertEqual(m["author"], "MangaVerse QA")
        self.assertFalse(m["encrypted"])
        self.assertEqual(len(m["pages"]), 2)
        self.assertAlmostEqual(m["pages"][0]["width"], 612.0)

    def test_page_out_of_range(self):
        with self.assertRaises(pe.PdfEngineError):
            pe.extract_page_text(ENGLISH, 3)
        with self.assertRaises(pe.PdfEngineError):
            pe.extract_page_text(ENGLISH, 0)

    def test_invalid_pdf_rejected(self):
        with tempfile.TemporaryDirectory(dir=_CFG.DATA_DIR) as td:
            bad = Path(td) / "not.pdf"
            bad.write_bytes(b"this is not a pdf at all")
            with self.assertRaises(pe.PdfEngineError):
                pe.open_reader(bad)
            with self.assertRaises(pe.PdfEngineError):
                pe.page_count(bad)

    def test_missing_file(self):
        with self.assertRaises(pe.PdfEngineError):
            pe.open_reader(_CFG.DATA_DIR / "nope.pdf")

    def test_scanned_has_no_text_but_has_embedded_image(self):
        self.assertEqual(pe.extract_page_text(SCANNED, 1).strip(), "")
        imgs = pe.extract_page_images(SCANNED, 1)
        self.assertGreaterEqual(len(imgs), 1)
        self.assertGreater(len(imgs[0].data), 0)

    def test_pypdf_version_reported(self):
        self.assertTrue(pe.pypdf_version())
        self.assertNotEqual(pe.pypdf_version(), "unknown")


if __name__ == "__main__":
    unittest.main()
