"""Reading direction of a comic, from its own pages (22 Dec 2026).

Before: every CBZ/ZIP import was marked right-to-left, English comics
included, so the Manga Reader read an English page manga-style while Magic
Copy-Paste read the same page left to right.

Now the importer looks at the pages and uses rules the app already had:

1. The language of the lettering INSIDE the pictures, from the same script
   vote Magic Copy-Paste uses (``picture_script_vote``: Korean, Japanese,
   Chinese and English models read together; only confident characters
   count; a decision needs a clear margin).
2. The content classifier's own rule (``content_classifier._page_kind``):
   language decides nothing alone. It needs an independent layout or
   lettering signal that agrees: vertical text columns, horizontal text,
   capital-letter Western lettering, tall webtoon strips or ComicInfo.xml.

When the pages do not show the direction clearly, the old default (right to
left) is kept and the result says "not detected". A Japanese manga is
therefore never read in a different order than before. The reader's
RTL/LTR button always wins: the choice is saved with the reading position,
which takes priority over the book's stored direction.
"""
from __future__ import annotations

import io
import logging
import re
import time
import xml.etree.ElementTree as ET  # noqa: S405 - small file, no DTD processing
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

DETECTION_VERSION = 1
FALLBACK_DIRECTION = "rtl"  # what every CBZ/ZIP import used before 22 Dec
PROBE_SCRIPTS = {"ko": re.compile(r"[\uac00-\ud7a3]"), "ja": re.compile(r"[\u3040-\u30ff]"),
                 "zh": re.compile(r"[\u4e00-\u9fff]"), "en": re.compile(r"[A-Za-z]")}
PROBE_MODELS = {"ko": "kor", "ja": "jpn", "zh": "chi_sim", "en": "eng"}
PROBE_SAMPLES = 8
# Import-only limits (22 Dec): a 2828x4000 scanned page took ~12 s per sample
# with four OCR models; 2000 px keeps lettering readable. The whole check may
# take at most DETECT_BUDGET_S; pictures not counted by then count for nothing.
PROBE_MAX_SIDE = 2000
DETECT_BUDGET_S = 20.0
# The import reads at least this many pictures before the vote may stop, so
# the lettering-shape signal has enough words (one Korean picture gave 10).
IMPORT_MIN_SAMPLES = 3


