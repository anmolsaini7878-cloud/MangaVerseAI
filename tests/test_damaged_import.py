"""A cut-off page picture is named at the import (23 Dec 2026)."""
from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _testenv  # noqa: F401  (isolates data; must be first)
from PIL import Image
from backend import universal_import as ui


def picture(fmt: str) -> bytes:
    im = Image.effect_noise((160, 200), 80).convert("RGB")
    out = io.BytesIO()
    im.save(out, fmt)
    return out.getvalue()


class TestDamagedPages(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def check(self, data: bytes) -> bool:
        p = self.dir / "page-0001.bin"
        p.write_bytes(data)
        return ui._incomplete(p)

    def test_whole_pictures_pass_and_cut_ones_do_not(self) -> None:
        for fmt in ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF"):
            with self.subTest(fmt):
                data = picture(fmt)
                self.assertFalse(self.check(data))
                self.assertTrue(self.check(data[: len(data) // 2]))

    def test_extra_bytes_after_the_picture_are_not_damage(self) -> None:
        for fmt in ("JPEG", "PNG", "WEBP"):
            with self.subTest(fmt):
                self.assertFalse(self.check(picture(fmt) + b"\0" * 5000))

    def test_a_whole_picture_is_not_decoded(self) -> None:
        with mock.patch("PIL.Image.open", side_effect=AssertionError("decoded")):
            for fmt in ("JPEG", "PNG", "WEBP"):
                self.assertFalse(self.check(picture(fmt)))

    def test_pages_are_named_by_number(self) -> None:
        pages = self.dir / "m" / "pages"
        pages.mkdir(parents=True)
        good = picture("PNG")
        for n, data in ((1, good), (2, good[:300]), (3, good)):
            (pages / f"page-{n:04d}.png").write_bytes(data)
        with mock.patch("backend.main._manga_dir", return_value=self.dir / "m"):
            self.assertEqual(ui._damaged_pages("m"), [2])

    @_testenv.needs_tesseract()
    def test_reading_a_cut_off_page_says_so(self) -> None:
        # Its automatic OCR answered with a bare 500 "Internal Server Error" (30 Dec).
        from fastapi.testclient import TestClient
        from backend.main import app
        good, client = picture("PNG"), TestClient(app)
        r = client.post("/api/library/import", files={"files": ("cut.png", good[: len(good) // 3])})
        self.assertEqual(r.status_code, 201, r.text)
        for query in ("", "?lang=eng&exact=true"):
            with self.subTest(query):
                r2 = client.post(f"/api/library/{r.json()['manga_id']}/pages/1/ocr{query}")
                self.assertEqual(r2.status_code, 422, r2.text)
                self.assertIn("cut off or damaged", r2.json()["detail"])

    def test_a_file_that_cannot_be_opened_is_explained_in_plain_words(self) -> None:
        # It said "Stream has ended unexpectedly" and "File has not been decrypted" (30 Dec).
        from pypdf import PdfWriter
        from fastapi.testclient import TestClient
        from backend.main import app
        w, out = PdfWriter(), io.BytesIO()
        w.add_blank_page(300, 400)
        w.encrypt(user_password="test-only", owner_password="test-owner", algorithm="AES-256")
        w.write(out)
        locked = out.getvalue()
        for name, data, word in (("a.cbz", b"PK\x03\x04 cut", "damaged"), ("b.pdf", b"%PDF-1.7\ncut", "damaged"), ("c.pdf", locked, "password")):
            for path in ("/api/import", "/api/library/import"):
                with self.subTest(name=name, path=path):
                    r = TestClient(app).post(path, files={"files": (name, data)})
                    self.assertEqual(r.status_code, 422, r.text)
                    self.assertIn(word, r.json()["detail"])
                    self.assertIn("Nothing was imported", r.json()["detail"])
                    self.assertNotRegex(r.json()["detail"], "pypdf|zip file|Stream|decrypted")


if __name__ == "__main__":
    unittest.main()
