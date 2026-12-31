"""Tests for the master-build features.

Runs against the isolated temp data dir set up in tests/__init__.py. Gemini is
never called: every AI path is exercised through a mocked ``_gen_json`` /
``_gemini_narrate_page`` so the owner's key and quota are never used.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import asyncio
import io
import json
import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from backend import backup, content_filter, lan, secure_store, story_intel, user_data  # noqa: E402
from backend.library import _manga_dir, library_service  # noqa: E402
from backend.main import app  # noqa: E402
from backend.ocr_service import OcrPageResult, OcrWord, ocr_service  # noqa: E402
from backend.settings import settings_service  # noqa: E402


def _make_manga(pages: int = 6, texts: dict[int, str] | None = None) -> str:
    """Create a small image manga with optional cached OCR text per page."""
    mid = uuid.uuid4().hex
    pdir = _manga_dir(mid) / "pages"
    pdir.mkdir(parents=True, exist_ok=True)
    for n in range(1, pages + 1):
        img = Image.new("RGB", (400, 600), (255, 255, 255))
        img.save(pdir / f"page-{n:04d}.png")
    library_service.create_entry(title=f"Test {mid[:6]}", source_type="images",
                                 original_filename="t.png", page_count=pages,
                                 chapter_count=1, manga_id=mid)
    for n, t in (texts or {}).items():
        words = [OcrWord(text=w, confidence=90, left=10 + i * 40, top=20, width=35, height=20)
                 for i, w in enumerate(t.split())]
        ocr_service._save_cache(OcrPageResult(page_number=n, text=t, source="ocr", words=words), mid)
    return mid


def _drop_manga(mid: str) -> None:
    try:
        library_service.delete_manga(mid)
    except Exception:  # noqa: BLE001
        pass
    user_data.delete_book(mid)


# ---------------------------------------------------------------------------
# Content cleaning
# ---------------------------------------------------------------------------


class TestContentFilter(unittest.TestCase):
    def test_drops_promo_keeps_story(self):
        text = "\n".join([
            "Where are you going, Kael?",
            "Read the latest chapters at mangasite.com",
            "Translated by StarScans",
            "join our discord: discord.gg/abc",
            "12",
            "...",
            "I have to find her before nightfall.",
        ])
        res = content_filter.clean_text(text)
        kept = [line.text for line in res.lines if line.kept]
        self.assertIn("Where are you going, Kael?", kept)
        self.assertIn("I have to find her before nightfall.", kept)
        self.assertIn("...", kept, "ellipsis carries meaning in manga and must be kept")
        reasons = {line.text: line.reason for line in res.removed}
        self.assertEqual(reasons["Translated by StarScans"], "scanlation_credit")
        self.assertEqual(reasons["12"], "page_number")
        self.assertIn("mangasite.com", res.to_dict()["lines"][1]["text"])
        self.assertFalse(res.lines[1].kept)

    def test_url_inside_story_sentence_is_kept_but_flagged(self):
        res = content_filter.clean_text("She typed help.example.com into the terminal and froze.")
        self.assertTrue(res.lines[0].kept)
        self.assertTrue(res.lines[0].uncertain)

    def test_repeated_header_detected_across_pages(self):
        pages = {n: f"STAR PILGRIM VOLUME ONE\nline unique to page {n}" for n in range(1, 7)}
        reps = content_filter.repeated_lines(pages)
        self.assertIn("star pilgrim volume one", reps)
        res = content_filter.clean_text(pages[2], repeated=reps)
        self.assertEqual(res.clean_text, "line unique to page 2")

    def test_single_page_never_has_repeats(self):
        self.assertEqual(content_filter.repeated_lines({1: "Hello there friend"}), set())

    def test_duplicates_and_noise(self):
        res = content_filter.clean_text("We must go now.\nWe must go now.\n~~|//==\nHuh?")
        self.assertEqual([line.reason for line in res.removed], ["duplicate", "ocr_noise"])
        self.assertEqual(res.clean_text, "We must go now.\nHuh?")

    def test_overrides_persist_and_reset(self):
        mid = _make_manga(2, {1: "Visit mangasite.com for more\nReal dialogue here."})
        try:
            r = content_filter.clean_manga_page(mid, 1, 2)
            self.assertNotIn("Visit", r.clean_text)
            content_filter.save_override(_manga_dir(mid), 1, "Visit mangasite.com for more", "keep")
            self.assertIn("Visit", content_filter.clean_manga_page(mid, 1, 2).clean_text)
            content_filter.save_override(_manga_dir(mid), 1, "Real dialogue here.", "drop")
            self.assertNotIn("Real dialogue", content_filter.clean_manga_page(mid, 1, 2).clean_text)
            content_filter.reset_overrides(_manga_dir(mid), 1)
            r = content_filter.clean_manga_page(mid, 1, 2)
            self.assertEqual(r.clean_text, "Real dialogue here.")
            # the OCR cache itself is never modified
            self.assertIn("Visit", ocr_service._load_cache(mid, 1).text)
        finally:
            _drop_manga(mid)

    def test_hindi_text_kept(self):
        res = content_filter.clean_text("तुम कहाँ जा रहे हो?")
        self.assertTrue(res.lines[0].kept)


# ---------------------------------------------------------------------------
# User data
# ---------------------------------------------------------------------------


class TestUserData(unittest.TestCase):
    def setUp(self):
        self.mid = uuid.uuid4().hex

    def tearDown(self):
        user_data.delete_book(self.mid)

    def test_position_rejects_stale_write(self):
        a = user_data.save_position(self.mid, {"page": 7, "client_ts": 2000})
        self.assertTrue(a["accepted"])
        stale = user_data.save_position(self.mid, {"page": 3, "client_ts": 1000})
        self.assertFalse(stale["accepted"])
        self.assertEqual(stale["position"]["page"], 7)
        newer = user_data.save_position(self.mid, {"page": 9, "client_ts": 3000, "panel_id": "p2",
                                                   "segment_index": 4, "reader_mode": "double"})
        self.assertTrue(newer["accepted"])
        doc = user_data.get_book(self.mid)
        self.assertEqual(doc["position"]["page"], 9)
        self.assertEqual(doc["position"]["segment_index"], 4)
        self.assertEqual(doc["stats"]["furthest_page"], 9)

    def test_position_validation(self):
        with self.assertRaises(user_data.UserDataError):
            user_data.save_position(self.mid, {"page": 0})
        with self.assertRaises(user_data.UserDataError):
            user_data.save_position(self.mid, {"page": 2, "reader_mode": "sideways"})

    def test_bookmarks_notes_highlights(self):
        b = user_data.add_bookmark(self.mid, 3, "cliffhanger", {"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.2}, "selection")
        n = user_data.add_note(self.mid, 3, "remember this")
        h = user_data.add_highlight(self.mid, 4, "a line", "green")
        with self.assertRaises(user_data.UserDataError):
            user_data.add_highlight(self.mid, 4, "", "green")  # needs text or region
        with self.assertRaises(user_data.UserDataError):
            user_data.add_bookmark(self.mid, 2, region={"x": 0.9, "y": 0.1, "w": 0.5, "h": 0.2})
        user_data.update_note(self.mid, n["id"], "edited")
        doc = user_data.get_book(self.mid)
        self.assertEqual(doc["bookmarks"][0]["kind"], "selection")
        self.assertEqual(doc["notes"][0]["text"], "edited")
        self.assertTrue(user_data.delete_item(self.mid, "highlights", h["id"]))
        self.assertTrue(user_data.delete_item(self.mid, "bookmarks", b["id"]))
        self.assertEqual(user_data.get_book(self.mid)["highlights"], [])

    def test_queue_roundtrip_and_stale_guard(self):
        q = user_data.set_queue(self.mid, [
            {"kind": "range", "page_start": 1, "page_end": 4, "label": "Opening"},
            {"kind": "text", "text": "A pasted paragraph."},
        ], index=1)
        self.assertEqual(len(q["items"]), 2)
        saved = user_data.save_queue_as(self.mid, "Evening")
        user_data.set_queue(self.mid, [])
        loaded = user_data.load_saved_queue(self.mid, saved["id"])
        self.assertEqual(loaded["items"][0]["label"], "Opening")
        with self.assertRaises(user_data.StaleWriteError):
            user_data.set_queue(self.mid, [], base_updated_at="2000-01-01T00:00:00+00:00")
        with self.assertRaises(user_data.UserDataError):
            user_data.set_queue(self.mid, [{"kind": "range", "page_start": 5, "page_end": 2}])
        with self.assertRaises(user_data.UserDataError):
            user_data.set_queue(self.mid, [{"kind": "text", "text": ""}])

    def test_pronunciation_book_overrides_global(self):
        g = user_data.add_pronunciation(None, "Kael", "Kay-ell")
        user_data.add_pronunciation(self.mid, "Kael", "Kah-el")
        eff = {p["term"]: p for p in user_data.pronunciations_for(self.mid)}
        self.assertEqual(eff["Kael"]["say_as"], "Kah-el")
        self.assertEqual(eff["Kael"]["scope"], "book")
        user_data.delete_global_pronunciation(g["id"])

    def test_invalid_id_rejected(self):
        with self.assertRaises(user_data.UserDataError):
            user_data.get_book("../../etc")

    def test_time_heartbeat_is_capped(self):
        st = user_data.add_reading_time(self.mid, 99999)
        self.assertEqual(st["seconds_read"], 600.0)


# ---------------------------------------------------------------------------
# Story intelligence (Gemini mocked)
# ---------------------------------------------------------------------------


class TestStoryIntel(unittest.TestCase):
    def setUp(self):
        self.mid = _make_manga(6, {n: f"Page {n} dialogue: we keep walking north." for n in range(1, 7)})
        self._key = settings_service.get().gemini_api_key

    def tearDown(self):
        settings_service.get().gemini_api_key = self._key
        _drop_manga(self.mid)
        shutil.rmtree(story_intel._story_dir(self.mid), ignore_errors=True)

    def test_boundary_uses_furthest_page(self):
        self.assertEqual(story_intel.reading_boundary(self.mid), 0)
        user_data.save_position(self.mid, {"page": 4, "client_ts": 1})
        self.assertEqual(story_intel.reading_boundary(self.mid), 4)

    def test_sanitize_drops_unread_pages(self):
        raw = {"events": [{"page": 2, "text": "They meet", "certainty": "confirmed"},
                          {"page": 9, "text": "Spoiler", "certainty": "confirmed"}],
               "characters": [{"name": "Kael", "pages": [1, 8], "certainty": "maybe"}]}
        clean = story_intel._sanitize_memory(raw, boundary=3)
        self.assertEqual([e["text"] for e in clean["events"]], ["They meet"])
        self.assertEqual(clean["characters"][0]["pages"], [1])
        self.assertEqual(clean["characters"][0]["certainty"], "uncertain")

    def test_memory_unavailable_without_key(self):
        settings_service.get().gemini_api_key = ""
        out = asyncio.run(story_intel.update_memory(self.mid, 6))
        self.assertFalse(out["available"])
        self.assertEqual(out["error_code"], "no_api_key")
        self.assertFalse(out["invented_content"])

    def test_memory_update_only_sends_read_pages(self):
        settings_service.get().gemini_api_key = "test-key-not-real"
        user_data.save_position(self.mid, {"page": 3, "client_ts": 1})
        prompts: list[str] = []

        def fake(prompt, temperature=0.2):
            prompts.append(prompt)
            return {"events": [{"page": 2, "text": "They walk north", "certainty": "confirmed"},
                               {"page": 5, "text": "LEAK", "certainty": "confirmed"}]}
        with mock.patch.object(story_intel, "_gen_json", side_effect=fake), \
             mock.patch("backend.story_service.GEMINI_AVAILABLE", True):
            out = asyncio.run(story_intel.update_memory(self.mid, 6))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["memory"]["covered_through_page"], 3)
        joined = "\n".join(prompts)
        self.assertIn("[Page 3]", joined)
        self.assertNotIn("[Page 4]", joined)
        self.assertEqual([e["text"] for e in out["memory"]["events"]], ["They walk north"])

    def test_recap_extractive_fallback_is_grounded(self):
        settings_service.get().gemini_api_key = ""
        user_data.save_position(self.mid, {"page": 2, "client_ts": 1})
        out = asyncio.run(story_intel.recap(self.mid, 6))
        self.assertTrue(out["ok"])
        self.assertEqual(out["source"], "extractive")
        self.assertIn("Page 2 dialogue", out["recap"])
        self.assertNotIn("Page 3", out["recap"])

    def test_summary_requires_reading_and_key(self):
        settings_service.get().gemini_api_key = ""
        out = asyncio.run(story_intel.summarize(self.mid, 6, "story_so_far"))
        self.assertEqual(out["error_code"], "nothing_read")
        user_data.save_position(self.mid, {"page": 2, "client_ts": 1})
        out = asyncio.run(story_intel.summarize(self.mid, 6, "story_so_far"))
        self.assertFalse(out["available"])
        with self.assertRaises(ValueError):
            asyncio.run(story_intel.summarize(self.mid, 6, "everything"))

    def test_quota_error_is_explained_without_invented_reset_time(self):
        settings_service.get().gemini_api_key = "test-key-not-real"
        user_data.save_position(self.mid, {"page": 2, "client_ts": 1})
        with mock.patch.object(story_intel, "_gen_json",
                               return_value={"error": "quota_or_rate_limit", "detail": "429"}), \
             mock.patch("backend.story_service.GEMINI_AVAILABLE", True):
            out = asyncio.run(story_intel.summarize(self.mid, 6, "story_so_far"))
        self.assertEqual(out["error_code"], "quota_or_rate_limit")
        self.assertNotRegex(out["error"], r"\d+\s*(minutes|hours|seconds)")

    def test_region_crop_and_local_ocr_text(self):
        settings_service.get().gemini_api_key = ""
        words = [OcrWord(text=w, confidence=90, left=10 + i * 40, top=20, width=35, height=20)
                 for i, w in enumerate("Hello there we keep walking north".split())]
        ocr_service._save_cache(OcrPageResult(page_number=1, text="Hello there we keep walking north",
                                              source="ocr", words=words), self.mid)
        region = {"x": 0.0, "y": 0.0, "w": 0.25, "h": 0.2}  # covers the first 2 words only
        out = asyncio.run(story_intel.narrate_region(self.mid, 1, region))
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["source"], "ocr")
        self.assertEqual(out["narration"], "Hello there")

    def test_region_ai_sends_only_crop(self):
        settings_service.get().gemini_api_key = "test-key-not-real"
        seen = {}

        def fake_narrate(**kw):
            seen.update(kw)
            return {"narration": "A hand reaches out.", "script": [{"speaker": None, "text": "A hand reaches out."}]}
        with mock.patch("backend.story_service._gemini_narrate_page", side_effect=lambda **kw: fake_narrate(**kw)), \
             mock.patch("backend.story_service.GEMINI_AVAILABLE", True), \
             mock.patch("backend.story_service._check_consent", return_value=True):
            out = asyncio.run(story_intel.narrate_region(self.mid, 1, {"x": 0.5, "y": 0.5, "w": 0.5, "h": 0.5}))
        self.assertEqual(out["source"], "ai")
        img = Image.open(io.BytesIO(seen["image_override"][0]))
        self.assertEqual(img.size, (200, 300))  # exactly the selected quarter
        self.assertIn("CROPPED REGION", seen["scope_note"])


# ---------------------------------------------------------------------------
# LAN
# ---------------------------------------------------------------------------


class TestLan(unittest.TestCase):
    def setUp(self):  # also after another module that left a pairing behind
        self.tearDown()

    def tearDown(self):
        lan.LAN_PATH.unlink(missing_ok=True)
        lan._failures.clear()

    def test_panel_knows_whether_a_phone_could_reach_the_app(self):
        # Switched on but not restarted: the web app is on 127.0.0.1 only and a
        # phone gets "connection refused". The panel must say so (30 Dec).
        import socket
        with socket.create_server(("127.0.0.1", 0)) as s:
            port = s.getsockname()[1]
            self.assertIs(lan.listening(port, ["127.0.0.1"]), True)
        self.assertIs(lan.listening(port, ["127.0.0.1"]), False)
        self.assertIsNone(lan.listening(port, []))
        lan.set_enabled(False)
        self.assertIsNone(lan.status(port)["listening"])  # off: nothing is tried
        lan.set_enabled(True)
        self.assertIsNone(lan.status()["listening"])  # not asked
        self.assertIn(lan.status(port)["listening"], (False, None))

    def test_status_never_tells_the_pin(self):
        pin = lan.set_enabled(True)["pin"]
        text = json.dumps(lan.status(5173))
        self.assertNotIn(pin, text)
        self.assertNotIn("hash", text)

    def test_xff_last_entry_is_trusted(self):
        self.assertEqual(lan.client_address("127.0.0.1", "127.0.0.1, 192.168.1.9"), "192.168.1.9")
        self.assertFalse(lan.is_local_request("127.0.0.1", "127.0.0.1, 192.168.1.9"))
        self.assertTrue(lan.is_local_request("127.0.0.1", None))
        self.assertFalse(lan.is_local_request("192.168.1.9", "127.0.0.1"))

    def test_remote_blocked_when_disabled(self):
        ok, status, _ = lan.check_request("GET", "/api/library", "127.0.0.1", "192.168.1.9", None)
        self.assertFalse(ok)
        self.assertEqual(status, 403)

    def test_pairing_flow_and_host_only(self):
        pin = lan.set_enabled(True)["pin"]
        self.assertEqual(len(pin), 8)
        ok, status, _ = lan.check_request("GET", "/api/library", "127.0.0.1", "10.0.0.5", None)
        self.assertEqual((ok, status), (False, 401))
        ok_pair, _, token = lan.pair(pin, "Pixel", "10.0.0.5")
        self.assertTrue(ok_pair)
        self.assertTrue(lan.check_request("GET", "/api/library", "127.0.0.1", "10.0.0.5", token)[0])
        self.assertFalse(lan.check_request("PUT", "/api/settings/gemini_api_key", "127.0.0.1", "10.0.0.5", token)[0])
        self.assertFalse(lan.check_request("POST", "/api/lan/enable", "127.0.0.1", "10.0.0.5", token)[0])
        lan.revoke_device(None)
        self.assertFalse(lan.check_request("GET", "/api/library", "127.0.0.1", "10.0.0.5", token)[0])
        self.assertNotIn(pin, lan.LAN_PATH.read_text())  # only a hash is stored

    def test_a_pairing_ends_after_its_time(self):
        """The browser drops its cookie after 180 days; a copied cookie must end, too."""
        pin = lan.set_enabled(True)["pin"]
        token = lan.pair(pin, "Pixel", "10.0.0.5")[2]
        inside = lambda: lan.check_request("GET", "/api/library", "127.0.0.1", "10.0.0.5", token)[:2]  # noqa: E731
        now = lan.time.time()
        with mock.patch.object(lan.time, "time", return_value=now + lan.PAIRING_SECONDS - 60):
            self.assertTrue(inside()[0])
        with mock.patch.object(lan.time, "time", return_value=now + lan.PAIRING_SECONDS + 60):
            self.assertEqual(inside(), (False, 401))
            self.assertTrue(lan.pair(pin, "Pixel", "10.0.0.5")[0])  # the PIN still pairs again
        self.assertTrue(inside()[0])

    def test_pin_rate_limit(self):
        lan.set_enabled(True)
        for _ in range(lan.MAX_FAILED_PAIRINGS):
            lan.pair("00000000", "x", "10.0.0.7")
        ok, msg, _ = lan.pair("00000000", "x", "10.0.0.7")
        self.assertFalse(ok)
        self.assertIn("Too many", msg)


# ---------------------------------------------------------------------------
# HTTP routes (TestClient)
# ---------------------------------------------------------------------------


class TestRoutes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        self.mid = _make_manga(4, {1: "Hello Kael.\nwww.scansite.com", 2: "We leave at dawn."})

    def tearDown(self):
        _drop_manga(self.mid)
        lan.LAN_PATH.unlink(missing_ok=True)

    def test_clean_endpoint(self):
        r = self.client.get(f"/api/library/{self.mid}/pages/1/clean")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["clean_text"], "Hello Kael.")
        r = self.client.post(f"/api/library/{self.mid}/pages/1/clean/override",
                             json={"line": "www.scansite.com", "action": "keep"})
        self.assertIn("scansite", r.json()["clean_text"])
        self.assertEqual(self.client.get(f"/api/library/{self.mid}/pages/9/clean").status_code, 400)

    def test_settings_echo_voice_engine_choice(self):
        # Regression: tts_engine/mithi_* were saved but missing from GET
        # /api/settings, so the chosen engine was lost on every reload.
        before = settings_service.get().tts_engine
        try:
            self.assertEqual(self.client.put("/api/settings/tts_engine", json={"key": "tts_engine", "value": "mithi"}).status_code, 200)
            s = self.client.get("/api/settings").json()
            self.assertEqual(s["tts_engine"], "mithi")
            for k in ("mithi_language", "mithi_voice", "mithi_gender_filter"):
                self.assertIn(k, s)
            self.assertNotIn("gemini_api_key", s)  # still never leaks the key
        finally:
            self.client.put("/api/settings/tts_engine", json={"key": "tts_engine", "value": before or "browser"})

    def test_library_favorite_rename_hide_restore(self):
        c = self.client
        orig = c.get(f"/api/library/{self.mid}").json()["title"]
        r = c.patch(f"/api/library/{self.mid}/flags", json={"favorite": True, "title": "My Copy"})
        self.assertEqual(r.status_code, 200)
        item = next(i for i in c.get("/api/library").json() if i["manga_id"] == self.mid)
        self.assertTrue(item["favorite"])
        self.assertEqual(item["title"], "My Copy")
        self.assertEqual(item["original_title"], orig)
        # Renamed title is used by the reader / story header too.
        self.assertEqual(c.get(f"/api/library/{self.mid}").json()["title"], "My Copy")
        # Hiding keeps the book (only visible with include_hidden) and deletes nothing.
        c.patch(f"/api/library/{self.mid}/flags", json={"hidden": True})
        self.assertNotIn(self.mid, [i["manga_id"] for i in c.get("/api/library").json()])
        self.assertIn(self.mid, [i["manga_id"] for i in c.get("/api/library?include_hidden=true").json()])
        self.assertEqual(c.get(f"/api/library/{self.mid}").status_code, 200)
        # Restore the original title; empty titles are rejected; unknown book 404.
        c.patch(f"/api/library/{self.mid}/flags", json={"clear_title": True, "hidden": False})
        self.assertEqual(c.get(f"/api/library/{self.mid}").json()["title"], orig)
        self.assertEqual(c.patch(f"/api/library/{self.mid}/flags", json={"title": "   "}).status_code, 400)
        self.assertEqual(c.patch("/api/library/doesnotexist/flags", json={"favorite": True}).status_code, 404)

    def test_stats_and_history_from_real_events(self):
        c = self.client
        r = c.put(f"/api/userdata/{self.mid}/position", json={"page": 3, "client_ts": 1})
        self.assertEqual(r.status_code, 200)
        c.post(f"/api/userdata/{self.mid}/time", json={"seconds": 30, "new_session": True})
        c.post(f"/api/userdata/{self.mid}/time", json={"seconds": 45, "narration": True})
        c.post(f"/api/userdata/{self.mid}/time", json={"seconds": 99999})  # capped at 600
        book = next(b for b in c.get("/api/stats").json()["books"] if b["manga_id"] == self.mid)
        self.assertEqual(book["furthest_page"], 3)
        self.assertEqual(book["seconds_read"], 630)
        self.assertEqual(book["narration_seconds"], 45)
        self.assertEqual(book["sessions"], 1)
        self.assertEqual(book["pages_viewed"], 1)
        hist = c.get("/api/history?limit=5").json()
        self.assertEqual(hist[0]["manga_id"], self.mid)
        self.assertEqual(hist[0]["page"], 3)
        # Deleting the book removes it from history (no orphan entries).
        _drop_manga(self.mid)
        user_data.forget_history(self.mid)
        self.assertNotIn(self.mid, [h["manga_id"] for h in c.get("/api/history").json()])
        self.mid = _make_manga(4, {1: "Hello Kael."})

    def test_speech_text_for_queue(self):
        r = self.client.post(f"/api/story/intel/{self.mid}/speech-text", json={"pages": [2, 1, 3], "lang": "en"})
        self.assertEqual(r.status_code, 200)
        pages = r.json()["pages"]
        self.assertEqual([p["page"] for p in pages], [2, 1, 3])  # requested order kept
        self.assertIn("We leave at dawn", pages[0]["text"])
        self.assertIn("Hello Kael", pages[1]["text"])
        self.assertNotIn("scansite", pages[1]["text"])  # cleaned
        self.assertEqual(pages[2]["source"], "none")  # reported, not skipped
        self.assertEqual(self.client.post(f"/api/story/intel/{self.mid}/speech-text", json={"pages": [9]}).status_code, 400)
        self.assertEqual(self.client.post(f"/api/story/intel/{self.mid}/speech-text", json={"pages": []}).status_code, 400)

    def test_position_bookmark_queue_routes(self):
        r = self.client.put(f"/api/userdata/{self.mid}/position", json={"page": 3, "client_ts": 5})
        self.assertTrue(r.json()["accepted"])
        legacy = self.client.get(f"/api/progress/{self.mid}").json()
        self.assertEqual(legacy["page_number"], 3)
        r = self.client.put(f"/api/userdata/{self.mid}/position", json={"page": 1, "client_ts": 1})
        self.assertFalse(r.json()["accepted"])
        r = self.client.post(f"/api/userdata/{self.mid}/bookmarks", json={"page": 2, "label": "x"})
        self.assertEqual(r.status_code, 201)
        r = self.client.post(f"/api/userdata/{self.mid}/bookmarks", json={"page": 99})
        self.assertEqual(r.status_code, 400)
        r = self.client.put(f"/api/userdata/{self.mid}/queue",
                            json={"items": [{"kind": "range", "page_start": 1, "page_end": 9}]})
        self.assertEqual(r.status_code, 400)

    def test_hide_and_favorite(self):
        self.client.patch(f"/api/library/{self.mid}/flags", json={"hidden": True, "favorite": True,
                                                                   "title": "My Title"})
        ids = [m["manga_id"] for m in self.client.get("/api/library").json()]
        self.assertNotIn(self.mid, ids)
        items = {m["manga_id"]: m for m in self.client.get("/api/library?include_hidden=true").json()}
        self.assertEqual(items[self.mid]["title"], "My Title")
        self.assertTrue(items[self.mid]["favorite"])
        # files are still there after "remove from library"
        self.assertTrue((_manga_dir(self.mid) / "pages").is_dir())
        impact = self.client.get(f"/api/library/{self.mid}/deletion-impact").json()
        self.assertIn("ocr_pages_cached", impact)

    def test_permanent_delete_cascades_userdata(self):
        self.client.post(f"/api/userdata/{self.mid}/notes", json={"page": 1, "text": "n"})
        self.assertEqual(self.client.delete(f"/api/library/{self.mid}").status_code, 204)
        self.assertFalse(user_data._book_path(self.mid).exists())

    def test_lan_guard_on_routes(self):
        remote = {"X-Forwarded-For": "192.168.0.44"}
        self.assertEqual(self.client.get("/api/library", headers=remote).status_code, 403)
        self.assertEqual(self.client.get("/api/health", headers=remote).status_code, 200)
        pin = self.client.post("/api/lan/enable", json={"enabled": True}).json()["pin"]
        self.assertEqual(self.client.post("/api/lan/enable", json={"enabled": False}, headers=remote).status_code, 401)
        remote_client = TestClient(app)
        r = remote_client.post("/api/lan/pair", json={"pin": pin, "name": "iPhone"}, headers=remote)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(remote_client.get("/api/library", headers=remote).status_code, 200)
        r = remote_client.put("/api/settings/gemini_api_key", json={"value": "x"}, headers=remote)
        self.assertEqual(r.status_code, 403)

    def test_backup_export_has_no_keys_and_import_merges(self):
        self.client.post(f"/api/userdata/{self.mid}/notes", json={"page": 2, "text": "keep me"})
        self.client.put(f"/api/userdata/{self.mid}/position", json={"page": 3, "client_ts": 100})
        r = self.client.get("/api/backup/export")
        self.assertEqual(r.status_code, 200)
        raw = r.text
        self.assertNotIn("gemini_api_key", raw)
        self.assertNotIn("analysis_cache", raw)
        doc = r.json()
        self.assertFalse(doc["contains_api_keys"])
        # Newer local data must survive an older backup.
        self.client.put(f"/api/userdata/{self.mid}/position", json={"page": 4, "client_ts": 200})
        dry = self.client.post("/api/backup/import?dry_run=true", content=json.dumps(doc)).json()
        self.assertTrue(dry["dry_run"])
        user_data.delete_item(self.mid, "notes", user_data.get_book(self.mid)["notes"][0]["id"])
        rep = self.client.post("/api/backup/import?dry_run=false", content=json.dumps(doc)).json()
        self.assertEqual(rep["books"][self.mid]["notes"], 1)
        self.assertNotIn("position", rep["books"][self.mid])
        self.assertEqual(user_data.get_book(self.mid)["position"]["page"], 4)
        self.assertIsNotNone(rep["snapshot"])
        bad = dict(doc, format="other")
        self.assertEqual(self.client.post("/api/backup/import?dry_run=false",
                                          content=json.dumps(bad)).status_code, 400)

    def test_styles_and_text_narration(self):
        self.assertIn("suspenseful", self.client.get("/api/story/styles").json()["styles"])
        r = self.client.post("/api/story/narrate-text",
                             json={"text": "Chapter text here.\nRead more at novelsite.com"})
        self.assertEqual(r.json()["narration"], "Chapter text here.")


# ---------------------------------------------------------------------------
# Credentials
# ---------------------------------------------------------------------------


class TestCredentials(unittest.TestCase):
    def test_env_fallback_is_app_specific(self):
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": "generic"}, clear=False):
            os.environ.pop("MANGAVERSE_GEMINI_API_KEY", None)
            self.assertIsNone(secure_store.env_secret("gemini_api_key"))
        with mock.patch.dict(os.environ, {"MANGAVERSE_GEMINI_API_KEY": "abc"}):
            self.assertEqual(secure_store.env_secret("gemini_api_key"), "abc")

    def test_backend_name_reported(self):
        self.assertIn(secure_store.backend_name(), ("windows-dpapi", "os-keyring", "none"))


# ---------------------------------------------------------------------------
# TTS provider registry
# ---------------------------------------------------------------------------


class TestTtsProviders(unittest.TestCase):
    def test_registry_is_honest_and_never_paid(self):
        from backend import tts_providers
        provs = {p["id"]: p for p in tts_providers.list_providers()}
        self.assertTrue(provs["browser"]["available"])
        self.assertTrue(provs["browser"]["default"])
        for p in provs.values():
            self.assertNotEqual(p.get("cost"), "paid")
            if not p.get("available") and p["id"] != "browser":
                self.assertTrue(p.get("reasons"), f"{p['id']} unavailable without a reason")
        self.assertFalse(provs["mithi"]["controls"]["pitch"])

    def test_unavailable_falls_back_to_browser_only(self):
        from backend import tts_providers
        r = tts_providers.resolve_choice("piper")
        self.assertEqual(r["provider"], "browser")
        self.assertTrue(r["fallback"])
        self.assertEqual(tts_providers.resolve_choice("nonexistent")["provider"], "browser")

    def test_routes(self):
        c = TestClient(app)
        ids = [p["id"] for p in c.get("/api/tts/providers").json()["providers"]]
        self.assertEqual(ids[:2], ["browser", "mithi"])
        self.assertEqual(c.get("/api/tts/providers/zzz").status_code, 404)
        self.assertEqual(c.post("/api/tts/resolve", json={"provider": "browser"}).json()["provider"], "browser")


# ---------------------------------------------------------------------------
# Storytelling language (owner preference: human storyteller; Hindi = Hinglish)
# ---------------------------------------------------------------------------


class TestStorytellingLanguage(unittest.TestCase):
    def _captured_prompt(self, lang):
        from backend import story_service as ss
        seen = {}

        def fake_json(**kw):
            seen.update(kw)
            return {"narration": "x", "script": [], "dialogue": [], "summary": "s"}
        key = settings_service.get().gemini_api_key
        settings_service.get().gemini_api_key = "test-key-not-real"
        try:
            with mock.patch.object(ss, "_gemini_generate_json", side_effect=fake_json), \
                 mock.patch.object(ss, "GEMINI_AVAILABLE", True), \
                 mock.patch.object(ss, "_check_consent", return_value=True):
                ss._gemini_narrate_page(manga_id="m", page_number=1, ocr_text="Hi", lang=lang,
                                        image_override=(b"img", "image/png"))
        finally:
            settings_service.get().gemini_api_key = key
        return seen["prompt"]

    def test_hindi_mode_asks_for_hinglish_and_human_voice(self):
        prompt = self._captured_prompt("hi")
        self.assertIn("HINGLISH", prompt)
        self.assertIn("human storyteller", prompt)
        self.assertIn("never add events", prompt)
        self.assertNotIn("Write the narration and dialogue in Hindi (Devanagari script)", prompt)

    def test_english_mode_is_english_with_human_voice(self):
        prompt = self._captured_prompt("en")
        self.assertNotIn("HINGLISH", prompt)
        self.assertIn("natural spoken English", prompt)
        self.assertIn("human storyteller", prompt)

    def test_language_scope(self):
        from backend import story_service as ss
        self.assertEqual(set(ss.SUPPORTED_LANGUAGES), {"hi", "en", "ja", "zh", "es", "ko"})
        self.assertIn("Korean", ss.language_instruction("ko-KR"))
        self.assertIn("Japanese", ss.language_instruction("ja"))
        self.assertIn("Simplified", ss.language_instruction("zh"))
        self.assertIn("Spanish", ss.language_instruction("es"))
        self.assertIn("HINGLISH", ss.language_instruction("hi-IN"))
        self.assertEqual(ss.language_instruction("fr"), ss.ENGLISH_INSTRUCTION)

    def test_language_setting_is_validated(self):
        from fastapi.testclient import TestClient
        from backend.main import app
        c = TestClient(app)
        before = settings_service.get().response_language
        try:
            self.assertEqual(c.put("/api/settings/response_language", json={"key": "response_language", "value": "fr"}).status_code, 400)
            self.assertEqual(c.put("/api/settings/response_language", json={"key": "response_language", "value": "ja"}).status_code, 200)
        finally:
            c.put("/api/settings/response_language", json={"key": "response_language", "value": before or "en"})

    def test_script_parts_keep_only_valid_kind_and_tone(self):
        from backend import story_service as ss
        out = ss._clean_script([
            {"speaker": None, "text": "The door opens.", "tone": "tense"},
            {"speaker": "Kael", "text": "Who?", "kind": "dialogue", "tone": "TERRIFIED"},
            {"speaker": "narrator", "text": "Silence.", "kind": "weird"},
            {"speaker": "Mira", "text": "  "},
        ])
        self.assertEqual([p["text"] for p in out], ["The door opens.", "Who?", "Silence."])
        self.assertEqual(out[0], {"speaker": None, "text": "The door opens.", "kind": "narration", "tone": "tense"})
        self.assertEqual(out[1]["tone"], "neutral")  # unknown tone rejected
        self.assertEqual(out[2]["kind"], "narration")

    def test_new_styles_exist_and_never_allow_invention(self):
        from backend import story_service as ss
        from backend import user_data as ud
        for st in ("horror", "romance", "action", "sad", "suspenseful", "comedy", "emotional"):
            self.assertIn(st, ss.NARRATION_STYLES)
            self.assertIn(st, ud.STORY_STYLES)
            self.assertIn("never change, add or remove story facts", ss.style_instruction(st))

    def test_intel_prompts_follow_language(self):
        self.assertIn("HINGLISH", story_intel._lang_note("hi"))
        self.assertNotIn("human storyteller", story_intel._lang_note("hi"))
        self.assertIn("human storyteller", story_intel._lang_note("hi", storyteller=True))


if __name__ == "__main__":
    unittest.main()
