"""Backend import tests (no PyMuPDF / fitz anywhere)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import importlib
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


class TestBackendImports(unittest.TestCase):
    def test_import_backend_modules(self):
        for mod in [
            "backend", "backend.config", "backend.storage", "backend.pdf_engine",
            "backend.ocr", "backend.models", "backend.story_engine", "backend.main",
        ]:
            m = importlib.import_module(mod)
            self.assertIsNotNone(m)

    def test_fastapi_app_object(self):
        main = importlib.import_module("backend.main")
        self.assertTrue(hasattr(main.app, "routes"))
        paths = {r.path for r in main.app.routes}
        self.assertIn("/api/health", paths)
        self.assertIn("/api/pdfs/upload", paths)
        self.assertIn("/api/ocr", paths)

    def test_no_pymupdf_dependency(self):
        src = (PROJECT_ROOT / "backend").rglob("*.py")
        for f in src:
            text = f.read_text(encoding="utf-8")
            self.assertNotIn("import fitz", text, str(f))
            self.assertNotIn("import pymupdf", text, str(f))
            self.assertNotIn("from pymupdf", text, str(f))
            self.assertNotIn("from fitz", text, str(f))
        # requirements must not require PyMuPDF (comments may mention it honestly)
        req = (PROJECT_ROOT / "backend" / "requirements.txt").read_text(encoding="utf-8").lower()
        for line in req.splitlines():
            stmt = line.split("#", 1)[0].strip()  # drop comments
            if not stmt:
                continue
            pkg = stmt.split("=", 1)[0].split(">", 1)[0].split("<", 1)[0].split("[", 1)[0].strip()
            self.assertNotEqual(pkg, "pymupdf", stmt)
            self.assertFalse(pkg.startswith("pymupdf"), stmt)


if __name__ == "__main__":
    unittest.main()
