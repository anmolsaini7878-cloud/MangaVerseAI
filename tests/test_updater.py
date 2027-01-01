"""Updates (backend/updater.py, tools/make_release.py): real packages made with git, a real web
server on this computer instead of GitHub, and real program folders. No internet here."""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend import lan, updater
from backend.main import app

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import make_release  # noqa: E402

GIT = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "-c", "core.autocrlf=false", "-c", "commit.gpgsign=false"]


class GitHub:
    """Answers like api.github.com/…/releases/latest and serves the release's files."""

    def __init__(self, folder: Path):
        self.folder, self.code, self.release, self.asked, self.cut = folder, 200, {}, [], 0
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                me.asked.append(self.path)
                name = self.path.rsplit("/", 1)[-1]
                data = json.dumps(me.release).encode() if name == "latest" else (me.folder / name).read_bytes() if (me.folder / name).is_file() else None
                code = me.code if name == "latest" else 200 if data is not None else 404
                start = int(self.headers["Range"][6:-1]) if self.headers.get("Range") else 0
                body = (data or b"")[start:]
                self.send_response(206 if start else code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if me.cut and name.endswith(".zip"):
                    me.cut -= 1
                    self.wfile.write(body[:len(body) // 2])
                    self.close_connection = True
                    return
                self.wfile.write(body)

        self.s = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.base = f"http://127.0.0.1:{self.s.server_port}"
        threading.Thread(target=self.s.serve_forever, daemon=True).start()

    def publish(self, version: str):
        names = [p.name for p in self.folder.iterdir()]
        self.release = {"tag_name": f"v{version}", "body": "What changed", "html_url": f"{self.base}/page",
                        "assets": [{"name": n, "browser_download_url": f"{self.base}/dl/{n}"} for n in names]}


def source(d: Path, version: str, files: dict[str, str]) -> None:
    """A small program in a git repository, committed."""
    if not (d / ".git").exists():
        d.mkdir()
        subprocess.run([*GIT, "init", "-q"], cwd=d, check=True)
    all_ = {"backend/main.py": "app = 1\n", "RUN_MANGAVERSE.ps1": "# start\n", "backend/config.py": f'APP_VERSION = "{version}"\n',
            "MANGAVERSEAI_CHANGELOG.md": f"# C\n\n### today, a title ({version})\n\n- new in {version}\n\n### before, old (0.0.1)\n\n- old\n", **files}
    for p in [p for p in d.rglob("*") if p.is_file() and ".git" not in p.parts]:
        p.unlink()
    for name, text in all_.items():
        (d / name).parent.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(text, encoding="utf-8", newline="\n")
    subprocess.run([*GIT, "add", "-A"], cwd=d, check=True)
    subprocess.run([*GIT, "commit", "-qm", version], cwd=d, check=True)


class Updates(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(make_release, "FROM", "1.0.0")
        p.start()
        self.addCleanup(p.stop)
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        d = Path(t.name)
        self.src, self.out, self.prog, self.data = d / "src", d / "out", d / "prog", d / "data"
        source(self.src, "1.0.0", {"backend/a.py": "old a\n", "backend/gone.py": "was here\n", "same.txt": "same\n"})
        make_release.make(d / "first", root=self.src)
        with zipfile.ZipFile(d / "first" / "MangaVerseAI-1.0.0.zip") as z:  # a person unpacks version 1.0.0
            z.extractall(d / "x")
        (d / "x" / "MangaVerseAI").rename(self.prog)
        # ... and has things of their own, inside and outside the program folder.
        for f, text in {self.prog / "models/eng.bin": "model", self.prog / ".env": "SECRET", self.prog / "my notes.txt": "mine", self.data / "settings.json": "{}",
                        self.data / "secrets.json": "KEY", self.data / "library/index.json": '["book"]', self.data / "pages/p.png": "picture"}.items():
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(text, encoding="utf-8")
        source(self.src, "1.1.0", {"backend/a.py": "new a\n", "backend/more.py": "more\n", "same.txt": "same\n"})
        make_release.make(self.out, root=self.src)
        self.hub = GitHub(self.out)
        self.addCleanup(self.hub.s.server_close)
        self.addCleanup(self.hub.s.shutdown)
        self.hub.publish("1.1.0")
        updater._set(state="idle", error=None, bytes_done=0, bytes_total=0)
        for p in (mock.patch.multiple(updater, PROJECT_ROOT=self.prog, DATA_DIR=self.data, DIR=d / "updates", APP_VERSION="1.0.0"),
                  mock.patch.dict(os.environ, {"MANGAVERSE_UPDATE_SOURCE": f"{self.hub.base}/releases/latest"}), mock.patch("backend.parts.time.sleep")):
            p.start()
            self.addCleanup(p.stop)

    def files(self, root=None):
        root = root or self.prog
        return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def fetch(self):
        updater.check()
        return updater.fetch(lambda n: None, lambda: False)

    def start(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = updater.main([*args] or ["--before-start"])
        return code, out.getvalue()

    def test_the_whole_way_there_and_back(self):
        before, data = self.files(), self.files(self.data)
        s = updater.check()
        self.assertEqual((s["newer"]["version"], s["newer"]["installable"], s["newer"]["notes"], s["ready"]), ("1.1.0", True, "What changed", None))
        self.assertEqual(self.files(), before, "looking changed something")
        self.hub.cut = 2  # the connection breaks twice; it goes on where it was
        self.assertEqual(updater.fetch(lambda n: None, lambda: False), "1.1.0")
        self.assertEqual(updater.status()["ready"], "1.1.0")
        self.assertEqual(self.files(), before, "fetching changed the program while it runs")
        code, text = self.start()
        self.assertEqual(code, updater.AGAIN, text)
        now = self.files()
        self.assertEqual(now["backend/a.py"], b"new a\n")
        self.assertIn("backend/more.py", now)
        self.assertNotIn("backend/gone.py", now)
        for own in ("models/eng.bin", ".env", "my notes.txt"):
            self.assertEqual(now[own], before[own], own)
        self.assertEqual(self.files(self.data), data, "the library was touched")
        with zipfile.ZipFile(updater.DIR / "data-before-1.1.0.zip") as z:
            self.assertEqual(sorted(z.namelist()), ["library/index.json", "settings.json"], "no key and no page in the copy")
        with mock.patch.object(updater, "APP_VERSION", "1.1.0"):  # the new version runs
            self.assertEqual(self.start()[0], 0, "put in place only once")
            self.assertIsNone(updater.status()["can_go_back_to"], "still on trial")
            self.assertEqual(self.start("--started")[0], 0)
            self.assertEqual(self.start("--failed")[0], 0, "a version that ran once is not taken back by itself")
            self.assertEqual(self.files(), now)
            self.assertEqual(updater.status()["can_go_back_to"], "1.0.0")
            updater.ask_back()
            code, text = self.start()
        self.assertEqual(code, updater.AGAIN, text)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.files(self.data), data)

    def test_a_version_that_does_not_start_is_taken_back(self):
        before = self.files()
        self.fetch()
        self.start()
        code, text = self.start("--failed")
        self.assertEqual(code, updater.AGAIN)
        self.assertIn("did not start", text)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.start()[0], 0, "it must not be put in place again by itself")
        self.assertEqual(self.start("--failed")[0], 0)
        self.assertEqual(updater.status()["last"]["what"], "went back")

    def test_power_off_half_way(self):
        before = self.files()
        self.fetch()
        real, n = updater._put, []

        def put(a, b):
            n.append(b)
            if len(n) == 3:
                raise KeyboardInterrupt  # the process ends here
            real(a, b)

        with mock.patch.object(updater, "_put", put), self.assertRaises(KeyboardInterrupt):
            updater.apply()
        self.assertNotEqual(self.files(), before)
        code, text = self.start()
        self.assertEqual(code, updater.AGAIN, text)
        self.assertEqual(self.files(), before)

    def test_a_file_that_cannot_be_replaced(self):
        before = self.files()
        self.fetch()
        real, n = updater._put, []

        def put(a, b):
            n.append(b)
            if len(n) == 3:
                raise PermissionError("in use")
            real(a, b)

        with mock.patch.object(updater, "_put", put):
            code, text = self.start()
        self.assertEqual(code, 0, "the old version starts")
        self.assertIn("not put in place", text)
        self.assertEqual(self.files(), before)
        self.assertEqual(self.start(), (0, ""))

    def test_a_changed_package_is_never_used(self):
        before = self.files()
        pack = self.out / "MangaVerseAI-1.1.0.zip"
        good = pack.read_bytes()
        updater.check()
        pack.write_bytes(good[:-50] + b"x" * 50)  # not what update.json says
        with self.assertRaisesRegex(updater.UpdateError, "did not arrive unchanged"):
            updater.fetch(lambda n: None, lambda: False)
        self.assertIsNone(updater.status()["ready"])
        pack.write_bytes(good)
        self.fetch()
        (updater.DIR / "new/backend/a.py").write_text("changed while it waited")
        code, text = self.start()
        self.assertEqual(code, 0)
        self.assertIn("changed or is not complete", text)
        self.assertEqual(self.files(), before)

    def test_packages_that_want_to_write_elsewhere(self):
        for bad in ("../evil.py", "models/eng.bin", "Models/x", ".env", ".git/config", "data/settings.json", "C:/x.py", "a/../../b", "/abs", "backend\\x.py",
                    "updates/x", ".venv/x", "backend/x. ", "a//b"):
            self.assertFalse(updater._ours(bad), bad)
            good = {"backend/main.py": b"", "backend/config.py": b"", "RUN_MANGAVERSE.ps1": b"", bad: b"!"}
            p = self.out / "bad.zip"
            with zipfile.ZipFile(p, "w") as z:
                for n, b in good.items():
                    z.writestr("T/" + n, b)
                z.writestr("T/release-files.json", json.dumps({"version": "9.0.0", "files": {n: hashlib.sha256(b).hexdigest() for n, b in good.items()}}))
            with self.assertRaises(updater.UpdateError, msg=bad):
                updater.unpack(p, "9.0.0", updater.DIR / "new")
        for ok in ("backend/main.py", ".github/workflows/ci.yml", ".gitignore", ".env.example", "frontend/src/x.tsx", "docs/library.md"):
            self.assertTrue(updater._ours(ok), ok)

    def test_zips_that_are_no_package(self):
        p = self.out / "x.zip"
        p.write_bytes(b"not a zip")
        with self.assertRaisesRegex(updater.UpdateError, "damaged"):
            updater.unpack(p, "", updater.DIR / "new")
        with zipfile.ZipFile(p, "w") as z:
            z.writestr("T/a", "1")
        with self.assertRaisesRegex(updater.UpdateError, "no list"):
            updater.unpack(p, "", updater.DIR / "new")

    def test_from_a_file_without_internet(self):
        self.hub.code = 500
        code, text = self.start("--from-file", str(self.out / "MangaVerseAI-1.1.0.zip"))
        self.assertEqual(code, updater.AGAIN, text)
        self.assertEqual(self.files()["backend/a.py"], b"new a\n")
        self.assertEqual(self.hub.asked, [])

    def test_github_says_no(self):
        for code, word in ((404, "No release"), (403, "too many"), (500, "500")):
            self.hub.code = code
            s = updater.check()
            self.assertIn(word, s["look_error"])
            self.assertIsNone(s["newer"])
        with mock.patch.object(updater.urllib.request, "urlopen", side_effect=OSError("no net")):
            self.assertIn("could not be reached", updater.check()["look_error"])
        self.hub.code = 200
        for release in ([], {"tag_name": "nightly"}, {"tag_name": "v1.1.0", "assets": None}, {"tag_name": "v0.9.0", "assets": []}):
            self.hub.release = release
            self.assertFalse((updater.check()["newer"] or {}).get("installable"))

    def test_too_old_for_this_step_or_sent_elsewhere(self):
        u = json.loads((self.out / "update.json").read_text())
        (self.out / "update.json").write_text(json.dumps({**u, "from_version": "1.0.5"}))
        s = updater.check()
        self.assertFalse(s["newer"]["installable"])
        self.assertIn("1.0.5", s["newer"]["why_not"])
        (self.out / "update.json").write_text(json.dumps(u))
        for a in self.hub.release["assets"]:
            if a["name"].endswith(".zip"):
                a["browser_download_url"] = "http://example.invalid/x.zip"
        updater.check()
        with self.assertRaisesRegex(updater.UpdateError, "not expected"):
            updater.fetch(lambda n: None, lambda: False)

    def test_only_github_and_only_a_test_server_on_this_computer(self):
        for bad in ("http://10.0.0.1:80/x", "https://example.invalid/", "http://127.0.0.1.example.invalid:80/"):
            with mock.patch.dict(os.environ, {"MANGAVERSE_UPDATE_SOURCE": bad}):
                self.assertEqual(updater._source(), updater.SOURCE)
                self.assertTrue(updater._allowed("https://github.com/a/b"))
                for u in ("http://github.com/a", "https://github.com.example.invalid/a", "https://x@example.invalid/", "file:///c:/x"):
                    self.assertFalse(updater._allowed(u), u)

    def test_a_clone_is_left_to_git(self):
        (self.prog / ".git").mkdir()
        updater.check()
        with self.assertRaisesRegex(updater.UpdateError, "git pull"):
            updater.fetch(lambda n: None, lambda: False)
        updater._write("ready.json", {"version": "1.1.0"})
        self.assertEqual(self.start()[0], 0)

    def test_nothing_is_asked_unless_switched_on(self):
        c = TestClient(app, headers={"Origin": "http://localhost:5173"})
        self.assertEqual(c.get("/api/updates").json()["newer"], None)
        self.assertEqual(self.hub.asked, [])
        self.assertTrue(c.post("/api/updates/daily-on").json()["daily"])
        c.get("/api/updates")
        for t in threading.enumerate():
            if t.name == "updates":
                t.join(10)
        self.assertEqual(c.get("/api/updates").json()["newer"]["version"], "1.1.0")
        n = len(self.hub.asked)
        c.get("/api/updates")
        self.assertEqual(len(self.hub.asked), n, "once a day")
        self.assertEqual(c.post("/api/updates/nonsense").status_code, 404)
        self.assertEqual(c.post("/api/updates/back").status_code, 409)
        self.assertEqual(c.post("/api/updates/fetch").status_code, 200)
        for t in threading.enumerate():
            if t.name == "update":
                t.join(20)
        self.assertEqual(c.get("/api/updates").json()["ready"], "1.1.0")
        self.assertIsNone(c.post("/api/updates/cancel").json()["ready"])

    def test_damaged_notes_do_not_stop_the_app(self):
        updater.DIR.mkdir(parents=True)
        for n in ("found.json", "ready.json", "last.json", "journal.json", "choice.json"):
            for text in ("", "[]", '{"version": 5}', '{"version": "x"}'):
                (updater.DIR / n).write_text(text)
                updater.status()
                self.assertEqual(self.start()[0], 0)

    def test_phones_may_not(self):
        for m, p in (("GET", "/api/updates"), ("POST", "/api/updates/fetch"), ("POST", "/api/updates/back")):
            self.assertTrue(lan.host_only(m, p))


class TheRealRelease(unittest.TestCase):
    """Made from this repository as it is committed."""

    @classmethod
    def setUpClass(cls):
        if not (ROOT / ".git").exists():
            raise unittest.SkipTest("not a git clone: a release is made from a commit")

    def test_every_committed_file_can_be_put_in_place(self):
        names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode().split("\0")
        self.assertEqual([n for n in names if n and not updater._ours(n)], [])

    def test_the_changelog_has_this_version(self):
        from backend.config import APP_VERSION

        self.assertTrue(make_release.notes(APP_VERSION, (ROOT / "MANGAVERSEAI_CHANGELOG.md").read_text(encoding="utf-8")).startswith("- "))


if __name__ == "__main__":
    unittest.main()
