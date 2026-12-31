"""Library index and reading progress under concurrent saves.

Audit 2026-12-14: both saved through ONE fixed temp file ("index.json.tmp",
"<id>.json.tmp") without a lock. FastAPI runs these routes on several worker
threads, so two saves at once (page-turn autosave + another tab, an import
finishing, Story Mode) collided: reproduced 221 failures in 476 concurrent
library touches (WinError 32 / errno 13 / WinError 2) - each one a failed
request and a lost reading position. Progress upsert is load -> change ->
save, so two at once could also drop one change.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import threading
import unittest

from backend.library import INDEX_PATH, library_service
from backend.progress import progress_service
from backend.settings import settings_service


def _run(workers):
    errors: list[str] = []

    def wrap(fn):
        def go():
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - the test counts every failure
                errors.append(f"{type(e).__name__}: {e}")
        return go
    ts = [threading.Thread(target=wrap(w)) for w in workers]
    [t.start() for t in ts]
    [t.join() for t in ts]
    return errors


class ConcurrentSaves(unittest.TestCase):
    def test_library_touches_from_many_threads(self):
        ids = [library_service.create_entry(title=f"c{i}", source_type="images", original_filename="x",
                                            page_count=40, chapter_count=1).manga_id for i in range(4)]

        def reader(mid):
            return lambda: [library_service.touch(mid, current_page=p, total_pages=40) for p in range(1, 41)]
        errors = _run([reader(m) for m in ids])
        self.assertEqual(errors, [], f"{len(errors)} failed saves, e.g. {errors[:2]}")
        saved = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        for m in ids:  # every manga still listed, at its last page
            self.assertEqual(saved[m]["current_page"], 40)

    def test_progress_upserts_keep_every_change(self):
        mid = library_service.create_entry(title="p", source_type="images", original_filename="x",
                                           page_count=60, chapter_count=1).manga_id
        progress_service.upsert(mid, page_number=1)

        def pages():
            for p in range(1, 61):
                progress_service.upsert(mid, page_number=p)

        def direction():
            for _ in range(60):
                progress_service.upsert(mid, reading_direction="rtl")
        errors = _run([pages, pages, direction])
        self.assertEqual(errors, [], f"{len(errors)} failed saves, e.g. {errors[:2]}")
        final = progress_service.get(mid)
        self.assertEqual(final.reading_direction, "rtl", "a concurrent save dropped the reading direction")

    def test_settings_saved_from_many_threads(self):
        # e.g. the voice and the gender filter, saved by two requests at once.
        def voice():
            for _ in range(40):
                settings_service.update(mithi_voice="nakul")

        def gender():
            for _ in range(40):
                settings_service.update(mithi_gender_filter="male")
        errors = _run([voice, gender, voice, gender])
        self.assertEqual(errors, [], f"{len(errors)} failed saves, e.g. {errors[:2]}")

    def test_import_progress_from_many_threads(self):
        # Review finding, reproduced: the stale-entry cleanup walked the shared
        # dict while another import thread added to it -> RuntimeError (497 in 8 s).
        import sys
        import time
        from backend import main
        old = sys.getswitchinterval()
        sys.setswitchinterval(1e-6)  # frequent thread switches: exposes the window quickly
        try:
            for i in range(300):
                main._IMPORT_PROGRESS[f"seed{i}"] = {"updated": time.time()}
            stop = time.time() + 3

            def importer(n):
                def go():
                    i = 0
                    while time.time() < stop:
                        i += 1
                        main._import_progress(f"t{n}-{i % 50}", stage="x")
                return go
            errors = _run([importer(n) for n in range(4)])
        finally:
            sys.setswitchinterval(old)
            main._IMPORT_PROGRESS.clear()
        self.assertEqual(errors, [], f"{len(errors)} failures, e.g. {errors[:1]}")


if __name__ == "__main__":
    unittest.main()
