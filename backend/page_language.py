"""What ONE page or picture is written in, from the lettering drawn in it
(27 Dec 2026). Used by every OCR path of the app (Manga Reader, scanned books,
Magic Copy-Paste, extension captures), so nobody has to set OCR languages.

How: the picture is read by each single language model on its own (English,
Hindi, Japanese, Korean; Chinese when Chinese characters are seen). A model that
does not know the writing still "reads" something, but it is unsure of nearly all
of it. So a language counts by the characters of ITS OWN writing system that its
model is sure of, weighted by how many of them it is sure of. Measured 27 Dec on
the owner's real pages: right languages scored 2.2 and more (usually 5-2000),
wrong ones 0-2.5 beside a right one far above.

* kana -> Japanese, Hangul -> Korean, Devanagari -> Hindi;
* Chinese characters WITHOUT kana -> Chinese, unless the book is known to be
  Japanese and there are only a few (a page may show just a kanji title).
  Simplified / Traditional comes from the shapes (chinese_script)
  or the book; not known -> both models together;
* Latin letters -> English (Spanish on clear evidence of its own words);
* several languages with real evidence -> their models together, the strongest
  first, never more than MAX_LANGUAGES;
* no evidence -> nothing is claimed: the caller keeps its earlier rule.

Local only. The title, file name, website and Settings are never looked at.
"""
from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterable

logger = logging.getLogger(__name__)

VERSION = 1
AUTO = "auto"
MAX_LANGUAGES = 3
SURE = 75.0          # a word the model is sure of
STRONG = 4.0         # this score alone names the language
WEAK = 2.0           # enough only when nothing else comes near, and never against the book
LEAD = 3.0           # ... that many times the next one
SECOND_SHARE = 0.01  # a second language needs STRONG and this share of the first
CLEAN_SHARE = 0.9    # a reading this sure of its own writing needs no check
CLEAN_CHARS = 12
PAGE_CHARS = 60       # ... and this many letters say it about a whole page
# ... or this many when every speech bubble on it was read surely, too (28 Dec, 154
# pages: another language's page reached at most 75 % sure letters, and never both).
AGAIN_CHARS = {"en": 24, "ko": 6, "hi": 24}
DENSE_CHARS, DENSE_SHARE = 600, 0.95  # a book page full of English (no comic page has that much): the other models are not waited for
KANJI_ONLY_MAX = 20  # a Japanese page with more characters than this shows some kana
SHORT_SIDE, MAX_PIXELS = 1200, 5_000_000  # (1000 px was faster, but two Japanese pages of 112 samples became "Chinese")
KEEP_SIDE = 1500     # a page up to this wide is READ as it is: a slightly smaller copy is only blurred
PROBES_AT_ONCE = 4   # Tesseract runs for language checks in the whole app

SCRIPTS = {"kana": re.compile(r"[぀-ヿ]"), "hangul": re.compile(r"[가-힣]"), "han": re.compile(r"[一-鿿]"),
           "latin": re.compile(r"[A-Za-zÀ-ɏ]"), "devanagari": re.compile(r"[ऀ-ॿ]")}
# language family -> (writing system that shows it, model that reads it)
FAMILIES = {"ja": ("kana", "jpn"), "ko": ("hangul", "kor"), "zh": ("han", "chi_sim"), "en": ("latin", "eng"),
            "hi": ("devanagari", "hin")}
LABELS = {"ja": "Japanese", "ko": "Korean", "zh": "Chinese", "zh-Hans": "Simplified Chinese",
          "zh-Hant": "Traditional Chinese", "en": "English", "es": "Spanish", "hi": "Hindi"}
MODELS = {"ja": "jpn", "ko": "kor", "en": "eng", "es": "spa", "hi": "hin", "zh-Hans": "chi_sim", "zh-Hant": "chi_tra",
          "zh": "chi_sim+chi_tra"}

_pool = ThreadPoolExecutor(max_workers=PROBES_AT_ONCE, thread_name_prefix="page-language")
_broken: dict[str, float] = {}  # models Tesseract could not open -> when seen
_guard = threading.Lock()


def family(code: str | None) -> str | None:
    return "zh" if (code or "").startswith("zh") else ("en" if code == "es" else code) or None


