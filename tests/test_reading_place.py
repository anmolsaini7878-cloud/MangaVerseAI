"""Where a reader stopped: the exact place of a book, a manga page, a story page
and a Magic part. Old records keep working, broken ones never open elsewhere,
and a late write never replaces a newer place."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import random
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from PIL import Image
from test_books_epub import make_epub

from backend import books, main as appmain, user_data

H = {"Origin": "http://127.0.0.1:5173"}
c = TestClient(appmain.app)


class Books(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ids = []
        for name in ("Place A", "Place B"):
            data = make_epub({"OEBPS/extra.txt": name.encode()})
            r = c.post("/api/books/import", headers=H, files={"file": (f"{name}.epub", data, "application/epub+zip")})
            cls.ids.append(r.json().get("book_id") or r.json()["book"]["book_id"])
        cls.id = cls.ids[0]
        cls.count = [len(x["paragraphs"]) for x in books._load(cls.id)["chapters"]]  # noqa: SLF001

    def setUp(self):
        for i in self.ids:
            self.file(i).unlink(missing_ok=True)

    def file(self, i=None):
        return books.BOOKS_DIR / (i or self.id) / "progress.json"

    def put(self, i=None, **p):
        return c.put(f"/api/books/{i or self.id}/progress", json=p, headers=H)

    def place(self, i=None):
        return c.get(f"/api/books/{i or self.id}").json()["progress"]

    def test_exact_place_and_top_of_page_are_kept(self):
        v = {"paragraph": 1, "at": 3, "of": 9}
        self.assertEqual(self.put(chapter=1, paragraph=1, offset=7, check="9-abc", view=v, client_ts=time.time() * 1000).status_code, 200)
        p = self.place()
        self.assertEqual((p["chapter"], p["paragraph"], p["offset"], p["check"], p["view"]), (1, 1, 7, "9-abc", v))

    def test_the_old_request_and_the_old_file_still_work(self):
        self.put(chapter=1, paragraph=1)
        self.assertNotIn("offset", self.place())
        self.file().write_text(json.dumps({"chapter": 1, "paragraph": 1, "updated_at": "2026-01-01T00:00:00Z"}), encoding="utf-8")
        self.assertEqual((self.place()["chapter"], self.place()["paragraph"]), (1, 1))
        self.put(chapter=0, paragraph=0, client_ts=1)  # nothing newer is known: accepted
        self.assertEqual(self.place()["chapter"], 0)

    def test_a_new_place_drops_the_old_offset(self):
        self.put(chapter=1, paragraph=1, offset=7, check="x")
        self.put(chapter=1, paragraph=1)
        self.assertNotIn("offset", self.place())

    def test_a_late_write_changes_nothing(self):
        now = time.time() * 1000
        self.put(chapter=1, paragraph=1, offset=5, check="x", client_ts=now - 10)
        r = self.put(chapter=0, paragraph=0, client_ts=now - 500)
        self.assertEqual(r.json()["offset"], 5)
        self.assertEqual(self.place()["chapter"], 1)

    def test_a_clock_ahead_does_not_lock_the_place(self):
        self.put(chapter=1, paragraph=1, client_ts=time.time() * 1000 + 9e8)
        time.sleep(0.02)
        self.put(chapter=0, paragraph=0, client_ts=time.time() * 1000)
        self.assertEqual(self.place()["chapter"], 0)

    def test_many_at_once_the_newest_stays(self):
        base = time.time() * 1000 - 5000
        order = list(range(60))
        random.Random(4).shuffle(order)
        with ThreadPoolExecutor(12) as pool:
            codes = list(pool.map(lambda n: self.put(chapter=1, paragraph=1, offset=n + 1, check="x", client_ts=base + n).status_code, order))
        self.assertEqual(set(codes), {200})
        self.assertEqual(self.place()["offset"], 60)

    def test_books_do_not_share_a_place(self):
        self.put(chapter=1, paragraph=1, offset=4, check="a")
        self.put(self.ids[1], chapter=0, paragraph=0, offset=2, check="b")
        self.assertEqual((self.place()["offset"], self.place(self.ids[1])["offset"]), (4, 2))

    def test_a_place_the_book_does_not_have(self):
        for raw, want in (
            ({"chapter": 99, "paragraph": 0, "offset": 3, "check": "x"}, None),
            ({"chapter": -1, "paragraph": 0}, None),
            ({"chapter": "1", "paragraph": 0}, None),
            ({"chapter": 1, "paragraph": 999, "offset": 3, "check": "x"}, (1, 0)),
            ({"chapter": 1, "paragraph": None}, (1, 0)),
            ([1, 2], None), ("text", None), ({}, None),
        ):
            self.file().write_text(json.dumps(raw), encoding="utf-8")
            with self.subTest(raw=raw):
                p = self.place()
                self.assertEqual(p and (p["chapter"], p["paragraph"]), want)
                self.assertNotIn("offset", p or {})
                self.assertEqual(c.get("/api/books").status_code, 200)
        self.file().write_text("{broken", encoding="utf-8")
        self.assertIsNone(self.place())

    def test_wrong_numbers_are_refused(self):
        for bad in ({"offset": -1, "check": "x"}, {"check": "x" * 99}, {"view": {"paragraph": -1, "at": 0, "of": 1}}, {"client_ts": "soon"}):
            self.assertEqual(self.put(chapter=0, paragraph=0, **bad).status_code, 422, bad)
        self.put(chapter=0, paragraph=0, view={"paragraph": 500, "at": 0, "of": 1})
        self.assertNotIn("view", self.place())


class Manga(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for i in range(4):
                b = io.BytesIO()
                Image.new("RGB", (60, 80), (i * 40, 9, 0)).save(b, "PNG")
                z.writestr(f"{i:03d}.png", b.getvalue())
        r = c.post("/api/library/import?allow_duplicate=true", headers=H, files={"files": ("place.cbz", buf.getvalue(), "application/zip")})
        cls.id = r.json()["manga_id"]

    def put(self, **p):
        return c.put(f"/api/userdata/{self.id}/position", json=p, headers=H).json()

    def test_how_far_a_page_was_heard(self):
        self.put(page=3, reader_mode="double", text_page=4, text_offset=55, text_check="9-z", page_at=0.25, client_ts=time.time() * 1000)
        p = c.get(f"/api/userdata/{self.id}/position").json()["position"]
        self.assertEqual((p["page"], p["text_page"], p["text_offset"], p["text_check"], p["page_at"]), (3, 4, 55, "9-z", 0.25))
        time.sleep(0.01)
        self.put(page=2, client_ts=time.time() * 1000)
        self.assertNotIn("text_offset", c.get(f"/api/userdata/{self.id}/position").json()["position"])

    def test_a_clock_ahead_does_not_lock_the_place(self):
        self.put(page=2, client_ts=time.time() * 1000 + 9e8)
        time.sleep(0.02)
        self.assertTrue(self.put(page=3, client_ts=time.time() * 1000)["accepted"])
        # also a record saved before this rule
        user_data._mutate_book(self.id, lambda d: d["position"].update(client_ts=time.time() * 1000 + 9e8))  # noqa: SLF001
        self.assertTrue(self.put(page=4, client_ts=time.time() * 1000)["accepted"])

    def test_numbers_must_be_numbers(self):
        for bad in (float("nan"), float("inf")):
            with self.assertRaises(user_data.UserDataError):
                user_data.save_position(self.id, {"page": 1, "page_at": bad})

    def test_story_place(self):
        url = f"/api/story/progress/{self.id}"
        now = time.time() * 1000
        body = {"manga_id": self.id, "current_segment": 1, "current_page": 2, "total_segments": 4, "text_offset": 30, "text_check": "k", "client_ts": now - 5}
        c.post(url, json=body, headers=H)
        c.post(url, json={**body, "current_page": 1, "text_offset": 3, "client_ts": now - 900}, headers=H)  # arrives late
        p = c.get(url).json()
        self.assertEqual((p["current_page"], p["text_offset"], p["text_check"]), (2, 30, "k"))
        old = {k: v for k, v in body.items() if k not in ("text_offset", "text_check", "client_ts")}
        c.post(url, json={**old, "current_page": 3}, headers=H)  # an older client
        p = c.get(url).json()
        self.assertEqual((p["current_page"], p["text_offset"]), (3, None))


class Magic(unittest.TestCase):
    def test_how_far_a_part_was_heard(self):
        sid = c.post("/api/magic/sessions", json={"title": "Place"}, headers=H).json()["id"]
        url = f"/api/magic/sessions/{sid}/progress"
        now = time.time() * 1000
        c.put(url, json={"block": "b1-2", "offset": 12, "check": "k", "client_ts": now - 5}, headers=H)
        c.put(url, json={"block": "b1-1", "client_ts": now - 700}, headers=H)  # arrives late
        p = c.get(f"/api/magic/sessions/{sid}").json()["progress"]
        self.assertEqual((p["block"], p["offset"], p["check"]), ("b1-2", 12, "k"))
        c.put(url, json={"block": "b1-3"}, headers=H)
        p = c.get(f"/api/magic/sessions/{sid}").json()["progress"]
        self.assertEqual((p["block"], p.get("offset")), ("b1-3", None))


if __name__ == "__main__":
    unittest.main()
