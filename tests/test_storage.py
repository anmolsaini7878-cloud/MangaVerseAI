"""Safe local storage tests."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from backend import storage  # noqa: E402
from backend.config import UPLOAD_DIR, is_within  # noqa: E402

MIN_PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


class TestStorage(unittest.TestCase):
    def test_sanitize_original_filename(self):
        self.assertEqual(storage.sanitize_original_filename(r"C:\evil\..\foo.pdf"), "foo.pdf")
        self.assertEqual(storage.sanitize_original_filename("../../etc/passwd.pdf"), "passwd.pdf")
        self.assertEqual(storage.sanitize_original_filename("a/b/c.pdf"), "c.pdf")
        self.assertEqual(storage.sanitize_original_filename("weird\x00name.pdf"), "weirdname.pdf")
        self.assertEqual(storage.sanitize_original_filename(""), "document.pdf")
        self.assertEqual(storage.sanitize_original_filename(None), "document.pdf")

    def test_only_pdf_extension(self):
        self.assertTrue(storage.looks_like_pdf_name("x.PDF"))
        self.assertFalse(storage.looks_like_pdf_name("x.png"))
        self.assertFalse(storage.looks_like_pdf_name("x.pdf.exe"))
        self.assertFalse(storage.looks_like_pdf_name("xpdf"))

    def test_pdf_magic(self):
        self.assertTrue(storage.has_pdf_magic(MIN_PDF))
        self.assertTrue(storage.has_pdf_magic(b"junk-bytes-before\n%PDF-1.5 hello"))
        self.assertFalse(storage.has_pdf_magic(b"no header here"))
        self.assertFalse(storage.has_pdf_magic(b""))

    def test_invalid_doc_id_rejected(self):
        for bad in ["../x", "..", "a/b", "nothex", "", "ABCDEF", "x" * 32, "g" * 32, "a" * 31]:
            self.assertFalse(storage.is_valid_doc_id(bad), bad)
            with self.assertRaises(storage.StorageError):
                storage.stored_pdf_path(bad)

    def test_is_within_blocks_traversal(self):
        root = UPLOAD_DIR.resolve()
        self.assertTrue(is_within(root, root / "a.pdf"))
        self.assertFalse(is_within(root, root.parent / "evil.pdf"))
        self.assertFalse(is_within(root, Path("C:/Windows/System32/drivers/etc/hosts")))

    def test_store_rejects_non_pdf_and_empty(self):
        with self.assertRaises(storage.StorageError):
            storage.store_pdf("x.pdf", b"not a pdf")
        with self.assertRaises(storage.StorageError):
            storage.store_pdf("x.pdf", b"")
        with self.assertRaises(storage.StorageError):
            storage.store_pdf("x.txt", MIN_PDF)

    def test_store_inside_project_root_only(self):
        stored = storage.store_pdf("../../evil.pdf", MIN_PDF)
        try:
            self.assertTrue(is_within(UPLOAD_DIR.resolve(), stored.stored_path))
            self.assertEqual(stored.original_filename, "evil.pdf")
            # Uploads stay inside the configured upload root (project folder by default).
            # fetch back
            got = storage.get_document(stored.doc_id)
            self.assertEqual(got.original_filename, "evil.pdf")
            self.assertTrue(got.stored_path.is_file())
        finally:
            for p in (stored.stored_path, stored.meta_path):
                p.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
