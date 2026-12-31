"""Large CBZ/ZIP import: streamed from disk, page by page, with disk-space,
zip-slip, zip-bomb and corrupt-member protection, and no leftover files."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import io
import os
import unittest
import zipfile
from collections import namedtuple
from unittest import mock

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from backend import main as main_mod  # noqa: E402
from backend.config import DATA_DIR  # noqa: E402
from backend.library import _manga_dir, library_service  # noqa: E402
from backend.main import app  # noqa: E402


def _jpeg(seed: int, size=(120, 160)) -> bytes:
    img = Image.frombytes("RGB", size, os.urandom(size[0] * size[1] * 3))  # incompressible, like real scans
    b = io.BytesIO(); img.save(b, "JPEG", quality=90); return b.getvalue()


def _zip(members: dict[str, bytes], compression=zipfile.ZIP_STORED) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", compression) as z:
        for name, data in members.items():
            z.writestr(name, data)
    return b.getvalue()


class _ImportCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        self.created: list[str] = []
        self.before = set(p.name for p in (DATA_DIR / "manga").glob("*")) if (DATA_DIR / "manga").exists() else set()

    def tearDown(self):
        for mid in self.created:
            try:
                library_service.delete_manga(mid)
            except Exception:
                pass

    def _import(self, data: bytes, name="book.cbz"):
        r = self.client.post("/api/library/import?allow_duplicate=true", files={"files": (name, data, "application/zip")})
        if r.status_code == 201:
            self.created.append(r.json()["manga_id"])
        return r

    def _new_dirs(self):
        now = set(p.name for p in (DATA_DIR / "manga").glob("*")) if (DATA_DIR / "manga").exists() else set()
        return now - self.before - set(self.created)

class LargeImportTests(_ImportCase):
    def test_archive_over_old_100mb_cap_imports_in_page_order(self):
        # ~130 MB of incompressible pages: was rejected by the old 100 MB cap.
        page = _jpeg(1, (1600, 2200))
        n = max(2, (130 * 2**20) // len(page) + 1)
        members = {f"vol/ch{(i // 50) + 1}/p{i + 1}.jpg": page for i in range(n)}
        data = _zip(members)
        self.assertGreater(len(data), 100 * 2**20)
        r = self._import(data)
        self.assertEqual(r.status_code, 201, r.text[:300])
        mid = r.json()["manga_id"]
        self.assertEqual(r.json()["total_pages"], n)
        pages = sorted((_manga_dir(mid) / "pages").glob("page-*"))
        self.assertEqual(len(pages), n)
        self.assertEqual(pages[0].stat().st_size, len(page))
        self.assertEqual(self._new_dirs(), set(), "no leftover extraction folders")
        self.assertFalse((DATA_DIR / "_import_tmp").exists() and any((DATA_DIR / "_import_tmp").iterdir()))

    def test_natural_page_order(self):
        imgs = {n: _jpeg(n) for n in (1, 2, 10)}
        data = _zip({"p10.jpg": imgs[10], "p2.jpg": imgs[2], "p1.jpg": imgs[1]})
        r = self._import(data)
        self.assertEqual(r.status_code, 201, r.text[:300])
        pages_dir = _manga_dir(r.json()["manga_id"]) / "pages"
        for i, n in enumerate((1, 2, 10), start=1):
            self.assertEqual((pages_dir / f"page-{i:04d}.jpg").read_bytes(), imgs[n])

    def test_zip_slip_members_are_never_written_outside(self):
        data = _zip({"../../evil.jpg": _jpeg(1), "/abs/evil2.jpg": _jpeg(2), "ok.jpg": _jpeg(3)})
        r = self._import(data)
        self.assertEqual(r.status_code, 201, r.text[:300])
        self.assertEqual(r.json()["total_pages"], 1)
        self.assertFalse((DATA_DIR.parent / "evil.jpg").exists())
        self.assertFalse((DATA_DIR / "evil.jpg").exists())

    def test_zip_bomb_ratio_rejected_before_extracting(self):
        data = _zip({"bomb.jpg": b"\0" * (50 * 2**20)}, zipfile.ZIP_DEFLATED)
        r = self._import(data)
        self.assertEqual(r.status_code, 422)
        self.assertIn("compression ratio", r.text)
        self.assertEqual(self._new_dirs(), set())

    def test_insufficient_disk_space_explained_and_nothing_left(self):
        Usage = namedtuple("Usage", "total used free")
        with mock.patch.object(main_mod.shutil, "disk_usage", return_value=Usage(10**12, 10**12, 1024)):
            r = self._import(_zip({"p1.jpg": _jpeg(1)}))
        self.assertEqual(r.status_code, 507)
        d = r.json()["detail"]
        self.assertEqual(d["error"], "insufficient_storage")
        self.assertIn("Not enough free disk space", d["message"])
        self.assertEqual(self._new_dirs(), set())

    def test_corrupt_member_rejected_cleanly(self):
        data = bytearray(_zip({"p1.jpg": _jpeg(1), "p2.jpg": _jpeg(2)}))
        i = data.find(b"\xff\xd8")  # damage the first page's bytes (CRC mismatch)
        data[i + 200:i + 260] = b"\x00" * 60
        r = self._import(bytes(data))
        self.assertEqual(r.status_code, 422, r.text[:300])
        self.assertIn("Corrupt archive member", r.text)
        self.assertEqual(self._new_dirs(), set())

    def test_too_large_is_explained(self):
        with mock.patch.object(main_mod, "MAX_ARCHIVE_IMPORT_BYTES", 1000):
            r = self._import(_zip({"p1.jpg": _jpeg(1)}))
        self.assertEqual(r.status_code, 413)
        self.assertIn("import limit", r.json()["detail"]["message"])


class PdfInZipAndProgressTests(_ImportCase):
    """Books shared as a ZIP holding one PDF, large direct PDFs, progress
    reporting and retries while an import is running."""

    def _pdf(self, n=3):
        from make_test_pdfs import build_text_pdf
        return build_text_pdf([f"Page {i}." for i in range(1, n + 1)], title="Zipped PDF Book")

    def test_zip_holding_one_pdf_imports_as_the_pdf(self):
        data = _zip({"book/a Japanese test book.pdf": self._pdf(4)}, zipfile.ZIP_DEFLATED)
        r = self.client.post("/api/library/import?allow_duplicate=true&import_id=test-zip-pdf-1",
                             files={"files": ("a Japanese test book.zip", data, "application/zip")})
        self.assertEqual(r.status_code, 201, r.text[:300])
        self.created.append(r.json()["manga_id"])
        self.assertEqual(r.json()["total_pages"], 4)
        self.assertEqual(r.json()["format"], "pdf")
        mid = r.json()["manga_id"]
        self.assertEqual(len(list((_manga_dir(mid) / "pages").glob("page-*.jpg"))), 4)
        self.assertTrue((_manga_dir(mid) / "cover.jpg").is_file())
        listed = [m["manga_id"] for m in self.client.get("/api/library").json()]
        self.assertIn(mid, listed, "visible in the library list as soon as the import returns")
        prog = self.client.get("/api/library/import/progress/test-zip-pdf-1").json()
        self.assertEqual(prog["stage"], "done")
        self.assertEqual(prog["manga_id"], mid)

    def test_zip_with_several_pdfs_is_explained(self):
        data = _zip({"a.pdf": self._pdf(1), "b.pdf": self._pdf(1)})
        r = self._import(data)
        self.assertEqual(r.status_code, 422)
        self.assertIn("2 PDF files", r.text)
        self.assertEqual(self._new_dirs(), set())

    def test_zip_with_fake_pdf_is_rejected_cleanly(self):
        r = self._import(_zip({"book.pdf": b"not a pdf at all" * 100}))
        self.assertEqual(r.status_code, 422)
        self.assertIn("PDF inside the ZIP", r.text)
        self.assertEqual(self._new_dirs(), set())

    def test_direct_pdf_keeps_100mb_cap(self):
        # Direct PDF uploads stay capped at 100 MB (only ZIP/CBZ go up to 4 GB).
        pdf = self._pdf(2) + b"\n%" + b"x" * (101 * 2**20) + b"\n"
        r = self.client.post("/api/library/import?allow_duplicate=true",
                             files={"files": ("big.pdf", pdf, "application/pdf")})
        self.assertEqual(r.status_code, 413, r.text[:300])
        self.assertEqual(self._new_dirs(), set())

    def test_failed_import_reports_failed_stage(self):
        r = self.client.post("/api/library/import?import_id=test-fail-0001",
                             files={"files": ("x.cbz", b"PK not really a zip", "application/zip")})
        self.assertEqual(r.status_code, 422)
        prog = self.client.get("/api/library/import/progress/test-fail-0001").json()
        self.assertEqual(prog["stage"], "failed")
        self.assertTrue(prog["message"])

    def test_bad_import_id_rejected(self):
        self.assertEqual(self.client.get("/api/library/import/progress/..%2F..").status_code in (404, 422), True)
        r = self.client.post("/api/library/import?import_id=../../x", files={"files": ("a.cbz", b"x", "application/zip")})
        self.assertEqual(r.status_code, 422)

    def test_retry_while_same_file_is_importing_is_refused(self):
        data = _zip({"p1.jpg": _jpeg(1)})
        from backend.main import _IMPORTS_IN_FLIGHT, _fingerprint_uploads  # noqa: F401
        import hashlib
        fp = hashlib.sha256(b"\x00file\x00" + data).hexdigest()
        _IMPORTS_IN_FLIGHT.add(fp)
        try:
            r = self._import(data)
        finally:
            _IMPORTS_IN_FLIGHT.discard(fp)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["error"], "import_in_progress")
        self.assertEqual(self._new_dirs(), set())


if __name__ == "__main__":
    unittest.main()
