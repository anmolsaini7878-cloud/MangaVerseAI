"""The source language of one book: what language its pages are written in.

Why: the app had one global OCR language for every book, so a Japanese book
and a Korean book in the same library were read the same way, and "Auto"
relied on Tesseract's script check alone, which never reported Chinese or
Korean on 16 real sample pages (docs/TRADITIONAL_CHINESE_OCR_INVESTIGATION_
2026-12-14.md).

Evidence, strongest first:
1. the owner's own choice for this book (saved with the book's personal data,
   ``data/userdata/<id>.json``, key ``source_language``; written only when
   the owner sets it);
2. the book's own language from import (language tag or real digital text,
   ``classification.language``), used only for writing systems that name one
   language family unambiguously here: Japanese, Korean, Chinese. Latin text
   is NOT taken as English and Devanagari already reads as the default.

No evidence -> None, and callers keep their existing behaviour.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import user_data

# code -> (label, Tesseract language)
LANGS: dict[str, tuple[str, str]] = {
    "ja": ("Japanese", "jpn"),
    "zh-Hans": ("Simplified Chinese", "chi_sim"),
    "zh-Hant": ("Traditional Chinese", "chi_tra"),
    "ko": ("Korean", "kor"),
    "en": ("English", "eng"),
    "es": ("Spanish", "spa"),
    "hi": ("Hindi", "eng+hin"),
}
KEY = "source_language"


def options() -> list[dict[str, str]]:
    return [{"code": c, "label": lab, "ocr_lang": ocr} for c, (lab, ocr) in LANGS.items()]


def get_choice(manga_id: str) -> str | None:
    v = user_data.get_book(manga_id).get(KEY)
    return v if v in LANGS else None


def set_choice(manga_id: str, code: str | None) -> str | None:
    """Save (or clear, with None/"") the owner's choice for this book."""
    code = (code or "").strip() or None
    if code is not None and code not in LANGS:
        raise user_data.UserDataError(f"Unknown book language {code!r}; choose one of {', '.join(LANGS)}")

    def fn(doc: dict[str, Any]) -> str | None:
        if code is None:
            doc.pop(KEY, None)
        else:
            doc[KEY] = code
        return code
    return user_data._mutate_book(manga_id, fn)  # noqa: SLF001 - same locked, atomic store


# Chinese whose script is not known: both models read together. Neither script is
# assumed (25 Dec; before, Simplified was).
UNKNOWN_CHINESE_OCR = "chi_sim+chi_tra"


def facts(meta: dict[str, Any] | None) -> dict[str, Any]:
    """What a library book shows about its language: its own tag or text from
    import, and for a book of pictures the language and Chinese script read
    from its pages by the direction check (saved with the book; 25 Dec: the
    reader did not use them)."""
    m = meta or {}
    c = dict(m.get("classification") or {})
    seen = m.get("direction_detection") or {}
    if not c.get("language") and seen.get("source_language"):
        c.update(language=seen["source_language"], from_pictures=True)
    if str(c.get("language") or "").lower().startswith("zh") and not (c.get("chinese_script") or {}).get("variant"):
        c["chinese_script"] = seen.get("chinese_script") if (seen.get("chinese_script") or {}).get("variant") else None
    return c


def _from_classification(classification: dict[str, Any] | None) -> str | None:
    c = classification or {}
    lang = str(c.get("language") or "").lower()
    if lang in ("ja", "ko"):
        return lang
    if lang == "zh":
        variant = (c.get("chinese_script") or {}).get("variant")
        return "zh-Hant" if variant == "traditional" else "zh-Hans" if variant == "simplified" else "zh"
    if lang == "es" and c.get("from_pictures"):
        return "es"  # read from the pages' own words, never from Latin letters alone
    return None


def _import_words(c: dict[str, Any] | None) -> str:
    c = c or {}
    return "the lettering in the book's pictures" if c.get("from_pictures") else "the book's own language tag or text"


def resolve(manga_id: str, classification: dict[str, Any] | None = None,
            page_number: int | None = None) -> dict[str, Any] | None:
    """{code, label, ocr_lang, source, exact, note} or None when there is no
    book-level evidence. ``exact``: the owner chose it, so nothing may swap it.
    With ``page_number``, the owner's choice for that page comes first."""
    page = get_page_choice(manga_id, page_number)
    if page:
        label, ocr = LANGS[page]
        return {"code": page, "label": label, "ocr_lang": ocr, "source": "you", "exact": True,
                "note": f"Page language: {label} (set by you for page {page_number}); read as {ocr}."}
    choice = get_choice(manga_id)
    if choice:
        label, ocr = LANGS[choice]
        return {"code": choice, "label": label, "ocr_lang": ocr, "source": "you", "exact": True,
                "note": f"Book language: {label} (set by you for this book); read as {ocr}."}
    code = _from_classification(classification)
    if code == "zh":
        return {"code": "zh", "label": "Chinese", "ocr_lang": UNKNOWN_CHINESE_OCR, "source": "book", "exact": False,
                "note": f"Book language: Chinese (from {_import_words(classification)}; Simplified or "
                        "Traditional not confirmed); read with both Chinese models together."}
    if code:
        label, ocr = LANGS[code]
        return {"code": code, "label": label, "ocr_lang": ocr, "source": "book", "exact": False,
                "note": f"Book language: {label} (from {_import_words(classification)}); read as {ocr}."}
    return None


