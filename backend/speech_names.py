"""Automatic name pronunciation from narration TEXT (Magic Copy-Paste).

Library manga take names from their saved narration's character lists
(``name_pronunciation``), books from their own text (``book_names``). A Magic
chapter has neither: names only appear inside the narration Gemini wrote, e.g.
"Kwon" or "Taejin" in Latin letters in a Hindi sentence. The Mithi engine
says every Latin word with ENGLISH rules (its phonemes show "Xiao" as
"zˈIəˌO"), so such names sound wrong. This module finds them, deliberately
narrowly:

- only capitalised Latin words; for the Hindi voice only inside sentences
  that contain Devanagari (Hindi narration);
- never a word of the engine's own English dictionary (misaki us_gold /
  us_silver, the lexicon its English voice uses): "Deep", "Relics", "Man"
  stay English;
- only words that parse COMPLETELY as Hepburn romaji / Hanyu pinyin / Korean
  Revised Romanization (``translit``); when the chapter's source language is
  not known, only words exactly ONE of the three systems accepts;
- they are only hints for the voice: the text on screen never changes, and
  the owner's own dictionary entries always win (applied after these).
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Iterable

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
_SENTENCE = re.compile(r"[^.!?।\n]+[.!?।\n]*")
# A capitalised Latin word, optionally hyphenated ("Tae-joon"); a trailing
# honorific ("-san", "-nim") is not part of the name.
_LOW = "a-zà-öø-ÿāēīōūǎěǐǒǔǖǘǚǜ"
_WORD = re.compile(rf"(?<![A-Za-zÀ-ɏ'’-])([A-ZÀ-ÖØ-ÞĀĒĪŌŪ](?:[{_LOW}]|(?<=n)['’](?=[aiueoyāīūēō]))+(?:-[A-Za-z][{_LOW}]+)?)(?![A-Za-zÀ-ɏ])")
_HONORIFIC = {"san", "kun", "chan", "sama", "senpai", "sensei", "dono", "nim", "ssi"}
_LANGS = {"ja": "ja", "jpn": "ja", "zh": "zh", "chi_sim": "zh", "chi_tra": "zh", "ko": "ko", "kor": "ko"}


@lru_cache(maxsize=1)
def english_words() -> frozenset[str]:
    """Lower-case words of the English voice's dictionary (empty if unavailable:
    then nothing is converted, since nothing could be told apart from English)."""
    try:
        import importlib.util
        from pathlib import Path

        spec = importlib.util.find_spec("misaki")
        if not spec or not spec.origin:
            return frozenset()
        data = Path(spec.origin).parent / "data"
        words: set[str] = set()
        for name in ("us_gold.json", "us_silver.json"):
            with open(data / name, encoding="utf-8") as f:
                words.update(k.lower() for k in json.load(f))
        return frozenset(words)
    except Exception:  # noqa: BLE001 - optional dependency
        return frozenset()


_SAYS = {"a": "ɑæəɐʌa", "i": "iɪᵻə", "u": "uʊjə", "e": "ɛAəɪi", "o": "OɑɔəQɒ"}


def listed_name(word: str) -> bool:
    """A proper name of the English dictionary that English says as it is spelled:
    "Nagano", "Kurosawa" (so a Japanese chapter's reading fits), not "Kate" (one
    vowel is silent), "China" or "Mike" (another vowel is said)."""
    if len(word) < 5 or not word.isalpha() or word.lower() in _common_words():
        return False
    ps = _names().get(word)
    vowels = re.findall(r"[aeiou]", word.lower())
    said = re.findall(r"[aeiouæɑɐɒɔəɛɜɪʊʌAIOQWYᵻ]", ps or "")
    return bool(ps) and len(vowels) == len(said) and all(s in _SAYS[v] for v, s in zip(vowels, said))


@lru_cache(maxsize=1)
def _names() -> dict[str, str]:
    """Entries the dictionary writes only with a capital letter -> how it says them."""
    try:
        import importlib.util
        from pathlib import Path

        spec = importlib.util.find_spec("misaki")
        out: dict[str, str] = {}
        for name in ("us_silver.json", "us_gold.json"):
            for k, v in json.loads((Path(spec.origin).parent / "data" / name).read_text(encoding="utf-8")).items():
                v = v.get("DEFAULT") if isinstance(v, dict) else v
                if v and k[:1].isupper() and k[1:].islower():
                    out[k] = v
        return out
    except Exception:  # noqa: BLE001 - optional dependency
        return {}


@lru_cache(maxsize=1)
def _common_words() -> frozenset[str]:
    try:
        import importlib.util
        from pathlib import Path

        spec = importlib.util.find_spec("misaki")
        return frozenset(k for name in ("us_gold.json", "us_silver.json")
                         for k in json.loads((Path(spec.origin).parent / "data" / name).read_text(encoding="utf-8")) if k.islower())
    except Exception:  # noqa: BLE001 - optional dependency
        return frozenset()


def candidates(texts: Iterable[str], hindi_only: bool = True, listed: bool = False) -> list[str]:
    """Capitalised non-English Latin words, first-seen order: inside Hindi
    sentences (for the Hindi voice), or anywhere (for the English voice).
    ``listed``: only the names the English dictionary has too (``listed_name``)."""
    english = english_words()
    if not english:
        return []
    seen: dict[str, None] = {}
    for text in texts:
        for sentence in _SENTENCE.findall(text or ""):
            if hindi_only and not _DEVANAGARI.search(sentence):
                continue
            for m in _WORD.finditer(sentence):
                w = m.group(1)
                head, _, tail = w.partition("-")
                if tail.lower() in _HONORIFIC:
                    w = head
                known = w.lower() in english or w.replace("-", "").lower() in english
                if known != listed or listed and not listed_name(w):
                    continue
                seen.setdefault(w, None)
    return list(seen)


_MID_VOWEL = re.compile(r"(?<=\S)[\u0904-\u0914]")  # a vowel LETTER inside a word
_KO_ONLY = re.compile(r"eo|eu|ae|oo|wo")


def _readings(word: str) -> dict[str, str]:
    """Plausible readings per system for a word whose language is not known.
    A Japanese/Korean reading that needs a separate vowel letter inside the
    word ("Tanaka" as Korean = तानआकआ) means that system does not fit it."""
    from .translit import to_devanagari

    out = {}
    for l in ("ja", "zh", "ko"):
        d = to_devanagari(word, l)
        if d and not (l in ("ja", "ko") and _MID_VOWEL.search(d)):
            out[l] = d
    return out


def _decisive(word: str, readings: dict[str, str]) -> str | None:
    if len(readings) == 1:
        return next(iter(readings))
    if "ko" in readings and _KO_ONLY.search(word.lower()):
        return "ko"
    return None


def choose_systems(words: list[str], also: list[str], source_lang: str | None) -> dict[str, str]:
    """name -> ja / ko / zh, the system it is said with. ``also``: names the
    English dictionary has too; they never decide a language."""
    from .translit import to_devanagari

    lang = _LANGS.get((source_lang or "").lower())
    chosen: dict[str, str] = {}
    chapter = lang
    if lang:
        for w in words:
            fits = _readings(w)
            # A Japanese name in a Korean chapter ("Tanaka" read as Korean: तानआकआ).
            if to_devanagari(w, lang):
                chosen[w] = "ja" if lang == "ko" and lang not in fits and "ja" in fits else lang
    else:
        # Unknown source language (e.g. the website tagged the page "en", or an
        # English edition): names that clearly belong to one system decide the
        # chapter's system, so its names are said consistently; unclear names
        # follow it, or are left alone.
        readings = {w: _readings(w) for w in words}
        # ("Mio", "Kaidou", "Tomoe": Japanese spells them too, so alone they decide nothing.)
        decided = {w: d for w in words if (d := _decisive(w, readings[w])) and (d == "ja" or not to_devanagari(w, "ja"))}
        votes: dict[str, int] = {}
        for d in decided.values():
            votes[d] = votes.get(d, 0) + 1
        chapter = max(votes, key=lambda k: votes[k]) if votes else None
        for w in words:
            if chapter and (chapter in readings[w] or chapter == "ja" and to_devanagari(w, "ja")):
                chosen[w] = chapter
            elif w in decided:
                chosen[w] = decided[w]
    if chapter in ("ja", "ko"):
        chosen.update({w: chapter for w in also if chapter in _readings(w)})
    return chosen


def auto_entries(texts: Iterable[str], source_lang: str | None, voice: str = "hi") -> list[dict[str, str]]:
    """Pronunciation entries {term, say_as, scope: "auto", source_language}."""
    from .translit import to_devanagari, to_english

    conv = to_english if voice == "en" else to_devanagari
    words = candidates(texts, hindi_only=voice != "en")
    # "Nagano" is in the English dictionary as well: for the Hindi voice it is said the
    # Japanese way when the chapter is Japanese. Such a name never decides the language.
    also = candidates(texts, listed=True) if voice == "hi" else []
    chosen = choose_systems(words, also, source_lang)
    out = []
    for w in [*words, *also]:
        if w not in chosen:
            continue
        said = conv(w, chosen[w])
        if said and said != w:
            out.append({"term": w, "say_as": said, "scope": "auto", "source_language": chosen[w]})
    return out
