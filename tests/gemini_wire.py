"""A stand-in for GOOGLE, not for the app: it speaks Gemini's own HTTP protocol on
this computer, and the app's real google-genai client is pointed at it.

Why (30 Dec): the browser suites replace the app's narration functions, and the unit
tests hand it finished Python objects, so the way from Google's reply to the screen
(finish reasons, blocked or cut answers, errors, streams) was walked by real requests
only - which is where new faults kept being found. Nothing here leaves the machine.

    with Google() as g:
        g.reply = lambda ask: Reply("hello")        # ask.prompt, ask.pictures, ask.stream
        ... use the app ...
        g.asked                                      # every request that arrived
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

WORDS = {400: "INVALID_ARGUMENT", 401: "UNAUTHENTICATED", 403: "PERMISSION_DENIED", 404: "NOT_FOUND", 408: "CANCELLED", 429: "RESOURCE_EXHAUSTED",
         500: "INTERNAL", 502: "UNKNOWN", 503: "UNAVAILABLE", 504: "DEADLINE_EXCEEDED"}


@dataclass
class Ask:
    model: str
    prompt: str
    pictures: int
    stream: bool
    config: dict[str, Any] = field(default_factory=dict)


@dataclass
class Reply:
    text: str = ""
    finish: str | None = "STOP"        # MAX_TOKENS, SAFETY, RECITATION, OTHER ...
    blocked: str | None = None         # the prompt itself was refused
    http: int | None = None            # an error instead of an answer
    message: str = "stand-in error"
    details: list[Any] = field(default_factory=list)
    broken: bool = False               # the connection ends in the middle of the answer
    html: bool = False                 # a proxy's or hotspot's page instead of Google's answer
    thought: str = ""                  # a thinking part before the answer
    wait: float = 0.0


def _payload(r: Reply, text: str, last: bool) -> dict[str, Any]:
    if r.blocked:
        return {"promptFeedback": {"blockReason": r.blocked}, "usageMetadata": {"promptTokenCount": 10, "totalTokenCount": 10}}
    parts = ([{"text": r.thought, "thought": True}] if r.thought else []) + ([{"text": text}] if text else [])
    cand: dict[str, Any] = {"index": 0, **({"content": {"role": "model", "parts": parts}} if parts else {})}
    if last and r.finish:
        cand["finishReason"] = r.finish
    return {"candidates": [cand], "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 5, "totalTokenCount": 15}}


class Google:
    def __init__(self) -> None:
        self.reply: Callable[[Ask], Reply] = lambda ask: Reply("OK")
        self.asked: list[Ask] = []

    def __enter__(self) -> "Google":
        me = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a: Any) -> None:
                pass

            def _send(self, code: int, kind: str, body: bytes, whole: int | None = None) -> None:
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(whole or len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                name, _, op = self.path.split("/models/", 1)[-1].split("?")[0].partition(":")
                parts = [p for c in body.get("contents") or [] for p in c.get("parts") or []]
                ask = Ask(name, "".join(p.get("text") or "" for p in parts), sum("inlineData" in p for p in parts),
                          op.startswith("stream"), body.get("generationConfig") or {})
                me.asked.append(ask)
                r = me.reply(ask)
                time.sleep(r.wait)
                if r.html:
                    return self._send(200, "text/html", b"<html><body>Please sign in to this network</body></html>")
                if r.http:
                    return self._send(r.http, "application/json", json.dumps(
                        {"error": {"code": r.http, "message": r.message, "status": WORDS.get(r.http, "UNKNOWN"), "details": r.details}}).encode())
                if ask.stream:
                    n = max(1, (len(r.text) + 2) // 3)
                    pieces = [r.text[i:i + n] for i in range(0, len(r.text), n)] or [""]
                    if r.broken:
                        pieces = pieces[:1]
                    out = "".join(f"data: {json.dumps(_payload(r, p, i == len(pieces) - 1 and not r.broken))}\r\n\r\n" for i, p in enumerate(pieces)).encode()
                    self._send(200, "text/event-stream", out, len(out) + 500 if r.broken else None)
                else:
                    out = json.dumps(_payload(r, r.text, True)).encode()
                    self._send(200, "application/json", out[:len(out) // 2] if r.broken else out, len(out))
                if r.broken:
                    self.close_connection = True

        self._srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._srv.daemon_threads = True
        threading.Thread(target=self._srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        self._env = os.environ.get("GOOGLE_GEMINI_BASE_URL")
        os.environ["GOOGLE_GEMINI_BASE_URL"] = f"http://127.0.0.1:{self._srv.server_port}"
        from backend import story_service as ss

        ss._CLIENTS.clear()  # noqa: SLF001 - a client keeps the address it was made with
        return self

    def __exit__(self, *a: Any) -> None:
        from backend import story_service as ss

        self._srv.shutdown()
        self._srv.server_close()
        os.environ.pop("GOOGLE_GEMINI_BASE_URL", None)
        if self._env is not None:
            os.environ["GOOGLE_GEMINI_BASE_URL"] = self._env
        ss._CLIENTS.clear()  # noqa: SLF001


# What Google or the way to it can do to a request, by name.
def troubles(good: str) -> dict[str, Reply]:
    half = good[:max(1, len(good) * 6 // 10)]
    return {
        "cut_short": Reply(half, finish="MAX_TOKENS"),
        "stopped_by_filter": Reply(half, finish="SAFETY"),
        "stopped_for_copyright": Reply("", finish="RECITATION"),
        "prompt_refused": Reply(blocked="PROHIBITED_CONTENT"),
        "empty": Reply(""),
        "connection_broke": Reply(good, broken=True),
        "sign_in_page": Reply(html=True),
        "400": Reply(http=400, message="Request contains an invalid argument."),
        "bad_key": Reply(http=400, message="API key not valid. Please pass a valid API key.", details=[{"reason": "API_KEY_INVALID"}]),
        "401": Reply(http=401, message="Request had invalid authentication credentials."),
        "403": Reply(http=403, message="The caller does not have permission"),
        "404": Reply(http=404, message="models/x is not found for API version v1beta"),
        "408": Reply(http=408, message="The client took too long."),
        "429_minute": Reply(http=429, message="You exceeded your current quota", details=[
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
                {"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                 "quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "quotaValue": "15"}]}]),
        "429_day": Reply(http=429, message="You exceeded your current quota", details=[
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
                {"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                 "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quotaValue": "20"}]}]),
        "500": Reply(http=500, message="An internal error has occurred."),
        "502": Reply(http=502, message="Bad gateway"),
        "503": Reply(http=503, message="This model is currently experiencing high demand."),
        "504": Reply(http=504, message="Deadline expired before operation could complete."),
    }
