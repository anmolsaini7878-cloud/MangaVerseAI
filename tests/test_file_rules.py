"""Application-wide reading-file rules (Part 11): every import path refuses or
safely skips the same hostile inputs. Isolated temp data dir."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import os
import unittest
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

from backend import main as mm
from backend.config import DATA_DIR, is_real_image

EXE = b"MZ\x90\x00\x03" + b"\x00" * 200
SVG = b"<svg xmlns='http://www.w3.org/2000/svg'><script>alert(1)</script></svg>"


def png(color=(200, 10, 10)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (300, 400), color).save(b, "PNG")
    return b.getvalue()


def zipf(entries, comp=zipfile.ZIP_STORED) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", comp) as z:
        for n, d in entries:
            z.writestr(n, d)
    return b.getvalue()


class FileRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(mm.app)

    def imp(self, files):
        r = self.c.post("/api/library/import?allow_duplicate=true", files=files)
        if r.status_code == 201:
            self.addCleanup(lambda mid=r.json()["manga_id"]: self.c.delete(f"/api/library/{mid}"))
        return r

    def test_signature_helper(self):
        self.assertTrue(is_real_image(png()[:16]))
        self.assertTrue(is_real_image(b"\xff\xd8\xff\xe0" + b"\x00" * 12))
        self.assertTrue(is_real_image(b"II*\x00" + b"\x00" * 12))
        for bad in (EXE, SVG, b"", b"%PDF-1.7", b"hello"):
            self.assertFalse(is_real_image(bad[:16]))

    def test_image_import_refuses_disguised_files(self):
        for name, data in (("p1.png", EXE), ("t.jpg", b"hello" * 50), ("s.png", SVG)):
            r = self.imp([("files", (name, data, "image/png")), ("files", ("ok.png", png(), "image/png"))])
            self.assertEqual(r.status_code, 415, name)
            self.assertIn("not a real image", r.json()["detail"])
        self.assertEqual(self.imp([("files", ("ok.png", png(), "image/png"))]).status_code, 201)

    def test_archive_skips_disguised_and_unsafe_members_keeps_page_order(self):
        z = zipf([("01.png", png((1, 1, 1))), ("02.png", EXE), ("../../evil.png", png()), ("03.png", png((3, 3, 3))),
                  ("run.exe", EXE), ("04.jpg", SVG)])
        r = self.imp([("files", ("c.cbz", z, "application/zip"))])
        self.assertEqual(r.status_code, 201, r.text)
        mid = r.json()["manga_id"]
        self.assertEqual(r.json()["total_pages"], 2)
        pages = sorted(p.name for p in (mm._manga_dir(mid) / "pages").iterdir() if p.name.startswith("page-"))
        self.assertEqual(pages, ["page-0001.png", "page-0002.png"], "page numbers stay continuous")
        self.assertFalse((DATA_DIR / "evil.png").exists())
        self.assertFalse((DATA_DIR.parent / "evil.png").exists())
        for p in (mm._manga_dir(mid) / "pages").iterdir():
            self.assertTrue(is_real_image(p.read_bytes()[:16]) or not p.name.startswith("page-"), p.name)

    def test_archive_of_only_disguised_files_is_refused(self):
        r = self.imp([("files", ("d.cbz", zipf([("1.png", EXE), ("2.png", SVG)]), "application/zip"))])
        self.assertEqual(r.status_code, 422)

    def test_other_rejections_unchanged(self):
        cases = [
            ("a.pdf", EXE, 422), ("b.pdf", b"%PDF-1.7\n" + os.urandom(2000), 422), ("e.pdf", b"", 422),
            ("z.cbz", b"PK\x03\x04garbage" * 10, 422), ("x.exe", EXE, 415), ("x.html", b"<html></html>", 415),
            ("bomb.cbz", zipf([("p.png", png()), ("big.png", b"\x00" * 60_000_000)], zipfile.ZIP_DEFLATED), 422),
            ("n.cbz", zipf([("a.txt", b"hi")]), 422),
        ]
        for name, data, status in cases:
            self.assertEqual(self.imp([("files", (name, data, "application/octet-stream"))]).status_code, status, name)


if __name__ == "__main__":
    unittest.main()
