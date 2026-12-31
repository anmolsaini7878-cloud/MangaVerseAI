"""The two Gemini models added on 26 Dec: offered, never chosen, honestly
checked, and unable to disturb the older ones. Google is a stand-in here."""
import asyncio
import io
import json
import unittest
from types import SimpleNamespace
from unittest import mock

import tests._testenv  # noqa: F401 - separate data folder, before any backend import
from backend import api_usage, book_translation, gemini_health, gemini_limits, gemini_quota, model_check, pacing
from backend import main as mm
from backend import settings as st
from backend import story_service as ss

NEW = ("gemini-3-flash-preview", "gemini-3.1-flash-lite")
OLD = ("gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-4-hydrogen", "gemini-3.8-flash")
OVER = ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota. * Quota exceeded for metric: "
        "generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: %d, model: x', 'details': [{'violations': "
        "[{'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier'}]}]}}")


class Offered(unittest.TestCase):
    def test_added_at_the_end_and_nothing_else_moves(self):
        self.assertEqual(st.SUPPORTED_GEMINI_MODELS, OLD + NEW)
        self.assertEqual(st.CANDIDATE_GEMINI_MODELS, NEW)
        self.assertEqual((st.RECOMMENDED_GEMINI_MODEL, st.Settings().gemini_model), ("gemini-3.6-flash",) * 2)
        self.assertFalse(set(NEW) & st.SettingsService._OBSOLETE_GEMINI_MODELS)

    def test_a_saved_choice_is_not_changed(self):
        for model in OLD + NEW:
            a = st.SettingsService(); a._settings.gemini_model = model; a._save()
            self.assertEqual(st.SettingsService().get().gemini_model, model)

    def test_saved_book_translations_of_the_old_models_are_still_found(self):
        text = ["Hello there."]
        for model in OLD:
            done = {book_translation._batch_key(text, "hi", model): ["नमस्ते।"]}
            self.assertEqual(book_translation._resolve(text, 0, 1, done, "hi", "gemini-3.6-flash"), ["नमस्ते।"])


