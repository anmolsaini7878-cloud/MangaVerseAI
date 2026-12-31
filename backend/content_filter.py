"""Non-story text detection for narration ("content cleaning").

Manga/novel files often carry text that is not part of the story: download-site
URLs, scanlation credits, watermarks, "join our Discord", repeated page headers
and footers, bare page numbers, duplicated OCR lines and symbol noise. Reading
that aloud breaks immersion, so the storyteller narrates a *cleaned view*.

Design rules (honesty + safety):
- The original OCR / corrected text is NEVER modified. Cleaning is a view.
- Every exclusion carries a machine reason and a confidence (0..1) so the UI
  can show exactly what was hidden and why.
- Filtering is deliberately conservative. A URL, a heading or a short line can
  be part of the story (a sign, a letter, a phone screen). A line is excluded
  only when strong evidence agrees; weak evidence just flags it ``uncertain``.
- Users can force-keep or force-drop any line per page; overrides persist in
  ``data/manga/<id>/content_overrides.json`` and can be reset.
"""
from __future__ import annotations

import json
import os
import re
import threading
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

from . import safe_io

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

_URL_RE = re.compile(
    r"(https?://\S+|www\.\S+|\b[a-z0-9][a-z0-9-]{1,40}\.(?:com|net|org|io|co|me|xyz|to|cc|info|"
    r"club|site|online|top|gg|tv|ru|fun|link|app|in|us|ink|live|cloud|lol|moe)\b(?:/\S*)?)",
    re.IGNORECASE,
)

# Strong signals: essentially never story dialogue in a translated release.
_STRONG_PROMO = re.compile(
    r"(scanlat\w*|scans?\s+group|translated\s+by|translation\s*:|translator\s*:|"
    r"proof\s*read\w*|type\s*set\w*|typesetter|cleaner\s*:|redraw\w*\s*:|raw\s+provider|"
    r"quality\s+check\w*|qc\s*:|discord\.gg|patreon|ko-?fi|buymeacoffee|"
    r"do\s+not\s+(?:re)?(?:post|upload|distribute)|read\s+(?:it\s+)?(?:online|for\s+free|first|"
    r"the\s+latest)\s+(?:at|on)|only\s+(?:available\s+)?(?:at|on)\s+\S+\.\w+|"
    r"join\s+(?:our|us\s+on)\s+discord|support\s+(?:us|the\s+(?:team|group))\s+(?:on|at)|"
    r"mangadex|manganato|mangakakalot|webtoons?\.com|tapas\.io)",
    re.IGNORECASE,
)

# Weak signals: only count together with a URL/site name.
_WEAK_PROMO = re.compile(
    r"\b(visit|follow\s+us|subscribe|download|free\s+(?:manga|comics?|novels?)|latest\s+chapters?|"
    r"more\s+chapters?|read\s+(?:more|now|it|online|free)|updates?|website|official\s+site|credits?|"
    r"available\s+(?:at|on)|find\s+us|support\s+us)\b",
    re.IGNORECASE,
)

_PAGE_NUMBER_RE = re.compile(
    r"^\s*(?:[-–—~(\[]\s*)?(?:p(?:age|g)?\.?\s*)?\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?(?:\s*[-–—~)\]])?\s*$",
    re.IGNORECASE,
)

