"""Tesseract OCR wrapper (pytesseract + local Tesseract 5.x binary).

- No cloud OCR, no API keys. Tesseract runs locally.
- Language data must be installed in the tessdata directory. We only advertise
  languages Tesseract actually reports via `--list-langs`; we never claim
  Hindi OCR works unless `hin` data is present AND a test succeeds.
- The `lang` argument is strictly sanitized before being passed to Tesseract.
"""
from __future__ import annotations

import io
import logging
import re
import subprocess
import time
from functools import lru_cache
from pathlib import Path

import pytesseract
from PIL import Image

import os

from . import quick_models
from .config import DEFAULT_OCR_LANG, LOCAL_TESSDATA_DIR, SUPPORTED_OCR_LANGS, find_tesseract, tessdata_dir

# Tesseract language codes: 'eng', 'hin', 'osd', and script variants such as
# 'jpn_vert', 'chi_sim'. Anything else is never passed to Tesseract.
_LANG_TOKEN = re.compile(r"^[a-zA-Z]{3,}(?:_[a-zA-Z]+){0,2}$")  # eng, jpn_vert, chi_sim_vert


def _use_local_tessdata() -> str | None:
    """Point this process's Tesseract at the project-local tessdata folder, if
    it is usable. A TESSDATA_PREFIX of the computer (some installers set one) is
    respected when that folder has every language this one has; otherwise languages
    that are installed here would be missing. Changed for this process only."""
    try:
        if (LOCAL_TESSDATA_DIR / "eng.traineddata").is_file():
            theirs = os.environ.get("TESSDATA_PREFIX")
            if theirs and Path(theirs) != LOCAL_TESSDATA_DIR and all(
                    (Path(theirs) / p.name).is_file() for p in LOCAL_TESSDATA_DIR.glob("*.traineddata")):
                return None
            os.environ["TESSDATA_PREFIX"] = str(LOCAL_TESSDATA_DIR)
            return str(LOCAL_TESSDATA_DIR)
    except OSError:
        return None
    return None


LOCAL_TESSDATA_IN_USE = _use_local_tessdata()
# Models with a quick copy (quick_models): used to READ pages. Which language a
# page is in is still told by the original models (measured 28 Dec: reading is as
# accurate with the copies (except Chinese, see quick_run), but 3 of 112 pages were told less well).
QUICK_MODELS = quick_models.converted(LOCAL_TESSDATA_DIR) if LOCAL_TESSDATA_IN_USE else frozenset()


def use_new_data() -> None:
    """Language data was added while the app runs (parts.py): use it from now on."""
    global LOCAL_TESSDATA_IN_USE, QUICK_MODELS
    LOCAL_TESSDATA_IN_USE = _use_local_tessdata()
    QUICK_MODELS = quick_models.converted(LOCAL_TESSDATA_DIR) if LOCAL_TESSDATA_IN_USE else frozenset()
    clear_language_cache()


def quick_run(lang: str, config: str = "") -> tuple[str, str]:
    """(lang, config) of the same run with the quick copies, seen from the tessdata folder."""
    toks = lang.split("+")
    # Not for Chinese: read slightly less well with the copies (28 Dec: 86.9 and
    # 87.8 % of the letters, one test page lost a character).
    if not QUICK_MODELS.intersection(toks) or any(t.startswith("chi_") for t in toks):
        return lang, config
    name = quick_models.folder(LOCAL_TESSDATA_DIR).name
    # (jpn, chi_* call their vertical model themselves: the original one, a second time.)
    return ("+".join(f"../{name}/{t}" if t in QUICK_MODELS else t for t in toks),
            f"{config} -c tessedit_load_sublangs=".strip() if any(f"{t}_vert" in toks for t in toks) else config)
