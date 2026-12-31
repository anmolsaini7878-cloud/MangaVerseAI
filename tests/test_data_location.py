"""Everybody's library is their own: outside the program, never shared by accident."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    from . import _testenv  # noqa: F401
except ImportError:
    import _testenv  # type: ignore[import-not-found]  # noqa: F401

from backend import data_location as dl

ROOT = Path(__file__).resolve().parents[1]


class WhereALibraryLies(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.top = Path(os.path.realpath(t.name))
        self.base = self.top / "person" / "MangaVerseAI"

    def program(self, name):
        p = self.top / name
        (p / "backend").mkdir(parents=True)
        (p / "backend" / "main.py").write_text("", encoding="utf-8")
        return p

    def test_a_first_start_gets_an_empty_folder_outside_the_program(self):
        p = self.program("app")
        root = dl.library_root(p, self.base)
        self.assertEqual(root, self.base / "library")
        self.assertNotIn(p, root.parents)
        self.assertEqual([x.name for x in root.iterdir()], [dl.NOTE])

    def test_three_people_have_three_libraries(self):
        p = self.program("app")
        roots = {dl.library_root(p, self.top / who / "MangaVerseAI") for who in ("one", "two", "three")}
        self.assertEqual(len(roots), 3)

    def test_the_same_program_finds_its_library_again_after_an_update(self):
        p = self.program("app")
        root = dl.library_root(p, self.base)
        (root / "data").mkdir()
        (root / "data" / "settings.json").write_text('{"mine": 1}', encoding="utf-8")
        (p / "backend" / "main.py").write_text("# a newer version", encoding="utf-8")
        self.assertEqual(dl.library_root(p, self.base), root)
        self.assertEqual((root / "data" / "settings.json").read_text(encoding="utf-8"), '{"mine": 1}')

    def test_two_copies_side_by_side_never_share(self):
        a, b = self.program("a"), self.program("b")
        ra, rb = dl.library_root(a, self.base), dl.library_root(b, self.base)
        self.assertNotEqual(ra, rb)
        self.assertEqual((dl.library_root(a, self.base), dl.library_root(b, self.base)), (ra, rb))

    def test_a_moved_program_keeps_its_library(self):
        a = self.program("old place")
        root = dl.library_root(a, self.base)
        moved = a.rename(self.top / "new place")
        self.assertEqual(dl.library_root(moved, self.base), root)
        self.assertEqual(json.loads((root / dl.NOTE).read_text(encoding="utf-8"))["program"], str(moved))

    def test_an_unreadable_note_is_never_taken_over(self):
        (self.base / "library").mkdir(parents=True)
        (self.base / "library" / dl.NOTE).write_text("{broken", encoding="utf-8")
        self.assertEqual(dl.library_root(self.program("app"), self.base), self.base / "library-2")
        self.assertEqual((self.base / "library" / dl.NOTE).read_text(encoding="utf-8"), "{broken")

    def test_a_library_already_in_the_program_folder_stays_in_use(self):
        p = self.program("app")
        (p / "data" / "library").mkdir(parents=True)
        (p / "data" / "library" / "index.json").write_text("{}", encoding="utf-8")
        self.assertEqual(dl.library_root(p, self.base), p)
        self.assertFalse(self.base.exists())

    @unittest.skipIf(dl.has_own_library(ROOT), "this program folder holds a library of its own")
    def test_the_app_itself_uses_it(self):
        env = {k: v for k, v in os.environ.items() if k not in ("MANGAVERSE_DATA_DIR", "MANGAVERSE_UPLOAD_DIR")}
        env.update(LOCALAPPDATA=str(self.top / "person"), XDG_DATA_HOME=str(self.top / "person"), HOME=str(self.top / "person"),
                   PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        out = subprocess.run([sys.executable, "-c", "from backend.config import *; print(DATA_DIR, UPLOAD_DIR, LOG_DIR, sep='\\n')"],
                             cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        for line in out.stdout.split("\n")[:3]:
            self.assertIn(self.top / "person", Path(line).parents)
            self.assertNotIn(ROOT, Path(line).parents)


if __name__ == "__main__":
    unittest.main()