# Website / reading-app interface captured in a page image (20 Dec: real Naver
# Webtoon captures, in Korean and in the browser's English translation). Only
# whole lines that are unambiguous on their own; single common words that can
# be dialogue ("Next!", "Help", "Close") are never matched here.
_WEB_UI = re.compile(
    r"^(?:"
    r"(?:previous|next|prev)\s+(?:episode|chapter)|episode\s+list|chapter\s+list|all\s+(?:episodes|chapters)|"
    r"see\s+more\s+related\s+works|other\s+works\s+by\s+the\s+(?:author|artist)|related\s+(?:products|works|series)|"
    r"latest\s+updated\s+webtoons?|best\s+challenge|fan\s*cafe|"
    r"webtoons?\s+that\s+readers\s+of\s+this\s+work\s+have\s+viewed\s+a\s+lot|people\s+who\s+read\s+this\s+also\s+(?:like|read)|"
    r"(?:episode|ep\.?|chapter|vol(?:ume)?\.?)\s*\d+\s+free|first\s+(?:volume|episode|chapter)\s+free|"
    r"[\d.,]+\s*[kmb]?\+?\s*(?:views?|likes?|reactions?|comments?|subscribers?)|(?:dog\s+)?reactions?|"
    r"\d{1,4}\.\s*(?:ep\.?\s*\d+|prologue|epilogue)\b.*|"
    r"#\S+(?:\s+#\S+)*|"
    r"이전화|다음화|이전\s*화|다음\s*화|목록|관심웹툰|베스트도전|도전만화|팬카페|관련\s*상품|작가의\s*다른\s*작품|"
    r"최신\s*업데이트\s*웹툰|첫화\s*보기|[\d,]+\s*개\s*반응|개\s*반응|"
    r"前の話|次の話|前話|次話|話一覧|作品一覧|関連作品|"
    r"上一[章话話页頁]|下一[章话話页頁]|目录|目錄|章节列表|章節列表|加入书架|加入書架|猜你喜[欢歡]"
    r")$",
    re.IGNORECASE,
)

# Punctuation-only lines that ARE meaningful in manga ("...", "?!", "!!").
_MEANINGFUL_PUNCT = re.compile(r"^[\s.…!?！？・‥]+$")


def normalize_line(text: str) -> str:
    """Comparison key: NFKC, lowercase, collapsed whitespace, trimmed."""
    t = unicodedata.normalize("NFKC", text or "").lower()
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _alnum_ratio(text: str) -> float:
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return 0.0
    return sum(1 for c in chars if c.isalnum()) / len(chars)


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class CleanLine:
    text: str
    kept: bool
    reason: str | None = None  # url_promo | scanlation_credit | page_number | repeated_boilerplate | duplicate | ocr_noise | user_drop
    confidence: float = 0.0  # confidence that the line is NOT story text
    uncertain: bool = False  # kept, but weak evidence it may be non-story
    overridden: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CleanResult:
    page_number: int | None
    lines: list[CleanLine] = field(default_factory=list)

    @property
    def clean_text(self) -> str:
        return "\n".join(line.text for line in self.lines if line.kept).strip()

    @property
    def removed(self) -> list[CleanLine]:
        return [line for line in self.lines if not line.kept]

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_number": self.page_number,
            "clean_text": self.clean_text,
            "lines": [line.to_dict() for line in self.lines],
            "removed_count": len(self.removed),
            "uncertain_count": sum(1 for line in self.lines if line.uncertain),
            "note": (
                "Cleaning is a narration view only; the original OCR text is unchanged "
                "and every hidden line can be restored."
            ),
        }


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------


def classify_line(line: str) -> tuple[str | None, float, bool]:
    """Return ``(reason, confidence, uncertain)`` for one line in isolation.

    ``reason`` is None when the line looks like story text.
    """
    stripped = line.strip()
    if not stripped:
        return ("empty", 1.0, False)

    if _MEANINGFUL_PUNCT.match(stripped):
        return (None, 0.0, False)  # "..." / "?!" carry meaning in manga

    if _PAGE_NUMBER_RE.match(stripped):
        return ("page_number", 0.9, False)

    if _STRONG_PROMO.search(stripped):
        return ("scanlation_credit", 0.95, False)

    if _WEB_UI.match(stripped.rstrip(" :›»>")):
        return ("website_ui", 0.85, False)

    url_match = _URL_RE.search(stripped)
    if url_match:
        url_share = len(url_match.group(0)) / max(1, len(stripped))
        if url_share >= 0.6:
            # The line is essentially just a web address (watermark style).
            return ("url_promo", 0.85, False)
        if _WEAK_PROMO.search(stripped):
            return ("url_promo", 0.8, False)
        # A URL inside a sentence may be story content (a character's screen,
        # an email) — keep it but flag it so the user can decide.
        return (None, 0.4, True)

    letters = sum(1 for c in stripped if c.isalpha())
    if letters == 0 and len(stripped) >= 2:
        return ("ocr_noise", 0.75, False)
    if len(stripped) >= 4 and _alnum_ratio(stripped) < 0.45:
        return (None, 0.5, True)  # probably noisy OCR; keep but flag
    return (None, 0.0, False)