def ocr_family(token: str) -> str | None:
    """'chi_tra_vert' -> 'zh'."""
    return {"jpn": "ja", "kor": "ko", "chi": "zh", "eng": "en", "spa": "en", "hin": "hi"}.get(token[:3])


def languages_of(ocr_lang: str | None) -> list[str]:
    """The languages an OCR language string reads: 'jpn+eng' -> ['ja', 'en']."""
    toks = [t.replace("_vert", "") for t in re.split(r"[+,\s]+", (ocr_lang or "").lower()) if t]
    if {"chi_sim", "chi_tra"} <= set(toks):
        toks = ["zh" if t.startswith("chi_") else t for t in toks]
    back = {v: k for k, v in MODELS.items()}
    return list(dict.fromkeys("zh" if t == "zh" else back[t] for t in toks if t == "zh" or t in back))


FRAMES = frozenset("ロ口回品디ㅁ")  # what empty boxes and panel frames are "read" as


def score(words: Iterable[tuple[str, float]], script: str) -> tuple[float, int, int]:
    """(score, sure characters, all characters) of one writing system."""
    rx, sure, every, seen = SCRIPTS[script], 0, 0, set()
    for w, conf in words:
        found = rx.findall(w)
        every += len(found)
        if conf >= SURE:
            sure += len(found)
            seen.update(found)
    if seen <= FRAMES:
        sure = 0  # (28 Dec: a page of empty boxes was "surely Japanese")
    return (sure * sure / every if every else 0.0), sure, every


def _pairs(data: dict[str, Any] | None) -> list[tuple[str, float]]:
    out = []
    for w, c in zip((data or {}).get("text") or [], (data or {}).get("conf") or []):
        try:
            if str(w).strip():
                out.append((str(w), float(c)))
        except (TypeError, ValueError):
            continue
    return out


def reading_scale(size: tuple[int, int], ocr_lang: str | None) -> float:
    """How much a page is made smaller before it is READ (1.0 = as it is).

    Large scans of Japanese comics (2828 x 4000) are read better AND faster at
    SHORT_SIDE: measured 28 Dec on 8 pages with their text written down by hand,
    58 of 113 lines exactly right at full size, 90 at 1200 px, in a third of the
    time (at full size the screentone and the ruby break the columns apart). Two
    facing pages count as two. Other languages: not changed."""
    if "jpn" not in (ocr_lang or ""):
        return 1.0
    w, h = size
    page = w if w <= h else w / 2
    return 1.0 if page <= KEEP_SIDE else SHORT_SIDE / page


def _check_scale(size: tuple[int, int]) -> float:
    w, h = size
    short = max(1, min(w, h))
    return min(1.0, SHORT_SIDE / short, (MAX_PIXELS / max(1, w * h)) ** 0.5)


def check_reads(size: tuple[int, int], ocr_lang: str | None) -> bool:
    """Does the language check read such a page exactly as the OCR itself would
    (same model, mode and size)? Then that run is the reading, too."""
    return ocr_lang in ("jpn", "chi_sim") and abs(_check_scale(size) - reading_scale(size, ocr_lang)) < 1e-9


def resized(image: Any, k: float) -> Any:
    from PIL import Image

    w, h = image.size
    return image.resize((max(1, int(w * k)), max(1, int(h * k))), Image.LANCZOS) if k < 1 else image


def _sized(image: Any) -> Any:
    from .ocr import _to_tesseract_image

    im = _to_tesseract_image(image).convert("RGB")
    return resized(im, _check_scale(im.size))


def _blank(image: Any) -> bool:
    lo, hi = image.convert("L").getextrema()
    return hi - lo < 24


def broken_models() -> list[str]:
    with _guard:
        return sorted(_broken)


_opened: dict[tuple[str, int, int], bool] = {}


