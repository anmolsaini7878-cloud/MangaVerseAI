"""The complete backup: nothing missing, no key in it, no way to lose the
present library with it (27 Dec). Every case runs in its own temp folders."""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests import _testenv  # noqa: F401
from fastapi.testclient import TestClient
from backend import full_backup as fb
from backend.main import app

A, B = "a" * 32, "b" * 32
KEY = "AIza" + "SyBACKUPTEST0123456789abcdefghijklm"


def put(p: Path, v) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(v if isinstance(v, bytes) else json.dumps(v, ensure_ascii=False).encode())


def library(root: Path, mid: str, note: str) -> tuple[Path, Path]:
    d, u = root / "data", root / "uploads"
    put(d / "library/index.json", {mid: {"manga_id": mid, "title": "राजा " + note, "source_type": "pdf", "original_filename": "k.pdf",
        "stored_path": str(u / f"{mid}.pdf"), "cover_path": str(d / "manga" / mid / "cover.jpg"), "page_count": 1, "meta": {"pdf_path": str(u / f"{mid}.pdf")}}})
    put(d / f"manga/{mid}/cover.jpg", b"\xff\xd8cover")
    put(d / f"manga/{mid}/ocr/page-0001.json", {"text": "corrected"})
    put(u / f"{mid}.pdf", b"%PDF-1.4 " + note.encode())
    put(u / f"{mid}.json", {"stored_name": f"{mid}.pdf"})
    put(d / f"books/{mid}/book.json", {"book_id": mid})
    put(d / f"books/{mid}/marks.json", {"marks": [{"id": "1", "text": note}]})
    put(d / f"magic_paste/{mid}/session.json", {"id": mid})
    put(d / f"userdata/{mid}.json", {"notes": [note]})
    put(d / f"progress/{mid}.json", {"page_number": 7})
    put(d / f"story/{mid}/ai_narration_hi.json", [note])
    put(d / "translation/cache.json", {"x": note})
    put(d / f"_trash/{mid}/entry.json", {"manga_id": mid, "moved": {"manga": str(d / "manga" / mid), "upload_file": str(u / "t.pdf"), "evil": "C:/Windows/x"},
                                          "entry": {"manga_id": mid, "title": "t", "stored_path": None, "cover_path": str(d / "manga" / mid / "cover.jpg")}})
    put(d / "settings.json", {"theme": note, "consent_mode": "none" if mid == B else "persistent", "gemini_api_key": KEY})
    put(d / "secrets.json", {"k": KEY + note})
    put(d / "lan.json", {"pin_hash": note})
    put(d / "audio/mithi/x.wav", b"RIFF")
    return d, u


def tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*")
            if p.is_file() and not re.search(r"(^|/)_(restore|before_restore)", p.relative_to(root).as_posix())}


class Case(unittest.TestCase):
    def setUp(self):
        self.t = Path(tempfile.mkdtemp(prefix="mv-fb-"))
        self.addCleanup(shutil.rmtree, self.t, True)
        self.src, self.dst = self.t / "old pc", self.t / "new pc"
        library(self.src, A, "old")
        library(self.dst, B, "mine")
        self.zip = self.at(self.src, lambda: b"".join(fb.stream()))

    def at(self, root, fn):
        with mock.patch.object(fb, "DATA_DIR", root / "data"), mock.patch.object(fb, "UPLOAD_DIR", root / "uploads"):
            return fn()

    def upload(self, data: bytes):
        p = fb.upload_path()
        p.write_bytes(data)
        return fb.check(p)

    def rebuild(self, change) -> bytes:
        """A backup changed by hand, with a list that fits."""
        with zipfile.ZipFile(io.BytesIO(self.zip)) as z:
            files = {n: z.read(n) for n in z.namelist() if n != fb.MANIFEST}
            m = json.loads(z.read(fb.MANIFEST))
        change(files, m)
        m["files"] = {n: [len(b), hashlib.sha256(b).hexdigest()] for n, b in files.items()}
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for n, b in files.items():
                z.writestr(n, b)
            z.writestr(fb.MANIFEST, json.dumps(m))
        return out.getvalue()


