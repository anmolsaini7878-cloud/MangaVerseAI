"""Pydantic response models. Honest fields; nothing invented."""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    app: str
    version: str
    pypdf_version: str
    pillow_version: str | None
    tesseract_available: bool
    tesseract_version: str | None
    tesseract_languages: list[str]
    tessdata_dir: str | None
    ocr_supported_languages: list[str]
    upload_dir: str
    max_upload_bytes: int
    local_only: bool = True
    ai_story_engine: bool = False
    # Extended service availability (MangaVerseAI platform)
    library_service: bool = True
    ocr_service: bool = True
    translation_available: bool = False
    ai_available: bool = False
    supported_import_formats: list[str] = Field(default_factory=list)


class DocumentInfo(BaseModel):
    doc_id: str
    original_filename: str
    size_bytes: int
    page_count: int
    stored_name: str
    title: str | None = None
    author: str | None = None
    subject: str | None = None
    creator: str | None = None
    producer: str | None = None
    pdf_version: str | None = None
    encrypted: bool = False
    file_url: str | None = None


class PageInfo(BaseModel):
    page_number: int
    width: float | None = None
    height: float | None = None


class PageListResponse(BaseModel):
    doc_id: str
    page_count: int
    pages: list[PageInfo]


class PageTextResponse(BaseModel):
    doc_id: str
    page_number: int
    text: str
    source: str  # "pypdf" | "ocr" | "none"
    ocr_used: bool = False
    ocr_lang: str | None = None
    notes: list[str] = Field(default_factory=list)


class OcrResponse(BaseModel):
    text: str
    lang: str
    engine: str = "tesseract"
    notes: list[str] = Field(default_factory=list)


class OcrLanguagesResponse(BaseModel):
    available: list[str]
    supported: list[str]
    tesseract_available: bool
    tesseract_version: str | None
    tessdata_dir: str | None


class ErrorResponse(BaseModel):
    detail: str


class StoryEngineInfo(BaseModel):
    implemented: bool = False
    name: str = "future-story-engine"
    description: str = (
        "Extensible interface only. No LLM/AI story comprehension is implemented. "
        "No story events, dialogue, or speaker identities are invented."
    )
    capabilities: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Manga library models
# ---------------------------------------------------------------------------


class MangaFormat(str):
    PDF = "pdf"
    CBZ = "cbz"
    ZIP = "zip"
    IMAGES = "images"


class MangaStatus(str):
    READING = "reading"
    COMPLETED = "completed"
    DROPPED = "dropped"
    PLAN_TO_READ = "plan_to_read"


class ReadingDirection(str):
    LTR = "ltr"
    RTL = "rtl"


class ReaderMode(str):
    SINGLE = "single"
    DOUBLE = "double"
    VERTICAL = "vertical"


class Chapter(BaseModel):
    chapter_id: str
    manga_id: str
    title: str
    chapter_number: int | None = None
    volume: str | None = None
    page_count: int = 0
    start_page: int = 1  # absolute page within manga
    end_page: int = 1
    reading_order: int = 1
    created_at: str | None = None


class Page(BaseModel):
    page_id: str
    chapter_id: str
    manga_id: str
    page_number: int  # 1-based within chapter
    absolute_page: int  # 1-based within manga
    image_url: str
    width: int | None = None
    height: int | None = None
    file_size_bytes: int = 0
    format: str | None = None
    has_extractable_text: bool = False
    ocr_cached: bool = False
    translation_cached: bool = False
    created_at: str | None = None


class Manga(BaseModel):
    manga_id: str
    title: str
    author: str | None = None
    artist: str | None = None
    genre: str | None = None
    description: str | None = None
    format: str  # pdf | cbz | zip | images
    source_path: str | None = None  # relative to project root
    cover_url: str | None = None
    total_pages: int = 0
    total_chapters: int = 0
    file_size_bytes: int = 0
    reading_direction: str = ReadingDirection.LTR
    status: str = MangaStatus.READING
    rating: int | None = None
    user_notes: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    last_read_at: str | None = None
    chapters: list[Chapter] = Field(default_factory=list)
    pages: list[Page] = Field(default_factory=list)
    progress_percent: float = 0.0
    current_page: int = 0
    # Universal import (R5): what the content looked like and how to read it.
    content_kind: str | None = None
    recommended_mode: str | None = None
    # The direction is still being read from the pages (backend/direction_jobs.py).
    direction_pending: bool = False
    # An older comic read against the direction its pages show: offered, never applied.
    direction_suggestion: str | None = None
    direction_looking: bool = False


