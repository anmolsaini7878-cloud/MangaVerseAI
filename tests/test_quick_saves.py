"""Two things saved at the same moment: both are there afterwards."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest
from concurrent.futures import ThreadPoolExecutor

from backend import content_filter, library, secure_store, story_intel


def at_once(fn, n: int = 40):
    with ThreadPoolExecutor(12) as pool:
        for f in [pool.submit(fn, i) for i in range(n)]:
            f.result()


class QuickSaves(unittest.TestCase):
    def test_lines_kept_or_dropped(self):
        d = library._manga_dir("f" * 32)  # noqa: SLF001
        at_once(lambda i: content_filter.save_override(d, i + 1, f"line number {i}", "drop"))
        self.assertEqual(len(content_filter.load_overrides(d)), 40)

    def test_a_name_corrected_while_the_memory_is_extended(self):
        import asyncio
        from unittest.mock import patch

        m = "9" * 32
        story_intel.edit_memory(m, {"characters": [{"name": "Mira", "description": "old"}]})

        def answer(_prompt):  # the reader corrects the name while Gemini (a stand-in) is still answering
            story_intel.edit_memory(m, {"characters": [{"name": "Meera", "description": "the reader's own words"}]})
            return {"characters": [{"name": "Mira", "description": "from the pages", "pages": [1]}], "events": []}

        with patch.object(story_intel, "_ai_ready", lambda: (True, None)), patch.object(story_intel, "reading_boundary", lambda _m: 1), \
                patch.object(story_intel, "page_material", lambda *_a: {1: "Mira opens the door."}), patch.object(story_intel, "_material_block", lambda *_a: "Mira opens the door."), patch.object(story_intel, "_gen_json", answer):
            r = asyncio.run(story_intel.update_memory(m, 1))
        self.assertTrue(r["ok"], r)
        kept = {c["name"]: c for c in story_intel.get_memory(m)["characters"]}
        self.assertEqual(kept["Meera"]["description"], "the reader's own words")

    @unittest.skipUnless(secure_store.secure_storage_available() if hasattr(secure_store, "secure_storage_available") else _sys.platform == "win32", "no secure storage here")
    def test_two_keys(self):
        at_once(lambda i: secure_store.save_secret(f"stand_in_{i}", "value"))
        self.assertTrue(all(secure_store.load_secret(f"stand_in_{i}") == "value" for i in range(40)))
        at_once(lambda i: secure_store.delete_secret(f"stand_in_{i}"))


if __name__ == "__main__":
    unittest.main()