def repeated_lines(pages: dict[int, str], min_pages: int = 3, min_share: float = 0.4) -> set[str]:
    """Normalized lines that repeat across many pages (headers, footers, marks).

    A line must appear on at least ``min_pages`` pages AND on ``min_share`` of
    the pages that have text. Single-page inputs never produce repeats.
    """
    pages_with_text = [t for t in pages.values() if (t or "").strip()]
    if len(pages_with_text) < min_pages:
        return set()
    counts: dict[str, int] = {}
    for text in pages_with_text:
        seen: set[str] = set()
        for raw in (text or "").splitlines():
            key = normalize_line(raw)
            # Short exclamations ("huh?", "...") legitimately repeat in stories.
            if len(key) < 6 or key in seen:
                continue
            seen.add(key)
            counts[key] = counts.get(key, 0) + 1
    threshold = max(min_pages, int(len(pages_with_text) * min_share + 0.999))
    return {k for k, n in counts.items() if n >= threshold}


def clean_text(
    text: str,
    page_number: int | None = None,
    repeated: Iterable[str] = (),
    force_keep: Iterable[str] = (),
    force_drop: Iterable[str] = (),
) -> CleanResult:
    """Classify each line of ``text``. Never mutates or rewrites the text."""
    repeated_set = set(repeated)
    keep_set = {normalize_line(x) for x in force_keep}
    drop_set = {normalize_line(x) for x in force_drop}
    result = CleanResult(page_number=page_number)
    seen: set[str] = set()

    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        key = normalize_line(line)

        if key in keep_set:
            result.lines.append(CleanLine(text=line, kept=True, overridden=True))
            seen.add(key)
            continue
        if key in drop_set:
            result.lines.append(
                CleanLine(text=line, kept=False, reason="user_drop", confidence=1.0, overridden=True)
            )
            continue

        if key in seen and len(key) >= 6:
            result.lines.append(CleanLine(text=line, kept=False, reason="duplicate", confidence=0.7))
            continue

        reason, confidence, uncertain = classify_line(line)
        if reason is None and key in repeated_set:
            reason, confidence = "repeated_boilerplate", 0.8
        if reason:
            result.lines.append(CleanLine(text=line, kept=False, reason=reason, confidence=confidence))
        else:
            result.lines.append(
                CleanLine(text=line, kept=True, confidence=confidence, uncertain=uncertain)
            )
            seen.add(key)
    return result


# ---------------------------------------------------------------------------
# Per-manga overrides (persisted next to the manga's pages)
# ---------------------------------------------------------------------------


_OVERRIDES_LOCK = threading.Lock()  # read, changed and saved as one step


def _overrides_path(manga_dir: Path) -> Path:
    return manga_dir / "content_overrides.json"


def load_overrides(manga_dir: Path) -> dict[str, dict[str, list[str]]]:
    return safe_io.read_saved(_overrides_path(manga_dir), {})


def save_override(manga_dir: Path, page_number: int, line: str, action: str) -> dict[str, list[str]]:
    """``action``: keep | drop | reset. Returns the page's override lists."""
    if action not in ("keep", "drop", "reset"):
        raise ValueError("action must be keep, drop or reset")
    key = normalize_line(line)
    if not key:
        raise ValueError("line is empty")
    with _OVERRIDES_LOCK:
        data = load_overrides(manga_dir)
        page = data.get(str(page_number)) or {"force_keep": [], "force_drop": []}
        page["force_keep"] = [x for x in page.get("force_keep", []) if x != key]
        page["force_drop"] = [x for x in page.get("force_drop", []) if x != key]
        if action == "keep":
            page["force_keep"].append(key)
        elif action == "drop":
            page["force_drop"].append(key)
        if page["force_keep"] or page["force_drop"]:
            data[str(page_number)] = page
        else:
            data.pop(str(page_number), None)
        safe_io.write_json(_overrides_path(manga_dir), data)
    return page


def reset_overrides(manga_dir: Path, page_number: int | None = None) -> None:
    p = _overrides_path(manga_dir)
    with _OVERRIDES_LOCK:
        if page_number is None:
            p.unlink(missing_ok=True)
            return
        data = load_overrides(manga_dir)
        if data.pop(str(page_number), None) is not None:
            safe_io.write_json(p, data)


