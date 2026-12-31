"""Tests for the narration-latency fixes (2026-12-07).

* AI narration can be requested ONE page at a time (start_page == end_page),
  reuses cached pages, seeds story-so-far from cached earlier pages, and
  reports per-stage timings.
* Concurrent requests for the same manga are serialized (no duplicate Gemini
  calls for the same page).
* Mithi warm-up is honest when the model is missing and a no-op once warm.

Only the Gemini network call is mocked; no network, no quota.
"""
from __future__ import annotations
import importlib.util
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import backend.story_service as ss
from backend import mithi_service
from backend.settings import settings_service


class TestIncrementalAiNarration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_dir = ss.STORY_DIR
        ss.STORY_DIR = Path(self._tmp.name)
        s = settings_service.get()
        self._orig = (s.gemini_api_key, s.consent_mode)
        s.gemini_api_key, s.consent_mode = "fake-key", "session"
        self.manga_id = "testmanga0000000000000000000002"
        self.calls: list[dict] = []

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, **_kw):
            time.sleep(0.05)
            self.calls.append({"page": page_number, "story_so_far": story_so_far})
            return {"narration": f"Page {page_number} narration.", "dialogue": [], "characters": [],
                    "summary": f"Summary {page_number}.", "_model": "test-model"}

        self._patches = [
            mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake),
            mock.patch("backend.library.library_service.get",
                       return_value=SimpleNamespace(manga_id=self.manga_id, page_count=4)),
            mock.patch("backend.ocr_service.ocr_service._load_cache", return_value=None),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        ss.STORY_DIR = self._orig_dir
        s = settings_service.get()
        s.gemini_api_key, s.consent_mode = self._orig
        self._tmp.cleanup()

    def _gen(self, start: int, end: int, **kw):
        return ss.story_service.generate_chapter_narration(self.manga_id, start_page=start, end_page=end, **kw)

    def test_single_page_request_generates_only_that_page_with_timings(self) -> None:
        res = asyncio.run(self._gen(1, 1))
        self.assertTrue(res["ok"], res)
        self.assertEqual([c["page"] for c in self.calls], [1])
        self.assertIn("timings", res)
        self.assertEqual([p["page"] for p in res["timings"]["pages"]], [1])
        self.assertGreaterEqual(res["timings"]["pages"][0]["gemini_ms"], 40)
        self.assertGreaterEqual(res["timings"]["total_ms"], res["timings"]["pages"][0]["gemini_ms"])

    def test_next_page_reuses_cache_and_gets_story_so_far(self) -> None:
        asyncio.run(self._gen(1, 1))
        asyncio.run(self._gen(2, 2))
        self.assertEqual([c["page"] for c in self.calls], [1, 2])
        self.assertIn("Summary 1", self.calls[1]["story_so_far"])
        # Asking again for page 1 or 2 does not call Gemini again.
        asyncio.run(self._gen(1, 2))
        self.assertEqual(len(self.calls), 2)

    def test_concurrent_requests_for_same_page_are_not_duplicated(self) -> None:
        async def both():
            return await asyncio.gather(self._gen(1, 1), self._gen(1, 1))

        a, b = asyncio.run(both())
        self.assertTrue(a["ok"] and b["ok"])
        self.assertEqual([c["page"] for c in self.calls], [1])


class TestMithiWarmup(unittest.TestCase):
    def test_not_installed_is_honest(self) -> None:
        with mock.patch.object(mithi_service, "is_installed", return_value=False), \
             mock.patch.object(mithi_service._state, "engine", None):
            res = mithi_service.warmup("hi")
        self.assertFalse(res["ok"])
        self.assertIn("not downloaded", res["error"])

    def test_warm_language_is_a_no_op(self) -> None:
        fake_engine = mock.MagicMock()
        with mock.patch.object(mithi_service, "is_installed", return_value=True), \
             mock.patch.object(mithi_service, "_load_engine", return_value=fake_engine), \
             mock.patch.object(mithi_service._state, "engine", fake_engine), \
             mock.patch.object(mithi_service, "_WARMED", set()):
            first = mithi_service.warmup("en")
            second = mithi_service.warmup("en")
        self.assertTrue(first["ok"] and not first["already_warm"])
        self.assertTrue(second["ok"] and second["already_warm"])
        self.assertEqual(fake_engine.synthesize.call_count, 1)

    def test_bad_language_rejected(self) -> None:
        with self.assertRaises(Exception):
            mithi_service.warmup("xx")



