"""Tests for the Reading Assistant AI provider wiring.

The key regression this covers: the Reading Assistant used to read its own
provider registry (``backend.ai.AiService``) that never contained Gemini, so it
always reported "No AI provider configured" even with a saved key.

Only the network call is mocked. Provider selection, availability, prompt
grounding and error handling are the real implementation.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import backend.ai as ai_mod
from backend.ai import AiService, GeminiLLMProvider
from backend.settings import settings_service


class _SettingsSandbox:
    """Temporarily override the shared settings + AI persistence paths."""

    def __init__(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_notes = ai_mod.NOTES_PATH
        self._orig_context = ai_mod.CONTEXT_PATH
        self._orig_ai_dir = ai_mod.AI_DIR
        ai_mod.AI_DIR = Path(self._tmp.name)
        ai_mod.NOTES_PATH = ai_mod.AI_DIR / "character_notes.json"
        ai_mod.CONTEXT_PATH = ai_mod.AI_DIR / "chapter_context.json"
        s = settings_service.get()
        self._orig_key = s.gemini_api_key
        self._orig_enabled = s.gemini_enabled
        self._orig_model = s.gemini_model

    def close(self) -> None:
        ai_mod.AI_DIR = self._orig_ai_dir
        ai_mod.NOTES_PATH = self._orig_notes
        ai_mod.CONTEXT_PATH = self._orig_context
        s = settings_service.get()
        s.gemini_api_key = self._orig_key
        s.gemini_enabled = self._orig_enabled
        s.gemini_model = self._orig_model
        self._tmp.cleanup()


class TestProviderAvailability(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = _SettingsSandbox()
        self.s = settings_service.get()

    def tearDown(self) -> None:
        self.sandbox.close()

    def test_unavailable_without_key(self) -> None:
        self.s.gemini_api_key = ""
        self.s.gemini_enabled = True
        p = GeminiLLMProvider()
        self.assertFalse(p.available)

    def test_available_with_saved_key(self) -> None:
        self.s.gemini_api_key = "fake-key-for-availability"
        self.s.gemini_enabled = True
        p = GeminiLLMProvider()
        self.assertTrue(p.available)

    def test_disabled_provider_is_unavailable(self) -> None:
        self.s.gemini_api_key = "fake-key"
        self.s.gemini_enabled = False
        self.assertFalse(GeminiLLMProvider().available)

    def test_availability_is_dynamic(self) -> None:
        """Saving a key after startup must flip availability without restart."""
        self.s.gemini_api_key = ""
        svc = AiService()
        svc.register(GeminiLLMProvider())
        self.assertTrue(svc.list_providers()[0]["id"] == "none")
        self.s.gemini_api_key = "now-configured"
        self.assertTrue(any(p["id"] == "gemini" and p["available"] for p in svc.list_providers()))


class TestProviderRegistry(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = _SettingsSandbox()
        self.s = settings_service.get()

    def tearDown(self) -> None:
        self.sandbox.close()

    def test_gemini_registered_in_shared_registry(self) -> None:
        self.s.gemini_api_key = "fake-key"
        self.s.gemini_enabled = True
        ids = [p["id"] for p in ai_mod.ai_service.list_providers()]
        self.assertIn("gemini", ids)

    def test_none_placeholder_hidden_when_gemini_available(self) -> None:
        self.s.gemini_api_key = "fake-key"
        self.s.gemini_enabled = True
        ids = [p["id"] for p in ai_mod.ai_service.list_providers()]
        self.assertEqual(ids, ["gemini"])

    def test_none_placeholder_shown_without_key(self) -> None:
        self.s.gemini_api_key = ""
        providers = ai_mod.ai_service.list_providers()
        ids = [p["id"] for p in providers]
        # The placeholder is shown, and Gemini is listed honestly as unavailable.
        self.assertEqual(ids[0], "none")
        self.assertIn("gemini", ids)
        self.assertTrue(all(not p["available"] for p in providers))

    def test_active_provider_auto_selects_gemini(self) -> None:
        self.s.gemini_api_key = "fake-key"
        self.s.gemini_enabled = True
        svc = AiService()
        svc.register(GeminiLLMProvider())
        self.assertEqual(svc.active_provider().id, "gemini")
        self.assertEqual(svc.active_id(), "gemini")


class TestAssistantAsk(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = _SettingsSandbox()
        self.s = settings_service.get()
        self.s.gemini_enabled = True
        self.s.gemini_api_key = "fake-key"
        self.svc = AiService()
        self.svc.register(GeminiLLMProvider())

    def tearDown(self) -> None:
        self.sandbox.close()

    def test_answer_comes_from_gemini(self) -> None:
        captured: dict[str, str] = {}

        def fake_text(api_key: str, model: str, prompt: str):
            captured["api_key"] = api_key
            captured["model"] = model
            captured["prompt"] = prompt
            return {"ok": True, "text": "The hero enters the ruined hall.", "model": model}

        with mock.patch("backend.story_service._gemini_generate_text", fake_text):
            res = self.svc.ask(
                "What happens on this page?",
                manga_id="m1",
                page_number=1,
                context="Page 1 extracted text:\nThe hall is ruined.",
                source_pages=[1],
            )
        self.assertTrue(res["available"])
        self.assertEqual(res["provider_id"], "gemini")
        self.assertEqual(res["answer"], "The hero enters the ruined hall.")
        self.assertEqual(res["source_pages"], [1])
        # The saved key/model must be used, not a hardcoded default.
        self.assertEqual(captured["api_key"], "fake-key")
        self.assertEqual(captured["model"], self.s.gemini_model)
        # Grounding: context + question reach the prompt; no-invention rule present.
        self.assertIn("The hall is ruined.", captured["prompt"])
        self.assertIn("What happens on this page?", captured["prompt"])
        self.assertIn("Never invent", captured["prompt"])

    def test_qa_history_is_recorded(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_text",
            lambda *a, **k: {"ok": True, "text": "An answer."},
        ):
            self.svc.ask("Q1", manga_id="m1")
        history = self.svc.qa_history("m1")
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["provider_id"], "gemini")

    def test_provider_error_is_honest(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_text",
            lambda *a, **k: {"ok": False, "error": "quota_or_rate_limit", "detail": "429"},
        ):
            res = self.svc.ask("Q", manga_id="m1")
        self.assertEqual(res["answer"], "")
        self.assertIn("quota_or_rate_limit", res["error"])
        self.assertEqual(res["provider_id"], "gemini")

    def test_empty_answer_is_not_fabricated(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_text",
            lambda *a, **k: {"ok": True, "text": "   "},
        ):
            res = self.svc.ask("Q", manga_id="m1")
        self.assertEqual(res["answer"], "")
        self.assertIn("empty answer", res["error"].lower())

    def test_unavailable_without_key(self) -> None:
        self.s.gemini_api_key = ""
        svc = AiService()
        svc.register(GeminiLLMProvider())
        res = svc.ask("Q", manga_id="m1")
        self.assertFalse(res["available"])
        self.assertEqual(res["answer"], "")
        self.assertIn("Settings", res["error"])


if __name__ == "__main__":
    unittest.main()
