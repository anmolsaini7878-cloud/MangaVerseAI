"""The parts that are not in the source (backend/parts.py), against a real web server on
this computer that breaks off, answers wrongly and sends other files. No internet here."""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import contextlib
import hashlib
import io
import os
import re
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend import lan, line_ocr, mithi_service, ocr, parts
from backend.main import app

DATA = bytes(range(256)) * 4000  # 1,024,000 bytes


class Web:
    """Serves DATA under every address. ``cut``: so many answers break off half-way."""

    def __init__(self, cut=0, ranges=True, code=None, data=DATA):
        self.cut, self.ranges, self.code, self.data, self.asked = cut, ranges, code, data, []
        web = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                rng = self.headers.get("Range")
                web.asked.append((self.path, rng))
                if web.code:
                    self.send_error(web.code)
                    return
                start = int(re.match(r"bytes=(\d+)-", rng)[1]) if rng and web.ranges else 0
                body = web.data[start:]
                self.send_response(206 if start else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if web.cut > 0:
                    web.cut -= 1
                    self.wfile.write(body[:len(body) // 2])
                    self.close_connection = True
                    return
                self.wfile.write(body)

        self.s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.s.server_port}/some/file.bin"
        threading.Thread(target=self.s.serve_forever, daemon=True).start()

    def close(self):
        self.s.shutdown()
        self.s.server_close()


class Box(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.box = Path(box.name)

    def web(self, **k):
        w = Web(**k)
        self.addCleanup(w.close)
        return w


class Download(Box):
    def get(self, w, **k):
        self.moved = []
        return parts.download(w.url, self.box / "x.part", self.moved.append, pause=lambda s: None, **k)

    def test_a_broken_connection_goes_on_where_it_stopped(self):
        w = self.web(cut=2)
        self.assertEqual(self.get(w).read_bytes(), DATA)
        self.assertEqual([a[1] for a in w.asked], [None, "bytes=512000-", "bytes=768000-"])
        self.assertEqual(sum(self.moved), len(DATA))

    def test_after_a_restart_only_the_rest_is_fetched(self):
        w = self.web()
        (self.box / "x.part").write_bytes(DATA[:1000])
        self.assertEqual(self.get(w).read_bytes(), DATA)
        self.assertEqual(w.asked[0][1], "bytes=1000-")
        self.assertEqual(sum(self.moved), len(DATA))

    def test_a_server_that_cannot_go_on_starts_again(self):
        w = self.web(cut=1, ranges=False)
        self.assertEqual(self.get(w).read_bytes(), DATA)
        self.assertEqual(sum(self.moved), len(DATA))

    def test_no_connection_says_so_and_ends(self):
        w = self.web(cut=99)
        with self.assertRaisesRegex(parts.PartError, "internet connection"):
            self.get(w)
        self.assertEqual(len(w.asked), parts.TRIES)
        self.assertGreater((self.box / "x.part").stat().st_size, 0)  # kept for the next time

    def test_a_file_that_is_gone_is_not_asked_for_again(self):
        w = self.web(code=404)
        with self.assertRaisesRegex(parts.PartError, "404"):
            self.get(w)
        self.assertEqual(len(w.asked), 1)

    def test_stop_keeps_what_came(self):
        n = []
        with self.assertRaises(parts.Stopped):
            self.get(self.web(), stop=lambda: n.append(1) or len(n) > 2)
        self.assertGreater((self.box / "x.part").stat().st_size, 0)


class Languages(Box):
    def setUp(self):
        super().setUp()
        self.dir = self.box / "models" / "tessdata"
        self.w = self.web()
        sha = hashlib.sha256(DATA).hexdigest()
        real = parts.download
        self.have = ("eng", "osd")
        for m in (mock.patch.object(parts, "LOCAL_TESSDATA_DIR", self.dir),
                  mock.patch.object(parts, "TESSDATA", {n: (r, len(DATA), sha) for n, (r, _s, _h) in parts.TESSDATA.items()}),
                  mock.patch.object(parts, "download", lambda url, p, mv, st: real(self.w.url + "/" + url.rsplit("/", 1)[-1], p, mv, st, lambda s: None)),
                  mock.patch.object(ocr, "available_languages", side_effect=lambda: self.have),
                  mock.patch.object(parts, "_broken", return_value=[]), mock.patch.object(parts, "_quick_copies"),
                  mock.patch.object(ocr, "use_new_data")):
            m.start()
            self.addCleanup(m.stop)

    def get(self):
        return parts.get(["languages"], lambda s: None)

    def names(self):
        return {p.name.split(".")[0] for p in self.dir.glob("*.traineddata")}

    def test_every_language_comes_and_english_last(self):
        self.assertEqual(self.get(), {})
        self.assertEqual(self.names(), set(parts.TESSDATA))
        self.assertTrue(self.w.asked[-1][0].endswith("/eng.traineddata"))
        self.assertFalse(self.dir.with_name("tessdata.part").exists())
        ocr.use_new_data.assert_called()

    def test_the_size_told_before_is_what_comes(self):
        told = next(p for p in parts.status()["parts"] if p["id"] == "languages")["download_bytes"]
        self.get()
        self.assertEqual((told, len(self.w.asked)), (len(DATA) * len(parts.TESSDATA), len(parts.TESSDATA)))

    def test_what_is_there_is_not_fetched_again(self):
        self.get()
        self.have = tuple(parts.TESSDATA)
        self.w.asked.clear()
        self.assertEqual(self.get(), {})
        self.assertEqual(self.w.asked, [])

    def test_a_changed_file_is_never_installed(self):
        self.w.data = DATA[:-1] + b"?"
        self.assertIn("unchanged", self.get()["languages"])
        self.assertEqual(self.names(), set())

    def test_a_working_file_of_the_person_stays_a_damaged_one_is_set_aside(self):
        self.dir.mkdir(parents=True)
        (self.dir / "kor.traineddata").write_bytes(b"my own")
        (self.dir / "jpn.traineddata").write_bytes(b"damaged")
        self.have = ("eng", "kor", "jpn")
        with mock.patch.object(parts, "_broken", return_value=["jpn"]):
            self.assertEqual(self.get(), {})
        self.assertEqual((self.dir / "kor.traineddata").read_bytes(), b"my own")
        self.assertEqual((self.dir / "jpn.traineddata").read_bytes(), DATA)
        self.assertEqual([p.read_bytes() for p in self.dir.glob("jpn.traineddata.damaged-*")], [b"damaged"])


class Folder(Box):
    """Tesseract really looks into the folder with the languages."""

    def use(self, theirs):
        mine = self.box / "mine"
        mine.mkdir(exist_ok=True)
        for n in ("eng", "jpn"):
            (mine / f"{n}.traineddata").write_bytes(b"x")
        with mock.patch.object(ocr, "LOCAL_TESSDATA_DIR", mine), mock.patch.dict(os.environ):
            os.environ.pop("TESSDATA_PREFIX", None)
            if theirs is not None:
                other = self.box / "other"
                other.mkdir()
                for n in theirs:
                    (other / f"{n}.traineddata").write_bytes(b"x")
                os.environ["TESSDATA_PREFIX"] = str(other)
            ocr._use_local_tessdata()
            return Path(os.environ["TESSDATA_PREFIX"]).name

    def test_the_apps_own_folder(self):
        self.assertEqual(self.use(None), "mine")

    def test_a_computer_wide_folder_without_japanese_does_not_hide_it(self):
        self.assertEqual(self.use(["eng"]), "mine")

    def test_a_computer_wide_folder_with_everything_is_respected(self):
        self.assertEqual(self.use(["eng", "jpn", "fra"]), "other")


class Pinned(unittest.TestCase):
    def test_every_address_is_a_fixed_version_with_a_checksum(self):
        for name, ((_repo, rev), size, sha) in parts.TESSDATA.items():
            self.assertRegex(rev, r"^[0-9a-f]{40}$")
            self.assertRegex(sha, r"^[0-9a-f]{64}$")
            self.assertGreater(size, 10 ** 6, name)
        for uses in (True, False):
            with mock.patch.object(mithi_service, "_uses_onnx", return_value=uses):
                for rel, _p, _size, url, sha in mithi_service.wanted_files():
                    self.assertRegex(url, r"/resolve/[0-9a-f]{40}/", rel)
                    self.assertRegex(sha or "", r"^[0-9a-f]{64}$", rel)

    def test_the_list_for_people_is_the_list_of_the_program(self):
        from backend import get_ocr_models

        text = (Path(parts.__file__).parent.parent / "docs" / "MODELS.md").read_text(encoding="utf-8")
        used = [h for _r, _s, h in parts.TESSDATA.values()] + [f[2] for f in get_ocr_models.FILES.values()] + [f[2] for f in mithi_service.ONNX_FILES]
        self.assertEqual([h for h in used if h not in text], [])

    def test_every_language_the_app_offers_is_covered(self):
        from backend.config import SUPPORTED_OCR_LANGS

        self.assertLessEqual(set(SUPPORTED_OCR_LANGS), set(parts.TESSDATA))


class InTheApp(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app, headers={"Origin": "http://localhost:5173"})
        for k, v in {"state": "idle", "errors": {}}.items():
            parts._set(**{k: v})

    def wait(self):
        for _ in range(200):
            j = self.c.get("/api/parts").json()["job"]
            if j["state"] != "running":
                return j
            time.sleep(0.02)
        self.fail("still running")

    def test_looking_fetches_nothing(self):
        with mock.patch.object(parts, "download", side_effect=AssertionError), mock.patch.object(mithi_service, "install", side_effect=AssertionError):
            s = self.c.get("/api/parts").json()
        self.assertEqual([p["id"] for p in s["parts"]], list(parts.ORDER))

    def test_wrong_names_are_refused(self):
        for body in ({}, {"parts": []}, {"parts": ["x"]}, {"parts": "voice"}, {"parts": [1]}):
            self.assertEqual(self.c.post("/api/parts/install", json=body).status_code, 422)

    def test_one_that_fails_is_told_and_the_others_go_on(self):
        done = []

        def bad(*a):
            raise parts.PartError("no connection")
        with mock.patch.dict(parts.DO, {"languages": bad, "line_reader": lambda *a: done.append(1)}):
            self.c.post("/api/parts/install", json={"parts": ["languages", "line_reader"]})
            j = self.wait()
        self.assertEqual((j["state"], j["errors"], done), ("error", {"languages": "no connection"}, [1]))

    def test_an_unknown_mistake_does_not_look_like_work(self):
        with mock.patch.dict(parts.DO, {"languages": mock.Mock(side_effect=KeyError("x"))}):
            self.c.post("/api/parts/install", json={"parts": ["languages"]})
            self.assertEqual(self.wait()["state"], "error")

    def test_a_phone_cannot_start_it(self):
        self.assertTrue(lan.host_only("POST", "/api/parts/install"))

    def test_the_line_reader_looks_again(self):
        with mock.patch.object(line_ocr, "_broken", "old trouble"):
            line_ocr.look_again()
            self.assertIsNone(line_ocr._broken)


class Launcher(Box):
    def run_it(self, argv, answers):
        todo = [{"id": n, "title": n, "what": "", "licence": "", "source": "", "installed": False, "download_bytes": 10 ** 6, "missing": [], "problem": None}
                for n in parts.ORDER]
        asked, got = iter(answers), []

        def answer(_q):
            a = next(asked, None)
            if a is None:
                raise EOFError
            return a
        with mock.patch.object(parts, "status", return_value={"parts": todo}), mock.patch("builtins.input", answer), \
             mock.patch.object(parts, "NO_THANKS", self.box / "m" / "not-now.txt"), \
             mock.patch.object(parts, "get", lambda names, *a: got.extend(names) or {}), contextlib.redirect_stdout(io.StringIO()):
            parts.main(argv)
        return got

    def test_enter_means_everything(self):
        self.assertEqual(self.run_it([], ["", ""]), list(parts.ORDER))

    def test_no_is_respected_and_not_asked_again(self):
        self.assertEqual(self.run_it(["--ask-once"], ["n", "n"]), [])
        self.assertEqual(self.run_it(["--ask-once"], ["", ""]), [])

    def test_nobody_there_fetches_nothing(self):
        self.assertEqual(self.run_it(["--ask-once"], []), [])
        self.assertEqual(self.run_it(["--ask-once"], ["", ""]), list(parts.ORDER))  # silence was no "no": asked again


if __name__ == "__main__":
    unittest.main()