class Check(unittest.TestCase):
    def setUp(self):
        self.sent = []
        s = st.settings_service.get()
        self._keep = (s.gemini_api_key, s.gemini_model, s.gemini_model_status, s.consent_mode)
        s.gemini_api_key, s.gemini_model, s.gemini_model_status = "stand-in", "gemini-3.6-flash", {}
        gemini_health.reset(); gemini_quota.clear()
        real = model_check.test_picture

        def picture():
            data, self.number = real()
            return data, self.number
        for p in (mock.patch.object(model_check, "test_picture", picture),
                  mock.patch.object(ss, "_genai", SimpleNamespace(Client=lambda api_key: SimpleNamespace(models=self)))):
            p.start(); self.addCleanup(p.stop)
        ss._CLIENTS.clear(); self.addCleanup(ss._CLIENTS.clear)

    def tearDown(self):
        s = st.settings_service.get()
        s.gemini_api_key, s.gemini_model, s.gemini_model_status, s.consent_mode = self._keep
        gemini_health.reset(); gemini_quota.clear()

    def generate_content(self, *, model, contents, config):
        self.sent.append((model, contents, config))
        reply = self.reply
        if isinstance(reply, Exception):
            raise reply
        text = reply(self.number) if callable(reply) else reply
        return SimpleNamespace(text=text, usage_metadata=None, candidates=None, prompt_feedback=None)

    def verify(self, model=NEW[0], reply=None):
        self.reply = reply
        return asyncio.run(mm.verify_gemini_model_endpoint(model=model, manga_id=None, page_number=1))

    def test_the_right_number_verifies_text_and_vision_with_one_request(self):
        st.settings_service.get().consent_mode = "none"  # no manga page is sent, so none is needed
        for model in NEW:
            r = self.verify(model, lambda n: json.dumps({"number": n}))
            self.assertTrue(r["text_verified"] and r["vision_verified"], r)
        self.assertEqual([m for m, _, _ in self.sent], list(NEW))
        _, (prompt, picture), config = self.sent[-1]
        self.assertNotIn(self.number, prompt.text)
        self.assertEqual(picture.inline_data.mime_type, "image/png")
        self.assertEqual(config.response_mime_type, "application/json")
        from PIL import Image
        im = Image.open(io.BytesIO(picture.inline_data.data)).convert("L")
        self.assertGreater(sum(im.histogram()[:80]), 3000)  # something is really drawn

    def test_an_answer_without_the_number_is_never_vision(self):
        for reply in ("OK", '{"number": ""}', '{"number": "111111"}', "[1]", "I can see the picture very well.",
                      lambda n: json.dumps({"number": n[:5]}), lambda n: json.dumps({"seen": n})):
            r = self.verify(reply=reply)
            self.assertEqual((r["text_verified"], r["vision_verified"]), (True, False), r)
            self.assertFalse(st.settings_service.model_status(NEW[0])["vision_verified"])
        r = self.verify(reply="")
        self.assertEqual((r["text_verified"], r["status"]), (False, "empty_response"))

    def test_a_failure_touches_nothing_shared_and_is_not_repeated(self):
        cases = {"403 PERMISSION_DENIED. no access to this model": ("invalid_key", False),
                 "404 NOT_FOUND. models/x is not found": ("model_unavailable", False),
                 "400 INVALID_ARGUMENT. something": ("invalid_request", False),
                 "503 UNAVAILABLE. high demand": ("service_unavailable", True),
                 OVER % 20: ("quota_exhausted", True), OVER % 0: ("not_free", False)}
        for message, (code, temporary) in cases.items():
            with self.subTest(code=code), mock.patch.object(pacing, "on_rate_limited") as slowed:
                self.sent.clear(); st.settings_service.get().gemini_model_status = {}
                r = self.verify(reply=RuntimeError(message))
                self.assertEqual((r["status"], r["temporary"], len(self.sent)), (code, temporary, 1), r)
                self.assertEqual(gemini_quota.active_problems(), {})
                self.assertEqual((gemini_health.remaining(), gemini_health.failures(False)), (0, 0))
                slowed.assert_not_called()
                for model in OLD:
                    self.assertIsNone(gemini_limits.held(model))
                    self.assertEqual(st.settings_service.model_status(model), {})
                self.assertEqual(st.settings_service.get().gemini_model, "gemini-3.6-flash")

    def test_a_temporary_failure_keeps_what_was_verified_and_is_counted(self):
        self.verify(reply=lambda n: json.dumps({"number": n}))
        self.verify(reply=RuntimeError("503 UNAVAILABLE."))
        e = st.settings_service.model_status(NEW[0])
        self.assertTrue(e["text_verified"] and e["vision_verified"]); self.assertEqual(e["status"], "service_unavailable")
        a = api_usage.recent_attempts(1)[0]
        self.assertEqual((a["feature"], a["op"], a["images"], a["outcome"]), ("model_test", "model_check", 1, "failed"))

    def test_the_older_models_are_verified_as_before(self):
        with mock.patch.object(model_check, "check") as new, mock.patch.object(mm, "verify_gemini_model_service", return_value={"model": "x"}) as old:
            for model in OLD:
                self.verify(model)
            self.assertEqual((new.call_count, [c.args[0] for c in old.call_args_list]), (0, list(OLD)))
        self.assertEqual(model_check.check("gemini-3.6-flash")["status"], "invalid_model")
        self.assertEqual(self.sent, [])

    def test_a_page_analysis_never_makes_a_new_model_vision_verified(self):
        s = st.settings_service.get(); s.consent_mode = "session"
        with mock.patch.object(mm.library_service, "get", return_value=object()), \
                mock.patch.object(mm.ocr_service, "_load_cache", return_value=None), \
                mock.patch.object(mm.story_service, "analyze_page", mock.AsyncMock(return_value={"available": True})):
            for model, want in ((NEW[0], None), ("gemini-3.6-flash", True)):
                s.gemini_model = model
                asyncio.run(mm.test_gemini_vision("b", 1))
                self.assertEqual(st.settings_service.model_status(model).get("vision_verified"), want)

    def test_nothing_is_asked_without_a_click_or_a_key(self):
        from fastapi.testclient import TestClient
        with TestClient(mm.app) as c:
            self.assertEqual(c.get("/api/ai/status").json()["supported_models"], list(OLD + NEW)); c.get("/api/settings")
        self.assertEqual(self.sent, [])
        st.settings_service.get().gemini_api_key = ""
        self.assertEqual(self.verify()["status"], "not_configured"); self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