def model_status() -> dict[str, list[str]]:
    """Which of the app's models work: each installed one is opened once on a
    tiny picture (remembered until its file changes)."""
    from pathlib import Path

    from PIL import Image

    from .config import SUPPORTED_OCR_LANGS
    from .ocr import available_languages, tessdata_path

    have = set(available_languages() or ())
    folder = Path(tessdata_path() or ".")
    small = Image.new("RGB", (120, 40), "white")

    def works(model: str) -> bool:
        try:
            st = (folder / f"{model}.traineddata").stat()
            key = (model, st.st_size, st.st_mtime_ns)
        except OSError:
            key = (model, 0, 0)
        if key not in _opened:
            _probe(small, model)
            _opened[key] = model not in broken_models()
        return _opened[key]

    mine = [m for m in SUPPORTED_OCR_LANGS if m in have]
    fine = list(_pool.map(works, mine))
    return {"installed": [m for m, ok in zip(mine, fine) if ok], "unusable": [m for m, ok in zip(mine, fine) if not ok],
            "missing": [m for m in SUPPORTED_OCR_LANGS if m not in have]}


def _probe(image: Any, model: str, psm: int = 0, with_text: bool = False) -> dict[str, Any] | None:
    import pytesseract

    from .ocr import OcrTimeout, image_to_text_and_data, tesseract_call

    config = f"--psm {psm or (3 if model == 'hin' else 12)}"
    try:
        if with_text:
            text, d = tesseract_call(image_to_text_and_data, image, lang=model, kind="page", original=True, config=config)
            d["page_text"] = text
        else:
            d = tesseract_call(pytesseract.image_to_data, image, lang=model, kind="page", original=True,
                               config=config, output_type=pytesseract.Output.DICT)
        with _guard:
            _broken.pop(model, None)
        return d
    except OcrTimeout:
        return None  # this check knows nothing about this language; the OCR itself has its own limit
    except pytesseract.TesseractError as e:
        if "load" in str(e).lower() or "initialize" in str(e).lower():
            with _guard:
                _broken[model] = time.time()
            logger.warning("OCR language model %s is installed but cannot be opened: %s", model, str(e)[:160])
        return None
    except Exception as e:  # noqa: BLE001 - evidence only
        logger.info("Language check with %s failed: %s", model, type(e).__name__)
        return None


def _bubble_sheet(image: Any) -> Any:
    """The page's speech bubbles one under the other, or None. Tesseract's page
    layout often skips lettering inside drawn outlines (bubble_ocr)."""
    from PIL import Image

    from . import bubble_ocr

    try:
        found = bubble_ocr.find_bubbles(image) or bubble_ocr.find_bubbles(image, big=True)
        crops = [bubble_ocr.bubble_crop(image, b).convert("RGB") for b in found[:12]]
    except Exception:  # noqa: BLE001 - evidence only
        return None
    if not crops:
        return None
    sheet = Image.new("RGB", (max(c.width for c in crops) + 40, sum(c.height + 30 for c in crops) + 30), "white")
    y = 30
    for c in crops:
        sheet.paste(c, (20, y))
        y += c.height + 30
    return sheet


def _none(why: str, scores: dict[str, float] | None = None, missing: list[str] | None = None, empty: bool = False) -> dict[str, Any]:
    if missing:
        why += f" OCR models not available: {', '.join(dict.fromkeys(missing))} (nothing is downloaded automatically)."
    return {"version": VERSION, "languages": [], "ocr_lang": None, "confidence": "none", "empty": empty,
            "scores": scores or {}, "missing_models": missing or [], "note": why}


