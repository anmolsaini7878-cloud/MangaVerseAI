"""Grok over a real connection to a stand-in server on this computer: the address,
the key header, the request, and every kind of answer (30 Dec). Nothing here
reaches api.x.ai, so nothing here says that xAI itself answers."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import api_usage, grok_provider as gp
from backend import main as mm

KEY = "xai-TESTKEY-1234567890"
GOOD = {"model": "grok-4.7", "choices": [{"message": {"content": "OK"}}], "usage": {"prompt_tokens": 9, "completion_tokens": 1}}


class Wire(unittest.TestCase):
    def setUp(self):
        test = self
        self.seen: list[dict] = []
        self.answer = (200, json.dumps(GOOD).encode(), 0.0, None)

        class H(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"]))
                test.seen.append({"path": self.path, "auth": self.headers.get("Authorization"), "type": self.headers.get("Content-Type"), "body": json.loads(body)})
                status, data, wait, length = test.answer
                time.sleep(wait)
                try:
                    self.send_response(status)
                    self.send_header("Content-Length", str(length or len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

            def log_message(self, *a):
                pass

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.assertEqual(gp.XAI_CHAT_URL, "https://api.x.ai/v1/chat/completions")
        self._ps = [mock.patch.object(gp, "XAI_CHAT_URL", f"http://127.0.0.1:{self.srv.server_port}/v1/chat/completions"),
                    mock.patch.object(gp, "STATUS_FILE", tmp / "grok_status.json"),
                    mock.patch.object(api_usage, "USAGE_FILE", tmp / "api_usage.json"),
                    mock.patch.object(gp.settings_service, "get", return_value=SimpleNamespace(grok_api_key=KEY, grok_enabled=True, grok_model="grok-4.7"))]
        for p in self._ps:
            p.start()
        self.c = TestClient(mm.app, raise_server_exceptions=False)

    def tearDown(self):
        for p in self._ps:
            p.stop()
        self.srv.shutdown()
        self.srv.server_close()
        self._tmp.cleanup()

    def verify(self, status: int, data, wait: float = 0.0, length: int | None = None) -> dict:
        self.answer = (status, data if isinstance(data, bytes) else json.dumps(data).encode(), wait, length)
        before = len(self.seen)
        r = self.c.post("/api/grok/verify")
        self.assertEqual(r.status_code, 200, r.text[:200])
        self.assertEqual(len(self.seen) - before, 1, "one press is one request, also after an error")
        self.assertNotIn(KEY, r.text)
        self.assertNotIn(KEY, gp.STATUS_FILE.read_text(encoding="utf-8"))
        return r.json()

    def test_a_good_answer(self):
        r = self.verify(200, GOOD)
        self.assertTrue(r["verified"])
        q = self.seen[0]
        self.assertEqual((q["path"], q["auth"], q["type"]), ("/v1/chat/completions", f"Bearer {KEY}", "application/json"))
        self.assertEqual((q["body"]["model"], q["body"]["stream"], q["body"]["messages"][0]["role"]), ("grok-4.7", False, "user"))
        self.assertTrue(self.c.get("/api/grok/status").json()["verified"])

    def test_refusals_are_named_and_the_key_is_not_shown(self):
        for status, body, code in ((400, {"error": f"Incorrect API key provided: {KEY}"}, "invalid_api_key"), (400, {"error": "temperature is wrong"}, "bad_request"),
                                   (401, {"error": KEY}, "invalid_api_key"), (403, {}, "forbidden"), (404, {}, "unknown_model"),
                                   (429, {}, "rate_limited_or_no_credits"), (500, {}, "provider_error"), (503, b"<html>busy</html>", "provider_error")):
            with self.subTest(status=status, code=code):
                r = self.verify(status, body)
                self.assertEqual((r["verified"], r["error"]), (False, code))

    def test_broken_answers_are_said_and_counted_as_failed(self):
        for name, data, length in (("not JSON", b"hello", None), ("a list", b"[]", None), ("a number", b"7", None), ("empty", b"", None),
                                   ("no message", {"choices": []}, None), ("odd usage", {"choices": None, "usage": 3}, None), ("cut off", b'{"choices": [', 500)):
            with self.subTest(name):
                r = self.verify(200, data, length=length)
                self.assertFalse(r["verified"])
                self.assertIn(r["error"], ("bad_response", "network_error"))
        row = next(x for x in api_usage.summary(1)["today"] if x["feature"] == "grok")
        self.assertEqual((row["requests"], row["failed"]), (7, 7))

    def test_no_answer_in_time_and_no_server(self):
        with mock.patch.object(gp._post, "__defaults__", (0.3,)):
            self.assertEqual(self.verify(200, GOOD, wait=1.0)["error"], "network_error")
        with mock.patch.object(gp, "XAI_CHAT_URL", "http://127.0.0.1:9/v1/chat/completions"):
            r = self.c.post("/api/grok/verify").json()
        self.assertEqual((r["verified"], r["error"]), (False, "network_error"))

    def test_a_failed_test_replaces_an_older_success(self):
        self.verify(200, GOOD)
        self.verify(503, {})
        self.assertFalse(self.c.get("/api/grok/status").json()["verified"])


if __name__ == "__main__":
    unittest.main()
