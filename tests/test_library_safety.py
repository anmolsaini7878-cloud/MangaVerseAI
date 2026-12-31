"""Library safety features: duplicate import detection, Recently deleted
(trash + restore), cover from page, and host-only permanent delete.

Runs against the isolated temp data dir (tests/_testenv.py) through the real
FastAPI app; no network, no AI.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import io
import sys
import unittest
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from backend import lan, trash, user_data  # noqa: E402
from backend.library import _manga_dir, library_service  # noqa: E402
from backend.main import app  # noqa: E402
from backend.progress import PROGRESS_DIR  # noqa: E402


def _cbz(colors: list[tuple[int, int, int]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for i, c in enumerate(colors, start=1):
            out = io.BytesIO()
            Image.new("RGB", (300, 420), c).save(out, "PNG")
            z.writestr(f"p{i:02d}.png", out.getvalue())
    return buf.getvalue()


class LibrarySafetyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        self.created: list[str] = []

    def tearDown(self):
        for mid in self.created:
            if library_service.get(mid):
                self.client.delete(f"/api/library/{mid}?permanent=true")
            try:
                trash.purge(mid)
            except trash.TrashError:
                pass

    def _import(self, data: bytes, name="book.cbz", allow=False):
        url = "/api/library/import" + ("?allow_duplicate=true" if allow else "")
        r = self.client.post(url, files={"files": (name, data, "application/zip")})
        if r.status_code == 201:
            self.created.append(r.json()["manga_id"])
        return r

    # ---------------------------------------------------------- duplicates
    def test_same_file_twice_is_reported_not_imported(self):
        data = _cbz([(255, 0, 0), (0, 255, 0)])
        first = self._import(data)
        self.assertEqual(first.status_code, 201)
        before = len(library_service.list_manga())
        again = self._import(data, name="renamed copy.cbz")  # name does not matter
        self.assertEqual(again.status_code, 409)
        d = again.json()["detail"]
        self.assertEqual(d["error"], "duplicate")
        self.assertEqual(d["duplicate_of"], first.json()["manga_id"])
        self.assertEqual(len(library_service.list_manga()), before)  # nothing imported

    def test_duplicate_can_be_imported_on_purpose(self):
        data = _cbz([(1, 2, 3)])
        a = self._import(data)
        b = self._import(data, allow=True)
        self.assertEqual((a.status_code, b.status_code), (201, 201))
        self.assertNotEqual(a.json()["manga_id"], b.json()["manga_id"])

    def test_different_file_is_not_a_duplicate(self):
        self.assertEqual(self._import(_cbz([(10, 10, 10)])).status_code, 201)
        self.assertEqual(self._import(_cbz([(20, 20, 20)])).status_code, 201)

    # ---------------------------------------------------------- trash
    def test_delete_moves_to_trash_and_restore_brings_everything_back(self):
        mid = self._import(_cbz([(5, 5, 5), (6, 6, 6), (7, 7, 7)])).json()["manga_id"]
        self.assertEqual(self.client.post(f"/api/progress/{mid}", json={"manga_id": mid, "page_number": 2, "percent": 66.0}).status_code, 200)
        user_data.add_bookmark(mid, 2, "keep me")
        pages_dir = _manga_dir(mid) / "pages"
        n_pages = len(list(pages_dir.iterdir()))

        self.assertEqual(self.client.delete(f"/api/library/{mid}").status_code, 204)
        self.assertIsNone(library_service.get(mid))
        self.assertFalse(_manga_dir(mid).exists())
        listed = self.client.get("/api/trash").json()
        self.assertIn(mid, [x["manga_id"] for x in listed])
        # The same book can be imported again while its old copy is in the trash.
        self.assertEqual(self.client.get(f"/api/library/{mid}").status_code, 404)

        r = self.client.post(f"/api/trash/{mid}/restore")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIsNotNone(library_service.get(mid))
        self.assertEqual(len(list(pages_dir.iterdir())), n_pages)
        self.assertTrue((PROGRESS_DIR / f"{mid}.json").is_file())
        self.assertEqual(user_data.get_book(mid)["bookmarks"][0]["label"], "keep me")
        self.assertNotIn(mid, [x["manga_id"] for x in self.client.get("/api/trash").json()])
        self.assertEqual(self.client.get(f"/api/library/{mid}/pages/1/image").status_code, 200)

    def test_delete_forever_from_trash(self):
        mid = self._import(_cbz([(9, 9, 9)])).json()["manga_id"]
        self.client.delete(f"/api/library/{mid}")
        self.assertEqual(self.client.delete(f"/api/trash/{mid}").status_code, 200)
        self.assertEqual(self.client.post(f"/api/trash/{mid}/restore").status_code, 409)
        self.assertEqual(self.client.delete(f"/api/trash/{mid}").status_code, 404)

    def test_trash_rejects_bad_ids(self):
        self.assertEqual(self.client.post("/api/trash/..%2F..%2Fsettings/restore").status_code in (400, 404, 409), True)
        with self.assertRaises(trash.TrashError):
            trash.purge("../../data")

    def test_permanent_delete_still_available_on_host(self):
        mid = self._import(_cbz([(3, 3, 3)])).json()["manga_id"]
        self.assertEqual(self.client.delete(f"/api/library/{mid}?permanent=true").status_code, 204)
        self.assertNotIn(mid, [x["manga_id"] for x in self.client.get("/api/trash").json()])

    def test_paired_devices_cannot_erase_forever(self):
        self.assertTrue(lan.host_only("DELETE", "/api/trash/" + "a" * 32))
        self.assertTrue(lan.host_only("DELETE", "/api/trash"))
        self.assertFalse(lan.host_only("POST", "/api/trash/" + "a" * 32 + "/restore"))
        mid = self._import(_cbz([(4, 4, 4)])).json()["manga_id"]
        # A request that reached the backend through the proxy from another device.
        r = self.client.delete(f"/api/library/{mid}?permanent=true", headers={"X-Forwarded-For": "192.168.1.50"})
        self.assertIn(r.status_code, (401, 403))
        self.assertIsNotNone(library_service.get(mid))

    # ---------------------------------------------------------- cover
    def test_cover_from_page(self):
        mid = self._import(_cbz([(255, 255, 255), (0, 0, 200)])).json()["manga_id"]
        r = self.client.post(f"/api/library/{mid}/cover", json={"page": 2})
        self.assertEqual(r.status_code, 200, r.text)
        img = self.client.get(f"/api/library/{mid}/cover")
        self.assertEqual(img.status_code, 200)
        with Image.open(io.BytesIO(img.content)) as im:
            r_, g_, b_ = im.convert("RGB").getpixel((200, 200))
        self.assertGreater(b_, 150)  # the blue page 2, not the white page 1
        self.assertEqual(self.client.post(f"/api/library/{mid}/cover", json={"page": 9}).status_code, 400)
        self.assertEqual(self.client.post(f"/api/library/{mid}/cover", json={"page": "x"}).status_code, 400)


if __name__ == "__main__":
    unittest.main()