class MangaListItem(BaseModel):
    manga_id: str
    title: str
    format: str
    cover_url: str | None = None
    total_pages: int = 0
    total_chapters: int = 0
    reading_direction: str = ReadingDirection.LTR
    status: str = MangaStatus.READING
    progress_percent: float = 0.0
    current_page: int = 0
    last_opened_at: str | None = None
    created_at: str | None = None
    file_size_bytes: int = 0
    # Personal library flags (data/userdata). Optional → old clients unaffected.
    favorite: bool = False
    hidden: bool = False
    original_title: str | None = None
    furthest_page: int = 0


class ImportResult(BaseModel):
    manga_id: str
    title: str
    format: str
    total_pages: int
    total_chapters: int
    cover_url: str | None = None
    file_size_bytes: int = 0
    chapters: list[Chapter] = Field(default_factory=list)
    pages: list[Page] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# OCR models
# ---------------------------------------------------------------------------


class OcrWord(BaseModel):
    text: str
    confidence: float
    left: int
    top: int
    width: int
    height: int


class OcrPageResult(BaseModel):
    page_number: int
    text: str
    source: str = "ocr"
    lang: str | None = None
    confidence: float | None = None
    words: list[OcrWord] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    cached: bool = False
    # In-page reading order (panels, block kinds, confidences, uncertain spots).
    layout: dict[str, Any] | None = None
    # OCR engine that produced the text ("tesseract" | "ppocr") and its
    # version/models; None = saved before engines were recorded (Tesseract).
    engine: str | None = None
    engine_info: dict[str, Any] | None = None
    # The page's language as the app found it (backend/page_language.py).
    language: dict[str, Any] | None = None


class OcrCorrectRequest(BaseModel):
    corrected_text: str


# ---------------------------------------------------------------------------
# Reading progress models
# ---------------------------------------------------------------------------


class ProgressUpsert(BaseModel):
    chapter_id: str | None = None
    page_number: int = 1
    percent: float = 0.0
    reading_direction: str = ReadingDirection.LTR
    completed: bool = False


class ProgressResponse(BaseModel):
    manga_id: str
    chapter_id: str | None = None
    page_number: int = 1
    percent: float = 0.0
    reading_direction: str = ReadingDirection.LTR
    completed: bool = False
    last_read_at: str | None = None
    updated_at: str | None = None


# ---------------------------------------------------------------------------
# Translation models
# ---------------------------------------------------------------------------


class TranslateRequest(BaseModel):
    # `text` may be empty when `manga_id` + `page_number` identify a page whose
    # cached OCR text should be translated instead.
    text: str = ""
    source_lang: str = "auto"
    target_lang: str = "en"
    manga_id: str | None = None
    page_number: int | None = None


class TranslateResponse(BaseModel):
    id: str | None = None
    translated_text: str
    source_text: str
    source_lang: str
    target_lang: str
    provider_id: str
    available: bool = False
    error: str | None = None
    # Where the source text came from: "text" (request body) or "ocr".
    source: str = "text"
    # True when a cached translation was reused instead of calling the provider.
    cached: bool = False
    manga_id: str | None = None
    page_number: int | None = None
    # True when real book context (character names, previous page) was sent
    # with the text for consistent names across pages.
    context_used: bool = False


class ProviderInfo(BaseModel):
    id: str
    name: str
    available: bool


# ---------------------------------------------------------------------------
# AI story understanding / chat models
# ---------------------------------------------------------------------------


