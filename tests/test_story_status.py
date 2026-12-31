"""Regression tests: the AI story status endpoint must never 500.

The endpoint used to call a method that did not exist on ``StoryService``
(``story_service._llm_available``), so every Story Mode load produced a 500 and
the browser reported it as a CORS error. These tests only *read* state.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient

from backend.main import app
from backend.settings import settings_service


class TestStoryAiStatusEndpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def test_status_returns_200_and_is_honest(self) -> None:
        res = self.client.get("/api/story/ai/status")
        self.assertEqual(res.status_code, 200, res.text)
        body = res.json()

        self.assertIsInstance(body["available"], bool)
        self.assertIn(body["name"], {"gemini", "unavailable"})
        self.assertTrue(body["description"])
        self.assertIsInstance(body["notes"], list)
        self.assertTrue(body["notes"])
        self.assertEqual(body["provider_type"], "google-gemini-free-tier")

        s = settings_service.get()
        expected = bool(s.gemini_enabled and s.gemini_api_key)
        # The live SDK may be missing; availability must never be claimed falsely.
        if not expected:
            self.assertFalse(body["available"])
            self.assertIn("Gemini", body["description"])
            self.assertEqual(body["name"], "unavailable")

    def test_notes_name_gemini_only(self) -> None:
        body = self.client.get("/api/story/ai/status").json()
        notes = " ".join(body["notes"])
        self.assertIn("Gemini", notes)
        self.assertNotIn("OpenAI", notes)
        self.assertNotIn("Anthropic", notes)


if __name__ == "__main__":
    unittest.main()