# ---------------------------------------------------------------------------
# One source-language resolver (Stage 1, 15 Dec 2026)
#
# Contract at the narration boundary:
#   source_language    -> one of CANONICAL, or None (unknown)
#   narration_language -> the existing ``lang`` values (never derived from here)
#
# Precedence (strongest first; the first level that answers wins):
#   1. the owner's choice for this page (``page_source_language`` in the book's
#      personal data; nothing writes it yet: the page selector is a later stage);
#   2. the owner's choice for this book (``source_language``);
#   3. the language found in this page's own lettering (27 Dec: page_language),
#      so one English page in a Japanese book is an English page;
#   4. reliable import metadata (language tag or real digital text);
#   5. page / book evidence: the OCR language a page was read with, and the
#      writing system of the page text the saved narration transcribed;
#   6. None.
# The import FORMAT (manga / manhwa / manhua / webtoon) is never evidence of
# language: a Korean book imported as "manga" is not Japanese.
#
# Chinese script is only ever taken from the owner, a language tag, real digital
# text or the shapes drawn in the pictures (chinese_script; Tesseract's chi_sim / chi_tra output cannot tell
# the scripts apart). Evidence that only shows "Chinese" gives family "zh" with
# source_language None, so nothing downstream is told a script it was not shown.
# ---------------------------------------------------------------------------
CANONICAL: tuple[str, ...] = ("ja", "ko", "zh-Hans", "zh-Hant", "en", "hi", "es")
PAGE_KEY = "page_source_language"

_KANA = re.compile(r"[぀-ヿ]")
_HANGUL = re.compile(r"[가-힯]")
_HAN = re.compile(r"[一-鿿]")
_LATIN = re.compile(r"[A-Za-z]")


def family(code: str | None) -> str | None:
    """'zh-Hant' -> 'zh'; 'ja' -> 'ja'; None -> None."""
    if not code:
        return None
    return "zh" if code.startswith("zh") else code


def canonical(tag: str | None, chinese_variant: str | None = None) -> str | None:
    """A language tag or code (ja, ja-JP, jpn, ko-KR, zh-TW, zh-Hans, chi_tra,
    en-US, hi, …) -> a canonical source_language, or None.

    Plain Chinese ("zh", "zh-cmn", "chi") is canonical only with script
    evidence (``chinese_variant`` = "simplified" | "traditional")."""
    t = (tag or "").strip()
    if not t:
        return None
    if t in CANONICAL:
        return t
    low = t.lower().replace("_", "-")
    if low in ("chi-tra",):
        return "zh-Hant"
    if low in ("chi-sim",):
        return "zh-Hans"
    head = re.split(r"[-+]", low)[0]
    if head in ("ja", "jpn", "jp"):
        return "ja"
    if head in ("ko", "kor"):
        return "ko"
    if head in ("en", "eng"):
        return "en"
    if head in ("es", "spa"):
        return "es"
    if head in ("hi", "hin"):
        return "hi"
    if head in ("zh", "chi", "cmn", "yue"):
        from . import zh_variant

        v = zh_variant.from_tag(t) or chinese_variant
        return "zh-Hant" if v == "traditional" else "zh-Hans" if v == "simplified" else None
    return None


def set_page_choice(manga_id: str, page_number: int, code: str | None) -> str | None:
    """Save (or clear, with None/"") the owner's language for one page, for
    books that mix languages. The book's own choice is unchanged."""
    code = (code or "").strip() or None
    if code is not None and code not in LANGS:
        raise user_data.UserDataError(f"Unknown page language {code!r}; choose one of {', '.join(LANGS)}")
    if not isinstance(page_number, int) or page_number < 1 or page_number > 100000:
        raise user_data.UserDataError("Invalid page number")

    def fn(doc: dict[str, Any]) -> str | None:
        pages = doc.get(PAGE_KEY) if isinstance(doc.get(PAGE_KEY), dict) else {}
        pages = dict(pages)
        if code is None:
            pages.pop(str(page_number), None)
        else:
            pages[str(page_number)] = code
        if pages:
            doc[PAGE_KEY] = pages
        else:
            doc.pop(PAGE_KEY, None)
        return code
    return user_data._mutate_book(manga_id, fn)  # noqa: SLF001 - same locked, atomic store


def page_choices(manga_id: str) -> dict[str, str]:
    pages = user_data.get_book(manga_id).get(PAGE_KEY)
    return {k: v for k, v in pages.items() if v in LANGS} if isinstance(pages, dict) else {}


def get_page_choice(manga_id: str, page_number: int | None) -> str | None:
    if page_number is None:
        return None
    pages = user_data.get_book(manga_id).get(PAGE_KEY)
    v = pages.get(str(page_number)) if isinstance(pages, dict) else None
    return v if v in LANGS else None


