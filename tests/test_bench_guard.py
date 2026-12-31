"""The measurement scripts refuse to run against a data folder inside the project.

2026-12-13: a helper imported ``backend`` before bench_readers' ``_testenv``
import, so the benchmark wrote 3 manga + 3 books into the real ``data/``.
Both bench_readers.py and bench_magic_vs_manga.py now call
``tests/_bench_guard.refuse_real_data`` with the folder the ALREADY-IMPORTED
app uses. These tests never touch the real ``data/``: the accident is replayed
with a throwaway folder inside the project (tests/_bench_guard_scratch), removed after.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = ("bench_readers", "bench_magic_vs_manga")


def _replay_accident(script: str, optimize: bool = False) -> tuple[subprocess.CompletedProcess, str]:
    """backend imported FIRST, pointing at a folder inside the project (as the
    real data/ is), then the benchmark is started - exactly the old helper."""
    tmp = os.path.join(ROOT, "tests", "_bench_guard_scratch")
    shutil.rmtree(tmp, ignore_errors=True)
    env = dict(os.environ, MANGAVERSE_DATA_DIR=os.path.join(tmp, "data"),
               MANGAVERSE_UPLOAD_DIR=os.path.join(tmp, "uploads"), PYTHONIOENCODING="utf-8")
    code = ("import sys, runpy; sys.path.insert(0, '.'); import backend.main; "
            f"sys.argv = ['{script}', 'guard_test']; runpy.run_module('tests.{script}', run_name='__main__')")
    args = [sys.executable] + (["-O"] if optimize else []) + ["-c", code]
    r = subprocess.run(args, cwd=ROOT, env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    return r, tmp


def _imported_anything(tmp: str) -> list[str]:
    found = []
    lib = os.path.join(tmp, "data", "library", "index.json")
    if os.path.exists(lib) and "bench" in open(lib, encoding="utf-8").read():
        found.append("a bench manga in the library")
    for sub in ("books", "magic_paste"):
        d = os.path.join(tmp, "data", sub)
        if os.path.isdir(d) and os.listdir(d):
            found.append(f"data/{sub}/ is not empty")
    return found


class BenchGuard(unittest.TestCase):
    def test_rule(self):
        from _bench_guard import refuse_real_data
        with tempfile.TemporaryDirectory() as project:
            with self.assertRaises(SystemExit):
                refuse_real_data(os.path.join(project, "data"), project)
            with self.assertRaises(SystemExit):
                refuse_real_data(project, project)
            with tempfile.TemporaryDirectory() as elsewhere:
                refuse_real_data(os.path.join(elsewhere, "data"), project)  # a test folder: allowed

    def test_sandboxed_import_passes(self):
        from backend.config import DATA_DIR
        self.assertFalse(os.path.realpath(str(DATA_DIR)).startswith(os.path.realpath(ROOT) + os.sep))
        import importlib
        for s in SCRIPTS:
            with self.subTest(script=s):
                importlib.import_module(f"tests.{s}")  # the guard runs at import; must not stop here

    def test_the_2026_12_13_accident_is_refused(self):
        for s in SCRIPTS:
            for optimize in (False, True):  # -O: an assert-based check would be skipped
                with self.subTest(script=s, optimize=optimize):
                    r, tmp = _replay_accident(s, optimize)
                    try:
                        self.assertNotEqual(r.returncode, 0, r.stdout[-400:])
                        self.assertIn("refusing to run", r.stderr + r.stdout)
                        self.assertEqual(_imported_anything(tmp), [])
                    finally:
                        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
