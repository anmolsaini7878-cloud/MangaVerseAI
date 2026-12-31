"""Local preparation benchmark for the Manga Reader (AI story, page by page)
and the Books Reader (import, sections, translation).

NOT a unit test (not named test_*). Isolated data folder (tests/_testenv);
Gemini is replaced at its network call only (``_gemini_generate_json`` /
``book_translation._call``) by an instant stand-in, so every number here is
MangaVerse's own local work: page image loading and shrinking, OCR clean-up,
fingerprints, cache look-ups, saving, book parsing. Real Gemini time comes on
top and is not measured here.

Run: .venv/Scripts/python.exe tests/bench_readers.py [label]
Prints one JSON line per measurement.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import io
import json
import random
import statistics
import sys
import time
import tracemalloc
import zipfile
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend import book_translation as bt
from backend import main as mm
from backend import story_service as ss
from backend.models import OcrPageResult
from backend.ocr_service import ocr_service
from backend.settings import settings_service
from backend.config import DATA_DIR
from _bench_guard import refuse_real_data  # noqa: E402


# Stops before anything is written when the already-imported app uses the real
# data/ folder (2026-12-13: a helper imported backend first and this benchmark
# wrote 3 manga + 3 books into it). Shared with bench_magic_vs_manga.py.
refuse_real_data(DATA_DIR, script="bench_readers")

LABEL = sys.argv[1] if len(sys.argv) > 1 else "run"
PAGES = 60
READ_PAGES = 12
SECTIONS = 60
PARAS = 40
APP = {"Origin": "http://127.0.0.1:5173"}
c = TestClient(mm.app)
out = lambda **kw: print(json.dumps({"label": LABEL, **kw}, ensure_ascii=False), flush=True)  # noqa: E731
ms = lambda t0: round((time.perf_counter() - t0) * 1000, 1)  # noqa: E731


def rss_mb() -> float | None:
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / 1048576, 1)
    except Exception:  # noqa: BLE001
        return None


def page_png(n: int) -> bytes:
    rnd = random.Random(n)
    im = Image.new("RGB", (1400, 2000), (250, 250, 248))
    d = ImageDraw.Draw(im)
    for _ in range(40):
        x, y = rnd.randrange(0, 1300), rnd.randrange(0, 1900)
        d.rectangle([x, y, x + rnd.randrange(20, 300), y + rnd.randrange(20, 300)], outline=(0, 0, 0), width=3)
    d.text((80, 80), f"PAGE {n}", fill=(0, 0, 0))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def manga() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:
        for n in range(1, PAGES + 1):
            z.writestr(f"{n:03d}.png", page_png(n))
    t0 = time.perf_counter()
    r = c.post("/api/library/import", files=[("files", ("bench.cbz", buf.getvalue(), "application/zip"))], headers=APP)
    assert r.status_code in (200, 201), r.text
    mid = r.json()["manga_id"]
    out(reader="manga", step="import_cbz", pages=PAGES, ms=ms(t0))
    # An OCR'd book (as after OCR): ~500 characters of text per page.
    for n in range(1, PAGES + 1):
        text = "\n".join(f"Line {k} of page {n}: the knight said something brave here." for k in range(8)) + "\nscans-site.example"
        ocr_service._save_cache(OcrPageResult(page_number=n, text=text, source="tesseract", lang="eng", confidence=90.0,
                                              words=[], notes=[], cached=False), mid)  # noqa: SLF001
    s = settings_service.get()
    s.gemini_api_key, s.consent_mode = "bench-key", "session"
    fake = lambda **k: {"narration": "The knight spoke.", "dialogue": [], "characters": ["Knight"],  # noqa: E731
                        "summary": "A knight speaks.", "script": []}
    with mock.patch.object(ss, "GEMINI_AVAILABLE", True), mock.patch.object(ss, "_check_consent", return_value=True), \
            mock.patch.object(ss, "_gemini_generate_json", side_effect=fake):
        for rnd_label in ("first_reading", "second_reading_saved"):
            per, clean, gem = [], [], []
            tracemalloc.start()
            for p in range(1, READ_PAGES + 1):
                t0 = time.perf_counter()
                res = asyncio.run(ss.story_service.generate_chapter_narration(mid, lang="hi", start_page=p, end_page=p))
                per.append(ms(t0))
                assert res["ok"], res
                clean.append(res["timings"]["ocr_clean_ms"])
                gem.append(sum(x.get("gemini_ms", 0) for x in res["timings"]["pages"]))
            peak = tracemalloc.get_traced_memory()[1] / 1048576
            tracemalloc.stop()
            out(reader="manga", step=rnd_label, pages=READ_PAGES, first_page_ms=per[0], median_page_ms=statistics.median(per),
                max_page_ms=max(per), ocr_clean_ms_median=statistics.median(clean), page_call_ms_median=statistics.median(gem),
                note="page_call = image load + shrink + prompt + (instant) Gemini stand-in", peak_traced_mb=round(peak, 1), rss_mb=rss_mb())


def epub(sections: int, paras: int) -> bytes:
    zh = "他静静地在门前等待，可是没有人来。夜色越来越深了，风越来越大。"
    files = {"mimetype": b"application/epub+zip",
             "META-INF/container.xml": b'<container><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>'}
    items = "".join(f'<item id="s{i}" href="s{i}.xhtml" media-type="application/xhtml+xml"/>' for i in range(sections))
    spine = "".join(f'<itemref idref="s{i}"/>' for i in range(sections))
    files["OEBPS/book.opf"] = (f'<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                               f'<dc:title>Bench Novel</dc:title><dc:language>zh-CN</dc:language></metadata><manifest>{items}</manifest>'
                               f'<spine>{spine}</spine></package>').encode()
    for i in range(sections):
        body = "".join(f"<p>第{i + 1}章 第{k + 1}段。{zh * 3}</p>" for k in range(paras))
        files[f"OEBPS/s{i}.xhtml"] = f"<html><body><h1>第{i + 1}章</h1>{body}</body></html>".encode()
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for k, v in files.items():
            z.writestr(k, v)
    return b.getvalue()


def books() -> None:
    data = epub(SECTIONS, PARAS)
    t0 = time.perf_counter()
    r = c.post("/api/books/import", files=[("file", ("bench.epub", data, "application/epub+zip"))], headers=APP)
    assert r.status_code in (200, 201), r.text
    bid = r.json()["book_id"]
    out(reader="books", step="import_epub", sections=SECTIONS, paragraphs=SECTIONS * PARAS, bytes=len(data), ms=ms(t0))
    t0 = time.perf_counter()
    c.get(f"/api/books/{bid}/chapters/0")
    out(reader="books", step="first_section_ready", ms=ms(t0))
    opens = []
    for i in range(10):
        t0 = time.perf_counter()
        c.get(f"/api/books/{bid}/chapters/{i}")
        opens.append(ms(t0))
    out(reader="books", step="open_section", median_ms=statistics.median(opens), max_ms=max(opens))

    def fake_call(prompt, key, model):
        items = json.loads(prompt.split("Paragraphs (JSON):\n", 1)[1])
        return {"ok": True, "text": json.dumps({"paragraphs": [f"Translated paragraph {x['i']}." for x in items]}), "usage": {}}
    with mock.patch.object(bt, "_availability", return_value=None), mock.patch.object(bt, "quota_blocked", return_value=None), \
            mock.patch.object(bt, "_call", side_effect=fake_call) as call:
        for rnd_label in ("first_translation", "second_translation_saved"):
            per = []
            n0 = call.call_count
            tracemalloc.start()
            for i in range(10):
                t0 = time.perf_counter()
                res = bt.translate_section(bid, i, "en")
                per.append(ms(t0))
                assert res["ok"], res
            peak = tracemalloc.get_traced_memory()[1] / 1048576
            tracemalloc.stop()
            out(reader="books", step=rnd_label, sections=10, first_section_ms=per[0], median_section_ms=statistics.median(per),
                max_section_ms=max(per), requests=call.call_count - n0, requests_per_section=(call.call_count - n0) / 10,
                peak_traced_mb=round(peak, 1), rss_mb=rss_mb())


if __name__ == "__main__":
    manga()
    books()
