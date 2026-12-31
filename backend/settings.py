"""User settings service (local-first).

Stores reading preferences, language, OCR, narration, and AI provider
preferences in ``data/settings.json``.

API keys are **not** stored in that file. They are encrypted with Windows
DPAPI via :mod:`backend.secure_store` and kept in ``data/secrets.json``.
The in-memory :class:`Settings` object still exposes ``gemini_api_key`` /
``grok_api_key`` so the vision pipeline can use them, but those values are
never serialized to ``settings.json`` nor returned by the settings API.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DATA_DIR, UPLOAD_DIR
from . import secure_store
from . import safe_io

SETTINGS_PATH: Path = DATA_DIR / "settings.json"

_SECRET_FIELDS = ("gemini_api_key", "grok_api_key")

# Gemini model ids offered by this build. These are configuration choices, not
# proof that Google exposes them. A model is only reported as *verified* after a
# real API call (text test) and, for vision, after a real page-image test.
RECOMMENDED_GEMINI_MODEL = "gemini-3.6-flash"
SUPPORTED_GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.6-flash",       # default / recommended
    "gemini-3.5-flash-lite",  # lighter / faster alternative
    "gemini-4-hydrogen",      # optional
    "gemini-3.8-flash",       # optional (Gemini 3.8 Flash)
    "gemini-3-flash-preview",  # optional, new 26 Dec (preview at Google)
    "gemini-3.1-flash-lite",  # optional, new 26 Dec
)
# Checked by model_check.py (one request, a picture with a random number).
CANDIDATE_GEMINI_MODELS: tuple[str, ...] = ("gemini-3-flash-preview", "gemini-3.1-flash-lite")


@dataclass
class Settings:
    # Language
    interface_language: str = "en"  # en | hi
    ocr_language: str = "eng+hin"
    narration_language: str = "en"  # en | hi
    # The language the *reader* wants AI answers / narration / translations in.
    # Deliberately separate from the manga's source language.
    response_language: str = "en"  # en | hi

    # Reading
    reading_direction: str = "ltr"  # ltr | rtl
    # The default above was stored for years without being used, so on its own
    # it is not a choice. True once the reader has chosen it in Settings; then
    # it decides for new imports whose pages do not show their direction.
    reading_direction_chosen: bool = False
    reader_mode: str = "single"  # single | double | vertical
    default_zoom: float = 1.2
    fit_to_screen: bool = True
    fullscreen: bool = False
    keyboard_nav: bool = True
    autosave_progress: bool = True

    # OCR
    ocr_confidence_min: float = 0.0  # 0..100
    ocr_reprocess_on_open: bool = False

    # Narration
    narration_rate: float = 1.0
    narration_pitch: float = 1.0  # browser voices only (0.5..2)
    narration_volume: float = 1.0  # 0..1, every engine
    narration_voice_name: str | None = None
    narration_auto_progression: bool = False
    # Drawn sounds ("BOOM") when the page text is read aloud without AI. Off: they are
    # only not spoken; the recognised text stays as it is.
    narrate_sound_effects: bool = True

    # Local neural TTS (Mithi v2 Flash). Deliberately independent of the UI
    # language and of the AI answer language: one voice can speak Hindi and
    # English without being reassigned.
    tts_engine: str = "browser"  # browser | mithi
    mithi_language: str = "hi"  # hi | en
    mithi_voice: str = "charvi"  # one of the 10 Mithi voices
    mithi_gender_filter: str = "all"  # all | male | female (voice list filter)

    # Translation provider
    translation_provider: str = "none"

    # Google Gemini (primary and only active vision provider)
    ai_provider: str = "gemini"
    gemini_provider: str = "gemini"
    gemini_enabled: bool = True
    gemini_model: str = RECOMMENDED_GEMINI_MODEL
    gemini_api_key: str = ""  # in-memory only; persisted via DPAPI
    # Per-model verification, e.g. {"gemini-3.6-flash": {"text_verified": true,
    # "vision_verified": false, "status": "...", "last_tested": "..."}}
    gemini_model_status: dict[str, Any] = field(default_factory=dict)

    # xAI Grok (optional, disabled by default, never auto-fallback)
    grok_provider: str = "grok"
    grok_enabled: bool = False
    grok_model: str = "grok-4.7"
    grok_api_key: str = ""  # in-memory only; persisted via DPAPI

    # External image consent: none | session | persistent
    consent_mode: str = "none"

    # Analysis cache (kept in memory + persisted for reuse)
    analysis_cache: dict[str, Any] = field(default_factory=dict)

    # UI
    theme: str = "dark"
    show_toasts: bool = True

    def to_dict(self) -> dict[str, Any]:
        """Serializable view with secrets removed."""
        data = asdict(self)
        for key in _SECRET_FIELDS:
            data.pop(key, None)
        return data

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Settings":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class SettingsService:
    def __init__(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self._settings: Settings = self._load()
        self._load_secrets()
        # Drop any legacy plaintext key fields and migrate obsolete model ids.
        self._sanitize()

    # -- persistence ---------------------------------------------------------

    def _load(self) -> Settings:
        data = safe_io.read_saved(SETTINGS_PATH, {}, tries=5)
        try:
            return Settings.from_dict(data) if data else Settings()
        except TypeError:
            return Settings()

    _OBSOLETE_GEMINI_MODELS = {
        "gemini-1.5-flash",
        "gemini-1.5-pro",
        "gemini-1.0-pro",
        "gemini-pro",
        "gemini-vision-beta",
        # Never a model that Settings offers: gemini-3.8-flash was listed here
        # too, so every restart silently undid that choice (22 Dec).
    }

    def _sanitize(self) -> None:
        """Remove legacy plaintext secrets and migrate obsolete model ids."""
        changed = False
        if self._settings.gemini_model in self._OBSOLETE_GEMINI_MODELS:
            self._settings.gemini_model = RECOMMENDED_GEMINI_MODEL
            changed = True
        # Ensure settings.json no longer contains secret fields (older builds
        # wrote them). _save() always omits them.
        if changed or self._file_has_secret_fields():
            self._save()

    def _file_has_secret_fields(self) -> bool:
        if not SETTINGS_PATH.is_file():
            return False
        try:
            data = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            return isinstance(data, dict) and any(k in data for k in _SECRET_FIELDS)
        except (OSError, json.JSONDecodeError):
            return False

    def _save(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        # Unique temp file + per-file lock + retry (a fixed ".json.tmp" shared by
        # two saves - e.g. voice and gender filter - failed with WinError 32).
        safe_io.write_json(SETTINGS_PATH, self._settings.to_dict())

    def _load_secrets(self) -> None:
        for key in _SECRET_FIELDS:
            value = secure_store.load_secret(key)
            if value:
                setattr(self._settings, key, value)

    # -- public API ----------------------------------------------------------

    def get(self) -> Settings:
        return self._settings

    def update(self, **fields: Any) -> Settings:
        for k, v in fields.items():
            if not hasattr(self._settings, k):
                continue
            if k in _SECRET_FIELDS:
                self.set_api_key(k, str(v or ""))
                continue
            setattr(self._settings, k, v)
        self._save()
        return self._settings

    def reset(self) -> Settings:
        for key in _SECRET_FIELDS:
            secure_store.delete_secret(key)
        self._settings = Settings()
        self._save()
        return self._settings

    # -- API key helpers -----------------------------------------------------

    def secure_storage_available(self) -> bool:
        return secure_store.available()

    def set_api_key(self, name: str, value: str) -> bool:
        """Persist an API key securely. Empty value clears it."""
        if name not in _SECRET_FIELDS:
            raise ValueError(f"Unknown secret field: {name}")
        value = (value or "").strip()
        if not value:
            return self.clear_api_key(name)
        if not secure_store.save_secret(name, value):
            raise RuntimeError(
                "Secure storage unavailable: neither Windows DPAPI nor an OS keyring "
                "(install the 'keyring' package on macOS/Linux) could be used, so the "
                "key was not saved. Plaintext storage is intentionally refused. "
                "Alternatively set MANGAVERSE_GEMINI_API_KEY in the backend's environment."
            )
        setattr(self._settings, name, value)
        self._save()
        return True

    def clear_api_key(self, name: str) -> bool:
        if name not in _SECRET_FIELDS:
            raise ValueError(f"Unknown secret field: {name}")
        secure_store.delete_secret(name)
        setattr(self._settings, name, "")
        self._save()
        return True

    def has_api_key(self, name: str) -> bool:
        return bool(getattr(self._settings, name, ""))

    def masked_api_key(self, name: str) -> str:
        value = getattr(self._settings, name, "") or ""
        if not value:
            return ""
        if len(value) <= 8:
            return "•" * len(value)
        return f"{value[:4]}…{value[-4:]}"

    def clear_analysis_cache(self) -> None:
        self._settings.analysis_cache = {}
        self._save()

    # -- model verification tracking -----------------------------------------

    def record_model_status(
        self,
        model: str,
        *,
        text_verified: bool | None = None,
        vision_verified: bool | None = None,
        status: str = "",
        error: str = "",
        origin: str = "",
        ms: int | None = None,
    ) -> dict[str, Any]:
        """Persist an honest per-model test result.

        Only a real API response should set ``text_verified`` / ``vision_verified``.
        ``status`` is a short machine label (``connected``, ``model_unavailable``,
        ``quota_or_rate_limit``, ...); ``error`` carries the provider message.
        ``origin`` says where a failure came from (story_service.test_outcome).
        A flag that is not given keeps its value: a busy server or a time limit
        says nothing about whether the model works for this key.
        """
        model = (model or "").strip()
        if not model:
            return {}
        entry: dict[str, Any] = dict(self._settings.gemini_model_status.get(model) or {})
        if text_verified is not None:
            entry["text_verified"] = bool(text_verified)
        if vision_verified is not None:
            entry["vision_verified"] = bool(vision_verified)
        if status:
            entry["status"] = status
        entry["error"] = (error or "")[:400]
        entry["origin"] = origin
        entry["ms"] = ms
        entry["last_tested"] = datetime.now(timezone.utc).isoformat()
        self._settings.gemini_model_status[model] = entry
        self._save()
        return entry

    def model_status(self, model: str | None = None) -> dict[str, Any]:
        """Return the stored verification entry for a model (or all models)."""
        if model is None:
            return dict(self._settings.gemini_model_status)
        return dict(self._settings.gemini_model_status.get(model) or {})

    def supported_gemini_models(self) -> list[str]:
        return list(SUPPORTED_GEMINI_MODELS)

    # -- diagnostics ---------------------------------------------------------

    def storage_info(self) -> dict[str, Any]:
        """Honest local storage information (no external uploads)."""
        from .library import MANGA_DIR, LIBRARY_DIR, INDEX_PATH

        def dir_size(p: Path) -> int:
            if not p.is_dir():
                return 0
            total = 0
            for f in p.rglob("*"):
                if f.is_file():
                    try:
                        total += f.stat().st_size
                    except OSError:
                        pass
            return total

        manga_count = 0
        if INDEX_PATH.is_file():
            try:
                idx = json.loads(INDEX_PATH.read_text(encoding="utf-8"))
                manga_count = len(idx) if isinstance(idx, dict) else 0
            except (OSError, json.JSONDecodeError):
                manga_count = 0
        return {
            "local_only": True,
            "manga_count": manga_count,
            "library_bytes": dir_size(LIBRARY_DIR),
            "manga_bytes": dir_size(MANGA_DIR),
            "uploads_dir": str(UPLOAD_DIR),
            "data_dir": str(DATA_DIR),
            "external_uploads": False,
        }


# Singleton
settings_service = SettingsService()