def detect(image: Any, book: str | None = None, keep: dict[str, Any] | None = None) -> dict[str, Any]:
    """The languages of one picture::

        {"languages": ["ja", "en"], "ocr_lang": "jpn+eng", "confidence": "high" | "medium" | "none",
         "scores", "missing_models", "note", "version", "empty"}

    ``book``: what the book / chapter is known to be written in. Only used where
    the picture itself cannot tell (kanji without kana, the Chinese script).
    ``keep``: filled with the runs that are a full reading of the page already,
    {"jpn": {"size", "text", "data"}} - see check_reads."""
    from .ocr import available_languages

    if not _blank(image):
        from . import line_ocr

        quick = line_ocr.languages(image, book)
        if quick is not None:
            return quick
    have = set(available_languages() or ())
    im = _sized(image)
    if _blank(im):
        return _none("The picture is blank: no text to recognise.", empty=True)
    missing = [m for m in ("eng", "hin", "jpn", "kor", "chi_sim") if m not in have]
    first = [m for m in ("eng", "hin", "jpn", "kor") if m in have]
    if len(first) < 2:
        return _none("Too few OCR language models are installed to compare languages.", missing=missing)

    def ask(m: str) -> Any:
        whole = keep is not None and check_reads(image.size, m)
        return _pool.submit(_probe, im, m, 0, True) if whole else _pool.submit(_probe, im, m)

    def note(m: str, d: dict[str, Any] | None) -> None:
        if keep is not None and d is not None and "page_text" in d:
            keep[m] = {"size": im.size, "text": d["page_text"], "data": d}

    read = {m: ask(m) for m in first}
    # Chinese is asked beside the others when it will be needed: for a Chinese
    # book, or when none of the (faster) other models found anything. A page
    # already known to be in a Japanese book waits for the Japanese model.
    zh_run = ask("chi_sim") if "chi_sim" in have and family(book) == "zh" else None
    if "eng" in read:
        # A page full of English text: Japanese and Korean would "read" it for 10 s.
        sure, share = _share(_pairs(read["eng"].result()), "en")
        if sure >= DENSE_CHARS and share >= DENSE_SHARE:
            from .content_classifier import is_spanish

            for f in read.values():
                f.cancel()
            code = "es" if is_spanish(" ".join(w for w, c in _pairs(read["eng"].result()) if c >= 50)) else "en"
            ocr = ocr_languages([code], have)
            return {"version": VERSION, "languages": [code], "ocr_lang": ocr, "confidence": "high", "empty": False,
                    "scores": {"en": round(sure * share, 1)}, "missing_models": missing,
                    "note": f"Page language found automatically: {LABELS[code]}; read as {ocr}."}
    raw = {m: read[m].result() for m in first if m != "jpn"}
    if zh_run is None and "chi_sim" in have and "jpn" in read and family(book) != "ja" and not read["jpn"].done() and max(
            score(_pairs(raw.get(m)), FAMILIES[ocr_family(m) or "en"][0])[0] for m in raw) < STRONG:
        zh_run = ask("chi_sim")
    raw = {m: raw[m] if m in raw else read[m].result() for m in first}
    note("jpn", raw.get("jpn"))
    failed = [m for m, d in raw.items() if d is None and m not in broken_models()]
    if all(d is None for d in raw.values()):
        from .ocr import OcrError

        raise OcrError("Text recognition (OCR) failed while the page's language was checked.")  # not "no text"
    words = {m: _pairs(d) for m, d in raw.items()}
    got = {fam: score(words.get(model, ()), script) for fam, (script, model) in FAMILIES.items() if fam != "zh"}
    if max(s for s, _n, _a in got.values()) < STRONG and score(words.get("jpn", ()), "han")[0] < STRONG:
        # Nothing clear: a second look at the page as a whole and at its bubbles
        # (measured 27 Dec: each finds lettering the other does not).
        sheet = _bubble_sheet(im)
        again = [(m, _pool.submit(_probe, im, m, 3)) for m in first if m in ("eng", "kor")]
        again += [(m, _pool.submit(_probe, sheet, m, 6)) for m in first if sheet is not None]
        for m, f in again:
            w = _pairs(f.result())
            fam = ocr_family(m) or "en"
            if score(w, FAMILIES[fam][0])[0] > got[fam][0]:
                words[m], got[fam] = w, score(w, FAMILIES[fam][0])
    han_seen = score(words.get("jpn", ()), "han")
    zh_words: list[tuple[str, float]] = []
    zh_data = None
    kana = got["ja"][0]
    top = max(s for s, _n, _a in got.values())
    # Chinese is read only where it can change the answer: characters without kana, or nothing found.
    if "chi_sim" in have and kana < STRONG * 2 and (han_seen[1] >= 3 or (han_seen[1] and han_seen[2] >= 5) or top < STRONG or "jpn" not in have or family(book) == "zh"):
        zh_data = (zh_run or ask("chi_sim")).result()
        zh_words = _pairs(zh_data)
        note("chi_sim", zh_data)
    zh = max(score(zh_words, "han"), han_seen)  # white bubbles on dark art: sometimes only one model finds them
    # A Japanese page is full of kanji: they are not Chinese beside real kana; and
    # the Japanese model sees a few false kana in a page full of Chinese.
    if zh[0] >= WEAK:
        if kana >= WEAK and kana * 4 >= zh[0]:
            zh = (0.0, zh[1], zh[2])
        elif kana < STRONG or kana * 4 < zh[0]:
            got["ja"] = (0.0, got["ja"][1], got["ja"][2])
    got["zh"] = zh
    scores = {f: round(s, 1) for f, (s, _n, _a) in got.items()}
    # (A Korean, Japanese or Chinese character says as much as two or three Latin letters.)
    ranked = sorted(got.items(), key=lambda kv: -kv[1][0] * (0.4 if kv[0] == "en" else 1.0))
    (best, (s1, n1, _a1)), (_f2, (s2, _n2, _a2)) = ranked[0], ranked[1]
    bad = [m for m in broken_models() if m in first or m == "chi_sim"]
    if s1 < WEAK or (s1 < STRONG and (s1 < LEAD * max(s2, 0.2) or n1 < 3)):
        return {**_none("No language could be recognised with certainty (little or no readable text).", scores, missing + bad),
                **({"incomplete": failed} if failed else {})}
    if s1 < STRONG and book and family(book) != best:
        return _none(f"Only a few signs could be read on this page; it is taken to be {LABELS.get(book, book)} like the book.",
                     scores, missing + bad)
    langs = [best] + [f for f, (s, n, _a) in ranked[1:] if s >= STRONG and n >= 6 and s >= SECOND_SHARE * s1]
    langs = langs[:MAX_LANGUAGES]
    confidence = "high" if s1 >= STRONG else "medium"
    why = ""
    if "zh" in langs:
        code, sure, why = _chinese_or_japanese(im, zh_data, zh, raw.get("jpn"), book)
        langs[langs.index("zh")] = code
        confidence = confidence if sure else "medium"
    if "en" in langs:
        from .content_classifier import is_spanish

        if is_spanish(" ".join(w for w, c in words.get("eng", ()) if c >= 50)):
            langs[langs.index("en")] = "es"
    ocr = ocr_languages(langs, have)
    names = " and ".join(LABELS[c] for c in langs)
    return {"version": VERSION, "languages": langs, "ocr_lang": ocr, "confidence": confidence, "empty": False,
            "scores": scores, "missing_models": missing + bad, **({"incomplete": failed} if failed else {}),
            "note": f"Page language found automatically: {names}{why}; read as {ocr}."}


