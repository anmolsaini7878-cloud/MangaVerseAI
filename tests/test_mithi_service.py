"""Unit tests for the local Mithi v2 Flash service.

These tests never download the model and never run inference: they cover the
honest status surface, cache keying, cached-audio reuse, validation, path
safety and cache cleanup. Real audio generation is verified separately on a
real machine.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import mithi_service as m


class MithiStatusTests(unittest.TestCase):
    def test_status_is_honest_when_model_is_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(m, "MODEL_DIR", Path(tmp) / "models"), mock.patch.object(
                m, "_torch_probe", return_value={"installed": True, "cuda_available": False}
            ), mock.patch.object(m, "dependency_status", return_value=[]), mock.patch.object(
                m, "missing_dependencies", return_value=[]
            ):
                status = m.status()
        self.assertFalse(status["installed"])
        self.assertFalse(status["available"])
        self.assertTrue(status["reasons"])
        self.assertIn("not downloaded", status["reasons"][0].lower())
        self.assertFalse(status["speed_supported"])
        self.assertTrue(status["local_only"])
        self.assertFalse(status["cloud_tts"])
        self.assertEqual(len(status["voices"]), 10)
        self.assertEqual({v["id"] for v in status["voices"]}, set(m.VOICE_IDS))

    def test_status_reports_missing_dependencies(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(m, "MODEL_DIR", Path(tmp)), mock.patch.object(
                m, "_torch_probe", return_value={"installed": False}
            ), mock.patch.object(
                m, "dependency_status", return_value=[{"module": "torch", "installed": False}]
            ), mock.patch.object(m, "missing_dependencies", return_value=["torch"]):
                status = m.status()
        self.assertFalse(status["dependencies_ready"])
        self.assertIn("torch", status["missing_dependencies"])
        self.assertFalse(status["available"])


class MithiCacheTests(unittest.TestCase):
    def test_cache_key_changes_with_every_input(self) -> None:
        base = m.cache_key("hello", "hi", "ahana", "m1", 3)
        self.assertEqual(base, m.cache_key("hello", "hi", "ahana", "m1", 3))
        self.assertNotEqual(base, m.cache_key("hello!", "hi", "ahana", "m1", 3))
        self.assertNotEqual(base, m.cache_key("hello", "en", "ahana", "m1", 3))
        self.assertNotEqual(base, m.cache_key("hello", "hi", "charvi", "m1", 3))
        self.assertNotEqual(base, m.cache_key("hello", "hi", "ahana", "m2", 3))
        self.assertNotEqual(base, m.cache_key("hello", "hi", "ahana", "m1", 4))

    def test_cached_audio_is_reused_without_loading_the_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "audio"
            cache.mkdir(parents=True)
            text = "नमस्ते, यह एक परीक्षण है।"
            with mock.patch.object(m, "CACHE_DIR", cache):
                wav, meta_path = m._audio_paths(text, "hi", "ahana", "manga1", 2)
                wav.write_bytes(b"RIFF-fake-wav")
                meta_path.write_text(
                    json.dumps(
                        {
                            "text_hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                            "duration_seconds": 1.5,
                        }
                    ),
                    encoding="utf-8",
                )
                with mock.patch.object(
                    m, "_load_engine", side_effect=AssertionError("must not load model")
                ):
                    result = m.synthesize(text, lang="hi", voice="ahana", manga_id="manga1", page_number=2)
        self.assertTrue(result["cached"])
        self.assertEqual(result["duration_seconds"], 1.5)

    def test_synthesize_validation(self) -> None:
        with self.assertRaises(ValueError):
            m.synthesize("hello", lang="ta", voice="ahana")
        with self.assertRaises(ValueError):
            m.synthesize("hello", lang="hi", voice="not-a-voice")
        with self.assertRaises(ValueError):
            m.synthesize("   ", lang="hi", voice="ahana")

    def test_resolve_audio_rejects_path_traversal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / "audio"
            cache.mkdir()
            (cache / "ok_0001_hi_ahana_abcdef1234567890.wav").write_bytes(b"RIFF")
            with mock.patch.object(m, "CACHE_DIR", cache):
                self.assertTrue(m.resolve_audio("ok_0001_hi_ahana_abcdef1234567890.wav").is_file())
                for bad in ("../secret.wav", "sub/dir.wav", "..\\secret.wav", "x.txt"):
                    with self.assertRaises((ValueError, FileNotFoundError)):
                        m.resolve_audio(bad)

    def test_delete_manga_cache_only_removes_that_manga(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            (cache / "mangaA_0001_hi_ahana_aaaaaaaaaaaaaaaa.wav").write_bytes(b"x")
            (cache / "mangaA_0001_hi_ahana_aaaaaaaaaaaaaaaa.json").write_text("{}", encoding="utf-8")
            (cache / "mangaB_0001_hi_ahana_bbbbbbbbbbbbbbbb.wav").write_bytes(b"x")
            with mock.patch.object(m, "CACHE_DIR", cache):
                removed = m.delete_manga_cache("mangaA")
            self.assertEqual(removed, 2)
            self.assertTrue((cache / "mangaB_0001_hi_ahana_bbbbbbbbbbbbbbbb.wav").is_file())


class EnglishStoryHindiVoiceTests(unittest.TestCase):
    """28 Dec: an English story read by Mithi set to Hindi said its numbers in Hindi."""

    def test_an_english_sentence_keeps_english_numbers_and_signs(self) -> None:
        said = m.said_text
        self.assertEqual(said("He was 18 years old in 1995.", "hi"), "He was eighteen years old in nineteen hundred ninety five.")
        self.assertEqual(said("It cost $25 & more", "hi"), "It cost twenty five dollars and more")
        self.assertEqual(said("Chapter 12", "hi"), "Chapter twelve")
        self.assertEqual(said("ग्वॉन was 18 years old.", "hi"), "ग्वॉन was eighteen years old.")  # the name keeps its spelling

    def test_hindi_hinglish_and_roman_hindi_are_not_touched(self) -> None:
        for t in ("उसकी उम्र 18 साल थी।", "Alexander ने 3 बार देखा", "उसका level 45 है", "wo 18 saal ka tha", "18", "The end."):
            self.assertEqual(m.said_text(t, "hi"), t)
        self.assertEqual(m.said_text("He was 18.", "en"), "He was 18.")  # the engine does it itself

    def test_only_the_clips_that_change_are_made_again(self) -> None:
        v = m._pronunciation_version
        self.assertIn("english-numbers", v("He was 18.", "hi"))
        for t, l in (("He was here.", "hi"), ("उसका level 45 है", "hi"), ("He was 18.", "en")):
            self.assertNotIn("english-numbers", v(t, l))


class MithiInstallTests(unittest.TestCase):
    def test_install_is_idempotent_when_complete(self) -> None:
        with mock.patch.object(m, "is_installed", return_value=True), mock.patch.object(m, "missing_dependencies", return_value=[]):
            state = m.install()
        self.assertEqual(state["state"], "ready")
        self.assertEqual(state["percent"], 100.0)

    def test_install_reports_missing_dependencies_instead_of_faking_progress(self) -> None:
        with mock.patch.object(m, "is_installed", return_value=False), mock.patch.object(
            m, "missing_dependencies", return_value=["torch"]
        ):
            state = m.install()
        self.assertEqual(state["state"], "error")
        self.assertIn("torch", state["error"])

    def test_preview_text_is_synthetic_and_never_manga_content(self) -> None:
        captured: dict[str, str] = {}

        def fake_synth(text: str, **kwargs):
            captured["text"] = text
            return {"cached": False}

        with mock.patch.object(m, "synthesize", side_effect=fake_synth):
            m.preview(lang="hi", voice="ahana")
            hindi = captured["text"]
            m.preview(lang="en", voice="ahana")
            english = captured["text"]
        self.assertIn("Ahana", hindi)
        self.assertIn("नमूना", hindi)
        self.assertIn("Ahana", english)
        self.assertIn("sample", english.lower())


if __name__ == "__main__":
    unittest.main()
