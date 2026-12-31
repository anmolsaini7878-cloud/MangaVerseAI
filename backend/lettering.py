"""Spoken form of OCR'd English comic lettering (audit 2026-12-14, O1/O2).

Measured on 49 real webtoon readings: Tesseract reads hand-lettered "?!" as
"P/" and a final "!" as "/" ("ARE YOU LISTENING TO ME?P/", "BASTARD/"), and
art fragments become lines like "|", "~", "\\". Only these cases are
changed, and only in what is SPOKEN by local (non-AI) narration; the saved
OCR is never altered. Letter swaps (D read as O, R as P) are NOT corrected:
without a dictionary that would risk changing real words.
"""
from __future__ import annotations

import re

_PSLASH = re.compile(r"(?<=[A-Za-z])\??P/(?=[\s\"”’')\]]|$)")   # "ME?P/", "youP/"  -> "?!"
_SLASH_END = re.compile(r"(?<=[A-Za-z])/(?=[\s\"”’')\]]|$)")    # "BASTARD/"        -> "!"
_WORD = re.compile(r"[A-Za-z]{2,}")
_I = re.compile(r"^\W*I\W*$")  # "I...", "I!" - a real one-letter line


def clean_for_speech(text: str) -> str:
    """English lettering only: fix the two measured punctuation misreads and
    drop lines that contain no word at all (art noise). Everything else is
    kept exactly as read."""
    out = []
    for line in (text or "").split("\n"):
        if line.strip() and not _WORD.search(line) and not _I.match(line):
            continue  # "|", "~", "\\", "4, ." - no word to speak
        line = _PSLASH.sub("?!", line)
        line = _SLASH_END.sub("!", line)
        out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# ------------------------------------------------------------------ Japanese
# Scanned Japanese pages (measured 22 Dec on 8 real pages): Tesseract reads
# hair, hatching and clothes as text, 47-128 lines a page of which about eight
# are dialogue. The rest are made of a few stroke-like characters ("ーー",
# "ミニ"), or mix Latin letters and slashes with kana ("\\N", "がテミNs\\メ>").
_KANA_KANJI = re.compile(r"[\u3041-\u3096\u30A1-\u30FA\u3400-\u9FFF々]")
_HIRAGANA = re.compile(r"[\u3041-\u3096]")
_STROKES = set("一二三ーニノミヘへンソリルレメヾ丶丿")
_STROKE_LATIN = set("NVWSILMYTUJilwvnusmtj")
_JUNK = re.compile(r"[A-Za-z\\/<>|{}\[\]=^~_#*+;《》]")
_LATIN_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9 .,!?'&%-]*")


def _is_drawing(line: str) -> bool:
    t = re.sub(r"\s+", "", line)
    if not t:
        return False
    own = _KANA_KANJI.findall(t)
    if not own:
        if _LATIN_WORD.fullmatch(line.strip()):  # "OK", "CT", "15": kept; "NNN", "V": strokes
            letters = [c for c in t if c.isalpha()]
            return bool(letters) and set(letters) <= _STROKE_LATIN and (len(letters) == 1 or len(set(letters)) <= 2)
        return not re.search(r"[!?！？…‥]", t)  # "！？", "……" are real; "\\", "・", "ー" are not
    if set(own) <= _STROKES:
        return True
    junk = len(_JUNK.findall(t))
    return junk >= 2 and junk >= 0.25 * len(t)


def drop_drawing_lines(text: str) -> str:
    """Japanese page text without the lines that are drawings read as text.
    Only for what is sent to the narrator or spoken: the saved OCR keeps every
    line. Text that is not Japanese (no hiragana) is returned unchanged, and so
    is a page with nothing to drop. Doubtful lines are kept."""
    if len(_HIRAGANA.findall(text or "")) < 2:
        return text
    lines = text.split("\n")
    kept = [ln for ln in lines if not _is_drawing(ln)]
    return text if len(kept) == len(lines) else re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip("\n")
