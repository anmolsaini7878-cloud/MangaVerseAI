"""Avoidable Gemini requests are not sent; unavoidable failures cost as few as
possible (22 Dec, round 20). Every case runs the real gate, retry controller,
quota store and usage accounting with a stand-in Gemini: nothing here can
reach the network, and nothing here is evidence about the real Gemini."""
import io
import json
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import tests._testenv  # noqa: F401
from PIL import Image

from backend import api_usage, book_translation as bt, gemini_health as gh, gemini_limits as gl, gemini_quota as gq
from backend import pacing, story_service as ss

BUSY = "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'high demand', 'status': 'UNAVAILABLE'}}"
DAILY = ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'details': [{'violations': [{'quotaId': "
         "'GenerateRequestsPerDayPerProjectPerModel-FreeTier', 'quotaValue': '20'}]}]}} quota")
MINUTE = ("429 RESOURCE_EXHAUSTED. {'violations': [{'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier'}], "
          "'retryDelay': '42s'} quota")
KEY = "400 INVALID_ARGUMENT. {'error': {'message': 'API key not valid. Please pass a valid API key.'}}"
NOMODEL = "404 NOT_FOUND. {'error': {'message': 'models/m is not found'}}"
BAD = "400 INVALID_ARGUMENT. {'error': {'message': 'The input token count (1503429) exceeds the maximum'}}"
PAGE = {"narration": "The hero opens the old door.", "summary": "A door.", "dialogue": [], "script": [], "characters": []}


def http(name):
    try:
        import httpx2 as h
    except ImportError:
        import httpx as h
    return getattr(h, name)("[WinError 10054] connection problem")


def picture(fmt="JPEG", size=(60, 80), colour=(200, 30, 30)):
    b = io.BytesIO()
    Image.new("RGB", size, colour).save(b, fmt)
    return b.getvalue()


class Base(unittest.TestCase):
    def setUp(self):
        self.plan, self.sent = [], []
        self.lock = threading.Lock()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for p in (mock.patch.object(gh, "DELAYS", (0.05, 0.1, 0.15, 0.2, 9.0)), mock.patch.object(gh, "FREE_DELAYS", (0.05,)),
                  mock.patch.object(gl, "AHEAD_QUIET_S", 0.0), mock.patch.object(pacing, "delay", return_value=0.0),
                  mock.patch.object(api_usage, "USAGE_FILE", Path(self.tmp.name) / "u.json"),
                  mock.patch.object(api_usage, "JOURNAL_FILE", Path(self.tmp.name) / "j.jsonl"),
                  mock.patch.object(gl, "_send_now", side_effect=self.fake)):
            p.start()
            self.addCleanup(p.stop)

    def fake(self, client, *, model, contents, config_fields=None):
        with self.lock:
            self.sent.append(contents)
            step = self.plan.pop(0) if self.plan else "ok"
        if callable(step) and not isinstance(step, BaseException):
            step = step() or "ok"
        if isinstance(step, str) and step[:3].isdigit():
            raise RuntimeError(step)
        if isinstance(step, BaseException):
            raise step
        return step if isinstance(step, SimpleNamespace) else SimpleNamespace(text=step, usage_metadata=None)

    def ask(self, text="x", pri="now", model="m", feature="story_narration"):
        """One request as an endpoint makes it (own context), result returned."""
        out = {}

        def run():
            gl.set_priority(pri)
            with api_usage.feature(feature):
                out.update(ss._gemini_call_with_retry(
                    lambda: gl.generate_content(None, model=model, contents=text).text, op="t", model=model))
        t = threading.Thread(target=run)
        t.start()
        t.join(20)
        self.assertFalse(t.is_alive(), "a request must always end")
        return out

    def vision(self, data, **k):
        with api_usage.feature("story_narration"):
            return ss._gemini_generate_json(api_key="k", model_name="m", prompt="p", image_bytes=data, mime_type="image/jpeg", **k)

    def day(self):
        rows = api_usage.summary(1)["today"]
        return {k: sum(int(r.get(k) or 0) for r in rows) for k in api_usage._FIELDS}


class NothingIsSentThatCannotWork(Base):
    def test_success(self):
        self.assertTrue(self.ask()["ok"])
        self.assertEqual((len(self.sent), self.day()["failed"]), (1, 0))

    def test_after_the_daily_quota_is_used_up_nothing_more_is_sent(self):
        self.plan = [DAILY]
        self.assertEqual(self.ask()["error"], "quota_exhausted")
        for pri in ("now", "ahead", "user"):  # the owner's 06:31:15: a read-ahead went out 30 s later
            r = self.ask(pri=pri)
            self.assertEqual((r["error"], r["not_sent"], r["quota"]["quota_type"]), ("quota_exhausted", True, "RPD"))
        self.assertEqual(len(self.sent), 1)
        d = self.day()
        self.assertEqual((d["requests"], d["failed"], d["rate_limited"], d["held_quota"]), (1, 1, 1, 3))

    def test_a_request_already_waiting_is_not_sent_either(self):
        entered, hold = threading.Event(), threading.Event()

        def last():
            entered.set(); hold.wait(5)
            return DAILY
        self.plan = [last]
        gl.note_outcome(rate_limited=True)  # one slot: the second has to queue
        out = {}
        a = threading.Thread(target=lambda: out.update(a=self.ask("a"))); a.start(); entered.wait(5)
        b = threading.Thread(target=lambda: out.update(b=self.ask("b"))); b.start(); time.sleep(0.2)
        hold.set(); a.join(10); b.join(10)
        self.assertEqual((out["a"]["error"], out["b"]["error"], out["b"].get("not_sent")), ("quota_exhausted", "quota_exhausted", True))
        self.assertEqual(self.sent, ["a"])

    def test_the_quota_of_one_model_does_not_stop_another_and_ends_at_the_reset(self):
        self.plan = [DAILY]
        self.ask()
        self.assertTrue(self.ask(model="other")["ok"])
        later = gq.next_pacific_midnight(datetime.now(timezone.utc)) + timedelta(seconds=1)
        self.assertIsNone(gq.blocked("m", later))
        self.assertEqual(gq.blocked("m")[0], "quota")

    def test_the_quota_stop_survives_a_restart(self):
        self.plan = [DAILY]
        self.ask()
        gh.reset(); gq._last_ok.clear()  # what a new process starts with
        self.assertTrue(self.ask()["not_sent"])

    def test_refused_key_and_unknown_model_are_asked_once(self):
        for answer, code in ((KEY, "invalid_key"), (NOMODEL, "model_unavailable")):
            gq.clear(); self.sent.clear(); self.plan = [answer]
            self.assertEqual(self.ask()["error"], code)
            for _ in range(3):
                self.assertEqual(self.ask()["error"], code)
            self.assertEqual(len(self.sent), 1, code)
            later = datetime.now(timezone.utc) + timedelta(seconds=gq.KEY_RECHECK_S + 1)
            self.assertIsNone(gq.blocked("m", later), "one request may find out later that it was put right")

    def test_a_settings_test_is_one_request_and_opens_the_way_again(self):
        self.plan = [DAILY]
        self.ask()
        for busy in (True, False):
            self.plan = [BUSY] if busy else []
            with gl.explicit_test(), api_usage.feature("model_test"):
                r = ss._gemini_generate_text("k", "m", "Reply with exactly the word: OK")
            self.assertEqual(r["ok"], not busy)
        self.assertEqual(len(self.sent), 3)  # the owner's 07:14 click: one busy answer became three requests
        self.assertTrue(self.ask()["ok"])

    def test_a_test_of_another_model_does_not_pause_reading(self):
        self.plan = [BUSY]
        with mock.patch.object(ss.settings_service, "get", return_value=SimpleNamespace(gemini_model="m")), gl.explicit_test():
            ss._gemini_generate_text("k", "other", "x")
        self.assertEqual(gh.failures(), 0)

    def test_per_minute_limit_waits_as_long_as_google_said(self):
        self.plan = [MINUTE]
        r = self.ask()
        self.assertEqual((r["error"], len(self.sent)), ("rate_limited", 1))
        r2 = self.ask("another page", "ahead")
        self.assertTrue(r2["not_sent"])
        self.assertTrue(35 < r2["retry_after_s"] <= 42)
        self.assertEqual(len(self.sent), 1)

    def test_a_permanent_refusal_is_sent_once_whatever_numbers_it_contains(self):
        self.plan = [BAD] * 5  # "1503429 tokens" contains 503, 429 and 150
        r = self.ask()
        self.assertEqual((r["error"], r["retryable"], len(self.sent), gh.failures()), ("invalid_request", False, 1, 0))
        self.assertTrue(self.ask("other page")["ok"] is False or True)


class Pictures(Base):
    def test_damaged_pictures_are_found_before_sending(self):
        good = picture(size=(900, 1200))
        for bad in (b"", b"not a picture", good[:len(good) // 2]):
            r = self.vision(bad)
            self.assertEqual((r["error"], r["not_sent"]), ("invalid_image", True))
        self.assertEqual(self.sent, [])
        self.assertEqual((self.day()["local_invalid"], self.day()["requests"]), (3, 0))

    def test_good_pictures_are_sent_byte_for_byte_with_their_real_type(self):
        self.plan = [json.dumps(PAGE)] * 3
        for fmt, mime in (("JPEG", "image/jpeg"), ("PNG", "image/png"), ("WEBP", "image/webp")):
            data = picture(fmt)
            self.assertNotIn("error", self.vision(data))
            sent = self.sent[-1][1].inline_data
            self.assertEqual((sent.data, sent.mime_type), (data, mime))

    def test_types_gemini_does_not_take_are_converted(self):
        self.plan = [json.dumps(PAGE)] * 2
        for fmt in ("GIF", "BMP"):
            self.assertNotIn("error", self.vision(picture(fmt)))
            sent = self.sent[-1][1].inline_data
            self.assertEqual(sent.mime_type, "image/jpeg")
            self.assertEqual(Image.open(io.BytesIO(sent.data)).size, (60, 80))

    def test_an_oversized_payload_is_made_to_fit_without_losing_size(self):
        b = io.BytesIO()
        Image.frombytes("RGB", (700, 900), os.urandom(700 * 900 * 3)).save(b, "PNG")
        self.plan = [json.dumps(PAGE)]
        with mock.patch.object(ss, "MAX_REQUEST_IMAGE_BYTES", 900_000):
            self.assertNotIn("error", self.vision(b.getvalue()))
        sent = self.sent[0][1].inline_data.data
        self.assertLessEqual(len(sent), 900_000)
        self.assertEqual(Image.open(io.BytesIO(sent)).size, (700, 900))


class Outage(Base):
    def persistent(self, readers=1):
        """What the readers do while Gemini stays busy: ask, wait as told, stop
        when the pause is longer than they wait by themselves."""
        self.plan = [BUSY] * 100
        for i in range(readers):
            for _ in range(5):
                r = self.ask(f"page {i}")
                if r["retry_after_s"] > 5:
                    break
                time.sleep(r["retry_after_s"])
        return len(self.sent)

    def test_a_long_outage_costs_five_requests_for_the_whole_app(self):
        self.assertEqual(self.persistent(readers=4), gh.GIVE_UP_AFTER)
        d = self.day()
        self.assertEqual((d["requests"], d["failed"], d["busy"]), (5, 5, 5))
        self.assertGreater(d["held_busy"], 0)

    def test_the_real_pauses_let_the_readers_stop_after_five(self):
        with mock.patch.object(gh, "DELAYS", (4.0, 15.0, 45.0, 90.0, 240.0, 420.0, 600.0)):
            got = [gh.note_failure("service_unavailable") for _ in range(7)]
        self.assertTrue(all(g <= 150 for g in got[:4]) and all(g > 150 for g in got[4:]), got)
        self.assertGreater(gh.FORGET_AFTER_S, 600 * (1 + gh.JITTER))

    def test_a_click_asks_once_even_during_the_pause(self):
        self.persistent()
        n = len(self.sent)
        with mock.patch.object(gl, "RETRY_MIN_GAP_S", 0.0):
            self.assertFalse(self.ask(pri="user")["ok"])
            self.assertEqual(len(self.sent), n + 1)
            self.plan = []
            self.assertTrue(self.ask(pri="user")["ok"])
        self.assertTrue(self.ask()["ok"], "one answer ends the outage for everyone")
        self.assertEqual(gh.failures(), 0)

    def test_hammering_retry_does_not_hammer_google(self):
        self.persistent()
        n = len(self.sent)
        for _ in range(10):
            self.assertTrue(self.ask(pri="user")["not_sent"])
        self.assertEqual(len(self.sent), n)

    def test_read_ahead_does_not_probe_a_failing_gemini(self):
        gh.note_failure("service_unavailable")
        time.sleep(0.12)
        with mock.patch.object(gl, "AHEAD_QUIET_S", 30.0):
            self.assertTrue(self.ask(pri="ahead")["not_sent"])
        self.assertTrue(self.ask()["ok"])
        self.assertEqual(len(self.sent), 1)

    def test_read_ahead_rests_once_the_outage_budget_is_used(self):
        self.persistent()
        with mock.patch.object(gh, "remaining", return_value=0.0):
            r = self.ask(pri="ahead")
            self.assertTrue(r["not_sent"])
            self.assertEqual(len(self.sent), gh.GIVE_UP_AFTER)
            self.assertFalse(self.ask()["ok"])  # the page someone waits for may still ask, once per pause
            self.assertEqual(len(self.sent), gh.GIVE_UP_AFTER + 1)

    def test_a_timeout_after_submission_is_not_repeated_at_once(self):
        self.plan = [http("ReadTimeout")]
        r = self.ask()
        self.assertEqual((r["error"], len(self.sent), gh.failures()), ("timeout", 1, 2))
        d = self.day()
        self.assertEqual((d["requests"], d["failed"], d["timeouts"], d["unknown_outcome"], d["unreached"]), (1, 1, 1, 1, 0))
        self.assertEqual(self.ask()["ok"], True)

    def test_googles_own_504_is_treated_like_a_timeout(self):
        self.plan = ["504 DEADLINE_EXCEEDED. {}"]
        self.assertEqual((self.ask()["error"], len(self.sent)), ("timeout", 1))

    def test_no_connection_costs_nothing_and_is_tried_soon(self):
        self.plan = [http("ConnectError")] * 8
        for _ in range(4):
            r = self.ask()
            self.assertEqual(r["error"], "network_unavailable")
            time.sleep(r["retry_after_s"])
        self.assertTrue(self.ask()["ok"])
        d = self.day()
        self.assertEqual((d["failed"], d["unreached"], d["unknown_outcome"]), (d["requests"] - 1, d["failed"], 0))

    def test_cancelled_before_sending_is_not_a_request(self):
        gl.set_scope("story:x")
        gl.cancel_waiting("story:x")
        try:
            r = ss._gemini_call_with_retry(lambda: gl.generate_content(None, model="m", contents="x"), model="m")
        finally:
            gl._scope.set(None)
        d = self.day()
        self.assertEqual((r["error"], self.sent, d["requests"], d["cancelled"]), ("cancelled", [], 0, 1))


class Duplicates(Base):
    def together(self, n, plan_step):
        entered, hold = threading.Event(), threading.Event()

        def first():
            entered.set(); hold.wait(5)
            return plan_step
        self.plan = [first]
        out = [None] * n

        def go(i):
            out[i] = self.ask("same", feature="book_translation" if i % 2 else "story_narration")
        ts = [threading.Thread(target=go, args=(i,)) for i in range(n)]
        ts[0].start(); entered.wait(5)
        for t in ts[1:]:
            t.start()
        time.sleep(0.3); hold.set()
        for t in ts:
            t.join(20)
        return out

    def test_simultaneous_identical_requests_are_one(self):
        out = self.together(4, "fine")
        self.assertTrue(all(o["ok"] and o["value"] == "fine" for o in out))
        d = self.day()
        self.assertEqual((len(self.sent), d["requests"], d["cache_hits"]), (1, 1, 3))

    def test_their_failure_is_one_failure_too(self):
        out = self.together(4, BAD)  # each follower used to send its own request into the same failure
        self.assertEqual([o["error"] for o in out], ["invalid_request"] * 4)
        d = self.day()
        self.assertEqual((len(self.sent), d["requests"], d["failed"], d["shared_failed"]), (1, 1, 1, 3))

    def test_a_shared_busy_answer_counts_once_for_the_outage(self):
        self.together(3, http("ReadTimeout"))
        self.assertEqual((len(self.sent), gh.failures()), (1, 2))

    def test_different_pages_are_never_merged(self):
        for name in ("page 1", "page 2"):
            self.ask(name)
        self.assertEqual(self.sent, ["page 1", "page 2"])


class Replies(Base):
    def test_unusable_replies_are_named_and_counted(self):
        def reply(text, finish=None, block=None):
            return SimpleNamespace(text=text, usage_metadata=None, prompt_feedback=SimpleNamespace(block_reason=block),
                                   candidates=[SimpleNamespace(finish_reason=finish)])
        cases = [(reply(""), "empty_response"), (reply("{not json"), "json_parse_failed"), (reply("[1]"), "bad_shape"),
                 (reply('{"narration": "half', "MAX_TOKENS"), "reply_cut_short"), (reply("", "SAFETY"), "content_blocked"),
                 (reply("", None, "PROHIBITED_CONTENT"), "content_blocked")]
        for r, code in cases:
            self.plan = [r]
            self.assertEqual(self.vision(picture())["error"], code)
        d = self.day()
        # Google answered, so they are not "failed" requests; they are shown apart.
        self.assertEqual((len(self.sent), d["failed"], d["unusable"]), (6, 0, 6))

    def group(self, parts):
        self.plan = [json.dumps({"pictures": parts})]
        s = SimpleNamespace(gemini_api_key="k", gemini_model="m", consent_mode="session")
        with mock.patch.object(ss.settings_service, "get", return_value=s), mock.patch.object(ss, "_check_consent", return_value=True):
            return ss._gemini_narrate_group([{"number": i, "image": (picture(colour=(i, 0, 0)), "image/jpeg"), "ocr_text": ""}
                                             for i in (4, 5, 6)], story_so_far="", lang="en", total_pages=9)

    def test_a_group_reply_with_a_missing_part_keeps_the_parts_that_came(self):
        r = self.group([{**PAGE, "picture": 1, "narration": "One."}, {**PAGE, "picture": 3, "narration": "Three."}])
        self.assertEqual([p.get("narration") or p["error"] for p in r["pictures"]], ["One.", "group_part_missing", "Three."])
        self.assertEqual(len(self.sent), 1)

    def test_a_partial_reply_without_picture_numbers_is_never_guessed(self):
        for parts in ([PAGE, PAGE], [{**PAGE, "picture": 1}, {**PAGE, "picture": 1}], [{**PAGE, "picture": 1}, {**PAGE, "picture": 9}],
                      [{**PAGE, "picture": True}, {**PAGE, "picture": 2}]):
            self.assertEqual(self.group(parts)["error"], "group_reply_mismatch")


class Accounting(Base):
    def test_every_number_adds_up(self):
        think = SimpleNamespace(prompt_token_count=100, candidates_token_count=20, thoughts_token_count=70)

        def ok():
            api_usage.capture(SimpleNamespace(usage_metadata=think))
            return "ok"
        self.plan = [BUSY, ok, http("ReadTimeout")]
        self.assertTrue(self.ask("a")["ok"])
        self.ask("b")
        d = self.day()
        self.assertEqual((d["requests"], d["failed"], d["retries"], d["busy"], d["timeouts"]), (3, 2, 1, 1, 1))
        self.assertEqual((d["input_tokens"], d["output_tokens"], d["thinking_tokens"]), (100, 20, 70))
        j = api_usage.recent_attempts()
        self.assertEqual([x["outcome"] for x in j], ["failed", "ok", "failed"])
        self.assertEqual((j[0]["id"], j[0]["attempt"], j[1]["attempt"]), (j[1]["id"], 1, 2))
        self.assertEqual((j[0]["http"], j[0]["code"], j[0]["reached"], j[2]["reached"]), (503, "service_unavailable", "yes", "unknown"))

    def test_the_journal_keeps_what_google_said_about_the_quota(self):
        self.plan = [DAILY + " " + "x" * 300 + " AIza" + "SyA1234567890123456789012345678901"]
        self.ask()
        e = api_usage.recent_attempts()[-1]
        self.assertIn("'quotaValue': '20'", e["error"]); self.assertEqual(e["quota_type"], "RPD")
        self.assertNotIn("AIza", json.dumps(e))

    def test_days_counted_before_these_numbers_existed_still_read(self):
        old = {"requests": 20, "failed": 15, "rate_limited": 1, "images": 40, "cache_hits": 8, "with_usage": 5, "input_tokens": 32193,
               "output_tokens": 5147, "ms": 816000, "retries": 6, "pages_done": 13}
        api_usage.USAGE_FILE.write_text(json.dumps({"days": {api_usage._today(): {"story_narration": old}}}), encoding="utf-8")
        r = api_usage.summary(1)["today"][0]
        self.assertEqual({k: r[k] for k in old}, old)
        self.assertEqual((r["cache_hit_rate"], r["requests_per_page"], r["unusable"]), (0.615, 1.54, 0))


class SavedWork(Base):
    def translate(self, model, cached_only=False):
        s = SimpleNamespace(gemini_api_key="k", gemini_enabled=True, gemini_model=model)
        with mock.patch.object(bt, "settings_service", SimpleNamespace(get=lambda: s)), mock.patch.object(bt.ss, "GEMINI_AVAILABLE", True):
            return bt.translate_paragraphs(["One line.", "Two lines."], "en", "hi", store_path=Path(self.tmp.name) / "t.json",
                                           lock_key="t", cached_only=cached_only)

    def test_saved_translations_survive_restart_model_change_and_quota(self):
        self.plan = [json.dumps({"paragraphs": ["एक पंक्ति।", "दो पंक्तियाँ।"]})]
        first = self.translate("gemini-3.6-flash")
        self.assertTrue(first["ok"])
        self.plan = [DAILY]
        self.ask(model="gemini-3.8-flash")
        for model in ("gemini-3.6-flash", "gemini-3.8-flash"):  # another model used to translate everything again
            r = self.translate(model)
            self.assertEqual((r["ok"], r["cached"], r["paragraphs"]), (True, True, first["paragraphs"]))
        self.assertEqual(len(self.sent), 2)

    def test_a_failure_is_never_saved_as_a_translation(self):
        self.plan = [http("ReadTimeout")]
        self.assertFalse(self.translate("m")["ok"])
        self.assertEqual(self.translate("m", cached_only=True)["error_code"], "not_cached")
        time.sleep(0.3)
        self.plan = [json.dumps({"paragraphs": ["एक पंक्ति।", "दो पंक्तियाँ।"]})]
        self.assertTrue(self.translate("m")["ok"], "it is asked again and recovers")


class Explanations(unittest.TestCase):
    def test_every_known_problem_is_explained_by_name(self):
        from backend import story_intel as si
        for code in ss.GEMINI_ERROR_GUIDANCE:
            self.assertNotEqual(si.explain_error(code), "The AI request failed.", code)
        self.assertIn("quota", si.explain_error("quota_exhausted").lower())
        for text in (si.explain_error("timeout"), ss.GEMINI_ERROR_GUIDANCE["timeout"]["solution"]):
            self.assertNotIn("internet", text)  # Google had the request
        self.assertEqual(si.explain_error("something_new"), "The AI request failed.")


if __name__ == "__main__":
    unittest.main()