_ALIASES = {
    "en": "eng", "eng": "eng", "hi": "hin", "hin": "hin",
    "ja": "jpn", "jpn": "jpn", "zh": "chi_sim", "zh-cn": "chi_sim", "zh-tw": "chi_tra",
    "zh-hans": "chi_sim", "zh-sg": "chi_sim", "zh-hant": "chi_tra", "zh-hk": "chi_tra", "zh-mo": "chi_tra",
    "chi_sim": "chi_sim", "chi_tra": "chi_tra",
    "es": "spa", "spa": "spa", "ko": "kor", "kor": "kor",
}


logger = logging.getLogger("mangaverse.ocr")

# Time limits for one Tesseract run (measured 2026-12-14 on this app's own
# test pictures, 12-CPU PC: a full page pass took at most 2.6 s, rotation
# detection 1.0 s, one speech-bubble crop 0.4 s). The limits leave a wide
# margin for slow PCs, busy CPUs and hard pages; they exist only so that a
# Tesseract run can never wait for ever. pytesseract's own ``timeout`` stops
# the process (TerminateProcess on Windows; tesseract.exe has no child
# processes) and removes its temporary files.
#   MV_OCR_TIMEOUT_S         page passes (text, word boxes, rotation), default 60 s
#   MV_OCR_BUBBLE_TIMEOUT_S  one speech-bubble crop, default 20 s
OCR_TIMEOUT_ENV = "MV_OCR_TIMEOUT_S"
DEFAULT_OCR_TIMEOUT_S = 60.0
MIN_OCR_TIMEOUT_S, MAX_OCR_TIMEOUT_S = 5.0, 900.0
OCR_BUBBLE_TIMEOUT_ENV = "MV_OCR_BUBBLE_TIMEOUT_S"
DEFAULT_OCR_BUBBLE_TIMEOUT_S = 20.0
MIN_OCR_BUBBLE_TIMEOUT_S, MAX_OCR_BUBBLE_TIMEOUT_S = 1.0, 300.0
_PYTESSERACT_TIMEOUT = "Tesseract process timeout"  # pytesseract's RuntimeError text
_bad_settings_logged: set[tuple[str, str]] = set()


class OcrError(Exception):
    """Raised when OCR cannot run honestly."""


DAMAGED_PICTURE = ("The picture is cut off or damaged in its file, so its text cannot be read. "
                   "Import a complete copy of it.")


class OcrTimeout(OcrError):
    """Tesseract did not finish within its limit and was stopped. Never a
    result, not even an empty one: callers must not save anything for it."""


