"""End-to-end API tests against a REAL running uvicorn server (no mocks).

Spins up `uvicorn backend.main:app` on 127.0.0.1, exercises HTTP endpoints with
stdlib urllib, and tears the server down. Multipart bodies are built by hand.
Created uploads are removed afterwards; pre-existing user data is untouched.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import json
import os
import subprocess
import sys
import time
import unittest
import urllib.error
import urllib.request
import uuid
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from backend import config as _CFG  # isolated data dir (see tests/__init__.py)

VENV_PY = PROJECT_ROOT / ".venv" / "Scripts" / "python.exe"
PYTHON = str(VENV_PY) if VENV_PY.exists() else sys.executable
PORT = int(os.environ.get("MANGAVERSE_TEST_PORT", "8765"))
BASE = f"http://127.0.0.1:{PORT}"
SAMPLES = PROJECT_ROOT / "samples"
UPLOADS = _CFG.UPLOAD_DIR


def _multipart(field: str, filename: str, content_type: str, data: bytes) -> tuple[bytes, str]:
    boundary = "----mvtest" + uuid.uuid4().hex
    crlf = b"\r\n"
    body = b""
    body += b"--" + boundary.encode() + crlf
    body += f'Content-Disposition: form-data; name="{field}"; filename="{filename}"'.encode() + crlf
    body += f"Content-Type: {content_type}".encode() + crlf + crlf
    body += data + crlf
    body += b"--" + boundary.encode() + b"--" + crlf
    return body, boundary


def _request(method: str, path: str, data: bytes | None = None, headers: dict | None = None, timeout=30):
    url = BASE + path
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            return resp.status, raw
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def _get_json(path: str):
    status, raw = _request("GET", path)
    return status, json.loads(raw.decode("utf-8")) if raw else None


class TestApi(unittest.TestCase):
    server: subprocess.Popen | None = None
    created: list[Path] = []

    @classmethod
    def setUpClass(cls):
        if not (SAMPLES / "test_english_text.pdf").exists():
            sys.path.insert(0, str(PROJECT_ROOT / "tests"))
            import make_test_pdfs  # noqa: E402

            make_test_pdfs.main()
        env = dict(os.environ, PYTHONIOENCODING="utf-8")
        cls.server = subprocess.Popen(
            [PYTHON, "-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", str(PORT)],
            cwd=str(PROJECT_ROOT), env=env,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        )
        # Wait for health.
        deadline = time.time() + 40
        ok = False
        while time.time() < deadline:
            if cls.server.poll() is not None:
                out = cls.server.stdout.read().decode("utf-8", "replace") if cls.server.stdout else ""
                raise RuntimeError(f"uvicorn exited early:\n{out}")
            try:
                status, _ = _get_json("/api/health")
                if status == 200:
                    ok = True
                    break
            except Exception:
                time.sleep(0.3)
        if not ok:
            raise RuntimeError("uvicorn did not become healthy in time")

    @classmethod
    def tearDownClass(cls):
        if cls.server and cls.server.poll() is None:
            cls.server.terminate()
            try:
                cls.server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                cls.server.kill()
        # Remove only uploads created by this test run.
        for p in cls.created:
            try:
                p.unlink(missing_ok=True)
            except OSError:
                pass

    # ---------- helpers ----------
    def _upload(self, filename: str, content_type: str, data: bytes):
        body, boundary = _multipart("file", filename, content_type, data)
        return _request("POST", "/api/pdfs/upload", data=body,
                        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})

    def _track_upload(self, doc_id: str):
        self.created.append(UPLOADS / f"{doc_id}.pdf")
        self.created.append(UPLOADS / f"{doc_id}.json")

    # ---------- tests ----------
    @_testenv.needs_tesseract()
    def test_01_health(self):
        status, body = _get_json("/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "ok")
        self.assertTrue(body["local_only"])
        self.assertFalse(body["ai_story_engine"])
        self.assertTrue(body["tesseract_available"])
        self.assertIn("eng", body["tesseract_languages"])
        self.assertIn("hin", body["tesseract_languages"])  # installed for this app
        self.assertEqual(body["ocr_supported_languages"], list(_CFG.SUPPORTED_OCR_LANGS))
        self.assertEqual(body["ocr_supported_languages"][:2], ["eng", "hin"])
        self.assertTrue(body["pypdf_version"])
        self.assertTrue(body["pillow_version"])
        self.assertTrue(body["upload_dir"].startswith(str(_CFG.UPLOAD_DIR)))

    def test_02_upload_metadata_pages_text(self):
        pdf = (SAMPLES / "test_english_text.pdf").read_bytes()
        status, raw = self._upload("My Test.pdf", "application/pdf", pdf)
        self.assertEqual(status, 201, raw)
        info = json.loads(raw.decode("utf-8"))
        self._track_upload(info["doc_id"])
        self.assertEqual(info["page_count"], 2)
        self.assertEqual(info["original_filename"], "My Test.pdf")
        self.assertEqual(info["title"], "MangaVerse English Test")
        self.assertEqual(info["author"], "MangaVerse QA")
        doc_id = info["doc_id"]

        # metadata
        status, meta = _get_json(f"/api/pdfs/{doc_id}")
        self.assertEqual(status, 200)
        self.assertEqual(meta["page_count"], 2)
        # pages
        status, pages = _get_json(f"/api/pdfs/{doc_id}/pages")
        self.assertEqual(status, 200)
        self.assertEqual(pages["page_count"], 2)
        self.assertEqual(len(pages["pages"]), 2)
        # page-wise pypdf text
        status, p1 = _get_json(f"/api/pdfs/{doc_id}/pages/1/text?ocr=never")
        self.assertEqual(status, 200)
        self.assertEqual(p1["source"], "pypdf")
        self.assertIn("test page one", p1["text"])
        self.assertFalse(p1["ocr_used"])
        status, p2 = _get_json(f"/api/pdfs/{doc_id}/pages/2/text?ocr=never")
        self.assertIn("Page two", p2["text"])
        self.assertNotIn("Page two", p1["text"])
        # out of range
        status, _ = _get_json(f"/api/pdfs/{doc_id}/pages/99/text")
        self.assertEqual(status, 404)
        status, _ = _get_json(f"/api/pdfs/{doc_id}/pages/0/text")
        self.assertEqual(status, 404)
        # serve file for PDF.js
        status, raw_pdf = _request("GET", f"/api/pdfs/{doc_id}/file")
        self.assertEqual(status, 200)
        self.assertTrue(raw_pdf.startswith(b"%PDF"))
        self.assertEqual(len(raw_pdf), len(pdf))

    def test_03_upload_validation(self):
        # not a PDF (bad magic)
        status, _ = self._upload("fake.pdf", "application/pdf", b"definitely not a pdf")
        self.assertEqual(status, 422)
        # wrong extension
        status, _ = self._upload("image.png", "image/png", b"\x89PNG\r\n\x1a\n....")
        self.assertIn(status, (415, 422))
        # empty
        status, _ = self._upload("empty.pdf", "application/pdf", b"")
        self.assertEqual(status, 422)
        # path traversal in filename is sanitized, not used as a path
        pdf = (SAMPLES / "test_english_text.pdf").read_bytes()
        status, raw = self._upload("../../evil.pdf", "application/pdf", pdf)
        self.assertEqual(status, 201, raw)
        info = json.loads(raw.decode("utf-8"))
        self._track_upload(info["doc_id"])
        self.assertEqual(info["original_filename"], "evil.pdf")
        self.assertTrue((UPLOADS / f"{info['doc_id']}.pdf").is_file())
        self.assertFalse((PROJECT_ROOT.parent / "evil.pdf").exists())
        self.assertFalse((PROJECT_ROOT / "evil.pdf").exists())

    def test_04_unknown_doc_404(self):
        status, _ = _get_json("/api/pdfs/" + "0" * 32)
        self.assertEqual(status, 404)
        status, _ = _get_json("/api/pdfs/not-a-real-id")
        self.assertEqual(status, 404)
        status, _ = _get_json("/api/pdfs/" + "0" * 32 + "/pages")
        self.assertEqual(status, 404)
        # traversal attempt in id
        status, _ = _get_json("/api/pdfs/..%2F..%2Fwindows/file")
        self.assertIn(status, (404, 422))

    @_testenv.needs_tesseract()
    def test_05_ocr_fallback_on_scanned_pdf(self):
        pdf = (SAMPLES / "test_scanned_english.pdf").read_bytes()
        status, raw = self._upload("scanned.pdf", "application/pdf", pdf)
        self.assertEqual(status, 201, raw)
        info = json.loads(raw.decode("utf-8"))
        self._track_upload(info["doc_id"])
        doc_id = info["doc_id"]
        # auto OCR fallback on embedded image
        status, p = _get_json(f"/api/pdfs/{doc_id}/pages/1/text?ocr=auto&lang=eng")
        self.assertEqual(status, 200)
        self.assertEqual(p["source"], "ocr", p)
        self.assertTrue(p["ocr_used"])
        self.assertTrue(p["text"].strip())
        low = p["text"].lower()
        self.assertTrue(any(k in low for k in ("mangaverse", "scanned", "ocr", "tesseract")), p["text"])
        # explicit OCR endpoint
        status, raw2 = _request("POST", f"/api/pdfs/{doc_id}/pages/1/ocr?lang=eng")
        self.assertEqual(status, 200)
        p2 = json.loads(raw2.decode("utf-8"))
        self.assertEqual(p2["source"], "ocr")
        self.assertTrue(p2["text"].strip())
        # ocr=never returns honest empty
        status, p3 = _get_json(f"/api/pdfs/{doc_id}/pages/1/text?ocr=never")
        self.assertEqual(p3["source"], "none")
        self.assertEqual(p3["text"].strip(), "")

    @_testenv.needs_tesseract()
    def test_06_standalone_ocr_endpoint(self):
        # OCR an uploaded image directly.
        from PIL import Image, ImageDraw  # noqa: E402

        img = Image.new("RGB", (1000, 300), "white")
        d = ImageDraw.Draw(img)
        try:
            font = ImageDraw.ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 48)
        except Exception:
            from PIL import ImageFont  # noqa: E402

            font = ImageFont.load_default()
        d.text((40, 120), "MangaVerse OCR test 123", font=font, fill="black")
        tmp = _CFG.DATA_DIR / f"_ocr_test_{uuid.uuid4().hex}.png"
        img.save(tmp, "PNG")
        try:
            body, boundary = _multipart("file", tmp.name, "image/png", tmp.read_bytes())
            status, raw = _request("POST", "/api/ocr?lang=eng", data=body,
                                   headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
            self.assertEqual(status, 200, raw)
            r = json.loads(raw.decode("utf-8"))
            self.assertTrue(r["text"].strip())
            self.assertIn("MangaVerse", r["text"])
            from backend import line_ocr  # noqa: E402

            # The reader that really read it is named (the server runs with this environment).
            self.assertEqual(r["engine"], "ppocr" if line_ocr.available() else "tesseract")
        finally:
            tmp.unlink(missing_ok=True)
        # invalid image
        body, boundary = _multipart("file", "x.png", "image/png", b"not an image")
        status, _ = _request("POST", "/api/ocr", data=body,
                             headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        self.assertEqual(status, 422)

    @_testenv.needs_tesseract()
    def test_07_ocr_languages(self):
        status, body = _get_json("/api/ocr/languages")
        self.assertEqual(status, 200)
        self.assertIn("eng", body["available"])
        self.assertIn("hin", body["available"])
        self.assertEqual(body["supported"], list(_CFG.SUPPORTED_OCR_LANGS))
        self.assertTrue(body["tesseract_available"])

    def test_08_story_engine_not_ai(self):
        status, body = _get_json("/api/story-engine")
        self.assertEqual(status, 200)
        self.assertFalse(body["implemented"])
        self.assertIn("No LLM", body["description"])


if __name__ == "__main__":
    unittest.main()
