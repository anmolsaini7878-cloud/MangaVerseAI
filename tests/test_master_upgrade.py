"""Master upgrade (13 Dec 2026): AI status in every reader, Gemini overload vs
quota, one Gemini request per picture even when playback and background
preparation ask together, and the source language named in translation
prompts (Japanese / Chinese / Korean). Simulated Gemini only (no network)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from backend import book_translation as bt
from backend import gemini_quota as q
from backend import magic_paste as mp
from backend import main as mm
from backend import story_service as ss

APP = "http://localhost:5173"
OVERLOAD = "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'The model is overloaded. Please try again later.', 'status': 'UNAVAILABLE'}}"
RPD = ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'status': 'RESOURCE_EXHAUSTED', 'details': [{'@type': "
       "'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{'quotaId': "
       "'GenerateRequestsPerDayPerProjectPerModel-FreeTier', 'quotaDimensions': {'model': 'gemini-3.6-flash'}}]}]}}")


class _Healthy:
    """Every test starts with no Gemini outage remembered from another one."""

    def run(self, result=None):
        from backend import gemini_health

        gemini_health.reset()
        return super().run(result)


class OverloadIsNotQuota(_Healthy, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(q, "STATE_PATH", Path(self.tmp.name) / "state.json")
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_overload_recorded_separately_and_cleared_by_a_real_success(self):
        self.assertTrue(q.is_overload_error(OVERLOAD))
        self.assertFalse(q.is_overload_error(RPD), "a quota error is not an overload")
        self.assertTrue(q.note_overloaded(OVERLOAD, fallback_model="gemini-3.6-flash"))
        st = q.status()
        self.assertEqual((st["state"], st["model"]), ("overloaded", "gemini-3.6-flash"))
        self.assertIsNone(bt.quota_blocked(), "an overload never blocks requests like a used-up daily quota")
        q.note_success()
        self.assertEqual(q.status(), {"state": "ok"})

    def test_overload_never_hides_an_active_daily_quota_stop(self):
        q.note_failure(RPD)
        self.assertEqual(q.status()["quota_type"], "RPD")
        self.assertFalse(q.note_overloaded(OVERLOAD))
        self.assertEqual(q.status()["state"], "exhausted")

    def test_failed_call_path_records_overload(self):
        with mock.patch.object(ss.time, "sleep"):
            def boom():
                raise RuntimeError(OVERLOAD)
            r = ss._gemini_call_with_retry(boom)
        self.assertFalse(r["ok"])
        self.assertEqual(q.status()["state"], "overloaded")

    def test_status_endpoint_gives_today_counts_and_never_a_remaining_number(self):
        q.note_overloaded(OVERLOAD, fallback_model="m")
        with mock.patch.object(mm.settings_service._settings, "gemini_api_key", "test-not-a-key"), \
                mock.patch.object(mm.settings_service._settings, "gemini_model", "m"):
            r = TestClient(mm.app).get("/api/ai/gemini/quota-status").json()
        self.assertEqual(r["state"], "overloaded")
        self.assertIs(r["remaining_known"], False)
        self.assertTrue(r["today"] is None or set(r["today"]) == {
            "requests", "failed", "rate_limited", "cache_hits", "retries",
            "timeouts", "abandoned", "cancelled", "held_busy", "running"})  # counted here, never "remaining"


class SourceLanguageInPrompt(_Healthy, unittest.TestCase):
    def _prompt(self, source):
        seen = {}

        def fake_call(prompt, key, model):
            seen["p"] = prompt
            items = json.loads(prompt.split("Paragraphs (JSON):\n", 1)[1])
            return {"ok": True, "text": json.dumps({"paragraphs": [f"Translated {i['i']}" for i in items]}), "usage": {}}
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bt, "_availability", return_value=None), \
                mock.patch.object(bt, "quota_blocked", return_value=None), mock.patch.object(bt, "_call", side_effect=fake_call):
            r = bt.translate_paragraphs(["源文本一。", "源文本二。"], source, "en", store_path=Path(d) / "en.json", lock_key=f"t-{source}")
        self.assertTrue(r["ok"], r)
        return seen["p"]

    def test_japanese_chinese_korean_named(self):
        for src, name in (("ja", "Japanese"), ("zh", "Chinese"), ("zh-TW", "Chinese"), ("ko", "Korean")):
            self.assertIn(f"from {name} into English", self._prompt(src), src)
        self.assertIn("from the book's original language into English", self._prompt(""))

    def test_page_narrator_rules_cover_chinese_and_korean_layouts_and_names(self):
        rule = ss.DIALOGUE_TRANSLATION_INSTRUCTION
        for must in ("Chinese", "Korean", "Kim Ji-hoon", "Lin Yun", "Sound effects", "never drop a line"):
            self.assertIn(must, rule)
        for must in ("Korean manhwa", "top to bottom", "Chinese manhua", "decided\n  from the layout"):
            self.assertIn(must, ss._NARRATION_PROMPT)


def _png(text: str) -> bytes:
    im = Image.new("RGB", (700, 500), "white")
    ImageDraw.Draw(im).text((40, 200), text, fill="black")
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


class OnePicturePerRequest(_Healthy, unittest.TestCase):
    """Background preparation and playback asking for the same picture at the
    same time produce ONE Gemini request; the second is answered from it."""

    def setUp(self):
        self.c = TestClient(mm.app)
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        ses = self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": 1})},
                          files=[("files", ("p.png", _png("HELLO"), "image/png"))], headers={"Origin": APP}).json()["session"]
        self.bid = next(b["id"] for b in ses["blocks"] if b["kind"] == "image")

    def tearDown(self):
        shutil.rmtree(mp.MAGIC_DIR / self.sid, ignore_errors=True)

    @_testenv.needs_tesseract()
    def test_concurrent_requests_share_one_call(self):
        calls = []

        def slow_narrate(*a, **k):
            calls.append(time.time())
            time.sleep(0.6)
            return {"narration": "A greeting.", "summary": "greeting", "script": [], "_model": "fake"}
        out = []
        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=slow_narrate):
            ts = [threading.Thread(target=lambda: out.append(mp.narrate_image(self.sid, self.bid, "en", True))) for _ in range(3)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        self.assertEqual(len(calls), 1, "one Gemini request for three simultaneous asks")
        self.assertEqual(sorted(bool(r.get("cached")) for r in out), [False, True, True])
        self.assertTrue(all(r["spoken"] == "A greeting." for r in out))

    @_testenv.needs_tesseract()
    def test_a_failure_is_not_cached_and_the_next_ask_tries_again(self):
        n = []

        def flaky(*a, **k):
            n.append(1)
            return {"error": "service_unavailable", "detail": "overloaded"} if len(n) == 1 else \
                {"narration": "Now it works.", "summary": "", "script": [], "_model": "fake"}
        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=flaky):
            r1 = mp.narrate_image(self.sid, self.bid, "en", True)
            r2 = mp.narrate_image(self.sid, self.bid, "en", True)
            r3 = mp.narrate_image(self.sid, self.bid, "en", True)
        self.assertFalse(r1["ok"])
        self.assertEqual((r2["spoken"], r2["cached"]), ("Now it works.", False))
        self.assertTrue(r3["cached"])
        self.assertEqual(len(n), 2)


class CjkTextToHindiAndEnglish(_Healthy, unittest.TestCase):
    """Japanese, Chinese (Simplified / Traditional) and Korean chapters pasted as
    text: detected, translated with the source language named, every line
    spoken as its translation, and never spoken untranslated."""

    CHAPTERS = {
        "ja": ["彼は静かに門の前で待っていた。誰も来なかった。", "「もう行こう」と彼女は言った。風が強くなってきた。"],
        "zh": ["他静静地在门前等待，可是没有人来。夜色越来越深了。", "“我们走吧，”她说。风越来越大了。"],
        "zh-tw": ["他靜靜地在門前等待，可是沒有人來。夜色越來越深了。", "「我們走吧，」她說。風越來越大了。"],
        "ko": ["그는 문 앞에서 조용히 기다렸다. 아무도 오지 않았다.", "“이제 가자,” 그녀가 말했다. 바람이 점점 거세졌다."],
    }

    def setUp(self):
        self.c = TestClient(mm.app)
        self.sids = []

    def tearDown(self):
        for sid in self.sids:
            shutil.rmtree(mp.MAGIC_DIR / sid, ignore_errors=True)

    def _chapter(self, paras):
        sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.sids.append(sid)
        html = "".join(f"<p>{x}</p>" for x in paras)
        r = self.c.post(f"/api/magic/sessions/{sid}/capture", data={"manifest": json.dumps({"html": html, "file_count": 0})},
                        headers={"Origin": APP})
        self.assertIn(r.status_code, (200, 201), r.text)
        return sid, r.json()["session"]

    def test_each_language_translated_and_spoken_in_hindi_and_english(self):
        for code, paras in self.CHAPTERS.items():
            sid, ses = self._chapter(paras)
            self.assertEqual(ses["language"], code[:2], code)
            for target, mark in (("hi", "हिंदी: "), ("en", "English: ")):
                prompts = []

                def fake_call(prompt, key, model, mark=mark):
                    prompts.append(prompt)
                    items = json.loads(prompt.split("Paragraphs (JSON):\n", 1)[1])
                    return {"ok": True, "usage": {}, "text": json.dumps({"paragraphs": [mark + f"line {x['i']}" for x in items]})}
                with mock.patch.object(bt, "_availability", return_value=None), mock.patch.object(bt, "quota_blocked", return_value=None), \
                        mock.patch.object(bt, "_call", side_effect=fake_call), mock.patch.object(bt, "in_target_language", return_value=True):
                    no_ai = mp.prepare_text(sid, target, ai=False)
                    t = mp.prepare_text(sid, target, ai=True)
                    again = mp.prepare_text(sid, target, ai=True)
                name = {"ja": "Japanese", "zh": "Chinese", "ko": "Korean"}[code[:2]]
                self.assertTrue(all(u["spoken"] is None for u in no_ai["units"].values()), f"{code}->{target}: never spoken untranslated")
                self.assertTrue(t["ok"], t)
                self.assertEqual([u["spoken"] for u in t["units"].values()], [mark + "line 0", mark + "line 1"], f"{code}->{target}: in order")
                self.assertEqual(len(prompts), 1, f"{code}->{target}: one batched request, then saved")
                self.assertIn(f"from {name} into {'Hindi' if target == 'hi' else 'English'}", prompts[0])
                self.assertTrue(again["cached"], "the second preparation sends nothing")

    def test_leftover_chinese_or_korean_in_spoken_hindi_or_english_is_caught(self):
        for lang in ("hi", "en"):
            for line, tr in (("너는 누구야 정말로", "Who are you, really?"), ("快从这里逃走吧", "Run away from here!")):
                reply = {"narration": f"वह बोला: {line}", "dialogue": [{"speaker": None, "text": line, "translation": tr}], "script": []}
                left = ss.enforce_narration_language(reply, lang)
                self.assertEqual(left, [], f"{lang}: the copied line is replaced by its translation")
                self.assertIn(tr, reply["narration"])
                bad = {"narration": f"He said {line}", "dialogue": [], "script": []}
                self.assertTrue(ss.enforce_narration_language(bad, lang), f"{lang}: an untranslated line is reported, not spoken")
        # Short Korean names (with or without a space) are names, not copied lines.
        self.assertEqual(ss.foreign_runs("Then 김지훈 smiled at 이 수진.", "en"), [])
        self.assertEqual(ss.foreign_runs("Then 斉藤 さん smiled.", "en"), [], "Japanese name + honorific unchanged")


class ChineseScriptInMagic(_Healthy, unittest.TestCase):
    """Simplified vs Traditional Chinese in Magic Copy-Paste: from evidence only
    (own text, or the page's declared language tag); otherwise unknown, never
    silently assumed."""

    def setUp(self):
        self.c = TestClient(mm.app)
        self.sids = []

    def tearDown(self):
        for sid in self.sids:
            shutil.rmtree(mp.MAGIC_DIR / sid, ignore_errors=True)

    def _send(self, manifest, files=()):
        sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.sids.append(sid)
        r = self.c.post(f"/api/magic/sessions/{sid}/capture", data={"manifest": json.dumps(manifest)},
                        files=[("files", (n, d, "image/png")) for n, d in files], headers={"Origin": APP})
        self.assertIn(r.status_code, (200, 201), r.text)
        return r.json()["session"]

    def test_text_decides_the_script(self):
        trad = self._send({"html": "<p>他靜靜地在門前等待，可是沒有人來。我們說過這個時候會來。</p>", "file_count": 0})
        simp = self._send({"html": "<p>他静静地在门前等待，可是没有人来。我们说过这个时候会来。</p>", "file_count": 0})
        self.assertEqual(trad["chinese_script"]["variant"], "traditional")
        self.assertEqual(simp["chinese_script"]["variant"], "simplified")

    def test_pictures_only_page_tag_is_used_for_chinese_script(self):
        ses = self._send({"file_count": 1, "page_lang": "zh-Hant", "blocks": [{"kind": "image", "file": 0}]},
                         [("p.png", _png("x"))])
        self.assertEqual(ses["language"], "zh-Hant")
        self.assertEqual((ses["chinese_script"] or {}).get("variant"), "traditional")
        self.assertIn("language tag", ses["chinese_script"]["source"])

    def test_no_evidence_means_unknown_not_simplified(self):
        ses = self._send({"file_count": 1, "page_lang": "zh", "blocks": [{"kind": "image", "file": 0}]},
                         [("p.png", _png("x"))])
        self.assertEqual(ses["language"], "zh")
        self.assertIsNone(ses["chinese_script"], "a bare 'zh' tag says nothing about the script")

    def test_site_interface_language_never_overrides_the_comic(self):
        ses = self._send({"file_count": 1, "page_lang": "en", "blocks": [{"kind": "image", "file": 0}]},
                         [("p.png", _png("x"))])
        self.assertNotEqual(ses["language"], "en", "an English site interface is not the comic's language")
        ko = self._send({"html": "<p>그는 문 앞에서 조용히 기다렸다. 아무도 오지 않았다. 바람이 점점 거세졌다.</p>",
                         "page_lang": "en", "file_count": 0})
        self.assertEqual(ko["language"], "ko", "the chapter's own text wins")
        bad = self._send({"file_count": 1, "page_lang": "<script>", "blocks": [{"kind": "image", "file": 0}]},
                         [("p.png", _png("x"))])
        self.assertIsNone(mp.load(bad["id"]).get("page_lang"), "only a plain language tag is kept")


class NarratorReadyBeforeFirstPlay(_Healthy, unittest.TestCase):
    """Warm-up and model loading happen once at a time. (Automatic background
    warm-up when Mithi is selected or at start-up is written but NOT switched on:
    disabled on 13 Dec 2026 until it is verified in the hindi10 browser test.)"""

    def test_switched_off_in_unit_tests_and_never_when_not_installed(self):
        from backend import mithi_service as ms
        self.assertFalse(ms.warmup_in_background("hi"), "MANGAVERSE_NO_PREWARM=1 in tests")
        with mock.patch.dict(_os.environ, {"MANGAVERSE_NO_PREWARM": "0"}), mock.patch.object(ms, "is_installed", return_value=False):
            self.assertFalse(ms.warmup_in_background("hi"))

    def test_two_warmups_load_once(self):
        from backend import mithi_service as ms
        loads = []

        class Eng:
            def synthesize(self, *a, **k):
                loads.append(1)
                time.sleep(0.3)
        with mock.patch.object(ms, "is_installed", return_value=True), mock.patch.object(ms, "_WARMED", set()), \
                mock.patch.object(ms, "_load_engine", return_value=Eng()), mock.patch.object(ms._state, "engine", object()):
            res = []
            ts = [threading.Thread(target=lambda: res.append(ms.warmup("hi"))) for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        self.assertEqual(len(loads), 1, "the second warm-up waited for the first")
        self.assertEqual(sorted(r["already_warm"] for r in res), [False, True])


class ReaderCachesNeverStale(_Healthy, unittest.TestCase):
    """Manga page texts and the open book are reused only while their files are unchanged."""

    def _manga(self, pages=6):
        import uuid
        from backend import content_filter as cf
        from backend.library import _manga_dir
        from backend.ocr_service import ocr_service, OcrPageResult
        mid = uuid.uuid4().hex
        _manga_dir(mid).mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, _manga_dir(mid), True)

        def put(n, text):
            ocr_service._save_cache(OcrPageResult(page_number=n, text=text, source="ocr"), mid)
        for n in range(1, pages + 1):
            put(n, f"Scan site header line\nPage {n} speech: hello there friend number {n}")
        return cf, mid, put

    def test_manga_text_change_add_delete_are_seen(self):
        cf, mid, put = self._manga()
        first = cf.clean_manga_pages(mid, 6, [2])[2]
        self.assertIn("number 2", first.clean_text)
        self.assertNotIn("Scan site header", first.clean_text, "repeated header removed")
        with mock.patch("backend.ocr_service.OcrService._load_cache", side_effect=AssertionError("re-read")):
            self.assertEqual(cf.clean_manga_pages(mid, 6, [2])[2].clean_text, first.clean_text, "unchanged OCR: reused")
        put(2, "Scan site header line\nA corrected line the user typed")
        self.assertIn("corrected line", cf.clean_manga_pages(mid, 6, [2])[2].clean_text)
        put(7, "Page seven speech")
        self.assertIn("seven", cf.manga_page_texts(mid, 7).get(7, ""))
        from backend.library import _manga_dir
        (_manga_dir(mid) / "ocr" / "page-0002.json").unlink()
        self.assertNotIn(2, cf.manga_page_texts(mid, 7), "deleted OCR page is gone")

    def test_manga_callers_cannot_change_the_cache(self):
        cf, mid, _put = self._manga()
        cf.manga_page_texts(mid, 6)[3] = "tampered"
        self.assertNotEqual(cf.manga_page_texts(mid, 6)[3], "tampered")

    def test_book_rewrite_is_seen_and_huge_books_not_kept(self):
        from backend import books
        bid = "c" * 32
        path = books._book_dir(bid) / "book.json"
        self.addCleanup(shutil.rmtree, books._book_dir(bid), True)
        books._write_json(path, {"book_id": bid, "chapters": [{"title": "A", "paragraphs": ["one"]}]})
        self.assertEqual(books.get_chapter(bid, 0)["paragraphs"], ["one"])
        with mock.patch.object(books, "_read_json", side_effect=AssertionError("re-read")):
            self.assertEqual(books.get_chapter(bid, 0)["paragraphs"], ["one"], "unchanged file: reused")
        books._write_json(path, {"book_id": bid, "chapters": [{"title": "A", "paragraphs": ["two", "three"]}]})
        self.assertEqual(books.get_chapter(bid, 0)["paragraphs"], ["two", "three"])
        path.unlink()
        with self.assertRaises(Exception):
            books.get_chapter(bid, 0)
        books._write_json(path, {"book_id": bid, "chapters": [{"title": "A", "paragraphs": ["x"]}]})
        with mock.patch.object(books, "_LOAD_CACHE_MAX_BYTES", 10):
            books._LOAD_CACHE.clear()
            books.get_chapter(bid, 0)
            self.assertEqual(books._LOAD_CACHE, {}, "over the size limit: not kept in memory")
        with self.assertRaises(Exception):
            books._load("../" + "a" * 30)


if __name__ == "__main__":
    unittest.main()
