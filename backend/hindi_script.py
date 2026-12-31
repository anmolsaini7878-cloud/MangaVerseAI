"""Hindi words spelled in English letters inside Hindi (Hinglish) narration.

The Hindi voices read English letters as English, so "shakal" (शक्ल) or
"ghabraahat" (घबराहट) come out mispronounced. Live replies on 15 Dec had them
(ghabraahat, shakal, maza). Detection only: the spoken text is never changed;
the words are reported in the page's "uncertain" list.

A word is reported when it is lower-case Latin (names are capitalised), at
least 3 letters, and is not an English word: the English list is the
pronunciation lexicon already installed with the Mithi voice (misaki
us_gold + us_silver, ~178k entries), with common English endings removed
before the lookup. If that lexicon is not installed, nothing is reported.
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

_WORD = re.compile(r"(?<![A-Za-z])[a-z][a-z']{2,}(?![A-Za-z])")
_lock = threading.Lock()
_lexicon: set[str] | None = None
_ENDINGS = ("'s", "s", "es", "ed", "d", "ing", "ly", "er", "ers", "est")


def _load() -> set[str]:
    global _lexicon
    with _lock:
        if _lexicon is None:
            words: set[str] = set()
            try:
                import misaki  # noqa: PLC0415 - optional, installed with the Mithi voice

                data = Path(misaki.__file__).parent / "data"
                for name in ("us_gold.json", "us_silver.json"):
                    words |= {k.lower() for k in json.loads((data / name).read_text(encoding="utf-8"))}
            except Exception:  # noqa: BLE001 - no lexicon: detection is simply off
                words = set()
            _lexicon = words
        return _lexicon


def available() -> bool:
    return bool(_load())


def _english(word: str, lex: set[str]) -> bool:
    if word in lex:
        return True
    for end in _ENDINGS:
        if word.endswith(end) and len(word) - len(end) >= 2:
            stem = word[: -len(end)]
            if stem in lex or stem + "e" in lex or (len(stem) > 2 and stem[-1] == stem[-2] and stem[:-1] in lex):
                return True
        if word.endswith("ies") and word[:-3] + "y" in lex:
            return True
    return False


def latin_hindi_words(text: str, names: "list[str] | tuple[str, ...]" = ()) -> list[str]:
    """Lower-case Latin words in ``text`` that are not English (likely Hindi
    written in English letters), in order of appearance, without repeats."""
    lex = _load()
    if not lex or not text:
        return []
    skip = {n.lower() for name in names if isinstance(name, str) for n in re.findall(r"[A-Za-z']+", name)}
    out: list[str] = []
    for w in _WORD.findall(text):
        if w in skip or w in out or _english(w, lex):
            continue
        out.append(w)
    return out
