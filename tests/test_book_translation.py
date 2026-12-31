"""Books: section translation for narration (Gemini mocked; temp data dir)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import re
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from backend import book_translation as bt
from backend import books
from tests.test_books_epub import make_epub


def hindi(texts: list[str]) -> list[str]:
    return [f"हिंदी अनुवाद: {t}" for t in texts]


class SectionTranslation(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.patches = [
            mock.patch.object(books, "BOOKS_DIR", Path(self._tmp.name) / "books"),
            mock.patch.object(bt, "settings_service", SimpleNamespace(get=lambda: self.settings)),
            mock.patch.object(bt.ss, "GEMINI_AVAILABLE", True),
            mock.patch.object(bt.gemini_quota, "status", side_effect=lambda *_: self.quota),
        ]
        for p in self.patches:
            p.start()
        self.settings = SimpleNamespace(gemini_api_key="k", gemini_enabled=True, gemini_model="m1")
        self.quota = {"state": "ok"}
        self.book_id = books.store_epub(make_epub(), "t.epub")[0]["book_id"]
        self.calls: list[list[str]] = []
        self.reply = lambda texts: json.dumps({"paragraphs": hindi(texts)}, ensure_ascii=False)

    def tearDown(self):
        for p in reversed(self.patches):
            p.stop()
        self._tmp.cleanup()

    def fake_call(self, prompt, api_key, model):
        items = json.loads(prompt[prompt.index("Paragraphs (JSON):") + len("Paragraphs (JSON):"):].strip())
        texts = [x["text"] for x in items]
        self.calls.append(texts)
        r = self.reply(texts)
        if isinstance(r, dict):
            return r
        return {"ok": True, "text": r, "usage": {"input_tokens": 100, "output_tokens": 80}}

    def run_tr(self, index=1, target="hi", **kw):
        with mock.patch.object(bt, "_call", side_effect=self.fake_call):
            return bt.translate_section(self.book_id, index, target, **kw)

    def test_translates_once_then_reuses_cache(self):
        r = self.run_tr()
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["paragraphs"], hindi(["First line.", "Second & last."]))
        self.assertEqual(len(self.calls), 1, "one request for the whole section")
        self.assertEqual((r["stats"]["input_tokens"], r["stats"]["output_tokens"]), (100, 80), "provider-reported tokens")
        again = self.run_tr()
        self.assertTrue(again["cached"])
        self.assertEqual(len(self.calls), 1, "no second request")
        self.assertEqual(self.run_tr(cached_only=True)["paragraphs"], r["paragraphs"])

    def test_cached_only_never_calls(self):
        r = self.run_tr(cached_only=True)
        self.assertEqual(r["error_code"], "not_cached")
        self.assertEqual(self.calls, [])

    def test_failed_batch_keeps_finished_batches_and_retry_resumes(self):
        with mock.patch.object(bt, "MAX_BATCH_CHARS", 12):  # 2 batches of one paragraph
            fail = {"n": 0}

            def reply(texts):
                if texts == ["Second & last."] and fail["n"] == 0:
                    fail["n"] += 1
                    return {"ok": False, "error": "rate_limited", "message": "429", "quota": {"quota_type": "RPM"}}
                return json.dumps({"paragraphs": hindi(texts)}, ensure_ascii=False)
            self.reply = reply
            r = self.run_tr()
            self.assertFalse(r["ok"])
            self.assertEqual(r["error_code"], "rate_limited")
            self.assertEqual(self.calls, [["First line."], ["Second & last."]])
            self.calls.clear()
            r = self.run_tr()
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.calls, [["Second & last."]], "only the failed batch is requested again")
        self.assertEqual(r["paragraphs"], hindi(["First line.", "Second & last."]))

    def test_short_reply_is_split_once_and_order_kept(self):
        def reply(texts):
            if len(texts) == 2:  # cut short: one paragraph missing
                return json.dumps({"paragraphs": hindi(texts)[:1]}, ensure_ascii=False)
            return json.dumps({"paragraphs": hindi(texts)}, ensure_ascii=False)
        self.reply = reply
        r = self.run_tr()
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.calls, [["First line.", "Second & last."], ["First line."], ["Second & last."]])
        self.assertEqual(r["paragraphs"], hindi(["First line.", "Second & last."]))
        self.calls.clear()
        self.assertTrue(self.run_tr()["cached"], "the halves are reused from cache")
        self.assertEqual(self.calls, [])

    def test_untranslated_or_wrong_count_is_rejected_and_not_saved(self):
        self.reply = lambda texts: json.dumps({"paragraphs": texts})  # English back for Hindi
        r = self.run_tr()
        self.assertEqual(r["error_code"], "bad_translation")
        self.assertEqual(len(self.calls), 2,
                         "the batch, then its first half; it stops at the first failed half (no endless retry)")
        self.assertEqual(self.run_tr(cached_only=True)["error_code"], "not_cached")

    def test_no_request_while_daily_quota_is_used_up(self):
        self.quota = {"state": "exhausted", "quota_type": "RPD",
                      "reset_at": (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()}
        r = self.run_tr()
        self.assertEqual(r["error_code"], "quota_exhausted")
        self.assertEqual(self.calls, [])
        self.quota["reset_at"] = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
        self.assertTrue(self.run_tr()["ok"], "after the reset time it may try again")

    def test_no_key_and_same_language(self):
        self.settings.gemini_api_key = ""
        self.assertEqual(self.run_tr()["error_code"], "unavailable")
        r = self.run_tr(target="en")  # the book is English
        self.assertTrue(r["same_language"])
        self.assertEqual(r["paragraphs"], ["First line.", "Second & last."])
        self.assertEqual(self.calls, [])

    def test_concurrent_requests_for_one_section_call_once(self):
        def slow(texts):
            time.sleep(0.3)
            return json.dumps({"paragraphs": hindi(texts)}, ensure_ascii=False)
        self.reply = slow
        out = []
        with mock.patch.object(bt, "_call", side_effect=self.fake_call):
            ts = [threading.Thread(target=lambda: out.append(bt.translate_section(self.book_id, 1, "hi")))
                  for _ in range(3)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(all(o["ok"] for o in out))

    def test_model_change_retranslates_but_keeps_old_entries(self):
        self.run_tr()
        self.settings.gemini_model = "m2"
        self.run_tr()
        self.assertEqual(len(self.calls), 2, "dependency-aware: a new model is a new translation")
        self.settings.gemini_model = "m1"
        self.assertTrue(self.run_tr()["cached"], "switching back reuses the earlier translation")

    def test_book_and_section_isolation(self):
        self.run_tr(index=1)
        other = self.run_tr(index=0)
        self.assertEqual(other["paragraphs"][0], "हिंदी अनुवाद: Before it all.")
        self.assertEqual(self.run_tr(index=9)["error_code"], "not_found")
        self.assertEqual(self.run_tr(target="fr")["error_code"], "unsupported_target")

    def test_batches_are_deterministic(self):
        paras = ["a" * 5000, "b" * 5000, "c" * 100, "d" * 9000]
        self.assertEqual(bt.batches(paras), [(0, 1), (1, 3), (3, 4)])
        self.assertEqual(bt.batches(paras), bt.batches(list(paras)))

    def test_api_endpoint(self):
        from fastapi.testclient import TestClient
        from backend import main as mm
        with mock.patch.object(bt, "_call", side_effect=self.fake_call):
            r = TestClient(mm.app).post(f"/api/books/{self.book_id}/chapters/1/translate", json={"target": "hi"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["paragraphs"][1], "हिंदी अनुवाद: Second & last.")
        self.assertTrue(re.match(r"^[0-9a-f]{32}$", self.book_id))


if __name__ == "__main__":
    unittest.main()
