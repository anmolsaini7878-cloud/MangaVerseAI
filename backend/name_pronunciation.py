"""Automatic name pronunciation for Hindi narration (Part 8).

Problem (seen in the owner's saved narration): Hindi/Hinglish narration keeps
Japanese names in Latin letters ("Minami Makoto", "Makoto-kun"), and Hindi
voices read Latin letters with English spelling rules, so the names sound wrong.

Fix, deliberately narrow:
- only names the saved narration itself identifies as characters (dialogue
  speakers, names in its ``characters`` lists) — nothing is guessed from prose;
- only when the book's language is known to be Japanese, Chinese or Korean, or its
  character names themselves show it (English editions);
- only words that parse completely as Hepburn romaji (so "Blonde", "Mike"…
  that are not romaji never change);
- only the text sent to the voice (in the frontend, Hindi mode only); the
  displayed text, OCR and saved AI output are never modified;
- the owner's own pronunciation entries always win.
"""
from __future__ import annotations

import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException

from .config import DATA_DIR

router = APIRouter()

_VOWEL_LETTER = {"a": "आ", "i": "इ", "u": "उ", "e": "ए", "o": "ओ", "aa": "आ", "ii": "ई", "uu": "ऊ", "ou": "ओ", "oo": "ओ", "ei": "ए"}
_MATRA = {"a": "ा", "i": "ि", "u": "ु", "e": "े", "o": "ो", "aa": "ा", "ii": "ी", "uu": "ू", "ou": "ो", "oo": "ो", "ei": "े"}
# Longest first. "Y" forms take a conjunct with य.
_CONS = {
    "ch": "च", "sh": "श", "ts": "त्स", "ky": "क्य", "gy": "ग्य", "ny": "न्य", "hy": "ह्य", "by": "ब्य",
    "py": "प्य", "my": "म्य", "ry": "र्य", "j": "ज", "k": "क", "g": "ग", "s": "स", "z": "ज़", "t": "त",
    "d": "द", "n": "न", "h": "ह", "f": "फ़", "b": "ब", "p": "प", "m": "म", "y": "य", "r": "र", "w": "व",
}
_VOWELS = ("aa", "ii", "uu", "ou", "oo", "ei", "a", "i", "u", "e", "o")
_CONS_KEYS = sorted(_CONS, key=len, reverse=True)
# Hepburn: which consonant+vowel pairs exist (others mean "not romaji").
_BAD_PAIRS = {("y", "i"), ("y", "e"), ("w", "i"), ("w", "u"), ("w", "e"), ("ts", "a"), ("ts", "i"), ("ts", "e"),
              ("ts", "o"), ("f", "a"), ("f", "i"), ("f", "e"), ("f", "o"), ("si", ""), ("ti", "")}


_LONG = str.maketrans({"ā": "aa", "ī": "ii", "ū": "uu", "ē": "ei", "ō": "ou", "â": "aa", "î": "ii", "û": "uu", "ê": "ei", "ô": "ou",
                       "’": "'"})


def plain_romaji(word: str) -> str:
    """Long vowels written out: "Tōru" -> "touru", "Jun’ichi" -> "jun'ichi"."""
    return word.lower().translate(_LONG)


def romaji_to_devanagari(word: str) -> str | None:
    """'Makoto' -> 'माकोतो', 'Yūji' -> 'यूजी'. None if the word is not Hepburn romaji."""
    w = plain_romaji(word)
    if not re.fullmatch(r"(?:[a-z]|(?<=n)'(?=[aiueoy])){2,24}", w):
        return None
    out: list[str] = []
    i = 0
    prev_vowel = False
    while i < len(w):
        # Doubled consonant (sokuon): kk, tt, ss, pp, "tch".
        if w.startswith("tch", i):
            out.append("त्")
            i += 1
            continue
        if i + 1 < len(w) and w[i] == w[i + 1] and w[i] in "kstpgbdzfhjmr" and w[i] != "n":
            out.append(_CONS[w[i]] + "्")
            i += 1
            continue
        if w[i] == "'":  # Jun'ichi: the n ends its syllable
            i, prev_vowel = i + 1, False
            continue
        v = next((x for x in _VOWELS if w.startswith(x, i)), None)
        if v:
            out.append(_VOWEL_LETTER[v])
            i += len(v)
            prev_vowel = True
            continue
        c = next((x for x in _CONS_KEYS if w.startswith(x, i)), None)
        if c is None:
            return None
        j = i + len(c)
        v = next((x for x in _VOWELS if w.startswith(x, j)), None)
        if c == "n" and v is None and not w.startswith("y", j):
            # Syllabic n: before a consonant -> anusvara, at the end -> न.
            out.append("ं" if j < len(w) and w[j] != "'" and prev_vowel else "न")
            i = j
            prev_vowel = False
            continue
        if v is None:
            return None
        if (c, v[0]) in _BAD_PAIRS or (c in ("s", "t") and v[0] == "i" and c + "i" in ("si", "ti")):
            return None  # "si"/"ti" are not Hepburn (shi/chi) -> likely English
        if c == "f" and v[0] != "u":
            return None
        matra = _MATRA[v]
        if v == "i" and j + 1 == len(w):
            matra = "ी"  # word-final i: the usual Hindi spelling of names
        out.append(_CONS[c] + matra)
        i = j + len(v)
        prev_vowel = True
    return "".join(out)


def _story_files(manga_id: str):
    d = DATA_DIR / "story" / manga_id
    return sorted(d.glob("ai_narration_*.json")) if d.is_dir() else []


