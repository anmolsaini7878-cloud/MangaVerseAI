"""No address of the app may answer with a server error, whatever is sent to it, and none may be
added that no test knows (30 Dec: 55 of 203 addresses had never been called by a backend test).

Everything runs in the throwaway data folder of _testenv; the only outside service, Gemini,
is a stand-in for Google on this computer (gemini_wire.py)."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import re
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend import gemini_limits
from backend.main import app
from backend.settings import settings_service
from gemini_wire import Google, Reply
from test_magic_paste import png

ORIGIN = {"Origin": "http://localhost:5173"}
# Would download something, or measure for minutes: covered by their own tests with stand-ins.
NEVER = {"/api/updates/{what}", "/api/parts/install", "/api/tts/mithi/install", "/api/tts/mithi/benchmark", "/api/tts/mithi/warmup", "/api/tts/mithi/preview", "/api/tts/mithi/synthesize"}
WRONG = (None, {}, [], "text", 7, {"page": "x", "pages": ["x", None], "items": [{"page_start": "x", "page_end": {}}], "index": "x", "text": 5, "name": 9,
         "lang": 3, "target_lang": 3, "region": "x", "kind": 4, "seconds": "x", "value": {}, "key": 1, "model": 5, "manga_id": 6, "start_page": "x",
         "style": 5, "map": 3, "characters": "x", "events": [1, None, "x"], "order": "x", "client_ts": "x", "blocks": 3, "message": 1},
         {"page": -1, "page_number": 10 ** 12, "pages": [10 ** 12], "items": [{"kind": "page", "page_start": 10 ** 12, "page_end": -5}], "text": "\x00" * 5,
          "name": "", "region": {"x": 9, "y": -9, "w": "a", "h": None}, "seconds": -1, "characters": [{"name": None}, 3], "events": {}, "message": "", "target_lang": "xx"})


def addresses():
    seen, todo = [], list(app.routes)
    for r in todo:
        path = getattr(r, "path", "")
        if path.startswith("/api/"):
            seen += [(m, path) for m in sorted(getattr(r, "methods", ()) or ()) if m not in ("HEAD", "OPTIONS")]
    return seen


class Addresses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = settings_service.get()
        cls.before = {k: getattr(s, k) for k in ("gemini_api_key", "gemini_enabled", "consent_mode", "gemini_model")}
        s.gemini_api_key, s.gemini_enabled, s.consent_mode, s.gemini_model = "stand-in-key", True, "session", "gemini-3.1-flash-lite"
        cls.c = TestClient(app, raise_server_exceptions=False, headers=ORIGIN)
        r = cls.c.post("/api/library/import?allow_duplicate=true", files=[("files", (f"p{i}.png", png(t), "image/png")) for i, t in enumerate(("WAIT HERE", "OPEN THE GATE"), 1)]).json()
        cls.manga = r["manga"]["manga_id"] if "manga" in r else r["manga_id"]
        cls.book = cls.c.post("/api/books/import-text", json={"text": "Hello there.\n\nGood bye.", "title": "B"}).json()["book_id"]
        cls.sid = cls.c.post("/api/magic/sessions", json={}).json()["id"]
        cls.google = Google().__enter__()
        cls.google.reply = lambda ask: Reply("{}")

    @classmethod
    def tearDownClass(cls):
        cls.google.__exit__()
        for k, v in cls.before.items():
            setattr(settings_service.get(), k, v)

    def test_wrong_input_is_never_a_server_error(self):
        names = {"manga_id": self.manga, "book_id": self.book, "sid": self.sid, "kind": "book", "collection": "notes", "page_number": "1", "index": "0"}
        bad = []
        with mock.patch.object(gemini_limits, "pause", lambda s: None):
            for good in (True, False):
                for method, path in sorted(addresses(), key=lambda x: x[0] == "DELETE"):  # deleting last
                    if path in NEVER or (good and method == "DELETE" and path.count("{") == 1):
                        continue
                    url = re.sub(r"\{(\w+)(?::\w+)?\}", lambda m: names.get(m[1], "nope") if good else "0" * 32, path)
                    for body in WRONG if method in ("POST", "PUT", "PATCH") else (None,):
                        _testenv._fresh_gemini()
                        r = self.c.request(method, url, **({"json": body} if body is not None else {}))
                        if r.status_code >= 500 and r.status_code != 503:
                            bad.append(f"{method} {path} {json.dumps(body)[:70]} -> {r.status_code} {r.text[:120]}")
        self.assertEqual(bad, [])




class Journeys(unittest.TestCase):
    """What a reader does with the pages' own buttons, through the real addresses."""
    setUpClass = classmethod(Addresses.setUpClass.__func__)
    tearDownClass = classmethod(Addresses.tearDownClass.__func__)

    def ok(self, method, path, code=200, **body):
        r = self.c.request(method, path, **({"json": body} if body or method in ("POST", "PUT", "PATCH") else {}))
        self.assertEqual(r.status_code, code, f"{method} {path}: {r.text[:300]}")
        return r.json() if r.text else None

    def test_notes_highlights_and_queues(self):
        u = f"/api/userdata/{self.manga}"
        note = self.ok("POST", f"{u}/notes", 201, page=1, text="First thought")
        self.ok("PATCH", f"{u}/notes/{note['id']}", text="Better thought")
        mark = self.ok("POST", f"{u}/highlights", 201, page=2, text="OPEN THE GATE", color="yellow")
        doc = self.ok("GET", u)
        self.assertEqual([n["text"] for n in doc["notes"]], ["Better thought"])
        self.assertEqual([h["text"] for h in doc["highlights"]], ["OPEN THE GATE"])
        for kind, item in (("notes", note), ("highlights", mark)):
            self.ok("DELETE", f"{u}/{kind}/{item['id']}")
        doc = self.ok("GET", u)
        self.assertEqual((doc["notes"], doc["highlights"]), ([], []))
        self.ok("PUT", f"{u}/queue", items=[{"kind": "page", "type": "page", "page_start": 1, "page_end": 2}], index=0)
        items = self.ok("GET", f"{u}/queue")["queue"]["items"]
        self.assertEqual(len(items), 1)
        kept = self.ok("POST", f"{u}/queue/save", 201, name="Evening")
        self.ok("PUT", f"{u}/queue", items=[], index=0)
        self.assertEqual(len(self.ok("POST", f"{u}/queue/load/{kept['id']}")["items"]), 1)
        self.assertEqual(self.ok("PUT", f"{u}/story-prefs", style="natural", pacing="normal")["style"], "natural")
        self.ok("PUT", f"{u}/character-voices", enabled=True, map={"Mira": "raghav"})  # no page offers it, but a backup may bring it
        self.assertEqual(self.ok("GET", u)["character_voices"]["map"], {"Mira": "raghav"})
        self.ok("PUT", f"{u}/character-voices", enabled=False, map={})

    def test_corrected_page_keeps_its_first_reading(self):
        p = f"/api/library/{self.manga}/pages/1"
        self.ok("POST", f"{p}/ocr")
        first = self.ok("GET", f"{p}/ocr")["text"]
        self.ok("GET", f"{p}/ocr/original", 404)
        self.ok("POST", f"{p}/ocr/correct", corrected_text="WAIT RIGHT HERE")
        self.assertEqual((self.ok("GET", f"{p}/ocr")["text"], self.ok("GET", f"{p}/ocr/original")["text"]), ("WAIT RIGHT HERE", first))
        self.assertFalse(self.ok("POST", f"/api/library/{self.manga}/ocr/rerun/cancel")["cancelled"])

    @_testenv.needs_tesseract()
    def test_page_translation_is_found_again(self):
        self.ok("POST", f"/api/library/{self.manga}/pages/2/ocr")
        text = self.ok("GET", f"/api/library/{self.manga}/pages/2/ocr")["text"]
        self.ok("GET", f"/api/library/{self.manga}/pages/2/translation?target_lang=hi", 404)
        self.google.reply = lambda ask: Reply("दरवाज़ा खोलो")
        self.ok("POST", "/api/translate", text=text, source_lang="auto", target_lang="hi", manga_id=self.manga, page_number=2)
        self.google.reply = lambda ask: Reply(http=503)
        self.assertEqual(self.ok("GET", f"/api/library/{self.manga}/pages/2/translation?target_lang=hi")["translated_text"], "दरवाज़ा खोलो")
        self.assertTrue(self.ok("GET", "/api/translate/status")["available"])

    def test_story_memory(self):
        m = f"/api/story/intel/{self.manga}"
        self.assertEqual(self.ok("GET", f"{m}/boundary")["total_pages"], 2)
        for p in (1, 2):
            self.ok("POST", f"/api/library/{self.manga}/pages/{p}/ocr")
        self.ok("PUT", f"/api/userdata/{self.manga}/position", page=2, client_ts=9e12)
        self.google.reply = lambda ask: Reply(json.dumps({"characters": [{"name": "Mira", "description": "a guard", "pages": [1]}],
                                                          "events": [{"text": "The gate opens.", "pages": [2]}]}))
        got = self.ok("POST", f"{m}/memory/update", lang="en")
        self.assertTrue(got["ok"], got)
        self.assertEqual([c["name"] for c in got["memory"]["characters"]], ["Mira"])
        self.google.reply = lambda ask: Reply(http=503)
        self.ok("PUT", f"{m}/memory", characters=[{"name": "Captain Mira", "description": "a guard", "pages": [1]}])
        self.assertEqual(self.ok("GET", f"{m}/memory")["memory"]["characters"][0]["name"], "Captain Mira")
        self.assertEqual(self.ok("DELETE", f"{m}/memory")["memory"]["characters"], [])
        self.assertEqual(self.ok("POST", f"{m}/memory/restore")["memory"]["characters"][0]["name"], "Captain Mira")

    @_testenv.needs_tesseract()
    def test_an_area_of_a_page_is_told(self):
        said = {"narration": 'A voice says, "WAIT HERE"', "summary": "s", "dialogue": [{"speaker": None, "text": "WAIT HERE", "translation": "WAIT HERE", "type": "spoken"}],
                "script": [], "characters": [], "cast": [], "uncertain": []}
        area = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
        self.google.reply = lambda ask: Reply(json.dumps(said))
        n = len(self.google.asked)
        r = self.ok("POST", f"/api/story/intel/{self.manga}/narrate-region", page=1, region=area, lang="en")
        self.assertEqual((r["ok"], r["source"], len(self.google.asked) - n), (True, "ai", 1), r)
        self.google.reply = lambda ask: Reply(blocked="SAFETY")
        r = self.ok("POST", f"/api/story/intel/{self.manga}/narrate-region", page=1, region=area, lang="en")
        self.assertEqual((r["ok"], r["source"]), (True, "ocr"), "the area's own text is read instead, and it says so")
        self.assertIn("unavailable", r["note"])

    def test_checking_a_model_with_and_without_a_picture(self):
        model = "gemini-3.1-flash-lite"
        self.google.reply = lambda ask: Reply("OK")
        r = self.ok("POST", "/api/ai/gemini/verify-model", model=model)
        self.assertTrue(r["text_verified"], r)
        self.google.reply = lambda ask: Reply(http=404, message="models/x is not found")
        self.assertFalse(self.ok("POST", "/api/ai/gemini/verify-model", model=model)["text_verified"])
        panel = {"panels": [{"panel_number": 1, "description": "A sign.", "dialogue": [{"text": "WAIT HERE", "speaker_id": None}]}], "scene_description": "A sign."}
        _testenv._fresh_gemini()
        self.google.reply = lambda ask: Reply(json.dumps(panel))
        self.assertTrue(self.ok("POST", "/api/ai/gemini/test-vision", manga_id=self.manga, page_number=1)["vision_verified"])
        self.google.reply = lambda ask: Reply(http=503)
        r = self.ok("POST", "/api/ai/gemini/test-vision", manga_id=self.manga, page_number=1)
        self.assertFalse(r["ok"], r)

    def test_addresses_no_page_calls_still_do_their_work(self):
        """integration_matrix.py lists them with the reason; a right question gets a right answer."""
        c = self.c
        clean = f"/api/library/{self.manga}/pages/1/clean"
        c.post(f"/api/library/{self.manga}/pages/1/ocr/correct", json={"corrected_text": "WAIT HERE\nREAD AT SITE.COM"})
        r = c.post(f"{clean}/override", json={"line": "WAIT HERE", "action": "drop"})
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertNotIn("WAIT HERE", r.json()["clean_text"])
        self.assertIn("WAIT HERE", c.delete(f"{clean}/override").json()["clean_text"])
        self.assertEqual(c.get("/api/settings/theme").status_code, 200)
        self.assertNotIn("stand-in-key", c.get("/api/settings/gemini_api_key").text)
        first = c.get("/api/tts/providers").json()["providers"][0]["id"]
        self.assertEqual(c.get(f"/api/tts/providers/{first}").json()["id"], first)
        with mock.patch("backend.mithi_service.benchmark_devices", return_value={"device": "cpu", "available": True}) as run:
            self.assertEqual(c.post("/api/tts/mithi/benchmark", json={"device": "cpu", "sentences": 99}).status_code, 200)
            self.assertEqual(run.call_args.kwargs["sentences"], 10)
        seg = c.post(f"/api/story/ai/generate-segment?manga_id={self.manga}", json={"page_number": 1, "lang": "en"})
        self.assertEqual(seg.status_code, 200, seg.text[:200])
        pdf = next(f for f in sorted((Path(__file__).resolve().parents[1] / "samples").glob("*.pdf")) if "hindi" not in f.name)
        doc = c.post("/api/pdfs/upload", files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")}).json()["doc_id"]
        for tail in ("", "/pages", "/pages/1/text"):
            self.assertEqual(c.get(f"/api/pdfs/{doc}{tail}").status_code, 200, tail)
        self.assertEqual(c.post(f"/api/pdfs/{doc}/pages/1/ocr").status_code, 200)
        self.assertEqual(c.get(f"/api/pdfs/{doc}/file").content, pdf.read_bytes())
        self.assertEqual(c.post("/api/backup/full/undo").status_code, 400, "there is no restore to take back")

    def test_the_pages_that_only_look(self):
        for path in ("/api/ai/error-help", "/api/ai/providers", "/api/translate/providers", "/api/ocr/models", "/api/ocr/max-pages", "/api/settings/storage",
                     "/api/system/capacity", "/api/tts/mithi/status", "/api/tts/mithi/install/status", "/api/usage/attempts", "/api/lan/whoami",
                     f"/api/library/{self.manga}/chapters", f"/api/story/session/{self.manga}/segments", f"/api/magic/sessions/{self.sid}/narration/text/arrived?lang=hi",
                     f"/api/magic/sessions/{self.sid}/pronunciations/auto", f"/api/books/{self.book}/chapters/0/translate/arrived?target=hi"):
            self.assertIsNotNone(self.ok("GET", path), path)
        for ch in self.ok("GET", f"/api/library/{self.manga}/chapters"):
            self.assertTrue(self.ok("GET", f"/api/library/{self.manga}/chapters/{ch.get('chapter_id') or ch.get('id')}/pages"))
        self.assertIn(self.ok("POST", f"/api/story/session/{self.manga}/page-text/1")["state"], ("text", "no_text"))
        marks = f"/api/marks/book/{self.book}"
        mark = self.ok("POST", marks, 201, type="note", text="A thought", quote="Hello there.", anchor="0:0", section=0)
        self.assertEqual(self.ok("PATCH", f"{marks}/{mark['id']}", text="A better thought")["text"], "A better thought")
        self.ok("DELETE", f"{marks}/{mark['id']}")
        self.assertNotIn(mark["id"], json.dumps(self.ok("GET", marks)))


if __name__ == "__main__":
    unittest.main()
