"""A CBZ/ZIP with an entry Python cannot extract must fail cleanly.

Review finding, reproduced (audit 2026-12-14): an encrypted entry
(RuntimeError) or a Deflate64 entry (NotImplementedError - Windows
"Send to > Compressed folder" uses it for large files) was not caught: the
import answered a raw 500 and left the pages extracted so far in data/manga.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import os
import struct
import unittest
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

from backend.config import MANGA_DIR
from backend.library import library_service
from backend.main import app


def _png() -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (60, 80), "white").save(b, "PNG")
    return b.getvalue()


def _cbz(patch_second) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_STORED) as z:
        for i in range(3):
            z.writestr(f"p{i + 1:02d}.png", _png())
    data = bytearray(b.getvalue())
    central = [i for i in range(len(data)) if data[i:i + 4] == b"PK\x01\x02"]
    patch_second(data, central[1])
    return bytes(data)


def _deflate64(data, at):
    struct.pack_into("<H", data, at + 10, 9)  # compression method 9 = Deflate64


def _encrypted(data, at):
    flags = struct.unpack_from("<H", data, at + 8)[0]
    struct.pack_into("<H", data, at + 8, flags | 0x1)  # "encrypted" flag


class UnreadableArchiveMember(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app, raise_server_exceptions=False)

    def _import(self, data):
        before = set(os.listdir(MANGA_DIR)) if MANGA_DIR.exists() else set()
        n = len(library_service.list_manga())
        r = self.c.post("/api/library/import", files=[("files", ("x.cbz", data, "application/zip"))])
        after = set(os.listdir(MANGA_DIR)) if MANGA_DIR.exists() else set()
        self.assertEqual(after - before, set(), "pages extracted before the failure were left on disk")
        self.assertEqual(len(library_service.list_manga()), n, "a library entry was created")
        return r

    def test_deflate64_entry(self):
        r = self._import(_cbz(_deflate64))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("compression method", r.json()["detail"])

    def test_password_protected_entry(self):
        r = self._import(_cbz(_encrypted))
        self.assertEqual(r.status_code, 422, r.text)
        self.assertIn("password-protected", r.json()["detail"])


if __name__ == "__main__":
    unittest.main()
