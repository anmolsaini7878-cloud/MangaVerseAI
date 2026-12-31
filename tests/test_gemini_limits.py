"""P1/P1b: every Gemini request has a time limit; long waits are logged.

No real Gemini request is ever made. A local stand-in server plays Gemini: it
either answers with a normal generateContent reply or accepts the request and
never answers. The REAL google-genai SDK and its HTTP client send to it, so the
time limit is the SDK's own, end to end. The app's code is unchanged apart
from where the request goes: ``story_service._genai`` is replaced by one whose
``Client(api_key=...)`` (the same call the app makes) points at the local
server. A guard refuses any host other than this computer for the whole module.
Isolated data dir (_testenv).
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import json
import logging
import os
import re
import shutil
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx
import httpx2
from google import genai as real_genai
from google.genai import types as gtypes

from backend import book_translation as bt
from backend import gemini_limits as gl
from backend import gemini_quota
from backend import story_service as ss

KEY = "test-only-not-a-real-key-7f3a9c"
PRIVATE = "PRIVATE PAGE TEXT that must never be logged"


def _picture() -> bytes:
    """A real (tiny) PNG: a damaged one is no longer sent at all."""
    import io

    from PIL import Image

    b = io.BytesIO()
    Image.new("RGB", (20, 30), "white").save(b, "PNG")
    return b.getvalue()


PICTURE = _picture()

# ---------------------------------------------------------------------------
# No request may leave this computer while these tests run.
_real_getaddrinfo = socket.getaddrinfo


def _local_only(host, *a, **k):
    if host not in ("127.0.0.1", "localhost"):
        raise OSError(f"test network guard: refused non-local host {host!r}")
    return _real_getaddrinfo(host, *a, **k)


def setUpModule():
    socket.getaddrinfo = _local_only


def tearDownModule():
    socket.getaddrinfo = _real_getaddrinfo


# ---------------------------------------------------------------------------
class FakeGemini:
    """Local stand-in for the Gemini endpoint. Each request takes the next
    action: "hang" (read the request, never answer) or a function
    prompt -> reply text (answered as a generateContent response)."""

    def __init__(self, actions):
        self.actions = list(actions)
        self.requests: list[tuple[float, str]] = []
        self._held: list[socket.socket] = []
        self._srv = socket.socket()
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(32)
        self.url = f"http://127.0.0.1:{self._srv.getsockname()[1]}"
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            try:
                c, _ = self._srv.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _handle(self, c):
        data = b""
        while b"\r\n\r\n" not in data:
            chunk = c.recv(65536)
            if not chunk:
                return
            data += chunk
        head, body = data.split(b"\r\n\r\n", 1)
        m = re.search(rb"(?i)content-length:\s*(\d+)", head)
        while m and len(body) < int(m.group(1)):
            body += c.recv(65536)
        try:
            req = json.loads(body or b"{}")
            prompt = "".join(p.get("text", "") for ct in req.get("contents", []) for p in ct.get("parts", []))
        except ValueError:
            prompt = ""
        self.requests.append((time.monotonic(), prompt))
        action = self.actions.pop(0) if self.actions else "hang"
        if action == "hang":
            self._held.append(c)
            return
        payload = json.dumps({"candidates": [{"content": {"role": "model", "parts": [{"text": action(prompt)}]},
                                              "finishReason": "STOP"}]}).encode()
        c.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
                  b"Content-Length: %d\r\n\r\n" % len(payload) + payload)
        c.close()

    def genai(self):
        """Stands in for story_service._genai: the app's own Client(api_key=...)
        call, pointed at this server."""
        url = self.url
        return SimpleNamespace(Client=lambda api_key: real_genai.Client(
            api_key=api_key, http_options=gtypes.HttpOptions(base_url=url)))

    def close(self):
        self._srv.close()
        for c in self._held:
            c.close()


def run_bounded(fn, limit_s=20.0):
    """Run fn in a thread; fail (instead of hanging the suite) if it never ends."""
    out: dict = {}

    def go():
        t0 = time.monotonic()
        out["value"] = fn()
        out["secs"] = time.monotonic() - t0

    th = threading.Thread(target=go, daemon=True)
    th.start()
    th.join(limit_s)
    if th.is_alive():
        raise AssertionError(f"call did not end within {limit_s}s (no time limit?)")
    return out["value"], out["secs"]


from backend import gemini_health  # noqa: E402


class _Healthy:
    """Every test starts with no Gemini outage remembered from another one."""

    def run(self, result=None):
        from backend import gemini_health

        gemini_health.reset()
        return super().run(result)


class _WithServer(_Healthy, unittest.TestCase):
    def serve(self, actions, timeout_s="1"):
        fg = FakeGemini(actions)
        self.addCleanup(fg.close)
        for p in (mock.patch.object(ss, "_genai", fg.genai()),
                  mock.patch.dict(os.environ, {gl.TIMEOUT_ENV: timeout_s})):
            p.start()
            self.addCleanup(p.stop)
        self.note_failure = self._spy(gemini_quota, "note_failure")
        self.note_overloaded = self._spy(gemini_quota, "note_overloaded")
        return fg

    def _spy(self, obj, name):
        p = mock.patch.object(obj, name, wraps=getattr(obj, name))
        m = p.start()
        self.addCleanup(p.stop)
        return m


# ---------------------------------------------------------------------------
class HelperAndSettings(_Healthy, unittest.TestCase):
    def test_sends_the_sdk_supported_per_request_option_and_keeps_config_fields(self):
        seen = {}
        client = SimpleNamespace(models=SimpleNamespace(generate_content=lambda **kw: seen.update(kw) or "r"))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(gl.TIMEOUT_ENV, None)
            self.assertEqual(gl.generate_content(client, model="m", contents="c",
                                                 config_fields={"temperature": 0.3, "response_mime_type": "application/json"}), "r")
        cfg = seen["config"]
        self.assertIsInstance(cfg, gtypes.GenerateContentConfig)
        self.assertEqual(cfg.http_options.timeout, 150_000, "default 150 s, in milliseconds as the SDK expects")
        self.assertEqual((cfg.temperature, cfg.response_mime_type), (0.3, "application/json"))
        self.assertEqual((seen["model"], seen["contents"]), ("m", "c"))
        with mock.patch.dict(os.environ, {gl.TIMEOUT_ENV: "45"}):
            gl.generate_content(client, model="m", contents="c")
        self.assertEqual(seen["config"].http_options.timeout, 45_000)
        self.assertIsNone(seen["config"].temperature, "no config field is added for plain text calls")

    def test_setting_is_validated(self):
        cases = {"30": 30.0, "2.5": 2.5, "abc": 150.0, "0": 150.0, "-5": 150.0, "nan": 150.0, "inf": 150.0,
                 "99999": 150.0, "": 150.0, " 60 ": 60.0}
        for raw, want in cases.items():
            with self.subTest(raw=raw), mock.patch.dict(os.environ, {gl.TIMEOUT_ENV: raw}):
                self.assertEqual(gl.request_timeout_s(), want)
        with mock.patch.dict(os.environ, {gl.LOCK_WARN_ENV: "x"}):
            self.assertEqual(gl.lock_warn_s(), 60.0)

    def test_timeout_phases_for_both_http_clients(self):
        req = httpx.Request("POST", "http://127.0.0.1/")
        for mod in (httpx, httpx2):
            with self.subTest(mod=mod.__name__):
                r = mod.Request("POST", "http://127.0.0.1/")
                self.assertEqual(gl.timeout_phase(mod.ConnectTimeout("x", request=r)), "connect")
                self.assertEqual(gl.timeout_phase(mod.PoolTimeout("x", request=r)), "connect")
                self.assertEqual(gl.timeout_phase(mod.ReadTimeout("x", request=r)), "read")
                self.assertEqual(gl.timeout_phase(mod.WriteTimeout("x", request=r)), "write")
                self.assertIsNone(gl.timeout_phase(mod.ConnectError("x", request=r)))
        self.assertIsNone(gl.timeout_phase(ValueError("timed out")), "only the HTTP client's own time limit counts")
        del req

    def test_timeout_message_is_classified_as_timeout_not_quota_or_overload(self):
        for phase in ("connect", "read"):
            msg = gl.timeout_message(phase, 120)
            self.assertEqual(ss._classify_gemini_error(msg)["error"], "timeout")  # noqa: SLF001
            self.assertFalse(gemini_quota.is_quota_error(msg))
            self.assertFalse(gemini_quota.is_overload_error(msg))


# ---------------------------------------------------------------------------
class ReadTimeoutRealSdk(_WithServer):
    """Gemini accepts the request and never answers: each of the four call
    sites ends with an honest timeout after the limit, sent exactly once."""

    def check(self, call, op):
        fg = self.serve(["hang", "hang", "hang"])
        with self.assertLogs("mangaverse.gemini", "WARNING") as logs:
            res, secs = run_bounded(call)
        time.sleep(0.5)  # a retry would arrive now
        self.assertFalse(res.get("ok"))
        self.assertEqual(res.get("error"), "timeout", res)
        self.assertEqual(res["timeout"], {"phase": "read", "limit_s": 1.0})
        self.assertIn("did not answer within 1 s", res["detail"])
        self.assertEqual(len(fg.requests), 1, "a read timeout is never sent again automatically")
        self.assertGreaterEqual(secs, 0.9)
        self.assertLess(secs, 6.0, "ended at the limit, not much later")
        self.note_failure.assert_not_called()
        self.note_overloaded.assert_not_called()
        text = "\n".join(logs.output)
        self.assertIn(f"op={op}", text)
        self.assertIn("phase=read", text)
        self.assertIn("not retried automatically", text)
        self.assertNotIn(KEY, text)
        self.assertNotIn(PRIVATE, text)
        self.assertNotIn(PRIVATE, json.dumps(res, ensure_ascii=False))

    def test_text(self):
        self.check(lambda: ss._gemini_generate_text(KEY, "test-model", PRIVATE), "text")  # noqa: SLF001

    def test_vision(self):
        self.check(lambda: ss._gemini_generate_with_image(  # noqa: SLF001
            api_key=KEY, model_name="test-model", prompt=PRIVATE, image_bytes=PICTURE, mime_type="image/png"),
            "vision")

    def test_json(self):
        self.check(lambda: ss._gemini_generate_json(api_key=KEY, model_name="test-model", prompt=PRIVATE),  # noqa: SLF001
                   "json")

    def test_book_translation_call(self):
        self.check(lambda: bt._call(PRIVATE, KEY, "test-model"), "translation")  # noqa: SLF001

    def test_answers_normally_within_the_limit(self):
        fg = self.serve([lambda p: "  hello  "])
        res, _ = run_bounded(lambda: ss._gemini_generate_text(KEY, "test-model", "say hi"))  # noqa: SLF001
        self.assertEqual(res, {"ok": True, "text": "hello", "model": "test-model"})
        self.assertEqual(len(fg.requests), 1)


class RetryPolicy(_Healthy, unittest.TestCase):
    def setUp(self):
        self.sleeps: list[float] = []
        p = mock.patch.object(ss.time, "sleep", side_effect=self.sleeps.append)
        p.start()
        self.addCleanup(p.stop)
        e = mock.patch.dict(os.environ, {gl.TIMEOUT_ENV: "1"})
        e.start()
        self.addCleanup(e.stop)

    def sdk_with_transport(self, handler):
        return SimpleNamespace(Client=lambda api_key: real_genai.Client(
            api_key=api_key, http_options=gtypes.HttpOptions(
                base_url="http://127.0.0.1:9", client_args={"transport": httpx.MockTransport(handler)})))

    def test_connect_timeout_is_retried_because_nothing_was_sent(self):
        calls = []

        def handler(request):
            calls.append(request)
            if len(calls) < 2:
                raise httpx.ConnectTimeout("connect timed out", request=request)
            return httpx.Response(200, json={"candidates": [{"content": {"role": "model", "parts": [{"text": "ok"}]},
                                                             "finishReason": "STOP"}]})

        with mock.patch.object(ss, "_genai", self.sdk_with_transport(handler)), \
                self.assertLogs("mangaverse.gemini", "WARNING") as logs:
            res = ss._gemini_generate_text(KEY, "test-model", "p")  # noqa: SLF001
        self.assertEqual(res.get("text"), "ok")
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(self.sleeps), 1)
        self.assertTrue(1.4 <= self.sleeps[0] <= 1.96, f"bounded backoff with jitter: {self.sleeps}")
        self.assertIn("retrying (the request was never sent)", "\n".join(logs.output))

    def test_connect_timeout_every_time_ends_after_the_bounded_attempts(self):
        calls = []

        def handler(request):
            calls.append(request)
            raise httpx.ConnectTimeout("connect timed out", request=request)

        with mock.patch.object(ss, "_genai", self.sdk_with_transport(handler)), self.assertLogs("mangaverse.gemini"):
            res = ss._gemini_generate_text(KEY, "test-model", "p")  # noqa: SLF001
        self.assertEqual((res.get("error"), res["timeout"]["phase"]), ("timeout", "connect"))
        self.assertIn("could not connect to Gemini within 1 s", res["detail"])
        self.assertEqual(len(calls), 2)

    def test_read_and_write_timeouts_are_never_retried(self):
        # Before P1 the SDK's "timed out" message counted as retryable and the
        # same request was sent up to three times.
        for exc in (httpx2.ReadTimeout("timed out"), httpx.ReadTimeout("timed out"),
                    httpx2.WriteTimeout("timed out"), httpx.WriteTimeout("timed out")):
            with self.subTest(exc=type(exc).__module__ + "." + type(exc).__name__):
                n = []

                def fn():
                    n.append(1)
                    raise exc

                gemini_health.reset()  # each case on its own, not one outage
                with self.assertLogs("mangaverse.gemini"):
                    res = ss._gemini_call_with_retry(fn, op="t")  # noqa: SLF001
                self.assertEqual((len(n), res["error"]), (1, "timeout"))
        self.assertEqual(self.sleeps, [])

    def test_other_errors_keep_their_existing_behaviour(self):
        n = []

        def fn():
            n.append(1)
            raise RuntimeError("503 UNAVAILABLE: overloaded")

        res = ss._gemini_call_with_retry(fn)  # noqa: SLF001
        self.assertEqual((len(n), res["error"]), (2, "service_unavailable"))


# ---------------------------------------------------------------------------
class LocksAndSavedResults(_WithServer):
    def test_translation_timeout_keeps_finished_batches_releases_lock_and_retry_resumes(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Path(tmp.name) / "hi.json"
        settings = SimpleNamespace(gemini_api_key=KEY, gemini_enabled=True, gemini_model="test-model")
        for p in (mock.patch.object(bt, "settings_service", SimpleNamespace(get=lambda: settings)),
                  mock.patch.object(bt.ss, "GEMINI_AVAILABLE", True),
                  mock.patch.object(bt.gemini_quota, "status", return_value={"state": "ok"}),
                  mock.patch.object(bt, "MAX_BATCH_CHARS", 12)):
            p.start()
            self.addCleanup(p.stop)

        def hindi(prompt):
            items = json.loads(prompt[prompt.index("Paragraphs (JSON):") + len("Paragraphs (JSON):"):].strip())
            return json.dumps({"paragraphs": [f"हिंदी अनुवाद: {x['text']}" for x in items]}, ensure_ascii=False)

        paras = ["first paragraph", "second paragraph"]  # two batches of one
        fg = self.serve([hindi, "hang"])
        call = lambda: bt.translate_paragraphs(paras, "en", "hi", store_path=store, lock_key="test:section")  # noqa: E731
        with self.assertLogs("mangaverse.gemini", "WARNING"):
            res, _ = run_bounded(call)
        self.assertEqual((res["ok"], res["error_code"]), (False, "timeout"))
        saved = json.loads(store.read_text(encoding="utf-8"))["batches"]
        self.assertEqual(len(saved), 1, "the finished batch is kept; nothing is saved for the timed-out one")
        self.assertEqual(list(saved.values()), [["हिंदी अनुवाद: first paragraph"]])
        self.assertEqual(len(fg.requests), 2)

        gemini_health.reset()  # the pause after the failure is over
        fg.actions.append(hindi)
        res2, _ = run_bounded(call)  # would never end if the lock had been kept
        self.assertTrue(res2["ok"], res2)
        self.assertEqual(res2["paragraphs"], ["हिंदी अनुवाद: first paragraph", "हिंदी अनुवाद: second paragraph"])
        self.assertEqual(len(fg.requests), 3, "Retry asks only for the missing batch")
        self.assertIn("second paragraph", fg.requests[-1][1])
        self.assertNotIn("first paragraph", fg.requests[-1][1].split("Paragraphs (JSON):")[1])  # before that it is only context
        after = json.loads(store.read_text(encoding="utf-8"))["batches"]
        for k, v in saved.items():
            self.assertEqual(after[k], v, "the earlier batch is unchanged")

    def test_story_timeout_keeps_previous_narration_and_progress_and_frees_the_book(self):
        from tests import test_regenerate_page as trp

        case = trp.RegenerateOnePage("test_failure_keeps_the_previous_narration")
        case.setUp()
        self.addCleanup(case.tearDown)
        progress = case._prepare()  # noqa: SLF001 - pages 1-3 narrated (fake), as in that test
        before = case._saved()  # noqa: SLF001
        fg = self.serve(["hang"])

        def via_real_sdk(*a, **k):
            return ss._gemini_generate_json(api_key=KEY, model_name="test-model", prompt=PRIVATE,  # noqa: SLF001
                                            image_bytes=PICTURE, mime_type="image/png")

        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=via_real_sdk), \
                self.assertLogs("mangaverse.gemini", "WARNING"):
            res, _ = run_bounded(lambda: case._gen(start_page=2, end_page=2, force=True))  # noqa: SLF001
        self.assertFalse(res["ok"])
        self.assertEqual(res["failed_page"], 2)
        self.assertEqual(len(fg.requests), 1)
        self.assertEqual(case._saved(), before, "every page, including page 2, is unchanged")  # noqa: SLF001
        self.assertEqual(progress.read_text(encoding="utf-8"), '{"current_segment": 1}')
        gemini_health.reset()  # the pause after the failure is over
        # The book's lock was released: the next request runs (base fake narrator).
        res2, _ = run_bounded(lambda: case._gen(start_page=2, end_page=2, force=True))  # noqa: SLF001
        self.assertTrue(res2["ok"], res2)


@unittest.skipUnless(__import__("backend.ocr", fromlist=["x"]).tesseract_available(), "Tesseract not installed")
class MagicPictureLock(_WithServer):
    def setUp(self):
        from fastapi.testclient import TestClient

        from backend import magic_paste as mp
        from backend import main as mm
        from tests.test_magic_paste import APP, png

        self.mp = mp
        c = TestClient(mm.app)
        self.sid = c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.addCleanup(shutil.rmtree, mp.MAGIC_DIR / self.sid, True)
        ses = c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": 1})},
                     files=[("files", ("p.png", png("GATE"), "image/png"))], headers={"Origin": APP}).json()["session"]
        self.bid = next(b["id"] for b in ses["blocks"] if b["kind"] == "image")
        mp.image_ocr(self.sid, self.bid, "eng")  # local OCR done up front (not part of what is timed)

        def via_real_sdk(*a, image_override=None, **k):
            return ss._gemini_generate_json(api_key=KEY, model_name="test-model", prompt="narrate",  # noqa: SLF001
                                            image_bytes=image_override[0], mime_type=image_override[1])

        p = mock.patch.object(ss, "_gemini_narrate_page", side_effect=via_real_sdk)
        p.start()
        self.addCleanup(p.stop)

    def cached(self):
        # Saved narrations only (narr-<key>.json), not the picture index file.
        return [f for f in (self.mp.MAGIC_DIR / self.sid / "cache").glob("narr-*.json")
                if re.fullmatch(r"narr-[0-9a-f]{32}\.json", f.name)]

    def test_timeout_saves_nothing(self):
        fg = self.serve(["hang"])
        with self.assertLogs("mangaverse.gemini", "WARNING"):
            res, _ = run_bounded(lambda: self.mp.narrate_image(self.sid, self.bid, "en", True))
        self.assertEqual((res["ok"], res["error_code"]), (False, "timeout"))
        self.assertEqual(self.cached(), [], "a timeout is never saved as (empty) narration")
        self.assertEqual(len(fg.requests), 1)

    def test_second_request_waits_for_the_lock_then_proceeds_after_the_timeout(self):
        answer = lambda p: json.dumps({"narration": "He opens the gate.", "summary": "Gate.", "script": []})  # noqa: E731
        fg = self.serve(["hang", answer])
        out: dict = {}

        def call(name):
            out[name] = self.mp.narrate_image(self.sid, self.bid, "en", True)
            out[name + "_end"] = time.monotonic()

        with self.assertLogs("mangaverse.gemini", "WARNING"):
            a = threading.Thread(target=call, args=("a",))
            a.start()
            time.sleep(0.3)
            b = threading.Thread(target=call, args=("b",))
            b.start()
            a.join(20)
            b.join(20)
        self.assertFalse(a.is_alive() or b.is_alive(), "both requests ended")
        self.assertEqual(out["a"]["error_code"], "timeout")
        self.assertTrue(out["b"]["ok"], out["b"])
        self.assertEqual((out["b"]["spoken"], out["b"]["cached"]), ("He opens the gate.", False))
        self.assertEqual(len(fg.requests), 2)
        self.assertGreaterEqual(fg.requests[1][0], out["a_end"] - 0.05,
                                "the second request was sent only after the first one ended (same picture, one at a time)")
        self.assertEqual(len(self.cached()), 1)
        again, _ = run_bounded(lambda: self.mp.narrate_image(self.sid, self.bid, "en", True))
        self.assertTrue(again["cached"])
        self.assertEqual(len(fg.requests), 2, "the saved answer is reused")


# ---------------------------------------------------------------------------
class WaitDiagnostics(_Healthy, unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(os.environ, {gl.LOCK_WARN_ENV: "1"})
        p.start()
        self.addCleanup(p.stop)

    def test_long_wait_is_logged_and_the_lock_is_always_released(self):
        lock = threading.Lock()
        lock.acquire()
        threading.Timer(1.6, lock.release).start()
        with self.assertLogs("mangaverse.gemini", "WARNING") as logs:
            with self.assertRaises(RuntimeError):
                with gl.waited_lock(lock, workflow="books", op="translation", key="book1:3:hi"):
                    self.assertTrue(lock.locked())
                    raise RuntimeError("fails inside")
        self.assertFalse(lock.locked(), "released even when the work fails")
        text = "\n".join(logs.output)
        self.assertIn("Waiting more than 1s for the translation lock: workflow=books op=translation key=book1:3:hi", text)
        self.assertRegex(text, r"Got the translation lock after 1\.\ds")

    def test_short_wait_is_not_logged(self):
        lock = threading.Lock()
        with self.assertNoLogs("mangaverse.gemini", "WARNING"):
            with gl.waited_lock(lock, workflow="w", op="o", key="k"):
                pass
        self.assertFalse(lock.locked())

    def test_async_long_wait_is_logged_and_cancelling_a_waiter_never_leaks_the_lock(self):
        async def main():
            lock = asyncio.Lock()
            await lock.acquire()
            asyncio.get_running_loop().call_later(1.5, lock.release)
            with self.assertLogs("mangaverse.gemini", "WARNING") as logs:
                async with gl.waited_async_lock(lock, workflow="story_mode", op="chapter_narration", key="m:en:None"):
                    self.assertTrue(lock.locked())
            self.assertFalse(lock.locked())
            self.assertIn("workflow=story_mode op=chapter_narration key=m:en:None", "\n".join(logs.output))

            await lock.acquire()

            async def waiter():
                async with gl.waited_async_lock(lock, workflow="w", op="o", key="k"):
                    pass

            t = asyncio.create_task(waiter())
            await asyncio.sleep(0.1)
            t.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await t
            lock.release()
            self.assertFalse(lock.locked(), "a cancelled waiter does not hold the lock")
            async with gl.waited_async_lock(lock, workflow="w", op="o", key="k"):
                pass
            self.assertFalse(lock.locked())

        asyncio.run(main())


if __name__ == "__main__":
    logging.basicConfig()
    unittest.main()
