"""AI story understanding provider architecture (modular LLM provider, honest availability).

Google Gemini is the single supported provider when the user has configured a
key in Settings (DPAPI-encrypted). With no key, story understanding is clearly
unavailable and the rest of the app keeps working. No story events, dialogue, or
speaker identities are ever fabricated.
Providers implement `LLMProvider`. An `AiService` manages provider selection
and per-manga chapter context.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

from . import safe_io
from .config import DATA_DIR

AI_DIR: Path = DATA_DIR / "ai"
CONTEXT_PATH: Path = AI_DIR / "chapter_context.json"
NOTES_PATH: Path = AI_DIR / "character_notes.json"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class LLMProvider(Protocol):
    """Interface an LLM story-understanding provider must satisfy."""

    id: str
    name: str
    available: bool  # True only when actually configured/usable

    def ask(
        self,
        question: str,
        context: str,
        image: tuple[bytes, str] | None = None,
        language: str | None = None,
    ) -> str: ...
    def supported_languages(self) -> list[str]: ...


class UnavailableLLMProvider:
    """Built-in provider that honestly reports AI story understanding as unavailable."""

    id = "none"
    name = "AI story understanding unavailable (no LLM provider configured)"
    available = False

    def ask(
        self,
        question: str,
        context: str,
        image: tuple[bytes, str] | None = None,
        language: str | None = None,
    ) -> str:
        raise RuntimeError(
            "No LLM/AI provider is configured. Configure one in Settings → AI Provider. "
            "No story details are invented."
        )

    def supported_languages(self) -> list[str]:
        return []


_ASSISTANT_PROMPT = """You are the Reading Assistant inside a manga reader.
Answer the reader's question using ONLY the page text and context supplied
below. Rules:
- Never invent characters, dialogue, events, or page numbers.
- If the supplied text does not contain the answer, say so plainly and suggest
  opening the relevant page or running OCR first.
- Be concise: 2 to 5 sentences. Prefer quoting short lines that actually appear
  in the text.
"""

_ASSISTANT_VISION_PROMPT = """You are the Reading Assistant inside a manga reader.
You are given the ACTUAL image of exactly one manga page (and, when available,
OCR text from that same page as supplementary context). Rules:
- Describe only what is visibly drawn: characters, poses, expressions, setting,
  panel layout, and readable speech/thought/narration boxes.
- Transcribe a line only when it is clearly legible in the image. Never invent
  names, dialogue, events, page numbers, or details that are not visible.
- If something is ambiguous, unreadable, or cropped, say so instead of guessing.
- Answer the reader's question directly and concisely (2 to 5 sentences).
- The page image is the primary source; OCR text is optional and may be wrong.
"""


def with_note(context: str, note: str) -> str:
    """The page's text and, apart from it, what the reader wrote about the story."""
    note = (note or "").strip()
    if not note:
        return context
    return (
        f"{context.strip() or '(no OCR text available)'}\n\n"
        "Reader's own note about the story (written by the reader, not seen on the "
        "page; it may be used to answer: say then that it comes from the reader's note):\n"
        f"{note}"
    )


