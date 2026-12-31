"""Translation provider architecture (provider-based, honest availability).

Gemini is the only real provider and is used **only** when the user has saved a
key and enabled it in Settings. With no provider, translation is clearly
unavailable and the rest of the app keeps working.

Only *text* (OCR/extracted text or typed text) is sent for translation — never a
manga page image. Translation results are cached on disk so the same text is not
sent twice.
"""
from __future__ import annotations

import hashlib
import json
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from . import safe_io
from .config import DATA_DIR

TRANSLATION_DIR: Path = DATA_DIR / "translation"
HISTORY_PATH: Path = TRANSLATION_DIR / "history.json"
CACHE_PATH: Path = TRANSLATION_DIR / "cache.json"

# Human-readable language names used inside the provider prompt.
LANGUAGE_NAMES: dict[str, str] = {
    "en": "English",
    "hi": "Hindi (Devanagari script)",
    "ja": "Japanese",
    "zh": "Mandarin Chinese (Simplified Chinese script)",
    "es": "Spanish",
    "ko": "Korean",
}


# Source-language names: Chinese keeps its script (zh-Hans / zh-Hant) so a
# Traditional text is never presented to the model as Simplified, and the two
# never share a cache entry. Plain "zh" = Chinese, script not stated.
SOURCE_NAMES: dict[str, str] = {
    "zh": "Chinese (Simplified or Traditional script)",
    "zh-Hans": "Chinese written in Simplified Chinese characters (zh-Hans); keep reading it as Simplified",
    "zh-Hant": "Chinese written in Traditional Chinese characters (zh-Hant); keep reading it as Traditional, "
               "never as Simplified",
}


def _normalize_source(value: str | None) -> str:
    """Like _normalize_lang, for a SOURCE language: Chinese keeps its script
    when the code states it (zh-TW/zh-HK/zh-MO/zh-Hant/chi_tra -> zh-Hant;
    zh-CN/zh-SG/zh-Hans/chi_sim -> zh-Hans; plain zh -> zh)."""
    v = (value or "auto").strip()
    base = _normalize_lang(v, "auto")
    if base != "zh":
        return base
    low = v.lower().replace("_", "-")
    if low.startswith(("zh-hant", "zh-tw", "zh-hk", "zh-mo", "chi-tra")):
        return "zh-Hant"
    if low.startswith(("zh-hans", "zh-cn", "zh-sg", "chi-sim")):
        return "zh-Hans"
    return "zh"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_lang(value: str | None, default: str = "auto") -> str:
    v = (value or default).strip().lower()
    # Accept "en-US", "hi-IN", "eng", "hin" style codes from the UI / OCR.
    if v.startswith(("hi", "hin")):
        return "hi"
    if v.startswith(("en", "eng")):
        return "en"
    if v.startswith(("ja", "jp", "jpn")):
        return "ja"
    if v.startswith(("zh", "cmn", "chi")):
        return "zh"
    if v.startswith(("es", "spa")):
        return "es"
    if v.startswith(("ko", "kor")):
        return "ko"
    return "auto"


def _accepts_context(provider: Any) -> bool:
    import inspect

    try:
        return "context" in inspect.signature(provider.translate).parameters
    except (TypeError, ValueError):
        return False


def book_context(manga_id: str | None, page_number: int | None, target_lang: str,
                 max_chars: int = 1200, history: list[Any] | None = None) -> str:
    """Consistency context for translating a page of a book: known character
    names (from Story Memory) and the previous page's OCR text and, if any,
    its earlier translation into the same language. Only real stored data is
    used; returns "" when there is nothing."""
    if not manga_id:
        return ""
    parts: list[str] = []
    try:
        from .story_intel import get_memory

        names = []
        for c in (get_memory(manga_id).get("characters") or []):
            n = str((c or {}).get("name") or "").strip()
            if n and n not in names:
                names.append(n)
        if names:
            parts.append("Character names (keep them exactly as written): " + ", ".join(names[:30]))
    except Exception:  # noqa: BLE001 - memory is optional
        pass
    if page_number and page_number > 1:
        prev = page_number - 1
        try:
            from .ocr_service import ocr_service

            cached = ocr_service._load_cache(manga_id, prev)
            if cached and cached.text.strip():
                parts.append(f"Previous page ({prev}) original text:\n" + cached.text.strip()[:500])
        except Exception:  # noqa: BLE001
            pass
        try:
            for t in reversed(history if history is not None else translation_service._history):
                if t.manga_id == manga_id and t.page_number == prev and t.target_lang == target_lang:
                    parts.append(f"Previous page ({prev}) earlier translation:\n" + t.translated_text.strip()[:500])
                    break
        except Exception:  # noqa: BLE001
            pass
    return "\n\n".join(parts)[:max_chars]