class TestMithiClipEdges(unittest.TestCase):
    """Fixed clip edges make the player's pause the pause you hear."""

    def test_trims_edges_to_fixed_margin_and_keeps_inner_pauses(self) -> None:
        import numpy as np
        sr = mithi_service.SAMPLE_RATE
        tone = 0.2 * np.ones(int(0.3 * sr), np.float32)
        gap = np.zeros(int(0.5 * sr), np.float32)  # a pause INSIDE the speech
        audio = np.concatenate([np.zeros(int(0.15 * sr), np.float32), tone, gap, tone,
                                np.zeros(int(0.12 * sr), np.float32)])
        out = mithi_service._trim_edges(audio)
        keep = int(sr * mithi_service.EDGE_KEEP_MS / 1000)
        self.assertEqual(len(out), len(tone) * 2 + len(gap) + 2 * keep)
        self.assertTrue(np.all(out[:keep] == 0) and np.all(out[-keep:] == 0))

    def test_silent_audio_is_unchanged(self) -> None:
        import numpy as np
        a = np.zeros(1000, np.float32)
        self.assertEqual(len(mithi_service._trim_edges(a)), 1000)

    def test_edge_version_is_part_of_cache_key(self) -> None:
        k1 = mithi_service.cache_key("नमस्ते", "hi", "charvi", None, None)
        with mock.patch.object(mithi_service, "AUDIO_EDGE_VERSION", "other"):
            k2 = mithi_service.cache_key("नमस्ते", "hi", "charvi", None, None)
        self.assertNotEqual(k1, k2)



@unittest.skipUnless(importlib.util.find_spec("soundfile"), "optional voice package soundfile is not installed (backend/requirements-tts.txt)")
class TestMithiNoDuplicateGeneration(unittest.TestCase):
    def test_concurrent_same_text_generates_once(self) -> None:
        import threading
        import numpy as np
        calls = []

        class FakeEngine:
            def synthesize(self, text, lang="hi", voice="charvi"):
                calls.append(text)
                time.sleep(0.3)
                return 0.2 * np.ones(2400, np.float32)

        with tempfile.TemporaryDirectory() as tmp,              mock.patch.object(mithi_service, "CACHE_DIR", Path(tmp)),              mock.patch.object(mithi_service, "_load_engine", return_value=FakeEngine()):
            out: list[dict] = []
            ts = [threading.Thread(target=lambda: out.append(
                mithi_service.synthesize("रात गहरी थी।", "hi", "charvi", manga_id="m1", page_number=2)))
                for _ in range(2)]
            for t in ts:
                t.start()
            for t in ts:
                t.join()
        self.assertEqual(len(calls), 1)
        self.assertEqual(sorted(bool(o["cached"]) for o in out), [False, True])
        self.assertEqual(out[0]["audio_id"], out[1]["audio_id"])


if __name__ == "__main__":
    unittest.main()


class TestHindiVariants(unittest.TestCase):
    def test_hindi_and_hinglish_are_separate(self):
        from backend import story_service as s
        self.assertIn("HINGLISH", s.language_instruction("hi"))
        self.assertIn("HINGLISH", s.language_instruction("hinglish"))
        hindi = s.language_instruction("hindi")
        self.assertIn("everyday spoken HINDI", hindi)
        self.assertIn("तत्पश्चात", hindi)  # named as a word to avoid
        self.assertEqual(s.SUPPORTED_LANGUAGES, ("hi", "en", "ja", "zh", "es", "ko"))
        self.assertTrue(s._ai_narration_path("m", "hindi").name.endswith("ai_narration_hindi.json"))
        self.assertTrue(s._ai_narration_path("m", "hi").name.endswith("ai_narration_hi.json"))