class GeminiLLMProvider:
    """Gemini-backed story understanding for the Reading Assistant.

    This provider deliberately uses the app's **single** saved configuration
    (``settings_service``): the DPAPI-encrypted API key, the selected model and
    the enabled flag. There is no second key store and nothing is hardcoded.

    ``available`` is a property so that saving/removing the key or switching the
    model takes effect immediately, without restarting the backend.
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
        return ["en", "hi"]

    def ask(
        self,
        question: str,
        context: str,
        image: tuple[bytes, str] | None = None,
        language: str | None = None,
    ) -> str:
        """Answer from the page image and/or OCR text, using the saved config.

        When ``image`` is provided (only after explicit consent, enforced by the
        caller) the real page image is the primary source and OCR is optional.
        ``language`` is the reader's chosen answer language (en | hi); it is never
        the manga's source language.
        """
        from .settings import settings_service
        from . import api_usage
        from .story_service import _gemini_generate_text, _gemini_generate_with_image

        s = settings_service.get()
        if not s.gemini_api_key:
            raise RuntimeError("No Gemini API key configured.")
        if not s.gemini_enabled:
            raise RuntimeError("Gemini provider is disabled in Settings.")

        target_lang = (language or s.response_language or s.narration_language or "en").lower()
        if target_lang.startswith("hi"):
            lang_note = (
                "Write the whole answer in natural, conversational Hindi using "
                "Devanagari script. Keep character names and important terms as "
                "they appear on the page."
            )
        else:
            lang_note = (
                "Write the whole answer in natural, clear English. Keep character "
                "names and important terms as they appear on the page."
            )
        ocr_block = context.strip() if context and context.strip() else "(no OCR text available)"

        if image is not None:
            image_bytes, mime_type = image
            prompt = (
                f"{_ASSISTANT_VISION_PROMPT}\n{lang_note}\n\n"
                f"OCR text for this page (optional, may be missing or wrong):\n"
                f"{ocr_block}\n\n"
                f"Reader's question:\n{question.strip()}"
            )
            with api_usage.feature("assistant"):
                res = _gemini_generate_with_image(
                    api_key=s.gemini_api_key,
                    model_name=s.gemini_model,
                    prompt=prompt,
                    image_bytes=image_bytes,
                    mime_type=mime_type,
                    temperature=0.3,
                )
        else:
            prompt = (
                f"{_ASSISTANT_PROMPT}\n{lang_note}\n\n"
                f"Page text / context (this is the only source you may use):\n"
                f"{ocr_block}\n\n"
                f"Reader's question:\n{question.strip()}"
            )
            with api_usage.feature("assistant"):
                res = _gemini_generate_text(s.gemini_api_key, s.gemini_model, prompt)

        if not res.get("ok"):
            from .story_service import plain_failure

            raise RuntimeError(plain_failure(res))
        text = (res.get("text") or "").strip()
        if not text:
            raise RuntimeError("Gemini returned an empty answer.")
        return text


@dataclass
class ChapterContext:
    manga_id: str
    chapter_id: str | None
    chapter_title: str | None
    summary: str | None = None
    characters: list[str] = field(default_factory=list)
    timeline: list[str] = field(default_factory=list)
    important_events: list[str] = field(default_factory=list)
    updated_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ChapterContext":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class QAEntry:
    id: str
    manga_id: str
    chapter_id: str | None
    page_number: int | None
    question: str
    answer: str
    source_pages: list[int] = field(default_factory=list)
    provider_id: str = "none"
    created_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "QAEntry":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class AiService:
    def __init__(self) -> None:
        AI_DIR.mkdir(parents=True, exist_ok=True)
        self._providers: dict[str, LLMProvider] = {"none": UnavailableLLMProvider()}
        self._active_id: str = "none"
        self._contexts: dict[str, ChapterContext] = {}
        self._qa: list[QAEntry] = []
        self._loaded = False
        try:
            self._ensure_loaded()
        except OSError:
            pass  # in use at start: the app still starts; read before the first use instead

    # ---- persistence helpers ----
    def _ensure_loaded(self) -> None:
        """Read the saved history once. While a file is in use this raises
        (safe_io.FileBusy), so an unread history is never shown as empty nor
        saved over."""
        if self._loaded:
            return
        contexts = self._load_json(CONTEXT_PATH, dict, lambda d: {k: ChapterContext.from_dict(v) for k, v in d.items()})
        qa = self._load_json(NOTES_PATH, list, lambda d: [QAEntry.from_dict(x) for x in d])
        self._contexts, self._qa, self._loaded = contexts, qa, True

    @staticmethod
    def _load_json(path: Path, kind: type, convert: Any) -> Any:
        try:
            data = safe_io.read_json(path, kind())
            if isinstance(data, kind):
                return convert(data)
        except (safe_io.FileCorrupt, TypeError, AttributeError):
            pass
        safe_io.set_aside(path)  # unreadable: kept under another name, not overwritten
        return kind()

    def _save_json_dict(self, path: Path, data: dict[str, Any]) -> None:
        safe_io.write_json(path, {k: v.to_dict() for k, v in data.items()})

    def _save_json_list(self, path: Path, data: list[Any]) -> None:
        safe_io.write_json(path, [v.to_dict() for v in data])

    # ---- provider management ----
    def register(self, provider: LLMProvider) -> None:
        self._providers[provider.id] = provider

    def list_providers(self) -> list[dict[str, Any]]:
        providers = list(self._providers.values())
        # Hide the "unavailable" placeholder once a real provider is usable, so
        # the UI shows Gemini rather than a contradictory "no provider" entry.
        if any(bool(p.available) for p in providers):
            providers = [p for p in providers if p.id != "none"]
        return [
            {"id": p.id, "name": p.name, "available": bool(p.available)}
            for p in providers
        ]

    def set_active(self, provider_id: str) -> None:
        if provider_id not in self._providers:
            raise KeyError(f"Unknown AI provider: {provider_id}")
        self._active_id = provider_id

    def active_provider(self) -> LLMProvider:
        # Auto-select Gemini as soon as it is genuinely available. This is what
        # makes the Reading Assistant pick up a key saved after startup (or a
        # fresh restart) without a separate registration step.
        if self._active_id == "none":
            gemini = self._providers.get("gemini")
            if gemini is not None and gemini.available:
                self._active_id = "gemini"
        return self._providers[self._active_id]

    def active_id(self) -> str:
        # Reflects auto-selection of a newly available provider.
        return self.active_provider().id

    def available(self) -> bool:
        return bool(self.active_provider().available)

    # ---- chapter context ----
    def get_context(self, manga_id: str, chapter_id: str | None = None) -> ChapterContext | None:
        key = f"{manga_id}:{chapter_id or 'global'}"
        self._ensure_loaded()
        return self._contexts.get(key)

    def update_context(
        self,
        manga_id: str,
        chapter_id: str | None,
        **fields: Any,
    ) -> ChapterContext:
        self._ensure_loaded()
        key = f"{manga_id}:{chapter_id or 'global'}"
        ctx = self._contexts.get(key)
        if ctx is None:
            ctx = ChapterContext(manga_id=manga_id, chapter_id=chapter_id)
        for k, v in fields.items():
            if hasattr(ctx, k):
                setattr(ctx, k, v)
        ctx.updated_at = _now()
        self._contexts[key] = ctx
        self._save_json_dict(CONTEXT_PATH, self._contexts)
        return ctx

    # ---- Q&A ----
    def ask(
        self,
        question: str,
        manga_id: str,
        chapter_id: str | None = None,
        page_number: int | None = None,
        context: str = "",
        source_pages: list[int] | None = None,
        image: tuple[bytes, str] | None = None,
        language: str | None = None,
    ) -> dict[str, Any]:
        """Ask a question using the active LLM provider. Honest when unavailable.

        ``image`` is ``(jpeg_bytes, mime_type)`` for the single page being asked
        about. The caller is responsible for enforcing image consent before
        passing it.
        """
        provider = self.active_provider()
        vision_requested = image is not None
        if not provider.available:
            return {
                "id": None,
                "answer": "",
                "question": question,
                "provider_id": provider.id,
                "available": False,
                "error": "No LLM/AI provider is configured. Add a Gemini API key in Settings → AI Provider. No story details are invented.",
                "source_pages": source_pages or [],
                "invented_content": False,
                "vision_used": False,
            }
        if not question or not question.strip():
            return {
                "id": None,
                "answer": "",
                "question": question,
                "provider_id": provider.id,
                "available": True,
                "error": None,
                "source_pages": source_pages or [],
                "vision_used": False,
            }
        self._ensure_loaded()  # before the request: a file in use must not waste it
        try:
            answer = provider.ask(question, context, image=image, language=language)
        except Exception as e:  # noqa: BLE001
            return {
                "id": None,
                "answer": "",
                "question": question,
                "provider_id": provider.id,
                "available": bool(provider.available),
                "error": f"AI request failed: {e}",
                "source_pages": source_pages or [],
                "vision_used": False,
            }
        entry = QAEntry(
            id=uuid.uuid4().hex,
            manga_id=manga_id,
            chapter_id=chapter_id,
            page_number=page_number,
            question=question,
            answer=answer,
            source_pages=source_pages or [],
            provider_id=provider.id,
        )
        self._qa.append(entry)
        self._save_json_list(NOTES_PATH, self._qa)
        return {
            "id": entry.id,
            "answer": answer,
            "question": question,
            "provider_id": provider.id,
            "available": True,
            "error": None,
            "source_pages": source_pages or [],
            "vision_used": vision_requested,
        }

    def qa_history(self, manga_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        self._ensure_loaded()
        items = self._qa
        if manga_id is not None:
            items = [q for q in items if q.manga_id == manga_id]
        items = sorted(items, key=lambda q: q.created_at, reverse=True)[:limit]
        return [q.to_dict() for q in items]

    def delete_qa_history(self, manga_id: str | None = None) -> int:
        self._ensure_loaded()
        before = len(self._qa)
        if manga_id is None:
            self._qa = []
        else:
            self._qa = [q for q in self._qa if q.manga_id != manga_id]
        self._save_json_list(NOTES_PATH, self._qa)
        return before - len(self._qa)


# Singleton. Gemini is registered against the same settings the rest of the app
# uses; it reports unavailable (honestly) until a key is saved.
ai_service = AiService()
ai_service.register(GeminiLLMProvider())


# ---------------------------------------------------------------------------
# Example provider skeleton (not active by default).
# ---------------------------------------------------------------------------

class ExampleLocalLLMProvider:
    """Placeholder skeleton for a future local LLM provider.

    NOT ACTIVE by default. Register it only if you implement a real provider.
    Must NOT fabricate story events, dialogue, or speaker identities.
    """

    id = "example-local-llm"
    name = "Example local LLM (not implemented)"
    available = False

    def ask(self, question: str, context: str) -> str:
        raise RuntimeError("Local LLM provider not implemented.")

    def supported_languages(self) -> list[str]:
        return []