def _items(path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if isinstance(data, dict):
        for k in ("segments", "items", "pages"):
            if isinstance(data.get(k), list):
                return [x for x in data[k] if isinstance(x, dict)]
        return []
    return [x for x in data if isinstance(x, dict)] if isinstance(data, list) else []


# (Long vowels, tone marks and Jun'ichi's apostrophe belong to the name: 28 Dec, "Tōru" was never found.)
_NAME = r"[A-ZÀ-ÖØ-ÞĀĒĪŌŪ](?:[a-zà-öø-ÿāēīōūǎěǐǒǔǖǘǚǜ]|(?<=n)['’](?=[aiueoyāīūēō])){1,19}"
_NAME_TOKEN = re.compile(rf"(?<![^\W\d_]){_NAME}(?![^\W\d_])")


_LABEL_LINE = re.compile(rf"^\s*({_NAME}(?: {_NAME}){{0,2}})\s*[:：]", re.MULTILINE)


def _speakers(it: dict[str, Any]) -> list[str]:
    out = []
    for key in ("script", "dialogue"):
        v = it.get(key)
        if isinstance(v, list):
            out += [d.get("speaker") for d in v if isinstance(d, dict) and isinstance(d.get("speaker"), str)]
    return out


def character_names(manga_id: str) -> list[str]:
    """Names the saved AI narration itself marks as characters: script/dialogue
    speakers, its ``characters`` lists, and "Name:" labels in the page text."""
    names: set[str] = set()
    for f in _story_files(manga_id):
        for it in _items(f):
            for sp in _speakers(it):
                names.update(_NAME_TOKEN.findall(sp))
            for c in it.get("characters") or []:
                if isinstance(c, str):
                    names.update(_NAME_TOKEN.findall(c))
            if isinstance(it.get("dialogue"), str):
                for label in _LABEL_LINE.findall(it["dialogue"]):
                    names.update(_NAME_TOKEN.findall(label))
    return sorted(names)


_LANG_NAMES = {"ja": "Japanese", "zh": "Chinese", "ko": "Korean"}


def source_language(manga_id: str) -> str | None:
    """The language FAMILY of the book's names (ja / ko / zh), for choosing a
    transliteration. One resolver for the whole app (``book_language.
    resolve_source``): the owner's choice for the book wins, then the book's
    own language tag or text, then local evidence (the OCR language the pages
    were read with, the script of the page text in saved narration). The
    import format (manga / manhwa / manhua) is not evidence of language.
    Simplified and Traditional Chinese share one family here because the
    names are transliterated the same way; ``source_language_detail`` keeps
    the script. None = unknown or not a Japanese / Chinese / Korean book."""
    fam = source_language_detail(manga_id)["family"]
    return fam if fam in _LANG_NAMES else None


def source_language_detail(manga_id: str) -> dict[str, Any]:
    from . import book_language

    return book_language.resolve_source(manga_id, data_dir=DATA_DIR)


def is_japanese_source(manga_id: str) -> bool:
    return source_language(manga_id) == "ja"


def auto_entries(manga_id: str, voice: str = "hi") -> list[dict[str, str]]:
    from .speech_names import choose_systems, english_words, listed_name
    from .translit import to_devanagari, to_english

    names = character_names(manga_id)
    family = source_language_detail(manga_id)["family"]
    if family in _LANG_NAMES:
        said_as = {n: family for n in names}
    elif family in (None, "en"):
        # The pages do not tell (28 Dec: the English edition of a Japanese manga
        # had no name said the Japanese way at all): the names themselves do, by
        # the rules Magic Copy-Paste uses. English words stay English words.
        english = english_words()
        said_as = choose_systems([n for n in names if english and n.lower() not in english],
                                 [n for n in names if listed_name(n)], None)
        # One name is no evidence ("Kael" is not Korean): three that agree are,
        # and only the names of that language are said its way.
        most = max(set(said_as.values()), key=list(said_as.values()).count, default=None)
        said_as = {n: l for n, l in said_as.items() if l == most}
        if len(said_as) < 3:
            return []
    else:
        return []
    convert = to_english if voice == "en" else to_devanagari
    out = []
    for n in names:
        dev = convert(n, said_as[n]) if n in said_as else None
        if dev:
            out.append({"term": n, "say_as": dev, "scope": "auto", "source_language": said_as[n]})
    return out


@router.get("/api/pronunciations/auto")
def get_auto(manga_id: str, lang: str = "hi") -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{32}", manga_id or ""):
        raise HTTPException(status_code=422, detail="Invalid manga id")
    voice = "hi" if lang in ("hi", "hindi", "hinglish") else "en" if lang in ("en", "english") else None
    if voice is None:
        return {"entries": [], "reason": "Automatic name pronunciation is used for Hindi and English narration."}
    entries = auto_entries(manga_id, voice)
    lang = source_language(manga_id) or (entries[0]["source_language"] if len({e["source_language"] for e in entries}) == 1 else None)
    name = _LANG_NAMES.get(lang or "", "")
    how = ("written in Devanagari for the Hindi voice" if voice == "hi" else
           "respelt in English letters for the English voice, only where English spelling would misread them")
    return {"entries": entries, "source_language": lang, "voice": voice,
            "reason": (f"{name} character names from this book's saved narration, {how} (an approximation of the "
                       "original sound; the text on screen is unchanged). Your own entries override these."
                       if entries else
                       "No character names found that could be written safely, or the source language is unknown "
                       "(Japanese, Chinese and Korean names are supported).")}
