"""Accessibility-only PDF text (owner decision 2026-12-12).

Bit 5 (EXTRACT, copy) and bit 10 (EXTRACT_TEXT_AND_GRAPHICS, accessibility)
are separate: copy permission is never read as accessibility permission and
vice versa. Encrypted samples are made here with pypdf for each security
handler revision; only an empty user password is ever tried."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from pypdf.constants import UserAccessPermissions as U

from backend import book_translation as bt
from backend import books
from backend import content_classifier as cc
from backend import main as mm
from backend import pdf_access
from backend import universal_import as ui  # noqa: F401

from fixtures_reading import novel_pages, novel_pdf  # noqa: E402

BASE = U.PRINT | U.MODIFY | U.ADD_OR_MODIFY | U.FILL_FORM_FIELDS | U.ASSEMBLE_DOC | U.PRINT_TO_REPRESENTATION
ACCESS_ONLY = BASE | U.EXTRACT_TEXT_AND_GRAPHICS   # copy forbidden, accessibility allowed
NOTHING = BASE                                     # neither
COPY_ONLY = BASE | U.EXTRACT                       # copy allowed, accessibility bit clear


def full_pages() -> list[list[str]]:
    """Pages filled top to bottom, like a printed book."""
    return [p + p[:12] + p[:10] for p in novel_pages()]


def protected(flags: int, algorithm: str = "RC4-128", user_password: str = "", pages=None) -> bytes:
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(novel_pdf(pages or novel_pages()))))
    w.encrypt(user_password=user_password, owner_password="owner-only-secret", permissions_flag=flags,
              algorithm=algorithm)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def access(data: bytes) -> str:
    return pdf_access.text_access(PdfReader(io.BytesIO(data)))


class Permission(unittest.TestCase):
    def test_flags_read_separately_for_each_revision(self):
        self.assertEqual(access(novel_pdf(novel_pages())), pdf_access.OPEN)
        for alg in ("RC4-128", "AES-128", "AES-256"):  # revisions 3, 4, 6
            with self.subTest(alg=alg):
                self.assertEqual(access(protected(ACCESS_ONLY, alg)), pdf_access.ACCESSIBILITY)
                self.assertEqual(access(protected(NOTHING, alg)), pdf_access.NONE)
                self.assertEqual(access(protected(COPY_ONLY, alg)), pdf_access.COPY)

    def test_copy_bit_is_not_accessibility_bit(self):
        r = PdfReader(io.BytesIO(protected(ACCESS_ONLY)))
        r.decrypt("")
        perms = int(r.user_access_permissions)
        self.assertFalse(perms & U.EXTRACT, "sample really forbids copying")
        self.assertTrue(perms & U.EXTRACT_TEXT_AND_GRAPHICS)

    def test_revision_2_has_no_accessibility_bit(self):
        r = PdfReader(io.BytesIO(protected(ACCESS_ONLY, "RC4-40")))
        r.decrypt("")
        self.assertEqual(r._encryption.revision, 2)  # noqa: SLF001
        self.assertEqual(access(protected(ACCESS_ONLY, "RC4-40")), pdf_access.NONE)

    def test_password_pdf_stays_locked(self):
        self.assertEqual(access(protected(ACCESS_ONLY, user_password="reader-pw")), pdf_access.LOCKED)

    def test_tampered_aes256_permissions_not_trusted(self):
        r = PdfReader(io.BytesIO(protected(ACCESS_ONLY, "AES-256")))
        with mock.patch.object(type(r), "are_permissions_valid", new_callable=mock.PropertyMock, return_value=False):
            self.assertEqual(pdf_access.text_access(r), pdf_access.NONE)


class Classifier(unittest.TestCase):
    def test_allowed_reads_text(self):
        c = cc.classify(cc.facts_from_pdf(io.BytesIO(protected(ACCESS_ONLY))))
        sig = [e["signal"] for e in c["evidence"]]
        self.assertEqual(c["reader"], "books")
        self.assertIn("text_layer", sig)
        self.assertIn("accessibility_text", sig)

    def test_prohibited_reads_no_text(self):
        f = cc.facts_from_pdf(io.BytesIO(protected(NOTHING)))
        self.assertEqual((f.text, f.text_chars_per_page), ("", []))
        sig = [e["signal"] for e in cc.classify(f)["evidence"]]
        self.assertIn("protected_pdf", sig)
        self.assertNotIn("text_layer", sig)


class Api(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._p = mock.patch.object(books, "BOOKS_DIR", Path(self._tmp.name) / "books")
        self._p.start()
        self.c = TestClient(mm.app)

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def post(self, data):
        r = self.c.post("/api/import", files=[("files", ("restricted.pdf", data, "application/pdf"))])
        if r.status_code == 201 and r.json()["reader"] == "manga":
            self.addCleanup(lambda mid=r.json()["id"]: self.c.delete(f"/api/library/{mid}"))
        return r

    def test_accessibility_allowed_opens_in_books_marked_and_stays_local(self):
        r = self.post(protected(ACCESS_ONLY))
        self.assertEqual(r.status_code, 201, r.text)
        j = r.json()
        self.assertEqual((j["reader"], j["accessibility_only"]), ("books", True))
        book = self.c.get(f"/api/books/{j['id']}").json()
        self.assertTrue(book["accessibility_only"])
        self.assertIn("Chapter 1: Rain", [c["title"] for c in book["chapters"]])
        listed = [b for b in self.c.get("/api/books").json()["books"] if b["book_id"] == j["id"]]
        self.assertTrue(listed[0]["accessibility_only"])
        with mock.patch.object(bt, "_call", side_effect=AssertionError("text must not be sent")) as g:
            t = self.c.post(f"/api/books/{j['id']}/chapters/0/translate", json={"target": "hi"}).json()
        g.assert_not_called()
        self.assertEqual((t["ok"], t["error_code"]), (False, "accessibility_only"))

    def test_accessibility_prohibited_keeps_page_and_ocr_workflow(self):
        r = self.post(protected(NOTHING, pages=full_pages()))
        self.assertEqual(r.status_code, 201, r.text)
        j = r.json()
        self.assertEqual(j["reader"], "manga")
        self.assertEqual(j["classification"]["kind_label"], "Protected text book")
        self.assertFalse(j.get("other_reader_available"), "no Books view offered for forbidden text")
        s = self.c.post("/api/import/switch", json={"kind": "manga", "item_id": j["id"]})
        self.assertGreaterEqual(s.status_code, 400, "switching cannot pull the text out")
        self.assertFalse((Path(self._tmp.name) / "books").exists() and any((Path(self._tmp.name) / "books").iterdir()))

    def test_copy_permitted_book_is_not_marked(self):
        j = self.post(protected(COPY_ONLY)).json()
        self.assertEqual((j["reader"], j["accessibility_only"]), ("books", False))
        open_pdf = self.post(novel_pdf(novel_pages())).json()
        self.assertFalse(open_pdf["accessibility_only"])


if __name__ == "__main__":
    unittest.main()
