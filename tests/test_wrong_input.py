"""Wrong input is answered with what is wrong, never with "Internal Server Error"
(found 27 Dec 2026 by sending wrong values to every route)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import unittest
import zipfile

from fastapi.testclient import TestClient
from PIL import Image

from backend import main

H = {"Origin": "http://127.0.0.1:5173"}


class WrongInput(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(main.app, raise_server_exceptions=False)
        pic, book = io.BytesIO(), io.BytesIO()
        Image.new("RGB", (80, 100)).save(pic, "PNG")
        with zipfile.ZipFile(book, "w") as z:
            z.writestr("1.png", pic.getvalue())
        r = cls.c.post("/api/library/import?allow_duplicate=true", headers=H, files={"files": ("wrong.cbz", book.getvalue(), "application/zip")})
        cls.id = r.json()["manga_id"]

    def test_a_page_that_is_no_number(self):
        for path in ("userdata/{}/bookmarks", "userdata/{}/highlights", "userdata/{}/notes", "story/intel/{}/narrate-region"):
            for page in ("x", [1], {"a": 1}):
                with self.subTest(path=path, page=page):
                    r = self.c.post(f"/api/{path.format(self.id)}", headers=H, json={"page": page, "text": "t"})
                    self.assertEqual(r.status_code, 422, r.text)

    def test_right_input_still_works(self):
        for page in (1, "1"):
            r = self.c.post(f"/api/userdata/{self.id}/notes", headers=H, json={"page": page, "text": "t"})
            self.assertEqual(r.status_code, 201, r.text)

    def test_story_memory_can_be_read_after_it_was_built(self):
        self.assertEqual(self.c.get(f"/api/story/memory/{self.id}").status_code, 200)
        self.assertEqual(self.c.post(f"/api/story/memory/{self.id}/rebuild", headers=H).status_code, 200)
        r = self.c.get(f"/api/story/memory/{self.id}")
        self.assertEqual((r.status_code, r.json().get("manga_id")), (200, self.id))


if __name__ == "__main__":
    unittest.main()