class ChatRequest(BaseModel):
    manga_id: str
    chapter_id: str | None = None
    page_number: int | None = None
    message: str
    context: str = ""
    # What the reader wrote about the story ("Additional context"). Not page text.
    note: str = ""
    # The reader's preferred answer language (en | hi). Never the manga's
    # original language. Falls back to the saved response_language setting.
    language: str | None = None


class ChatResponse(BaseModel):
    id: str | None = None
    answer: str
    question: str
    provider_id: str
    available: bool = False
    error: str | None = None
    source_pages: list[int] = Field(default_factory=list)
    invented_content: bool = False
    # True only when the answer actually used the rendered page image.
    vision_used: bool = False
    # Whether external image consent was granted for this request.
    image_consent: bool = False


# ---------------------------------------------------------------------------
# Settings models
# ---------------------------------------------------------------------------


class SettingUpdate(BaseModel):
    key: str
    value: Any


class StorageInfo(BaseModel):
    local_only: bool = True
    manga_count: int = 0
    library_bytes: int = 0
    manga_bytes: int = 0
    uploads_dir: str | None = None
    data_dir: str | None = None
    external_uploads: bool = False


class Settings(BaseModel):
    interface_language: str = "en"
    ocr_language: str = "eng+hin"
    narration_language: str = "en"
    response_language: str = "en"
    reading_direction: str = ReadingDirection.LTR
    reading_direction_chosen: bool = False
    reader_mode: str = ReaderMode.SINGLE
    default_zoom: float = 1.2
    fit_to_screen: bool = True
    fullscreen: bool = False
    keyboard_nav: bool = True
    autosave_progress: bool = True
    ocr_confidence_min: float = 0.0
    ocr_reprocess_on_open: bool = False
    narration_rate: float = 1.0
    narration_pitch: float = 1.0
    narration_volume: float = 1.0
    narration_voice_name: str | None = None
    narration_auto_progression: bool = False
    narrate_sound_effects: bool = True
    # Voice engine choice. These were stored but missing from the API
    # response, so the saved engine was never restored after a reload.
    tts_engine: str = "browser"
    mithi_language: str = "hi"
    mithi_voice: str = "charvi"
    mithi_gender_filter: str = "all"
    translation_provider: str = "none"
    ai_provider: str = "none"
    theme: str = "dark"
    show_toasts: bool = True


class SettingsOut(Settings):
    """Settings as returned by the API — API keys are masked, never raw."""

    ai_provider: str = "gemini"
    gemini_provider: str = "gemini"
    gemini_enabled: bool = True
    gemini_model: str = "gemini-3.6-flash"
    gemini_model_status: dict[str, Any] = Field(default_factory=dict)
    supported_gemini_models: list[str] = Field(default_factory=list)
    gemini_api_key_set: bool = False
    gemini_api_key_masked: str = ""
    grok_provider: str = "grok"
    grok_enabled: bool = False
    grok_model: str = "grok-4.7"
    grok_api_key_set: bool = False
    grok_api_key_masked: str = ""
    consent_mode: str = "none"
    secure_storage: bool = True
    analysis_cache_size: int = 0


# ---------------------------------------------------------------------------
# Story mode / page-synchronized narration models
# ---------------------------------------------------------------------------


class NarrationSegment(BaseModel):
    segment_id: str
    manga_id: str
    chapter_id: str | None = None
    page_number: int
    panel_id: str | None = None
    panel_box: dict[str, int] | None = None  # {left, top, right, bottom}
    text: str  # narration text (from OCR or user-written)
    source: str = "ocr"  # ocr | user | passthrough
    language: str = "en"
    order: int = 0  # sequence within chapter
    duration_seconds: float | None = None
    created_at: str | None = None
    updated_at: str | None = None


class NarrationSegmentCreate(BaseModel):
    manga_id: str
    chapter_id: str | None = None
    page_number: int
    panel_id: str | None = None
    panel_box: dict[str, int] | None = None
    text: str
    source: str = "ocr"
    language: str = "en"
    order: int = 0
    duration_seconds: float | None = None


