"""Story mode service — page-synchronized narration with optional Gemini vision.

Design rules:
- Gemini (``gemini-3.6-flash`` by default) is the **primary and only active**
  vision provider. xAI Grok is disabled by default and is never called
  automatically.
- No external image is ever transmitted without explicit user consent
  (``consent_mode`` in ``session`` or ``persistent``).
- When no provider is configured, results are honestly reported as
  unavailable. OCR text is never presented as visual understanding.
- OCR text is supplementary context for the vision request, never a
  replacement for the actual page image.

Storage lives under ``data/story/`` as JSON sidecars.
"""
from __future__ import annotations

import asyncio
import contextlib
import difflib
import hashlib
import io
import json
import logging
import re
import threading
import time
import unicodedata
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import DATA_DIR
from .models import (
    AIStorySegment,
    NarrationSegment,
    StoryMemory,
    StoryProgress,
)
from .settings import settings_service
from . import safe_io
from .lettering import drop_drawing_lines
from . import gemini_quota
from . import api_usage
from . import pacing
from . import gemini_health
from . import prose
from . import gemini_limits
from . import narration_log
from .spoken_text import NOTE as LEFT_OUT_NOTE, complete_saved, make_whole, voice_left_out

try:
    from google import genai as _genai
    from google.genai import types as _genai_types

    GEMINI_AVAILABLE = True
except Exception:  # noqa: BLE001
    _genai = None
    _genai_types = None
    GEMINI_AVAILABLE = False

STORY_DIR: Path = DATA_DIR / "story"

# Model ids this build offers. This is a configuration list, NOT a claim that
# Google exposes them or that they accept image input. Vision support is only
# reported after a real page-image test (see ``verify_gemini_model``).
GEMINI_VISION_MODELS = {
    "gemini-3.6-flash",
    "gemini-3.5-flash-lite",
    "gemini-4-hydrogen",
    "gemini-3.8-flash",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _story_path(manga_id: str, name: str) -> Path:
    return STORY_DIR / manga_id / name


_SAFE_TOKEN = re.compile(r"^[a-z]{2,12}$")


def _ai_narration_path(manga_id: str, lang: str, style: str | None = None) -> Path:
    """Per-language (and per-style) cache of AI page narration for a manga.

    The default "natural" style keeps the original file name so narration that
    was generated before styles existed is still found.
    """
    lang = lang if _SAFE_TOKEN.match(lang or "") else "en"
    style = (style or "natural").lower()
    if style == "natural" or not _SAFE_TOKEN.match(style):
        return _story_path(manga_id, f"ai_narration_{lang}.json")
    return _story_path(manga_id, f"ai_narration_{lang}_{style}.json")


_NARRATION_LOCKS: dict[str, asyncio.Lock] = {}


def _tail(text: str, limit: int = 2500) -> str:
    """Keep the running story-so-far bounded (recent context matters most)."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[-limit:]
    dot = cut.find(". ")
    return cut[dot + 2:] if 0 <= dot < 200 else cut


SOUND_CLEAR = 80  # a drawn sound less certain than this is not said aloud
SCRIPT_KINDS = ("narration", "dialogue", "thought", "sfx")
SCRIPT_TONES = ("neutral", "calm", "tense", "sad", "happy", "excited", "angry", "fearful",
                "whisper", "gentle", "playful")


# Placeholder names a model may return instead of null. They are not
# characters, so they are treated as "speaker unknown"; the line is kept.
_PLACEHOLDER_SPEAKERS = {
    "null", "none", "narrator", "unknown", "unidentified", "unknown speaker",
    "unidentified speaker", "unknown character", "unidentified character",
    "n/a", "na", "?", "someone", "anonymous",
}


def _real_speaker(speaker: Any) -> str | None:
    if not isinstance(speaker, str):
        return None
    name = speaker.strip()
    return name if name and name.lower() not in _PLACEHOLDER_SPEAKERS else None


# A speaker given as a description ("Colleague", "Senior Doctor", "the girl")
# is an inference from the picture, not an identification. Measured on a real
# page (2026-12-14): the model gave a two-person exchange to "Doctor" and an
# invented third person "Colleague" (English) and to "Senior/Young Doctor"
# (Hindi, with "me too" on the wrong side), and flagged nothing. Such lines
# are kept as they are and listed in ``uncertain``; names are not flagged.
_DESCRIPTOR_WORDS = {
    "doctor", "colleague", "man", "woman", "boy", "girl", "guy", "lady", "gentleman", "senior", "junior", "young",
    "old", "older", "younger", "elderly", "teacher", "student", "classmate", "friend", "stranger", "person", "people",
    "figure", "voice", "someone", "somebody", "soldier", "guard", "knight", "officer", "policeman", "nurse",
    "surgeon", "intern", "worker", "kid", "child", "mother", "father", "mom", "dad", "brother", "sister", "boss",
    "master", "servant", "villager", "merchant", "customer", "waiter", "driver", "masked", "tall", "short",
    "character", "speaker", "protagonist", "hero", "heroine", "villain", "enemy", "monster", "creature", "crowd",
    "other", "another", "second", "first", "male", "female", "staff", "member", "leader", "assistant", "partner",
    "किरदार", "पात्र", "नायक", "नायिका", "प्रोटैगनिस्ट", "प्रोटैगोनिस्ट", "प्रोटागनिस्ट", "प्रोटागोनिस्ट",
    "डॉक्टर", "लड़का", "लड़की", "आदमी", "औरत", "दोस्त", "साथी", "सीनियर", "जूनियर", "जवान", "बूढ़ा", "टीचर",
    "शिक्षक", "आवाज़", "आवाज", "व्यक्ति", "सर्जन", "नर्स",
}


def _descriptive_speaker(name: str) -> bool:
    low = name.strip().lower()
    if low.startswith(("the ", "a ", "an ", "another ", "one of ")):
        return True
    words = re.findall(r"[a-z]+|[\u0900-\u097f]+", low)
    return any(w in _DESCRIPTOR_WORDS for w in words)


def _calls_own_name(speaker: str, line: str) -> bool:
    """'Haruka, the bell won't ring!' given to Haruka: the line begins by calling
    the very name it was given to (also "민수야, ..."). Names are compared as written."""
    line = line.strip().lstrip("\"'“”‘’「『«¡¿").casefold()
    name = speaker.strip().casefold()
    return bool(name) and re.match(re.escape(name) + r"(?:야|아)?\s*[,、，!！?？…]", line) is not None


# "I", "my name is" ... : such a sentence may well hold the speaker's own name.
_OF_ONESELF = re.compile(
    r"\b(?:i|i'm|i’m|me|my|mine|myself|soy|yo|mi)\b|मैं|मैंने|मेर[ाीे]|मुझ|(?<![\u0900-\u097f])हूँ|[私僕俺]|わたし|ぼく|おれ|我|나는|내가|저는|제가|나의|이름", re.I)


def _speaks_of_own_name(speaker: str, line: str) -> bool:
    """'Kenta rang the bell.' given to Kenta: a sentence about the very person it
    was given to, without any "I" (31 Dec, real answer). A name at the end may
    be a call ("Look, Ken!"): not judged here."""
    name = re.escape(speaker.strip().casefold())
    if len(speaker.strip()) < 2:
        return False
    # Latin and Devanagari names stand as whole words; Japanese, Korean and Chinese ones run on.
    word = re.compile(rf"(?<![a-z\u00c0-\u024f\u0900-\u097f]){name}(?![a-z\u00c0-\u024f\u0900-\u097f])(?=.*\w)")
    return any(word.search(part) and not _OF_ONESELF.search(part)
               for part in re.split(r"[.!?।。！？…\n]+", line.casefold()))


def speaker_doubts(result: dict[str, Any]) -> list[str]:
    """``uncertain`` notes for lines given to a description instead of a
    name (see _DESCRIPTOR_WORDS). The lines themselves are not changed."""
    out: list[str] = [str(x) for x in result.get("speaker_warnings") or []]
    seen: set[str] = set()
    seen_there = {d.get("speaker") for d in result.get("dialogue") or [] if isinstance(d, dict) and d.get("speaker_seen")}
    for coll in (result.get("dialogue"), result.get("script")):
        if not isinstance(coll, list):
            continue
        for item in coll:
            if not isinstance(item, dict):
                continue
            speaker = _real_speaker(item.get("speaker"))
            text = str(item.get("text") or "").strip()
            if not speaker or not text:
                continue
            if _calls_own_name(speaker, text) or _calls_own_name(speaker, str(item.get("translation") or "")):
                note = (f'Speaker not confirmed: "{text[:60]}" was given to "{speaker}", but the line itself calls '
                        "that name, so it is probably said TO that person.")
                if note not in out:
                    out.append(note)
                continue
            if _speaks_of_own_name(speaker, text):
                note = (f'Speaker not confirmed: "{text[:60]}" was given to "{speaker}", but the line itself speaks '
                        "about that person, so somebody else probably says it.")
                if note not in out:
                    out.append(note)
                continue
            if not _descriptive_speaker(speaker) or item.get("speaker_seen") or speaker in seen_there:
                continue  # no name yet, but the picture shows that this person says it
            key = f"{speaker}|{text[:40]}"
            if key in seen:
                continue
            seen.add(key)
            out.append(f'Speaker not confirmed: "{text[:60]}" was given to "{speaker}", a description inferred '
                       "from the picture, not a named character.")
    return out[:6]


def _strip_placeholder_labels(dialogue: Any) -> Any:
    """'Unidentified: text' lines (saved before this fix) -> 'text'."""
    if not isinstance(dialogue, str) or ":" not in dialogue:
        return dialogue
    out = []
    for line in dialogue.split("\n"):
        head, sep, rest = line.partition(":")
        out.append(rest.strip() if sep and _real_speaker(head) is None and head.strip() else line)
    return "\n".join(out)


def _clean_script(script: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(script, list):
        return out
    for part in script[:80]:
        if not isinstance(part, dict):
            continue
        text = str(part.get("text", "")).strip()
        if not text:
            continue
        speaker = part.get("speaker")
        speaker = _real_speaker(speaker)
        kind = str(part.get("kind") or "").strip().lower()
        if kind not in SCRIPT_KINDS:
            kind = "dialogue" if speaker else "narration"
        tone = str(part.get("tone") or "neutral").strip().lower()
        if tone not in SCRIPT_TONES:
            tone = "neutral"
        out.append({"speaker": speaker[:80] if speaker else None, "text": text, "kind": kind, "tone": tone})
    return _spoken_parts(out)


def _spoken_parts(parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """No part without a sound: a lone quotation mark or "?!" (7 of 290 saved
    pages; a real answer of 26 Dec cut its quotes as |asks, "|line|" Tanaka ...|)
    would be handed to a voice as a line of its own. The words stay as they are."""
    if not any(any(c.isalnum() for c in p["text"]) for p in parts):
        return parts
    out = []
    for i, p in enumerate(parts):
        text = p["text"]
        if not p["speaker"] and p["kind"] == "narration":
            if i and parts[i - 1]["speaker"]:  # the end of the line before
                text = re.sub(r"^[\"”’」』]+\s+(?=\S)", "", text)
            if i + 1 < len(parts) and parts[i + 1]["speaker"]:  # the start of the next line
                text = re.sub(r"(?<=[\s,:：，、])[\"“‘「『]+$", "", text).rstrip()
        if any(c.isalnum() for c in text):
            out.append({**p, "text": text})
    return out


def _known_people(items: list[Any]) -> list[dict[str, Any]]:
    """Who is a woman and who a man, from all saved pages together."""
    from . import character_memory as cm

    try:
        return [f for f in cm.gender_facts(cm.cast_from_items(items)) if f.get("gender")]
    except Exception:  # noqa: BLE001 - wording only, never a reason to lose a page
        return []


def as_known(x: dict[str, Any], facts: list[dict[str, Any]], lang: str) -> None:
    """A saved answer the way it is told today (in place; the file stays as it
    is): no line twice, and people called what the pages have established."""
    from . import person_words

    try:
        if isinstance(x.get("script"), list):
            x["script"] = [dict(p) if isinstance(p, dict) else p for p in x["script"]]
            if all(isinstance(p, dict) and {"speaker", "kind", "text"} <= p.keys() for p in x["script"]):
                x["script"] = _spoken_parts(x["script"])
        if isinstance(x.get("dialogue"), list):
            x["dialogue"] = [dict(d) if isinstance(d, dict) else d for d in x["dialogue"]]
        if "cast" not in x and isinstance(x.get("generation_config"), dict):
            x = _Through(x)
        person_words.once(x, lang)
        person_words.call_them(x, facts, lang)
    except Exception:  # noqa: BLE001 - the saved wording is still good to hear
        logging.getLogger("mangaverse").exception("a saved narration could not be brought up to date")


class _Through(dict):  # a page's own fields, its cast looked up in generation_config
    def __init__(self, of: dict[str, Any]) -> None:
        super().__init__(of)
        self.of = of
        super().__setitem__("cast", of["generation_config"].get("cast"))

    def __setitem__(self, k: str, v: Any) -> None:
        super().__setitem__(k, v)
        self.of[k] = v


def present_segments(items: Any, among: list[Any] | None = None) -> Any:
    """Copies of saved AI pages for the app, with placeholder speaker names
    ("Unidentified") shown as an unknown speaker. Nothing is written back.
    ``among``: all saved pages of the book, when ``items`` are only some."""
    if not isinstance(items, list):
        return items
    out = []
    facts = _known_people(among or items)
    for x in items:
        if isinstance(x, dict):
            x = dict(x)
            if isinstance(x.get("script"), list):
                x["script"] = _clean_script(x["script"])
                complete_saved(x, foreign_line(str(x.get("language") or "hi"), x))  # saved before 25 Dec; not the saved file
            x["dialogue"] = _strip_placeholder_labels(x.get("dialogue"))
            as_known(x, facts, str(x.get("language") or ""))
            try:  # pages saved before the gender check: warn, never rewrite
                if "gender_doubts" not in x and "gender_doubts" not in (x.get("generation_config") or {}):
                    from .narration_checks import gender_doubts, page_text_of

                    gd = gender_doubts(x, page_text_of(x))
                    if gd:
                        x["order_check"] = list(x.get("order_check") or []) + [g["message"] for g in gd]
            except Exception:  # noqa: BLE001 - a display warning must never break loading
                pass
            try:  # pages saved before the language check: warn, never rewrite
                lang = str(x.get("language") or "")
                left = foreign_runs(str(x.get("narration") or ""), lang, _names_in(x))
                if left:
                    x["order_check"] = list(x.get("order_check") or []) + [
                        "Dialogue not in the narration language (" + " / ".join(left[:2])
                        + "). Use Regenerate This Page to translate it."]
            except Exception:  # noqa: BLE001 - a display warning must never break loading
                pass
        out.append(x)
    return out


def _read_json(path: Path, default: Any) -> Any:
    """Missing file -> default. A file in use is retried, then raises FileBusy:
    it is never reported as empty, because the narration of a whole chapter is
    read, extended by a page and saved again - "empty" there would replace every
    saved page by the new one (reproduced 22 Dec 2026). An unreadable file is
    kept under another name instead of being overwritten."""
    try:
        return safe_io.read_json(path, default)
    except safe_io.FileCorrupt:
        safe_io.set_aside(path)
        return default


def _write_json(path: Path, data: Any) -> None:
    safe_io.write_json(path, data)


# ---------------------------------------------------------------------------
# Consent
# ---------------------------------------------------------------------------

def _check_consent() -> bool:
    """True only when the user explicitly allowed external image sending."""
    return settings_service.get().consent_mode in ("session", "persistent")


def consent_status() -> dict[str, Any]:
    s = settings_service.get()
    return {
        "granted": s.consent_mode in ("session", "persistent"),
        "mode": s.consent_mode,
    }


# ---------------------------------------------------------------------------
# Provider availability
# ---------------------------------------------------------------------------

def _llm_available() -> bool:
    """True when Gemini is enabled, its SDK is importable, and a key is set."""
    s = settings_service.get()
    return bool(s.gemini_enabled and GEMINI_AVAILABLE and s.gemini_api_key)


# ---------------------------------------------------------------------------
# Actual page image bytes
# ---------------------------------------------------------------------------

def page_image_for_ai(manga_id: str, page_number: int) -> dict[str, Any]:
    """Return the page image the reader shows, for AI vision, with a reason.

    Delegates to :mod:`backend.page_images`, so the assistant uses exactly the
    same page number and image bytes as the reader (cache first, then one-page
    rasterization). On failure returns ``{"ok": False, "error": <reason>}``
    rather than a bare ``None`` so the UI can explain what went wrong.
    """
    from .library import library_service
    from .page_images import page_image_for_ai as _resolve

    entry = library_service.get(manga_id)
    if entry is None:
        return {"ok": False, "error": f"Manga not found: {manga_id}"}
    return _resolve(entry, page_number)


def page_image_error(manga_id: str, page_number: int) -> str:
    """Human-readable reason a page image could not be produced.

    Never raises: this is used on failure paths where we already know the image
    is unavailable and only need to explain why.
    """
    try:
        res = page_image_for_ai(manga_id, page_number)
    except Exception as e:  # noqa: BLE001 - explanation only
        return f"page {page_number} could not be read ({type(e).__name__}: {e})"
    if res.get("ok"):
        return ""
    return str(res.get("error") or f"page {page_number} is unavailable")



def _get_page_image_bytes(
    manga_id: str, page_number: int
) -> tuple[bytes, str, int, int] | None:
    """Backwards-compatible wrapper returning ``(bytes, mime, width, height)``.

    Returns ``None`` when the page cannot be produced — never a placeholder.
    """
    res = page_image_for_ai(manga_id, page_number)
    if not res.get("ok"):
        return None
    return res["bytes"], res["mime_type"], res["width"], res["height"]


# ---------------------------------------------------------------------------
# Gemini vision analysis
# ---------------------------------------------------------------------------

_JSON_INSTRUCTIONS = """You are a manga analyst. You will receive an actual manga
page image plus OCR text as supplementary context. Analyse the IMAGE.

Return ONLY valid JSON with this shape:
{
  "reading_order": "ltr" | "rtl" | "webtoon",
  "overall_visual_description": "short factual description",
  "scene_transition": true|false,
  "panels": [
    {
      "panel_id": "panel_1",
      "bounding_box": {"left": 0, "top": 0, "right": 0, "bottom": 0},
      "reading_order": 1,
      "characters": ["..."],
      "expressions": ["..."],
      "actions": ["..."],
      "visual_description": "...",
      "dialogue": [
        {"text": "...", "speaker_id": null, "bubble_type": "spoken|thought|narration|sound_effect", "confidence": 0.0}
      ]
    }
  ]
}

Rules:
- Coordinates are approximate pixel values on the provided image.
- If a speaker cannot be identified confidently, use null. Never invent a
  speaker, character name, event, or dialogue that the image does not support.
- Mark uncertain observations by lowering confidence; do not fabricate.
"""


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    match = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text


# ---------------------------------------------------------------------------
# Robust Gemini calls: retry on 429 / 503 / 5xx / timeouts
# ---------------------------------------------------------------------------

_RETRYABLE_MARKERS = (
    "429", "500", "502", "503", "504",
    "quota", "rate limit", "rate_limit", "ratelimit", "resource_exhausted",
    "resource exhausted", "overloaded", "unavailable", "temporarily",
    "try again", "timeout", "timed out", "deadline", "deadline_exceeded",
    "internal", "service unavailable",
)


def _is_retryable_error(message: str) -> bool:
    low = (message or "").lower()
    return any(marker in low for marker in _RETRYABLE_MARKERS)


# What each failure means for the user, and what they can do. Shown as is in
# the app; never contains the key or raw provider internals.
GEMINI_ERROR_GUIDANCE: dict[str, dict[str, Any]] = {
    "tries_used": {
        "title": "Gemini did not work after several tries",
        "message": "Gemini gave no usable answer to several requests for this part, so MangaVerse stopped asking (each try may cost quota).",
        "solution": "Your place and everything already prepared are kept. Press Play or Retry when you want to try again.",
        "retry": True,
    },
    "quota_exhausted": {
        "title": "Gemini quota used up",
        "message": "Your Gemini API key has used up its quota (the provider reported a daily/plan limit).",
        "solution": "Check your quota in Google AI Studio, wait for it to reset, or choose another Gemini model "
                    "in Settings → AI Provider. Everything already prepared is kept, and reading and local voices still work.",
        "retry": True,
    },
    "rate_limited": {
        "title": "Too many Gemini requests",
        "message": "Gemini is limiting how fast requests can be made (a per-minute rate limit).",
        "solution": "Wait a minute and press Retry. Prepared pages are kept.",
        "retry": True,
    },
    "quota_or_rate_limit": {
        "title": "Gemini limit reached",
        "message": "Gemini refused the request because a quota or rate limit was reached (HTTP 429).",
        "solution": "Wait a minute and press Retry. If it keeps happening, check your quota in Google AI Studio. "
                    "Prepared pages are kept.",
        "retry": True,
    },
    "service_unavailable": {
        "title": "Gemini is busy",
        "message": "Gemini is temporarily overloaded or unavailable (a provider-side problem).",
        "solution": "Each busy answer may use up daily quota, so MangaVerse stops asking after a few tries. Press Retry later, or pick another "
                    "Gemini model in Settings. Prepared pages are kept.",
        "retry": True,
    },
    "timeout": {
        "title": "Gemini did not answer in time",
        # Not "check your internet": Google had the request (22 Dec: its own 504).
        "message": "Gemini did not finish the answer within the time limit; it is probably overloaded.",
        "solution": "Google may still have counted the request. Press Retry later, or pick another Gemini model in "
                    "Settings. Prepared pages are kept.",
        "retry": True,
    },
    "network_unavailable": {
        "title": "No connection to Gemini",
        "message": "MangaVerse could not reach Gemini. AI features need the internet.",
        "solution": "Check your internet connection, then press Retry. Your library, saved stories, OCR text "
                    "and local voices keep working offline.",
        "retry": True,
    },
    "invalid_key": {
        "title": "Gemini key not accepted",
        "message": "Gemini rejected the API key (invalid, revoked, or not allowed for this model/project).",
        "solution": "Open Settings → AI Provider and enter a new key from Google AI Studio. "
                    "The saved key is never shown.",
        "retry": False,
    },
    "model_unavailable": {
        "title": "Gemini model not available",
        "message": "The selected Gemini model was not found or is not available for this key.",
        "solution": "Choose another model in Settings → AI Provider and press Retry.",
        "retry": True,
    },
    "invalid_request": {
        "title": "Gemini cannot use this request",
        "message": "Gemini refused the content of this request, so sending the same thing again cannot help.",
        "solution": "The other pages are not affected. See the technical details below; for a damaged picture, import "
                    "the page again.",
        "retry": False,
    },
    "invalid_image": {
        "title": "This picture is damaged",
        "message": "The picture file is damaged or incomplete, so nothing was sent to Gemini for it.",
        "solution": "Import this page again. The other pages are not affected.",
        "retry": False,
    },
    "content_blocked": {
        "title": "Gemini declined this page",
        "message": "Gemini's own content rules stopped its answer for this page.",
        "solution": "The other pages are not affected. Go on with the next page, or have this page's own text read.",
        "retry": False,
    },
    "reply_cut_short": {
        "title": "Gemini's answer was cut off",
        "message": "Gemini's answer ended before it was complete, so it was not used.",
        "solution": "Ask again, or send a shorter text.",
        "retry": True,
    },
    "gemini_call_failed": {
        "title": "Gemini request failed",
        "message": "Gemini returned an error MangaVerse does not recognise.",
        "solution": "Press Retry. If it keeps failing, see the technical details below. Prepared pages are kept.",
        "retry": True,
    },
    "untranslated_dialogue": {
        "title": "Dialogue was not translated",
        "message": "Gemini left lines of this page untranslated, also when MangaVerse asked for those lines "
                   "a second time, so the page was not saved as finished.",
        "solution": "Your place and all saved narration are kept. Press Retry to ask once more. If it stays "
                    "like this, another Gemini model in Settings may translate this page better.",
        "retry": True,
    },
}

_SECRET_PATTERNS = (
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"(?i)(key|api_key|apikey|token|access_token)=([^&\s\"']+)"),
    re.compile(r"(?i)bearer\s+[0-9A-Za-z._\-]+"),
    re.compile(r"[A-Za-z]:[\\/]Users[\\/][^\\/\s\"']+"),
    re.compile(r"/(?:home|Users)/[^/\s\"']+"),
)


def redact(text: str) -> str:
    """Strip keys, tokens and personal paths from a provider message."""
    out = text or ""
    for pat in _SECRET_PATTERNS:
        out = pat.sub(lambda m: (m.group(1) + "=[redacted]") if m.re.groups >= 2 else "[redacted]", out)
    return out


def _classify_gemini_error(message: str) -> dict[str, Any]:
    """Map a provider exception message to an honest, stable error label, with
    a plain explanation and a practical next step. Uses the provider's own
    wording: a 429 is called "quota used up" only when it says so."""
    low = (message or "").lower()
    # The HTTP status Google's SDK puts first decides when it is there: numbers
    # inside the text ("... 1503 tokens") are not a status (22 Dec: such a
    # permanent 400 would have been repeated as a busy server).
    m = re.match(r"\s*(\d{3})\b", low)
    http = int(m.group(1)) if m else None
    if http in (400, 413) and not ("api key" in low or "api_key" in low):
        code = "invalid_request"
    elif http in (401, 403):
        code = "invalid_key"
    elif http == 404:
        code = "model_unavailable"
    elif (
        "429" in low or "quota" in low or "rate limit" in low
        or "rate_limit" in low or "ratelimit" in low
        or "resource_exhausted" in low or "resource exhausted" in low
    ):
        stated = gemini_quota.quota_type(message)
        if stated == "RPD":
            code = "quota_exhausted"
        elif stated in ("RPM", "TPM"):
            code = "rate_limited"
        elif "perday" in low or "per day" in low or "per_day" in low or "daily" in low or "billing" in low:
            code = "quota_exhausted"
        elif "perminute" in low or "per minute" in low or "per_minute" in low or "rate limit" in low or "rate_limit" in low:
            code = "rate_limited"
        else:
            code = "quota_or_rate_limit"
    elif any(m in low for m in ("getaddrinfo", "name resolution", "failed to establish", "connection refused",
                                "connecterror", "network is unreachable", "no route to host",
                                "nodename nor servname", "connection reset", "connection aborted")):
        code = "network_unavailable"
    elif http in (408, 504):
        code = "timeout"
    elif (re.match(r"\s*50[02]\b", low) or "internal error" in low  # Google's own fault: temporary
          or "503" in low or "overloaded" in low or "unavailable" in low):
        code = "service_unavailable"
    elif "timeout" in low or "timed out" in low or "deadline" in low:
        code = "timeout"
    elif (
        "api key" in low or "api_key_invalid" in low or "invalid api key" in low
        or "permission" in low or "unauthenticated" in low
        or "401" in low or "403" in low
    ):
        code = "invalid_key"
    elif "not found" in low or "not_found" in low or "404" in low:
        code = "model_unavailable"
    else:
        code = "gemini_call_failed"
    g = GEMINI_ERROR_GUIDANCE[code]
    return {"error": code, "detail": redact(message)[:400], "title": g["title"], "message": g["message"],
            "solution": g["solution"], "retryable": g["retry"]}


def plain_failure(res: dict[str, Any]) -> str:
    """A failed Gemini call in the reader's words: what happened and what to do,
    with the code. Google's own text (JSON) only where the app has no words for it."""
    code = str(res.get("error") or "gemini_call_failed")
    detail = str(res.get("detail") or "").strip()
    if not res.get("message") or code in ("gemini_call_failed", "invalid_request"):
        return f"{code}: {detail}".strip(": ")
    return f"{res['message']} {res.get('solution') or ''}".strip() + f" ({code})"


# Failures that pass by themselves: the reader may ask again after
# ``retry_after_s`` (bounded, frontend lib/geminiRecovery.ts).
OUTAGE_CODES = frozenset({"service_unavailable", "timeout", "network_unavailable"})


# Failures that say nothing about whether the key and the model work.
PASSING_CODES = OUTAGE_CODES | {"rate_limited", "quota_exhausted", "quota_or_rate_limit", "cancelled", "tries_used"}


def test_outcome(res: dict[str, Any]) -> dict[str, Any]:
    """Where the failure of a Settings test came from, for the reader:
    ``google`` = Google answered with an error (``http``); ``no_answer`` = the
    app's own time limit ended the wait; ``network`` = Google was not reached;
    ``app`` = MangaVerse did not send it. ``temporary`` = the earlier
    verification of the model still stands."""
    code = str(res.get("error") or "error")
    detail = str(res.get("detail") or "")
    http = re.match(r"\s*([1-5]\d\d)\b", detail)
    if res.get("not_sent"):
        origin = "app"
    elif isinstance(res.get("timeout"), dict):
        origin = "network" if res["timeout"].get("phase") == "connect" else "no_answer"
    elif code == "network_unavailable":
        origin = "network"
    else:
        origin = "google" if http else "app"
    return {"origin": origin, "http": int(http.group(1)) if http and origin == "google" else None,
            "temporary": code in PASSING_CODES,
            # In Settings there is no Retry button: the test is what is repeated.
            **{k: str(res[k]).replace("ress Retry", "ress Test connection again")
               for k in ("title", "message", "solution") if res.get(k)}}


NOT_GOOGLE = "The answer did not come from Google; perhaps this network wants you to sign in first."


def _not_googles(exc: BaseException) -> bool:
    """What came is not an answer of Google's at all: a hotspot's sign-in page
    or a proxy's own page."""
    return isinstance(exc, json.JSONDecodeError) or type(exc).__name__ == "UnknownApiResponseError"


def _transport_phase(exc: BaseException) -> str | None:
    """A broken connection (not a time limit): "connect" = never sent, "sent" =
    it broke afterwards, so Gemini may have the request. None = not one."""
    if _not_googles(exc):
        return "sent"
    for mod_name in ("httpx2", "httpx"):
        try:
            mod = __import__(mod_name)
        except ImportError:
            continue
        if isinstance(exc, getattr(mod, "ConnectError", ())):
            return "connect"
        if isinstance(exc, getattr(mod, "TransportError", ())):
            return "sent"
    return "connect" if isinstance(exc, ConnectionRefusedError) else "sent" if isinstance(exc, ConnectionError) else None


def _outage(failed: dict[str, Any], delay: float) -> dict[str, Any]:
    return {**failed, "retry_after_s": round(delay, 1)}


_HELD_CODE = {"quota": "quota_exhausted", "key": "invalid_key", "model": "model_unavailable", "rate": "rate_limited",
              "tries": "tries_used"}


# Why MangaVerse waits before it sends: about an EARLIER request, never about
# this one (23 Dec: page 34 was reported as "Gemini did not answer in time"
# although it had never been sent).
_HELD_WHY = {"service_unavailable": "Gemini is too busy to finish earlier requests",
             "timeout": "an earlier request got no answer in time",
             "network_unavailable": "Gemini could not be reached a moment ago"}


def _not_sent(reason: str, model: str | None = None, wait_s: float = 0.0) -> dict[str, Any]:
    """The honest result of a request that was held back: nothing was sent.
    ``error`` is the shared problem it waits for; ``not_sent`` says that it is
    not this request's own failure, so it uses up none of its tries."""
    api_usage.note_not_sent(reason)
    if reason in _HELD_CODE:
        code = _HELD_CODE[reason]
        g = GEMINI_ERROR_GUIDANCE[code]
        solution = g["solution"] + (" If you have already put it right, press Test connection in Settings → AI Provider."
                                    if reason not in ("rate", "tries") else "")
        out = {"ok": False, "error": code, "detail": "Nothing was sent: Gemini has already said this cannot work now.",
               "title": g["title"], "message": g["message"].replace("several requests", f"{narration_log.failed_tries()} requests"), "solution": solution,
               "retryable": g["retry"], "not_sent": True}
        if reason in ("quota", "rate"):
            out["quota"] = gemini_quota.status(model)
        if reason == "rate":
            out["retry_after_s"] = round(max(1.0, wait_s), 1)
        return out
    if reason == "cancelled":
        return {"ok": False, "error": "cancelled", "detail": "The page was left before this request was sent; nothing was sent.",
                "retryable": True, "not_sent": True}
    ahead = gemini_limits.PRIORITY.get() == "ahead"
    code = gemini_health.kind(ahead)  # what is really wrong: busy, no answer, or no connection
    code = code if code in OUTAGE_CODES else "service_unavailable"
    why = "other requests are still running" if reason == "queue" else _HELD_WHY[code]
    return {"ok": False, "error": code, "detail": f"This request was not sent: {why}.",
            "title": "Not sent to Gemini yet",
            "message": f"This has not been sent to Gemini: {why}, so MangaVerse is waiting before it asks.",
            "solution": "It cost nothing from your quota. Press Retry to ask now. Prepared pages are kept.",
            "retryable": True, "not_sent": True,
            "retry_after_s": round(max(1.0, wait_s, gemini_health.remaining(ahead)), 1)}


def _gemini_call_with_retry(fn, **k: Any) -> dict[str, Any]:
    """One request (and at most one quick repeat). When it was the last one this
    part may cost, the result says so at once instead of after another pause."""
    out = _call_with_quick_repeat(fn, **k)
    if (not out.get("ok") and not out.get("not_sent") and out.get("error") in OUTAGE_CODES
            and narration_log.tries_over()):
        g = GEMINI_ERROR_GUIDANCE["tries_used"]
        out = {**out, "error": "tries_used", "cause": out["error"], "title": g["title"],
               "message": g["message"].replace("several requests", f"{narration_log.failed_tries()} requests"), "solution": g["solution"], "retryable": True}
        out.pop("retry_after_s", None)
    return out


def _call_with_quick_repeat(
    fn,
    *,
    max_attempts: int = 2,
    max_delay: float = gemini_limits.SHORT_WAIT_S,
    op: str = "request",
    model: str | None = None,
) -> dict[str, Any]:
    """Run a blocking Gemini call; one quick repeat for a temporary failure.

    Returns ``{"ok": True, "value": ...}`` or ``{"ok": False, "error": ...}``.
    Non-retryable errors (bad key, unknown model) fail immediately.

    Temporary failures share one growing, jittered pause across the whole app
    (gemini_health). Quick retries happen here only at the start of a problem
    and only for a page someone is waiting for; a longer outage is handed back
    with ``retry_after_s``, so no request thread or lock is held through it.
    One quick repeat, not two: a busy answer very likely costs daily quota
    (gemini_health). A Settings test is exactly one request.

    Before anything is sent, gemini_limits.held() is asked: a request that
    cannot succeed (daily quota used up, refused key, unknown model) or that
    would only meet the same outage is not sent at all.

    The request's own time limit (gemini_limits) ends a request that gets no
    answer: a connect timeout (never sent) is retried like a busy server; a
    read/write timeout (Gemini may have it already) is not repeated here.
    """
    ahead = gemini_limits.PRIORITY.get() == "ahead"
    explicit = gemini_limits.EXPLICIT.get()
    testing = explicit == "test"
    # A test of another model says nothing about the model being read with.
    foreign = testing and model is not None and model != settings_service.get().gemini_model
    if testing or gemini_limits.ONE_TRY.get() or gemini_health.in_outage() or (gemini_health.failures(ahead) and (ahead or explicit)):
        max_attempts = 1
    request_id = uuid.uuid4().hex[:12]
    narration_log.set_request(request_id)

    def failed_health(kind: str, hint: float | None = None, *, sent: bool = True) -> float:
        return 0.0 if foreign else gemini_health.note_failure(kind, hint, sent=sent, sent_at=t_sent, ahead=ahead)

    failed: dict[str, Any] = {}
    # When the request really left. Time in MangaVerse's own queue is not
    # time waiting for Gemini (22 Dec: a 503 was taken for old news because
    # its 73 s in the queue were counted as already sent).
    t_sent = time.monotonic()

    def own_pause(result: dict[str, Any]) -> dict[str, Any] | None:
        """An outdated failure starts no common pause: the quick repeat then
        waits by itself. A result: the reader left meanwhile."""
        if gemini_health.remaining() > 0 or foreign or not gemini_health.outdated(t_sent):
            return None  # the common pause is kept by held(), as always
        try:
            gemini_limits.pause(min(max_delay, float(result.get("retry_after_s") or 0)))
        except gemini_limits.NotSent as gone:
            return _not_sent(gone.reason)
        return None

    def log_end(outcome: str, code: str | None = None, http: int | None = None) -> None:
        if not api_usage.shared():
            narration_log.event("request_end", outcome=outcome, code=code, http=http, model=model,
                                gemini_s=(api_usage.answered_at() or time.monotonic()) - t_sent,
                                queue_s=api_usage.gate_wait())

    for attempt in range(max_attempts):
        try:
            hold = gemini_limits.held(model)
            if hold:
                if ahead or hold[0] in ("quota", "key", "model", "tries") or hold[1] > max_delay:
                    raise gemini_limits.NotSent(*hold)
                gemini_limits.pause(hold[1])
            started = api_usage.begin_attempt()
            t_attempt = time.monotonic()
            value = fn()
        except gemini_limits.NotSent as e:
            narration_log.event("held", reason=e.reason, seconds=float(e.wait_s))
            if failed.get("error") == "service_unavailable" and e.reason != "cancelled":
                _quota_failure(message, model, t_sent)  # no quick repeat (Google asked for a longer wait): still shown
            return failed if failed and e.reason != "cancelled" else _not_sent(e.reason, model, e.wait_s)
        except Exception as e:  # noqa: BLE001
            t_sent = api_usage.sent_at() or t_attempt + api_usage.gate_wait()
            if api_usage.shared():
                # The identical request this one waited for failed. It has been
                # counted, and Gemini's state noted, by the one that sent it.
                message = str(e)
                phase = gemini_limits.timeout_phase(e)
                out = _classify_gemini_error(
                    gemini_limits.timeout_message(phase, gemini_limits.request_timeout_s()) if phase
                    else f"ConnectError: {message}" if _transport_phase(e) else message)
                api_usage.note_attempt_details(op=op, model=model, id=request_id, code=out["error"])
                api_usage.end_attempt(started, ok=False)
                failed = {"ok": False, **out}
                if out["error"] in OUTAGE_CODES:
                    failed = _outage(failed, max(1.0, gemini_health.remaining(ahead)))
                elif gemini_quota.is_quota_error(message):
                    failed["quota"] = gemini_quota.parse(message, fallback_model=model)
                return failed
            if attempt:
                api_usage.note_retry()
            # Parts of a streamed answer were kept: only the rest is asked for, by the caller.
            last = attempt == max_attempts - 1 or getattr(gemini_limits.ON_TEXT.get(), "kept", 0) > 0
            phase = gemini_limits.timeout_phase(e)
            trace = {"id": request_id, "attempt": attempt + 1, "priority": explicit or ("ahead" if ahead else "now")}
            if phase is not None:
                limit_s = gemini_limits.limit_of(e)
                log_end("failed", "timeout")
                api_usage.note_attempt_details(op=op, model=model, timeout_phase=phase,
                                               error=f"no answer within the {limit_s:.0f} s limit", code="timeout",
                                               reached="no" if phase == "connect" else "unknown", **trace)
                api_usage.end_attempt(started, ok=False, rate_limited=False)
                if phase != "connect":
                    narration_log.failed_try(no_answer=True)
                retrying = phase == "connect" and not last and not ahead
                gemini_limits.log_timeout(
                    workflow=api_usage.current_feature(), op=op, model=model, phase=phase, limit_s=limit_s,
                    elapsed_s=time.monotonic() - t_sent, attempt=attempt + 1, attempts=max_attempts,
                    retrying=retrying)
                # Not _quota_failure: a time limit is neither a quota limit nor
                # "Gemini overloaded"; it has its own wording in the AI status.
                if not retrying:
                    _note_trouble("network" if phase == "connect" else "timeout", model, t_sent)
                failed = _outage({"ok": False, **_classify_gemini_error(gemini_limits.timeout_message(phase, limit_s)),
                                  "timeout": {"phase": phase, "limit_s": limit_s}},
                                 failed_health("timeout", sent=phase != "connect"))
                if retrying:
                    if (gone := own_pause(failed)) is not None:
                        return gone
                    continue
                return failed
            message = NOT_GOOGLE if _not_googles(e) else str(e)
            broken = _transport_phase(e)
            quota = gemini_quota.is_quota_error(message)
            info = gemini_quota.parse(message) if quota else {}
            wait = info.get("retry_after_seconds")
            info_code = _classify_gemini_error(f"ConnectError: {message}" if broken else message)["error"]
            http = re.match(r"\s*(\d{3})\b", message)
            log_end("rate_limited" if quota else "failed", info_code, int(http.group(1)) if http else None)
            api_usage.note_attempt_details(
                op=op, model=model, error=f"{type(e).__name__}: {message}", retry_after_s=wait, code=info_code,
                reached={"connect": "no", "sent": "unknown"}.get(broken or "", "yes"),
                **({"http": int(http.group(1))} if http else {}),
                **({"quota_type": info.get("quota_type")} if quota else {}), **trace)
            api_usage.end_attempt(started, ok=False, rate_limited=quota)
            if broken != "connect":
                narration_log.failed_try(no_answer=info_code == "timeout")
            if quota:
                pacing.on_rate_limited(wait)
                gemini_limits.note_outcome(rate_limited=True)
                failed = _quota_failure(message, model)
                # Daily quota used up: every retry before the reset fails
                # too, so stop now (no wasted calls, no blocked queue).
                # A per-minute limit that Google says lasts longer than
                # our short backoff: hand it back with Google's delay
                # (the app waits and retries) instead of a doomed call.
                if last or info.get("quota_type") == "RPD" or (wait is not None and wait > max_delay):
                    return failed
                try:
                    gemini_limits.pause(max(min(max_delay, 1.5 * (2 ** attempt)), float(wait or 0)))
                except gemini_limits.NotSent as gone:
                    return _not_sent(gone.reason)
                continue
            failed = ({"ok": False, **_classify_gemini_error(f"ConnectError: {message}")} if broken
                      else {"ok": False, **_classify_gemini_error(message)})
            code = failed["error"]
            if code in OUTAGE_CODES:
                failed = _outage(failed, failed_health(code, gemini_health.provider_delay(e), sent=broken != "connect"))
                # 504: Google worked on it until its own limit; like our own
                # time limit it is not repeated at once.
                if not last and not ahead and broken != "sent" and code != "timeout":
                    if (gone := own_pause(failed)) is not None:
                        return gone
                    continue
            if code == "service_unavailable":
                _quota_failure(message, model, t_sent)  # shown in every reader's AI status
            elif code in ("network_unavailable", "timeout", "invalid_key", "model_unavailable"):
                _note_trouble({"network_unavailable": "network"}.get(code, code), model, t_sent)
            return failed
        t_sent = api_usage.sent_at() or t_attempt + api_usage.gate_wait()
        answered = api_usage.answered_at()
        log_end("ok")
        narration_log.answered()
        if attempt:
            api_usage.note_retry()
        api_usage.note_attempt_details(op=op, model=model, id=request_id, attempt=attempt + 1,
                                       priority=explicit or ("ahead" if ahead else "now"))
        api_usage.end_attempt(started, ok=True)
        if not foreign:
            gemini_health.note_success(answered)
        gemini_quota.note_success(model, sent_at=_sent_at(t_sent),
                                  answered_at=_sent_at(answered) if answered is not None else None)
        pacing.on_success()
        gemini_limits.note_outcome(rate_limited=False)
        return {"ok": True, "value": value}
    return failed


_clock_base = time.time() - time.monotonic()


def _sent_at(t_monotonic: float) -> datetime:
    """Time of day of a monotonic moment. One base for all: converted one by
    one, two moments 1 ms apart could change places (the clocks move in 16 ms
    steps on Windows), and a 503 was then taken for older than the answer
    before it. The base follows a clock that was really set."""
    global _clock_base
    base = time.time() - time.monotonic()
    if abs(base - _clock_base) > 1.0:
        _clock_base = base
    return datetime.fromtimestamp(_clock_base + t_monotonic, timezone.utc)


def _note_trouble(reason: str, model: str | None, t_attempt: float) -> None:
    try:
        gemini_quota.note_trouble(reason, model or settings_service.get().gemini_model, sent_at=_sent_at(t_attempt))
    except Exception:  # noqa: BLE001 - the warning must never break the error path
        pass


def _quota_failure(message: str, model: str | None = None, t_attempt: float | None = None) -> dict[str, Any]:
    """Classify a failed call; a 429 also records the quota warning state."""
    out = {"ok": False, **_classify_gemini_error(message)}
    try:
        quota = gemini_quota.note_failure(message, fallback_model=model or settings_service.get().gemini_model)
    except Exception:  # noqa: BLE001 - the warning must never break the error path
        quota = None
    if quota is not None:
        out["quota"] = quota
    else:
        try:  # Gemini busy / down (not a quota limit): shown in every reader's AI status
            gemini_quota.note_overloaded(message, fallback_model=model or settings_service.get().gemini_model,
                                         sent_at=None if t_attempt is None else _sent_at(t_attempt))
        except Exception:  # noqa: BLE001
            pass
    return out


# One SDK client per key, reused (23 Dec): building a client loads the
# system's certificate store (measured 213 ms) plus a second one for a
# websocket the app never uses - 216-322 ms before EVERY request, Reader and
# Magic alike. Requests set their own timeout (gemini_limits._send_now), so a
# shared client sends exactly the same requests. Keyed by the key's hash and
# the client class (a test's stand-in class never gets a real client); the
# key itself is only held by the client, as before.
_CLIENTS: dict[tuple[str, Any], Any] = {}
_CLIENTS_LOCK = threading.Lock()


def _client(api_key: str) -> Any:
    import hashlib

    # The factory object itself (kept alive by the key, so never confused with
    # a later one at the same address), not its id.
    k = (hashlib.sha256((api_key or "").encode("utf-8")).hexdigest(), _genai.Client)
    with _CLIENTS_LOCK:
        c = _CLIENTS.get(k)
        if c is None:
            if len(_CLIENTS) >= 4:
                _CLIENTS.clear()  # a changed key: old clients are dropped
            c = _CLIENTS[k] = _genai.Client(api_key=api_key)
        return c


def warm_client() -> None:
    """Build the configured key's client ahead of the first request, in the
    background. Local only: creating a client sends nothing."""
    def run() -> None:
        try:
            s = settings_service.get()
            if _genai is not None and s.gemini_api_key:
                _client(s.gemini_api_key)
        except Exception:  # noqa: BLE001 - a warm-up must never matter
            pass
    threading.Thread(target=run, name="gemini-client-warm", daemon=True).start()


def _name(x: Any) -> str:
    return str(getattr(x, "name", None) or x or "").upper().rsplit(".", 1)[-1]


_BLOCKED = frozenset({"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"})


def _reply_problem(resp: Any) -> str | None:
    """Google's own word on why a reply is missing or cut: "content_blocked"
    (asking again gives the same) or "reply_cut_short"; None = complete."""
    if _name(getattr(getattr(resp, "prompt_feedback", None), "block_reason", None)) in _BLOCKED | {"OTHER"}:
        return "content_blocked"
    cands = getattr(resp, "candidates", None)
    reason = _name(getattr(cands[0], "finish_reason", None)) if isinstance(cands, (list, tuple)) and cands else ""
    return "content_blocked" if reason in _BLOCKED else "reply_cut_short" if reason == "MAX_TOKENS" else None


# Picture types Gemini accepts; anything else is converted here, not refused there.
_GEMINI_IMAGES = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "HEIF": "image/heif"}
MAX_REQUEST_IMAGE_BYTES = 14_000_000  # all pictures of one request (Google's inline limit is 20 MB, sent as base64)