@unittest.skipUnless(importlib.util.find_spec("soundfile"), "optional voice package soundfile is not installed (backend/requirements-tts.txt)")
class TestMithiSkipsAbandonedRequests(unittest.TestCase):
    """Measured on the owner's PC: after a quick page change the audio the
    listener needed waited ~21 s behind generations for pages nobody would
    hear. An abandoned request must be skipped when its turn comes."""

    def test_abandoned_request_is_skipped_and_writes_nothing(self) -> None:
        import threading
        import numpy as np
        calls = []

        class FakeEngine:
            def synthesize(self, text, lang="hi", voice="charvi"):
                calls.append(text)
                time.sleep(0.4)
                return 0.2 * np.ones(2400, np.float32)

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(mithi_service, "CACHE_DIR", Path(tmp)), \
                mock.patch.object(mithi_service, "_load_engine", return_value=FakeEngine()):
            gone = threading.Event()
            errors: list[Exception] = []
            first = threading.Thread(target=lambda: mithi_service.synthesize("पहला पन्ना।", "hi", "charvi"))
            first.start()
            time.sleep(0.1)  # the first one holds the generator

            def stale() -> None:
                try:
                    mithi_service.synthesize("छोड़ा गया पन्ना।", "hi", "charvi", cancelled=gone.is_set)
                except Exception as e:  # noqa: BLE001
                    errors.append(e)
            t = threading.Thread(target=stale)
            t.start()
            gone.set()  # the listener moved on while it was queued
            first.join(); t.join()
            t0 = time.perf_counter()
            needed = mithi_service.synthesize("ज़रूरी पन्ना।", "hi", "charvi")
            waited = time.perf_counter() - t0
            written = sorted(p.name for p in Path(tmp).rglob("*.wav"))
        self.assertEqual(calls, ["पहला पन्ना।", "ज़रूरी पन्ना।"], "the abandoned text is never generated")
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], mithi_service.SynthesisCancelled)
        self.assertFalse(needed["cached"])
        self.assertLess(waited, 0.9)
        self.assertEqual(len(written), 2)


class TestMithiCancelEndpoint(unittest.TestCase):
    def test_cancel_marks_ids_and_rejects_bad_ones(self) -> None:
        from fastapi.testclient import TestClient
        from backend import main as mm
        c = TestClient(mm.app)
        r = c.post("/api/tts/mithi/cancel", json={"request_ids": ["abcdef12-3456", "../bad", 5]})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["cancelled"], 1)
        self.assertIn("abcdef12-3456", mm._MITHI_CANCELLED)
        self.assertEqual(c.post("/api/tts/mithi/cancel", json={"request_ids": "x"}).status_code, 422)


class TestMithiStartClickRemoved(unittest.TestCase):
    """Each generated clip could start with a full-scale ~10 ms burst, heard
    as a beep at every page turn. It is removed when served; speech is not."""

    def test_declick_mutes_only_the_first_10ms(self) -> None:
        import io
        import wave
        import numpy as np
        sr = 24000
        x = np.zeros(sr, np.float32)
        x[:120] = 0.99 * np.sign(np.sin(np.arange(120)))  # the click
        x[2400:] = 0.3 * np.sin(np.arange(sr - 2400) * 0.1)  # "speech" after 100 ms
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr)
            w.writeframes((x * 32767).astype("<i2").tobytes())
        out = mithi_service.declick_wav(buf.getvalue())
        with wave.open(io.BytesIO(out)) as w:
            y = np.frombuffer(w.readframes(w.getnframes()), "<i2")
        src = (x * 32767).astype("<i2")
        self.assertEqual(len(y), len(src))
        self.assertEqual(int(np.abs(y[:240]).max()), 0)
        self.assertTrue(np.array_equal(y[480:], src[480:]))
        self.assertEqual(mithi_service.declick_wav(b"not a wav"), b"not a wav")
        self.assertTrue(mithi_service._audio_url("a.wav").endswith("a.wav?v=2"))