# Raise when the wording of _TRANSLATION_PROMPT changes what a translation says.
PROMPT_VERSION = 2


def _cache_key(text: str, source_lang: str, target_lang: str, provider_id: str) -> str:
    """The key of before 26 Dec: only read any more, for translations saved then."""
    payload = f"{provider_id}\x00{source_lang}\x00{target_lang}\x00{text}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _saved_key(text: str, source_lang: str, target_lang: str, provider: Any,
               manga_id: str | None, page_number: int | None) -> str:
    """Everything that decides a translation: the text, both languages, the model
    and prompt, and the page whose names and story are sent along - "He's here."
    of one book is not the "He's here." of another."""
    version = getattr(provider, "cache_version", None)
    parts = [provider.id, version() if callable(version) else "", source_lang, target_lang,
             manga_id or "", str(page_number or "") if manga_id else "", text]
    return "2-" + hashlib.sha256("\x00".join(parts).encode("utf-8")).hexdigest()


class TranslationProvider(Protocol):
    """Interface a translation provider must satisfy."""

    id: str
    name: str
    available: bool  # True only when actually configured/usable

    def translate(self, text: str, source_lang: str, target_lang: str) -> str: ...
    def supported_languages(self) -> list[str]: ...


class UnavailableProvider:
    """Built-in provider that honestly reports translation as unavailable."""

    id = "none"
    name = "Translation unavailable (no provider configured)"
    available = False

    def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        raise RuntimeError("No translation provider is configured. Configure a provider in settings.")

    def supported_languages(self) -> list[str]:
        return []


_TRANSLATION_PROMPT = """You are a professional manga translator.
Translate the text below from {source} into {target}.

Rules:
- Translate ONLY the supplied text. Do not add commentary, notes, or extra lines.
- Keep character names, honorifics and untranslatable proper nouns as they are.
- Keep who does what to whom, singular and plural, negation, questions, tense, relations, titles and
  politeness. A girl, woman, man or boy stays one (Hindi: लड़की, महिला, आदमी, लड़का - not "व्यक्ति"), verbs
  agree with them, also in their own words; when the text leaves someone's gender open, do not assume one.
- Preserve line breaks so each original line maps to one translated line.
- If a fragment is unreadable OCR noise, leave it as-is rather than inventing meaning.
- Output the translation only, with no preamble and no quotation marks.
{context}
Text to translate:
\"\"\"
{text}
\"\"\"
"""


class GeminiTranslationProvider:
    """Text translation through the app's single saved Gemini configuration.

    ``available`` is a property so saving or removing the key takes effect
    immediately, without restarting the backend.
    """

    id = "gemini"
    name = "Google Gemini"

    @property
    def available(self) -> bool:
        from .settings import settings_service

        s = settings_service.get()
        if not (s.gemini_enabled and s.gemini_api_key):
            return False
        try:
            from .story_service import GEMINI_AVAILABLE
        except Exception:  # noqa: BLE001 - SDK import problems mean unavailable
            return False
        return bool(GEMINI_AVAILABLE)

    def supported_languages(self) -> list[str]:
        return ["en", "hi", "ja", "zh", "zh-Hans", "zh-Hant", "ko", "es", "auto"]

    def cache_version(self) -> str:
        from .settings import settings_service

        return f"{settings_service.get().gemini_model}|{PROMPT_VERSION}"

    def translate(self, text: str, source_lang: str = "auto", target_lang: str = "en",
                  context: str | None = None) -> str:
        from .settings import settings_service
        from .story_service import _gemini_generate_text

        s = settings_service.get()
        if not s.gemini_api_key:
            raise RuntimeError("No Gemini API key configured. Add one in Settings → AI Provider.")
        if not s.gemini_enabled:
            raise RuntimeError("Gemini is disabled in Settings.")

        source = _normalize_source(source_lang)
        target = _normalize_lang(target_lang, "en")
        source_name = (
            "the original language (detect it yourself)" if source == "auto"
            # As a SOURCE, Chinese keeps its script when known (manhua are
            # often Traditional); the target label stays Simplified.
            else SOURCE_NAMES.get(source) or LANGUAGE_NAMES.get(source, source)
        )
        target_name = LANGUAGE_NAMES.get(target, target)

        ctx_block = ""
        if context and context.strip():
            ctx_block = (
                "\nBackground from the same book, for consistency ONLY. Do NOT translate it, "
                "do NOT output it, and do NOT add anything from it to the translation:\n"
                f"<<<\n{context.strip()}\n>>>\n"
            )
        prompt = _TRANSLATION_PROMPT.format(
            source=source_name, target=target_name, text=text.strip(), context=ctx_block
        )
        from . import api_usage

        with api_usage.feature("translation"):
            res = _gemini_generate_text(s.gemini_api_key, s.gemini_model, prompt)
        if not res.get("ok"):
            from .story_service import plain_failure

            raise RuntimeError(plain_failure(res))
        out = str(res.get("text") or "").strip()
        if not out:
            raise RuntimeError("Gemini returned an empty translation.")
        # Defensive: strip a wrapping code fence or matching quotes.
        if out.startswith("```") and out.endswith("```"):
            out = out.strip("`").strip()
            if out.lower().startswith(("text", "translation")):
                out = out.split("\n", 1)[-1].strip()
        from . import line_check

        if line_check.page_left_untranslated(text, out, target, source):
            api_usage.note_unusable("translation")
            raise RuntimeError("Gemini left this text untranslated, so it was not saved. Try again.")
        return out


