"""Reading Assistant vision tests.

Covers the request path in ``POST /api/ai/chat``: page rendering, consent
gating, vision vs text routing, and honest failure messages.

Only the Gemini network calls are mocked. Page rendering is mocked with a fixed
byte blob because the point here is orchestration; the *live* verification with
a real rendered manga page is done separately.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import backend.ai as ai_mod
from backend.main import app
from backend.settings import settings_service
from fastapi.testclient import TestClient

MID = "manga0000000000000000000000000001"
FAKE_IMAGE = b"\xff\xd8\xff\xe0FAKE-JPEG-PAGE-BYTES"


class _Sandbox:
    def __init__(self, *, consent: str, key: str = "fake-key") -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_ai_dir = ai_mod.AI_DIR
        self._orig_notes = ai_mod.NOTES_PATH
        self._orig_context = ai_mod.CONTEXT_PATH
        ai_mod.AI_DIR = Path(self._tmp.name)
        ai_mod.NOTES_PATH = ai_mod.AI_DIR / "character_notes.json"
        ai_mod.CONTEXT_PATH = ai_mod.AI_DIR / "chapter_context.json"

        s = settings_service.get()
        self._orig_key = s.gemini_api_key
        self._orig_enabled = s.gemini_enabled
        self._orig_consent = s.consent_mode
        s.gemini_api_key = key
        s.gemini_enabled = True
        s.consent_mode = consent

    def close(self) -> None:
        s = settings_service.get()
        s.gemini_api_key = self._orig_key
        s.gemini_enabled = self._orig_enabled
        s.consent_mode = self._orig_consent
        ai_mod.AI_DIR = self._orig_ai_dir
        ai_mod.NOTES_PATH = self._orig_notes
        ai_mod.CONTEXT_PATH = self._orig_context
        self._tmp.cleanup()


class _VisionTestBase(unittest.TestCase):
    consent = "session"

    def setUp(self) -> None:
        self.sandbox = _Sandbox(consent=self.consent)
        self.client = TestClient(app)
        self.render_calls: list[tuple[str, int]] = []

        def fake_render(manga_id: str, page_number: int):
            self.render_calls.append((manga_id, page_number))
            return (FAKE_IMAGE, "image/jpeg", 800, 1200)

        self._patch_lib = mock.patch(
            "backend.main.library_service.get",
            return_value=SimpleNamespace(manga_id=MID, page_count=8),
        )
        self._patch_ocr = mock.patch(
            "backend.main.ocr_service._load_cache", return_value=None
        )
        self._patch_render = mock.patch(
            "backend.story_service._get_page_image_bytes", side_effect=fake_render
        )
        self._patch_lib.start()
        self._patch_ocr.start()
        self._patch_render.start()

    def tearDown(self) -> None:
        self._patch_render.stop()
        self._patch_ocr.stop()
        self._patch_lib.stop()
        self.sandbox.close()

    def _ask(self, **body):
        payload = {"manga_id": MID, "message": "Summarize this scene"}
        payload.update(body)
        r = self.client.post("/api/ai/chat", json=payload)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()


class TestVisionRouting(_VisionTestBase):
    def test_page_with_ocr_text_uses_image_plus_ocr(self) -> None:
        cached = SimpleNamespace(text="A swordsman stands in the rain.")
        with mock.patch(
            "backend.main.ocr_service._load_cache", return_value=cached
        ), mock.patch(
            "backend.story_service._gemini_generate_with_image",
            return_value={"ok": True, "text": "He waits in the rain."},
        ) as vision:
            body = self._ask(page_number=3)

        self.assertTrue(body["available"])
        self.assertEqual(body["provider_id"], "gemini")
        self.assertTrue(body["vision_used"])
        self.assertTrue(body["image_consent"])
        self.assertEqual(body["answer"], "He waits in the rain.")
        # One page only — never the whole PDF.
        self.assertEqual(self.render_calls, [(MID, 3)])
        kwargs = vision.call_args.kwargs
        self.assertEqual(kwargs["image_bytes"], FAKE_IMAGE)
        self.assertEqual(kwargs["mime_type"], "image/jpeg")
        self.assertIn("A swordsman stands in the rain.", kwargs["prompt"])
        self.assertIn("Never invent", kwargs["prompt"])

    def test_the_readers_own_note_is_not_called_page_text(self) -> None:
        # 29 Dec, real Gemini: "The captain is called Mira", written under
        # "Additional context", was sent as doubtful page text and ignored.
        for consent, target in (("session", "_gemini_generate_with_image"), ("none", "_gemini_generate_text")):
            settings_service.get().consent_mode = consent
            cached = SimpleNamespace(text="THE STORM IS NEAR")
            with mock.patch("backend.main.ocr_service._load_cache", return_value=cached), mock.patch(
                f"backend.story_service.{target}", return_value={"ok": True, "text": "Mira."}
            ) as sent:
                self._ask(page_number=5, message="Who is the captain?", note="The captain is called Mira.")
            prompt = sent.call_args.kwargs.get("prompt") or sent.call_args.args[2]
            page, note = prompt.split("Reader's own note", 1)
            self.assertIn("THE STORM IS NEAR", page)
            self.assertNotIn("Mira", page)
            self.assertIn("The captain is called Mira.", note)
            with mock.patch(f"backend.story_service.{target}", return_value={"ok": True, "text": "x"}) as sent:
                self._ask(page_number=5, context="Page text:\nHELLO", note="  ")
            self.assertNotIn("Reader's own note", sent.call_args.kwargs.get("prompt") or sent.call_args.args[2])

    def test_page_without_ocr_uses_vision(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_with_image",
            return_value={"ok": True, "text": "A lone figure walks a dark street."},
        ) as vision:
            body = self._ask(page_number=1)

        self.assertTrue(body["vision_used"])
        self.assertEqual(body["answer"], "A lone figure walks a dark street.")
        prompt = vision.call_args.kwargs["prompt"]
        self.assertIn("(no OCR text available)", prompt)
        self.assertEqual(vision.call_args.kwargs["image_bytes"], FAKE_IMAGE)

    def test_consent_granted_sends_image(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_with_image",
            return_value={"ok": True, "text": "ok"},
        ) as vision:
            self._ask(page_number=2)
        self.assertTrue(vision.called)
        self.assertEqual(self.render_calls, [(MID, 2)])

    def test_only_requested_page_is_rendered(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_with_image",
            return_value={"ok": True, "text": "ok"},
        ):
            self._ask(page_number=5)
        self.assertEqual(self.render_calls, [(MID, 5)])


class TestConsentDenied(_VisionTestBase):
    consent = "none"

    def test_consent_denied_explains_and_never_sends_image(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_with_image"
        ) as vision:
            body = self._ask(page_number=1)

        self.assertFalse(vision.called)
        self.assertFalse(body["vision_used"])
        self.assertFalse(body["image_consent"])
        self.assertTrue(body["answer"])
        self.assertIn("consent", body["answer"].lower())
        self.assertIn("OCR", body["answer"])
        self.assertEqual(body["provider_id"], "none")
        # No page image was even rendered (consent is checked first).
        self.assertEqual(self.render_calls, [])

    def test_consent_denied_but_ocr_present_uses_text(self) -> None:
        cached = SimpleNamespace(text="The keeper lights the lamp.")
        with mock.patch(
            "backend.main.ocr_service._load_cache", return_value=cached
        ), mock.patch(
            "backend.story_service._gemini_generate_text",
            return_value={"ok": True, "text": "He lights the lamp."},
        ) as text_call, mock.patch(
            "backend.story_service._gemini_generate_with_image"
        ) as vision:
            body = self._ask(page_number=1)

        self.assertTrue(text_call.called)
        self.assertFalse(vision.called)
        self.assertFalse(body["vision_used"])
        self.assertEqual(body["answer"], "He lights the lamp.")


class TestMissingContext(_VisionTestBase):
    def test_missing_page_selection(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_with_image"
        ) as vision:
            body = self._ask()  # no page_number, no context
        self.assertFalse(vision.called)
        self.assertIn("Open this manga at a page", body["answer"])
        self.assertFalse(body["vision_used"])


class TestFailures(_VisionTestBase):
    def test_invalid_api_key_is_honest(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_with_image",
            return_value={"ok": False, "error": "invalid_key", "detail": "400 API_KEY_INVALID"},
        ):
            body = self._ask(page_number=1)
        self.assertEqual(body["answer"], "")
        self.assertIn("invalid_key", body["error"])
        self.assertFalse(body["vision_used"])

    def test_vision_api_failure_is_honest(self) -> None:
        with mock.patch(
            "backend.story_service._gemini_generate_with_image",
            return_value={"ok": False, "error": "service_unavailable", "detail": "503"},
        ):
            body = self._ask(page_number=1)
        self.assertEqual(body["answer"], "")
        self.assertIn("service_unavailable", body["error"])

    def test_page_render_failure_without_ocr_is_honest(self) -> None:
        with mock.patch(
            "backend.story_service._get_page_image_bytes", return_value=None
        ), mock.patch(
            "backend.story_service._gemini_generate_with_image"
        ) as vision:
            body = self._ask(page_number=1)
        self.assertFalse(vision.called)
        self.assertIn("couldn't analyse this page visually", body["answer"])
        self.assertFalse(body["vision_used"])


if __name__ == "__main__":
    unittest.main()
