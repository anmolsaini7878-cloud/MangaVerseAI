"""Notes in books and Magic chapters; the meaning of selected text (27 Dec)."""
import json
import unittest
from unittest import mock

from tests import _testenv  # noqa: F401
from fastapi.testclient import TestClient

from backend import story_service as ss
from backend import understand
from backend.main import app
from backend.settings import settings_service

c = TestClient(app)
APP = {"Origin": "http://127.0.0.1:5173"}


def book(text="Chapter 1\n\nHe kicked the bucket at dawn.\n\nNobody wept."):
    return c.post("/api/books/import-text", json={"text": text, "title": "T"}).json()["book_id"]


class Marks(unittest.TestCase):
    def test_add_edit_delete_and_kept(self):
        url = f"/api/marks/book/{book()}"
        n = c.post(url, json={"type": "note", "section": 0, "anchor": "1", "quote": "bucket", "text": "idiom"})
        self.assertEqual(n.status_code, 201)
        h = c.post(url, json={"type": "highlight", "section": 0, "anchor": "1", "quote": "at dawn", "color": "green"}).json()
        again = c.post(url, json={"type": "highlight", "section": 0, "anchor": "1", "quote": "at dawn", "color": "green"}).json()
        self.assertEqual(h["id"], again["id"])
        self.assertEqual(c.patch(f"{url}/{n.json()['id']}", json={"text": "idiom: to die"}).json()["text"], "idiom: to die")
        self.assertEqual([m["type"] for m in c.get(url).json()["marks"]], ["note", "highlight"])
        self.assertEqual(c.delete(f"{url}/{h['id']}").status_code, 200)
        self.assertEqual(c.delete(f"{url}/{h['id']}").status_code, 404)
        self.assertEqual(len(c.get(url).json()["marks"]), 1)

    def test_bad_input(self):
        bid = book("Chapter 1\n\nAnother book for bad input.")
        url = f"/api/marks/book/{bid}"
        for bad in ({"type": "x", "anchor": "1"}, {"type": "note", "anchor": "1"}, {"type": "highlight", "anchor": "1"},
                    {"type": "bookmark"}, {"type": "bookmark", "anchor": "1", "section": -1}, {"type": "bookmark", "anchor": "1", "section": "z"},
                    {"type": "note", "anchor": "1", "text": "y" * 10001}):
            self.assertEqual(c.post(url, json=bad).status_code, 400, bad)
        for u in ("/api/marks/book/..%2f..%2fsettings", "/api/marks/book/" + "0" * 32, f"/api/marks/other/{bid}", "/api/marks/magic/zz"):
            self.assertIn(c.get(u).status_code, (404, 422), u)

    def test_magic_chapter(self):
        sid = c.post("/api/magic/sessions", json={"title": "m"}, headers=APP).json()["id"]
        url = f"/api/marks/magic/{sid}"
        self.assertEqual(c.post(url, json={"type": "bookmark", "anchor": "u1"}).status_code, 201)
        self.assertEqual(len(c.get(url).json()["marks"]), 1)


class Meaning(unittest.TestCase):
    def setUp(self):
        s = settings_service.get()
        self.old = (s.gemini_api_key, s.gemini_enabled)
        s.gemini_api_key, s.gemini_enabled = "test-only", True
        understand.FILE.unlink(missing_ok=True)

    def tearDown(self):
        s = settings_service.get()
        s.gemini_api_key, s.gemini_enabled = self.old

    def ask(self, answer, **body):
        with mock.patch.object(ss, "_gemini_generate_json", return_value=answer) as g:
            r = c.post("/api/understand", json={"text": "kicked the bucket", "context": "He kicked the bucket at dawn.", "target_lang": "hi", **body})
        return r, g

    def test_one_request_then_saved(self):
        good = {"translation": "मर गया", "meaning": "यह मुहावरा है: वह सुबह-सुबह मर गया।", "uncertain": False, "doubt": ""}
        r, g = self.ask(good)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(g.call_count, 1)
        self.assertIn("He kicked the bucket at dawn.", g.call_args.kwargs["prompt"])
        self.assertNotIn("images", g.call_args.kwargs)
        r, g = self.ask({"error": "x"})
        self.assertEqual((r.json()["cached"], r.json()["translation"], g.call_count), (True, "मर गया", 0))
        settings_service.get().gemini_api_key = ""  # offline or key removed: what is saved stays readable
        self.assertTrue(self.ask({})[0].json()["ok"])

    def test_doubt_is_passed_on(self):
        r, _ = self.ask({"translation": "", "meaning": "यह साफ़ नहीं है कि किसकी बात हो रही है।", "uncertain": True, "doubt": "कौन, यह नहीं लिखा"})
        self.assertTrue(r.json()["uncertain"])
        self.assertTrue(r.json()["doubt"])

    def test_unusable_or_failed_is_said_and_not_saved(self):
        for a in ({"translation": "x", "meaning": ""}, {"meaning": 5}, {"meaning": "This is an answer in the wrong language for the reader."},
                  {"error": "rate_limited", "message": "Too many requests"}):
            r, _ = self.ask(a)
            self.assertFalse(r.json()["ok"], a)
            self.assertTrue(r.json()["error"])
        self.assertFalse(understand.FILE.exists())

    def test_no_key_no_request(self):
        settings_service.get().gemini_api_key = ""
        r, g = self.ask({})
        self.assertEqual((r.json()["error_code"], g.call_count), ("unavailable", 0))

    def test_bad_input(self):
        for bad in ({"text": ""}, {"text": "  "}, {"text": "a" * 801}, {"text": 5}, {"target_lang": "xx"}):
            r, g = self.ask({}, **bad)
            self.assertEqual((r.status_code, g.call_count), (400, 0), bad)
        self.assertEqual(c.post("/api/understand/area", json={"manga_id": "0" * 32, "page": 1}).status_code, 404)

    def test_protected_book_is_not_sent(self):
        from backend import books

        bid = book("Chapter 1\n\nA protected text of this test.")
        with mock.patch.object(books, "is_accessibility_only", return_value=True):
            r, g = self.ask({}, book_id=bid)
        self.assertEqual((r.json()["error_code"], g.call_count), ("accessibility_only", 0))


if __name__ == "__main__":
    unittest.main()
