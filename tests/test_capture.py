"""Browser-extension capture endpoint: pairing, origin binding, limits, import."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image

from backend import capture
from backend import main as mm

EXT = "chrome-extension://" + "a" * 32
OTHER_EXT = "chrome-extension://" + "b" * 32
APP = "http://127.0.0.1:5173"


def png(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (60, 90), color).save(buf, "PNG")
    return buf.getvalue()


class Capture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._p = mock.patch.object(capture, "PAIRING_FILE", Path(self._tmp.name) / "capture_pairing.json")
        self._p.start()
        capture._recent.clear()
        self.c = TestClient(mm.app)

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def pair(self) -> str:
        r = self.c.post("/api/capture/pairing", headers={"Origin": APP})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["token"]

    def h(self, token: str, origin: str = EXT) -> dict[str, str]:
        return {"Origin": origin, "Authorization": f"Bearer {token}"}

    def test_pairing_only_from_the_app_and_token_stored_hashed(self):
        self.assertEqual(self.c.post("/api/capture/pairing", headers={"Origin": "https://evil.example"}).status_code, 403)
        self.assertEqual(self.c.post("/api/capture/pairing", headers={"Origin": EXT}).status_code, 403)
        token = self.pair()
        raw = capture.PAIRING_FILE.read_text(encoding="utf-8")
        self.assertNotIn(token, raw, "only the hash is stored")
        st = self.c.get("/api/capture/pairing", headers={"Origin": APP}).json()
        self.assertEqual((st["paired"], st["extension_bound"]), (True, False))
        self.assertNotIn("token", st)

    def test_token_and_extension_origin_required_then_bound(self):
        token = self.pair()
        self.assertEqual(self.c.post("/api/capture/hello", headers={"Origin": EXT}).status_code, 401)
        self.assertEqual(self.c.post("/api/capture/hello", headers=self.h("mvp_wrong")).status_code, 401)
        self.assertEqual(self.c.post("/api/capture/hello", headers=self.h(token, "https://evil.example")).status_code, 403)
        self.assertEqual(self.c.post("/api/capture/hello", headers=self.h(token, APP)).status_code, 403)
        self.assertEqual(self.c.post("/api/capture/hello", headers=self.h(token)).status_code, 200)
        self.assertEqual(self.c.post("/api/capture/hello", headers=self.h(token, OTHER_EXT)).status_code, 403,
                         "another extension cannot reuse the code")
        # A new pairing code invalidates the old one and frees the binding.
        new = self.pair()
        self.assertEqual(self.c.post("/api/capture/hello", headers=self.h(token)).status_code, 401)
        self.assertEqual(self.c.post("/api/capture/hello", headers=self.h(new, OTHER_EXT)).status_code, 200)
        self.c.delete("/api/capture/pairing", headers={"Origin": APP})
        self.assertEqual(self.c.post("/api/capture/hello", headers=self.h(new, OTHER_EXT)).status_code, 401)

    def test_import_in_order_duplicates_removed_then_library_duplicate(self):
        token = self.pair()
        imgs = [png((255, 0, 0)), png((0, 255, 0)), png((255, 0, 0)), png((0, 0, 255))]
        files = [("files", (f"x{i}.bin", b, "application/octet-stream")) for i, b in enumerate(imgs)]
        r = self.c.post("/api/capture/import", headers=self.h(token), files=files, data={"title": "Ch 5 / ../evil"})
        self.assertEqual(r.status_code, 201, r.text)
        body = r.json()
        self.assertEqual(body["total_pages"], 3)
        self.assertEqual(body["duplicates_removed"], 1)
        self.assertNotIn("/", body["title"])
        mid = body["manga_id"]
        try:
            pages = sorted(p.name for p in (mm._manga_dir(mid) / "pages").iterdir())
            self.assertEqual(len(pages), 3)
            ev = self.c.get("/api/capture/events", headers={"Origin": APP}).json()["events"]
            self.assertEqual((ev[-1]["kind"], ev[-1]["id"], ev[-1]["count"]), ("manga", mid, 3), "the open app is told")
            # Same capture again: the existing library duplicate check answers 409.
            again = self.c.post("/api/capture/import", headers=self.h(token), files=files, data={"title": "Ch 5 / ../evil"})
            self.assertEqual(again.status_code, 409)
            self.assertEqual(again.json()["detail"]["duplicate_of"], mid)
        finally:
            self.c.delete(f"/api/library/{mid}")

    def test_text_capture_becomes_a_book_and_the_app_is_told(self):
        from backend import books

        token = self.pair()
        books_dir = Path(self._tmp.name) / "books"
        html = ("<script>steal()</script><h1>Novel</h1><h2>Chapter 7: Rain</h2><p>Fang Yue waited.</p>"
                "<h2>Chapter 8: Wind</h2><p>Gu Yuan Bo came.</p>")
        before = self.c.get("/api/capture/events", headers={"Origin": APP}).json()["seq"]
        with mock.patch.object(books, "BOOKS_DIR", books_dir):
            # Same security as image capture: token + extension origin.
            self.assertEqual(self.c.post("/api/capture/text", json={"html": html}, headers={"Origin": EXT}).status_code, 401)
            self.assertEqual(self.c.post("/api/capture/text", json={"html": html},
                                         headers=self.h(token, "https://evil.example")).status_code, 403)
            self.assertEqual(self.c.post("/api/capture/text", json={"html": "", "text": ""}, headers=self.h(token)).status_code, 422)
            big = {"text": "x" * (capture.MAX_CAPTURE_TEXT_BYTES + 10)}
            self.assertEqual(self.c.post("/api/capture/text", json=big, headers=self.h(token)).status_code, 413)
            r = self.c.post("/api/capture/text", json={"html": html, "title": "Novel - Site"}, headers=self.h(token))
            self.assertEqual(r.status_code, 201, r.text)
            book = self.c.get(f"/api/books/{r.json()['book_id']}").json()
        self.assertEqual([c["title"] for c in book["chapters"]], ["Chapter 7: Rain", "Chapter 8: Wind"])
        self.assertNotIn("steal", repr(book))
        ev = self.c.get(f"/api/capture/events?after={before}", headers={"Origin": APP}).json()["events"]
        self.assertEqual([(e["kind"], e["id"]) for e in ev], [("book", r.json()["book_id"])])
        self.assertEqual(self.c.get("/api/capture/events", headers={"Origin": "https://evil.example"}).status_code, 403)
        # Another site on the same machine (same host, different port) is not
        # the app: refused for notices and for pairing. Same host+port is.
        other = {"Origin": "http://127.0.0.1:9999", "Host": "127.0.0.1:8000"}
        self.assertEqual(self.c.get("/api/capture/events", headers=other).status_code, 403)
        self.assertEqual(self.c.post("/api/capture/pairing", headers=other).status_code, 403)
        same = {"Origin": "http://192.168.1.5:8000", "Host": "192.168.1.5:8000"}
        self.assertEqual(self.c.get("/api/capture/events", headers=same).status_code, 200)

    def test_refuses_non_images_unpaired_and_limits(self):
        token = self.pair()
        bad = [("files", ("a.png", b"MZ\x90\x00 not an image", "image/png"))]
        self.assertEqual(self.c.post("/api/capture/import", headers=self.h(token), files=bad).status_code, 415)
        good = [("files", ("a.png", png((1, 2, 3)), "image/png"))]
        self.assertEqual(self.c.post("/api/capture/import", headers={"Origin": EXT}, files=good).status_code, 401)
        with mock.patch.object(capture, "MAX_CAPTURE_IMAGES", 1):
            two = good + [("files", ("b.png", png((4, 5, 6)), "image/png"))]
            self.assertEqual(self.c.post("/api/capture/import", headers=self.h(token), files=two).status_code, 413)
        with mock.patch.object(capture, "MAX_CAPTURE_IMAGE_BYTES", 10):
            self.assertEqual(self.c.post("/api/capture/import", headers=self.h(token), files=good).status_code, 413)
        capture._recent.clear()
        with mock.patch.object(capture, "MAX_REQUESTS_PER_MINUTE", 1):
            self.c.post("/api/capture/import", headers=self.h(token), files=bad)
            self.assertEqual(self.c.post("/api/capture/import", headers=self.h(token), files=bad).status_code, 429)

    def test_image_sniffing(self):
        self.assertEqual(capture.image_ext(png((0, 0, 0))), ".png")
        self.assertEqual(capture.image_ext(b"\xff\xd8\xff\xe0rest"), ".jpg")
        self.assertEqual(capture.image_ext(b"RIFF\x00\x00\x00\x00WEBPVP8 "), ".webp")
        self.assertIsNone(capture.image_ext(b"<svg xmlns='http://www.w3.org/2000/svg'/>"))


if __name__ == "__main__":
    unittest.main()