class NarrationSegmentUpdate(BaseModel):
    text: str | None = None
    source: str | None = None
    language: str | None = None
    order: int | None = None
    duration_seconds: float | None = None
    panel_box: dict[str, int] | None = None


class CharacterProfile(BaseModel):
    character_id: str
    manga_id: str
    name: str
    description: str | None = None
    first_seen_page: int | None = None
    voice_note: str | None = None


class StoryEvent(BaseModel):
    event_id: str
    manga_id: str
    chapter_id: str | None = None
    page_number: int
    description: str
    order: int = 0


class StoryMemory(BaseModel):
    manga_id: str
    characters: list[CharacterProfile] = Field(default_factory=list)
    events: list[StoryEvent] = Field(default_factory=list)
    timeline: list[dict[str, Any]] = Field(default_factory=list)
    important_objects: list[dict[str, Any]] = Field(default_factory=list)
    updated_at: str | None = None


class StoryProgress(BaseModel):
    manga_id: str
    chapter_id: str | None = None
    current_segment: int = 0
    total_segments: int = 0
    # The page itself (22 Dec): the index above counts narrated pages only.
    current_page: int | None = None
    completed: bool = False
    last_segment_at: str | None = None
    # How far current_page's text was heard, and which text that was.
    text_offset: int | None = None
    text_check: str | None = None
    client_ts: float | None = Field(None, allow_inf_nan=False)


class AIStorySegment(BaseModel):
    """AI-generated story segment with natural narration, characters, actions, etc.

    Pydantic model for AI-generated story segments. When source is "ai" or "hybrid",
    the segment contains AI-generated story elements grounded in the actual page's
    OCR text and visual context.

    Important: AI segments never fabricate missing information. They either use
    actual AI generation (when provider configured) or fall back to OCR text
    with honest "unavailable" markers.
    """
    segment_id: str
    manga_id: str
    chapter_id: str | None = None
    page_number: int = 1
    panel_id: str | None = None
    panel_box: dict[str, int] | None = None
    # AI-generated content
    title: str = ""
    narration: str = ""  # Natural story narration (not just OCR read aloud)
    dialogue: str = ""  # Key dialogue from this panel
    characters: list[str] = Field(default_factory=list)  # Characters present
    actions: list[str] = Field(default_factory=list)  # Actions described
    expressions: list[str] = Field(default_factory=list)  # Expressions described
    scene_transition: bool = False
    important_objects: list[str] = Field(default_factory=list)
    # Source tracking
    source: str = "ocr"  # "ocr", "ai", or "hybrid"
    language: str = "en"
    order: int = 0
    duration_seconds: float | None = None
    created_at: str | None = None
    updated_at: str | None = None
    model_id: str | None = None
    generation_config: dict[str, Any] = Field(default_factory=dict)

    model_config = {"populate_by_name": True}


class StorySegment(BaseModel):
    """Narration segment for story mode — OCR-sourced or AI-enhanced.

    This is the core segment type used throughout the story mode UI.
    Segments always retain their source page reference.
    """
    segment_id: str
    manga_id: str
    chapter_id: str | None = None
    page_number: int = 1
    panel_id: str | None = None
    panel_box: dict[str, int] | None = None
    text: str = ""
    source: str = "ocr"
    language: str = "en"
    order: int = 0
    duration_seconds: float | None = None
    created_at: str | None = None
    updated_at: str | None = None

    model_config = {"populate_by_name": True}


# ---------------------------------------------------------------------------
# Local Mithi v2 Flash TTS models
# ---------------------------------------------------------------------------


class MithiPreviewRequest(BaseModel):
    language: str = "hi"
    voice: str = "charvi"


class MithiSynthesizeRequest(BaseModel):
    text: str
    language: str = "hi"
    voice: str = "charvi"
    manga_id: str | None = None
    page_number: int | None = None
    force: bool = False
    # Client-chosen id; POST /api/tts/mithi/cancel with it skips this request
    # if it is still waiting for its turn (the listener moved on).
    request_id: str | None = None


class MithiBenchmarkRequest(BaseModel):
    device: str = "cpu"
    sentences: int = 3