class Content(Case):
    def test_everything_of_the_person_and_no_secret(self):
        with zipfile.ZipFile(io.BytesIO(self.zip)) as z:
            self.assertIsNone(z.testzip())
            names = set(z.namelist())
            allbytes = b"".join(z.read(n) for n in names)
        for n in (f"uploads/{A}.pdf", f"data/manga/{A}/ocr/page-0001.json", f"data/books/{A}/marks.json", f"data/userdata/{A}.json",
                  f"data/progress/{A}.json", f"data/story/{A}/ai_narration_hi.json", "data/translation/cache.json", "data/settings.json"):
            self.assertIn(n, names)
        self.assertNotIn(KEY.encode(), allbytes)
        for n in ("data/secrets.json", "data/lan.json", "data/audio/mithi/x.wav"):
            self.assertNotIn(n, names)

    def test_every_data_folder_of_the_app_is_decided(self):
        """A new kind of data must be put on one of the two lists."""
        src = Path(fb.__file__).parent
        used = set()
        for f in src.glob("*.py"):
            used |= set(re.findall(r'^\s*[A-Z_]+(?:: Path)? = DATA_DIR / "([^"]+)"', f.read_text(encoding="utf-8"), re.M))
        self.assertGreater(len(used), 15)
        self.assertEqual(used - set(fb.DATA_DIRS) - set(fb.DATA_FILES) - set(fb.NOT_INCLUDED), set())


class Restore(Case):
    def test_to_another_computer_and_undo(self):
        def run():
            before = tree(self.dst)
            r = self.upload(self.zip)
            self.assertEqual((r["counts"], r["now"]), ({"manga": 1, "books": 1, "magic": 1},) * 2)
            self.assertEqual(tree(self.dst), before)  # checking changes nothing
            fb.prepare(r["upload"])
            self.assertEqual(tree(self.dst), before)  # nor does unpacking
            self.assertTrue(fb.apply_pending()["ok"])
            now = tree(self.dst)
            for n in (f"uploads/{A}.pdf", f"data/books/{A}/marks.json", f"data/userdata/{A}.json", f"data/progress/{A}.json"):
                self.assertEqual(now[n], tree(self.src)[n])
            self.assertFalse([n for n in now if B in n])
            e = json.loads(now["data/library/index.json"])[A]
            self.assertEqual((e["stored_path"], e["meta"]["pdf_path"]), (str(fb.UPLOAD_DIR / f"{A}.pdf"),) * 2)
            self.assertTrue(Path(e["cover_path"]).is_file())
            self.assertEqual(e["title"], "राजा old")
            for n in ("data/secrets.json", "data/lan.json", "data/audio/mithi/x.wav"):
                self.assertEqual(now[n], before[n])
            s = json.loads(now["data/settings.json"])
            self.assertEqual((s["theme"], s["consent_mode"]), ("old", "none"))  # consent stays this computer's
            t = json.loads(now[f"data/_trash/{A}/entry.json"])["moved"]
            self.assertEqual(t, {"manga": str(fb.DATA_DIR / "manga" / A), "upload_file": str(fb.UPLOAD_DIR / "t.pdf")})
            self.assertIsNone(fb.apply_pending())  # once only
            self.assertTrue(fb.status()["can_undo"])
            fb.request_undo()
            self.assertTrue(fb.apply_pending()["ok"])
            self.assertEqual(tree(self.dst), before)
            r = TestClient(app).post("/api/backup/full/undo", json={"confirm": True})  # and forward again, by its address
            self.assertEqual(r.status_code, 200, r.text)
            self.assertTrue(fb.apply_pending()["ok"])
            self.assertEqual(tree(self.dst), now)
        self.at(self.dst, run)

    def test_into_an_empty_installation(self):
        empty = self.t / "fresh"
        (empty / "data").mkdir(parents=True)

        def run():
            fb.prepare(self.upload(self.zip)["upload"])
            self.assertTrue(fb.apply_pending()["ok"])
            self.assertEqual(fb.counts(fb.DATA_DIR)["manga"], 1)
        self.at(empty, run)

    def test_an_error_at_any_move_leaves_the_present_library(self):
        def run():
            before = tree(self.dst)
            real, n, k = os.rename, [0], 0
            while True:
                fb.prepare(self.upload(self.zip)["upload"])
                n[0] = 0

                def rename(a, b, k=k):
                    n[0] += 1
                    if n[0] == k + 1:
                        raise OSError("disk")
                    return real(a, b)
                with mock.patch.object(fb.os, "rename", rename):
                    r = fb.apply_pending()
                if r["ok"]:
                    break
                self.assertIn("put back", r["error"])
                self.assertEqual(tree(self.dst), before, k)
                k += 1
            self.assertGreater(k, 20)
        self.at(self.dst, run)

    def test_a_power_cut_at_any_move(self):
        class Off(BaseException):
            pass

        def run():
            before = tree(self.dst)
            real = os.rename
            for k in range(0, 24, 3):
                fb.prepare(self.upload(self.zip)["upload"])
                n = [0]

                def rename(a, b):
                    n[0] += 1
                    if n[0] == k + 1:
                        raise Off
                    return real(a, b)
                with mock.patch.object(fb.os, "rename", rename), self.assertRaises(Off):
                    fb.apply_pending()
                r = fb.apply_pending()  # the next start
                self.assertFalse(r["ok"])
                self.assertEqual(tree(self.dst), before, k)
                self.assertIsNone(fb.pending())
        self.at(self.dst, run)

    def test_cancel_while_the_state_is_being_read(self):
        """(28 Dec: Windows does not delete a file somebody is reading; the restore stayed planned.)"""
        go, failed = [True], []

        def look():
            while go:
                fb.status()
        readers = [threading.Thread(target=look) for _ in range(3)]
        [t.start() for t in readers]
        try:
            for _ in range(60):
                try:
                    fb._write_json(fb._stage() / "ready.json", {"kind": "undo", "at": "x"})  # noqa: SLF001
                    fb.cancel()
                except OSError as e:
                    failed.append(repr(e))
                self.assertIsNone(fb.pending())
        finally:
            go.clear()
            [t.join() for t in readers]
        self.assertEqual(failed, [])

    def test_cancel(self):
        def run():
            before = tree(self.dst)
            up = self.upload(self.zip)["upload"]
            fb.prepare(up)
            with self.assertRaises(fb.FullBackupError):
                fb.prepare(up)
            fb.cancel()
            self.assertIsNone(fb.apply_pending())
            self.assertEqual(tree(self.dst), before)
        self.at(self.dst, run)


