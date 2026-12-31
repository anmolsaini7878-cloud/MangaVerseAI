"""xAI Grok: optional provider (owner decision 2026-12-12).

- Disabled by default. No request is ever sent unless the owner has saved their
  own Grok API key, switched Grok on, AND clicks "Test Grok" (or, later, a
  feature they explicitly route to Grok). Gemini stays the primary provider;
  nothing switches to Grok automatically (no fallback on Gemini errors).
- The key lives only in backend settings (DPAPI-protected), never in logs or
  replies. Standard library HTTP only (no new packages).
- The xAI API may bill usage; MangaVerse allows free tiers only, so the UI says
  so and the owner decides. Nothing here can check an account's billing.
"""
from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from typing import Any

from fastapi import APIRouter, HTTPException

from . import api_usage
from .config import DATA_DIR
from .settings import settings_service

router = APIRouter()

XAI_CHAT_URL = "https://api.x.ai/v1/chat/completions"
STATUS_FILE = DATA_DIR / "grok_status.json"
TIMEOUT_S = 60


class GrokError(Exception):
    def __init__(self, code: str, detail: str):
        super().__init__(detail)
        self.code = code
        self.detail = detail


def _post(payload: dict[str, Any], api_key: str, timeout: float = TIMEOUT_S) -> dict[str, Any]:
    """The only network call in this module (mocked in tests)."""
    req = urllib.request.Request(
        XAI_CHAT_URL, data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}",
                 "User-Agent": "MangaVerseAI-local"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - fixed https URL
            data = json.loads(resp.read().decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("not an object")
        return data
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode("utf-8", "replace")[:300]
        except Exception:  # noqa: BLE001
            pass
        code = {400: "bad_request", 401: "invalid_api_key", 403: "forbidden", 404: "unknown_model",
                429: "rate_limited_or_no_credits"}.get(e.code, "provider_error")
        if e.code == 400 and "api key" in body.lower():
            code = "invalid_api_key"  # xAI answers a wrong key with 400, not 401
        raise GrokError(code, f"HTTP {e.code}: {_scrub(body, api_key)}") from None
    except (urllib.error.URLError, http.client.HTTPException, OSError) as e:
        raise GrokError("network_error", f"Could not reach api.x.ai: {e.__class__.__name__}") from None
    except ValueError:
        raise GrokError("bad_response", "Grok returned something that is not a usable answer.") from None


def _scrub(text: str, api_key: str) -> str:
    return text.replace(api_key, "***") if api_key else text


def _read_status() -> dict[str, Any]:
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_status(st: dict[str, Any]) -> None:
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATUS_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=2), encoding="utf-8")
    tmp.replace(STATUS_FILE)


def readiness() -> tuple[bool, str | None]:
    s = settings_service.get()
    if not s.grok_api_key:
        return False, "no_api_key"
    if not s.grok_enabled:
        return False, "disabled"
    return True, None


def generate_text(prompt: str, *, model: str | None = None, temperature: float = 0.2) -> dict[str, Any]:
    """One Grok text request; only when the owner has a key AND Grok is on."""
    ok, why = readiness()
    if not ok:
        return {"ok": False, "error": why, "detail": "Grok is not set up (key + switch in Settings)."}
    s = settings_service.get()
    model = (model or s.grok_model or "").strip()
    with api_usage.feature("grok"):
        started = api_usage.begin_attempt()
        try:
            data = _post({"model": model, "messages": [{"role": "user", "content": prompt}],
                          "temperature": temperature, "stream": False}, s.grok_api_key)
        except GrokError as e:
            api_usage.end_attempt(started, ok=False, rate_limited=e.code == "rate_limited_or_no_credits")
            return {"ok": False, "error": e.code, "detail": e.detail}
        u = data.get("usage") if isinstance(data.get("usage"), dict) else {}
        api_usage.set_usage(u.get("prompt_tokens"), u.get("completion_tokens"))
        try:
            text = str(data["choices"][0]["message"]["content"] or "").strip()
        except (KeyError, IndexError, TypeError):
            text = ""
        api_usage.end_attempt(started, ok=bool(text))
    if not text:
        return {"ok": False, "error": "bad_response", "detail": "Grok's answer had no text."}
    return {"ok": True, "text": text, "model": str(data.get("model") or model)}


@router.get("/api/grok/status")
def grok_status() -> dict[str, Any]:
    s = settings_service.get()
    st = _read_status()
    return {
        "enabled": s.grok_enabled, "api_key_set": bool(s.grok_api_key), "model": s.grok_model,
        "verified": bool(st.get("verified")) and st.get("model") == s.grok_model,
        "last_test": st or None,
        "primary_provider": "gemini",
        "automatic_fallback": False,
        "notes": ["Gemini stays the primary provider; Grok is never used automatically.",
                  "The xAI API may charge for usage. MangaVerse allows free tiers only: use Grok only if your "
                  "xAI account has free credits. MangaVerse cannot check your billing."],
    }


@router.post("/api/grok/verify")
def grok_verify() -> dict[str, Any]:
    """Explicit owner action: one tiny text request to prove key + model work."""
    ok, why = readiness()
    if not ok:
        raise HTTPException(status_code=409, detail={
            "error": why, "message": "Save your Grok API key and switch Grok on first. No request was sent."})
    s = settings_service.get()
    res = generate_text("Reply with exactly the word: OK", temperature=0)
    st = {"model": s.grok_model, "tested_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
          "verified": bool(res.get("ok")) and "OK" in str(res.get("text", "")).upper(),
          "error": None if res.get("ok") else res.get("error"),
          "detail": None if res.get("ok") else res.get("detail")}
    _write_status(st)
    return {**st, "reply": res.get("text") if res.get("ok") else None}