# ---------------------------------------------------------------------------
# Convenience for a whole manga (uses the OCR cache)
# ---------------------------------------------------------------------------


def _read_manga_page_texts(manga_id: str, total_pages: int) -> dict[int, str]:
    from .ocr_service import ocr_service

    out: dict[int, str] = {}
    for n in range(1, max(0, total_pages) + 1):
        cached = ocr_service._load_cache(manga_id, n)  # noqa: SLF001 - established accessor
        if cached is not None and (cached.text or "").strip():
            out[n] = cached.text
    return out


# Page texts + repeated lines per manga, reused while the book's saved OCR is
# unchanged. Every AI page request used to re-read EVERY page's OCR file (60
# reads per page on a 60-page book: ~half of the page's preparation time,
# measured 13 Dec 2026). The key is one listing of the book's ocr/ folder
# (name, modified time, size of each file): an OCR run, a correction or a
# deleted page changes it, so stale text is never used. Text only; 4 books max.
_TEXTS_CACHE: dict[str, tuple[Any, dict[int, str], set[str]]] = {}
_TEXTS_CACHE_MAX = 4
_TEXTS_LOCK = threading.Lock()


def _ocr_signature(manga_id: str, total_pages: int) -> Any:
    from .library import _manga_dir

    try:
        d = _manga_dir(manga_id) / "ocr"
        with os.scandir(d) as it:
            files = sorted((e.name, e.stat().st_mtime_ns, e.stat().st_size) for e in it
                           if e.name.endswith(".json") and e.is_file())
    except (OSError, ValueError, Exception):  # noqa: BLE001 - no cache, never an error
        return None
    return (int(total_pages), tuple(files))


def _texts_and_repeats(manga_id: str, total_pages: int) -> tuple[dict[int, str], set[str]]:
    sig = _ocr_signature(manga_id, total_pages)
    if sig is not None:
        with _TEXTS_LOCK:
            hit = _TEXTS_CACHE.get(manga_id)
            if hit is not None and hit[0] == sig:
                return dict(hit[1]), set(hit[2])
    texts = _read_manga_page_texts(manga_id, total_pages)
    reps = repeated_lines(texts)
    if sig is not None and sig == _ocr_signature(manga_id, total_pages):  # unchanged while reading
        with _TEXTS_LOCK:
            _TEXTS_CACHE.pop(manga_id, None)
            _TEXTS_CACHE[manga_id] = (sig, dict(texts), set(reps))
            while len(_TEXTS_CACHE) > _TEXTS_CACHE_MAX:
                _TEXTS_CACHE.pop(next(iter(_TEXTS_CACHE)))
    return texts, reps


def manga_page_texts(manga_id: str, total_pages: int) -> dict[int, str]:
    """Cached OCR (or user-corrected) text for each page that has any."""
    return _texts_and_repeats(manga_id, total_pages)[0]


def clean_manga_page(manga_id: str, page_number: int, total_pages: int) -> CleanResult:
    texts, reps = _texts_and_repeats(manga_id, total_pages)
    ov = _safe_overrides(manga_id).get(str(page_number), {})
    return clean_text(
        texts.get(page_number, ""),
        page_number=page_number,
        repeated=reps,
        force_keep=ov.get("force_keep", []),
        force_drop=ov.get("force_drop", []),
    )


def _safe_overrides(manga_id: str) -> dict[str, dict[str, list[str]]]:
    """Overrides for a manga; cleaning must never break narration, so any
    problem reading them degrades to "no overrides"."""
    from .library import _manga_dir

    try:
        return load_overrides(_manga_dir(manga_id))
    except Exception:  # noqa: BLE001
        return {}


def clean_manga_pages(manga_id: str, total_pages: int, pages: Iterable[int] | None = None) -> dict[int, CleanResult]:
    texts, reps = _texts_and_repeats(manga_id, total_pages)
    overrides = _safe_overrides(manga_id)
    wanted = list(pages) if pages is not None else sorted(texts)
    out: dict[int, CleanResult] = {}
    for n in wanted:
        ov = overrides.get(str(n), {})
        out[n] = clean_text(
            texts.get(n, ""), page_number=n, repeated=reps,
            force_keep=ov.get("force_keep", []), force_drop=ov.get("force_drop", []),
        )
    return out