def _chinese_or_japanese(im: Any, data: Any, zh: tuple[float, int, int], ja_data: Any,
                         book: str | None) -> tuple[str, bool, str]:
    """Characters without kana: (code, sure, words for the note)."""
    from . import chinese_script

    # (Japanese shares many forms with Simplified Chinese, so shapes do not tell them apart.)
    if family(book) == "ja" and zh[1] <= KANJI_ONLY_MAX:
        return "ja", False, " (only kanji on this page; the book is Japanese)"
    looks = [chinese_script.look(im, data or ja_data)]
    variant = chinese_script.decide(looks).get("variant")
    if not variant and book not in ("zh-Hans", "zh-Hant"):
        # Too few telling characters: those the Traditional model reads, then the bubbles.
        from .ocr import available_languages

        if "chi_tra" in available_languages():
            for picture, model, psm in ((lambda: im, "chi_tra", 0), (lambda: _bubble_sheet(im), "chi_sim", 6)):
                p = picture()
                if p is not None and not variant:
                    looks.append(chinese_script.look(p, _pool.submit(_probe, p, model, psm).result()))
                    variant = chinese_script.decide(looks).get("variant")
    if variant:
        return ("zh-Hans" if variant == "simplified" else "zh-Hant"), True, ""
    if book in ("zh-Hans", "zh-Hant"):
        return book, True, " (script from the book)"
    return "zh", False, " (Simplified or Traditional not certain, so both are read)"


