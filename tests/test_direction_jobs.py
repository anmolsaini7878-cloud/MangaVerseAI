"""The reading-direction check runs after the import, never overrules the
reader and never touches the reading position (direction_jobs)."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import io
import threading
import time
import unittest
import zipfile
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image

from backend import direction_jobs as dj, main as appmain, reading_direction as rd
from backend.library import _manga_dir, library_service
from backend.progress import progress_service

H = {"Origin": "http://127.0.0.1:5173"}
LTR = {"version": 1, "direction": "ltr", "detected": True, "reason": "western comic", "evidence": []}
INFO = b"<ComicInfo><Manga>YesAndRightToLeft</Manga></ComicInfo>"


class BackgroundDirection(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(appmain.app)
        self.go = threading.Event()  # the check waits here until the test lets it finish
        self.calls = []

        def detect(files, comicinfo=None, read_file=None):
            self.calls.append((len(files), comicinfo))
            self.go.wait(10)
            return dict(LTR)
        p = mock.patch.object(rd, "detect", side_effect=detect)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.finish)

    def add(self, extra=None):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for i in range(3):
                b = io.BytesIO()
                Image.new("RGB", (60, 80), (i * 40, 0, 0)).save(b, "PNG")
                z.writestr(f"{i:03d}.png", b.getvalue())
            if extra:
                z.writestr("ComicInfo.xml", extra)
        r = self.c.post("/api/library/import?allow_duplicate=true", headers=H,
                        files={"files": ("a.cbz", buf.getvalue(), "application/zip")})
        self.assertEqual(r.status_code, 201)
        self.mid = r.json()["manga_id"]
        return self.mid

    def finish(self):
        self.go.set()
        end = time.monotonic() + 10
        while dj._jobs and time.monotonic() < end:  # noqa: SLF001
            time.sleep(0.01)

    def book(self):
        return self.c.get(f"/api/library/{self.mid}").json()

    def save(self, **pos):
        r = self.c.put(f"/api/userdata/{self.mid}/position", json={"page": 2, "client_ts": 1, **pos}, headers=H)
        self.assertTrue(r.json()["accepted"], r.text)

    # An older comic (imported before the check existed): offered, never applied.
    def older(self, **found):
        self.add(); self.finish(); self.go.clear()
        library_service.update_meta(self.mid, {"direction_detection": None, "direction_pending": None, "reading_direction": "ltr"})
        LTR.update({"direction": "rtl", "kind": "comic", **found})
        self.addCleanup(lambda: (LTR.clear(), LTR.update({"version": 1, "direction": "ltr", "detected": True, "reason": "western comic", "evidence": []})))
        self.calls.clear()
        first = self.book()
        self.assertEqual((first["direction_looking"], first["direction_suggestion"], first["reading_direction"]), (True, None, "ltr"))
        self.finish()
        return self.book()

    def test_an_older_comic_is_offered_its_direction_and_nothing_changes_by_itself(self):
        b = self.older()
        self.assertEqual((b["direction_looking"], b["direction_suggestion"], b["reading_direction"]), (False, "rtl", "ltr"))
        self.assertEqual(dj.for_reading(self.mid), "ltr")
        self.assertIsNone((library_service.get(self.mid).meta or {}).get("direction_detection"))
        self.book()
        self.assertEqual(len(self.calls), 1)  # looked at once only
        self.save(direction="rtl")  # taken
        self.assertIsNone(self.book()["direction_suggestion"])

    def test_an_older_novel_or_an_unsure_comic_is_not_offered_anything(self):
        self.assertIsNone(self.older(kind="novel")["direction_suggestion"])
        self.assertIsNone(self.older(detected=False)["direction_suggestion"])

    def test_a_comic_checked_at_import_is_not_looked_at_again(self):
        self.add(); self.finish()
        n = len(self.calls)
        b = self.book()
        self.assertEqual((b["direction_looking"], b["direction_suggestion"], len(self.calls)), (False, None, n))

    def test_import_does_not_wait_and_the_result_arrives(self):
        self.add()  # returns while the check is still held
        b = self.book()
        self.assertEqual((b["reading_direction"], b["direction_pending"]), ("rtl", True))
        self.finish()
        b = self.book()
        self.assertEqual((b["reading_direction"], b["direction_pending"]), ("ltr", False))
        self.assertEqual(len(self.calls), 1)

    def test_position_is_kept_and_an_unchosen_direction_follows(self):
        mid = self.add()
        self.save(zoom=1.4)
        before = progress_service.get(mid)
        self.assertEqual(before.reading_direction, "rtl")
        self.finish()
        after = progress_service.get(mid)
        self.assertEqual(after.reading_direction, "ltr")
        self.assertEqual({**after.to_dict(), "reading_direction": 0}, {**before.to_dict(), "reading_direction": 0})
        pos = self.c.get(f"/api/userdata/{mid}/position").json()["position"]
        self.assertEqual((pos["page"], pos["zoom"]), (2, 1.4))
        self.assertNotIn("direction", pos)

    def test_the_readers_choice_wins(self):
        mid = self.add()
        self.save(direction="rtl")
        self.finish()
        self.assertEqual(progress_service.get(mid).reading_direction, "rtl")
        self.assertEqual(dj.for_reading(mid), "rtl")

    def test_ocr_order_waits_for_the_result_but_not_for_a_chosen_direction(self):
        mid = self.add()
        got = []
        t = threading.Thread(target=lambda: got.append(dj.for_reading(mid)))
        t.start()
        t.join(0.3)
        self.assertEqual(got, [], "dialogue would be ordered before the direction is known")
        self.finish()
        t.join(5)
        self.assertEqual(got, ["ltr"])
        self.go.clear()
        mid = self.add()
        self.save(direction="rtl")
        self.assertEqual(dj.for_reading(mid), "rtl")  # does not block

    def test_continues_after_a_restart_with_its_comicinfo(self):
        mid = self.add(extra=INFO)
        self.finish()
        library_service.update_meta(mid, {"direction_pending": True, "direction_detection": None})  # closed too early
        self.assertTrue(self.book()["direction_pending"])  # opening the book starts it again
        self.finish()
        self.assertFalse(self.book()["direction_pending"])
        self.assertEqual([c for _, c in self.calls], [INFO, INFO])

    def test_deleting_cancels_and_other_changes_survive(self):
        mid = self.add()
        library_service.update_meta(mid, {"cover_page": 2})
        self.finish()
        self.assertEqual(library_service.get(mid).meta["cover_page"], 2)
        self.go.clear()
        mid = self.add()
        self.assertEqual(self.c.delete(f"/api/library/{mid}", headers=H).status_code, 204)
        self.finish()
        self.assertIsNone(library_service.get(mid))
        self.assertFalse(_manga_dir(mid).exists())

    def test_progress_without_a_direction_uses_the_books_own(self):
        mid = self.add()
        self.finish()
        library_service.update_meta(mid, {"reading_direction": "rtl"})
        self.c.post(f"/api/progress/{mid}", json={"page_number": 2}, headers=H)
        self.assertEqual(progress_service.get(mid).reading_direction, "rtl")


if __name__ == "__main__":
    unittest.main()