@dataclass
class Translation:
    id: str
    manga_id: str | None
    page_number: int | None
    source_text: str
    translated_text: str
    source_lang: str
    target_lang: str
    provider_id: str
    created_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Translation":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class TranslationService:
    def __init__(self) -> None:
        TRANSLATION_DIR.mkdir(parents=True, exist_ok=True)
        self._providers: dict[str, TranslationProvider] = {"none": UnavailableProvider()}
        self._active_id: str = "none"
        self._history: list[Translation] = self._load_history()
        self._cache: dict[str, dict[str, Any]] = self._load_cache()
        self._lock = threading.Lock()

    # ---- persistence ----
    def _load_history(self) -> list[Translation]:
        if not HISTORY_PATH.is_file():
            return []
        try:
            return [Translation.from_dict(d) for d in safe_io.read_saved(HISTORY_PATH, [], tries=5)]
        except TypeError:
            return []

    def _save_history(self) -> None:
        safe_io.write_json(HISTORY_PATH, [t.to_dict() for t in self._history])

    def _load_cache(self) -> dict[str, dict[str, Any]]:
        return safe_io.read_saved(CACHE_PATH, {}, tries=5)

    def _save_cache(self) -> None:
        safe_io.write_json(CACHE_PATH, self._cache)

    # ---- provider management ----
    def register(self, provider: TranslationProvider) -> None:
        self._providers[provider.id] = provider

    def list_providers(self) -> list[dict[str, Any]]:
        providers = list(self._providers.values())
        # Hide the placeholder once a real provider is usable, so the UI shows
        # Gemini rather than a contradictory "no provider" entry.
        if any(bool(p.available) for p in providers):
            providers = [p for p in providers if p.id != "none"]
        return [
            {"id": p.id, "name": p.name, "available": bool(p.available)}
            for p in providers
        ]

    def set_active(self, provider_id: str) -> None:
        if provider_id not in self._providers:
            raise KeyError(f"Unknown translation provider: {provider_id}")
        self._active_id = provider_id

    def active_provider(self) -> TranslationProvider:
        # Auto-select Gemini as soon as it is genuinely available, even if it was
        # configured after startup.
        if self._active_id == "none":
            gemini = self._providers.get("gemini")
            if gemini is not None and gemini.available:
                self._active_id = "gemini"
        return self._providers[self._active_id]

    def active_id(self) -> str:
        return self.active_provider().id

    def available(self) -> bool:
        return bool(self.active_provider().available)

    def unavailable_reason(self) -> str:
        """Explain exactly why translation cannot run right now."""
        from .settings import settings_service

        s = settings_service.get()
        if not s.gemini_api_key:
            return (
                "Translation needs an AI provider. No Gemini API key is saved. "
                "Add a free Gemini API key in Settings → AI Provider, or keep using "
                "local Tesseract OCR (OCR & Correction) without translation."
            )
        if not s.gemini_enabled:
            return (
                "Translation is unavailable because the Gemini provider is disabled "
                "in Settings → AI Provider. Enable it to translate text."
            )
        try:
            from .story_service import GEMINI_AVAILABLE
        except Exception:  # noqa: BLE001
            GEMINI_AVAILABLE = False
        if not GEMINI_AVAILABLE:
            return (
                "Translation is unavailable because the google-genai SDK is not "
                "installed in the backend environment."
            )
        return "No translation provider is configured."

    # ---- cache ----
    def _saved(self, text: str, source: str, target: str, provider: Any,
               manga_id: str | None, page_number: int | None) -> dict[str, Any] | None:
        entry = self._cache.get(_saved_key(text, source, target, provider, manga_id, page_number))
        if entry:
            return entry
        # Saved before 26 Dec: still good, but only on the page it was made for.
        old = self._cache.get(_cache_key(text, source, target, provider.id))
        if old and (old.get("manga_id") or None) == (manga_id or None) and (
                not manga_id or old.get("page_number") == page_number):
            return old
        return None

    def lookup(
        self, text: str, source_lang: str = "auto", target_lang: str = "en",
        manga_id: str | None = None, page_number: int | None = None,
    ) -> dict[str, Any] | None:
        source = _normalize_source(source_lang)
        target = _normalize_lang(target_lang, "en")
        provider = self.active_provider()
        if not provider.available:
            return None
        with self._lock:
            entry = self._saved(text.strip(), source, target, provider, manga_id, page_number)
        return dict(entry) if entry else None

    def clear_cache(self) -> int:
        n = len(self._cache)
        self._cache = {}
        self._save_cache()
        return n

    # ---- translation ----
    def translate(
        self,
        text: str,
        source_lang: str = "auto",
        target_lang: str = "en",
        manga_id: str | None = None,
        page_number: int | None = None,
        use_cache: bool = True,
    ) -> dict[str, Any]:
        """Translate text using the active provider. Honest errors surfaced."""
        provider = self.active_provider()
        source = _normalize_source(source_lang)
        target = _normalize_lang(target_lang, "en")

        def _unavailable(reason: str) -> dict[str, Any]:
            return {
                "id": None,
                "translated_text": "",
                "source_text": text,
                "source_lang": source,
                "target_lang": target,
                "provider_id": provider.id,
                "available": False,
                "error": reason,
                "cached": False,
            }

        if not provider.available:
            return _unavailable(self.unavailable_reason())
        if not text or not text.strip():
            return {
                "id": None,
                "translated_text": "",
                "source_text": text,
                "source_lang": source,
                "target_lang": target,
                "provider_id": provider.id,
                "available": True,
                "error": "No text to translate. Run OCR on this page first.",
                "cached": False,
            }

        stripped = text.strip()
        # Taken before the request: a model chosen meanwhile did not write the answer.
        key = _saved_key(stripped, source, target, provider, manga_id, page_number)
        if use_cache:
            with self._lock:
                cached_entry = self._saved(stripped, source, target, provider, manga_id, page_number)
            if cached_entry:
                return {
                    "id": cached_entry.get("id"),
                    "translated_text": cached_entry.get("translated_text", ""),
                    "source_text": text,
                    "source_lang": source,
                    "target_lang": target,
                    "provider_id": provider.id,
                    "available": True,
                    "error": None,
                    "cached": True,
                }

        context = book_context(manga_id, page_number, target, history=self._history) if manga_id else ""
        try:
            if context and _accepts_context(provider):
                translated = provider.translate(text, source, target, context=context)
            else:
                context = ""
                translated = provider.translate(text, source, target)
        except Exception as e:  # noqa: BLE001
            return {
                "id": None,
                "translated_text": "",
                "source_text": text,
                "source_lang": source,
                "target_lang": target,
                "provider_id": provider.id,
                "available": True,
                "error": f"Translation failed: {e}",
                "cached": False,
            }

        translation = Translation(
            id=uuid.uuid4().hex,
            manga_id=manga_id,
            page_number=page_number,
            source_text=text,
            translated_text=translated,
            source_lang=source,
            target_lang=target,
            provider_id=provider.id,
        )
        with self._lock:
            self._history.append(translation)
            self._save_history()
            self._cache[key] = {
                "id": translation.id,
                "translated_text": translated,
                "source_lang": source,
                "target_lang": target,
                "provider_id": provider.id,
                "manga_id": manga_id,
                "page_number": page_number,
                "created_at": translation.created_at,
            }
            self._save_cache()
        return {
            "id": translation.id,
            "translated_text": translated,
            "source_text": text,
            "source_lang": source,
            "target_lang": target,
            "provider_id": provider.id,
            "available": True,
            "error": None,
            "cached": False,
            "context_used": bool(context),
        }

    def history(self, manga_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        items = self._history
        if manga_id is not None:
            items = [t for t in items if t.manga_id == manga_id]
        items = sorted(items, key=lambda t: t.created_at, reverse=True)[:limit]
        return [t.to_dict() for t in items]

    def delete_history(self, manga_id: str | None = None) -> int:
        before = len(self._history)
        if manga_id is None:
            self._history = []
        else:
            self._history = [t for t in self._history if t.manga_id != manga_id]
        self._save_history()
        return before - len(self._history)


# Singleton. Gemini is registered against the same settings the rest of the app
# uses; it reports unavailable (honestly) until a key is saved.
translation_service = TranslationService()
translation_service.register(GeminiTranslationProvider())


# ---------------------------------------------------------------------------
# Example provider skeleton (not wired to any real service).
# ---------------------------------------------------------------------------

class ExampleLocalDictionaryProvider:
    """Placeholder skeleton for a future local dictionary provider.

    NOT ACTIVE by default. Register it in settings only if you implement it.
    """

    id = "example-local-dict"
    name = "Example local dictionary (not implemented)"
    available = False

    def translate(self, text: str, source_lang: str, target_lang: str) -> str:
        raise RuntimeError("Local dictionary provider not implemented.")

    def supported_languages(self) -> list[str]:
        return []