def _checked_pictures(pics: list[tuple[bytes, str]]) -> list[tuple[bytes, str]] | None:
    """The pictures as Gemini can read them, or None when one is damaged.
    Local only. A good JPEG / PNG / WebP is returned byte for byte; the type
    sent is the file's real one, whatever its name says."""
    import io

    from PIL import Image as _Image

    share = MAX_REQUEST_IMAGE_BYTES // max(1, len(pics))
    out = []
    for data, _mime in pics:
        try:
            with _Image.open(io.BytesIO(data)) as im:
                fmt = im.format or ""
                if fmt == "JPEG" and len(data) <= share:
                    im.draft("RGB", (max(1, im.width // 8), max(1, im.height // 8)))  # reads it all, decodes small: fast
                im.load()  # a cut-off or damaged file fails here
                if fmt not in _GEMINI_IMAGES or len(data) > share:
                    im = im.convert("RGB")
                    for quality in (92, 85, 75, 60):
                        buf = io.BytesIO()
                        im.save(buf, "JPEG", quality=quality)
                        if buf.tell() <= share:
                            break
                    data, fmt = buf.getvalue(), "JPEG"
        except Exception:  # noqa: BLE001 - unreadable here = unreadable there
            return None
        out.append((data, _GEMINI_IMAGES[fmt]))
    return out


def _invalid_image() -> dict[str, Any]:
    api_usage.note_local_invalid()
    g = GEMINI_ERROR_GUIDANCE["invalid_image"]
    return {"ok": False, "error": "invalid_image", "detail": g["message"], "title": g["title"], "message": g["message"],
            "solution": g["solution"], "retryable": False, "not_sent": True}


def _gemini_generate_text(
    api_key: str, model_name: str, prompt: str
) -> dict[str, Any]:
    """Blocking text-only Gemini call with retry (translation, assistant, key test).
    An answer Google stopped or cut is an error, never shown or saved as whole."""
    problem: list[str | None] = [None]

    def _call() -> str:
        client = _client(api_key)
        resp = gemini_limits.generate_content(client, model=model_name, contents=prompt)
        api_usage.capture(resp)
        problem[0] = _reply_problem(resp)
        return (getattr(resp, "text", "") or "").strip()

    res = _gemini_call_with_retry(_call, op="text", model=model_name)
    if not res.get("ok"):
        return res
    if problem[0]:
        return _unfinished(problem[0])
    return {"ok": True, "text": res["value"], "model": model_name}


def _unfinished(problem: str) -> dict[str, Any]:
    """Google's own word that the answer is not whole (``_reply_problem``), as an error."""
    api_usage.note_unusable()
    g = GEMINI_ERROR_GUIDANCE[problem]
    if problem == "content_blocked":  # here it is a text or a question, not a page of a story
        g = {**g, "message": "Gemini's own content rules stopped its answer, so there is no complete answer to show.",
             "solution": "Asking the same again usually gives the same. The rest of the app is not affected."}
    return {"ok": False, "error": problem, "detail": g["message"], "title": g["title"], "message": g["message"],
            "solution": g["solution"], "retryable": g["retry"]}


def _gemini_generate_with_image(
    *,
    api_key: str,
    model_name: str,
    prompt: str,
    image_bytes: bytes,
    mime_type: str,
    temperature: float = 0.3,
) -> dict[str, Any]:
    """Blocking Gemini **vision** call returning plain text, with retry.

    Sends exactly one page image plus the prompt — never the whole PDF. Returns
    ``{"ok": True, "text": ...}`` or an honest error dict.
    """
    checked = _checked_pictures([(image_bytes, mime_type)])
    if checked is None:
        return _invalid_image()
    image_bytes, mime_type = checked[0]
    problem: list[str | None] = [None]

    def _call() -> str:
        client = _client(api_key)
        parts = [
            _genai_types.Part.from_text(text=prompt),
            _genai_types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
        ]
        resp = gemini_limits.generate_content(
            client, model=model_name, contents=parts, config_fields={"temperature": temperature}
        )
        api_usage.capture(resp, image=True)
        problem[0] = _reply_problem(resp)
        return (getattr(resp, "text", "") or "").strip()

    res = _gemini_call_with_retry(_call, op="vision", model=model_name)
    if not res.get("ok"):
        return res
    if problem[0]:
        return _unfinished(problem[0])
    text = res["value"]
    if not text:
        return {"error": "empty_response", "detail": "Gemini returned no text."}
    return {"ok": True, "text": text, "model": model_name}


def _gemini_generate_json(
    *,
    api_key: str,
    model_name: str,
    prompt: str,
    image_bytes: bytes | None = None,
    mime_type: str | None = None,
    temperature: float = 0.2,
    images: list[tuple[bytes, str]] | None = None,
    max_tokens: int | None = None,
) -> dict[str, Any]:
    """Blocking Gemini call returning parsed JSON, with retry + honest errors.
    ``images``: several pictures in one request, attached in this order
    (Magic Copy-Paste picture groups); ``image_bytes`` is the usual one."""
    pics = [(b, m) for b, m in (images or []) if b] or ([(image_bytes, mime_type or "image/jpeg")] if image_bytes else [])
    if image_bytes is not None or images:
        checked = _checked_pictures(pics) if pics else None
        if checked is None:
            return _invalid_image()
        pics = checked
    problem: list[str | None] = [None]

    def _call() -> str:
        client = _client(api_key)
        parts = [_genai_types.Part.from_text(text=prompt)]
        for data, mime in pics:
            parts.append(_genai_types.Part.from_bytes(data=data, mime_type=mime or "image/jpeg"))
        resp = gemini_limits.generate_content(
            client, model=model_name, contents=parts,
            config_fields={"response_mime_type": "application/json", "temperature": temperature,
                           **({"max_output_tokens": max_tokens} if max_tokens else {})},
        )
        api_usage.capture(resp, image=len(pics))
        problem[0] = _reply_problem(resp)
        return (getattr(resp, "text", "") or "").strip()

    res = _gemini_call_with_retry(_call, op="json_vision" if pics else "json", model=model_name)
    if not res.get("ok"):
        return res
    text = res["value"]
    if problem[0] == "content_blocked" and not text:
        api_usage.note_unusable()
        g = GEMINI_ERROR_GUIDANCE["content_blocked"]
        return {"error": "content_blocked", "detail": g["message"], "message": g["message"]}
    if not text:
        api_usage.note_unusable()
        return {"error": "empty_response", "detail": "Gemini returned no text."}
    try:
        # strict=False: a line break written as it is inside a sentence is no reason to lose the answer
        data = json.loads(_strip_code_fence(text), strict=False)
    except json.JSONDecodeError:
        api_usage.note_unusable()
        if problem[0] == "reply_cut_short":
            return {"error": "reply_cut_short", "detail": "Gemini's reply was cut off before its end, so it was not used."}
        if problem[0] == "content_blocked":  # stopped in the middle: asking again gives the same
            g = GEMINI_ERROR_GUIDANCE["content_blocked"]
            return {"error": "content_blocked", "detail": g["message"], "message": g["message"]}
        return {
            "error": "json_parse_failed",
            "detail": "Gemini response was not valid JSON.",
            "raw": text[:1000],
        }
    if isinstance(data, list) and data and all(isinstance(x, dict) for x in data):
        # The parts themselves without the object around them.
        if len(data) == 1 and "picture" not in data[0]:
            data = data[0]
        elif all("narration" in x for x in data):
            data = {"pictures": data}
    if not isinstance(data, dict):
        api_usage.note_unusable()
        return {"error": "bad_shape", "detail": "Gemini response was not a JSON object."}
    data["_model"] = model_name
    return data


def _gemini_vision_analyze(
    manga_id: str,
    chapter_id: str | None,
    page_number: int,
    ocr_text: str,
    lang: str = "en",
    model_override: str | None = None,
) -> dict[str, Any]:
    """Send the real page image + OCR context to Gemini. Returns a dict."""
    s = settings_service.get()
    if not s.gemini_api_key:
        return {"error": "no_api_key", "detail": "No Gemini API key configured."}
    if not GEMINI_AVAILABLE:
        return {"error": "sdk_missing", "detail": "google-genai SDK not installed."}
    if not _check_consent():
        return {"error": "no_consent", "detail": "External image consent not granted."}

    # Use the patchable wrapper so tests and callers can substitute a page image;
    # the shared resolver behind it is what the reader endpoint uses too.
    image = _get_page_image_bytes(manga_id, page_number)
    if image is None:
        return {
            "error": "image_unavailable",
            "detail": f"Could not get page {page_number} image: {page_image_error(manga_id, page_number)}",
        }
    image_bytes, mime_type, _w, _h = image

    model_name = model_override or s.gemini_model or "gemini-3.6-flash"
    lang_note = (
        f"For narration text fields: {language_instruction(lang)}" if lang in ("hi", "hindi", "hinglish") else ""
    )

    prompt = (
        f"{_JSON_INSTRUCTIONS}\n{lang_note}\n\n"
        f"OCR text (supplementary, may be incomplete or wrong):\n"
        f"{ocr_text.strip() if ocr_text and ocr_text.strip() else '(none)'}"
    )

    with api_usage.feature("page_analysis"):
        return _gemini_generate_json(
            api_key=s.gemini_api_key,
            model_name=model_name,
            prompt=prompt,
            image_bytes=image_bytes,
            mime_type=mime_type,
            temperature=0.2,
        )


def verify_gemini_model(
    model: str,
    manga_id: str | None = None,
    page_number: int = 1,
    lang: str = "en",
) -> dict[str, Any]:
    """Test one specific Gemini model and record the honest result.

    Step 1: a real text call proves the model id + key are accepted.
    Step 2: if image consent is granted and a page is available, a real image
    call proves vision input works for this model.

    Nothing is reported as verified unless the provider actually responded.
    Results are persisted in ``settings.gemini_model_status``.
    """
    s = settings_service.get()
    model = (model or "").strip()
    if not model:
        return {
            "model": model, "text_verified": False, "vision_verified": False,
            "status": "invalid_model", "error": "Empty model id.",
        }
    if not s.gemini_api_key:
        return {
            "model": model, "text_verified": False, "vision_verified": False,
            "status": "not_configured", "error": "No Gemini API key configured.",
        }
    if not GEMINI_AVAILABLE:
        return {
            "model": model, "text_verified": False, "vision_verified": False,
            "status": "sdk_missing", "error": "google-genai SDK not installed.",
        }

    # Step 1 — text call (also proves API compatibility for this model id).
    t0 = time.monotonic()
    with api_usage.feature("model_test"), gemini_limits.explicit_test():
        text_res = _gemini_generate_text(
            s.gemini_api_key, model, "Reply with exactly the word: OK"
        )
    ms = round((time.monotonic() - t0) * 1000)
    # An answer stopped or cut by Google still proves the key and the model.
    text_ok = bool(text_res.get("ok")) or text_res.get("error") in ("content_blocked", "reply_cut_short")
    outcome = {} if text_ok else test_outcome(text_res)
    # None = no picture was tested (or Gemini was only busy): what was verified
    # before still stands (23 Dec: Verify without a manga id erased it).
    vision_flag: bool | None = None if text_ok or outcome["temporary"] else False
    status = "connected" if text_ok else str(text_res.get("error", "error"))
    error = "" if text_ok else str(text_res.get("detail", ""))

    vision_verified = False
    vision_detail = ""
    if text_ok:
        if s.consent_mode not in ("session", "persistent"):
            vision_detail = (
                "Text call succeeded; image consent is not granted, so vision was "
                "not tested."
            )
        elif not manga_id:
            vision_detail = "Text call succeeded; no manga page supplied for a vision test."
        else:
            with api_usage.feature("model_test"), gemini_limits.explicit_test():
                vision = _gemini_vision_analyze(
                    manga_id, None, int(page_number or 1), "", lang,
                    model_override=model,
                )
            if "error" in vision:
                status = str(vision.get("error", status))
                error = error or str(vision.get("detail", ""))
                outcome = test_outcome(vision)
                vision_flag = None if outcome["temporary"] else False
                vision_detail = f"Vision failed: {status} — {error}".strip()
            else:
                vision_verified = vision_flag = True
                status = "vision_verified"
                vision_detail = "Text call and real image call both succeeded."

    entry = settings_service.record_model_status(
        model,
        text_verified=True if text_ok else None if outcome["temporary"] else False,
        vision_verified=vision_flag,
        status=status,
        error=error,
        origin=str(outcome.get("origin") or ""),
        ms=ms,
    )
    return {
        "model": model,
        "text_verified": text_ok,
        "vision_verified": vision_verified,
        "status": status,
        "reply": str(text_res.get("text", ""))[:80] if text_ok else "",
        "vision_detail": vision_detail,
        "error": error,
        "ms": ms,
        **outcome,
        "recorded": entry,
    }


# ---------------------------------------------------------------------------
# Human-like page narration (continuous, page-by-page)
# ---------------------------------------------------------------------------

_LOOK_SAID = """("the person with the flat hat"; Hindi:
   "चपटी टोपी वाला व्यक्ति";"""
_NARRATION_PROMPT = """You are a master storyteller narrating a manga to a listener,
one page at a time. You receive ONE manga page image and its OCR text (OCR may be
incomplete or wrong), plus a one-line summary of the story so far.

Write THIS page's narration as natural, human storytelling prose — like a skilled
audiobook narrator describing a scene:
- Present tense. Vivid but faithful to the page. Length follows the page: a quiet
  page needs 2 or 3 sentences, a page full of dialogue needs as many as it takes.
- Describe what is happening, who is present, what they do and what can be seen of
  their faces - ONLY what is drawn here.
- LOOK FIRST, then tell. Fill "seen" before you write a word of the narration: for each
  person, the face exactly as drawn (brows, eyes, mouth, sweat, tears) and the body
  (posture, hands, where they look, movement). A face or part of it that is cut off, turned
  away, in shadow or covered by a bubble is "not visible"; never complete it from memory or
  from an earlier picture.
- Every sentence of your own must rest on "seen" or on the words of this page. A smile only
  where the mouth is drawn smiling; anger, fear, shock, pain only where the drawn face or
  body, or the person's own words here, clearly show it. If a face can mean several things,
  tell what is drawn ("his brows are drawn together", "his mouth is wide open") and do not
  name a feeling. Never tell what nobody can see: satisfaction, confidence, carelessness,
  hesitation, a plan, or "as if he had expected it".
- "sounds" is filled right after "seen": every sound effect drawn on the page, letter by
  letter, large or small, also when it lies over the artwork or in colour. Search the whole
  drawing for them once more; every one of them is also a "dialogue" line of type "sfx".
- How something happens needs proof as well. Standing or walking, stepping back, fast,
  easily, from behind: only when it is drawn. Drawn footsteps mean the person is walking.
  Say that a line is shouted, whispered or mocking only when the lettering, the bubble's
  shape or the face shows it; otherwise the person "says" or "asks" it.
- Say WHO. On every page the first sentence about a person names them (their name, or the
  same person as in the notes), and so does the sentence before a thought: "<name> के मन में
  खयाल आता है", never just "मन में खयाल आता है". Neutral about gender never means leaving the
  person out. After that a pronoun or a varied sentence is fine; do not begin every sentence
  with the name.
- The labels of the notes ("protagonist", "the parent in the green coat") are for checking.
  In the narration say them the way a storyteller does, in the narration language, and the
  same way on every page. As long as the lead has no name, that is "मुख्य किरदार" in Hindi and
  "the main character" in English, never the word "protagonist"; once the name is known, use
  the name. One name keeps ONE spelling on every page.
- Lead into lines the way people tell a story, not with the same words each time: after a
  look or a movement that is drawn the line can simply follow, and in a quick exchange the
  speaker need not be named again when it stays clear who talks. Never leave the listener
  unsure who speaks, and never put in a manner of speaking that is not drawn.
- Before you finish, read each of your own sentences against "seen". Replace what has no
  proof there with something that is drawn (a hand, a glance, a movement, clothes, the
  place), so the telling stays just as full.
- VOICE EVERY readable line of the page in the narration, in reading order: every
  spoken line, thought, caption and text a character reads aloud, each translated
  in full and in quotes. Never summarise, paraphrase away or skip a line, however
  short ("Eh...", "Ouch!"). Sound effects may be described instead of quoted.
  Attribute a line to a speaker only when the speaker is clearly identifiable.
- Speaker evidence: the bubble's tail pointing at a character, a name written or
  said on the page, or a speech style (e.g. 僕 / 俺 / オレ, polite or rough forms)
  matching a character already established. Count the people actually drawn:
  NEVER create an extra person to hold a line. If you are not sure who says a
  line, use null for its speaker and add that line to "uncertain". A name that a line
  calls out ("Ken, look!", "ケン、見て") is the LISTENER, never the one who says that line, nor is a
  person the line tells about ("Ken rang the bell"),
  and it does not tell which of the drawn people Ken is. A line like
  "me too" belongs to the person answering, not to the one who spoke first.
  Bubbles of different people stay different lines, also when they are short or follow each
  other quickly: never join them into one quote said together ("they ask ..."), and never turn
  one person's "I"/"me" into "we"/"us". When it is not known who speaks, tell them as two
  voices ("one of them ... ", "the other answers ...") without naming anybody.
- Names: use a name only when it is written or said on this page, listed among the
  known characters, or used in the story so far. Never add a surname, full name or
  identity from outside knowledge of the work; an unnamed person is described
  ("his younger brother", "the girl").
  A name written by sound (kana, hangul) is spelled by exactly those sounds, syllable by
  syllable, the same on every page (ミサキ = Misaki = मिसाकी); never replace it with an
  ordinary word that only sounds or looks similar.
- Point of view: Japanese, Chinese and Korean often leave the subject out. Decide
  who "I", "you" and "he/she" are from the speaker and the scene, and keep each
  speaker's own point of view (a character talking about their own feelings says
  "I", not "he"). First-person captions are a character's own words (inner
  monologue): voice them in quotes as that character's words. Never mix "I" and
  "he" for the same person in your own narration.
- Gender: know whether each person is a woman or a man, and say so - from evidence:
  (1) the character notes; (2) words on the page (she/he said about them, lady/sir, Mrs/Mr,
  mother/father, 彼女/彼, 그녀, 엄마/아빠, 女士/先生, 少女/男子); (3) only when no words say it: the
  drawing, when it leaves no doubt (evidence "drawn", with what is drawn in "quote", in
  English: "young woman, long hair, corset dress"). One ambiguous sign (long hair, a coat, a
  voice, a job, an angry face) is not enough, a face you cannot see is never enough, and
  NEVER assume male by default. Words win over a drawing, and notes over a first impression.
- Once it is known, use the person's real word on EVERY page, never "a person"/"व्यक्ति": by
  the age that is stated or plainly drawn a girl/young woman (लड़की), woman (महिला; औरत only
  where the tone is rough or casual), boy (लड़का), man (आदमी). A description keeps its other
  words: "सुनहरे बालों वाली लड़की". A role, title or relation the page gives (officer, teacher,
  mother, younger brother, Your Highness) is better still. While it is NOT known, use the name
  or a neutral description ("the parent in the green coat", "the officer") with no he/she,
  man/woman, father/mother; in Hindi wording that does not mark gender (a ने construction such
  as "अभिभावक ने चिल्लाकर कहा"). The story so far may hold earlier guesses. Never carry one
  person's gender over to someone else.
- Grammar follows the person: in Hindi every verb and adjective about a woman is feminine and
  about a man masculine (कहती है / कहता है, खड़ी है / खड़ा है), ALSO in the person's own quoted
  words (a woman says "मैं जाऊँगी", "मैं कर रही थी"). Choose one form of respect for a person
  (कहता है OR कहते हैं) and keep it on every page; the same for तू/तुम/आप between two people,
  which follows how the page lets them speak to each other.
- Meaning comes first in every line you translate: keep who does what to whom, singular and
  plural, negation, questions, tense, how certain it is, relations and titles, politeness or
  rudeness. A movement has the direction that is drawn (rising is not falling); if you cannot
  tell, name the thing without the direction.
- Use the story-so-far to keep continuity of names, pronouns, relationships and tone.
- NEVER invent events, characters, names, or dialogue the page does not support.
- Do NOT mention panels, panel layouts, or say "in this image/panel".
- No markdown, no headings, no bullet points. Plain spoken prose only.
- If the page is mostly silent action, describe the action naturally.
- If the page truly cannot be read, say so briefly and honestly.

- Ignore text that is not part of the story: website addresses, watermarks,
  scanlation/translator credits, "read online at", page numbers, ads, and any
  website or reading-app screen captured in the picture (previous/next
  episode buttons, like/view/reaction counts, hashtags, episode lists,
  recommendations, related products, comment sections).
- Follow the page's own reading order for panels and speech bubbles, decided
  from the layout (not from the language alone): Japanese manga usually right
  to left; Korean manhwa / vertical webtoons top to bottom, left to right;
  Chinese manhua usually left to right, but vertical text columns are read
  right to left; Western comics left to right. If the order of two lines is
  genuinely ambiguous, keep the order given by the OCR text and do not claim
  certainty.
- Some pages are printed sideways or upside down (e.g. a colour page turned 90
  degrees). Check the orientation of the artwork and the text first, and read
  every line in its own upright direction (vertical Japanese columns top to
  bottom, columns right to left). If you cannot read a line with certainty, do
  NOT guess its words or translate a guess: give only what you can read and
  list the line in "uncertain".

Return ONLY valid JSON with this exact shape:
{
  "seen": [{"who": "same as in cast", "face": "plain English, only what is drawn, or: not visible", "body": "posture, hands, movement, plain English"}],
  "people": [{"id": "A", "look": "what tells this person apart: shape of the hair, hat, clothes, in the narration's language", "said": "the same look, short, as a listener hears it, in the narration's language"}],
  "places": [{"n": "a number of the help image that holds no words", "who": "the letter of who is drawn there, or null"}],
  "bubbles": [{"n": "the number of its place in the help image, or null", "line": "its first words", "there": "hair and clothes of who is seen at the end of its tail, in the narration's language, or nobody; never a letter", "by": "A, or null"}],
  "called": [{"line": "its first words", "said_by": "A", "name": "a name or title in this line", "how": "calls | speaks of | own name", "is": "B, or null"}],
  "who": {"A": "same as in cast, in the narration's language", "B": "..."},
  "sounds": ["every drawn sound effect, exactly as lettered; [] when there is none"],
  "narration": "natural spoken prose for this page",
  "script": [{"speaker": "name or null for the narrator", "text": "the spoken part", "kind": "narration|dialogue|thought|sfx", "tone": "neutral"}],
  "dialogue": [{"speaker": "name or null", "text": "exact readable line", "translation": "the same line in the narration language", "type": "spoken|thought|narration|sfx", "panel": 1}],
  "characters": ["character names or short descriptions present"],
  "cast": [{"who": "name, or the same description each time (with a gender word only when it is known)", "before": "the notes' name for the same person when yours is different now, else empty", "gender": "female|male|unknown", "evidence": "text|notes|drawn|none", "quote": "text: the exact words on this page that state it; drawn: what is drawn; else empty"}],
  "summary": "one short sentence capturing this page, carried into the next page",
  "scene_transition": true,
  "uncertain": ["anything you could not read or attribute confidently"],
  "reading_order": {"panels": 1, "confidence": "high|medium|low", "note": "why, only when not high"}
}
"seen" comes first and is short, in English, for checking only: it is never read aloud.
Use [] when nobody is drawn.
"people", "bubbles", "called" and "who" settle WHO SPEAKS before you tell anything; they are never
read aloud. Work them out in this order, from the drawing:
1. "people": everybody drawn, each once, with a letter and the look. The same look is the same
   person in every panel. No names here, also not in "said" ("the person with the flat hat"; Hindi:
   "चपटी टोपी वाला व्यक्ति"; no brackets, no English in Hindi letters). Each "said" fits only one person.
   "places": one entry for EVERY number that the note on the help image names as holding no words, before
   you go on to the bubbles; [] only when the note names none.
2. "bubbles": every speech and thought bubble, each once. Follow its tail
   (the small circles of a thought) to the end, write in "there" what the person drawn right there
   looks like (hair, clothes: words, not a letter), and only then the letter of the person who looks like that. Look anew for each
   bubble; never go by turns, by who stands nearest or by what the words suggest. null when the tail
   leads to nobody who is drawn (a voice from outside the picture) or nothing shows who speaks.
3. "called": every name or title said in a line. First write in "said_by" who says that line (from
   "bubbles"), then whose name it is. A line that calls a name is said TO that person: "is" is then
   never the letter in "said_by" ("Ken, look!" said by A: Ken is B, never A). null when it is not clear who.
4. "who": how each person is called from here on: the name from "called", or from the notes when the
   look given there is this person's look; otherwise exactly the "said" of this letter, never "the
   other person". Two letters never have the same name.
The letters are only for this working out: everywhere else people are called as in "who".
The speakers in "narration", "script" and "dialogue" are exactly these; two people never change
places on the way. With three or more people the narration never says "one", "another", "the second"
or "the third person" for a speaker: nobody could tell who that is. It uses the words of "who".
"dialogue" lists every readable line (captions, speech, thoughts, sound effects)
in this page's reading order. "panel" is the number of the panel the line is in,
counting the panels in reading order (1 = first panel read); use null when the
page has no panels or you cannot tell. "reading_order.confidence" is "low" when
the order of panels or bubbles is genuinely ambiguous; say why in "note". A text page
without panels (a novel or prose page) has "panels": 0 and is judged only on the order of
its paragraphs - having no panels is not a reason for low confidence.
"cast" lists every person shown or speaking; reuse the "who" of the character notes for
the same person. "gender" is "female"/"male" only with evidence "text" (quote = the
page's own words, as read or translated), "notes" or "drawn"; otherwise "unknown". "summary"
names people the same way and uses he/she only for a known gender. It tells what happens
and what is said, not faces or feelings: they would be copied into later pages.
"script" is the same narration split into ordered parts so a player can voice
quoted lines with a character voice: narrator parts use speaker null, and a
quoted line uses the speaker's name ONLY if that speaker is clearly identified.
Joined in order, the script parts must say the same thing as "narration".
"tone" tells the voice player how to deliver a part. Use exactly one of:
neutral, calm, tense, sad, happy, excited, angry, fearful, whisper, gentle, playful.
Choose a tone ONLY when the page supports it (facial expression, body language,
punctuation, sound effects, the situation shown); otherwise use "neutral".
The tone changes delivery only - never add emotions to the words themselves
that the page does not show.
"""

# Owner preference: Hindi narration is natural spoken HINGLISH (not formal /
# "shuddh" Hindi), told like a human storyteller. Hindi words stay in
# Devanagari so Hindi voices (Mithi, hi-IN browser voices) pronounce them;
# everyday English words stay in English letters, as people actually speak.
HINGLISH_INSTRUCTION = (
    "Language: Hindi, written in Devanagari letters: always \"वह कहता है\", never \"woh kehta hai\". Its style "
    "is natural, conversational HINGLISH, the way people in India really talk "
    "when telling a story to a friend. Write Hindi words in Devanagari and keep everyday "
    "English words in English letters where a Hindi speaker would naturally use them "
    "(for example: \"वो अचानक रुक गया, जैसे कुछ तो गड़बड़ है।\", "
    "\"उसका पूरा plan fail हो गया।\", \"उसने phone उठाया और बाहर भागा।\"). "
    "English letters are ONLY for real English words: a Hindi or Urdu word is always written in "
    "Devanagari, never spelled out in English letters (गड़बड़, शक्ल, मज़ा, घबराहट - not gadbad, "
    "shakal, maza, ghabraahat), because the Hindi voice reads English letters as English. "
    "Use an English word only where Hindi speakers really say it in English (plan, phone, "
    "shock); an ordinary thing with an everyday Hindi word stays Hindi (दरवाज़ा not door, किताब not "
    "book, रोशनी not light). An English word is never spelled in Devanagari (confident, not "
    "कॉन्फिडेंट), and one word keeps one spelling. A line that is printed in English is translated "
    "like any other line; only its real everyday English words stay. "
    "Hindi carries the sentence: most sentences need NO English word at all, and a line translated from "
    "Japanese, Chinese or Korean gets none unless the page itself has it. Say कोशिश not try or attempt, रास्ता "
    "not option, दिखावा not pretend, अनुभव not experience, आवाज़ not voice, ताकतवर not powerful, आज़ादी not freedom, "
    "दुनिया not world, लड़की not girl, धुंध not fog, मतलब की बात not main point. Time, "
    "clothes, colours, places and feelings are always said in Hindi (पिछले हफ़्ते not पिछले week, टोपी not hat, "
    "फाटक not gate, स्लेटी not grey, स्कूल के बाद, उसे अफ़सोस हुआ not sorry महसूस हुआ); a relation Hindi cannot name without "
    "guessing (aunt, cousin) may stay. Go through every sentence once more and put the Hindi word wherever there "
    "is an everyday one. When a sentence is about two people, name one of them instead of \"उसे उसके लिए\" "
    "(\"क्लारा समझ गई कि माली को उस पर तरस आ रहा है\"). Names, titles and terms of the "
    "story (Beyonder, Sequence 9) stay as the page has them. "
    "Avoid formal, bookish or Sanskrit-heavy Hindi (say 'लेकिन/पर' not 'परंतु', 'शुरू' not "
    "'प्रारंभ', 'मदद' not 'सहायता'). Don't force English either: use it only where it sounds "
    "natural. Keep character names the same, written in Devanagari as listeners say them. Quoted dialogue is also rendered in natural "
    "Hinglish with the same meaning; never add words that change what was said."
)

# Separate "Hindi" mode (owner request 2026-12-07): everyday spoken Hindi in
# Devanagari, for listeners who want Hindi rather than Hinglish. "hi" keeps its
# original meaning (Hinglish) so existing cached stories stay valid.
SPOKEN_HINDI_INSTRUCTION = (
    "Language: simple, everyday spoken HINDI in Devanagari, the way a good storyteller talks "
    "in India (for example: \"वो धीरे-धीरे आगे बढ़ा... फिर उसने दरवाज़ा खोला।\"). Use common "
    "words people actually say: 'वो' not 'वह' in narration, 'दरवाज़ा' not 'द्वार', 'फिर' not "
    "'तत्पश्चात', 'आगे बढ़ा' not 'अग्रसर हुआ', 'मदद' not 'सहायता', 'शुरू' not 'प्रारंभ'. "
    "Avoid Sanskrit-heavy, bookish or newsreader Hindi and word-for-word translation; "
    "keep natural Hindi word order and short spoken sentences. Every verb agrees with the person "
    "it is about (कहती है / कहता है), also in a person's own words (मैं जाऊँगी / मैं जाऊँगा). Write the few English words "
    "that have no common Hindi equivalent (phone, plan, sorry) in Devanagari as people say "
    "them (फ़ोन, प्लान, सॉरी). Keep character names the same, written in Devanagari as listeners say them. Render quoted dialogue in the "
    "same everyday Hindi with the same meaning; never add words that change what was said."
)

# As exact as the Hindi one (26 Dec; from 31 real English narrations of one chapter:
# "thinks to themselves" beside "his figure", "A close-up captures wide eyes",
# "speaks from above", and half of the sentences opening with "Looking ...").
ENGLISH_INSTRUCTION = (
    "Language: fluent, natural spoken English, the way a good audiobook narrator tells a story, never the "
    "word order or the phrasing of the original language. Correct grammar throughout: one steady tense in "
    "the narration, a/an/the where a listener expects them, singular and plural, verbs that agree with their "
    "subject. In speech use contractions (I'd, don't, it's) unless the person speaks formally, and the idiom "
    "a native speaker would use: \"Talking like this feels a bit cheap\", not \"is a bit low\". "
    "One person keeps one name and one pronoun: he or she once that is known, never \"they\" or "
    "\"themselves\" for a single person whose gender is known; while it is not known, build the sentence "
    "without a pronoun (\"the main character wonders\", not \"thinks to themselves\"). An opening such as "
    "\"Looking up, ...\" belongs to the person named right after it; do not begin one sentence after the "
    "other that way. Say \"says\", \"asks\", \"thinks\" plainly and leave them out when it is clear who "
    "talks. Nothing of the other language stays: names and terms in their usual English form, the same on "
    "every page, titles and forms of address as English has them (Your Excellency, sir, Miss)."
)

# Every book, every narration language: the listener hears the narration
# language only. The page's own wording stays in "dialogue" as the source.
DIALOGUE_TRANSLATION_INSTRUCTION = (
    "Dialogue language: every quoted line in \"narration\" and every \"script\" part must be "
    "in the narration language above. If a line on the page (or in the OCR text) is in another "
    "language or script, e.g. Japanese, Chinese (Simplified or Traditional) or Korean, translate "
    "it faithfully: same meaning, same speaker, same order, same emotion; never copy the original "
    "script into \"narration\" or \"script\", and never drop a line. Character names stay names, "
    "written in the narration language's script as listeners say them (斉藤 -> Saito / सैतो; "
    "林云 -> Lin Yun / लिन युन; 김지훈 -> Kim Ji-hoon / किम जी-हून). Sound effects are rendered as "
    "sounds or short descriptions in the narration language, never left in the original script. "
    "The \"dialogue\" field keeps each line exactly as written on the page, as the source reference.\n"
    "Keep four things apart: (A) SOURCE - \"dialogue\" \"text\" is the line as written on the page, "
    "in its own language and script; (B) TRANSLATION - \"dialogue\" \"translation\" is that whole "
    "line's meaning in the narration language; (C) SPOKEN - \"narration\" and \"script\" are heard "
    "by the listener, so they contain the narration language only and quote lines through their "
    "TRANSLATION (B), never their source text (A), not even partly; (D) UNCERTAIN - a line or "
    "character you cannot read with certainty goes into \"uncertain\" (as written, with what is "
    "unclear) and is neither copied into the spoken text nor guessed. Reading a line exactly (A) "
    "never replaces translating it (B). Keep each line's grammatical person when translating: a "
    "line with no stated subject is about the speaker (\"I\") unless the page shows it is about "
    "someone else - never add \"he\" or \"she\" anywhere in such a line, questions included. "
    "One person keeps ONE name and ONE form of address on a page, taken from the source "
    "(太太 = Mrs, 小姐 = Miss, 女士 = Ms/Madam; never swap one family name for another). If a "
    "character on an old or unclear print could be read more than one way (燈/話, 費/貴, a digit), "
    "or a key name, amount or object is unclear, say so for that line in \"uncertain\" and do not "
    "pick the most plausible story: never invent telephones, bills, people or events. Sound "
    "effects stay \"sfx\" lines and are not spoken as dialogue."
)

# How a human narrator sounds (applies to every language).
HUMAN_STORYTELLER_INSTRUCTION = (
    "Sound like a real human storyteller talking to a listener, not a machine describing an "
    "image: vary sentence length, let tension rise and fall, carry on smoothly from the "
    "previous page (\"Then…\", \"But just as…\"), and show feelings only through what the "
    "characters visibly do and say. Never say 'on this page', 'in this image', 'we see', "
    "'the panel shows', 'a close-up of', 'the scene opens on' or similar - tell what is there (\"her eyes "
    "are wide\"); a caption box at the top does not make a voice come 'from above'. A picture that holds only a "
    "title, an announcement or credits is one short sentence with the title. And never list things mechanically. Warmth comes from "
    "delivery and wording only: never add events, lines or details the page does not show."
)


JAPANESE_INSTRUCTION = (
    "Language: natural spoken Japanese, the way a skilled audiobook narrator (朗読) tells a story: "
    "plain narrative form (だ/である調 for narration), natural sentence-final rhythm, and dialogue in "
    "the characters' own register. Write in normal Japanese script (kanji + kana); keep character "
    "names as written (katakana for foreign names)."
)
MANDARIN_INSTRUCTION = (
    "Language: natural spoken Mandarin Chinese in Simplified characters, like a warm storyteller "
    "(说书人) reading aloud: fluent, colloquial but clear, no stiff word-for-word translation. "
    "Keep character names consistent (use their established Chinese names, or transliterate once "
    "and keep it)."
)
SPANISH_INSTRUCTION = (
    "Language: natural, neutral spoken Spanish, like an audiobook narrator: fluid, expressive, "
    "everyday vocabulary, correct accents and opening punctuation (¿ ¡). Keep character names as written."
)

KOREAN_INSTRUCTION = (
    "Language: natural spoken Korean in Hangul, the way a skilled audiobook narrator tells a story: "
    "plain narrative style (-다 endings) for the narration with a relaxed spoken rhythm, and dialogue in "
    "each character's own register - keep 존댓말 / 반말 as the page shows the speakers' relationship, "
    "never mix them within one line. No stiff word-for-word translation. Write character names in Hangul "
    "(use the established Korean name, or transliterate once and keep it)."
)

LANGUAGE_INSTRUCTIONS = {
    "hi": HINGLISH_INSTRUCTION,
    "hinglish": HINGLISH_INSTRUCTION,
    "hindi": SPOKEN_HINDI_INSTRUCTION,
    "en": ENGLISH_INSTRUCTION,
    "ja": JAPANESE_INSTRUCTION,
    "zh": MANDARIN_INSTRUCTION,
    "es": SPANISH_INSTRUCTION,
    "ko": KOREAN_INSTRUCTION,
}
# Language scope: five by owner decision 2026-12-07; Korean added at the owner's request
# 2026-12-22. Do not extend without the owner.
# "hindi"/"hinglish" are AI narration variants of hi, not separate UI languages.
SUPPORTED_LANGUAGES = tuple(k for k in LANGUAGE_INSTRUCTIONS if len(k) == 2)


def language_instruction(lang: str | None) -> str:
    code = (lang or "en").lower()
    if code in LANGUAGE_INSTRUCTIONS:
        return LANGUAGE_INSTRUCTIONS[code]
    return LANGUAGE_INSTRUCTIONS.get(code[:2], ENGLISH_INSTRUCTION)


# Narration styles change delivery (wording rhythm, pacing cues), never facts.
NARRATION_STYLES: dict[str, str] = {
    "natural": "Style: a warm, natural storyteller. Clear and flowing.",
    "cinematic": "Style: cinematic — describe staging, movement and framing like a film narrator, still strictly faithful.",
    "suspenseful": "Style: suspenseful — measured pacing, short sentences at tense moments. Do not add threats or events that are not shown.",
    "horror": "Style: horror — quiet, slow, unsettling delivery; let silence and small details carry the dread. Never add monsters, gore or threats the page does not show.",
    "romance": "Style: romance — warm and tender, attentive to glances, closeness and hesitation that are actually drawn. Never invent feelings or intimacy that is not shown.",
    "action": "Style: action — energetic, punchy sentences that follow the movement and impact panel by panel. Do not add blows, injuries or moves that are not drawn.",
    "sad": "Style: sad — soft, unhurried and gentle, giving weight to loss and silence that the page shows. Never invent tragedy.",
    "emotional": "Style: emotional — gently foreground the feelings that the characters' visible expressions and words show. Never invent feelings or inner thoughts that are not shown.",
    "comedy": "Style: light and playful where the page is comedic; deadpan delivery of visual gags. Do not add jokes.",
    "dramatic": "Style: dramatic — heightened, theatrical delivery of what is actually happening.",
    "calm": "Style: calm and soothing, unhurried, suitable for relaxed listening.",
}


def style_instruction(style: str | None) -> str:
    return NARRATION_STYLES.get((style or "natural").lower(), NARRATION_STYLES["natural"]) + (
        " The style affects delivery only; it must never change, add or remove story facts."
    )



def _cached_summary(item: dict[str, Any] | None) -> str:
    """A cached page's summary (stored under ``generation_config.summary``;
    a top-level ``summary`` is also accepted) for story-so-far continuity."""
    if not item:
        return ""
    gc = item.get("generation_config") if isinstance(item.get("generation_config"), dict) else {}
    return str(item.get("summary") or gc.get("summary") or "").strip()


# Longest side of the page image sent for narration. Pages above this (e.g. a
# 2828x4000 PDF render, 1.3 MB) took 2-3x longer per Gemini request than the
# ~1200x1700 pages of earlier books; 1800 px keeps speech bubbles legible.
NARRATION_IMAGE_MAX_SIDE = 1800


# A long vertical strip (webtoon / manhwa episode saved as one tall image):
# fitting it into the 1800 px box would leave it ~100 px wide and unreadable,
# so a tall strip keeps a readable width instead and only its height is capped.
STRIP_ASPECT = 2.5
STRIP_MAX_WIDTH = 900
STRIP_MAX_HEIGHT = 8000


def _narration_size(width: int, height: int) -> tuple[int, int] | None:
    """Target size for the narration request, or None to send unchanged."""
    w, h = int(width or 0), int(height or 0)
    if w <= 0 or h <= 0:
        return None
    if h / w >= STRIP_ASPECT:
        scale = min(1.0, STRIP_MAX_WIDTH / w, STRIP_MAX_HEIGHT / h)
    else:
        scale = min(1.0, NARRATION_IMAGE_MAX_SIDE / max(w, h))
    if scale >= 1.0:
        return None
    return max(1, round(w * scale)), max(1, round(h * scale))


def _shrink_for_narration(data: bytes, mime: str, width: int, height: int) -> tuple[bytes, str]:
    """Downscale an oversized page for the narration request only (any book,
    any language). Smaller pages are sent unchanged; failures send the original.
    Ordinary pages fit an 1800 px box; tall strips keep a readable width."""
    size = _narration_size(width, height)
    if size is None:
        return data, mime
    try:
        import io
        from PIL import Image as _Image

        with _Image.open(io.BytesIO(data)) as im:
            im = im.convert("RGB").resize(size, _Image.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=90)
        return buf.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001 - never block narration on a resize
        return data, mime


# The page's own language (source_language), told to the narrator next to the
# narration language. Canonical values only (book_language.CANONICAL); None or
# anything else adds nothing, so the prompt is byte-for-byte as before.
SOURCE_LANGUAGE_DESCRIPTIONS: dict[str, str] = {
    "ja": "Japanese (kanji, hiragana and katakana; small furigana beside kanji only show how they are read)",
    "ko": "Korean (Hangul)",
    "zh-Hans": ("Chinese written in Simplified Chinese characters (zh-Hans). Read it as Simplified Chinese; "
                "do not convert it to Traditional characters"),
    "zh-Hant": ("Chinese written in Traditional Chinese characters (zh-Hant). Read it as Traditional Chinese; "
                "do not convert it to Simplified characters"),
    "en": "English",
    "hi": "Hindi (Devanagari)",
    "es": "Spanish",
}


def source_language_note(source_language: str | None, narration_lang: str, evidence: str = "") -> str:
    """One instruction naming the page's own language and script. Empty when
    the source language is unknown. It never changes the narration language."""
    desc = SOURCE_LANGUAGE_DESCRIPTIONS.get(source_language or "")
    if not desc:
        return ""
    why = f" ({evidence})" if evidence else ""
    return (
        f"Source language of the page text{why}: {desc}. This names only the language written on the page; "
        f"the narration language stated above does not change. Every line not already in the narration "
        f"language is translated into it, as instructed above, and the \"dialogue\" field keeps each line as "
        f"written on the page. If the page clearly shows text in a different language, trust the page and list "
        f"the affected lines in \"uncertain\"."
    )


_SOURCE_LEVEL_WORDS = {
    "page_choice": "set by the reader for this page",
    "book_choice": "set by the reader for this book",
    "import": "from the book's own language tag or text",
}


def resolve_page_source(manga_id: str, page_number: int | None) -> tuple[str | None, str]:
    """(source_language, evidence wording for the prompt) for a library page,
    from the one shared resolver. Any failure -> (None, ""): unknown, so the
    narration prompt stays as before."""
    try:
        from . import book_language

        r = book_language.resolve_source(manga_id, page_number)
    except Exception:  # noqa: BLE001 - resolving is best effort; unknown is safe
        return None, ""
    code = r.get("source_language")
    if not code:
        return None, ""
    level = r.get("level")
    words = _SOURCE_LEVEL_WORDS.get(level or "") or f"from {r.get('evidence') or 'local evidence'}"
    return code, words


def narrator_context(manga_id: str, page_number: int | None, lang: str) -> tuple[dict[str, Any], str | None]:
    """Extra narrator inputs for a library page: its source language and the
    shared character memory. Only known values are included, so a page with
    neither is narrated exactly as before. Returns (kwargs, source_language)."""
    src_lang, src_why = resolve_page_source(manga_id, page_number)
    kwargs: dict[str, Any] = {}
    if src_lang:
        kwargs.update(source_language=src_lang, source_evidence=src_why)
    try:
        from . import character_memory

        chars = character_memory.block_for_manga(manga_id, lang)
    except Exception:  # noqa: BLE001 - memory is advice only
        chars = ""
    if chars:
        kwargs["known_characters"] = chars
    return kwargs, src_lang


def _gemini_narrate_page(
    manga_id: str,
    page_number: int,
    ocr_text: str,
    story_so_far: str = "",
    lang: str = "en",
    total_pages: int | None = None,
    style: str | None = None,
    image_override: tuple[bytes, str] | None = None,
    scope_note: str = "",
    source_language: str | None = None,
    source_evidence: str = "",
    known_characters: str = "",
    speakers: dict[str, Any] | None = None,
    ordered: bool = False,
) -> dict[str, Any]:
    """Narrate a single page like a human storyteller, using the real image.

    ``lang`` is the narration language (what the listener hears);
    ``source_language`` is the page's own language (canonical, or None when
    unknown: the prompt is then exactly as before).

    Returns a dict with ``narration``/``dialogue``/``characters``/``summary`` on
    success, or ``{"error": ..., "detail": ...}`` on failure. Never fabricates.
    """
    s = settings_service.get()
    if not s.gemini_api_key:
        return {"error": "no_api_key", "detail": "No Gemini API key configured."}
    if not GEMINI_AVAILABLE:
        return {"error": "sdk_missing", "detail": "google-genai SDK not installed."}
    if not _check_consent():
        return {"error": "no_consent", "detail": "External image consent not granted."}

    if image_override is not None:
        image_bytes, mime_type = image_override
    else:
        image = _get_page_image_bytes(manga_id, page_number)
        if image is None:
            return {
                "error": "image_unavailable",
                "detail": f"Could not get page {page_number} image: {page_image_error(manga_id, page_number)}",
            }
        image_bytes, mime_type, _w, _h = image
        if speakers is None:
            from . import speaker_sheet

            speakers = speaker_sheet.of_page(image_bytes, _text_places(manga_id, page_number))
        image_bytes, mime_type = _shrink_for_narration(image_bytes, mime_type, _w, _h)

    model_name = s.gemini_model or "gemini-3.6-flash"
    lang_note = (f"{language_instruction(lang)}\n{DIALOGUE_TRANSLATION_INSTRUCTION}\n"
                 f"{HUMAN_STORYTELLER_INSTRUCTION}")
    src_note = source_language_note(source_language, lang, source_evidence)
    if src_note:
        lang_note = f"{lang_note}\n{src_note}"
    page_label = f"Page {page_number}" + (f" of {total_pages}" if total_pages else "")
    raw_ocr_text = ocr_text or ""
    ocr_withheld = ocr_is_noise(ocr_text)
    # Drawings read as Japanese text are not sent (the checks keep the raw text).
    ocr_text = "" if ocr_withheld else drop_drawing_lines(raw_ocr_text)
    prompt = (
        f"{_instruction(lang)}\n\n{style_instruction(style)}\n{lang_note}\n{page_label}.\n"
        f"{scope_note}\n\n"
        f"{known_characters.strip() + chr(10) + chr(10) if known_characters and known_characters.strip() else ''}"
        f"Story so far (may be empty on the first page; earlier one-line summaries - names, roles and genders "
        f"in them can be guesses: the character notes above are what is established. Moods and faces in them "
        f"belong to those earlier pages: never carry one over to this part):\n"
        f"{story_so_far.strip() if story_so_far and story_so_far.strip() else '(beginning of the story)'}\n\n"
        + (OCR_WITHHELD_NOTE if ocr_withheld else
           f"{_ocr_heading(manga_id, page_number, ocr_text)}\n"
           f"{ocr_text.strip() if ocr_text and ocr_text.strip() else '(none)'}")
    )
    layout_note = "" if image_override is not None else _ocr_layout_note(manga_id, page_number, ocr_text)
    if layout_note:
        prompt = f"{prompt}\n\n{layout_note}"
    if speakers:
        prompt = f"{prompt}\n\n{_SPEAKER_NOTE.format(x=2, where='this page', k=speakers['count'], lines=speakers['lines'])} {speakers.get('places_note') or ''}".rstrip()
    prompt += _language_reminder(lang, [ocr_text])

    with api_usage.feature("story_narration"):
        data = _gemini_generate_json(
            api_key=s.gemini_api_key,
            model_name=model_name,
            prompt=prompt,
            image_bytes=image_bytes,
            mime_type=mime_type,
            **({"images": [(image_bytes, mime_type), speakers["image"]]} if speakers else {}),
            temperature=0.6,
            max_tokens=answer_limit(1),
        )
    if "error" in data:
        return data
    _spoken_prelude(data, lang)
    prose.add_missing(ocr_text, data, lang)
    trouble = _translate_wrong_lines([data], lang, api_key=s.gemini_api_key, model_name=model_name,
                                     where=f"page {page_number}", known_characters=known_characters)
    done = _finish_page_reply(data, sheet=speakers, ordered=ordered, manga_id=manga_id, page_number=page_number, lang=lang,
                              raw_ocr_text=raw_ocr_text, ocr_text=ocr_text, ocr_withheld=ocr_withheld,
                              known_characters=known_characters, story_so_far=story_so_far)
    if "error" in done:
        api_usage.note_unusable("story_narration")
        narration_log.event("reply_refused", reason=done["error"], page=page_number, why=done.get("why"))
        if done["error"] == "untranslated_dialogue" and trouble.get("error") in PASSING_CODES:
            return trouble  # Gemini did not answer the second question: waited for and asked again like any outage
    return done


def answer_limit(pictures: int) -> int:
    """Room for one answer, thinking included. The longest good ones measured:
    6,500 tokens for one picture, 14,600 for nine. Without a limit one answer
    ran on for 65,521 tokens (26 Dec: 113 s, then unusable)."""
    return min(40_000, 13_000 + 3_000 * pictures)


def _spoken_prelude(data: dict[str, Any], lang: str) -> list[str]:
    """What the same reply already offers to put its spoken text right. Returns
    the runs of foreign letters that are left."""
    from . import narration_checks as nc, person_words, speaker_sheet, spoken_language

    speaker_sheet.look_for_name(data)
    try:
        nc.clean_marks_in(data, lang)  # a stray "ー" in Hindi/English text is not foreign dialogue
    except Exception:  # noqa: BLE001 - a clean-up helper must never fail a page
        pass
    try:
        # "source" ("translation"): the listener hears the line once. Before the
        # repair below, which would turn it into the translation twice.
        person_words.once(data, lang)
    except Exception:  # noqa: BLE001 - a clean-up helper must never fail a page
        logging.getLogger("mangaverse").exception("lines given twice could not be put together")
    leftover = enforce_narration_language(data, lang)
    try:
        spoken_language.without_asides(data, lang)
        spoken_language.name_once(data, _names_in(data))
        person_words.once(data, lang)
    except Exception:  # noqa: BLE001
        logging.getLogger("mangaverse").exception("lines given twice could not be put together")
    return leftover


def _wrong_lines(data: dict[str, Any], lang: str) -> bool:
    """Is a whole line of the spoken text not in the narration language?"""
    from . import line_check, spelled_english, spoken_language as sl

    names = _names_in(data)
    texts = [str(data.get("narration") or ""), *(str(p.get("text") or "") for p in data.get("script") or [] if isinstance(p, dict))]
    if sl.family(lang) in sl._OWN and any(sl.says_description(t, names) for t in texts):  # noqa: SLF001
        return True  # somebody is called by an English description in the spoken text
    if sl.family(lang) in sl._OWN and any(isinstance(p, dict) and p.get("said_from_look") and sl.is_description(p.get("said"))  # noqa: SLF001
                                          for p in data.get("people") or []):
        return True  # needed in place of a name that is on the wrong person (speaker_sheet)
    if any(isinstance(d, dict) and d.get("from_page") for d in data.get("dialogue") or []) and lang[:2].lower() != "en":
        return True  # a sentence of the page that still has to be translated
    return line_check.wrong_language(texts[0], lang) or any(
        foreign_runs(t, lang, names) or sl.foreign_sentences(t, lang, names) or sl.unsayable_letters(t, lang)
        or sl.family(lang) == "hi" and sl.roman_hindi(t, names) for t in texts) or bool(sl.left_as_printed(data, lang, names)) \
        or sl.family(lang) == "hi" and bool(spelled_english.lines_of(data))


def _translate_wrong_lines(answers: list[dict[str, Any]], lang: str, *, api_key: str, model_name: str, where: str,
                           known_characters: str = "") -> dict[str, Any]:
    """The second question, only when it is needed: the lines of these answers
    that are not in the narration language, as text, in one request. {} or that
    request's error; the usual checks judge the answers afterwards."""
    from . import spoken_language as sl

    try:
        wrong = [sl.Repair(d, lang, _names_in(d)) for d in answers
                 if str(d.get("narration") or "").strip() and _wrong_lines(d, lang)]
        if not wrong:
            return {}

        def send(prompt: str) -> dict[str, Any]:
            with api_usage.feature("story_narration"):
                return _gemini_generate_json(api_key=api_key, model_name=model_name, prompt=prompt, temperature=0.3,
                                             max_tokens=answer_limit(len(wrong)))

        res = sl.ask(wrong, lang, send=send, where=where, known_characters=known_characters)
        narration_log.event("lines_translated", lines=sum(len(r.wanted) for r in wrong),
                            left=sum(1 for r in wrong for x in r.wanted if not x["new"]), error=res.get("error"))
        return res
    except Exception:  # noqa: BLE001 - the checks after this decide about the page
        logging.getLogger("mangaverse").exception("lines in another language could not be translated")
        return {}


_LOOK_EXAMPLE = {"hi": "चपटी टोपी वाला व्यक्ति", "ja": "平たい帽子の人", "zh": "戴平顶帽的人", "ko": "납작한 모자를 쓴 사람", "es": "la persona del sombrero plano"}


def _instruction(lang: str) -> str:
    """The narration instruction with the language by its name: "the narration's language"
    was too general for a small model, which then described everybody in English - and
    every such page cost a second request to translate that (31 Dec)."""
    fam = "hi" if (lang or "").lower() in ("hi", "hindi", "hinglish") else (lang or "en")[:2].lower()
    label = LANGUAGE_LABELS.get(fam)
    if not label:
        return _NARRATION_PROMPT
    text = _NARRATION_PROMPT.replace("in the narration's language", f"in {label}")
    example = _LOOK_EXAMPLE.get(fam)
    if example:
        text = text.replace(_LOOK_SAID, f'("{example}", never "the person with the flat hat";')
    return text


def _language_reminder(lang: str, ocr_texts: Any = ()) -> str:
    """The last words of the request: what a small model forgets first."""
    fam = "hi" if (lang or "").lower() in ("hi", "hindi", "hinglish") else (lang or "en")[:2].lower()
    label = LANGUAGE_LABELS.get(fam, "the narration language")
    own = {"hi": " Hindi is written in Devanagari (\"Tomas कहता है\", never \"Tomas kehta hai\"). Lines printed in English are translated "
                 "like any other line, by their meaning, never spelled in Hindi letters (\"The map is wet.\" is \"नक्शा गीला है।\", "
                 "never \"द मैप इज़ वेट।\"), and people are described in Hindi words (\"the person in blue\" is "
                 "\"नीले कपड़ों वाला व्यक्ति\", never \"व्यक्ति इन ब्लू\" or \"द पर्सन इन ब्लू\")."}.get(fam, "")
    return (f"\n\nBefore you answer, check the language once more: \"narration\", every \"script\" text, every "
            f"\"translation\" and \"summary\" are in {label}, and so is how people are described: \"look\", \"said\", \"there\" and \"who\" of everybody without a name.{own} A page that holds only text is told straight "
            f"away: never say that it has no picture."
            + (prose.NOTE if any(prose.is_prose(t) for t in ocr_texts) else ""))


def _finish_page_reply(data: dict[str, Any], *, manga_id: str, page_number: int, lang: str, raw_ocr_text: str,
                       ocr_text: str, ocr_withheld: bool, known_characters: str = "",
                       story_so_far: str = "", sheet: dict[str, Any] | None = None,
                       ordered: bool = False) -> dict[str, Any]:
    """Every check on ONE page's (or picture's) reply - shared by the single
    page narrator and picture groups, so both give exactly the same result
    for the same reply."""
    # A sentence that begins right behind the closing quotation mark ("...का।"Kenta हैरान).
    narration = data["narration"] = re.sub(r"([.!?…।][\"”])(?=[^\W\d_])", r"\1 ", str(data.get("narration") or "").strip())
    if not narration:
        return {"error": "empty_narration", "detail": "Gemini returned no narration text."}
    # Deterministic language check (not just the prompt): spoken text must be
    # in the narration language. Copied source lines are swapped for the
    # translations Gemini gave in the same reply; anything left is rejected,
    # so the previous saved narration (and its audio) is kept.
    from . import line_check, narration_checks as nc, person_words, speaker_sheet, spoken_language

    spoken_language.one_script(data, lang)
    narration = str(data["narration"])
    try:
        unsure = speaker_sheet.settle(data, sheet, spoken_language.family(lang))
        if unsure:
            data["speaker_warnings"] = unsure
    except Exception:  # noqa: BLE001 - a check must never fail a page
        logging.getLogger("mangaverse").exception("the speakers could not be compared with the picture")
    leftover = _spoken_prelude(data, lang)
    refused = isolate_untranslated(data, lang, leftover)
    if not refused and line_check.wrong_language(str(data.get("narration") or ""), lang):
        refused = "the whole narration is in another language"
    if not refused:
        kept = spoken_language.foreign_sentences(str(data.get("narration") or ""), lang, _names_in(data))
        if kept and spoken_language.too_much(str(data.get("narration") or ""), kept):
            refused, leftover = "whole sentences are in another language", kept
        elif kept:  # said as they are and reported: never dropped, never guessed
            unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
            data["uncertain"] = [*unc, *(f"Heard in the original language (Gemini did not translate it): {x[:200]}" for x in kept[:5])]
    if not refused and spoken_language.family(lang) == "hi":
        from . import spelled_english

        spelled = spelled_english.lines_of(data)
        if spelled:  # its translation failed, too: heard as it is, and said so
            unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
            data["uncertain"] = [*(f"Heard in English (Gemini did not translate it): {x.strip()[:200]}" for x in spelled[:5]), *unc]
    if refused:
        return {"error": "untranslated_dialogue", "why": refused.split(" (")[0],
                "detail": f"Page {page_number}: dialogue not in the narration language: "
                          + " / ".join(leftover[:3]) + f" ({refused})",
                # Kept for diagnosis (never saved as narration): what Gemini answered.
                "rejected_reply": {k: data.get(k) for k in ("narration", "dialogue", "script", "uncertain")}}
    try:
        from . import visual_claims

        nc.sounds_as_lines(data)  # a sound effect Gemini noted is never lost between note and line
        # On a page of prose nothing is drawn: feelings and guesses come from its text.
        doubt = None if prose.is_prose(ocr_text) else visual_claims.message(visual_claims.check(data, lang))
        nc.name_the_thinker(data, lang)
        if doubt:
            unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
            data["uncertain"] = [doubt, *unc]
    except Exception:  # noqa: BLE001 - a check must never fail a page
        logging.getLogger("mangaverse").exception("the check of faces and feelings failed")
    try:
        make_whole(data)  # the same words for every voice
        for line in voice_left_out(data, foreign_line(lang, data)):
            unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
            data["uncertain"] = [*unc, f"{LEFT_OUT_NOTE}: {line}"]
    except Exception:  # noqa: BLE001 - a clean-up helper must never fail a page
        logging.getLogger("mangaverse").exception("narration and script could not be compared")
    narration = str(data.get("narration", "")).strip()
    try:
        left = nc.untold_notes(data)
        if left:
            data["untold"] = left
    except Exception:  # noqa: BLE001 - a measure must never fail a page
        pass
    try:
        data["order_check"] = order_check(narration, data.get("dialogue"), ocr_text,
                                          reliable=ordered or _reliable_ocr_order(manga_id, page_number, ocr_text) is not None)
    except Exception:  # noqa: BLE001 - a warning helper must never fail a page
        pass
    try:
        data["sequence"], data["reading_order"], notes = reading_sequence(data)
        if notes:
            unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
            data["uncertain"] = [*unc, *notes]
    except Exception:  # noqa: BLE001 - structure is extra; never fail a page
        pass
    if (lang or "").lower() in ("hi", "hindi", "hinglish"):
        try:
            from .hindi_script import latin_hindi_words

            spoken_text = " ".join([narration, *(str(p.get("text") or "") for p in (data.get("script") or [])
                                                  if isinstance(p, dict))])
            latin = latin_hindi_words(spoken_text, _names_in(data))
            if latin:
                data["latin_hindi_words"] = latin
                unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
                data["uncertain"] = [*unc, "Hindi words written in English letters (the Hindi voice may "
                                           "mispronounce them): " + ", ".join(latin[:12])]
        except Exception:  # noqa: BLE001 - a warning helper must never fail a page
            pass
    try:
        page_text = nc.page_text_of(data, raw_ocr_text)
        downgraded = nc.verify_cast(data, page_text, known_characters)
        if downgraded:
            data["cast_downgraded"] = downgraded
        gd = nc.gender_doubts(data, page_text, known_characters)
        if gd:
            data["gender_doubts"] = gd
            unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
            data["uncertain"] = [*unc, *(x["message"] for x in gd[:3])]
    except Exception:  # noqa: BLE001 - a warning helper must never fail a page
        pass
    try:
        extra = unsupported_name_parts(data, known_characters, story_so_far)
        if extra:
            data["unsupported_names"] = extra
            unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
            data["uncertain"] = [*unc, *extra[:3]]
        subj = nc.subject_doubts(data, lang)
        if subj:
            data["subject_doubts"] = subj
            data["pronoun_doubts"] = [x["message"] for x in subj]
            unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
            data["uncertain"] = [*unc, *data["pronoun_doubts"][:4]]
    except Exception:  # noqa: BLE001 - a warning helper must never fail a page
        pass
    for key, fn in (("identity_mismatches", lambda: nc.identity_mismatches(data, known_characters)),
                    ("name_variants", lambda: nc.name_variants(data, known_characters))):
        try:
            found = fn()
            if found:
                data[key] = found
                unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
                data["uncertain"] = [*unc, *(x["message"] for x in found[:3])]
        except Exception:  # noqa: BLE001 - a warning helper must never fail a page
            pass
    try:
        # Gemini's own reading vs the local OCR (the original OCR, even when it
        # was withheld from the prompt as noise).
        check = nc.reading_check(data, raw_ocr_text, ocr_withheld=ocr_withheld)
        data["reading_check"] = check
        data["reading_warnings"] = nc.reading_messages(check, data)
    except Exception:  # noqa: BLE001 - a warning helper must never fail a page
        pass
    if ocr_withheld:
        # Fluent output is not evidence: with no readable local text, the page's
        # lines could not be checked against anything but Gemini's own reading.
        data["ocr_withheld"] = True
        unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
        data["uncertain"] = [OCR_WITHHELD_UNCERTAIN, *unc]
    try:
        missing = unvoiced_lines(data)
        if missing:
            data["unvoiced_lines"] = missing
            unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
            data["uncertain"] = [*unc, *(f"Not voiced in the narration: {m}" for m in missing[:8])]
    except Exception:  # noqa: BLE001 - a warning helper must never fail a page
        pass
    return data


# ---------------------------------------------------------------------------
# Picture groups (Magic Copy-Paste, 20 Dec)
# ---------------------------------------------------------------------------
# Why: a webtoon chapter arrives as ~80-110 narrow pictures; each picture's
# narration lasts ~16 s spoken (measured: median 243 chars at Mithi Hindi's
# 15.2 chars/s) while a Gemini request took ~39-47 s on average (api_usage.json
# 13-19 Dec) and its time hardly depends on reply length (live 19 Dec: 1,138
# output tokens in 15.7 s, 1,104 in 50.9 s). One request per picture therefore
# always fell behind playback. A group reads up to GROUP_MAX consecutive
# pictures in ONE request; every picture's part goes through exactly the same
# checks as a single page (_finish_page_reply) and is saved on its own.
# 24 Dec, real test with gemini-3.6-flash: 8 pictures in one request came back in
# 33 s, every line on its own picture and with its speaker, except one word of a
# speech bubble cut in two. Hence at most 8 (more was never tested), cut bubbles
# are handed over whole, and every answer is compared with the picture itself
# (lettering_check). The answer is read as a stream: each finished picture is
# checked and saved at once and survives a request that breaks off later.
GROUP_MAX = 8
# A full manga page counts at least this many letters of a request's text, also
# when its text was not recognised: at most 4 such pages go together. (Groups of
# full pages were never tried with the real Gemini; webtoon pictures were.)
PAGE_WEIGHT = 110

# Pages of a group answer that is arriving now: {narration file: {page: Event}}.
_PAGES_COMING: dict[str, dict[int, threading.Event]] = {}
# The page a running request was asked for: {narration file: {page}}.
_PAGES_ASKED: dict[str, set[int]] = {}
_merge_lock = threading.RLock()
_progress_lock = threading.Lock()

_GROUP_NOTE = """THIS REQUEST HAS {n} PICTURES, not one page: images 1 to {n} are attached in this
order and are consecutive parts of ONE continuous scroll (a webtoon cut into pictures), so
picture 2 continues picture 1. Apply every rule above to EACH picture. Narrate each
picture separately as its own short part of the story: a picture's lines, people and
events stay in that picture's entry - never move a line to another picture, never repeat
one, never skip one. Return ONLY valid JSON of this shape:
{{"pictures": [ENTRY, ...]}}
with exactly {n} entries in picture order. Each ENTRY has exactly the shape given above
(seen, people, bubbles, called, who, sounds, narration, script, dialogue, characters, cast, summary, scene_transition, uncertain,
reading_order) plus "picture": its number (1 to {n}). Each "summary" covers only its own
picture. Each picture's OCR text is given below under its number.
COMPLETENESS matters more than brevity: a picture among {n} gets the same full narration it
would get alone. Before you finish an entry, look over that picture once more from top to
bottom: every bubble and caption, also a single word, "...", "?!" or lettering cut by the
picture's edge, and every drawn sound effect must be in its "dialogue" (sound effects with
type "sfx"); every spoken line is voiced, and a sound effect that matters to the action is
heard in the narration, worked into the sentence about that action ("with a heavy thud he
hits the floor"); purely decorative ones are only listed.
WHAT IS SEEN matters as much as what is said. Earlier answers for several pictures dropped
half of it, so take each picture on its own and tell, wherever it shows them: what each
person does, every action in its order; hands, posture, where someone looks, the face as it
is drawn; clothes and things that matter; what changed since the picture before; the place
when it is new. A picture with people in it normally needs two to four sentences besides its
spoken lines, all of them from its "seen". Between two lines tell something that is drawn
there; when nothing is, join them simply ("and he goes on"). Do not say in what mood a line
is said unless the drawn face or the lettering shows it.
The pictures are cut anywhere: often only a chin, a mouth or a hand of someone is in one
picture and the rest in the one before. Tell each part where it is drawn, and never guess
the part that is missing. A picture with only background or an effect needs one short
sentence. Do not pad: no feeling, motive or event that cannot be seen, nothing told twice."""

_CUT_NOTE = """The end of picture {i} seems to cut lettering in two (it goes on at the start of
{where}). Image {x} shows that place whole; if there is no lettering in it, ignore this
note. Otherwise read the line there and give it ONCE, complete, in
picture {i}'s entry (the one exception to "a line stays in its picture"){skip}."""
_CUT_BEFORE_NOTE = """The lettering at the very top of picture {i} is the end of a line that was already told
complete with the picture before it: do not repeat it."""
_REREAD_NOTE = """Check picture {i} with special care: an earlier answer for it seems to have left something
out. Image {x} shows the place enlarged. A local text recognition read these words there
(it can be wrong): {words}. Give the line exactly as the picture shows it; if those words
are really not in the picture, leave them out - never add anything you cannot see."""
# One more image, made by the app (speaker_sheet.py): where each bubble's tail leads.
_SPEAKER_NOTE = """Image {x} is not a page of the story: it is a help for {where}, made from it, with {k} numbered
place(s) that hold lettering: {lines} (as this computer read them; a letter may be wrong). The words that are meant
have a red frame. Where the bubble's tail was found, the words stand above and a blue arrow leads to a cut-out of the
very place that tail points to (a blue ring marks its end): whoever is drawn THERE says those words, even when
somebody else stands right under the bubble on the page. Where there is no arrow, look for the tail yourself around
the red frame. Fill in the "bubbles" of {where} from these places, one by one: "n" and the words of a place belong
together, so "there" is what the cut-out under THOSE words shows. If a tail runs into the edge of its panel, a wall
or an empty place, nobody drawn says it ("nobody", null), even when somebody stands elsewhere. Leave out a number that
is no speech or thought; bubbles without a number come last. The numbers are no
order at all: the story is told in the order of the page. Never mention this image, its frames or arrows."""
_SECOND_READING = "A second local reading of the bubbles in picture {i} also found (may be wrong): {words}"


def _extra_notes(pictures: list[dict[str, Any]]) -> tuple[list[list[str]], list[tuple[bytes, str]]]:
    """Per picture the notes about cut bubbles and doubtful places, and the
    enlarged images they speak of (attached after the pictures)."""
    n = len(pictures)
    notes: list[list[str]] = [[] for _ in pictures]
    extra: list[tuple[bytes, str]] = []
    for i, pic in enumerate(pictures, 1):
        mine = notes[i - 1]
        if pic.get("cut_before") and (i == 1 or pictures[i - 2]["number"] != pic["number"] - 1):
            mine.append(_CUT_BEFORE_NOTE.format(i=i))
        if pic.get("second_reading"):
            mine.append(_SECOND_READING.format(i=i, words=" ".join(pic["second_reading"])[:300]))
        if pic.get("cut_after"):
            extra.append(pic["cut_after"])
            inside = i < n
            mine.append(_CUT_NOTE.format(i=i, x=n + len(extra),
                                         where=f"picture {i + 1}" if inside else "the next picture, which is not attached",
                                         skip=f", not again in picture {i + 1}'s" if inside else ""))
        if pic.get("speakers"):
            extra.append(pic["speakers"]["image"])
            mine.append(f"{_SPEAKER_NOTE.format(x=n + len(extra), where=f'picture {i}', k=pic['speakers']['count'], lines=pic['speakers']['lines'])} "
                        f"{pic['speakers'].get('places_note') or ''}".rstrip())
        if pic.get("reread"):
            extra.append(pic["reread"]["image"])
            mine.append(_REREAD_NOTE.format(i=i, x=n + len(extra), words=", ".join(pic["reread"]["words"])[:300]))
    return notes, extra


def finished_entries(text: str) -> list[dict[str, Any]]:
    """The complete picture entries of a reply that is still arriving (or that
    broke off). An entry counts only when its closing brace has arrived."""
    at = text.find('"pictures"')
    at = text.find("[", at) if at >= 0 else 0 if text.lstrip().startswith("[") else -1
    if at == 0:
        at = text.index("[")  # the list itself, without {"pictures": ...} around it
    if at < 0:
        return []
    out, decode, pos = [], json.JSONDecoder(strict=False).raw_decode, at + 1
    while True:
        while pos < len(text) and text[pos] in " \r\n\t,":
            pos += 1
        if pos >= len(text) or text[pos] != "{":
            return out
        try:
            entry, pos = decode(text, pos)
        except ValueError:
            return out
        out.append(entry)


def picture_list(data: dict[str, Any]) -> Any:
    """The parts of a group answer. Also when they came under another name or
    as one object per picture ({"1": {...}, "2": {...}}): the same answer in
    another wrapping is not thrown away (it costs the listener a minute and one
    more request). Whether the numbers fit is judged by ``picture_places``."""
    if isinstance(data.get("pictures"), list):
        return data["pictures"]
    boxes = [data["pictures"]] if isinstance(data.get("pictures"), dict) else [data]
    if "pictures" not in data:
        lists = [v for v in data.values() if isinstance(v, list) and v
                 and all(isinstance(x, dict) and "narration" in x for x in v)]
        if len(lists) == 1 and "narration" not in data:
            return lists[0]
    for box in boxes:
        parts = {k: v for k, v in box.items() if isinstance(v, dict) and "narration" in v}
        if parts and all(_number(re.sub(r"_", " ", k)) is not None for k in parts):
            return [{**v, "picture": v.get("picture", _number(re.sub(r"_", " ", k)))} for k, v in parts.items()]
    return data.get("pictures")


def _number(x: Any) -> int | None:
    if isinstance(x, bool):
        return None
    if isinstance(x, float) and x.is_integer():
        return int(x)
    if isinstance(x, str) and re.fullmatch(r"\s*(?:picture\s*)?\d{1,4}\s*", x, re.I):
        return int(re.sub(r"\D", "", x))
    return x if isinstance(x, int) else None


def picture_places(given: list[Any], chapter: list[int], whole: bool = False) -> list[int] | None:
    """Which of the sent pictures (0..n-1) each part of the answer belongs to,
    None when the numbers do not PROVE it. Pictures are numbered 1..n; Gemini
    sometimes answers with the numbers they have in the chapter, which stand in
    the request as well (26 Dec: pictures 6-9 came back good after 33 s and were
    thrown away for it; the listener waited 100 s more). A set of numbers that
    could mean both is never used. ``whole``: the answer has ended."""
    n = len(chapter)
    got = [_number(x) for x in given]
    if not got or None in got or len(set(got)) != len(got):
        return None
    if whole and 0 not in chapter and set(got) == set(range(n)):
        return got  # counted from 0: a complete set, so nothing is guessed
    local = all(1 <= x <= n for x in got)
    own = all(x in chapter for x in got) and len(set(chapter)) == n
    if chapter == list(range(1, n + 1)):
        own = False  # both are the same
    if local and own:
        if whole and len(got) == n:
            local = set(got) == set(range(1, n + 1))
            own = not local
        elif got == list(range(1, len(got) + 1)):
            own = False  # begins with 1, as asked
        else:
            return None  # picture 2 of the request or of the chapter?
    if local:
        return [x - 1 for x in got]
    return [chapter.index(x) for x in got] if own else None


class _Arriving:
    """Listener of one streamed group answer (gemini_limits.ON_TEXT)."""

    def __init__(self, n: int, use: Any, chapter: list[int] | None = None) -> None:
        self.n, self.use, self.done = n, use, 0
        self.chapter = chapter or list(range(1, n + 1))
        self.bad = False

    @property
    def kept(self) -> int:
        return self.done

    def __call__(self, text: str) -> None:
        if self.bad or text.count("}") == getattr(self, "_braces", -1):
            return
        self._braces = text.count("}")
        entries = finished_entries(text)
        if len(entries) <= self.done:
            return
        # Early use only when the numbers prove which picture it is.
        places = picture_places([e.get("picture") for e in entries[:self.n]], self.chapter)
        if places is None:
            return  # more of the answer may settle it; the end is judged on its own
        if places != list(range(len(places))):
            self.bad = True
            return
        for i in range(self.done, len(places)):
            self.done = i + 1
            self.use(i, entries[i])


def _gemini_narrate_group(
    pictures: list[dict[str, Any]],
    *,
    story_so_far: str = "",
    lang: str = "en",
    total_pages: int | None = None,
    style: str | None = None,
    source_language: str | None = None,
    source_evidence: str = "",
    known_characters: str = "",
    manga_id: str = "magic-copy-paste",
    on_picture: Any = None,
) -> dict[str, Any]:
    """Narrate consecutive pictures in ONE Gemini request.

    ``on_picture(i, result)``: called for each picture as soon as its part has
    arrived whole and passed the checks (the answer is then streamed). When the
    request breaks off after that, the finished parts are returned and the
    others carry the request's error. Optional per picture: ``cut_after`` /
    ``cut_before`` / ``second_reading`` / ``reread`` (preparation.py).

    ``pictures``: ``[{"number": n, "image": (bytes, mime), "ocr_text": str,
    "scope_note": str}, ...]`` in reading order (1..GROUP_MAX).
    Returns ``{"pictures": [result, ...]}`` - one result per picture, each
    either the same dict ``_gemini_narrate_page`` returns or ``{"error": ...}``
    for that picture alone - or ``{"error": ...}`` when the request failed or
    the reply cannot be split safely (then nothing is saved for any picture).
    """
    if not 1 <= len(pictures) <= GROUP_MAX:
        return {"error": "bad_group", "detail": f"A group has 1 to {GROUP_MAX} pictures."}
    s = settings_service.get()
    if not s.gemini_api_key:
        return {"error": "no_api_key", "detail": "No Gemini API key configured."}
    if not GEMINI_AVAILABLE:
        return {"error": "sdk_missing", "detail": "google-genai SDK not installed."}
    if not _check_consent():
        return {"error": "no_consent", "detail": "External image consent not granted."}
    model_name = s.gemini_model or "gemini-3.6-flash"
    lang_note = (f"{language_instruction(lang)}\n{DIALOGUE_TRANSLATION_INSTRUCTION}\n"
                 f"{HUMAN_STORYTELLER_INSTRUCTION}")
    src_note = source_language_note(source_language, lang, source_evidence)
    if src_note:
        lang_note = f"{lang_note}\n{src_note}"
    first, last = pictures[0]["number"], pictures[-1]["number"]
    label = f"Pictures {first} to {last}" + (f" of {total_pages}" if total_pages else "")
    n = len(pictures)
    blocks, raws, withheld = [], [], []
    notes, extra = _extra_notes(pictures)
    for i, pic in enumerate(pictures, 1):
        raw = pic.get("ocr_text") or ""
        held = ocr_is_noise(raw)
        raws.append(raw)
        withheld.append(held)
        ocr = "" if held else drop_drawing_lines(raw)
        scope = (pic.get("scope_note") or "").strip()
        blocks.append(f"--- Picture {i} (picture {pic['number']} of the chapter) ---\n"
                      + (f"{scope}\n" if scope else "")
                      + "".join(f"{x}\n" for x in notes[i - 1])
                      + (OCR_WITHHELD_NOTE if held else
                         f"OCR text for picture {i} (supplementary, may be incomplete or wrong):\n"
                         f"{ocr.strip() if ocr.strip() else '(none)'}"))
    group_note = _GROUP_NOTE.format(n=n)
    if any(b["number"] != a["number"] + 1 for a, b in zip(pictures, pictures[1:])):
        group_note += "\nBetween some of these pictures others were left out; they are told elsewhere."
    prompt = (
        f"{_instruction(lang)}\n\n{group_note}\n\n{style_instruction(style)}\n{lang_note}\n{label}.\n\n"
        f"{known_characters.strip() + chr(10) + chr(10) if known_characters and known_characters.strip() else ''}"
        f"Story so far (may be empty at the start; earlier one-line summaries - names, roles and genders "
        f"in them can be guesses: the character notes above are what is established. Moods and faces in them "
        f"belong to those earlier pages: never carry one over to this part):\n"
        f"{story_so_far.strip() if story_so_far and story_so_far.strip() else '(beginning of the story)'}\n\n"
        + "\n\n".join(blocks) + _language_reminder(lang, [r for r, h in zip(raws, withheld) if not h])
    )
    out: dict[int, dict[str, Any]] = {}
    later: dict[int, dict[str, Any]] = {}
    so_far = [story_so_far]
    one_for_two: list[str] = []  # the look of "one" person that was proved to be two on a page of this answer

    def translate_later() -> None:
        if not later:
            return
        where = "pictures " + ", ".join(str(pictures[i]["number"]) for i in sorted(later)) + " of a chapter"
        trouble = _translate_wrong_lines([later[i] for i in sorted(later)], lang, api_key=s.gemini_api_key,
                                         model_name=model_name, where=where, known_characters=known_characters)
        for i in sorted(later):
            finish(i, later[i], trouble)

    def finish(i: int, entry: dict[str, Any], trouble: dict[str, Any] | None = None) -> None:
        """All checks on picture i's part (once); parts come in order."""
        pic, raw, held = pictures[i], raws[i], withheld[i]
        entry = dict(entry)
        entry.pop("picture", None)
        entry["_model"] = model_name
        if i not in later:
            _spoken_prelude(entry, lang)
            prose.add_missing("" if held else raw, entry, lang)
            if _wrong_lines(entry, lang):
                later[i] = entry  # all such parts go into one small request when the answer is complete
                return
        else:
            entry = {**later[i], "_model": model_name}
        sheet = pic.get("speakers")
        if sheet and one_for_two:
            sheet = {**sheet, "one_for_two": one_for_two[0]}
        res = _finish_page_reply(entry, sheet=sheet, ordered=bool(pic.get("ordered")), manga_id=manga_id, page_number=pic["number"], lang=lang,
                                 raw_ocr_text=raw, ocr_text="" if held else drop_drawing_lines(raw), ocr_withheld=held,
                                 known_characters=known_characters, story_so_far=so_far[0])
        if "error" in res:
            narration_log.event("reply_refused", reason=res["error"], page=pic["number"], why=res.get("why"))
            if res["error"] == "untranslated_dialogue" and (trouble or {}).get("error") in PASSING_CODES:
                res = dict(trouble or {})
        out[i] = res
        one_for_two[:] = [res["one_for_two"]] if res.get("one_for_two") else one_for_two
        if "error" not in res and res.get("summary"):
            so_far[0] = f"{so_far[0]}\n{res['summary']}".strip()
        if on_picture is not None:
            on_picture(i, res)

    chapter = [p["number"] for p in pictures]
    arriving = _Arriving(n, finish, chapter) if on_picture is not None else None
    tok = gemini_limits.ON_TEXT.set(arriving)
    try:
        with api_usage.feature("story_narration"):
            data = _gemini_generate_json(api_key=s.gemini_api_key, model_name=model_name, prompt=prompt,
                                         images=[p["image"] for p in pictures] + extra, temperature=0.6,
                                         max_tokens=answer_limit(n + len(extra)))
    finally:
        gemini_limits.ON_TEXT.reset(tok)
    if "error" in data:
        if later and data.get("error") not in PASSING_CODES:
            translate_later()  # these parts had arrived whole
        if not out:
            return data
        # The answer broke off: what had arrived whole is kept.
        api_usage.note_unusable("story_narration")
        return {"pictures": [out.get(i) or {**data, "interrupted": True} for i in range(n)], "_model": model_name,
                "broke_off": data.get("error")}
    entries = picture_list(data)
    # Some parts missing, but every part that came says which picture it is:
    # those are used (each still passes every check) and only the missing
    # pictures are asked for again. Nothing is guessed.
    given = [e.get("picture") for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []
    if isinstance(entries, list) and 0 < len(entries) < n and len(given) == len(entries):
        places = picture_places(given, chapter, whole=True)
        if places is not None:
            by = dict(zip(places, entries))
            entries = [by.get(i) or {"picture": i + 1, "_missing": True} for i in range(n)]
            given = [None] * n  # settled
    problem = None
    if (not isinstance(entries, list) or len(entries) != n
            or not all(isinstance(e, dict) for e in entries)):
        # Never guess which part belongs to which picture.
        problem = f"Gemini's reply did not have exactly {n} picture parts; nothing was saved."
    else:
        places = picture_places(given, chapter, whole=True)
        if places is not None and sorted(places) == list(range(n)):
            entries = [e for _p, e in sorted(zip(places, entries), key=lambda x: x[0])]
        elif any(x is not None for x in given):
            problem = "Gemini's picture numbers did not match the pictures sent; nothing was saved."
    if problem:
        api_usage.note_unusable("story_narration")
        narration_log.event("reply_refused", reason="picture_numbers" if given else "picture_count", pictures=n,
                            parts=len(entries) if isinstance(entries, list) else 0, first=chapter[0],
                            numbers=[x if isinstance(x, int) else str(x)[:12] for x in given[:12]])
        bad = {"error": "group_reply_mismatch", "detail": problem}
        translate_later()
        if not out:
            return bad
        # Parts used while they arrived had proved their own number.
        return {"pictures": [out.get(i) or bad for i in range(n)], "_model": model_name}
    for i, entry in enumerate(entries):
        if i in out or i in later:
            continue
        if entry.get("_missing"):
            out[i] = {"error": "group_part_missing", "detail": "Gemini's reply had no part for this picture."}
        else:
            finish(i, entry)
    translate_later()
    parts = [out[i] for i in range(n)]
    if any("error" in r for r in parts):
        api_usage.note_unusable("story_narration")
    return {"pictures": parts, "_model": data.get("_model")}


# ---------------------------------------------------------------------------
# Narration language check (every book, every narration language)
# ---------------------------------------------------------------------------

LANGUAGE_LABELS = {"hi": "Hindi", "en": "English", "ja": "Japanese", "zh": "Mandarin Chinese", "es": "Spanish",
                   "ko": "Korean"}


def spoken_script_fits(text: str, lang: str, source: str | None = None) -> bool:
    """Is this text already written in the narration language, so it can be
    spoken as it is? ``source``: the text's known language tag. Scripts shared
    by two languages are decided by it: Latin letters are English unless the
    source is Spanish, and characters without kana are Chinese unless the
    source is Japanese."""
    counts: dict[str, int] = {}
    for ch in text or "":
        sc = _script_of(ch)
        if sc:
            counts[sc] = counts.get(sc, 0) + 1
    total = sum(counts.values())
    if not total:
        return False
    src = (source or "")[:2].lower()
    han, kana = counts.get("han", 0), counts.get("kana", 0)
    if lang == "ja":
        own = han + kana if kana or src == "ja" else 0
    elif lang == "zh":
        own = 0 if kana or src == "ja" else han
    elif lang == "ko":
        own = counts.get("hangul", 0)
    elif lang == "hi":
        own = counts.get("devanagari", 0)
    else:
        own = counts.get("latin", 0) if (src == "es") == (lang == "es") else 0
    return own >= 0.85 * total


def text_language(text: str, source: str | None = None) -> str | None:
    """The language most of this text's letters belong to (None: no letters).
    ``source``: the book's known language, for scripts two languages share."""
    counts: dict[str, int] = {}
    for ch in text or "":
        sc = _script_of(ch)
        if sc:
            sc = "cjk" if sc in ("han", "kana") else sc
            counts[sc] = counts.get(sc, 0) + 1
    if not counts:
        return None
    src = (source or "")[:2].lower()
    top = max(counts, key=lambda k: counts[k])
    if top == "cjk":
        return "ja" if src == "ja" or any(_script_of(ch) == "kana" for ch in text) else "zh"
    return {"hangul": "ko", "devanagari": "hi", "latin": "es" if src == "es" else "en"}.get(top)


def _script_of(ch: str) -> str | None:
    """Writing system of a letter (None for non-letters / unknown)."""
    if not ch.isalpha():
        return None
    o = ord(ch)
    if o < 0x250 or 0x1E00 <= o <= 0x1EFF:
        return "latin"
    if 0x900 <= o <= 0x97F or 0xA8E0 <= o <= 0xA8FF:
        return "devanagari"
    if 0x3040 <= o <= 0x30FF or 0x31F0 <= o <= 0x31FF or 0xFF66 <= o <= 0xFF9F:
        return "kana"
    if 0x3400 <= o <= 0x4DBF or 0x4E00 <= o <= 0x9FFF or 0xF900 <= o <= 0xFAFF or o == 0x3005:
        return "han"
    if 0xAC00 <= o <= 0xD7AF or 0x1100 <= o <= 0x11FF or 0x3130 <= o <= 0x318F:
        return "hangul"
    return "other"


# Scripts a listener of each narration language hears as their own.
NARRATION_SCRIPTS: dict[str, frozenset[str]] = {
    "hi": frozenset({"devanagari", "latin"}),
    "hindi": frozenset({"devanagari", "latin"}),
    "hinglish": frozenset({"devanagari", "latin"}),
    "en": frozenset({"latin"}),
    "es": frozenset({"latin"}),
    "ja": frozenset({"kana", "han", "latin"}),
    "zh": frozenset({"han", "latin"}),
    "ko": frozenset({"hangul", "latin"}),
}
# A run of this many letters in another script is a copied line, not a name.
FOREIGN_RUN_MIN = 4


def foreign_runs(text: str, lang: str, names: Any = ()) -> list[str]:
    """Runs of letters in a script the narration language does not use,
    ignoring short runs (a name like 斉藤) and known character names."""
    allowed = NARRATION_SCRIPTS.get((lang or "").lower())
    if not allowed or not text:
        return []
    name_text = " ".join(str(n) for n in names if isinstance(n, str))
    runs: list[str] = []
    cur = ""
    last = None
    for ch in text + "\0":
        s = _script_of(ch)
        if s is not None and s not in allowed:
            cur += ch
            last = s
            continue
        # Korean puts spaces between short words (2-3 letters each): a copied
        # Korean sentence is one run across its spaces. (Japanese and Chinese
        # do not use spaces, so "斉藤 さん" stays a short name + honorific.)
        if ch == " " and cur and last == "hangul":
            cur += ch
            continue
        run = cur.strip()
        if run and sum(not c.isspace() for c in run) >= FOREIGN_RUN_MIN and run not in name_text:
            runs.append(run)
        cur = ""
        last = None
    return runs


def foreign_line(lang: str, data: dict[str, Any]) -> Any:
    """For a line put into the speech by the app itself (spoken_text): is there
    anything in it that a voice of ``lang`` cannot say? Stricter than
    ``foreign_runs``: also a short cry ("え…"); only a known name is excused."""
    allowed = NARRATION_SCRIPTS.get((lang or "").lower())
    names = sorted((n for n in _names_in(data) if n), key=len, reverse=True)

    def foreign(text: str) -> bool:
        if not allowed:
            return False
        for n in names:
            text = text.replace(n, " ")
        return any((s := _script_of(c)) is not None and s not in allowed for c in text)
    return foreign


def _names_in(data: dict[str, Any]) -> list[str]:
    names = [c for c in (data.get("characters") or []) if isinstance(c, str)]
    for coll in (data.get("dialogue"), data.get("script")):
        for d in coll if isinstance(coll, list) else []:
            if isinstance(d, dict) and isinstance(d.get("speaker"), str):
                names.append(d["speaker"])
    return names


def enforce_narration_language(data: dict[str, Any], lang: str) -> list[str]:
    """Repair, then check, the SPOKEN text (narration + script parts) of one
    Gemini reply in place. Source lines copied into the spoken text are
    replaced by that line's own translation from the same reply. Returns the
    foreign runs still left ([] = fine). "dialogue" (the page's own words,
    the source reference) is never changed."""
    if (lang or "").lower() not in NARRATION_SCRIPTS:
        return []
    names = _names_in(data)
    pairs: list[tuple[str, str]] = []
    for d in data.get("dialogue") or []:
        if not isinstance(d, dict):
            continue
        src = str(d.get("text") or "").strip()
        tr = str(d.get("translation") or "").strip()
        if src and tr and tr != src and not foreign_runs(tr, lang, names):
            pairs.append((src, tr))
    pairs.sort(key=lambda p: len(p[0]), reverse=True)

    def repair(text: str) -> str:
        for src, tr in pairs:
            if src in text:
                text = text.replace(src, tr)
        return text

    data["narration"] = repair(str(data.get("narration") or ""))
    script = data.get("script")
    if isinstance(script, list):
        for part in script:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                part["text"] = repair(part["text"])
    # Second pass: a copied run that is only PART of a line (half a bubble),
    # or the same line in another character form (爲/為), is matched to its
    # dialogue line and replaced by that line's own translation - once: when
    # the translation is already spoken, the copied run is just removed.
    _fuzzy_repair(data, lang, names)
    left = foreign_runs(data["narration"], lang, names)
    if isinstance(script, list):
        for part in script:
            if isinstance(part, dict) and isinstance(part.get("text"), str):
                left += foreign_runs(part["text"], lang, names)
    return list(dict.fromkeys(left))


def _fold(s: str) -> str:
    """Compare form: letters only, NFKC, common Traditional variant forms folded."""
    s = unicodedata.normalize("NFKC", s)
    s = s.translate(_VARIANTS)
    return "".join(ch for ch in s if ch.isalnum())


# Variant forms that differ between prints and models (爲什麼 / 為甚麼 ...).
_VARIANTS = str.maketrans({"爲": "為", "甚": "什", "麽": "麼", "么": "麼", "裏": "裡", "着": "著", "綫": "線",
                           "衆": "眾", "峯": "峰", "敎": "教", "卽": "即", "旣": "既", "鷄": "雞", "台": "臺"})


def _match_line(run: str, lines: list[tuple[str, str]]) -> tuple[str, str] | None:
    """The dialogue line (source, translation) a copied run came from: the run
    is contained in the line, contains it, or shares >= 70 % of its letters in
    order with it. None when no line matches well enough (never a guess)."""
    r = _fold(run)
    if len(r) < FOREIGN_RUN_MIN:
        return None
    best, best_score = None, 0.0
    for src, tr in lines:
        f = _fold(src)
        if not f:
            continue
        if r in f or f in r:
            score = 1.0
        else:
            m = difflib.SequenceMatcher(None, r, f, autojunk=False)
            score = sum(b.size for b in m.get_matching_blocks()) / len(r)
        if score > best_score:
            best, best_score = (src, tr), score
    return best if best_score >= 0.7 else None


_QUOTES = "\"'“”‘’「」『』《》〈〉«»"


def _drop_run(text: str, run: str) -> str:
    """Remove a run and any quote marks / separators left empty around it."""
    i = text.find(run)
    if i < 0:
        return text
    a, b = i, i + len(run)
    while a > 0 and text[a - 1] in _QUOTES + " ":
        a -= 1
    while b < len(text) and text[b] in _QUOTES + " ":
        b += 1
    keep_space = " " if a > 0 and b < len(text) else ""
    return (text[:a].rstrip() + keep_space + text[b:].lstrip()).strip()


def _fuzzy_repair(data: dict[str, Any], lang: str, names: list[str]) -> None:
    lines = []
    for d in data.get("dialogue") or []:
        if isinstance(d, dict):
            src, tr = str(d.get("text") or "").strip(), str(d.get("translation") or "").strip()
            if src and tr and tr != src and not foreign_runs(tr, lang, names):
                lines.append((src, tr))
    if not lines:
        return
    used: set[str] = set()

    def fix(text: str) -> str:
        for run in foreign_runs(text, lang, names):
            hit = _match_line(run, lines)
            if hit is None:
                continue
            src, tr = hit
            if src in used or tr in text:
                text = _drop_run(text, run)  # already spoken: never translated twice
            else:
                text = text.replace(run, tr, 1)
                used.add(src)
        return text

    data["narration"] = fix(str(data.get("narration") or ""))
    used.clear()
    for part in data.get("script") or []:
        if isinstance(part, dict) and isinstance(part.get("text"), str):
            part["text"] = fix(part["text"])


# A page whose spoken text kept source-language text that no line of the reply
# translates: the affected lines are taken out of the SPOKEN text and listed
# (never invented); the page is still refused when that is a large part of it.
UNTRANSLATED_MAX_SHARE = 1 / 3
UNTRANSLATED_MAX_CHARS = 0.3
MIN_SPOKEN_LETTERS = 20


# Saved with every new narration, so a later change can tell which instructions
# made it. Information only: older saves (without it) stay valid.
# 2 = several pictures per answer, cut bubbles, what is seen (24 Dec).
# 3 = faces and feelings only with a note of what is drawn (24 Dec).
# 6 = women and men by their own words, from words or a plain drawing; far less English in Hindi (26 Dec).
# 5 = people are called as a storyteller calls them, not by the notes' labels (25 Dec).
# 7 = the narration language is said once more at the end (26 Dec).
PROMPT_VERSION = 7


def quality_fields(result: dict[str, Any]) -> dict[str, Any]:
    """The checker findings every workflow keeps next to a narration (never cut
    off by the capped "uncertain" list): lines not voiced, lines Gemini left
    untranslated, subject doubts, Hindi words in Latin letters, image-only."""
    out: dict[str, Any] = {"unvoiced_lines": [str(m) for m in (result.get("unvoiced_lines") or [])][:20]}
    if result.get("untranslated_lines"):
        out["untranslated_lines"] = [x for x in result["untranslated_lines"] if isinstance(x, dict)][:20]
    if result.get("pronoun_doubts"):
        out["pronoun_doubts"] = [str(x) for x in result["pronoun_doubts"]][:10]
    if result.get("latin_hindi_words"):
        out["latin_hindi_words"] = [str(x) for x in result["latin_hindi_words"]][:30]
    if result.get("ocr_withheld"):
        out["ocr_withheld"] = True
    for key in ("seen", "visual_check", "sounds_added", "named", "untold"):  # what the picture shows, and what was taken out of the telling
        if result.get(key):
            out[key] = result[key][:20] if isinstance(result[key], list) else result[key]
    if result.get("missing_lettering"):
        out["missing_lettering"] = [str(x) for x in result["missing_lettering"]][:20]
    if result.get("cut_after"):
        out["cut_after"] = True
    if result.get("begun_before"):
        out["begun_before"] = True
    if result.get("unsupported_names"):
        out["unsupported_names"] = [str(x) for x in result["unsupported_names"]][:10]
    for key in ("subject_doubts", "identity_mismatches", "name_variants", "gender_doubts", "cast"):
        if result.get(key):
            out[key] = [x for x in result[key] if isinstance(x, dict)][:20]
    if isinstance(result.get("reading_check"), dict):
        out["reading_check"] = result["reading_check"]
    if result.get("speaker_warnings"):
        out["speaker_warnings"] = [str(x) for x in result["speaker_warnings"]][:10]
    if result.get("reading_warnings"):
        out["reading_warnings"] = [str(x) for x in result["reading_warnings"]][:20]
    from .narration_checks import warning_list

    warnings = warning_list(result)
    if warnings:
        out["warnings"] = warnings
    return out


def isolate_untranslated(data: dict[str, Any], lang: str, leftover: list[str]) -> str | None:
    """Remove still-untranslated runs from the spoken text and record them.
    Returns None when the page may be kept, else the reason it must be refused.
    The "dialogue" record (the page's own words) is never changed."""
    if not leftover:
        return None
    src_lines = [str(d.get("text") or "") for d in data.get("dialogue") or []
                 if isinstance(d, dict) and str(d.get("type") or "spoken") in _VOICED_TYPES and d.get("text")]
    n_lines = max(1, len(src_lines))
    src_chars = max(1, sum(len(_fold(x)) for x in src_lines))
    lost_chars = sum(len(_fold(r)) for r in leftover)
    if len(leftover) > max(1, int(n_lines * UNTRANSLATED_MAX_SHARE)) or lost_chars > UNTRANSLATED_MAX_CHARS * src_chars:
        return (f"{len(leftover)} of about {n_lines} lines were left in the original language "
                f"({lost_chars} of {src_chars} characters) - too much to keep the page")
    for run in leftover:
        data["narration"] = _drop_run(str(data.get("narration") or ""), run)
        for part in data.get("script") or []:
            if isinstance(part, dict) and isinstance(part.get("text"), str) and run in part["text"]:
                part["text"] = _drop_run(part["text"], run)
    if isinstance(data.get("script"), list):
        data["script"] = [p for p in data["script"] if not isinstance(p, dict) or str(p.get("text") or "").strip()]
    if sum(ch.isalpha() for ch in str(data.get("narration") or "")) < MIN_SPOKEN_LETTERS:
        return "too little narration is left once the untranslated lines are taken out"
    data["untranslated_lines"] = [{"text": r, "reason": "Gemini left this line untranslated and gave no "
                                   "translation for it; it is not spoken"} for r in leftover]
    unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
    data["uncertain"] = [*unc, *(f"Not voiced (left untranslated by Gemini): {r}" for r in leftover)]
    return None


OCR_HEADING = "OCR text for this page (supplementary, may be incomplete or wrong):"
# Many OCR lines, none with more than 3 letters (spaces ignored: Tesseract
# spaces Chinese characters out), is noise from artwork or an unreadable print,
# not text. Measured 15-19 Dec: the old Traditional Chinese print gave ~60 lines
# of 1-3 characters ("還", "4 多才", "加 還 生") and Gemini built an unrelated
# story partly from them (才 -> "talented girl"); every page Gemini read
# correctly had a line of 7+ letters. A page of a FEW short lines ("待って！",
# "行くぞ") is real short dialogue and is kept.
OCR_NOISE_MAX_LINE = 3
OCR_NOISE_MIN_LINES = 8
OCR_WITHHELD_NOTE = (
    "Local OCR could not read this page: its output held no readable word sequence (only isolated "
    "fragments), so it is not given to you. Read the text from the IMAGE ONLY. Old prints, faint scans "
    "and hand lettering are easy to misread: record a line in \"dialogue\" only when you can read "
    "every character of it, and never complete a line from what the story might be about. Lines or "
    "characters you cannot read with certainty go into \"uncertain\", and if most of the text is not "
    "clearly legible, say so in the narration instead of telling a story. Every line you DID read is "
    "still translated: the spoken \"narration\" and \"script\" use its translation, never the "
    "original script."
)
OCR_WITHHELD_UNCERTAIN = ("No local text check was possible: OCR could not read this page, so every line "
                          "here comes from the image alone and could not be cross-checked.")


def ocr_is_noise(ocr_text: str) -> bool:
    """True when OCR gave many lines but none with more than 3 letters."""
    lines = [ln for ln in (ocr_text or "").splitlines() if any(ch.isalpha() for ch in ln)]
    if len(lines) < OCR_NOISE_MIN_LINES:
        return False
    return max(sum(ch.isalpha() for ch in ln) for ln in lines) <= OCR_NOISE_MAX_LINE
MIN_ORDER_CONFIDENCE = 70.0


def _reliable_ocr_order(manga_id: str, page_number: int, ocr_text: str) -> float | None:
    """Average OCR confidence when this page's OCR is a trustworthy reading-order
    reference: ordered by the panel-style layout logic (layout order v2), with
    good confidence and some real text. Otherwise None (old caches, no OCR,
    low confidence): the prompt then stays exactly as before."""
    if not ocr_text or len(ocr_text.strip()) < 10:
        return None
    from .ocr_service import ocr_service

    cached = ocr_service._load_cache(manga_id, page_number)  # noqa: SLF001 - established accessor
    return None if cached is None else reliable_order(cached.notes, cached.confidence)


def reliable_order(notes: Any, conf: Any) -> float | None:
    """The same rule for a page of the library and a picture of Magic Copy-Paste."""
    from .ocr_service import ORDER_NOTE

    if ORDER_NOTE not in (notes or []):
        return None
    if conf is None or conf < MIN_ORDER_CONFIDENCE:
        return None
    return float(conf)


_KIND_WORDS = {"dialogue": "speech", "speech": "speech", "caption": "caption", "narration": "caption",
               "sfx": "sound effect", "thought": "thought"}


def _layout_block_useful(b: dict[str, Any]) -> bool:
    """A block worth naming to the narrator: one the layout recognised as a
    bubble, caption, sound effect or thought, or longer unclassified text.
    Measured on real Jump SQ pages (15 Dec): Tesseract turns artwork into many
    short unclassified blocks ("NNNN", "ヾ"), which would only add noise."""
    text = re.sub(r"[\W_]+", "", str(b.get("text") or ""))
    if not text:
        return False
    if str(b.get("kind") or "").lower() in _KIND_WORDS:
        return True
    return len(text) >= 6


def _ocr_layout_note(manga_id: str, page_number: int, ocr_text: str, max_blocks: int = 30) -> str:
    """The structure the local layout analysis found (panels, block kinds,
    uncertain spots), sent only when the OCR order is reliable (same rule as
    the ordered-OCR heading). Empty otherwise, so the prompt is unchanged."""
    try:
        if _reliable_ocr_order(manga_id, page_number, ocr_text) is None:
            return ""
        from .ocr_service import ocr_service

        cached = ocr_service._load_cache(manga_id, page_number)  # noqa: SLF001 - established accessor
        return layout_note(cached.layout if cached is not None else None, max_blocks)
    except Exception:  # noqa: BLE001 - a reference must never fail a page
        return ""


def layout_note(layout: dict[str, Any] | None, max_blocks: int = 30) -> str:
    try:
        blocks = [b for b in (layout or {}).get("blocks") or [] if isinstance(b, dict) and _layout_block_useful(b)]
        if len(blocks) < 2:
            return ""
        direction = "right to left" if layout.get("direction") == "rtl" else "left to right"
        npan = layout.get("panels") if isinstance(layout.get("panels"), int) else None
        head = (f"Page structure found by the local layout analysis (panels read {direction}"
                + (f"; {npan} panels" if npan else "") + "). Text blocks in that reading order, as a reference "
                "for panels and order only; the image stays authoritative:")
        lines = [head]
        for b in blocks[:max_blocks]:
            snippet = re.sub(r"\s+", " ", str(b.get("text"))).strip()
            snippet = snippet[:28] + ("…" if len(snippet) > 28 else "")
            where = f"panel {b['panel'] + 1}" if isinstance(b.get("panel"), int) else "outside panels"
            kind = _KIND_WORDS.get(str(b.get("kind") or "").lower(), "text")
            lines.append(f"{b.get('order', '?')}. {where}, {kind}: {snippet}")
        shown = {b.get("order") for b in blocks[:max_blocks]}
        for u in (layout.get("uncertain") or [])[:4]:
            if isinstance(u, dict) and u.get("blocks") and shown.intersection(u["blocks"]):
                lines.append(f"Uncertain: blocks {', '.join(str(x) for x in u['blocks'][:6])} ({str(u.get('why') or '')[:90]})")
        return "\n".join(lines)
    except Exception:  # noqa: BLE001 - a reference must never fail a page
        return ""


def _text_places(manga_id: str, page_number: int) -> list[dict[str, Any]]:
    """Where the page's lettering is, in reading order (speaker_sheet.py)."""
    from .ocr_service import ocr_service

    try:
        read = ocr_service._load_cache(manga_id, page_number)  # noqa: SLF001 - established accessor
        return list(((read.layout if read else None) or {}).get("blocks") or [])
    except Exception:  # noqa: BLE001 - a help for the narrator must never fail a page
        return []


def _direction_note(manga_id: str, source_language: str | None) -> str:
    """For a page sent before its text was read: how this comic is read, when that
    is known (the reader's own choice, or seen on the pages; Japanese otherwise
    from the right, as everywhere in the app). Nothing is said when it is not."""
    try:
        from . import direction_jobs
        from .library import library_service

        entry = library_service.get(manga_id)
        found = ((entry.meta or {}) if entry else {}).get("direction_detection") or {}
        d = direction_jobs.chosen_by_reader(manga_id) or (found.get("direction") if found.get("detected") else None)
        d = d or ("rtl" if (source_language or "").startswith("ja") else None)
        return direction_sentence(d)
    except Exception:  # noqa: BLE001 - a reference must never fail a page
        return ""


def direction_sentence(d: str | None) -> str:
    if d not in ("rtl", "ltr"):
        return ""
    way, side = ("right to left", "RIGHT") if d == "rtl" else ("left to right", "LEFT")
    return (f"This comic is read from {way}: of panels or speech bubbles that stand side by side, the one on the "
            f"{side} comes first.")


def _ocr_heading(manga_id: str, page_number: int, ocr_text: str) -> str:
    try:
        conf = _reliable_ocr_order(manga_id, page_number, ocr_text)
    except Exception:  # noqa: BLE001 - fall back to the original wording
        conf = None
    if conf is None:
        return OCR_HEADING
    return (
        f"OCR text for this page, already arranged in the page's reading order from the text layout "
        f"(average OCR confidence {conf:.0f}%). Use this sequence as the reference for the order of "
        f"captions, dialogue, thoughts and sound effects. The image stays authoritative: OCR may miss "
        f"or misread words, and if the image clearly shows a different order, follow the image. Never "
        f"add lines the page does not show:"
    )


_SENT_SPLIT = re.compile(r"(?<=[.!?\u0964\u3002\uff01\uff1f])\s+")


def _norm(text: str) -> str:
    return re.sub(r"[\W_]+", " ", (text or "").lower()).strip()


_CONFIDENCES = ("high", "medium", "low")


_NO_PANEL_NOTE = re.compile(r"no panels?|without panels|not (?:a )?(?:comic|manga|manhwa)|text(?:-only)? page|"
                            r"prose|novel|plain text|single (?:block|column) of text", re.I)
_REAL_ORDER_DOUBT = re.compile(r"column|ambiguous|unclear which|out of order|overlap|sideways|rotated|"
                               r"cannot tell|can't tell|unsure", re.I)


def reading_sequence(data: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any], list[str]]:
    """The page as ordered segments (the universal ordered-content form):
    ``[{order, panel, type, speaker, text, translation}]`` in reading order,
    plus a checked ``reading_order`` summary and ``uncertain`` notes.

    Checked, never trusted blindly: panel numbers must be whole numbers from 1
    to the stated panel count; a line placed in an EARLIER panel than the line
    before it, or a stated low confidence, is reported as uncertain order."""
    seq: list[dict[str, Any]] = []
    for item in data.get("dialogue") if isinstance(data.get("dialogue"), list) else []:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        panel = item.get("panel")
        panel = panel if isinstance(panel, int) and not isinstance(panel, bool) and panel >= 1 else None
        kind = str(item.get("type") or "").strip().lower()
        seq.append({"order": len(seq) + 1, "panel": panel,
                    "type": kind if kind in ("spoken", "thought", "narration", "sfx") else "spoken",
                    "speaker": _real_speaker(item.get("speaker")), "text": text,
                    "translation": (str(item.get("translation")).strip() or None)
                    if item.get("translation") is not None else None})
    raw = data.get("reading_order") if isinstance(data.get("reading_order"), dict) else {}
    conf = str(raw.get("confidence") or "").strip().lower()
    conf = conf if conf in _CONFIDENCES else None
    panels = raw.get("panels") if isinstance(raw.get("panels"), int) and not isinstance(raw.get("panels"), bool) else None
    note = str(raw.get("note") or "").strip()[:200]
    notes: list[str] = []
    if panels is not None and panels >= 1:
        for x in seq:
            if x["panel"] is not None and x["panel"] > panels:
                x["panel"] = None  # outside the stated panel count: not a usable position
    backwards = [b for a, b in zip(seq, seq[1:])
                 if a["panel"] is not None and b["panel"] is not None and b["panel"] < a["panel"]]
    if backwards:
        notes.append(f"Reading order uncertain: line {backwards[0]['order']} is placed in an earlier panel "
                     "than the line before it.")
    # A text page (novel, prose): no panels at all, and the only "doubt" is
    # that there are no panels - not an order problem, so no warning.
    no_panels = (panels in (None, 0)) and all(x["panel"] is None for x in seq)
    only_no_panels = bool(_NO_PANEL_NOTE.search(note)) and not _REAL_ORDER_DOUBT.search(note)
    if conf == "low" and not (no_panels and only_no_panels):
        notes.append("Reading order uncertain" + (f": {note}" if note else "."))
    order = {"panels": panels, "confidence": ("low" if backwards and conf != "low" else conf), "note": note or None}
    if backwards and conf != "low":
        order["note"] = "panel numbers go backwards"
    return seq, order, notes


_VOICED_TYPES = frozenset({"spoken", "thought", "narration"})


def _letters(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", text or "").casefold() if ch.isalnum())


def _covered(key: str, spoken: str) -> bool:
    if key in spoken:
        return True
    m = difflib.SequenceMatcher(None, key, spoken, autojunk=False)
    return sum(b.size for b in m.get_matching_blocks() if b.size >= 3) >= 0.6 * len(key)


def unvoiced_lines(data: dict[str, Any]) -> list[str]:
    """Translated page lines (speech, thoughts, captions) that are not voiced.

    The player speaks "narration" on some voices and the "script" parts on
    others, so a line must be in both (when there is a script). A line counts
    as voiced when most of its letters appear, in order, in the spoken text
    (small wording changes allowed). Sound effects and one-letter lines are
    not checked. Detection only: nothing is added to what is spoken."""
    from .spoken_text import figures_told

    texts = [str(data.get("narration") or "")]
    script = data.get("script")
    if isinstance(script, list) and script:
        texts.append(" ".join(str(p.get("text") or "") for p in script if isinstance(p, dict)))
    spoken = [_letters(t) for t in texts if _letters(t)]
    if not spoken:
        return []
    missing: list[str] = []
    for d in data.get("dialogue") or []:
        if not isinstance(d, dict) or str(d.get("type") or "spoken") not in _VOICED_TYPES:
            continue
        tr = str(d.get("translation") or "").strip()
        key = _letters(tr)
        if len(key) >= 2 and not all(_covered(key, sp) for sp in spoken) and not all(figures_told(d, t) for t in texts):
            missing.append(tr)
    return missing


# Japanese drops the subject; the live test (15 Dec, a Japanese page p10) gave
# "...He's just worried about you" for Haruto's own 安心してるんじゃないか in 2 of 3
# runs. A line whose Japanese names no third person but whose translation
# starts with "he/she" (or वो/वह) is flagged for checking - never rewritten,
# because an omitted subject CAN be someone else.
_JA_THIRD_PERSON = re.compile(
    r"彼|あいつ|こいつ|そいつ|あの人|この人|その人|あの子|この子|その子|奴|やつ|さん|くん|君|ちゃん|様|さま|先生|殿|"
    r"父|母|兄|姉|弟|妹|爺|婆|[\u30a1-\u30fa\u30fc]{2,}")
_KANA = re.compile(r"[\u3040-\u30ff]")
_THIRD_START = re.compile(r"^[\s.\u2026\u3002!?\"'\u201c\u2018(\-]*(he|she|they)\b(?:'s|'d|'ll)?", re.I)
_THIRD_SUBJECT = re.compile(r"\b(he|she)(?:'s|'d|'ll|\s+(?:is|was|has|had|will|would|does|did|can|could|must|"
                            r"seems?|looks?|wants?|needs?|feels?|knows?|thinks?))\b", re.I)
_THIRD_START_HI = re.compile(r"^[\s.\u2026!?\"'\u201c\u2018(\-]*(वो|वह|वे)(\s|$)")


# Titles and description words are not name parts ("Mrs. Wang" names one
# person, Wang; "Senior Doctor" is a description, not a name).
_TITLE_WORDS = {"mr", "mrs", "ms", "miss", "mister", "madam", "madame", "sir", "lady", "lord", "dr", "doctor",
                "senior", "junior", "teacher", "sensei", "captain", "master", "young", "old", "little", "big",
                "brother", "sister", "older", "younger", "the", "king", "queen", "prince", "princess", "boss",
                "chief", "officer", "professor", "uncle", "aunt", "grandpa", "grandma", "student", "girl", "boy",
                "man", "woman", "unknown", "narrator", "voice"}


def unsupported_name_parts(data: dict[str, Any], known: str = "", story_so_far: str = "") -> list[str]:
    """Speaker names with a part (surname, title-name) that nothing supports:
    not in any line's translation, the spoken text, the character note or the
    story so far. The 15 Dec live reply named the speaker "Haruto Morikawa" with
    no "Morikawa" anywhere on the page. Romanised names are not compared with
    the source script (春人 vs Haruto); only EXTRA parts are checked. Flag only."""
    seen = " ".join([known or "", story_so_far or "", str(data.get("narration") or "")]
                    + [str(d.get("translation") or "") + " " + str(d.get("text") or "")
                       for d in data.get("dialogue") or [] if isinstance(d, dict)]
                    + [str(p.get("text") or "") for p in data.get("script") or [] if isinstance(p, dict)]).casefold()
    out: list[str] = []
    for coll in (data.get("dialogue"), data.get("script")):
        for d in coll if isinstance(coll, list) else []:
            sp = d.get("speaker") if isinstance(d, dict) else None
            if not isinstance(sp, str) or len(sp.split()) < 2:
                continue
            parts = [w.strip(".,") for w in sp.split() if w[:1].isupper() and len(w.strip(".,")) >= 3
                     and w.strip(".,").casefold() not in _TITLE_WORDS]
            missing = [w for w in parts[1:] if w.casefold() not in seen]
            note = (f"Unsupported name: \"{sp}\" - \"{' '.join(missing)}\" is not on this page, in the known "
                    "characters or in the story so far")
            if missing and note not in out:
                out.append(note)
    return out


def pronoun_doubts(data: dict[str, Any], lang: str) -> list[str]:
    """Subject-less lines whose translation adds "he"/"she"/"वो" anywhere in the
    sentence (whole-sentence check in narration_checks.subject_doubts)."""
    from .narration_checks import subject_doubts

    return [x["message"] for x in subject_doubts(data, lang)]


def order_check(narration: str, dialogue: Any, ocr_text: str, *, reliable: bool) -> list[str]:
    """Light, non-blocking warnings about repeated, missing or reordered lines.

    Never compares translated output to source text word for word: order is
    checked only for dialogue lines that literally appear in the OCR text (same
    language and script), so a valid translation is never flagged."""
    warnings: list[str] = []
    seen: set[str] = set()
    for sent in _SENT_SPLIT.split(narration or ""):
        key = _norm(sent)
        if len(key) >= 20:
            if key in seen:
                warnings.append("A sentence is repeated in the narration.")
                break
            seen.add(key)
    lines = [_norm(str(d.get("text", ""))) for d in (dialogue or []) if isinstance(d, dict)]
    lines = [x for x in lines if x]
    if len(lines) != len(set(lines)):
        warnings.append("A dialogue line is listed twice.")
    blocks = [b for b in re.split(r"\n", ocr_text or "") if _norm(b)]
    if reliable and len(blocks) >= 3 and not lines:
        warnings.append(f"OCR found {len(blocks)} text blocks but no dialogue was returned; "
                        "some lines may be missing.")
    src = _norm(ocr_text)
    positions = [src.find(x) for x in lines if len(x) >= 4 and src.find(x) >= 0]
    if reliable and len(positions) >= 2 and positions != sorted(positions):
        warnings.append("Dialogue order differs from the OCR reading order.")
    return warnings


def _dialogue_to_lines(dialogue: Any) -> list[str]:
    """Turn the model's dialogue list into readable ``Speaker: text`` lines."""
    out: list[str] = []
    if not isinstance(dialogue, list):
        return out
    for item in dialogue:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text", "")).strip()
        if not text:
            continue
        speaker = _real_speaker(item.get("speaker"))
        if speaker:
            out.append(f"{speaker}: {text}")
        else:
            out.append(text)
    return out


# ---------------------------------------------------------------------------
# Response validation
# ---------------------------------------------------------------------------

def _as_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _validate_analysis_response(response: dict[str, Any]) -> dict[str, Any]:
    """Normalise model output; keep uncertainty as null, never invent."""
    if "error" in response:
        return response

    panels_in = response.get("panels")
    panels_in = panels_in if isinstance(panels_in, list) else []

    panels: list[dict[str, Any]] = []
    for idx, p in enumerate(panels_in, start=1):
        if not isinstance(p, dict):
            continue
        box = p.get("bounding_box") if isinstance(p.get("bounding_box"), dict) else {}
        dialogue_in = p.get("dialogue")
        dialogue_in = dialogue_in if isinstance(dialogue_in, list) else []
        dialogue: list[dict[str, Any]] = []
        for d in dialogue_in:
            if not isinstance(d, dict):
                continue
            speaker = d.get("speaker_id")
            if isinstance(speaker, str) and not speaker.strip():
                speaker = None
            dialogue.append({
                "text": str(d.get("text", "")),
                "speaker_id": speaker if speaker else None,
                "bubble_type": str(d.get("bubble_type", "spoken")),
                "confidence": _as_float(d.get("confidence"), 0.0),
            })

        panels.append({
            "panel_id": str(p.get("panel_id") or f"panel_{idx}"),
            "bounding_box": {
                "left": _as_int(box.get("left")),
                "top": _as_int(box.get("top")),
                "right": _as_int(box.get("right")),
                "bottom": _as_int(box.get("bottom")),
            },
            "reading_order": _as_int(p.get("reading_order"), idx),
            "characters": [str(c) for c in (p.get("characters") or []) if c],
            "expressions": [str(c) for c in (p.get("expressions") or []) if c],
            "actions": [str(c) for c in (p.get("actions") or []) if c],
            "visual_description": str(p.get("visual_description", "")),
            "dialogue": dialogue,
        })

    reading_order = response.get("reading_order")
    if reading_order not in ("ltr", "rtl", "webtoon"):
        reading_order = "rtl"

    return {
        "panels": panels,
        "reading_order": reading_order,
        "overall_visual_description": str(response.get("overall_visual_description", "")),
        "scene_transition": bool(response.get("scene_transition", False)),
        "source": "ai",
        "model": response.get("_model"),
    }


# A page can be narrated while its first local reading (read-ahead OCR) is still
# running: the answer is saved with "no reading yet", the reading a moment later.
# That is not a changed page (26 Dec: it was asked for again right after its
# answer, one request of the day for nothing). (book, page) -> what the page
# looked like before and after that reading; after is None while it runs. A
# correction by the listener changes the page again and still counts.
_FIRST_READING: dict[tuple[str, int], tuple[str | None, str | None]] = {}


def _only_read_since(manga_id: str, page_number: int, made_from: str, now: str | None) -> bool:
    before, after = _FIRST_READING.get((manga_id, page_number), (None, None))
    return before is not None and made_from == before and after in (None, now)


@contextlib.contextmanager
def first_reading(manga_id: str, page_number: int):
    """Around the read-ahead OCR of a page nobody has narrated yet."""
    key = (manga_id, page_number)
    before = page_inputs_fingerprint(manga_id, page_number)
    _FIRST_READING[key] = (before, None)
    try:
        yield
    finally:
        after = page_inputs_fingerprint(manga_id, page_number)
        _FIRST_READING[key] = (before, after)
        if before is not None and after != before:
            _keep_answers_made_meanwhile(manga_id, page_number, before, after)


def _keep_answers_made_meanwhile(manga_id: str, page_number: int, before: str, after: str | None) -> None:
    """Every language and style of the page: also right after a restart."""
    with _merge_lock:
        for path in (STORY_DIR / manga_id).glob("ai_narration*.json"):
            items = _read_json(path, [])
            late = [x for x in items if isinstance(x, dict) and x.get("page_number") == page_number
                    and x.get("inputs_fp") == before] if isinstance(items, list) else []
            for x in late:
                x["inputs_fp"] = after
            if late:
                _write_json(path, items)


def page_inputs_fingerprint(manga_id: str, page_number: int) -> str | None:
    """What a page's narration was made from: the page image bytes and the
    page's OCR text (including the user's corrections). A changed input means
    the saved narration is out of date. None = nothing local to compare
    (the narration is then kept: no evidence it is stale)."""
    import hashlib

    if not re.fullmatch(r"[0-9a-f]{32}", manga_id or ""):
        return None
    h = hashlib.sha256()
    found = False
    base = DATA_DIR / "manga" / manga_id
    for ext in (".jpg", ".png", ".webp", ".jpeg", ".gif", ".bmp"):
        img = base / "pages" / f"page-{page_number:04d}{ext}"
        if img.is_file():
            h.update(b"img:" + hashlib.sha256(img.read_bytes()).digest())
            found = True
            break
    ocr = base / "ocr" / f"page-{page_number:04d}.json"
    if ocr.is_file():
        try:
            d = json.loads(ocr.read_text(encoding="utf-8"))
            words = " ".join(str(w.get("text", "")) for w in (d.get("words") or []) if isinstance(w, dict))
            # An empty reading (a page with no text, saved since 21 Dec) adds
            # nothing: the fingerprint stays exactly what it was before that
            # reading was saved, so saved narrations stay valid.
            if str(d.get("text", "")).strip() or words.strip():
                h.update(b"ocr:" + str(d.get("text", "")).encode("utf-8") + b"|" + words.encode("utf-8"))
                found = True
        except (OSError, ValueError):
            pass
    return h.hexdigest()[:24] if found else None


def _get_cache_key(manga_id: str, chapter_id: str | None, page_number: int, image_hash: str | None) -> str:
    """Cache key including the image hash so changed pages are re-analysed."""
    base = f"{manga_id}:{chapter_id or ''}:{page_number}"
    if image_hash:
        return f"{base}:{image_hash}"
    return base


def _unavailable_analysis(page_number: int, ocr_text: str, reason: str) -> dict[str, Any]:
    return {
        "page_number": page_number,
        "panels": [],
        "reading_order": "ltr",
        "overall_visual_description": (
            "Visual AI analysis unavailable — OCR-only fallback. " + reason
        ),
        "scene_transition": False,
        "source": "ocr",
        "confidence": 0.0,
        "available": False,
        "notes": [reason],
        "ocr_text": ocr_text,
    }


async def analyze_manga_page(
    manga_id: str,
    chapter_id: str | None,
    page_number: int,
    ocr_text: str,
    lang: str = "en",
    image_hash: str | None = None,
    fresh: bool = False,
) -> dict[str, Any]:
    """Analyse a page with Gemini vision, honouring consent and caching.
    ``fresh``: never answer from the saved analysis (a test must be real)."""
    s = settings_service.get()

    cache_key = _get_cache_key(manga_id, chapter_id, page_number, image_hash)
    cached = None if fresh else s.analysis_cache.get(cache_key)
    if isinstance(cached, dict) and cached.get("source") == "ai":
        api_usage.note_cache_hit("page_analysis")
        return cached

    if not s.gemini_api_key:
        return _unavailable_analysis(page_number, ocr_text, "No Gemini API key configured.")
    if not _check_consent():
        return _unavailable_analysis(page_number, ocr_text, "External image consent not granted.")
    if not s.gemini_enabled:
        return _unavailable_analysis(page_number, ocr_text, "Gemini provider is disabled.")

    result = await asyncio.to_thread(
        _gemini_vision_analyze, manga_id, chapter_id, page_number, ocr_text, lang
    )
    if "error" in result:
        return {**_unavailable_analysis(
            page_number, ocr_text,
            f"Gemini vision failed: {result.get('error')} — {result.get('detail', '')}".strip(),
        ), "failure": result}

    validated = _validate_analysis_response(result)
    validated["page_number"] = page_number
    validated["available"] = True
    s.analysis_cache[cache_key] = validated
    return validated


# ---------------------------------------------------------------------------
# StoryService
# ---------------------------------------------------------------------------

# Longest wait for the local reading of the pages of a request before it is sent:
# somebody is listening (counted from their click: finding the reading direction
# takes its part of it) / prepared ahead. What is not read by then goes without it.
READ_FIRST_S, READ_FIRST_AHEAD_S = 0.6, 12.0
# The asked page itself: its text says who speaks, and its language how the comic is
# read. Only the first page after a start of the app needs this long (2.5 s; 4.4 s on a
# busy computer, 31 Dec: 3 s were not enough). The request goes as soon as it is read.
READ_ASKED_S = 8.0


class StoryService:
    page_reader: Any = None  # reads one page locally if nobody has (main._ocr_if_missing)
    page_queue: Any = None   # the same for several pages, one after another in the background (main._ocr_ahead)

    def _read_first(self, manga_id: str, pages: list[int]) -> list[int] | None:
        """Every page of a request is read locally before it is sent, not only
        the asked one (31 Dec: pages 2 and 3 went without their text, and the
        answer had their bubbles from left to right in a Japanese comic, with
        the lines given to the wrong people; page 1 was right).
        None: all were read before. Otherwise the pages it did not get to in
        time (a page that was tried and has no text is not among them)."""
        from . import gemini_limits
        from .ocr_service import ocr_service

        reader = self.page_reader
        todo = [p for p in pages if ocr_service._load_cache(manga_id, p) is None] if reader else []  # noqa: SLF001
        if not todo:
            return None
        left = list(todo)
        ahead, waited = gemini_limits.PRIORITY.get() == "ahead", gemini_limits.waited_s()
        wait = READ_FIRST_AHEAD_S if ahead else max(0.0, READ_FIRST_S - waited)
        until = time.monotonic() + wait
        if not ahead and todo[0] == pages[0]:
            wait = max(wait, READ_ASKED_S - waited)

        def run() -> None:
            took = 0.0
            for p in todo:
                began = time.monotonic()
                # A page that would not be ready in time only takes the processor from the request.
                if began + took >= until and p != pages[0]:
                    return
                reader(manga_id, p)
                took = time.monotonic() - began
                left.remove(p)

        t = threading.Thread(target=run, daemon=True, name="read-before-asking")
        t.start()
        t.join(wait)
        return list(left)

    """Story mode operations used by the FastAPI layer."""

    # -- segments -----------------------------------------------------------

    @staticmethod
    def _without_sounds(manga_id: str, page_number: int, text: str, unclear_only: bool = False) -> str:
        """The page text without the lines the layout knows as drawn sounds (``unclear_only``:
        without those that were not read clearly: shown, but not said aloud). A line the
        reader corrected no longer matches and stays; nothing stored is changed."""
        from .ocr_service import ocr_service

        cached = ocr_service._load_cache(manga_id, page_number)  # noqa: SLF001 - established accessor
        lines = text.split("\n")
        for b in ((cached.layout if cached else None) or {}).get("blocks") or []:
            if not isinstance(b, dict) or b.get("kind") != "sfx":
                continue
            if unclear_only and (b.get("confidence") is None or b["confidence"] >= SOUND_CLEAR):
                continue
            said = [x.strip() for x in str(b.get("text") or "").split("\n") if x.strip()]
            for i in range(len(lines) - len(said) + 1):
                if said and [x.strip() for x in lines[i:i + len(said)]] == said:
                    del lines[i:i + len(said)]
                    break
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()

    def generate_segments_from_ocr(
        self, manga_id: str, chapter_id: str | None = None, lang: str = "en", pages: list[int] | None = None
    ) -> list[NarrationSegment]:
        """Build OCR-grounded narration segments (no AI); ``pages``: only these."""
        from .library import library_service
        from .ocr_service import ocr_service

        entry = library_service.get(manga_id)
        if entry is None:
            return []

        from .content_filter import clean_manga_pages

        segments: list[NarrationSegment] = []
        total = entry.page_count or 0
        # Narrate the cleaned view (no watermarks / credits / page numbers).
        # The OCR cache itself is untouched and remains the ground truth.
        cleaned = clean_manga_pages(manga_id, total, pages)
        # Each page says which language its text is really in (25 Dec: it was
        # labelled with the narration language, so Chinese page text was given
        # to the Hindi voice as it was).
        from . import book_language
        from .content_classifier import is_spanish

        sounds = settings_service.get().narrate_sound_effects
        written = book_language.resolve_source(manga_id).get("family")
        if written is None and is_spanish(" ".join(r.clean_text or "" for r in cleaned.values())):
            written = "es"
        for page_number in range(1, total + 1):
            res = cleaned.get(page_number)
            text = res.clean_text if res is not None else ""
            if text:
                text = self._without_sounds(manga_id, page_number, text, unclear_only=sounds)
            if not text:
                continue
            here = book_language.page_detected(manga_id, page_number)  # a page may differ from its book
            segments.append(NarrationSegment(
                segment_id=uuid.uuid4().hex,
                manga_id=manga_id,
                chapter_id=chapter_id,
                page_number=page_number,
                text=text,
                source="ocr",
                language=text_language(text, book_language.family(here) or written) or lang,
                order=len(segments),
                created_at=_now(),
                updated_at=_now(),
            ))
        return segments

    def list_segments(
        self, manga_id: str, chapter_id: str | None = None
    ) -> list[NarrationSegment]:
        raw = _read_json(_story_path(manga_id, "segments.json"), [])
        if not isinstance(raw, list):
            return []
        out: list[NarrationSegment] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            if chapter_id and item.get("chapter_id") not in (chapter_id, None):
                continue
            try:
                out.append(NarrationSegment(**item))
            except Exception:  # noqa: BLE001
                continue
        return out

    def _save_segments(self, manga_id: str, segments: list[NarrationSegment]) -> None:
        _write_json(
            _story_path(manga_id, "segments.json"),
            [s.model_dump() for s in segments],
        )

    # -- AI segment ---------------------------------------------------------

    async def generate_segment_from_ai(
        self,
        manga_id: str,
        chapter_id: str | None,
        page_number: int,
        ocr_text: str,
        lang: str = "en",
    ) -> AIStorySegment:
        """Generate a human-like, vision-grounded narration for one page.

        Uses the dedicated storytelling prompt (natural prose, continuity-aware)
        rather than the structured panel-analysis prompt. Falls back honestly when
        the provider is not configured or the call fails.
        """
        s = settings_service.get()
        base = AIStorySegment(
            segment_id=uuid.uuid4().hex,
            manga_id=manga_id,
            chapter_id=chapter_id,
            page_number=page_number,
            language=lang,
            source="ocr",
            created_at=_now(),
            updated_at=_now(),
            model_id=s.gemini_model,
        )

        if not s.gemini_api_key:
            base.narration = (
                "No Gemini API key is configured, so no AI narration can be "
                "generated. OCR text for this page is shown as-is."
            )
            base.dialogue = ocr_text or ""
            return base
        if not _check_consent():
            base.narration = (
                "External image consent is not granted, so the page image cannot "
                "be sent for AI narration. OCR text for this page is shown as-is."
            )
            base.dialogue = ocr_text or ""
            return base

        extra, src_lang = narrator_context(manga_id, page_number, lang)
        result = await asyncio.to_thread(
            _gemini_narrate_page,
            manga_id=manga_id,
            page_number=page_number,
            ocr_text=ocr_text,
            story_so_far="",
            lang=lang,
            **extra,
        )
        if "error" in result:
            base.narration = (
                f"AI narration unavailable for this page "
                f"({result.get('error')}): {result.get('detail', '')}".strip()
            )
            base.dialogue = ocr_text or ""
            return base

        dialogue_lines = _dialogue_to_lines(result.get("dialogue"))
        base.narration = str(result.get("narration", "")).strip() or (ocr_text or "")
        base.dialogue = "\n".join(dialogue_lines) or (ocr_text or "")
        base.characters = [str(c) for c in (result.get("characters") or []) if c]
        base.scene_transition = bool(result.get("scene_transition"))
        base.source = "ai"
        base.model_id = result.get("_model") or s.gemini_model
        base.generation_config = {
            "summary": str(result.get("summary", "")),
            "dialogue_lines": dialogue_lines,
            "consent_mode": s.consent_mode,
            "source_language": src_lang,
            "sequence": result.get("sequence") or [],
            "reading_order": result.get("reading_order"),
            "uncertain": [str(u) for u in (result.get("uncertain") or []) if u][:10],
            # Checker findings, kept apart from the capped "uncertain" list so
            # a warning is never cut off.
            **quality_fields(result),
        }
        return base

    # -- continuous chapter narration --------------------------------------

    def get_ai_narration(
        self, manga_id: str, lang: str = "en", style: str | None = None
    ) -> list[dict[str, Any]]:
        """Return cached AI page narration (ordered by page), or ``[]``."""
        raw = _read_json(_ai_narration_path(manga_id, lang, style), [])
        if not isinstance(raw, list):
            return []
        items = [x for x in raw if isinstance(x, dict) and x.get("narration")]
        items.sort(key=lambda x: int(x.get("page_number", 0)))
        return items

    def _save_ai_narration(
        self, manga_id: str, lang: str, segments: list[dict[str, Any]], style: str | None = None
    ) -> None:
        _write_json(_ai_narration_path(manga_id, lang, style), segments)

    def _merge_ai_narration(self, manga_id: str, lang: str, style: str | None, known: dict[int, dict[str, Any]],
                            new: dict[int, dict[str, Any]]) -> None:
        """Save ``new`` pages. A page another answer saved meanwhile stays: what
        is in the file wins over what was ``known`` when this work began."""
        path = _ai_narration_path(manga_id, lang, style)
        with _merge_lock:
            now = {int(x["page_number"]): x for x in self.get_ai_narration(manga_id, lang, style)}
            for k, x in known.items():
                if k not in now or (x.get("stale") and now[k].get("segment_id") == x.get("segment_id")):
                    now[k] = x
            now.update(new)
            _write_json(path, [now[k] for k in sorted(now) if k >= 1])

    def _narrate_pages(self, manga_id: str, page: int, total: int, group: int, lang: str, style: str | None,
                       so_far: str, extra: dict[str, Any], src_lang: str | None,
                       cached: dict[int, dict[str, Any]], make_item: Any, lane: Any = None) -> dict[str, Any]:
        """This page and the ones after it in one request (the Manga Reader's
        side of preparation.py). Returns the asked page's checked result."""
        from PIL import Image as _Image

        from . import preparation
        from .content_filter import clean_manga_pages

        book = f"story:{manga_id}"
        path = str(_ai_narration_path(manga_id, lang, style))
        coming = _PAGES_COMING.setdefault(path, {})
        size = preparation.group_size(book, group)
        pages, written = [page], src_lang
        for p in range(page + 1, min(total, page + size - 1) + 1):
            here = resolve_page_source(manga_id, p)[0]
            # Only a page KNOWN to be in another language begins a new request. A page
            # not read yet is unknown, not different (27 Dec: one request per page).
            if p in cached or p in coming or (here and written and here.split("-")[0] != written.split("-")[0]):
                break
            written = written or here
            pages.append(p)
        unread = self._read_first(manga_id, pages)
        if unread is not None:
            # A page whose text is not there yet goes with the next request, not unread with
            # this one: even with the reading direction told, its lines came back mixed up.
            pages = pages[:next((k for k, p in enumerate(pages) if k and p in unread), len(pages))]
            extra, src_lang = narrator_context(manga_id, page, lang)
        clean = clean_manga_pages(manga_id, total, pages)
        text = {p: clean[p].clean_text if p in clean else "" for p in pages}
        pages = pages[:preparation.fits([text[p] for p in pages], each=PAGE_WEIGHT)]
        pictures: dict[int, bytes] = {}

        def opener(p: int) -> Any:
            def look() -> Any:
                if p not in pictures:
                    got = _get_page_image_bytes(manga_id, p)
                    if got is None:
                        raise OSError("page image unavailable")
                    pictures[p] = got[0]
                im = _Image.open(io.BytesIO(pictures[p]))
                im.load()
                return im.convert("RGB")
            return look

        units: list[Any] = []
        try:
            return self._send_pages(manga_id, page, pages, total, lang, style, so_far, extra, src_lang, cached,
                                    make_item, text, pictures, opener, coming, units, lane)
        finally:
            if units and not units[0]._freed:  # noqa: SLF001 - it failed before anything was asked
                for u in units:
                    u.let_go()

    def _send_pages(self, manga_id: str, page: int, pages: list[int], total: int, lang: str, style: str | None,
                    so_far: str, extra: dict[str, Any], src_lang: str | None, cached: dict[int, dict[str, Any]],
                    make_item: Any, text: dict[int, str], pictures: dict[int, bytes], opener: Any,
                    coming: dict[int, threading.Event], units: list[Any], lane: Any = None) -> dict[str, Any]:
        from . import preparation
        from .ocr_service import ocr_service

        book = f"story:{manga_id}"
        way = "" if all(text[p].strip() for p in pages) else _direction_note(manga_id, src_lang)
        # A language is told for the whole group only when every page is known to be in it.
        shared = extra if all(resolve_page_source(manga_id, p)[0] == src_lang for p in pages) else {
            k: v for k, v in extra.items() if k not in ("source_language", "source_evidence")}
        for p in pages:
            got = _get_page_image_bytes(manga_id, p)
            if got is None:
                if p == page:
                    return {"error": "image_unavailable",
                            "detail": f"Could not get page {p} image: {page_image_error(manga_id, p)}"}
                break
            data, mime, w, h = got
            pictures[p] = data
            event = threading.Event()

            def save(res: dict[str, Any], p: int = p) -> None:
                if p != page:  # the asked page is saved by the caller, as always
                    self._merge_ai_narration(manga_id, lang, style, {},
                                             {p: make_item(p, res, resolve_page_source(manga_id, p)[0], so_far)})
                    api_usage.note_pages_done("story_narration")

            def free(p: int = p, event: threading.Event = event) -> None:
                coming.pop(p, None)
                event.set()

            if p != page:
                coming[p] = event
            units.append(preparation.Unit(
                id=str(p), number=p, image=_shrink_for_narration(data, mime, w, h), ocr_text=text[p],
                scope_note=_ocr_layout_note(manga_id, p, "" if ocr_is_noise(text[p]) else drop_drawing_lines(text[p]))
                or ("" if text[p].strip() else way),
                mark=f"{manga_id}:{p}:{hashlib.sha256(data).hexdigest()[:16]}", open=opener(p), save=save, free=free,
                places=_text_places(manga_id, p)))
        if lane is not None:
            lane.planned()
        if len(units) > 1:
            narration_log.also([f"{book}:{u.number}" for u in units[1:]])
        try:
            seen = ocr_service._load_cache(manga_id, page)  # noqa: SLF001 - which language it was read in
            ocr_lang = (seen.lang if seen else "") or ""
        except Exception:  # noqa: BLE001 - unknown language: the second reading is left out
            ocr_lang = ""

        def neighbour(p: int) -> Any:
            got = _get_page_image_bytes(manga_id, p) if 1 <= p <= total else None
            if got is None:
                return None
            pictures[p] = got[0]
            return f"{manga_id}:{p}:{hashlib.sha256(got[0]).hexdigest()[:16]}", opener(p)

        last = units[-1].number
        told_beside = page - 1 not in cached and page - 1 in coming
        before = neighbour(page - 1) if told_beside or (cached.get(page - 1) or {}).get("cut_after") else None
        after = neighbour(last + 1) if last + 1 not in cached or cached[last + 1].get("begun_before") else None

        def narrate(asked: list[dict[str, Any]], on_picture: Any = None) -> dict[str, Any]:
            one = asked[0]
            if len(asked) == 1 and not any(one.get(k) for k in ("cut_after", "cut_before", "reread")):
                r = _gemini_narrate_page(manga_id=manga_id, page_number=one["number"], ocr_text=one["ocr_text"],
                                         story_so_far=so_far, lang=lang, total_pages=total,
                                         **({"style": style} if style else {}),
                                         **({"speakers": one["speakers"]} if one.get("speakers") else {}), **extra)
                if "error" in r:
                    return r
                on_picture(0, r)
                return {"pictures": [r]}
            return _gemini_narrate_group(asked, story_so_far=so_far, lang=lang, total_pages=total, style=style,
                                         manga_id=manga_id, on_picture=on_picture, **shared)

        return preparation.prepare(units, book=book, narrate=narrate, ocr_lang=ocr_lang, before=before, after=after,
                                   lane=lane)

    async def generate_chapter_narration(
        self,
        manga_id: str,
        chapter_id: str | None = None,
        lang: str = "en",
        start_page: int = 1,
        end_page: int | None = None,
        force: bool = False,
        style: str | None = None,
        group: int = 1,
        beside: bool = False,
    ) -> dict[str, Any]:
        """Generate a continuous, human-like narration for pages in order.

        ``group`` > 1, for one asked page: the pages after it that are not
        narrated yet go along in the same request (preparation.py); this returns
        as soon as the asked page is there, the others are saved as they arrive.

        Pages are processed 1..N sequentially, carrying a running "story so far"
        summary forward so names, pronouns and tone stay consistent. Each page is
        grounded in its real rendered image (plus OCR as supplementary context).

        Returns ``{ok, segments, count, total_pages, model, lang, error,
        failed_page, note}``. Honest: on a provider/consent failure it returns
        ``ok: false`` with a clear reason and no fabricated narration.
        """
        from .library import library_service
        from .ocr_service import ocr_service

        s = settings_service.get()
        entry = library_service.get(manga_id)
        if entry is None:
            return {"ok": False, "error": "manga_not_found",
                    "detail": "Manga not found.", "segments": [], "count": 0}

        total = entry.page_count or 0
        if total <= 0:
            return {"ok": False, "error": "no_pages",
                    "detail": "This manga has no pages to narrate.",
                    "segments": [], "count": 0}

        if not s.gemini_api_key:
            return {"ok": False, "error": "no_api_key",
                    "detail": "No Gemini API key configured. Add one in Settings → AI Provider.",
                    "segments": [], "count": 0, "total_pages": total}
        if not GEMINI_AVAILABLE:
            return {"ok": False, "error": "sdk_missing",
                    "detail": "The google-genai SDK is not installed in the backend environment.",
                    "segments": [], "count": 0, "total_pages": total}
        if not _check_consent():
            return {"ok": False, "error": "no_consent",
                    "detail": "External image consent is not granted. Enable it in Settings → Privacy.",
                    "segments": [], "count": 0, "total_pages": total}

        start = max(1, int(start_page or 1))
        end = min(total, int(end_page) if end_page else total)
        if end < start:
            return {"ok": False, "error": "bad_range",
                    "detail": f"Invalid page range {start}..{end}.",
                    "segments": [], "count": 0, "total_pages": total}

        # One generation per book at a time: each page persists the whole
        # narration file, so two overlapping requests could otherwise drop a
        # page the other one just wrote. A second request simply waits.
        # Per book AND language/style (each has its own file): Hindi is never
        # queued behind an English request for the same book.
        file = str(_ai_narration_path(manga_id, lang, style))
        from . import preparation

        one = start == end and not force
        if beside:  # claimed by claim_beyond: this page is ours, nobody else asks for it
            with preparation.Lane(f"story:{file}") as lane:
                return await self._generate_chapter_narration_locked(
                    manga_id, chapter_id, lang, start, end, False, style, total, s, group, lane)
        coming = _PAGES_COMING.get(file, {}).get(start) if one else None
        if coming is not None:
            # This page is part of an answer that is arriving now: never asked twice.
            await asyncio.to_thread(coming.wait)
        lock = _NARRATION_LOCKS.setdefault(file, asyncio.Lock())
        async with gemini_limits.waited_async_lock(lock, workflow="story_mode", op="chapter_narration",
                                                   key=f"{manga_id}:{lang}:{style}"), \
                contextlib.AsyncExitStack() as stack:
            lane = preparation.Lane(f"story:{file}") if one else None
            if lane is not None:
                stack.enter_context(lane)
                _PAGES_ASKED.setdefault(file, set()).add(start)
                stack.callback(_PAGES_ASKED[file].discard, start)
            return await self._generate_chapter_narration_locked(
                manga_id, chapter_id, lang, start, end, force, style, total, s,
                group if one else 1, lane,
            )

    def look_ahead(self, manga_id: str, page: int | None, lang: str, style: str | None) -> None:
        """The local look at the pages from ``page`` (None: the saved place) on
        that Gemini has not narrated yet, before they are asked for
        (preparation.look_ahead). In the background; nothing is sent."""
        from . import preparation
        from .library import library_service
        from .ocr_service import ocr_service

        s = settings_service.get()
        entry = library_service.get(manga_id)
        if entry is None or not (s.gemini_api_key and GEMINI_AVAILABLE and _check_consent()):
            return

        def opener(p: int) -> Any:
            def look() -> Any:
                from PIL import Image as _Image

                got = _get_page_image_bytes(manga_id, p)
                if got is None:
                    raise OSError("page image unavailable")
                with _Image.open(io.BytesIO(got[0])) as im:
                    return im.convert("RGB")
            return look

        def run() -> None:
            try:
                total = entry.page_count or 0
                first = page
                if first is None:
                    saved = self.get_progress(manga_id)
                    first = (saved.current_page if saved else None) or 1  # a finished story has no place
                have = {int(x["page_number"]) for x in self.get_ai_narration(manga_id, lang, style)}
                todo = [p for p in range(max(1, first), total + 1) if p not in have][:GROUP_MAX]
                if self.page_queue:  # their text is there when they are asked for (31 Dec); at the opening only the first request's
                    self.page_queue(manga_id, todo[:preparation.START_GROUP] if page is None else todo)
                marks: dict[int, tuple[str, Any]] = {}
                for p in {q for p in todo for q in range(p, min(total, p + preparation.SPAN) + 1)}:
                    got = _get_page_image_bytes(manga_id, p)
                    if got is not None:
                        marks[p] = f"{manga_id}:{p}:{hashlib.sha256(got[0]).hexdigest()[:16]}", opener(p)
                items = []
                for p in todo:
                    seen = ocr_service._load_cache(manga_id, p)  # noqa: SLF001 - which language it was read in
                    if p in marks and seen is not None:
                        items.append((marks[p], [marks[q] for q in range(p + 1, p + 1 + preparation.SPAN) if q in marks],
                                      seen.lang or ""))
                preparation.look_ahead(f"story:{manga_id}", items)
            except Exception:  # noqa: BLE001 - only makes the next request quicker
                logging.getLogger("mangaverse").exception("looking ahead failed")

        threading.Thread(target=run, name="story-look-ahead", daemon=True).start()

    def claim_beyond(self, manga_id: str, page: int, lang: str, style: str | None,
                     slow: bool = False) -> tuple[int, Any] | None:
        """The first page after ``page`` that is neither narrated nor in the
        running request, marked as on its way, and how to let it go again;
        None: nothing to do beside that request now (preparation.py)."""
        from . import preparation
        from .library import library_service

        entry = library_service.get(manga_id)
        file = str(_ai_narration_path(manga_id, lang, style))
        if entry is None or not preparation.beside(f"story:{file}", third=slow):
            return None
        with _merge_lock:
            have = {int(x["page_number"]) for x in self.get_ai_narration(manga_id, lang, style)}
            coming = _PAGES_COMING.setdefault(file, {})
            for p in range(max(1, page) + 1, (entry.page_count or 0) + 1):
                if p in have or p in coming or p in _PAGES_ASKED.get(file, ()):
                    continue
                event = coming[p] = threading.Event()

                def let_go() -> None:
                    if coming.get(p) is event:
                        coming.pop(p, None)
                    event.set()

                return p, let_go
        return None

    async def _generate_chapter_narration_locked(
        self, manga_id: str, chapter_id: str | None, lang: str, start: int, end: int,
        force: bool, style: str | None, total: int, s: Any, group: int = 1, lane: Any = None,
    ) -> dict[str, Any]:
        t_request = time.perf_counter()
        timings: list[dict[str, Any]] = []
        # Load any cached narration so we can reuse pages and seed continuity.
        cached = {int(x["page_number"]): x for x in self.get_ai_narration(manga_id, lang, style)}
        # Dependency check: a saved page whose inputs (image / OCR incl.
        # corrections) changed since it was written is redone. Pages saved
        # before fingerprints existed, or with nothing to compare, are kept.
        # A model or prompt change alone does NOT discard work (quota).
        stale_pages: list[int] = []
        stale_items: dict[int, dict[str, Any]] = {}
        if not force:
            for pg in range(start, end + 1):
                item = cached.get(pg)
                old = (item or {}).get("inputs_fp")
                now_fp = page_inputs_fingerprint(manga_id, pg) if old else None
                if old and old != now_fp and not _only_read_since(manga_id, pg, old, now_fp):
                    stale_pages.append(pg)
                    stale_items[pg] = {**cached.pop(pg), "stale": True}

        new_items: dict[int, dict[str, Any]] = {}

        def _keep() -> None:
            # A stale page not redone (quota, error) keeps its old narration,
            # marked stale: work is never thrown away. Pages of a group answer
            # may be written at the same moment: only added to, never replaced.
            self._merge_ai_narration(manga_id, lang, style, {**stale_items, **cached}, new_items)
        model_name = s.gemini_model or "gemini-3.6-flash"
        from .content_filter import clean_manga_pages
        t_clean = time.perf_counter()
        # Only pages that will actually be sent need their OCR cleaned.
        todo = [pg for pg in range(start, end + 1) if force or pg not in cached]
        cleaned = clean_manga_pages(manga_id, total, todo) if todo else {}
        clean_ms = round((time.perf_counter() - t_clean) * 1000)

        # Seed "story so far" from the pages immediately before start.
        from . import spoken_language

        story_so_far_parts: list[str] = []
        for pg in range(1, start):
            summary = spoken_language.usable_summary(cached.get(pg), _cached_summary(cached.get(pg)), lang)
            if summary:
                story_so_far_parts.append(summary)
        on_way = _PAGES_COMING.get(str(_ai_narration_path(manga_id, lang, style)), {})
        beside_me = [pg for pg in range(max(1, start - GROUP_MAX), start) if pg not in cached and pg in on_way]
        if beside_me and todo:
            from . import preparation

            read = clean_manga_pages(manga_id, total, beside_me)
            story_so_far_parts.append(preparation.being_told(
                [(pg, read[pg].clean_text if pg in read else "") for pg in beside_me]))
        story_so_far = " ".join(story_so_far_parts).strip()

        def make_item(page_number: int, result: dict[str, Any], src_lang: str | None, so_far: str) -> dict[str, Any]:
            dialogue_lines = _dialogue_to_lines(result.get("dialogue"))
            summary = str(result.get("summary", "")).strip()
            return {
                "segment_id": uuid.uuid4().hex,
                "manga_id": manga_id,
                "chapter_id": chapter_id,
                "page_number": page_number,
                "order": page_number - 1,
                "title": "",
                "narration": str(result.get("narration", "")).strip(),
                "dialogue": "\n".join(dialogue_lines),
                "characters": [str(c) for c in (result.get("characters") or []) if c],
                "actions": [],
                "expressions": [],
                "scene_transition": bool(result.get("scene_transition")),
                "important_objects": [],
                "source": "ai",
                "language": lang,
                "duration_seconds": None,
                "created_at": _now(),
                "updated_at": _now(),
                "model_id": result.get("_model") or model_name,
                "generation_config": {
                    "summary": summary,
                    "dialogue_lines": dialogue_lines,
                    "story_so_far": so_far,
                    "style": style or "natural",
                },
                "script": _clean_script(result.get("script")),
                "uncertain": ([str(u) for u in (result.get("uncertain") or []) if u][:10]
                              + speaker_doubts(result)),
                "order_check": [str(w) for w in (result.get("order_check") or [])][:5],
                **quality_fields(result),
                "prompt_version": PROMPT_VERSION,
                "style": style or "natural",
                "invented_content": False,
                "inputs_fp": page_inputs_fingerprint(manga_id, page_number),
                # The page's own language when this narration was made (None =
                # unknown). Metadata only: older saves without it stay valid.
                "source_language": src_lang,
                # Ordered segments (page → panel → line) and the checked
                # reading-order summary; absent in older saves.
                "sequence": result.get("sequence") or [],
                "reading_order": result.get("reading_order"),
            }

        produced: list[dict[str, Any]] = []
        errors: list[str] = []
        failed_page: int | None = None
        quota_info: dict[str, Any] | None = None
        error_code: str | None = None
        retry_after_s: float | None = None
        not_sent = False
        guidance: dict[str, Any] | None = None

        for page_number in range(start, end + 1):
            if not force and page_number in cached:
                item = dict(cached[page_number])
                produced.append(item)
                api_usage.note_cache_hit("story_narration")
                timings.append({"page": page_number, "cached": True})
                summary = spoken_language.usable_summary(item, _cached_summary(item), lang)
                if summary:
                    story_so_far = f"{story_so_far} {summary}".strip()
                continue

            # Cleaned OCR (watermarks/credits/URLs removed) is supplementary
            # context; the original OCR cache is never modified.
            page_clean = cleaned.get(page_number)
            ocr_text = page_clean.clean_text if page_clean is not None else ""

            # Run the blocking SDK call off the event loop so the UI stays
            # responsive (page images, status polls) while pages are narrated.
            extra, src_lang = narrator_context(manga_id, page_number, lang)
            t_call = time.perf_counter()
            if group > 1:
                result = await asyncio.to_thread(
                    self._narrate_pages, manga_id, page_number, total, group, lang, style,
                    _tail(story_so_far), extra, src_lang, cached, make_item, lane)
            else:
                result = await asyncio.to_thread(
                    _gemini_narrate_page,
                    manga_id=manga_id,
                    page_number=page_number,
                    ocr_text=ocr_text,
                    story_so_far=_tail(story_so_far),
                    lang=lang,
                    total_pages=total,
                    **({"style": style} if style else {}),
                    **extra,
                )
            call_ms = round((time.perf_counter() - t_call) * 1000)
            timings.append({"page": page_number, "cached": False, "gemini_ms": call_ms})
            if "error" in result:
                errors.append(
                    f"Page {page_number}: {result.get('error')} — {result.get('detail', '')}"
                )
                failed_page = page_number
                quota_info = result.get("quota")
                retry_after_s = result.get("retry_after_s")
                not_sent = bool(result.get("not_sent"))
                error_code = str(result.get("error") or "gemini_call_failed")
                guidance = GEMINI_ERROR_GUIDANCE.get(error_code)
                if not_sent and guidance and result.get("message"):  # its own words, not the other request's failure
                    guidance = {**guidance, **{k: result[k] for k in ("title", "message", "solution") if result.get(k)}}
                break

            item = make_item(page_number, result, src_lang, _tail(story_so_far))
            summary = str(result.get("summary", "")).strip()
            new_items[page_number] = item
            produced.append(item)
            cached[page_number] = item
            api_usage.note_pages_done("story_narration")
            summary = spoken_language.usable_summary(result, summary, lang)
            if summary:
                story_so_far = f"{story_so_far} {summary}".strip()

            # Persist incrementally so a later failure still keeps progress.
            _keep()

            # Spacing between requests adapts to real rate-limit answers
            # (pacing.py): 0.35 s normally, longer after a 429.
            if page_number < end:
                await asyncio.sleep(pacing.delay())

        # Final persist (includes reused cached pages).
        _keep()

        ok = failed_page is None
        # Pending work (9.10): pages of this request still missing after a stop
        # are remembered with the reason, so they can be resumed later; pages
        # done now leave the list. Nothing is retried automatically.
        try:
            done = {pg for pg in range(start, end + 1) if pg in cached}
            prev = next((p.get("pages") or [] for p in api_usage.pending()
                         if p.get("manga_id") == manga_id and p.get("lang") == lang
                         and (p.get("style") or "natural") == (style or "natural")), [])
            missing = set(prev) | ({pg for pg in range(start, end + 1)} - done if not ok else set())
            missing -= done
            api_usage.set_pending(manga_id, lang, style, sorted(missing), error_code or "stopped",
                                  (quota_info or {}).get("reset_at") if isinstance(quota_info, dict) else None)
        except Exception:  # noqa: BLE001 - bookkeeping only
            pass
        return {
            "ok": ok,
            "segments": present_segments(produced, among=list({**cached, **new_items}.values())),
            "count": len(produced),
            "total_pages": total,
            "start_page": start,
            "end_page": end,
            "model": model_name,
            "stale_pages_redone": stale_pages,
            "lang": lang,
            "style": style or "natural",
            "error": errors[0] if errors else None,
            "error_code": error_code,
            "failed_page": failed_page,
            # Plain explanation + next step for the user (no secrets).
            "error_title": guidance["title"] if guidance else None,
            "error_message": guidance["message"] if guidance else None,
            "error_solution": guidance["solution"] if guidance else None,
            "retryable": guidance["retry"] if guidance else None,
            # Temporary trouble: when asking again makes sense (gemini_health).
            "retry_after_s": retry_after_s,
            "not_sent": not_sent,  # held back in MangaVerse: Gemini was not asked
            "quota": quota_info,
            # Real measured stage times (ms): OCR clean-up for the pages sent,
            # one Gemini call per generated page (image + prompt + response),
            # and the whole request. Cached pages cost no Gemini call.
            "timings": {
                "ocr_clean_ms": clean_ms,
                "pages": timings,
                "total_ms": round((time.perf_counter() - t_request) * 1000),
            },
            "note": (
                f"Generated narration for pages {start}–{end} of {total}."
                if ok
                else f"Stopped at page {failed_page}. Pages before it were saved."
            ),
        }


    # -- memory -------------------------------------------------------------

    def get_memory(self, manga_id: str) -> StoryMemory | None:
        raw = _read_json(_story_path(manga_id, "memory.json"), None)
        if not isinstance(raw, dict):
            return None
        try:
            return StoryMemory(**raw)
        except Exception:  # noqa: BLE001
            return None

    def update_memory(
        self, manga_id: str, timeline: list[dict[str, Any]] | None = None, **fields: Any
    ) -> StoryMemory:
        memory = self.get_memory(manga_id) or StoryMemory(manga_id=manga_id)
        if timeline is not None:
            memory.timeline = timeline
        for key, value in fields.items():
            if hasattr(memory, key):
                setattr(memory, key, value)
        memory.updated_at = _now()
        _write_json(_story_path(manga_id, "memory.json"), memory.model_dump())
        return memory

    def rebuild_memory_from_ai(self, manga_id: str) -> dict[str, Any]:
        s = settings_service.get()
        if not _llm_available():
            return {
                "ok": False,
                "rebuilt": False,
                "reason": "No Gemini API key configured.",
                "note": "Nothing was fabricated. Configure a key in Settings to enable AI memory rebuild.",
            }
        if not _check_consent():
            return {
                "ok": False,
                "rebuilt": False,
                "reason": "External image consent not granted.",
                "note": "Grant consent in Settings → Privacy before sending page images.",
            }
        # Rebuild from the OCR-grounded segment cache; image analysis runs per
        # page through generate_segment_from_ai when the reader requests it.
        from .library import library_service

        entry = library_service.get(manga_id)
        page_count = entry.page_count if entry else 0
        self.update_memory(
            manga_id,
            timeline=[{"type": "pages", "count": page_count, "model": s.gemini_model}],
        )
        return {
            "ok": True,
            "rebuilt": True,
            "page_count": page_count,
            "model": s.gemini_model,
            "note": "Memory timeline rebuilt. Page analysis happens on demand with consent.",
        }

    def get_ai_chapter_context(self, manga_id: str, chapter_id: str) -> dict[str, Any]:
        from .library import library_service
        from .ocr_service import ocr_service

        entry = library_service.get(manga_id)
        if entry is None:
            return {"manga_id": manga_id, "chapter_id": chapter_id, "pages": []}

        pages: list[dict[str, Any]] = []
        for page_number in range(1, (entry.page_count or 0) + 1):
            cached = ocr_service._load_cache(manga_id, page_number)  # type: ignore[attr-defined]
            pages.append({
                "page_number": page_number,
                "text": (cached.text if cached else "") or "",
                "source": (cached.source if cached else "none"),
            })
        return {
            "manga_id": manga_id,
            "chapter_id": chapter_id,
            "pages": pages,
            "note": "OCR-extracted text only. Page references retained.",
        }

    # -- progress -----------------------------------------------------------

    def save_progress(self, manga_id: str, progress: StoryProgress) -> StoryProgress:
        if not isinstance(progress, StoryProgress):
            progress = StoryProgress(**progress)
        if not progress.manga_id:
            progress.manga_id = manga_id
        progress.last_segment_at = _now()
        # A place that is older than the saved one (a slow request that arrives
        # after a newer one) changes nothing. A clock ahead locks nothing out.
        now = time.time() * 1000
        progress.client_ts = min(progress.client_ts, now) if progress.client_ts is not None else now
        with _progress_lock:
            have = self.get_progress(manga_id)
            if have and have.client_ts is not None and progress.client_ts < have.client_ts <= now:
                return have
            _write_json(_story_path(manga_id, "progress.json"), progress.model_dump())
        return progress

    def get_progress(self, manga_id: str) -> StoryProgress | None:
        raw = _read_json(_story_path(manga_id, "progress.json"), None)
        if not isinstance(raw, dict):
            return None
        try:
            return StoryProgress(**raw)
        except Exception:  # noqa: BLE001
            return None

    # -- misc ---------------------------------------------------------------

    def analyze_page(
        self,
        manga_id: str,
        chapter_id: str | None,
        page_number: int,
        ocr_text: str,
        lang: str = "en",
        fresh: bool = False,
    ):
        return analyze_manga_page(manga_id, chapter_id, page_number, ocr_text, lang, fresh=fresh)

    def delete_manga_data(self, manga_id: str) -> bool:
        import shutil

        path = STORY_DIR / manga_id
        if path.is_dir():
            shutil.rmtree(path)
        return True


# Singleton
story_service = StoryService()