def probe_picks(items: list[Any], k: int = PROBE_SAMPLES) -> list[Any]:
    """Up to ``k`` items spread over the chapter (the same picks Magic uses)."""
    if not items:
        return []
    return sorted({items[len(items) * j // (k + 1)] for j in range(1, k + 1)}, key=items.index)


def picture_script_vote(read: Callable[[Any], dict | None], picks: list[Any], workers: int,
                        keep_words: bool = False, deadline: float | None = None, min_samples: int = 1
                        ) -> tuple[dict[str, int], int, list[tuple[str, int, int]]]:
    """Count confident characters per script over the picked pictures.

    ``read(pick)`` returns Tesseract ``image_to_data`` output (a dict) or
    None. Up to ``workers`` pictures are read at once, but results are
    counted strictly in pick order with one stopping rule (a clear leader:
    at least 30 characters and 3x the runner-up), so the votes are exactly
    those of a one-by-one read. Returns (votes, pictures sampled, words);
    with ``keep_words`` each confident word comes with its box width/height.
    """
    votes = {k: 0 for k in PROBE_SCRIPTS}
    words: list[tuple[str, int, int]] = []
    sampled = 0
    workers = max(1, int(workers))
    pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="lang-probe")
    try:
        futures = [pool.submit(read, p) for p in picks[:workers]]
        for i in range(len(picks)):
            if deadline is not None:
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                try:
                    d = futures[i].result(timeout=left)
                except TimeoutError:
                    break
            else:
                d = futures[i].result()
            if i + workers < len(picks):
                futures.append(pool.submit(read, picks[i + workers]))
            if d is None:
                continue
            sampled += 1
            n = len(d.get("text") or [])
            widths, heights = d.get("width") or [0] * n, d.get("height") or [0] * n
            for w, c, bw, bh in zip(d.get("text") or [], d.get("conf") or [], widths, heights):
                try:
                    if float(c) < 80 or not w.strip():
                        continue
                except (TypeError, ValueError):
                    continue
                if keep_words:
                    words.append((w, int(bw or 0), int(bh or 0)))
                for sc, rx in PROBE_SCRIPTS.items():
                    votes[sc] += len(rx.findall(w))
            top = sorted(votes.values(), reverse=True)
            if sampled >= min_samples and top[0] >= 30 and top[0] >= 3 * max(1, top[1]):
                break  # already clear
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    return votes, sampled, words


def spread_first(picks: list[Any]) -> list[Any]:
    """The same picks, the first, last and middle first: the pictures read
    before the vote may stop then cover the whole book, not its opening."""
    if len(picks) <= 2:
        return list(picks)
    head = [picks[0], picks[-1], picks[len(picks) // 2]]
    return head + [p for p in picks if p not in head]


def picture_leader(d: dict | None) -> str | None:
    """The clearly leading script of ONE picture (same counting as the vote)."""
    if not d:
        return None
    votes = {k: 0 for k in PROBE_SCRIPTS}
    for w, c in zip(d.get("text") or [], d.get("conf") or []):
        try:
            if float(c) < 80 or not w.strip():
                continue
        except (TypeError, ValueError):
            continue
        for sc, rx in PROBE_SCRIPTS.items():
            votes[sc] += len(rx.findall(w))
    return vote_language(votes)


def vote_language(votes: dict[str, int]) -> str | None:
    ranked = sorted(votes.items(), key=lambda kv: -kv[1])
    (best, n1), (_, n2) = ranked[0], ranked[1]
    return best if n1 >= 10 and n1 >= 3 * max(1, n2) else None


def source_language(votes: dict[str, int], text: str = "") -> str | None:
    """The language the lettering is WRITTEN in, for reading and translating it
    (the direction rules keep their own stricter vote). Japanese is written with
    kanji and kana together: enough kana means Japanese, however many kanji
    there are. Latin letters are Spanish only on clear evidence."""
    ja, zh = votes.get("ja", 0), votes.get("zh", 0)
    if ja >= 10 and 4 * ja >= zh and ja + zh >= 3 * max(1, votes.get("ko", 0), votes.get("en", 0)):
        return "ja"
    lang = vote_language(votes)
    if lang == "en":
        from .content_classifier import is_spanish

        return "es" if is_spanish(text) else "en"
    return lang


def _comicinfo(data: bytes | None) -> dict[str, str]:
    if not data:
        return {}
    try:
        root = ET.fromstring(data)  # noqa: S314 - small, no DTD processing in ElementTree
    except ET.ParseError:
        return {}
    return {"manga": (root.findtext("Manga") or "").strip(),
            "language": (root.findtext("LanguageISO") or "").strip()}


def _workers() -> int:
    import os

    return max(1, min(3, (os.cpu_count() or 2) - 1))


def detect(page_files: list[Path], comicinfo: bytes | None = None,
           read_file: Callable[[Path], bytes] = Path.read_bytes) -> dict[str, Any]:
    """Direction for a new comic made of ``page_files`` (in reading order).

    Returns {"direction": "rtl"|"ltr", "detected": bool, "kind", "language",
    "reason", "evidence", ...}. Never raises: on any error the old default
    is returned with detected False.
    """
    t0 = time.perf_counter()
    try:
        return {**_detect(page_files, comicinfo, read_file), "ms": round((time.perf_counter() - t0) * 1000)}
    except Exception as e:  # noqa: BLE001 - detection is a convenience; import must not fail
        logger.warning("Reading direction detection failed: %s", e)
        return {"version": DETECTION_VERSION, "direction": fallback_direction(), "detected": False,
                "reason": f"could not check the pages ({e.__class__.__name__}); {_fallback_words()}",
                "evidence": [], "ms": round((time.perf_counter() - t0) * 1000)}


def fallback_direction(default: str = FALLBACK_DIRECTION) -> str:
    """The direction of a book whose pages do not show it: the one chosen in
    Settings, otherwise ``default``."""
    try:
        from .settings import settings_service

        s = settings_service.get()
        if s.reading_direction_chosen and s.reading_direction in ("ltr", "rtl"):
            return s.reading_direction
    except Exception:  # noqa: BLE001 - an unreadable setting must not stop an import
        pass
    return default


def _fallback_words() -> str:
    d = fallback_direction("")
    return {"rtl": "right to left was used, your default in Settings",
            "ltr": "left to right was used, your default in Settings"}.get(d, "right to left was kept as before")


def _detect(page_files: list[Path], comicinfo: bytes | None, read_file: Callable[[Path], bytes]) -> dict[str, Any]:
    cls, info = classify_pages(page_files, comicinfo, read_file)
    return info


def classify_pages(page_files: list[Path], comicinfo: bytes | None = None,
                   read_file: Callable[[Path], bytes] = Path.read_bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    """The content classifier's result for these pages WITH the lettering
    evidence (language vote, word shapes, ComicInfo), and the direction
    decision made from it. Shared by the Manga Reader's CBZ/ZIP import and
    Magic Copy-Paste's chapter analysis (22 Dec), so both decide the same way.
    Returns (classification, direction info)."""
    from . import content_classifier as cc

    files = [Path(p) for p in page_files]
    f = cc.Facts(fmt="cbz", total_pages=len(files))
    f.page_images = cc._open_images(read_file(files[i]) for i in cc._sample_idx(len(files)))  # noqa: SLF001
    ci = _comicinfo(comicinfo)
    if ci:
        f.comicinfo_manga = ci["manga"]
        f.metadata_language = ci["language"]
        if ci["manga"] == "YesAndRightToLeft":
            f.direction_hint, f.direction_source = "rtl", "ComicInfo.xml"

    lang, votes, sampled, mixed, written, script = None, None, 0, None, None, None
    try:
        from .ocr import available_languages, tesseract_call

        avail = set(available_languages() or ())
        models = [m for m in PROBE_MODELS.values() if m in avail]
        if len(models) >= 2:
            import pytesseract
            from PIL import Image

            from . import chinese_script

            looks: list[dict[str, list[int]]] = []
            leaders: dict[Path, str | None] = {}

            def read(p: Path) -> dict | None:
                d = _read(p)
                leaders[p] = picture_leader(d)
                return d

            def _read(p: Path) -> dict | None:
                try:
                    with Image.open(io.BytesIO(read_file(p))) as im:
                        rgb = im.convert("RGB")
                    if max(rgb.size) > PROBE_MAX_SIDE:
                        rgb.thumbnail((PROBE_MAX_SIDE, PROBE_MAX_SIDE), Image.LANCZOS)
                    d = tesseract_call(pytesseract.image_to_data, rgb, lang="+".join(models), config="--psm 6",
                                       kind="page", output_type=pytesseract.Output.DICT)
                    looks.append(chinese_script.look(rgb, d))  # the same reading: no extra OCR
                    return d
                except Exception:  # noqa: BLE001 - evidence only; a failed sample counts for nothing
                    return None

            votes, sampled, words = picture_script_vote(read, spread_first(probe_picks(files)), _workers(),
                                                        keep_words=True,
                                                        deadline=time.monotonic() + DETECT_BUDGET_S,
                                                        min_samples=IMPORT_MIN_SAMPLES)
            lang = vote_language(votes)
            # Pictures that clearly lead with DIFFERENT scripts (e.g. English
            # pages and Japanese pages in one file): the book has no single
            # language, so language counts for nothing.
            found = {x for x in leaders.values() if x}
            if len(found) > 1:
                mixed = sorted(found)
                lang = None
            # What the pages are written in: the whole sample's clear leader (a
            # credits page in English does not make a Korean chapter "mixed").
            written = source_language(votes, " ".join(w for w, _, _ in words))
            if written == "zh":
                script = chinese_script.decide(looks)
            f.picture_language = lang
            f.picture_text = " ".join(w for w, _, _ in words)
            multi = [(bw, bh) for w, bw, bh in words if len(w.strip()) >= 2]
            f.picture_words_horizontal = sum(1 for bw, bh in multi if bw >= 1.5 * bh)
            f.picture_words_vertical = sum(1 for bw, bh in multi if bh >= 1.5 * bw)
            f.picture_samples = sampled
    except Exception as e:  # noqa: BLE001
        logger.info("Picture language check skipped: %s", e)

    cls = cc.classify(f)
    d = cls.get("direction")
    detected = d in ("rtl", "ltr", "ttb")
    # A vertical-scroll webtoon ("ttb") turns pages left to right in the paged view.
    direction = ("ltr" if d == "ttb" else d) if detected else fallback_direction()
    ev = [e for e in cls.get("evidence") or [] if e.get("weight", 0) > 0 or e.get("signal") == "origin"]
    if detected:
        reason = f"{cls.get('kind_label', 'comic')}: " + "; ".join(e["detail"] for e in ev[:3] if e.get("detail"))
    else:
        reason = ("the pages do not show the reading direction clearly (the language of the lettering alone "
                  f"never decides), so {_fallback_words()}. Use the RTL/LTR button in the reader "
                  "to change it")
        if mixed:
            reason = f"pages in different languages ({', '.join(mixed)}): " + reason
    return cls, {"version": DETECTION_VERSION, "direction": direction, "detected": detected,
            "kind": cls.get("kind"), "language": lang, "votes": votes, "sampled": sampled, "mixed_languages": mixed,
            "source_language": written, "chinese_script": script,
            "lettering": {"wide": f.picture_words_horizontal, "tall": f.picture_words_vertical},
            "reason": reason, "evidence": [{k: e.get(k) for k in ("signal", "detail", "supports", "weight")} for e in ev]}
