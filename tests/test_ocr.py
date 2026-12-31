"""Real Tesseract OCR tests. Hindi is only claimed if `hin` data exists AND
OCR actually produces Hindi-script output on a real test image."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from backend import ocr, pdf_engine as pe  # noqa: E402

SAMPLES = PROJECT_ROOT / "samples"
SCANNED_EN = SAMPLES / "test_scanned_english.pdf"
SCANNED_HI = SAMPLES / "test_scanned_hindi.pdf"


def _ocr_page(pdf: Path, lang: str) -> str:
    imgs = pe.extract_page_images(pdf, 1)
    text, _, _ = ocr.ocr_embedded_page_images([i.data for i in imgs], lang)
    return text


class TestOcr(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SCANNED_EN.exists() or not SCANNED_HI.exists():
            sys.path.insert(0, str(PROJECT_ROOT / "tests"))
            import make_test_pdfs  # noqa: E402

            make_test_pdfs.main()

    @_testenv.needs_tesseract()
    def test_tesseract_available(self):
        self.assertTrue(ocr.tesseract_available(), "Tesseract not found on this machine")
        ver = ocr.tesseract_version() or ""
        self.assertIn("tesseract", ver.lower())

    @_testenv.needs_tesseract()
    def test_eng_language_data(self):
        self.assertIn("eng", ocr.available_languages())

    @_testenv.needs_tesseract("hin")
    def test_hin_language_data_installed(self):
        self.assertIn(
            "hin", ocr.available_languages(),
            "hin.traineddata not installed in tessdata; Hindi OCR NOT available",
        )

    @_testenv.needs_tesseract()
    def test_english_ocr_real_scanned_page(self):
        text = _ocr_page(SCANNED_EN, "eng")
        low = text.lower()
        self.assertTrue(text.strip(), "OCR produced no text on real scanned English page")
        # Robust keyword check (OCR may have minor noise).
        self.assertTrue(any(k in low for k in ("mangaverse", "scanned", "ocr", "tesseract")),
                        f"OCR text lacks expected keywords: {text!r}")

    @_testenv.needs_tesseract("hin")
    def test_hindi_ocr_real_scanned_page(self):
        """Hindi OCR is claimed only because hin data exists AND output is Hindi script."""
        self.assertIn("hin", ocr.available_languages())
        text = _ocr_page(SCANNED_HI, "hin")
        self.assertTrue(text.strip(), "OCR produced no text on real scanned Hindi page")
        # At least some Devanagari Unicode (U+0900..U+097F) must appear.
        has_devanagari = any("ऀ" <= ch <= "ॿ" for ch in text)
        self.assertTrue(has_devanagari, f"No Devanagari output from Hindi OCR: {text!r}")

    def test_lang_sanitization_blocks_injection(self):
        resolved, notes = ocr.resolve_lang("eng;rm -rf /", ("eng", "hin"))
        self.assertEqual(resolved, "eng")
        self.assertTrue(all(";" not in resolved and " " not in resolved for _ in [0]))
        resolved2, _ = ocr.resolve_lang("hi", ("eng", "hin"))
        self.assertEqual(resolved2, "hin")
        resolved3, _ = ocr.resolve_lang("en", ("eng", "hin"))
        self.assertEqual(resolved3, "eng")

    def test_unknown_lang_dropped_and_fallback(self):
        resolved, notes = ocr.resolve_lang("klingon", ("eng", "hin"))
        self.assertEqual(resolved, "eng")
        self.assertTrue(notes)
        # If hin not installed, never claim hin.
        resolved_hi, _ = ocr.resolve_lang("hin", ("eng",))
        self.assertEqual(resolved_hi, "eng")

    @_testenv.needs_tesseract()
    def test_ocr_image_bytes_english(self):
        imgs = pe.extract_page_images(SCANNED_EN, 1)
        text, resolved, _ = ocr.ocr_image_bytes(imgs[0].data, "eng")
        self.assertEqual(resolved, "eng")
        self.assertTrue(text.strip())

    def test_invalid_image_bytes_raises(self):
        with self.assertRaises(ocr.OcrError):
            ocr.ocr_image_bytes(b"not an image", "eng")


if __name__ == "__main__":
    unittest.main()