def ocr_languages(codes: list[str], have: Iterable[str]) -> str:
    """Installed models for these languages, the page's main one first."""
    have = set(have)
    out: list[str] = []
    for c in codes:
        for m in MODELS[c].split("+"):
            if m == "spa" and m not in have:
                m = "eng"
            if (not have or m in have) and m not in out:
                out.append(m)
    return "+".join(out) or "eng"


def reads_well(words: Iterable[Any], ocr_lang: str | None) -> bool:
    """Is a finished reading so sure of its own writing system that nothing else
    can be on the page? Then no separate check is needed (no extra OCR)."""
    pairs = [(w.text, w.confidence) for w in words]
    want = {f for f in (ocr_family(t) for t in (ocr_lang or "").split("+")) if f}
    if len(want) != 1:
        return False
    fam = want.pop()
    # (Hindi vowel signs are no "letters" to Python: count the script's own characters too.)
    own = SCRIPTS[FAMILIES[fam][0]]
    total = sum(1 for w, _c in pairs for ch in w if ch.isalpha() or own.match(ch))
    sure = score(pairs, FAMILIES[fam][0])[1]
    if fam == "ja":  # kana must be there: kanji alone may be Chinese
        if sure < CLEAN_CHARS:
            return False
        sure += score(pairs, "han")[1]
    if fam == "zh":
        return False  # the script (and Japanese) are told by the check
    return sure >= CLEAN_CHARS and sure >= CLEAN_SHARE * max(1, total)


def english_beside(image: Any) -> bool:
    """Is there English on a page that was read cleanly in Korean or Hindi? Those
    models leave English bubbles out without a sign. One quick run (about 0.5 s)."""
    from . import line_ocr

    quick = line_ocr.languages(image)
    if quick is not None:
        return "en" in quick["languages"] or "es" in quick["languages"]
    s, n, _a = score(_pairs(_pool.submit(_probe, _sized(image), "eng").result()), "latin")
    return s >= STRONG and n >= 6


def _share(words: list[tuple[str, float]], fam: str) -> tuple[int, float]:
    """(sure letters, their share of all letters) in a language's own writing."""
    own = SCRIPTS[FAMILIES[fam][0]]
    total = sum(1 for w, _c in words for ch in w if ch.isalpha() or own.match(ch))
    sure = score(words, FAMILIES[fam][0])[1]
    return sure, sure / max(1, total)


def same_again(image: Any, words: Iterable[Any], fam: str) -> dict[str, Any] | None:
    """The decision for a page read in the language of the page before, when that
    reading alone proves it; None = the full check is needed. (Korean and Hindi
    models skip English without a sign: the caller asks ``english_beside``.)"""
    from . import bubble_ocr
    from .content_classifier import is_spanish

    words = list(words)
    sure, share = _share([(w.text, w.confidence) for w in words], fam)
    if fam not in AGAIN_CHARS or sure < AGAIN_CHARS[fam] or share < CLEAN_SHARE \
            or (fam == "en" and is_spanish(" ".join(w.text for w in words))):
        return None
    if fam != "en" or sure < PAGE_CHARS:
        try:
            for b in bubble_ocr.find_bubbles(image):
                x0, y0, x1, y1 = b["box"]
                if not any(w.confidence >= SURE and x0 <= w.left + w.width / 2 <= x1 and y0 <= w.top + w.height / 2 <= y1 for w in words):
                    return None  # something in there was not read
        except Exception:  # noqa: BLE001 - not looked at: not proven
            return None
    code = MODELS[fam]
    return {"version": VERSION, "languages": [fam], "ocr_lang": code, "confidence": "high", "empty": False,
            "scores": {}, "missing_models": [],
            "note": f"Page language found automatically: {LABELS[fam]} (like the page before; the page was read surely); read as {code}."}


def quality(words: Iterable[Any], ocr_lang: str | None) -> float:
    """How much a reading is sure of, in the writing systems it was read with;
    to compare two readings of the SAME picture."""
    pairs = [(w.text, w.confidence) for w in words]
    fams = {f for f in (ocr_family(t) for t in (ocr_lang or "").split("+")) if f}
    scripts = {FAMILIES[f][0] for f in fams} | ({"han"} if "ja" in fams else set())
    return sum(score(pairs, s)[0] for s in scripts)
