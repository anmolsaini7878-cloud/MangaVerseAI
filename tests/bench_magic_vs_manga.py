"""Measurement (not a unit test): preparation speed of Magic Copy-Paste vs the
Manga Reader's AI narration (Story Mode) on IDENTICAL pages, with a fake
Gemini that takes exactly FAKE_GEMINI_S per page, so local processing time
and AI time are reported separately. Isolated data folder (tests/_testenv);
no network, no quota.

    python -m tests.bench_magic_vs_manga <label> [--play-after S]

--play-after: seconds between opening the chapter and pressing Play (a person
looks at the page first). Background work the app does after opening counts.
Output: one JSON line per reader.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401  isolate FIRST

import asyncio
import io
import json
import statistics
import sys
import threading
import time
import zipfile
from unittest import mock

from PIL import Image, ImageDraw, ImageFont

from backend.config import DATA_DIR
from _bench_guard import refuse_real_data  # noqa: E402

# Stops (even under python -O) when the already-imported app uses the real data/ folder.
refuse_real_data(DATA_DIR, script="bench_magic_vs_manga")

from fastapi.testclient import TestClient  # noqa: E402

from backend import magic_paste as mp  # noqa: E402
from backend import main as mm  # noqa: E402
from backend import story_service as ss  # noqa: E402
from backend.settings import settings_service  # noqa: E402

PAGES = 6
FAKE_GEMINI_S = 1.0
ORIGIN = {"Origin": "http://127.0.0.1:5173"}
LINES = ["WHERE DID THEY GO?", "WE HAVE TO HURRY", "THE GATE IS OPEN", "I CAN'T SEE ANYTHING",
         "STAY BEHIND ME", "LISTEN TO THE WIND", "IT WAS HERE BEFORE", "DON'T LOOK BACK"]


def page_png(n: int) -> bytes:
    """A text-heavy manga-like page: panels with speech bubbles (real lettering
    for OCR to read), 900x1280 like the captured chapter pages."""
    im = Image.new("RGB", (900, 1280), "white")
    g = ImageDraw.Draw(im)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 26)
    except OSError:
        font = ImageFont.load_default()
    for r in range(3):
        y0 = 20 + r * 420
        g.rectangle([20, y0, 880, y0 + 400], outline="black", width=5)
        for c in range(2):
            x = 50 + c * 420
            g.ellipse([x, y0 + 30, x + 360, y0 + 200], outline="black", width=3)
            for k in range(3):
                g.text((x + 40, y0 + 60 + k * 36), LINES[(n + r * 2 + c + k) % len(LINES)], fill="black", font=font)
            for k in range(12):  # hatching: artwork the OCR has to look through
                g.line([x + k * 28, y0 + 230, x + k * 28 + 60, y0 + 380], fill="gray", width=2)
    g.text((40, 1240), f"PAGE {n}", fill="black", font=font)
    out = io.BytesIO()
    im.save(out, "PNG")
    return out.getvalue()


class PeakRss:
    """Peak process memory (RSS) sampled every 50 ms in a side thread. Python's
    memory tracer is NOT used: it slows pure-Python code (picture layout) many
    times and made an earlier run of this benchmark report 14 s per picture."""

    def __init__(self):
        import psutil
        self.p, self.peak, self.stop = psutil.Process(), 0, threading.Event()
        self.base = self.p.memory_info().rss
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()

    def _run(self):
        while not self.stop.wait(0.05):
            self.peak = max(self.peak, self.p.memory_info().rss)

    def done(self):
        self.stop.set()
        self.t.join()
        self.peak = max(self.peak, self.p.memory_info().rss)
        return {"rss_peak_mb": round(self.peak / 1e6), "rss_growth_mb": round((self.peak - self.base) / 1e6)}


def fake_page(*a, **k):
    time.sleep(FAKE_GEMINI_S)
    return {"narration": "Narration.", "summary": "s", "script": [], "_model": "fake"}


def fake_json(*a, **k):
    time.sleep(FAKE_GEMINI_S)
    return {"narration": "Narration.", "summary": "s", "script": [], "_model": "fake"}


def manga(play_after: float, label: str) -> dict:
    """Manga Reader / Story Mode: a fresh import (no OCR saved, as after
    importing), AI narration page by page as StoryContext asks for it."""
    c = TestClient(mm.app)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in range(1, PAGES + 1):
            z.writestr(f"{n:03d}.png", page_png(n))
    mid = c.post("/api/library/import", files=[("files", ("bench.cbz", buf.getvalue(), "application/zip"))], headers=ORIGIN).json()["manga_id"]
    s = settings_service.get()
    s.gemini_api_key, s.consent_mode = "bench-key", "session"
    time.sleep(play_after)
    mem = PeakRss()
    per, t_all = [], time.perf_counter()
    with mock.patch.object(ss, "GEMINI_AVAILABLE", True), mock.patch.object(ss, "_check_consent", return_value=True), \
            mock.patch.object(ss, "_gemini_generate_json", side_effect=fake_json):
        for p in range(1, PAGES + 1):
            t = time.perf_counter()
            res = asyncio.run(ss.story_service.generate_chapter_narration(mid, lang="hi", start_page=p, end_page=p))
            assert res["ok"], res
            per.append((time.perf_counter() - t) * 1000)
    memory = mem.done()
    return {"label": label, "reader": "manga", "play_after_s": play_after, "first_page_ready_ms": round(per[0]),
            "local_ms_per_page_median": round(statistics.median(per) - FAKE_GEMINI_S * 1000),
            "local_ms_first_page": round(per[0] - FAKE_GEMINI_S * 1000),
            "all_pages_one_by_one_ms": round((time.perf_counter() - t_all) * 1000), "ai_requests": PAGES,
            **memory}


def magic(play_after: float, label: str) -> dict:
    """Magic Copy-Paste: a fresh paste of the same pages (multipart ingest, as
    the paste page sends it), then each picture's narration request."""
    c = TestClient(mm.app)
    sid = c.post("/api/magic/sessions", json={"title": "bench"}, headers=ORIGIN).json()["id"]
    files = [("files", (f"{n}.png", page_png(n), "image/png")) for n in range(1, PAGES + 1)]
    r = c.post(f"/api/magic/sessions/{sid}/capture", data={"manifest": json.dumps({"file_count": PAGES})},
               files=files, headers=ORIGIN)
    assert r.status_code in (200, 201), r.text[:300]
    s = mp.load(sid)
    order = [b["id"] for b in mp.reading_order(s) if b["kind"] == "image"]
    assert len(order) == PAGES, len(order)
    opened = c.get(f"/api/magic/sessions/{sid}", headers=ORIGIN)  # the reader opens the chapter
    assert opened.status_code == 200
    hook = getattr(mp, "prepare_pictures_in_background", None)
    if hook:  # what the reader page asks for when it opens (if this version has it)
        c.post(f"/api/magic/sessions/{sid}/prepare-pictures", json={"ocr_lang": "eng", "from_block": order[0]}, headers=ORIGIN)
    time.sleep(play_after)
    mem = PeakRss()
    per, t_all = [], time.perf_counter()
    with mock.patch.object(ss, "GEMINI_AVAILABLE", True), mock.patch.object(ss, "_check_consent", return_value=True), \
            mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake_page):
        for bid in order:
            t = time.perf_counter()
            res = mp.narrate_image(sid, bid, "hi", True, "natural", "eng")
            assert res.get("ok"), res
            per.append((time.perf_counter() - t) * 1000)
    memory = mem.done()
    return {"label": label, "reader": "magic", "play_after_s": play_after, "first_page_ready_ms": round(per[0]),
            "local_ms_per_page_median": round(statistics.median(per) - FAKE_GEMINI_S * 1000),
            "local_ms_first_page": round(per[0] - FAKE_GEMINI_S * 1000),
            "all_pages_one_by_one_ms": round((time.perf_counter() - t_all) * 1000), "ai_requests": PAGES,
            **memory}


if __name__ == "__main__":
    label = sys.argv[1] if len(sys.argv) > 1 else "run"
    play_after = float(sys.argv[sys.argv.index("--play-after") + 1]) if "--play-after" in sys.argv else 0.0
    for fn in (manga, magic):
        print(json.dumps(fn(play_after, label)), flush=True)
    threading.Event().wait(0.1)
