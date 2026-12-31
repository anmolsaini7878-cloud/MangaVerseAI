"""Guard: the test suite must never run against the real user data folders."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import os
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from backend import config  # noqa: E402


@unittest.skipIf(os.environ.get("MANGAVERSE_TEST_USE_REAL_DATA") == "1", "real data deliberately requested")
class TestDataIsolation(unittest.TestCase):
    def test_data_dir_is_not_the_real_one(self):
        self.assertNotEqual(Path(config.DATA_DIR).resolve(), (PROJECT_ROOT / "data").resolve())

    def test_upload_dir_is_not_the_real_one(self):
        self.assertNotEqual(Path(config.UPLOAD_DIR).resolve(), (PROJECT_ROOT / "uploads").resolve())

    def test_child_processes_inherit_isolation(self):
        # Tests that start a real uvicorn server pass os.environ down to it.
        self.assertTrue(os.environ.get("MANGAVERSE_DATA_DIR"))
        self.assertTrue(os.environ.get("MANGAVERSE_UPLOAD_DIR"))


if __name__ == "__main__":
    unittest.main()
