"""29 Dec: a book of the Books reader can be deleted (to Recently deleted) and
restored, and a finished story does not trip over its missing place."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import hashlib
import threading
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend import books, trash
from backend import story_service as ss
from backend.lan import host_only
from backend.main import app

WEB = {"Origin": "http://127.0.0.1:5173"}


def files(d):
    return {p.relative_to(d).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in d.rglob("*") if p.is_file()}


class DeleteBook(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app, base_url="http://127.0.0.1:8000", headers=WEB)
        self.ids = [self.new("Book One"), self.new("Book Two")]

    def new(self, title):
        text = f"{title} begins here. " * 5 + "\n\n" + "It goes on for a while. " * 5
        r = self.c.post("/api/books/import-text", json={"title": title, "text": text})
        self.assertLess(r.status_code, 300, r.text)
        return r.json()["book_id"]

    def tearDown(self):
        for i in self.ids:
            self.c.delete(f"/api/books/{i}")
            self.c.delete(f"/api/trash/{i}")

    def listed(self):
        return {b["book_id"] for b in self.c.get("/api/books").json()["books"]}

    def test_moved_and_restored_with_everything_of_the_person(self):
        a, other = self.ids
        self.assertEqual(self.c.put(f"/api/books/{a}/progress", json={"chapter": 0, "paragraph": 1}).status_code, 200)
        self.assertEqual(self.c.post(f"/api/marks/book/{a}", json={"type": "note", "section": 0, "anchor": "0:0", "quote": "Book", "text": "mine"}).status_code, 201)
        before, rest = files(books.BOOKS_DIR / a), files(books.BOOKS_DIR / other)
        r = self.c.delete(f"/api/books/{a}")
        self.assertEqual((r.status_code, r.json()["title"]), (200, "Book One"))
        self.assertNotIn(a, self.listed())
        self.assertIn(other, self.listed())
        self.assertEqual(self.c.get(f"/api/books/{a}").status_code, 404)
        t = [x for x in self.c.get("/api/trash").json() if x["manga_id"] == a]
        self.assertEqual([(x["kind"], x["title"]) for x in t], [("book", "Book One")])
        self.assertEqual(self.c.post(f"/api/trash/{a}/restore").status_code, 200)
        self.assertEqual(files(books.BOOKS_DIR / a), before)
        self.assertEqual(files(books.BOOKS_DIR / other), rest)
        self.assertFalse((trash.TRASH_DIR / a).exists())

    def test_forever_removes_only_this_one(self):
        a, other = self.ids
        rest = files(books.BOOKS_DIR / other)
        self.c.delete(f"/api/books/{a}")
        self.assertEqual(self.c.delete(f"/api/trash/{a}").status_code, 200)
        self.assertFalse((trash.TRASH_DIR / a).exists())
        self.assertEqual(self.c.post(f"/api/trash/{a}/restore").status_code // 100, 4)
        self.assertEqual(files(books.BOOKS_DIR / other), rest)

    def test_imported_again_meanwhile_neither_copy_is_lost(self):
        a = self.ids[0]
        self.c.put(f"/api/books/{a}/progress", json={"chapter": 0, "paragraph": 1})
        old = files(books.BOOKS_DIR / a)
        self.c.delete(f"/api/books/{a}")
        self.assertEqual(self.new("Book One"), a)
        now = files(books.BOOKS_DIR / a)
        self.assertNotEqual(now, old)
        r = self.c.delete(f"/api/books/{a}")  # would replace the first copy in the trash
        self.assertEqual(r.status_code, 409)
        self.assertIn("earlier copy", r.text)
        self.assertEqual(files(trash.TRASH_DIR / a / "book"), old)
        self.assertEqual(self.c.post(f"/api/trash/{a}/restore").status_code, 200)
        self.assertEqual((files(books.BOOKS_DIR / a), files(trash.TRASH_DIR / a / "book")), (old, now))
        self.assertEqual(sorted(p.name for p in (trash.TRASH_DIR / a).iterdir()), ["book", "entry.json"])

    def test_a_file_in_use_leaves_the_book(self):
        a = self.ids[0]
        before = files(books.BOOKS_DIR / a)
        with mock.patch("backend.trash.os.rename", side_effect=PermissionError("in use")):
            self.assertEqual(self.c.delete(f"/api/books/{a}").status_code, 409)
        self.assertEqual(files(books.BOOKS_DIR / a), before)
        self.assertFalse((trash.TRASH_DIR / a).exists())

    def test_wrong_names(self):
        self.assertEqual(self.c.delete("/api/books/" + "0" * 32).status_code, 404)
        self.assertEqual(self.c.delete("/api/books/..%5C..%5Cuploads").status_code, 404)

    def test_twice_at_once(self):
        a, got = self.ids[0], []
        ts = [threading.Thread(target=lambda: got.append(self.c.delete(f"/api/books/{a}").status_code)) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(got.count(200), 1, got)
        self.assertTrue((trash.TRASH_DIR / a / "book" / "book.json").is_file())

    def test_work_that_ends_after_it_leaves_no_folder(self):
        a = self.ids[0]
        d = books.BOOKS_DIR / a
        self.c.delete(f"/api/books/{a}")
        books._write_json(d / "translations" / "hi.json", {"x": 1})
        self.assertFalse(d.exists())

    def test_a_phone_may_not_erase_forever(self):
        self.assertTrue(host_only("DELETE", f"/api/trash/{'0' * 32}"))


class FinishedStory(unittest.TestCase):
    def test_looking_ahead_without_a_place(self):
        seen = threading.Event()
        with mock.patch("backend.library.library_service.get", return_value=mock.Mock(page_count=3)), \
                mock.patch.object(ss, "GEMINI_AVAILABLE", True), mock.patch.object(ss, "_check_consent", return_value=True), \
                mock.patch.object(ss.settings_service, "get", return_value=mock.Mock(gemini_api_key="k")), \
                mock.patch.object(ss.story_service, "get_progress", return_value=mock.Mock(current_page=None)), \
                mock.patch.object(ss.story_service, "get_ai_narration", return_value=[]), \
                mock.patch.object(ss, "_get_page_image_bytes", return_value=None), \
                mock.patch("backend.preparation.look_ahead", side_effect=lambda *a: seen.set()):
            ss.story_service.look_ahead("0" * 32, None, "en", None)
            self.assertTrue(seen.wait(5))


def balloon(words: str | None):
    """A page with one big balloon (16 % of it), as in a plain installation:
    without words in it, only a drawing."""
    from PIL import Image, ImageDraw, ImageFont

    im = Image.new("RGB", (800, 1150), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((40, 420, 760, 1110), fill=(140, 215, 230), outline="black", width=6)
    d.ellipse((60, 60, 740, 360), fill="white", outline="black", width=6)
    if words:
        d.text((400, 210), words, fill="black", font=ImageFont.truetype("arialbd.ttf", 42), anchor="mm")
    else:
        d.ellipse((300, 170, 360, 230), fill="black")
        d.ellipse((440, 170, 500, 230), fill="black")
        d.arc((300, 200, 500, 320), 20, 160, fill="black", width=8)
    return im


class BigBalloon(unittest.TestCase):
    """Without the optional OCR models a page with a few words in one big
    balloon was saved as "no text" (3 of 8 clean pages of a new installation)."""

    def setUp(self):
        from backend.ocr import tesseract_available

        if not tesseract_available() or _os.name != "nt":
            self.skipTest("needs Tesseract and the Arial font")
        self.enterContext(mock.patch.dict(_os.environ, {"MANGAVERSE_LINE_OCR": "0"}))

    def read(self, im):
        from backend.ocr_service import ocr_service

        return ocr_service._ocr_pil(im, "eng")

    def test_few_words_in_one_big_balloon(self):
        for words in ("TURN THE WHEEL", "WE MADE IT", "THE SHIP IS READY"):
            self.assertEqual(" ".join(self.read(balloon(words)).text.split()), words)
        self.assertIn("HID IT WELL", self.read(balloon("I HID IT WELL")).text)

    def test_a_drawing_in_it_stays_without_text(self):
        self.assertEqual(self.read(balloon(None)).text.strip(), "")

    def test_only_sure_lettering(self):
        from backend.bubble_ocr import sure_lettering

        self.assertTrue(sure_lettering([("|", 34), ("HID", 34), ("IT", 87), ("WELL", 87)]))
        for noise in ([], [("rT", 41)], [("ae", 95)], [("WELL", 85), ("~", 10), ("x", 12)], [("|", 96), ("\u2014", 95)]):
            self.assertFalse(sure_lettering(noise), noise)


class LanguageNotInstalled(unittest.TestCase):
    def test_never_read_with_another_alphabet(self):
        from backend.ocr import cannot_read

        have = ("eng", "hin", "osd")
        for lang, name in (("kor", "Korean"), ("jpn", "Japanese"), ("chi_sim+chi_tra", "Chinese")):
            self.assertIn(name, cannot_read(lang, have))
        for lang in (None, "", "eng", "eng+hin", "kor+eng", "spa", "auto", "xx"):  # Spanish: the same letters as English
            self.assertIsNone(cannot_read(lang, have), lang)
        self.assertIsNone(cannot_read("kor", ("eng", "kor")))

    def test_said_and_not_saved_as_no_text(self):
        from PIL import Image

        from backend import ocr_service as o

        with mock.patch.object(o, "available_languages", return_value=("eng", "hin")), \
                mock.patch.object(o, "tesseract_available", return_value=True), \
                mock.patch.object(o.ocr_service, "_read_page", side_effect=AssertionError("must not be read")):
            r = o.ocr_service._ocr_pil(Image.new("RGB", (400, 400), "white"), "kor")
            self.assertEqual((r.text, r.source), ("", "none"))
            self.assertIn("Korean", r.notes[0])
            with self.assertRaises(o.OcrError):
                o.ocr_service._ocr_pil(Image.new("RGB", (400, 400), "white"), "kor", strict=True)


class WithoutTesseract(unittest.TestCase):
    def test_it_says_what_to_install(self):
        from PIL import Image

        from backend import ocr_service

        with mock.patch.object(ocr_service, "tesseract_available", return_value=False):
            r = ocr_service.ocr_service._ocr_pil(Image.new("RGB", (200, 200), "white"), lang="eng")
        self.assertEqual(r.source, "none")
        self.assertIn("install Tesseract 5", " ".join(r.notes))


class VoiceWithoutTheBlockedPackage(unittest.TestCase):
    """Smart App Control blocked a new "regex" DLL: no Hindi voice, though nothing here uses it."""

    def test_the_voice_front_end_does_not_need_regex(self):
        import importlib.util
        import subprocess
        import sys
        from pathlib import Path

        if not all(importlib.util.find_spec(m) for m in ("misaki", "phonemizer", "espeakng_loader")):
            self.skipTest("the optional voice packages are not installed")
        code = ("import sys; sys.modules['regex'] = None; sys.path.insert(0, 'backend/vendor_mithi');"
                "from mithi_tts import frontend as fe; fe._init_g2p('hi'); print(len(fe._g2p['hi']('जहाज़ तैयार है')[0]) > 5)")
        r = subprocess.run([sys.executable, "-B", "-c", code], cwd=Path(__file__).resolve().parents[1],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual(r.stdout.strip(), "True", r.stderr[-800:])


class MithiForNewUsers(unittest.TestCase):
    """The download in Settings has to bring what the voice needs; with only the
    listed packages it said "missing: transformers, safetensors" for ever."""

    def setUp(self):
        import tempfile
        from pathlib import Path

        from backend import mithi_service as m

        self.m, self.dir = m, Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(m, "MODEL_DIR", self.dir / "mithi-v2-flash"))
        self.enterContext(mock.patch.object(m, "ONNX_DIR", self.dir / "mithi-v2-flash-onnx" / "onnx"))
        self.enterContext(mock.patch.dict(m._state.install))

    def have(self, *names):
        return mock.patch("backend.mithi_service.importlib.util.find_spec", side_effect=lambda n: object() if n in names else None)

    LISTED = ("onnxruntime", "sentencepiece", "soundfile", "misaki", "espeakng_loader", "phonemizer", "spacy", "num2words")

    def test_the_listed_packages_are_enough(self):
        with self.have(*self.LISTED):
            self.assertEqual(self.m.missing_dependencies(), [])
            names = {f[0] for f in self.m.wanted_files()}
            self.assertIn("onnx/kokoro_decode.onnx.data", names)
            self.assertNotIn("run.py", names)  # no downloaded program code
        with self.have(*self.LISTED[1:]):
            self.assertEqual(self.m.missing_dependencies(), ["onnxruntime"])

    def test_download_then_installed(self):
        def fake(url, dest, size, on_chunk, sha=None):
            self.assertTrue(url.startswith("https://huggingface.co/"))
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(dest, "wb") as fh:
                fh.truncate(size)
            on_chunk(size // 2)
            on_chunk(size - size // 2)

        small = [(r, p, 10, u, h) for r, p, _s, u, h in self.m.wanted_files()]
        with self.have(*self.LISTED), mock.patch.object(self.m, "wanted_files", return_value=small), \
                mock.patch.object(self.m, "_download_file", side_effect=fake):
            self.assertFalse(self.m.is_installed())
            self.m._install_worker(False)
            self.assertEqual((self.m._state.install["state"], self.m._state.install["percent"]), ("ready", 100.0), self.m._state.install)
            self.assertTrue(self.m.is_installed())
            self.assertTrue(self.m.onnx_available())

    def test_a_file_that_is_not_the_expected_one_is_not_kept(self):
        class Answer:
            status_code = 200
            __enter__ = lambda s: s  # noqa: E731
            __exit__ = lambda s, *a: None  # noqa: E731
            raise_for_status = lambda s: None  # noqa: E731
            iter_content = lambda s, chunk_size: [b"12345"]  # noqa: E731

        dest = self.dir / "x.onnx"
        with mock.patch("requests.get", return_value=Answer()):
            with self.assertRaises(OSError):
                self.m._download_file("https://huggingface.co/x", dest, 5, lambda n: None, "0" * 64)
            self.assertEqual(list(self.dir.iterdir()), [])
            self.m._download_file("https://huggingface.co/x", dest, 5, lambda n: None, hashlib.sha256(b"12345").hexdigest())
        self.assertEqual(dest.read_bytes(), b"12345")



class VoiceListTest(unittest.TestCase):
    def test_no_voice_is_called_installed_on_a_computer_that_does_not_have_it(self):
        from backend import tts_providers

        for make in (tts_providers._kokoro, tts_providers._piper):
            self.assertNotIn("already installed", " ".join(make()["notes"]))


if __name__ == "__main__":
    unittest.main()