def _env_seconds(name: str, default: float, lo: float, hi: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        value = float("nan")
    if value != value or not (lo <= value <= hi):
        if (name, raw) not in _bad_settings_logged:
            _bad_settings_logged.add((name, raw))
            logger.warning("%s=%r is not a number of seconds between %g and %g; using %g.", name, raw[:40], lo, hi, default)
        return default
    return value


def ocr_timeout_s(kind: str = "page") -> float:
    """The limit for one Tesseract run: ``page`` or ``bubble``."""
    if kind == "bubble":
        return _env_seconds(OCR_BUBBLE_TIMEOUT_ENV, DEFAULT_OCR_BUBBLE_TIMEOUT_S,
                            MIN_OCR_BUBBLE_TIMEOUT_S, MAX_OCR_BUBBLE_TIMEOUT_S)
    return _env_seconds(OCR_TIMEOUT_ENV, DEFAULT_OCR_TIMEOUT_S, MIN_OCR_TIMEOUT_S, MAX_OCR_TIMEOUT_S)


def tesseract_call(fn, image, *, kind: str = "page", original: bool = False, **kwargs):
    """Run one pytesseract function with the time limit. A run that reaches
    it is stopped by pytesseract and reported as :class:`OcrTimeout`.
    ``original``: not with the quick model copies."""
    asked = dict(kwargs)
    if kwargs.get("lang") and not original:
        kwargs["lang"], config = quick_run(kwargs["lang"], kwargs.get("config") or "")
        if config:
            kwargs["config"] = config
    limit = ocr_timeout_s(kind)
    t0 = time.monotonic()
    try:
        return fn(image, timeout=limit, **kwargs)
    except pytesseract.TesseractError:
        if kwargs == asked:
            raise
        logger.warning("Reading with the quick OCR models failed; the original ones are used for this picture.")
        return tesseract_call(fn, image, kind=kind, original=True, **asked)
    except RuntimeError as e:
        if str(e) != _PYTESSERACT_TIMEOUT:
            raise
        size = getattr(image, "size", None)
        logger.warning("Tesseract timed out and was stopped: call=%s kind=%s image=%s lang=%s limit=%gs elapsed=%.1fs",
                       getattr(fn, "__name__", "?"), kind, f"{size[0]}x{size[1]}" if size else "?",
                       kwargs.get("lang") or "-", limit, time.monotonic() - t0)
        raise OcrTimeout(f"Text recognition (OCR) did not finish within {limit:g} s, so it was stopped. Nothing was "
                         "saved for this picture; press Retry to try again.") from e


def tesseract_cmd() -> str:
    cmd = find_tesseract()
    if not cmd:
        raise OcrError(
            "Tesseract executable not found. Install Tesseract 5.x locally "
            "or set TESSERACT_CMD. No security policy was changed."
        )
    # Point pytesseract at the exact binary; do not rely on PATH.
    pytesseract.pytesseract.tesseract_cmd = cmd
    return cmd


def tesseract_available() -> bool:
    try:
        tesseract_cmd()
        return True
    except OcrError:
        return False


def tesseract_version() -> str | None:
    try:
        cmd = tesseract_cmd()
    except OcrError:
        return None
    try:
        out = subprocess.run(
            [cmd, "--version"], capture_output=True, text=True, timeout=15, check=False
        )
        first = (out.stdout or out.stderr or "").splitlines()
        return first[0].strip() if first else None
    except (OSError, subprocess.SubprocessError):
        return None


@lru_cache(maxsize=1)
def available_languages() -> tuple[str, ...]:
    """Languages Tesseract actually has data for. Empty tuple if unknown."""
    try:
        cmd = tesseract_cmd()
    except OcrError:
        return tuple()
    try:
        out = subprocess.run(
            [cmd, "--list-langs"], capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return tuple()
    text = (out.stdout or "") + "\n" + (out.stderr or "")
    langs: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.lower().startswith("list of available"):
            continue
        # Language codes are simple tokens like 'eng', 'hin', 'osd'.
        if _LANG_TOKEN.match(line):
            langs.append(line)
    return tuple(sorted(set(langs)))


def clear_language_cache() -> None:
    available_languages.cache_clear()


def resolve_lang(lang: str | None, available: tuple[str, ...] | None = None) -> tuple[str, list[str]]:
    """Sanitize + validate a requested lang. Returns (lang_arg, notes).

    Never passes arbitrary strings to Tesseract. Unknown/unavailable codes are
    dropped; if nothing valid remains, falls back to an available default.
    """
    notes: list[str] = []
    avail = available if available is not None else available_languages()
    if lang is None or not str(lang).strip():
        lang = DEFAULT_OCR_LANG
    requested_raw = str(lang).strip().lower()
    tokens = [t for t in re.split(r"[+,\s]+", requested_raw) if t]
    valid: list[str] = []
    for tok in tokens:
        code = _ALIASES.get(tok, tok)
        if not _LANG_TOKEN.match(code):
            notes.append(f"Ignoring invalid language token: {tok!r}")
            continue
        if avail and code not in avail:
            notes.append(f"Language '{code}' is not installed in Tesseract; skipping.")
            continue
        if code not in valid:
            valid.append(code)
    if not valid:
        # Fall back to any available supported language, else eng.
        fallback = None
        for sup in SUPPORTED_OCR_LANGS:
            if not avail or sup in avail:
                fallback = sup
                break
        if fallback is None:
            fallback = avail[0] if avail else "eng"
        notes.append(f"No requested language available; falling back to '{fallback}'.")
        valid = [fallback]
    return "+".join(valid), notes


class LanguageDataMissing(OcrError):
    """The chosen language's data is not installed: nothing was read (not "no text")."""


NO_TESSERACT = ("Tesseract is not available on this machine. It is the free program that reads the text in pictures: "
                'install Tesseract 5 (README, "Setup"), then start MangaVerseAI again.')

_OWN_LETTERS = {"jpn": "Japanese", "jpn_vert": "Japanese", "kor": "Korean", "hin": "Hindi", "chi_sim": "Chinese",
                "chi_tra": "Chinese", "chi_sim_vert": "Chinese", "chi_tra_vert": "Chinese"}


def cannot_read(lang: str | None, available: tuple[str, ...]) -> str | None:
    """The chosen language has letters of its own and its data is not installed:
    why nothing is read. (29 Dec: it was read as English instead, and a Korean
    page became "Le BLY LS 20".)"""
    tokens = [_ALIASES.get(t, t) for t in re.split(r"[+,\s]+", (lang or "").strip().lower()) if t]
    if not available or not tokens or any(t in available for t in tokens) or not all(t in _OWN_LETTERS for t in tokens):
        return None
    name = _OWN_LETTERS[tokens[0]]
    return (f"The {name} text recognition data ({tokens[0]}.traineddata) is not installed for Tesseract, so this page's text "
            "cannot be read. Nothing is shown instead of wrong letters. Get it in Settings, \"OCR Configuration\".")


def _to_tesseract_image(image: Image.Image) -> Image.Image:
    """Normalize a PIL image for Tesseract (RGB/L, white background, no alpha)."""
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        bg = Image.new("RGBA", image.size, (255, 255, 255, 255))
        image = Image.alpha_composite(bg, image).convert("RGB")
    elif image.mode not in ("L", "RGB"):
        image = image.convert("RGB")
    return image


# Japanese manga (owner-approved 2026-12-07, Japanese only): dialogue sits in
# scattered, mostly vertical speech bubbles that Tesseract's default page
# layout analysis misses. Sparse-text mode with both the horizontal and the
# vertical Japanese models recovers far more of it. Other languages unchanged.
JAPANESE_SPARSE_PSM = 12


def japanese_ocr_settings(resolved: str, available: tuple[str, ...] | None = None) -> tuple[str, str]:
    """(lang, tesseract_config) for a resolved language string.

    Japanese and Chinese pages mix horizontal and vertical text, so the
    horizontal and vertical models are loaded together in sparse-text mode.
    Measured on rendered Chinese pages (2026-12-13): horizontal 100% of
    characters for both scripts; vertical columns 86% (Simplified) / 93%
    (Traditional) — the page-level psm 3 reads 82% / 93%."""
    tokens = resolved.split("+")
    cjk = [base for base in ("jpn", "chi_sim", "chi_tra") if any(t.startswith(base) for t in tokens)]
    if not cjk:
        return resolved, ""
    avail = available if available is not None else available_languages()
    for base in cjk:
        for t in (base, base + "_vert"):
            if t not in tokens and (not avail or t in avail):
                tokens.append(t)
    return "+".join(tokens), f"--psm {JAPANESE_SPARSE_PSM}"


def ocr_image(image: Image.Image, lang: str | None = None) -> tuple[str, str, list[str]]:
    """OCR a PIL image. Returns (text, resolved_lang, notes). Raises OcrError."""
    cmd = tesseract_cmd()
    avail = available_languages()
    resolved, notes = resolve_lang(lang, avail)
    prepared = _to_tesseract_image(image)
    try:
        tess_lang, config = japanese_ocr_settings(resolved, avail)
        text = tesseract_call(pytesseract.image_to_string, prepared, lang=tess_lang, config=config)
    except pytesseract.TesseractError as e:
        raise OcrError(f"Tesseract failed: {e}") from e
    except (OSError, subprocess.SubprocessError) as e:
        raise OcrError(f"Tesseract invocation failed: {e}") from e
    _ = cmd  # cmd already configured
    return text, resolved, notes


def image_to_text_and_data(image, lang=None, config="", timeout=0) -> tuple[str, dict]:
    """(text, word data) of ONE Tesseract run: what pytesseract's
    image_to_string and image_to_data return for the same picture and
    settings. They run the same recognition twice, only to write two formats
    (22 Dec). Both outputs are asked for by name: the app's own language
    folder has no "txt" output preset."""
    from pytesseract import pytesseract as pt

    with pt.save(image) as (base, source):
        pt.run_tesseract(input_filename=source, output_filename_base=base, extension="tsv", lang=lang,
                         config=f"-c tessedit_create_txt=1 -c tessedit_create_tsv=1 {config}".strip(),
                         nice=0, timeout=timeout)
        return pt._read_output(f"{base}.txt"), pt.file_to_dict(pt._read_output(f"{base}.tsv"), "\t", -1)  # noqa: SLF001


def same_input_for_both(image: Image.Image, prepared: Image.Image) -> bool:
    """Whether the text pass (``prepared``, see _to_tesseract_image) and the
    word pass (``image``) give Tesseract exactly the same picture. Pictures
    with transparency are flattened by different code in the two passes."""
    if prepared is image:
        return True
    if (image.format or "PNG") != "PNG":
        return False  # the word pass would re-encode it in that format
    if "A" in image.getbands():
        flat = Image.new("RGB", image.size, (255, 255, 255))
        flat.paste(image, (0, 0), image.getchannel("A"))  # as pytesseract does
        return prepared.mode == "RGB" and flat.tobytes() == prepared.tobytes()
    return False


def ocr_text_and_data(image: Image.Image, resolved: str) -> tuple[str, dict] | None:
    """Text and word data of a page from one Tesseract run, or None when two
    runs are needed (different input, or the run failed: the separate passes
    then report the error exactly as they always did). A run stopped at its
    time limit raises OcrTimeout and is not repeated."""
    tesseract_cmd()
    prepared = _to_tesseract_image(image)
    if not same_input_for_both(image, prepared):
        return None
    tess_lang, config = japanese_ocr_settings(resolved, available_languages())
    try:
        return tesseract_call(image_to_text_and_data, prepared, lang=tess_lang, config=config)
    except OcrTimeout:
        raise
    except Exception as e:  # noqa: BLE001
        logger.info("One-run text and word reading failed (%s); reading them separately.", type(e).__name__)
        return None


def ocr_image_bytes(data: bytes, lang: str | None = None) -> tuple[str, str, list[str]]:
    """OCR raw image bytes (PNG/JPEG/TIFF/BMP...)."""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as e:  # noqa: BLE001
        raise OcrError(DAMAGED_PICTURE) from e
    if (lang or "").strip().lower() == "auto":
        from . import page_language

        found = page_language.detect(image)
        text, resolved, notes = _read_image(image, found["ocr_lang"])
        return text, resolved, [found["note"], *notes]
    return _read_image(image, lang)


LINES_NOTE = "Read line by line by the app's own reader."


def _read_image(image: Image.Image, lang: str | None) -> tuple[str, str, list[str]]:
    """A single picture, by the line reader where it can (line_ocr), else Tesseract."""
    from .ocr_service import ocr_service

    r = ocr_service._read_lines(image, lang)  # noqa: SLF001
    return (r.text, r.lang or "eng", [*r.notes, LINES_NOTE]) if r is not None and r.text.strip() else ocr_image(image, lang)


def ocr_embedded_page_images(page_images: list, lang: str | None = None) -> tuple[str, str, list[str]]:
    """OCR each embedded image on a page and concatenate. `page_images`: list of bytes."""
    combined: list[str] = []
    resolved = "eng"
    notes: list[str] = []
    for data in page_images:
        try:
            text, resolved, n = ocr_image_bytes(data, lang)
            notes.extend(n)
            if text.strip():
                combined.append(text.strip())
        except OcrError as e:
            notes.append(f"Skipping undecodable/un-OCR-able image: {e}")
            continue
    return "\n".join(combined), resolved, notes


def tessdata_path() -> str | None:
    p = tessdata_dir(find_tesseract())
    return str(p) if p else None