def _ocr_family(lang: str) -> str | None:
    if "jpn" in lang:
        return "ja"
    if "kor" in lang:
        return "ko"
    if "chi" in lang:
        return "zh"
    return None  # eng / hin are the app's defaults, not evidence of the page's language


def _text_family(text: str) -> str | None:
    if _KANA.search(text):
        return "ja"
    if _HANGUL.search(text):
        return "ko"
    if _HAN.search(text):
        return "zh"
    return None


def _ocr_lang_of(path: Path) -> str:
    try:
        return str(json.loads(path.read_text(encoding="utf-8")).get("lang") or "")
    except (OSError, ValueError):
        return ""


def _evidence(manga_id: str, page_number: int | None, data_dir: Path) -> tuple[str | None, str]:
    """(family, why) from local evidence only, page first, then the book."""
    ocr_dir = data_dir / "manga" / manga_id / "ocr"
    if page_number is not None:
        fam = _ocr_family(_ocr_lang_of(ocr_dir / f"page-{int(page_number):04d}.json"))
        if fam:
            return fam, "this page's OCR language"
    if ocr_dir.is_dir():
        for p in sorted(ocr_dir.glob("page-*.json"))[:40]:
            fam = _ocr_family(_ocr_lang_of(p))
            if fam:
                return fam, "the book's OCR language"
    counts = {"ja": 0, "ko": 0, "zh": 0}
    pages = {"own": 0, "latin": 0}
    story = data_dir / "story" / manga_id
    if story.is_dir():
        for f in sorted(story.glob("ai_narration_*.json")):
            try:
                items = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            for it in items if isinstance(items, list) else []:
                t = it.get("dialogue") if isinstance(it, dict) and isinstance(it.get("dialogue"), str) else ""
                asian = len(_KANA.findall(t)) + len(_HANGUL.findall(t)) + len(_HAN.findall(t))
                if asian or len(_LATIN.findall(t)) >= 20:
                    pages["own" if asian * 3 >= len(_LATIN.findall(t)) else "latin"] += 1
                counts["ja"] += len(_KANA.findall(t))
                counts["ko"] += len(_HANGUL.findall(t))
                counts["zh"] += len(_HAN.findall(t))
    if pages["latin"] > pages["own"]:
        return None, ""  # one odd page does not make an English book a Japanese one (26 Dec)
    if counts["ja"]:
        return "ja", "kana in the page text of saved narration"
    if counts["ko"]:
        return "ko", "Hangul in the page text of saved narration"
    if counts["zh"]:
        return "zh", "Chinese characters in the page text of saved narration"
    return None, ""


def page_detected(manga_id: str, page_number: int | None, data_dir: Path | None = None) -> str | None:
    """The main language found in one page's own lettering when it was read
    (page_language), only when that was certain. Other pages: None."""
    if page_number is None:
        return None
    if data_dir is None:
        from .config import DATA_DIR as data_dir  # noqa: N811
    try:
        d = json.loads((data_dir / "manga" / manga_id / "ocr" / f"page-{int(page_number):04d}.json").read_text(encoding="utf-8"))
        found = d.get("language") or {}
        langs = found.get("languages") or []
    except (OSError, ValueError, AttributeError):
        return None
    return langs[0] if found.get("confidence") == "high" and langs and langs[0] in LANGS else None


def resolve_source(manga_id: str, page_number: int | None = None,
                   classification: dict[str, Any] | None = None, *,
                   data_dir: Path | None = None) -> dict[str, Any]:
    """The source language of a book page, by the precedence above.

    Returns ``{"source_language", "family", "level", "evidence"}``:
    ``source_language`` is canonical or None; ``family`` is ja/ko/zh/en/hi or
    None (Chinese without a known script has family "zh" and source_language
    None); ``level`` names the precedence level that answered."""
    def out(code: str | None, fam: str | None, level: str | None, why: str) -> dict[str, Any]:
        return {"source_language": code, "family": fam, "level": level, "evidence": why}

    code = get_page_choice(manga_id, page_number)
    if code:
        return out(code, family(code), "page_choice", f"set by you for page {page_number}")
    code = get_choice(manga_id)
    if code:
        return out(code, family(code), "book_choice", "set by you for this book")
    code = page_detected(manga_id, page_number, data_dir)
    if code:
        return out(code, family(code), "page", "the lettering on this page")
    if classification is None:
        try:
            from .library import library_service

            entry = library_service.get(manga_id)
            classification = facts(entry.meta if entry else None)
        except Exception:  # noqa: BLE001 - no library entry means no import metadata
            classification = {}
    imported = _from_classification(classification)
    if imported in LANGS:
        return out(imported, family(imported), "import", _import_words(classification))
    if imported == "zh":
        return out(None, "zh", "import", f"{_import_words(classification)} (Chinese; script not confirmed)")
    if data_dir is None:
        from .config import DATA_DIR

        data_dir = DATA_DIR
    fam, why = _evidence(manga_id, page_number, data_dir)
    if fam:
        return out(fam if fam in LANGS else None, fam, "evidence", why)
    return out(None, None, None, "no evidence")
