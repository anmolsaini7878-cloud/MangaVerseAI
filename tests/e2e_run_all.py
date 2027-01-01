"""One-command browser E2E run against an ISOLATED MangaVerse instance.

    .venv\\Scripts\\python.exe tests\\e2e_run_all.py [--keep] [--only reader,story,...]

What it does:
1. Creates a throwaway data + uploads folder (never touches data/ or uploads/).
2. Starts the backend on 127.0.0.1:8011 and the Vite dev server on :5181
   (proxying /api to :8011).
3. Imports generated test books through the real HTTP API:
   - a 6-page text PDF (reader suite)
   - a 3-page text PDF used for OCR-based Story Mode (story suite)
   - a 3-page text PDF with a clearly labelled SYNTHETIC AI-narration fixture
     (no Gemini call is ever made; model_id = "synthetic-e2e-fixture")
4. Runs the headless-Chrome suites in frontend/e2e/ and prints a summary.
5. Stops both servers and deletes the temp folder (unless --keep).

Exit code 0 only if every suite passed.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend"
sys.path.insert(0, str(ROOT / "tests"))
from make_test_pdfs import build_text_pdf  # noqa: E402

PY = str(ROOT / ".venv" / "Scripts" / "python.exe") if (ROOT / ".venv" / "Scripts" / "python.exe").exists() else sys.executable
BACKEND_PORT = int(os.environ.get("MV_E2E_BACKEND_PORT", "8011"))
FRONTEND_PORT = int(os.environ.get("MV_E2E_FRONTEND_PORT", "5181"))
API = f"http://127.0.0.1:{BACKEND_PORT}"
WEB = f"http://127.0.0.1:{FRONTEND_PORT}"


def http(method: str, url: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 120):
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def wait_ok(url: str, what: str, proc: subprocess.Popen, seconds: int = 90) -> None:
    t0 = time.time()
    while time.time() - t0 < seconds:
        if proc.poll() is not None:
            raise RuntimeError(f"{what} exited early (code {proc.returncode})")
        try:
            if http("GET", url, timeout=5)[0] == 200:
                return
        except Exception:
            pass
        time.sleep(0.4)
    raise RuntimeError(f"{what} did not become ready: {url}")


def build_epub() -> bytes:
    """A two-section EPUB (spine order differs from file order)."""
    import io
    import zipfile as _zf
    files = {
        "mimetype": b"application/epub+zip",
        "META-INF/container.xml": b'<container><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>',
        "OEBPS/book.opf": (b'<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                           b'<dc:title>E2E Book</dc:title><dc:language>en</dc:language></metadata><manifest>'
                           b'<item id="a" href="one.xhtml" media-type="application/xhtml+xml"/>'
                           b'<item id="b" href="two.xhtml" media-type="application/xhtml+xml"/></manifest>'
                           b'<spine><itemref idref="b"/><itemref idref="a"/></spine></package>'),
        "OEBPS/one.xhtml": b"<html><body><h1>Chapter 1: Start</h1><p>First line.</p><p>Second &amp; last.</p></body></html>",
        "OEBPS/two.xhtml": b"<html><body><h2>Prologue</h2><p>Before it all.</p><p>Then it began.</p></body></html>",
    }
    buf = io.BytesIO()
    with _zf.ZipFile(buf, "w", _zf.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def build_cbz(pages: list[tuple[str, str]], font_file: str = "") -> bytes:
    """Image pages (like a real scanned comic): big top and bottom text lines."""
    import io
    import zipfile

    from PIL import Image, ImageDraw, ImageFont

    font_path = next((f for f in (font_file, "C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf") if f and Path(f).exists()), None)
    font = ImageFont.truetype(font_path, 64) if font_path else ImageFont.load_default()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for i, (top, bottom) in enumerate(pages, start=1):
            img = Image.new("RGB", (900, 1300), "white")
            d = ImageDraw.Draw(img)
            d.rectangle([20, 20, 880, 1280], outline="black", width=6)
            d.text((60, 70), top, fill="black", font=font)
            d.text((60, 1120), bottom, fill="black", font=font)
            out = io.BytesIO()
            img.save(out, "PNG")
            z.writestr(f"page{i:02d}.png", out.getvalue())
    return buf.getvalue()


def import_file(filename: str, ctype: str, payload: bytes, api: str | None = None) -> str:
    boundary = "----mve2e" + uuid.uuid4().hex
    body = (
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"files\"; filename=\"{filename}\"\r\n"
        f"Content-Type: {ctype}\r\n\r\n"
    ).encode() + payload + f"\r\n--{boundary}--\r\n".encode()
    name = filename
    status, raw = http("POST", f"{api or API}/api/library/import?allow_duplicate=true", body,
                       {"Content-Type": f"multipart/form-data; boundary={boundary}"})
    if status != 201:
        raise RuntimeError(f"import {name} failed: {status} {raw[:300]!r}")
    return json.loads(raw)["manga_id"]


def write_ai_fixture(data_dir: Path, manga_id: str) -> None:
    """A clearly-labelled synthetic AI narration (no Gemini call)."""
    def part(speaker, text, kind, tone):
        return {"speaker": speaker, "text": text, "kind": kind, "tone": tone}
    pages = {
        1: [part(None, "The corridor is dark...", "narration", "tense"),
            part("Kael", "Who's there?", "dialogue", "fearful"),
            part("Mira", "It's only me.", "dialogue", "calm")],
        2: [part(None, "They walk on in silence.", "narration", "calm")],
        3: [part(None, "Morning comes at last.", "narration", "calm")],
    }
    now = "2026-01-01T00:00:00+00:00"
    segs = []
    for p, script in pages.items():
        segs.append({
            "segment_id": uuid.uuid4().hex, "manga_id": manga_id, "chapter_id": None,
            "page_number": p, "order": p - 1, "title": "",
            "narration": " ".join(x["text"] for x in script), "dialogue": "",
            "characters": sorted({x["speaker"] for x in script if x["speaker"]}),
            "actions": [], "expressions": [], "scene_transition": False, "important_objects": [],
            "source": "ai", "language": "en", "duration_seconds": None,
            "created_at": now, "updated_at": now, "model_id": "synthetic-e2e-fixture",
            "generation_config": {"summary": "", "dialogue_lines": [], "story_so_far": "", "style": "natural",
                                  "note": "SYNTHETIC test fixture, not real Gemini output"},
            "script": script, "uncertain": [], "style": "natural", "invented_content": False,
        })
    d = data_dir / "story" / manga_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "ai_narration_en.json").write_text(json.dumps(segs, indent=2), encoding="utf-8")


def write_hindi_fixture(data_dir: Path, manga_id: str) -> None:
    """10 pages of SYNTHETIC Hindi AI narration (tests/fixtures), no Gemini."""
    fx = json.loads((ROOT / "tests" / "fixtures" / "hindi_story_10_pages.json").read_text(encoding="utf-8"))
    now = "2026-01-01T00:00:00+00:00"
    segs = []
    for i, text in enumerate(fx["pages"], start=1):
        segs.append({
            "segment_id": uuid.uuid4().hex, "manga_id": manga_id, "chapter_id": None,
            "page_number": i, "order": i - 1, "title": "", "narration": text, "dialogue": "",
            "characters": [], "actions": [], "expressions": [], "scene_transition": False,
            "important_objects": [], "source": "ai", "language": "hi", "duration_seconds": None,
            "created_at": now, "updated_at": now, "model_id": "synthetic-e2e-fixture",
            "generation_config": {"summary": "", "dialogue_lines": [], "story_so_far": "", "style": "natural",
                                  "note": "SYNTHETIC test fixture, not real Gemini output"},
            "script": [], "uncertain": [], "style": "natural", "invented_content": False,
        })
    d = data_dir / "story" / manga_id
    d.mkdir(parents=True, exist_ok=True)
    (d / "ai_narration_hi.json").write_text(json.dumps(segs, ensure_ascii=False, indent=2), encoding="utf-8")


def optional_parts(env: dict[str, str]) -> dict[str, bool]:
    """What this computer has besides the basic installation. A check that needs a part which
    is missing is reported as skipped, with the reason; with the part it runs for real."""
    ask = ("import json; from backend import line_ocr as l, mithi_service as m, ocr as o; p = not m.missing_dependencies(); "
           "print(json.dumps({'MITHI': p and m.is_installed(), 'VOICE_PACKAGES': p, 'LINE_OCR': l.available(), "
           "'ASIAN_OCR': l.available() or {'jpn', 'kor', 'chi_sim', 'chi_tra'} <= set(o.available_languages())}))")
    out = subprocess.run([PY, "-c", ask], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=120, check=True).stdout
    return json.loads(out.strip().splitlines()[-1])


# suites that listen to the offline voice (Mithi)
NEEDS_VOICE = {"narration", "hindi10", "aistory", "english_nav_fail", "english_nav_ok", "english_end_fail", "english_end_ok",
               "autoadvance_en", "autoadvance_hi", "long_page", "magic_timeouts"}
SKIPPED: dict[str, str] = {}


def warm(web: str) -> None:
    """Every page opened once, so that no check measures how fast a development server translates its source."""
    r = subprocess.run(["node", "e2e/warm.mjs", web], cwd=str(FRONTEND), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)
    if r.returncode:
        raise RuntimeError(f"warm-up failed: {r.stdout[-500:]} {r.stderr[-1500:]}")
    print("  " + r.stdout.strip(), flush=True)


def node_suite(name: str, args: list[str], timeout: int = 600) -> tuple[bool, str]:
    why = "the offline voice (Mithi) is not installed" if name in NEEDS_VOICE and os.environ.get("E2E_NO_MITHI") else ""
    if name == "ocr_languages" and not Path(args[-1]).is_file():
        why = "Tesseract data for Japanese and Korean, or their fonts, are not installed"
    if why:
        SKIPPED[name] = why
        print(f"\n===== {name}: SKIP ({why})")
        return True, ""
    t0 = time.time()
    try:
        p = subprocess.run(["node", *args], cwd=str(FRONTEND), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        out = (p.stdout or "") + (p.stderr or "")
        ok = p.returncode == 0
    except subprocess.TimeoutExpired as e:
        out, ok = f"TIMEOUT after {timeout}s\n{e.stdout or ''}", False
    print(f"\n===== {name}: {'PASS' if ok else 'FAIL'} ({time.time() - t0:.0f}s)")
    text = out.strip()
    if len(text) > 6000:
        # Long output is shortened, but a FAIL line is never hidden.
        cut = [ln for ln in text[:-6000].splitlines() if ln.startswith("FAIL")]
        if cut:
            print("(earlier FAIL lines)\n" + "\n".join(cut))
    print(text[-6000:])
    return ok, out


AI_BACKEND_PORT = int(os.environ.get("MV_E2E_AI_BACKEND_PORT", "8013"))
AI_FRONTEND_PORT = int(os.environ.get("MV_E2E_AI_FRONTEND_PORT", "5183"))


def run_aistory_suite(tmp: Path, logs: Path, procs: list) -> bool:
    """AI Story + continuous narration in a real browser, against a SEPARATE
    isolated backend whose Gemini is a local fake (no network, no quota)."""
    data_dir, up_dir = tmp / "ai-data", tmp / "ai-uploads"
    data_dir.mkdir(); up_dir.mkdir()
    env = dict(os.environ, MANGAVERSE_DATA_DIR=str(data_dir), MANGAVERSE_UPLOAD_DIR=str(up_dir),
               MANGAVERSE_BACKEND_PORT=str(AI_BACKEND_PORT), PYTHONIOENCODING="utf-8",
               MV_FAKE_GEMINI_DELAY="2.5")
    env.pop("MANGAVERSE_TEST_USE_REAL_DATA", None)
    api = f"http://127.0.0.1:{AI_BACKEND_PORT}"
    web = f"http://127.0.0.1:{AI_FRONTEND_PORT}"
    be = subprocess.Popen([PY, str(ROOT / "tests" / "e2e_fake_gemini_backend.py"), str(AI_BACKEND_PORT)],
                          cwd=str(ROOT), env=env, stdout=open(logs / "ai-backend.log", "wb"), stderr=subprocess.STDOUT)
    procs.append(be)
    wait_ok(f"{api}/api/health", "fake-gemini backend", be)
    vite = subprocess.Popen(["node", str(FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"), "--host", "127.0.0.1",
                             "--port", str(AI_FRONTEND_PORT), "--strictPort", "--bypass-lock"],
                            cwd=str(FRONTEND), env=env, stdout=open(logs / "ai-vite.log", "wb"), stderr=subprocess.STDOUT)
    procs.append(vite)
    wait_ok(f"{web}/", "vite (ai)", vite)
    wait_ok(f"{web}/api/health", "vite (ai) /api proxy", vite)
    warm(web)
    pages = [(f"KAEL PAGE {i}", "THE STORY GOES ON") for i in range(1, 7)]
    book = import_file("e2e_ai_story.cbz", "application/zip", build_cbz(pages), api=api)
    for pg in range(1, 7):
        st, raw = http("POST", f"{api}/api/library/{book}/pages/{pg}/ocr?lang=eng", b"", timeout=180)
        if st != 200 or not json.loads(raw).get("text", "").strip():
            raise RuntimeError(f"OCR page {pg} failed: {st} {raw[:200]!r}")
    http("PUT", f"{api}/api/onboarding", json.dumps({"skipped": True}).encode(), {"Content-Type": "application/json"})
    if os.environ.get("MV_E2E_ONLY_BOOKS_HI"):
        epub = tmp / "e2e_book_hi.epub"
        epub.write_bytes(build_epub())
        return node_suite("books_hi", ["e2e/books_hi.mjs", web, str(epub)], timeout=300)[0]
    if os.environ.get("MV_E2E_ONLY_STOP"):  # Story Mode: Stop ends the playback session
        return run_stop_suite(api, web)
    if os.environ.get("MV_E2E_ONLY_BOOKS_FLOW"):
        return run_books_flow_suite(tmp, api, web)
    if os.environ.get("MV_E2E_ONLY_ENGLISH_END"):  # repeated on fresh books
        done = []
        for i in range(int(os.environ["MV_E2E_ONLY_ENGLISH_END"])):
            quiet = import_file(f"e2e_end_{i}.cbz", "application/zip", build_cbz([(f"QUIET {i} PAGE {p}", "") for p in range(1, 9)]), api=api)
            http("POST", f"{api}/api/story/ai/narrate/{quiet}", json.dumps({"lang": "en", "start_page": 1, "end_page": 1}).encode(),
                 {"Content-Type": "application/json"}, timeout=120)
            done.append(node_suite("english_end_fail", ["e2e/english_end.mjs", quiet, api, "fail"], timeout=100)[0])
        return all(done)
    if os.environ.get("MV_E2E_ONLY_FOUR"):
        return run_four_tries_suite(api, web)
    if os.environ.get("MV_E2E_ONLY_SLOW"):  # Gemini answers, but slowly; every kind of failure on the way
        return run_slow_gemini_suite(api, web)
    if os.environ.get("MV_E2E_ONLY_ZERO_SKIP"):  # nothing goes by unheard, any language, all four readers
        return run_zero_skip_suite(tmp, api, web)
    if os.environ.get("MV_E2E_ONLY_EARLY_TEXT"):  # reading starts while the rest is being translated
        return run_early_text_suite(api, web)
    if os.environ.get("MV_E2E_ONLY_TEXT_TOOLS"):  # selected words, notes, dictionary, complete backup
        return run_text_tools_suite(api, web, book)
    if os.environ.get("MV_E2E_ONLY_BOOK_FORMATS"):  # every book format: import, layout, search, pages, narration
        return run_book_formats_suite(tmp, api, web)
    if os.environ.get("MV_E2E_ONLY_BOOK_VIEW"):  # Books: the chosen paragraph stays on the page shown
        return run_book_view_suite(tmp, web)
    if os.environ.get("MV_E2E_ONLY_FOLLOW"):  # full screen: what is being read stays in view
        return run_follow_suite(tmp, api, web)
    if os.environ.get("MV_E2E_ONLY_PLACE"):  # Continue: the exact place in every reader
        return run_place_suite(tmp, api, web)
    if os.environ.get("MV_E2E_ONLY_OWN_TEXT"):  # reading without AI, a book whose text was never recognised
        return run_own_text_suite(api, web)
    if os.environ.get("MV_E2E_ONLY_FLOW"):  # one reader's trouble never holds up another
        return run_flow_suite(api, web)
    if os.environ.get("MV_E2E_ONLY_SWITCHES"):  # what people do while the voice speaks
        return run_switches_suite(api, web)
    if os.environ.get("MV_E2E_ONLY_LONG"):  # a whole chapter of 78 pictures (MV_LONG=normal / trouble)
        return node_suite("long_chapter", ["e2e/long_chapter.mjs", web, api, os.environ.get("MV_E2E_FLOW_PORT", "9375")], timeout=580)[0]
    if os.environ.get("MV_E2E_ONLY_LONG_PAGE"):  # long pages, the real voice, a busy PC: no silence inside a page
        return node_suite("long_page", ["e2e/long_page.mjs", web, book, api, os.environ.get("MV_E2E_FLOW_PORT", "9367")], timeout=240)[0]
    if os.environ.get("MV_E2E_ONLY_VOICE_STORE"):  # the shared store of ready speech, all four readers
        return run_voice_store_suite(tmp, api, web)
    if os.environ.get("MV_E2E_ONLY_STOP"):  # Stop, Pause and Continue
        return run_stop_suite(api, web)
    if os.environ.get("MV_E2E_ONLY_AISTORY"):
        return node_suite("aistory", ["e2e/aistory.mjs", web, book, api], timeout=900)[0]
    if os.environ.get("MV_E2E_ONLY_MAGIC_AI"):
        return node_suite("magic_ai", ["e2e/magic_ai.mjs", web, api], timeout=300)[0]
    if os.environ.get("MV_E2E_ONLY_MAGIC_PLAY"):  # Magic: what Preview shows is what Play shows, every kind of chapter
        return node_suite("magic_play", ["e2e/magic_play.mjs", web, api, os.environ.get("MV_E2E_MAGIC_PLAY_PORT", "9399")], timeout=580)[0]
    if os.environ.get("MV_E2E_ONLY_PICTURES"):  # a picture or text that cannot be loaded is said, and can be tried again
        return node_suite("pictures", ["e2e/pictures.mjs", web, book, api], timeout=300)[0]
    if os.environ.get("MV_E2E_ONLY_MAGIC_TIMEOUTS"):  # Magic: no wait lasts forever (timeouts, Retry)
        return node_suite("magic_timeouts", ["e2e/magic_timeouts.mjs", web, api], timeout=600)[0]
    if os.environ.get("MV_E2E_ONLY_MAGIC_VOICE"):  # Magic + Mithi: next voice prepared ahead (regression)
        env_ = {"MV_BENCH_ONLY": "magic", "MV_BENCH_ASSERT": "1", "MV_BENCH_SCENARIO": "A"}
        os.environ.update(env_)
        return node_suite("magic_voice", ["e2e/bench_narration.mjs", web, book, api],
                          timeout=600 * max(1, int(os.environ.get("MV_BENCH_REPEAT") or 1)))[0]  # repeat: test-only
    if os.environ.get("MV_E2E_ONLY_BENCH_NARRATION"):  # measurement only (see e2e/bench_narration.mjs)
        return node_suite("bench_narration", ["e2e/bench_narration.mjs", web, book, api], timeout=900)[0]
    if os.environ.get("MV_E2E_ONLY_BENCH_MAGIC"):  # measurement only (see e2e/bench_magic.mjs)
        return node_suite("bench_magic", ["e2e/bench_magic.mjs", web, api], timeout=600)[0]
    # MV_E2E_AI_MIDDLE: the suites between "aistory" and "stop" alone (the group in parts, for little memory)
    middle = bool(os.environ.get("MV_E2E_AI_MIDDLE"))
    ok = middle or node_suite("aistory", ["e2e/aistory.mjs", web, book, api], timeout=900)[0]
    ok_magic_ai, _ = node_suite("magic_ai", ["e2e/magic_ai.mjs", web, api], timeout=300)
    epub = tmp / "e2e_book_hi.epub"
    epub.write_bytes(build_epub())
    ok_books_hi, _ = node_suite("books_hi", ["e2e/books_hi.mjs", web, str(epub)], timeout=300)
    ok2, _ = node_suite("resume", ["e2e/resume.mjs", book, api], timeout=300)
    ok3 = all([node_suite(f"english_nav_{m}", ["e2e/english_nav.mjs", book, str(data_dir), m, "en"], timeout=300)[0]
               for m in ("fail", "ok")])
    # Owner's real case: a book with NO OCR and only page 1 of its English AI story.
    no_ocr = import_file("e2e_no_ocr.cbz", "application/zip",
                         build_cbz([(f"QUIET PAGE {i}", "") for i in range(1, 9)]), api=api)
    http("POST", f"{api}/api/story/ai/narrate/{no_ocr}",
         json.dumps({"lang": "en", "start_page": 1, "end_page": 1}).encode(), {"Content-Type": "application/json"}, timeout=120)
    ok4 = all([node_suite(f"english_end_{m}", ["e2e/english_end.mjs", no_ocr, api, m], timeout=300)[0]
               for m in ("fail", "ok")])
    # Automatic + manual page movement with REAL audio, per language: AI text
    # on pages 1-2 only, OCR on page 5 only, AI preparation of page 3 fails
    # while the reader waits.
    ok5 = True
    for lang in ("en", "hi"):
        auto_book = import_file(f"e2e_auto_{lang}.cbz", "application/zip",
                                build_cbz([(f"QUIET PAGE {i}", "") for i in range(1, 9)]), api=api)
        http("POST", f"{api}/api/library/{auto_book}/pages/5/ocr?lang=eng", b"", timeout=180)
        http("POST", f"{api}/__e2e/config", json.dumps({"delay": 0.3, "fail_once": []}).encode(),
             {"Content-Type": "application/json"})
        http("POST", f"{api}/api/story/ai/narrate/{auto_book}",
             json.dumps({"lang": lang, "start_page": 1, "end_page": 2}).encode(), {"Content-Type": "application/json"},
             timeout=120)
        ok5 &= node_suite(f"autoadvance_{lang}", ["e2e/autoadvance.mjs", auto_book, api, lang], timeout=400)[0]
    if middle:
        return ok2 and ok3 and ok4 and ok5 and ok_books_hi and ok_magic_ai
    ok_stop = run_stop_suite(api, web)
    ok_flow = run_flow_suite(api, web)
    ok_flow = run_switches_suite(api, web) and ok_flow
    ok_flow = run_books_flow_suite(tmp, api, web) and ok_flow
    ok_flow = run_four_tries_suite(api, web) and ok_flow
    ok_flow = run_slow_gemini_suite(api, web) and ok_flow
    ok_flow = run_voice_store_suite(tmp, api, web) and ok_flow
    ok_flow = node_suite("long_page", ["e2e/long_page.mjs", web, book, api], timeout=240)[0] and ok_flow
    ok_flow = run_zero_skip_suite(tmp, api, web) and ok_flow
    ok_flow = run_own_text_suite(api, web) and ok_flow
    ok_flow = run_early_text_suite(api, web) and ok_flow
    ok_flow = run_text_tools_suite(api, web, book) and ok_flow
    ok_flow = run_book_formats_suite(tmp, api, web) and ok_flow
    ok_flow = run_book_view_suite(tmp, web) and ok_flow
    ok_flow = run_place_suite(tmp, api, web) and ok_flow
    return ok and ok2 and ok3 and ok4 and ok5 and ok_books_hi and ok_magic_ai and ok_stop and ok_flow


def run_wire_suite(tmp: Path, logs: Path, procs: list, suite: str = "wire") -> bool:
    """The app's own code all the way to Google's address (e2e/wire.mjs); only Google is a stand-in."""
    data_dir, up_dir = tmp / "wire-data", tmp / "wire-uploads"
    data_dir.mkdir(); up_dir.mkdir()
    be_port, fe_port = int(os.environ.get("MV_E2E_WIRE_BACKEND_PORT", "8017")), int(os.environ.get("MV_E2E_WIRE_FRONTEND_PORT", "5187"))
    env = dict(os.environ, MANGAVERSE_DATA_DIR=str(data_dir), MANGAVERSE_UPLOAD_DIR=str(up_dir), MANGAVERSE_BACKEND_PORT=str(be_port),
               PYTHONIOENCODING="utf-8")
    env.pop("MANGAVERSE_TEST_USE_REAL_DATA", None)
    api, web = f"http://127.0.0.1:{be_port}", f"http://127.0.0.1:{fe_port}"
    be = subprocess.Popen([PY, str(ROOT / "tests" / "e2e_wire_backend.py"), str(be_port)], cwd=str(ROOT), env=env,
                          stdout=open(logs / "wire-backend.log", "wb"), stderr=subprocess.STDOUT)
    procs.append(be)
    wait_ok(f"{api}/api/health", "wire backend", be)
    vite = subprocess.Popen(["node", str(FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"), "--host", "127.0.0.1", "--port", str(fe_port),
                             "--strictPort", "--bypass-lock"], cwd=str(FRONTEND), env=env, stdout=open(logs / "wire-vite.log", "wb"), stderr=subprocess.STDOUT)
    procs.append(vite)
    wait_ok(f"{web}/api/health", "vite (wire)", vite)
    warm(web)
    book = import_file("e2e_wire.cbz", "application/zip", build_cbz([(f"WIRE PAGE {i}", "COME WITH ME") for i in range(1, 7)]), api=api)
    return node_suite(suite, [f"e2e/{suite}.mjs", web, api, book, os.environ.get("MV_E2E_WIRE_PORT", "9341"),
                               os.environ.get("MV_WIRE_PART", "")], timeout=700)[0]  # MV_WIRE_PART: one part of the suite alone


def run_text_tools_suite(api: str, web: str, book: str) -> bool:
    """Meaning, highlights and notes in every reader, dictionary, complete backup (e2e/text_tools.mjs)."""
    return node_suite("text_tools", ["e2e/text_tools.mjs", web, api, book, os.environ.get("MV_E2E_TEXT_PORT", "9393")], timeout=300)[0]


def run_follow_suite(tmp: Path, api: str, web: str) -> bool:
    """In full screen, what is being read aloud stays in view: Magic, Manga Reader, Books (e2e/follow.mjs)."""
    import io
    import random
    import zipfile

    from PIL import Image
    from pypdf import PdfWriter

    from fixtures_reading import novel_pdf
    from test_books_epub import make_epub

    sizes = [(800, 1200), (800, 600), (800, 3600), (800, 1200), (800, 2400), (1200, 700), (800, 1200), (800, 3000), (800, 1200), (800, 1200), (800, 2000), (800, 1200)]
    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as f:
        for n, size in enumerate(sizes, 1):
            x = io.BytesIO()
            Image.new("RGB", size, (40 + 15 * n, 90, 230 - 15 * n)).save(x, "PNG")
            f.writestr(f"{n:02}.png", x.getvalue())
    manga = import_file("e2e_follow.cbz", "application/zip", z.getvalue(), api=api)
    segs = [{"segment_id": f"follow-{n}", "manga_id": manga, "chapter_id": None, "page_number": n, "order": n - 1, "script": [], "source": "ai", "language": "en",
             "narration": f"Leaf {n} of the picture book is spoken now, slowly and to its very end, for the people in the last row.", "style": "natural",
             "model_id": "synthetic-e2e-fixture", "invented_content": False} for n in range(1, len(sizes) + 1)]
    d = tmp / "ai-data" / "story" / manga
    d.mkdir(parents=True, exist_ok=True)
    (d / "ai_narration_en.json").write_text(json.dumps(segs), encoding="utf-8")
    paras = "".join(f"<p>Paragraph {n} tells of the old gate and the garden behind it.{' The path went on and on between the walls.' * (2 + n % 5 * 3)}</p>" for n in range(1, 41))
    (tmp / "follow.epub").write_bytes(make_epub({"OEBPS/Text/one.xhtml": f"<html><body><h1>One</h1>{paras}</body></html>".encode()}))
    pages = []  # twelve chapters of one page
    words = ("boat lamp harbour rain letter bell loft sail street keeper home winter garden bridge candle river market window stone silver "
             "quiet slowly under before beyond carried waited opened counted crossed answered gathered remembered followed the a her his their").split()
    rnd = random.Random(7)
    titles = ["The Harbour", "A Lamp", "Rain at Noon", "Old Letters", "The Ferry", "Salt", "Seven Bells", "The Loft", "Under Sail", "A Quiet Street", "The Keeper", "Home"]
    for n in range(1, 13):
        pages.append([titles[n - 1], *(" ".join(rnd.choice(words) for _ in range(11)).capitalize() + "." for k in range(1, 26))])
    w = PdfWriter(clone_from=io.BytesIO(novel_pdf(pages, "Twelve Chapters")))
    for n in range(1, 13):
        w.add_outline_item(title=titles[n - 1], page_number=n - 1)
    w.write(str(tmp / "follow.pdf"))
    return node_suite("follow", ["e2e/follow.mjs", web, api, os.environ.get("MV_E2E_FOLLOW_PORT", "9401"), manga, str(tmp / "follow.epub"), str(tmp / "follow.pdf")], timeout=580)[0]


def run_place_suite(tmp: Path, api: str, web: str) -> bool:
    """Continue goes on at the sentence and the words where reading stopped (e2e/place.mjs)."""
    from book_samples import pdf
    from test_books_epub import make_epub

    def sentence(n: int) -> str:
        return f"Sentence {n} of the garden tells of the old gate."

    def chapter(title: str, paras: list[str]) -> bytes:
        return f"<html><body><h1>{title}</h1>{''.join(f'<p>{p}</p>' for p in paras)}</body></html>".encode()

    long = " ".join(sentence(n) for n in range(1, 61))
    files = {"OEBPS/Text/two b.xhtml": chapter("Chapter One", [long, "A short one.", "The third paragraph is short, too.", "The last words of the chapter."]),
             "OEBPS/Text/one.xhtml": chapter("Chapter Two", [f"Line {n} of the second chapter." for n in range(1, 16)])}
    paths = []
    for name in ("place_a", "place_b"):
        p = tmp / f"{name}.epub"
        p.write_bytes(make_epub({**files, "OEBPS/id.txt": name.encode()}))
        paths.append(str(p))
    (tmp / "place.pdf").write_bytes(pdf())
    manga = import_file("e2e_place.cbz", "application/zip", build_cbz([(f"LEAF {n}", "") for n in range(1, 7)]), api=api)
    segs = []
    for n in range(1, 7):
        said = [f"Leaf {n} Sentence {k} of the picture is spoken now." for k in range(1, 13)]
        script = [{"speaker": None, "text": " ".join(said[:5]), "kind": "narration", "tone": "calm"},
                  {"speaker": "Mira", "text": " ".join(said[5:7]), "kind": "dialogue", "tone": "tense"},
                  {"speaker": None, "text": " ".join(said[7:]), "kind": "narration", "tone": "calm"}] if n % 2 == 0 else []
        segs.append({"segment_id": f"place-{n}", "manga_id": manga, "chapter_id": None, "page_number": n, "order": n - 1, "narration": " ".join(said),
                     "script": script, "source": "ai", "language": "en", "style": "natural", "model_id": "synthetic-e2e-fixture", "invented_content": False})
    d = tmp / "ai-data" / "story" / manga
    d.mkdir(parents=True, exist_ok=True)
    (d / "ai_narration_en.json").write_text(json.dumps(segs), encoding="utf-8")
    return node_suite("place", ["e2e/place.mjs", web, api, os.environ.get("MV_E2E_PLACE_PORT", "9397"), *paths, str(tmp / "place.pdf"), manga], timeout=500)[0]


def run_book_formats_suite(tmp: Path, api: str, web: str) -> bool:
    """The Books Reader with a file of every format (e2e/book_formats.mjs); MV_BOOK_EXTRA = folder with more files."""
    from book_samples import all_files

    d = tmp / "book_files"
    d.mkdir(exist_ok=True)
    for name, data in all_files().items():
        (d / name).write_bytes(data)
    return node_suite("book_formats", ["e2e/book_formats.mjs", web, api, str(d), os.environ.get("MV_E2E_FORMATS_PORT", "9395")], timeout=400)[0]


def run_book_view_suite(tmp: Path, web: str) -> bool:
    """Books: the chosen paragraph stays on the page shown (e2e/book_view.mjs)."""
    from book_samples import all_files

    d = tmp / "book_files"
    d.mkdir(exist_ok=True)
    (d / "garden.epub").write_bytes(all_files()["garden.epub"])
    return node_suite("book_view", ["e2e/book_view.mjs", web, str(d), os.environ.get("MV_E2E_VIEW_PORT", "9396")], timeout=400)[0]


def run_early_text_suite(api: str, web: str) -> bool:
    """Reading starts with the first finished paragraph (e2e/early_text.mjs)."""
    return node_suite("early_text", ["e2e/early_text.mjs", web, api, os.environ.get("MV_E2E_EARLY_PORT", "9391")], timeout=400)[0]


def run_four_tries_suite(api: str, web: str) -> bool:
    """At most 4 failed requests, then only a click asks again (e2e/four_tries.mjs)."""
    book = import_file("e2e_four_tries.cbz", "application/zip", build_cbz([(f"FOUR TRIES PAGE {p}", "") for p in range(1, 6)]), api=api)
    return node_suite("four_tries", ["e2e/four_tries.mjs", web, api, os.environ.get("MV_E2E_FOUR_PORT", "9383"), book], timeout=300)[0]


def run_slow_gemini_suite(api: str, web: str) -> bool:
    """Gemini answers slowly (e2e/slow_gemini.mjs); MV_SLOW_PART = slow / slower / faults / dead / stop / story."""
    book = import_file("e2e_slow.cbz", "application/zip", build_cbz([(f"SLOW STORY PAGE {p}", "") for p in range(1, 13)]), api=api)
    return node_suite("slow_gemini", ["e2e/slow_gemini.mjs", web, api, os.environ.get("MV_E2E_SLOW_PORT", "9398"), book,
                                      os.environ.get("MV_SLOW_PART", "")], timeout=560)[0]


def run_zero_skip_suite(tmp: Path, api: str, web: str) -> bool:
    """Round 34 (e2e/zero_skip.mjs); MV_ZERO_PART = magic / off / trouble / others."""
    font = "C:/Windows/Fonts/msyhbd.ttc"
    zh = [("我们该走了时间不多", "你为什么还没说话"), ("这个问题让我来处理", "他们从东边进来"), ("请听我说别动手", "谁在门外说话"), ("现在开始战斗", "这是最后的机会")]
    story, reader = (import_file(f"e2e_zero_{n}.cbz", "application/zip", build_cbz(pages, font), api=api)
                     for n, pages in (("story", zh), ("reader", zh[::-1])))
    for m in (story, reader):
        for p in range(1, 5):
            http("POST", f"{api}/api/library/{m}/pages/{p}/ocr?lang=auto", b"", timeout=180)
    gap = import_file("e2e_zero_gap.cbz", "application/zip", build_cbz([("THE DOOR IS OPEN", "COME INSIDE NOW"), ("", ""), ("WHO IS THERE", "NOBODY ANSWERED")]), api=api)
    for p in (1, 3):
        http("POST", f"{api}/api/library/{gap}/pages/{p}/ocr?lang=eng", b"", timeout=180)
    raw = http("POST", f"{api}/api/story/session/{reader}/segments/generate?lang=en", b"")[1]
    own = tmp / "ai-data" / "story" / reader / "segments.json"
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_bytes(raw)
    part = os.environ.get("MV_ZERO_PART", "")
    if os.environ.get("E2E_NO_ASIAN_OCR") and not part:
        part = "basic"  # what a new user sees there is checked instead
        SKIPPED["zero_skip (chapters in five languages)"] = "Tesseract data for Japanese, Korean and Chinese is not installed"
    return node_suite("zero_skip", ["e2e/zero_skip.mjs", web, api, os.environ.get("MV_E2E_ZERO_PORT", "9395"), story, gap, reader,
                                    part], timeout=560)[0]


def run_own_text_suite(api: str, web: str) -> bool:
    """Round 35 (e2e/own_text.mjs): pages nobody ran OCR on; page 2 is empty, page 4 says only "...". MV_OWN_PART=reader: only the Reader."""
    books = []
    for n in ("story", "reader"):
        m = import_file(f"e2e_own_{n}.cbz", "application/zip", build_cbz(
            [("THE DOOR IS OPEN", f"COME INSIDE {n}"), ("", ""), ("WHO IS THERE", "NOBODY ANSWERED"), ("WAIT", ""),
             ("WE MUST LEAVE", "RIGHT NOW"), ("THE OLD HOUSE", "IS EMPTY")]), api=api)
        if n == "reader":  # (the other suite half does this itself, while reading)
            http("POST", f"{api}/api/library/{m}/pages/4/ocr/correct", json.dumps({"corrected_text": "... !!"}).encode(),
                 {"Content-Type": "application/json"}, timeout=180)
        books.append(m)
    return node_suite("own_text", ["e2e/own_text.mjs", web, api, os.environ.get("MV_E2E_OWN_PORT", "9397"), *books,
                                   os.environ.get("MV_OWN_PART", "")], timeout=400)[0]


def run_voice_store_suite(tmp: Path, api: str, web: str) -> bool:
    """Generated audio ahead, gaps and order in all four readers (e2e/voice_store.mjs)."""
    books = [import_file(f"e2e_voice_{n}.cbz", "application/zip", build_cbz([(f"VOICE {n} PAGE {p}", "") for p in range(1, n + 1)]), api=api)
             for n in (24, 8)]
    for p in (1, 5):  # these pages have their own text
        http("POST", f"{api}/api/library/{books[1]}/pages/{p}/ocr?lang=eng", b"", timeout=180)
    # The Manga Reader reads page text from the story file (older books have one).
    raw = http("POST", f"{api}/api/story/session/{books[1]}/segments/generate?lang=en", b"")[1]
    own = tmp / "ai-data" / "story" / books[1] / "segments.json"
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_bytes(raw)
    epub = tmp / "e2e_voice.epub"
    epub.write_bytes(build_long_epub(6))
    return node_suite("voice_store", ["e2e/voice_store.mjs", web, api, os.environ.get("MV_E2E_VOICE_PORT", "9391"), *books, str(epub)], timeout=560)[0]


def run_stop_suite(api: str, web: str) -> bool:
    books = [import_file(f"e2e_stop_{i}.cbz", "application/zip",
                         build_cbz([(f"STOP {i} PAGE {p}", "") for p in range(1, 7)]), api=api) for i in range(1, 12)]
    return node_suite("stop", ["e2e/stop.mjs", web, api, os.environ.get("MV_E2E_STOP_PORT", "9371"), *books], timeout=400)[0]


def build_long_epub(n: int) -> bytes:
    """n sections of two paragraphs each (e2e/books_flow.mjs)."""
    import io
    import zipfile as _zf
    ids = range(1, n + 1)
    files = {"mimetype": "application/epub+zip",
             "META-INF/container.xml": '<container><rootfiles><rootfile full-path="b.opf"/></rootfiles></container>',
             "b.opf": '<package xmlns="http://www.idpf.org/2007/opf"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
                      '<dc:title>E2E Flow Book</dc:title><dc:language>en</dc:language></metadata><manifest>'
                      + "".join(f'<item id="s{i}" href="s{i}.xhtml" media-type="application/xhtml+xml"/>' for i in ids)
                      + "</manifest><spine>" + "".join(f'<itemref idref="s{i}"/>' for i in ids) + "</spine></package>",
             **{f"s{i}.xhtml": f"<html><body><h1>Chapter {i}</h1><p>Section {i} begins.</p><p>Section {i} ends.</p></body></html>" for i in ids}}
    buf = io.BytesIO()
    with _zf.ZipFile(buf, "w", _zf.ZIP_DEFLATED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buf.getvalue()


def run_books_flow_suite(tmp: Path, api: str, web: str) -> bool:
    """Books while Gemini fails or is slow (e2e/books_flow.mjs)."""
    epubs = []
    for i in (4, 5, 6):
        epubs.append(tmp / f"e2e_books_flow_{i}.epub")
        epubs[-1].write_bytes(build_long_epub(i))
    return node_suite("books_flow", ["e2e/books_flow.mjs", web, api, os.environ.get("MV_E2E_BOOKS_FLOW_PORT", "9377"),
                                     *map(str, epubs)], timeout=300)[0]


def run_flow_suite(api: str, web: str) -> bool:
    """Magic, Story and Gemini trouble together (e2e/flow.mjs)."""
    books = [import_file(f"e2e_flow_{i}.cbz", "application/zip",
                         build_cbz([(f"FLOW {i} PAGE {p}", "") for p in range(1, 5)]), api=api) for i in range(1, 4)]
    return node_suite("flow", ["e2e/flow.mjs", web, api, os.environ.get("MV_E2E_FLOW_PORT", "9375"), *books], timeout=520)[0]


def run_switches_suite(api: str, web: str) -> bool:
    """Layout, language, page and app changes while the voice speaks (e2e/switches.mjs)."""
    books = [import_file(f"e2e_switch_{i}.cbz", "application/zip",
                         build_cbz([(f"FLOW {i} PAGE {p}", "") for p in range(1, 9 if i == 1 else 5)]), api=api) for i in range(1, 4)]
    return node_suite("switches", ["e2e/switches.mjs", web, api, os.environ.get("MV_E2E_SWITCHES_PORT", "9395"), *books], timeout=400)[0]


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="keep the temp folder")
    ap.add_argument("--only", default="", help="comma list: narration,reader,story,viewports")
    a = ap.parse_args()
    only = {s.strip() for s in a.only.split(",") if s.strip()}

    tmp = Path(tempfile.mkdtemp(prefix="mangaverse-e2e-"))
    # The browser suites make a new Chrome profile (50-150 MB) per start in the temporary folder and never
    # removed it: 3,136 of them had filled a whole drive (30 Dec). Made in here, they go with this folder.
    os.environ["TEMP"] = os.environ["TMP"] = os.environ["TMPDIR"] = str(tmp)
    data_dir, up_dir = tmp / "data", tmp / "uploads"
    data_dir.mkdir(); up_dir.mkdir()
    env = dict(os.environ, MANGAVERSE_DATA_DIR=str(data_dir), MANGAVERSE_UPLOAD_DIR=str(up_dir),
               MANGAVERSE_BACKEND_PORT=str(BACKEND_PORT), MV_WEB_URL=WEB, PYTHONIOENCODING="utf-8")
    env.pop("MANGAVERSE_TEST_USE_REAL_DATA", None)
    logs = tmp / "logs"; logs.mkdir()
    procs: list[subprocess.Popen] = []
    results: dict[str, bool] = {}
    parts = optional_parts(env)
    os.environ.update({f"E2E_NO_{k}": "" if v else "1" for k, v in parts.items()})
    try:
        for suite in ("wire", "every_action"):  # the real way to Google's address; the buttons no other suite presses
            if only and suite not in only:
                continue
            work = tmp / suite
            work.mkdir()
            started = len(procs)
            results[suite] = run_wire_suite(work, logs, procs, suite)
            for p in reversed(procs[started:]):  # both use the same ports
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
                p.wait(timeout=20)
            if only == {suite}:
                return 0 if results[suite] else 1
        be = subprocess.Popen([PY, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(BACKEND_PORT)],
                              cwd=str(ROOT), env=env, stdout=open(logs / "backend.log", "wb"), stderr=subprocess.STDOUT)
        procs.append(be)
        wait_ok(f"{API}/api/health", "backend", be)
        vite = subprocess.Popen(["node", str(FRONTEND / "node_modules" / "vite" / "bin" / "vite.js"), "--host", "127.0.0.1",
                                 "--port", str(FRONTEND_PORT), "--strictPort", "--bypass-lock"],
                                cwd=str(FRONTEND), env=env, stdout=open(logs / "vite.log", "wb"), stderr=subprocess.STDOUT)
        procs.append(vite)
        wait_ok(f"{WEB}/", "vite", vite)
        wait_ok(f"{WEB}/api/health", "vite /api proxy", vite)
        warm(WEB)

        reader_cbz = build_cbz([(f"HELLO KAEL {i}", "WE LEAVE AT DAWN") for i in range(1, 7)])
        (tmp / "e2e_reader.cbz").write_bytes(reader_cbz)
        reader_id = import_file("e2e_reader.cbz", "application/zip", reader_cbz)
        ocr_id = import_file("e2e_story.cbz", "application/zip",
                             build_cbz([(f"HELLO KAEL {i}", "WE LEAVE AT DAWN") for i in (1, 2, 3)]))
        # Real local OCR (Tesseract) on the story book, then OCR-grounded segments.
        for pg in (1, 2, 3):
            st, raw = http("POST", f"{API}/api/library/{ocr_id}/pages/{pg}/ocr?lang=eng", b"", timeout=180)
            if st != 200 or not json.loads(raw).get("text", "").strip():
                raise RuntimeError(f"OCR page {pg} failed: {st} {raw[:200]!r}")
        st, raw = http("POST", f"{API}/api/story/session/{ocr_id}/segments/generate?lang=en", b"")
        if st != 200 or not json.loads(raw):
            raise RuntimeError(f"segment generation failed: {st} {raw[:200]!r}")
        ai_id = import_file("e2e_ai.pdf", "application/pdf",
                            build_text_pdf(["Page one.", "Page two.", "Page three."], title="E2E AI Fixture Book"))
        write_ai_fixture(data_dir, ai_id)
        hindi_id = import_file("e2e_hindi10.pdf", "application/pdf",
                               build_text_pdf([f"Page {i}." for i in range(1, 11)], title="E2E Hindi 10 Pages"))
        write_hindi_fixture(data_dir, hindi_id)
        print(f"isolated data: {data_dir}\nbooks: reader={reader_id} story={ocr_id} ai-fixture={ai_id} hindi10={hindi_id}")

        shots = tmp / "screens"; shots.mkdir()
        epub_path = tmp / "e2e_book.epub"
        epub_path.write_bytes(build_epub())
        sys.path.insert(0, str(ROOT / "tests"))
        import fixtures_reading as _fx
        uni = tmp / "universal"; uni.mkdir()
        (uni / "river-novel.pdf").write_bytes(_fx.novel_pdf(_fx.novel_pages()))
        (uni / "comic-vol1.epub").write_bytes(_fx.comic_epub())
        (uni / "scanned.pdf").write_bytes(_fx.picture_pdf())
        (uni / "web-novel.txt").write_bytes("Chapter 1: Start\n\nIt began.\n\nChapter 2: Next\n\nIt went on.".encode("utf-8"))
        if _fx.fonts_available():
            strip = _fx.webtoon_strip("ko", colour=True, seed=40, panels=10)
            (uni / "webtoon.cbz").write_bytes(_fx.cbz(_fx.cut_strip(strip), _fx.comicinfo("ko")))
            (uni / "manga-ja.cbz").write_bytes(_fx.cbz(
                [_fx.comic_page("ja", vertical_text=True, colour=False, seed=k) for k in range(6)],
                _fx.comicinfo("ja", "YesAndRightToLeft")))
            (uni / "scanned-book.pdf").write_bytes(_fx.scanned_text_pdf())
            import test_page_language as _pl

            if _pl.ready("ja", "en", "ko"):
                (uni / "three-languages.cbz").write_bytes(_fx.cbz([_pl.page(*[x] * 4) for x in ("ja", "en", "ko")]))
        (uni / "xianxia.txt").write_bytes(_fx.XIANXIA_TXT.encode("utf-8"))
        (uni / "restricted-access.pdf").write_bytes(_fx.restricted_pdf(accessibility=True))
        (uni / "restricted-none.pdf").write_bytes(_fx.restricted_pdf(accessibility=False))
        (uni / "open-novel.pdf").write_bytes(_fx.novel_pdf([p + p[:12] for p in _fx.novel_pages()], title="Open Novel"))
        suites = [
            ("narration", ["e2e/run-narration-e2e.mjs", f"{WEB}/e2e/narration.html"]),
            ("reader", ["e2e/reader.mjs", WEB, reader_id]),
            ("story", ["e2e/story.mjs", WEB, ocr_id, ai_id]),
            ("app_shell", ["e2e/app_shell.mjs", WEB, reader_id, str(tmp / "e2e_reader.cbz"), ocr_id]),
            ("settings", ["e2e/settings.mjs", WEB, reader_id]),
            ("welcome", ["e2e/welcome.mjs", WEB, reader_id, str(shots)]),
            ("viewports", ["e2e/viewports.mjs", WEB, str(shots)]),
            ("books", ["e2e/books.mjs", WEB, str(epub_path)]),
            ("paste", ["e2e/paste.mjs", WEB]),
            ("magic", ["e2e/magic.mjs", WEB]),
            ("extension", ["e2e/extension.mjs", WEB, API]),
            ("extension_magic", ["e2e/extension_magic.mjs", WEB, API]),
            ("extension_compat", ["e2e/extension_compat.mjs", WEB, API]),
            ("usage", ["e2e/usage.mjs", WEB]),
            ("studio", ["e2e/studio.mjs", WEB]),
            ("classify", ["e2e/classify.mjs", WEB, str(uni / "webtoon.cbz"), str(uni / "manga-ja.cbz"),
                          str(uni / "scanned-book.pdf")]),
            ("ocr_languages", ["e2e/ocr_languages.mjs", WEB, str(uni / "three-languages.cbz")]),
            ("book_names", ["e2e/book_names.mjs", WEB, str(uni / "xianxia.txt")]),
            ("accessibility", ["e2e/accessibility.mjs", WEB, str(uni / "restricted-access.pdf"),
                               str(uni / "restricted-none.pdf"), str(uni / "open-novel.pdf")]),
            ("universal", ["e2e/universal.mjs", WEB, str(uni / "river-novel.pdf"), str(uni / "comic-vol1.epub"),
                           str(uni / "scanned.pdf"), str(uni / "web-novel.txt")]),
            ("hindi10", ["e2e/hindi10.mjs", WEB, hindi_id, str(ROOT / "tests" / "fixtures" / "hindi_story_10_pages.json"),
                         str(ROOT / "_dev_scripts" / "evidence" / "hindi_10_pages.wav"),
                         str(ROOT / "_dev_scripts" / "evidence" / "hindi_10_pages_report.json")]),
        ]
        for name, args in suites:
            if only and name not in only:
                continue
            # Every suite starts as on a new computer; one that ended in Hindi made the next ones fail.
            for key, value in (("response_language", "en"), ("tts_engine", "browser")):
                st, raw = http("PUT", f"{API}/api/settings/{key}", json.dumps({"key": key, "value": value}).encode(),
                               {"Content-Type": "application/json"})
                if st != 200:
                    raise RuntimeError(f"could not reset {key}: {st} {raw[:200]!r}")
            if name == "reader":
                # A fresh install shows the onboarding wizard (a modal). The reader
                # suite drags with real mouse coordinates, so dismiss it first,
                # exactly as a user would. The story suite tests the wizard itself.
                http("PUT", f"{API}/api/onboarding", json.dumps({"skipped": True}).encode(),
                     {"Content-Type": "application/json"})
            results[name], _ = node_suite(name, args, timeout=1500 if name == "hindi10" else 600)
        if not only or "aistory" in only:
            results["aistory"] = run_aistory_suite(tmp, logs, procs)
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True)
        if a.keep:
            print(f"kept: {tmp}")
        else:
            for _ in range(10):  # a closing Chrome holds its files for a moment
                time.sleep(1)
                shutil.rmtree(tmp, ignore_errors=True)
                if not tmp.exists():
                    break
            else:
                print(f"note: could not remove all of {tmp}")

    print("\n===== SUMMARY")
    for k, v in results.items():
        if k not in SKIPPED or not v:
            print(f"  {k:10} {'PASS' if v else 'FAIL'}")
    for k, why in SKIPPED.items():
        print(f"  {k:10} SKIP: {why}")
    return 0 if results and all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
