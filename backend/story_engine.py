"""Extensible **future** Story Engine interface.

This prototype does NOT implement LLM-based story comprehension. There is no
AI provider, no API key, no local LLM. The only built-in implementation is a
*passthrough* that returns the page's extracted text unchanged and invents
nothing.

Future engines (e.g. a local or hosted LLM) can implement `StoryEngine` and be
plugged in later without changing callers. They MUST NOT fabricate story
events, dialogue, or speaker identities; honest provenance is required.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable


@dataclass
class StoryPageInput:
    doc_id: str | None
    page_number: int
    page_count: int
    extracted_text: str
    language_hint: str | None = None  # e.g. "en" / "hi"; never guessed as fact


@dataclass
class StoryPageResult:
    page_number: int
    narration_text: str          # text safe to narrate; equals source text for passthrough
    source: str                  # "pypdf" | "ocr" | "none"
    invented_content: bool       # ALWAYS False here; future engines must keep honest provenance
    notes: list[str] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class StoryEngine(Protocol):
    """Interface a future Story Engine must satisfy."""

    id: str
    name: str
    implemented: bool

    def process_page(self, data: StoryPageInput) -> StoryPageResult: ...


class PassthroughStoryEngine:
    """Default engine: no AI. Returns extracted text verbatim; invents nothing."""

    id = "passthrough"
    name = "Passthrough (no AI story comprehension)"
    implemented = True  # this trivial engine IS implemented; AI story engine is NOT

    def process_page(self, data: StoryPageInput) -> StoryPageResult:
        return StoryPageResult(
            page_number=data.page_number,
            narration_text=data.extracted_text,
            source="pypdf",
            invented_content=False,
            notes=["Passthrough engine: no AI; text returned exactly as extracted."],
        )