class Refused(Case):
    def refuse(self, data: bytes, says: str = ""):
        def run():
            before = tree(self.dst)
            with self.assertRaises(fb.FullBackupError) as e:
                fb.prepare(self.upload(data)["upload"])
            self.assertIn(says, str(e.exception))
            self.assertEqual(tree(self.dst), before)
            self.assertIsNone(fb.pending())
        self.at(self.dst, run)

    def test_cut_off_or_damaged(self):
        for cut in (0, 10, len(self.zip) // 2, len(self.zip) - 1, len(self.zip) - 60):
            self.refuse(self.zip[:cut])
        i = self.zip.index(b"%PDF-1.4 old")
        self.refuse(self.zip[:i + 9] + b"X" + self.zip[i + 10:], "damaged")
        self.refuse(b"not a zip at all")

    def test_other_zip_files(self):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            z.writestr("page1.jpg", b"x")
        self.refuse(out.getvalue(), "not a complete MangaVerse backup")
        self.refuse(self.rebuild(lambda f, m: m.update(version=99)), "newer")
        self.refuse(self.rebuild(lambda f, m: m.update(format="x")))

    def test_names_that_lead_elsewhere(self):
        for name in ("data/../../evil.txt", "../evil", "/etc/x", "C:/x", "data/books/..\\..\\x", "data/secrets.json", "data/lan.json", "data/books/x/secrets.json",
                     "data/books/CON", "data/books/a./b", "uploads/sub/x.pdf", "data/unknown/x", "other/x", "data/books/a:b", "data/books//x", "data/audio/x.wav"):
            self.refuse(self.rebuild(lambda f, m, name=name: f.update({name: b"x"})), "does not belong")
        self.refuse(self.rebuild(lambda f, m: f.update({f"data/books/{A}/BOOK.json": b"{}"})), "does not belong")

    def test_links_and_wrong_lists(self):
        buf = io.BytesIO(self.zip)
        with zipfile.ZipFile(buf, "a") as z:
            i = zipfile.ZipInfo("data/books/link")
            i.external_attr = 0o120777 << 16
            z.writestr(i, "C:/")
        self.refuse(buf.getvalue(), "does not belong")
        buf = io.BytesIO(self.zip)
        with zipfile.ZipFile(buf, "a") as z:
            z.writestr("data/books/extra.json", "{}")
        self.refuse(buf.getvalue(), "not as listed")

    def test_unreadable_library_list(self):
        for bad in (b"[]", b"{", b'{"x": {}}', json.dumps({A: {"manga_id": B, "title": "t", "source_type": "pdf"}}).encode()):
            self.refuse(self.rebuild(lambda f, m, bad=bad: f.update({"data/library/index.json": bad})), "library list")

    def test_paths_inside_the_list_cannot_lead_out(self):
        def evil(f, m):
            d = json.loads(f["data/library/index.json"])
            d[A].update(stored_path="C:/Windows/win.ini", cover_path="..\\..\\secrets.json")
            f["data/library/index.json"] = json.dumps(d).encode()

        def run():
            fb.prepare(self.upload(self.rebuild(evil))["upload"])
            fb.apply_pending()
            e = json.loads((fb.DATA_DIR / "library/index.json").read_text(encoding="utf-8"))[A]
            self.assertEqual((e["stored_path"], e["cover_path"]), (None, None))
        self.at(self.dst, run)

    def test_no_room(self):
        def run():
            with mock.patch.object(fb, "free_bytes", return_value=10):
                with self.assertRaises(fb.FullBackupError) as e:
                    self.upload(self.zip)
            self.assertIn("free disk space", str(e.exception))
        self.at(self.dst, run)

    def test_upload_names(self):
        for bad in ("", "../x", "upload-1", None):
            with self.assertRaises(fb.FullBackupError):
                fb.prepare(bad)


SCRIPT = r'''
import sys, json
from fastapi.testclient import TestClient
from backend.main import app
c = TestClient(app)
step, path = sys.argv[1], sys.argv[2]
if step == "make":
    b = c.post("/api/books/import-text", json={"text": "Chapter 1\n\nHello there.\n\nGood bye.", "title": "Moved"}).json()["book_id"]
    c.post(f"/api/marks/book/{b}", json={"type": "note", "anchor": "1", "text": "my note"})
    c.put(f"/api/books/{b}/progress", json={"chapter": 0, "paragraph": 1})
    c.post("/api/pronunciations", json={"term": "Kael", "say_as": "Kayl"})
    open(path, "wb").write(c.get("/api/backup/full").content)
elif step == "load":
    assert c.post("/api/backup/full/restore", json={"upload": "x"}).status_code == 400
    assert c.post("/api/backup/full/check", content=b"PK junk").status_code == 400
    r = c.post("/api/backup/full/check", content=open(path, "rb").read()); assert r.status_code == 200, r.text
    assert c.post("/api/backup/full/restore", json={"upload": r.json()["upload"], "confirm": True}).json()["restart_needed"]
    assert c.get("/api/books").json()["books"] == []
    assert c.get("/api/backup/full/status").json()["pending"] == "restore"
else:
    s = c.get("/api/backup/full/status").json(); assert s["last"]["ok"] and s["can_undo"], s
    b = c.get("/api/books").json()["books"]; assert b[0]["title"] == "Moved" and b[0]["progress"]["paragraph"] == 1, b
    assert c.get(f"/api/marks/book/{b[0]['book_id']}").json()["marks"][0]["text"] == "my note"
    assert c.get("/api/pronunciations").json()[0]["say_as"] == "Kayl"
'''


class RealApp(unittest.TestCase):
    def test_from_one_installation_to_another_with_a_real_restart(self):
        with tempfile.TemporaryDirectory(prefix="mv-fb-") as t:
            for step, pc in (("make", "one"), ("load", "two"), ("after", "two")):
                env = dict(os.environ, MANGAVERSE_DATA_DIR=f"{t}/{pc}/data", MANGAVERSE_UPLOAD_DIR=f"{t}/{pc}/uploads", PYTHONUTF8="1")
                p = subprocess.run([sys.executable, "-c", SCRIPT, step, f"{t}/b.zip"], cwd=Path(__file__).parent.parent, env=env,
                                   capture_output=True, text=True, encoding="utf-8", timeout=120, stdin=subprocess.DEVNULL)
                self.assertEqual(p.returncode, 0, p.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
