"""One honest check of a newly offered Gemini model (26 Dec).

Kept apart from narration on purpose. Exactly ONE request, only after a click
on "Verify"; never at startup, never repeated. The outcome is written to the
model's own entry in Settings and to the request count, and nowhere else: a new
model that fails starts no pause, and marks neither the key nor another model as
broken (through the usual path a 403 for one model stops every model).

The picture is made here and shows a random number that is not in the text of
the request. Only a reply with that number proves that the model sees pictures;
any other reply, however good, proves text only. No manga page is sent.
"""
from __future__ import annotations

import io
import json
import re
import secrets
import time
from typing import Any

from . import api_usage, gemini_limits
from . import story_service as ss
from .settings import CANDIDATE_GEMINI_MODELS, settings_service

PROMPT = ('This is a test picture. Read the number that is drawn in it. Answer with JSON only: '
          '{"number": "<the digits you see>"}. If you see no picture or cannot read it, answer {"number": ""}.')
# Google's words when a model has no free requests at all for this key.
_NOT_FREE = re.compile(r"free_tier\w*\s*,\s*limit:\s*0(?!\d|\.\d)", re.I)


def test_picture() -> tuple[bytes, str]:
    """A PNG with a random six-digit number, and that number."""
    from PIL import Image, ImageDraw, ImageFont

    number = "".join(secrets.choice("23456789") for _ in range(6))
    im = Image.new("RGB", (640, 240), "white")
    ImageDraw.Draw(im).text((320, 120), number, fill="black", font=ImageFont.load_default(size=130), anchor="mm")
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue(), number


def _number_in(text: str) -> str:
    try:
        data = json.loads(ss._strip_code_fence(text))  # noqa: SLF001
    except ValueError:
        return ""
    return re.sub(r"\s", "", str(data.get("number") or "")) if isinstance(data, dict) else ""


def _ask(key: str, model: str, picture: bytes) -> dict[str, Any]:
    """The one request. ``{"text", "problem"}`` or an error as the app words it."""
    types = ss._genai_types  # noqa: SLF001
    started = api_usage.begin_attempt()
    try:
        resp = gemini_limits.generate_content(
            ss._client(key), model=model,  # noqa: SLF001
            contents=[types.Part.from_text(text=PROMPT), types.Part.from_bytes(data=picture, mime_type="image/png")],
            config_fields={"response_mime_type": "application/json", "temperature": 0.2},  # as narration asks
        )
    except gemini_limits.NotSent as e:
        return ss._not_sent(e.reason, model, e.wait_s)  # noqa: SLF001
    except Exception as e:  # noqa: BLE001 - every failure becomes this model's status
        phase, broken, message = gemini_limits.timeout_phase(e), ss._transport_phase(e), str(e)  # noqa: SLF001
        limit = gemini_limits.request_timeout_s()
        said = gemini_limits.timeout_message(phase, limit) if phase else f"ConnectError: {message}" if broken else message
        out = {"ok": False, **ss._classify_gemini_error(said)}  # noqa: SLF001
        if phase:
            out["timeout"] = {"phase": phase, "limit_s": limit}
        elif _NOT_FREE.search(message):
            out.update(error="not_free", title="Not free with this key",
                       message="Google gives this key no free requests for this model, so MangaVerse does not use it.")
        limited = ss.gemini_quota.is_quota_error(message)
        api_usage.note_attempt_details(op="model_check", model=model, error=f"{type(e).__name__}: {message}", code=out["error"])
        api_usage.end_attempt(started, ok=False, rate_limited=limited)
        return out
    api_usage.capture(resp, image=1)
    api_usage.note_attempt_details(op="model_check", model=model)
    api_usage.end_attempt(started, ok=True)
    return {"ok": True, "text": (getattr(resp, "text", "") or "").strip(), "problem": ss._reply_problem(resp)}  # noqa: SLF001


def check(model: str) -> dict[str, Any]:
    """Check one new model; same answer shape as ``verify_gemini_model``."""
    base = {"model": model, "text_verified": False, "vision_verified": False}
    if model not in CANDIDATE_GEMINI_MODELS:
        return {**base, "status": "invalid_model", "error": "Not one of the new models."}
    key = settings_service.get().gemini_api_key
    if not key:
        return {**base, "status": "not_configured", "error": "No Gemini API key configured."}
    if not ss.GEMINI_AVAILABLE:
        return {**base, "status": "sdk_missing", "error": "google-genai SDK not installed."}
    picture, number = test_picture()
    t0 = time.monotonic()
    with api_usage.feature("model_test"), gemini_limits.explicit_test():
        res = _ask(key, model, picture)
    ms = round((time.monotonic() - t0) * 1000)
    outcome: dict[str, Any] = {}
    if res.get("ok"):
        text = bool(res["text"])
        vision = text and _number_in(res["text"]) == number
        status = "vision_verified" if vision else "vision_failed" if text else "empty_response"
        detail = ("The model read the number in the test picture." if vision
                  else "The model answered, but did not read the number in the test picture. Text only is verified." if text
                  else "Gemini sent an empty answer.")
        error, flags = "" if vision else detail, (text, vision)
    else:
        outcome = ss.test_outcome(res)
        text = vision = False
        status, detail = str(res.get("error") or "error"), "The test got no answer from the model."
        error = str(res.get("detail") or res.get("message") or "")
        # Busy, a time limit or a used-up quota says nothing about the model.
        flags = (None, None) if outcome["temporary"] or res.get("not_sent") else (False, False)
    entry = settings_service.record_model_status(model, text_verified=flags[0], vision_verified=flags[1], status=status,
                                                 error=error, origin=str(outcome.get("origin") or ""), ms=ms)
    return {**base, "text_verified": text, "vision_verified": vision, "status": status, "vision_detail": detail,
            "error": error, "ms": ms, **outcome, "recorded": entry}
