"""Translation service tests (isolated from real user data).

A fake provider exercises the real translation pipeline: translation, caching,
persistence, empty text, provider errors and the honest unavailable reason.
The production translation directory is never touched — module paths are
redirected to a temporary directory and restored afterwards.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import backend.translation as translation_mod
from backend.translation import TranslationService


class FakeProvider:
    id = "fake"
    name = "Fake provider"
    available = True

    def __init__(self) -> None:
        self.calls = 0

    def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        self.calls += 1
        return f"[{target_lang}] {text}"

    def supported_languages(self) -> list[str]:
        return ["en", "hi"]


class TestTranslationPipeline(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mv-test-translation-"))
        self._orig_dir = translation_mod.TRANSLATION_DIR
        self._orig_history = translation_mod.HISTORY_PATH
        self._orig_cache = translation_mod.CACHE_PATH
        translation_mod.TRANSLATION_DIR = self.tmp
        translation_mod.HISTORY_PATH = self.tmp / "history.json"
        translation_mod.CACHE_PATH = self.tmp / "cache.json"
        self.service = TranslationService()
        self.fake = FakeProvider()
        self.service.register(self.fake)
        self.service.set_active("fake")

    def tearDown(self) -> None:
        translation_mod.TRANSLATION_DIR = self._orig_dir
        translation_mod.HISTORY_PATH = self._orig_history
        translation_mod.CACHE_PATH = self._orig_cache
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_translate_uses_provider(self) -> None:
        result = self.service.translate("hello", "en", "hi")
        self.assertTrue(result["available"])
        self.assertEqual(result["translated_text"], "[hi] hello")
        self.assertEqual(result["source_lang"], "en")
        self.assertEqual(result["target_lang"], "hi")
        self.assertEqual(self.fake.calls, 1)

    def test_second_translation_is_cached(self) -> None:
        self.service.translate("hello", "en", "hi")
        second = self.service.translate("hello", "en", "hi")
        self.assertTrue(second["cached"])
        self.assertEqual(second["translated_text"], "[hi] hello")
        self.assertEqual(self.fake.calls, 1, "provider must not be called twice")

    def test_saved_translation_belongs_to_its_language_model_and_page(self) -> None:
        self.fake.version = "m1|1"
        self.fake.cache_version = lambda: self.fake.version
        ask = lambda lang="hi", **kw: self.service.translate("He's here.", "en", lang, **kw)["cached"]
        one, two = {"manga_id": "a", "page_number": 3}, {"manga_id": "b", "page_number": 3}
        self.assertFalse(ask(**one))
        self.assertTrue(ask(**one))
        self.assertFalse(ask("es", **one), "another language")
        self.assertFalse(ask(**two), "another book: other people, other story")
        self.assertIsNone(self.service.lookup("He's here.", "en", "ko", **one))
        self.fake.version = "m2|1"
        self.assertFalse(ask(**one), "another model")
        self.assertEqual(self.fake.calls, 4)

    def test_translations_saved_before_stay_on_their_own_page(self) -> None:
        self.service._cache[translation_mod._cache_key("hello", "en", "hi", "fake")] = {
            "id": "old", "translated_text": "नमस्ते", "manga_id": "a", "page_number": 3}
        self.assertEqual(self.service.translate("hello", "en", "hi", manga_id="a", page_number=3)["translated_text"], "नमस्ते")
        self.assertEqual(self.fake.calls, 0)
        self.assertIsNone(self.service.lookup("hello", "en", "hi", "b", 3))
        self.assertIsNone(self.service.lookup("hello", "en", "hi"))

    def test_page_shows_the_translation_saved_from_a_known_source_language(self) -> None:
        from types import SimpleNamespace
        from unittest import mock

        import backend.main as main
        from backend import book_language

        page = SimpleNamespace(text="こんにちは")
        with mock.patch.object(main, "translation_service", self.service), \
                mock.patch.object(main.library_service, "get", return_value={"manga_id": "a"}), \
                mock.patch.object(main.ocr_service, "_load_cache", return_value=page), \
                mock.patch.object(book_language, "resolve_source", return_value={"source_language": "ja"}):
            self.service.translate(page.text, "ja", "en", manga_id="a", page_number=1)
            self.assertEqual(main.get_page_translation("a", 1, "en").translated_text, "[en] こんにちは")
            with self.assertRaises(main.HTTPException):
                main.get_page_translation("a", 1, "hi")

    def test_empty_text_is_explained_not_translated(self) -> None:
        result = self.service.translate("   ", "en", "hi")
        self.assertEqual(result["translated_text"], "")
        self.assertIn("No text to translate", result["error"])
        self.assertEqual(self.fake.calls, 0)

    def test_history_is_persisted_and_reloaded(self) -> None:
        self.service.translate("page line", "en", "hi", manga_id="m1", page_number=2)
        self.assertTrue((self.tmp / "history.json").is_file())
        history = self.service.history("m1")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["page_number"], 2)

        reloaded = TranslationService()
        self.assertEqual(len(reloaded.history()), 1)
        self.assertEqual(reloaded.history()[0]["source_text"], "page line")

    def test_provider_failure_is_surfaced_honestly(self) -> None:
        class BadProvider(FakeProvider):
            id = "bad"

            def translate(self, text: str, source_lang: str, target_lang: str) -> str:
                raise RuntimeError("upstream exploded")

        self.service.register(BadProvider())
        self.service.set_active("bad")
        result = self.service.translate("x", "en", "hi")
        self.assertEqual(result["translated_text"], "")
        self.assertIn("Translation failed", result["error"])
        self.assertIn("upstream exploded", result["error"])

    def test_language_codes_are_normalised(self) -> None:
        self.service.translate("hello", "en-US", "hi-IN")
        history = self.service.history()
        self.assertEqual(history[0]["source_lang"], "en")
        self.assertEqual(history[0]["target_lang"], "hi")

    def test_unavailable_reason_names_the_missing_key(self) -> None:
        from backend.settings import settings_service

        s = settings_service.get()
        orig_key, orig_enabled = s.gemini_api_key, s.gemini_enabled
        try:
            s.gemini_api_key = ""
            s.gemini_enabled = False
            module_service = TranslationService()
            self.assertFalse(module_service.available())
            self.assertIn("Gemini API key", module_service.unavailable_reason())
        finally:
            s.gemini_api_key = orig_key
            s.gemini_enabled = orig_enabled


if __name__ == "__main__":
    unittest.main()


class ContextProvider(FakeProvider):
    """Accepts the optional consistency context, like the Gemini provider."""

    def __init__(self) -> None:
        super().__init__()
        self.contexts: list[str | None] = []

    def translate(self, text: str, source_lang: str, target_lang: str, context: str | None = None) -> str:
        self.contexts.append(context)
        return super().translate(text, source_lang, target_lang)


class TestTranslationBookContext(unittest.TestCase):
    """Cross-page consistency: names from Story Memory + the previous page."""

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="mv-test-translation-ctx-"))
        self._orig = (translation_mod.TRANSLATION_DIR, translation_mod.HISTORY_PATH, translation_mod.CACHE_PATH)
        translation_mod.TRANSLATION_DIR = self.tmp
        translation_mod.HISTORY_PATH = self.tmp / "history.json"
        translation_mod.CACHE_PATH = self.tmp / "cache.json"
        self.service = TranslationService()
        self.prov = ContextProvider()
        self.service.register(self.prov)
        self.service.set_active("fake")
        self.mid = "c" * 32
        from unittest import mock
        from backend import ocr_service as ocr_mod

        prev = ocr_mod.OcrPageResult(page_number=1, text="KAEL: Open the gate!")
        self._patches = [
            mock.patch("backend.story_intel.get_memory",
                       return_value={"characters": [{"name": "Kael"}, {"name": "Mira"}, {"name": "Kael"}]}),
            mock.patch.object(ocr_mod.ocr_service, "_load_cache",
                              side_effect=lambda m, p: prev if (m, p) == (self.mid, 1) else None),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        translation_mod.TRANSLATION_DIR, translation_mod.HISTORY_PATH, translation_mod.CACHE_PATH = self._orig
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_names_and_previous_page_are_sent_as_context(self) -> None:
        self.service.translate("page one", "en", "hi", manga_id=self.mid, page_number=1, use_cache=False)
        r = self.service.translate("He nods.", "en", "hi", manga_id=self.mid, page_number=2, use_cache=False)
        ctx = self.prov.contexts[-1] or ""
        self.assertTrue(r["context_used"])
        self.assertIn("Kael, Mira", ctx)  # de-duplicated, in order
        self.assertIn("KAEL: Open the gate!", ctx)  # previous page original
        self.assertIn("[hi] page one", ctx)  # previous page earlier translation
        self.assertEqual(r["translated_text"], "[hi] He nods.")  # context never leaks into output

    def test_no_book_means_no_context(self) -> None:
        r = self.service.translate("Hello", "en", "hi", use_cache=False)
        self.assertFalse(r["context_used"])
        self.assertIsNone(self.prov.contexts[-1])

    def test_old_providers_without_context_still_work(self) -> None:
        old = FakeProvider()
        old.id = "old"
        self.service.register(old)
        self.service.set_active("old")
        r = self.service.translate("Hi", "en", "hi", manga_id=self.mid, page_number=2, use_cache=False)
        self.assertEqual(r["translated_text"], "[hi] Hi")
        self.assertFalse(r["context_used"])

    def test_gemini_prompt_marks_context_as_do_not_translate(self) -> None:
        from unittest import mock
        from backend.translation import GeminiTranslationProvider

        captured = {}

        def fake_gen(key, model, prompt):
            captured["prompt"] = prompt
            return {"ok": True, "text": "अनुवाद"}

        settings = mock.Mock(gemini_api_key="k", gemini_enabled=True, gemini_model="m")
        with mock.patch("backend.settings.settings_service.get", return_value=settings), \
             mock.patch("backend.story_service._gemini_generate_text", side_effect=fake_gen):
            out = GeminiTranslationProvider().translate("Hello", "en", "hi", context="Character names: Kael")
        self.assertEqual(out, "अनुवाद")
        self.assertIn("Do NOT translate it", captured["prompt"])
        self.assertIn("Character names: Kael", captured["prompt"])
        self.assertLess(captured["prompt"].index("Character names"), captured["prompt"].index("Text to translate"))

    def test_language_codes_normalize(self) -> None:
        from backend.translation import _normalize_lang

        self.assertEqual([_normalize_lang(x) for x in ("hi-IN", "en-US", "ja", "zh-CN", "es-ES", "ko-KR", "fr")],
                         ["hi", "en", "ja", "zh", "es", "ko", "auto"])


if __name__ == "__main__":
    unittest.main()
