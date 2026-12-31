"""Every feature that asks Gemini, against everything Google can answer (30 Dec).

The app's own google-genai client talks to a stand-in for Google on this computer
(gemini_wire.py), so the whole way is walked: request, protocol, Google's word on how
the answer ended, checks, what is shown and what is saved. A new feature that asks
Gemini belongs into FEATURES; it then meets every trouble by itself."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend import gemini_limits, magic_paste as mp
from backend.main import app
from backend.settings import settings_service
from gemini_wire import Google, Reply, troubles
from test_magic_paste import png

ORIGIN = {"Origin": "http://localhost:5173"}
LINES = ("WAIT HERE", "OPEN THE GATE", "RUN NOW")
HINDI = ["अन्ना घर जाती है।", "ज़ोर की बारिश हो रही है।", "वह डरी हुई नहीं है।"]


def entry(n, line):
    said = f'A voice says, "{line}"'
    return {"picture": n, "narration": said, "summary": f"Summary {n}.",
            "dialogue": [{"speaker": None, "text": line, "translation": line, "type": "spoken"}],
            "script": [{"speaker": None, "text": said, "kind": "narration"}], "characters": [], "cast": [], "uncertain": []}


GOOD = {
    "translate": "\n".join(HINDI),
    "assistant": "The girl opens the old wooden door slowly.",
    "meaning": json.dumps({"translation": "", "meaning": "An old door made of wood.", "uncertain": False, "doubt": ""}),
    "story": json.dumps({k: v for k, v in entry(1, LINES[0]).items() if k != "picture"}),
    "magic": json.dumps({"pictures": [entry(i, x) for i, x in enumerate(LINES, 1)]}),
    "book": json.dumps({"paragraphs": HINDI}, ensure_ascii=False),
    "summary": json.dumps({"title": "T", "summary": "A voice calls.", "bullets": []}),
    "recap": json.dumps({"recap": "A voice calls."}),
}
# Nothing Google can do may cost more than this many requests for one click.
MOST = {"429_minute": 2, "500": 2, "502": 2, "503": 2, "empty": 2, "cut_short": 3, "stopped_for_copyright": 2, "prompt_refused": 2}


class Wire(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        s = settings_service.get()
        cls.before = {k: getattr(s, k) for k in ("gemini_api_key", "gemini_enabled", "consent_mode", "gemini_model")}
        s.gemini_api_key, s.gemini_enabled, s.consent_mode, s.gemini_model = "stand-in-key", True, "session", "gemini-3.1-flash-lite"
        cls.c = TestClient(app)
        r = cls.c.post("/api/library/import?allow_duplicate=true", files=[("files", (f"p{i}.png", png(t), "image/png")) for i, t in enumerate(LINES, 1)])
        cls.manga = r.json()["manga"]["manga_id"] if "manga" in r.json() else r.json()["manga_id"]
        for p in (1, 2, 3):
            cls.c.post(f"/api/library/{cls.manga}/pages/{p}/ocr")
        cls.c.post(f"/api/progress/{cls.manga}", json={"manga_id": cls.manga, "page_number": 3, "total_pages": 3})  # a summary only tells read pages
        cls.n = 0

    @classmethod
    def tearDownClass(cls):
        for k, v in cls.before.items():
            setattr(settings_service.get(), k, v)

    # ---- one call of each feature: (what is shown, why not)
    def translate(self, n):
        self.text = f"Anna walks home {n}.\nIt is raining hard.\nShe is not afraid."
        r = self.c.post("/api/translate", json={"text": self.text, "source_lang": "en", "target_lang": "hi"}).json()
        return r["translated_text"], r["error"]

    def assistant(self, n):
        r = self.c.post("/api/ai/chat", json={"manga_id": self.manga, "page_number": 1, "message": f"What happens? {n}", "language": "en"}).json()
        return r["answer"], r["error"]

    def meaning(self, n):
        r = self.c.post("/api/understand", json={"text": f"old wooden door {n}", "context": "The girl opened it.", "target_lang": "en"}).json()
        return r.get("meaning"), r.get("error")

    def story(self, n):
        r = self.c.post(f"/api/story/ai/narrate/{self.manga}", json={"start_page": 1, "end_page": 1, "force": True, "priority": "user"}).json()
        return [s["narration"] for s in r.get("segments") or []], r.get("error")

    def magic(self, n):
        sid = self.c.post("/api/magic/sessions", json={}, headers=ORIGIN).json()["id"]
        self.c.post(f"/api/magic/sessions/{sid}/capture", data={"manifest": json.dumps({"file_count": 3})}, headers=ORIGIN,
                    files=[("files", (f"p{i}.png", png(f"{t} {n}"), "image/png")) for i, t in enumerate(LINES, 1)])
        first = [b["id"] for b in mp.reading_order(mp.load(sid)) if b["kind"] == "image"][0]
        r = self.c.post(f"/api/magic/sessions/{sid}/blocks/{first}/narration", headers=ORIGIN,
                        json={"lang": "en", "ai": True, "group": 3, "priority": "user"}).json()
        return r if r.get("ok") else None, r.get("error")

    def book(self, n):
        self.book_id = self.c.post("/api/books/import-text", json={"text": f"Anna walks home {n}.\n\nIt is raining hard.\n\nShe is not afraid.",
                                                                  "title": f"Book {n}"}).json()["book_id"]
        r = self.c.post(f"/api/books/{self.book_id}/chapters/0/translate", json={"target_lang": "hi", "target": "hi"}).json()
        return r.get("paragraphs"), r.get("error")

    def summary(self, n):
        r = self.c.post(f"/api/story/intel/{self.manga}/summary", json={"kind": "story_so_far", "lang": "en", "page_start": 1, "page_end": 3}).json()
        return r.get("summary"), r.get("error")

    def recap(self, n):
        r = self.c.post(f"/api/story/intel/{self.manga}/recap", json={"lang": "en"}).json()
        # Without an answer the reader gets the pages' own text, and is told that it is that.
        return (r.get("recap"), None) if r.get("source") == "ai" else (None, r.get("error") or r.get("note"))

    def meets(self, feature):
        """The good answer is used; no trouble is shown as an answer, every one is explained, none costs many requests."""
        good, use = GOOD[feature], getattr(self, feature)
        with Google() as g, mock.patch.object(gemini_limits, "pause", lambda s: None):
            for name, reply in {"good": Reply(good), "thinking": Reply(good, thought="Let me think."), **troubles(good)}.items():
                with self.subTest(feature=feature, trouble=name):
                    _testenv._fresh_gemini()
                    type(self).n += 1
                    sent = len(g.asked)
                    g.reply = lambda ask, r=reply: r
                    shown, why = use(self.n)
                    asked = len(g.asked) - sent
                    if name in ("good", "thinking"):
                        self.assertTrue(shown, why)
                        self.assertNotIn("Let me think", json.dumps(shown))
                        self.assertEqual(asked, 1)
                        continue
                    self.assertLessEqual(asked, MOST.get(name, 1))
                    if feature == "magic" and name in ("cut_short", "stopped_by_filter"):
                        continue  # the first picture's part had arrived whole and is used
                    self.assertFalse(shown, "a failed answer was shown as an answer")
                    self.assertTrue(why, "no reason given")
                    self.assertNotRegex(why, r"Expecting value|Traceback|line 1 column|\bNone\b")
                    if name in ("stopped_for_copyright", "prompt_refused", "stopped_by_filter"):
                        self.assertRegex(why, "content rules|content_blocked")
                    if name == "sign_in_page":
                        self.assertRegex(why, "(?i)could not reach|network_unavailable|internet")

    def test_every_status_has_its_own_plain_reason(self):
        """408 (31 Dec) was "an error MangaVerse does not recognise"."""
        want = {"400": "invalid_request", "bad_key": "invalid_key", "401": "invalid_key", "403": "invalid_key", "404": "model_unavailable", "408": "timeout",
                "429_minute": "rate_limited", "429_day": "quota_exhausted", "500": "service_unavailable", "502": "service_unavailable",
                "503": "service_unavailable", "504": "timeout"}
        with Google() as g, mock.patch.object(gemini_limits, "pause", lambda s: None):
            for name, code in want.items():
                _testenv._fresh_gemini(); g.reply = lambda ask, r=troubles("x")[name]: r
                r = self.c.post(f"/api/story/ai/narrate/{self.manga}", json={"start_page": 1, "end_page": 1, "force": True, "priority": "user"}).json()
                with self.subTest(status=name):
                    self.assertIn(code, json.dumps(r)); self.assertFalse(r.get("segments") and not r.get("error"))

    def test_an_answer_of_another_shape_is_a_failure(self):
        """Words instead of JSON, an empty or an unexpected object, a list, a half object."""
        with Google() as g, mock.patch.object(gemini_limits, "pause", lambda s: None):
            for feature in ("story", "magic", "book", "summary", "recap"):
                for text in ("I am sorry, I cannot do that.", "{}", "[]", "null", "17", '{"unexpected": 1}', GOOD[feature][: len(GOOD[feature]) // 3]):
                    with self.subTest(feature=feature, text=text[:30]):
                        _testenv._fresh_gemini(); type(self).n += 1; sent = len(g.asked)
                        g.reply = lambda ask, r=Reply(text): r
                        shown, why = getattr(self, feature)(self.n)
                        self.assertFalse(shown); self.assertTrue(why)
                        self.assertNotRegex(why, r"Expecting value|Traceback|line 1 column|\bNone\b|has no attribute")
                        self.assertLessEqual(len(g.asked) - sent, 2)

    @_testenv.needs_tesseract()
    def test_an_empty_answer_never_empties_the_story_memory(self):
        """31 Dec: "{}" was taken for the new memory; what the app knew of the story was gone, without a word."""
        from backend import story_intel as si
        known = {**si.get_memory(self.manga), "covered_through_page": 1, "characters": [{"name": "Anna", "pages": [1]}]}
        full = {k: [] for k, v in si._EMPTY_MEMORY.items() if isinstance(v, list)}  # noqa: SLF001
        with Google() as g, mock.patch.object(gemini_limits, "pause", lambda s: None):
            for text in ("{}", "[]", '{"unexpected": 1}', json.dumps(full)):
                with self.subTest(text=text[:30]):
                    _testenv._fresh_gemini(); si._save_memory(self.manga, dict(known))  # noqa: SLF001
                    g.reply = lambda ask, r=Reply(text): r
                    r = self.c.post(f"/api/story/intel/{self.manga}/memory/update", json={"lang": "en"}).json()
                    kept = si.get_memory(self.manga)
                    self.assertEqual([c["name"] for c in kept["characters"]], ["Anna"]); self.assertEqual(kept["covered_through_page"], 1)
                    self.assertFalse(r.get("ok"), r); self.assertTrue(r.get("error"))

    def test_translation_studio(self):
        self.meets("translate")

    def test_assistant_and_panel(self):
        self.meets("assistant")

    def test_meaning_of_selected_words(self):
        self.meets("meaning")

    def test_story_and_reader_page(self):
        self.meets("story")

    @_testenv.needs_tesseract()
    def test_magic_pictures(self):
        self.meets("magic")

    def test_book_section(self):
        self.meets("book")

    def test_summary(self):
        self.meets("summary")

    def test_cut_translation_is_not_kept(self):
        """It was saved as the whole translation and came back from the cache for ever."""
        with Google() as g:
            for reply in (Reply(HINDI[0], finish="MAX_TOKENS"), Reply(HINDI[0], finish="SAFETY")):
                type(self).n += 1
                g.reply = lambda ask, r=reply: r
                self.assertEqual(self.translate(self.n)[0], "")
                g.reply = lambda ask: Reply(GOOD["translate"])
                again = self.c.post("/api/translate", json={"text": self.text, "source_lang": "en", "target_lang": "hi"}).json()
                self.assertEqual((again["translated_text"], again["cached"]), (GOOD["translate"], False))
            kept = [h["translated_text"] for h in self.c.get("/api/translate/history").json()]
            self.assertNotIn(HINDI[0], kept)

    def test_book_paragraphs_before_the_stop_are_kept(self):
        whole = GOOD["book"]
        with Google() as g:
            type(self).n += 1
            g.reply = lambda ask: Reply(whole[:whole.index(HINDI[2])], finish="SAFETY")
            self.assertFalse(self.book(self.n)[0])
            g.reply = lambda ask: Reply(json.dumps({"paragraphs": HINDI[2:]}, ensure_ascii=False))
            r = self.c.post(f"/api/books/{self.book_id}/chapters/0/translate", json={"target_lang": "hi", "target": "hi"}).json()
            self.assertEqual(r.get("paragraphs"), HINDI, r)

    def test_key_test_accepts_an_answer_google_stopped(self):
        with Google() as g:
            g.reply = lambda ask: Reply("", finish="RECITATION")
            self.assertTrue(self.c.post("/api/ai/gemini/test").json()["ok"])


if __name__ == "__main__":
    unittest.main()
