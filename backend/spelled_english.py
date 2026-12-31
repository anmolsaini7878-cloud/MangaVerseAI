"""English spelled in Devanagari letters ("द मैप इज़ वेट" for "The map is wet."):
31 Dec 2026, real answers of a small model for four of six pictures. Every letter
is Hindi, so the check of the letters was content, but it is no translation and a
listener who has no English understands nothing.

Single English words are how Hindi is spoken ("फ़ोन", "सॉरी", "थैंक यू"). Told apart
by the little words that hold a sentence together, and by the sound of the line
printed on the page.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

_WORD = re.compile(r"[\u0900-\u0963\u0966-\u097F]+")
# English little words as they are spelled in Devanagari; none of them is a Hindi word.
# (Left out for that reason: इस, इन, आई, ही, दे, सो, टू.) The dot under ज़ and फ़ is removed first.
_ENGLISH = frozenset("""द दि यू यूर योर योर्स माय माइन मी वी अवर शी हर्स इट इट्स दैट दिस देट दीज दोज इज वाज वॉज आर वर एम ऍम ऐम बीन हैव हैज हैड
डू डज डिड डोंट कैन कांट कुड विल वुड शुड मस्ट नॉट फॉर फोर ऑफ ऑव एंड ऐंड एण्ड विथ विद फ्रॉम ऐट इनटू इन्टू अबाउट अंडर बिहाइंड देन देयर देअर हियर
व्हाट वॉट व्हाय व्हाई हू व्हेयर व्हेन हाउ अस देम हिम आइम आईम लेट्स बट""".split())
# Little words and verb endings of real Hindi.
_HINDI = frozenset("""है हैं हूँ हूं हो था थी थे का की के को में से पर ने तक भी ही तो और या मगर लेकिन कि जो यह वह ये वे इस उस इन उन मैं हम तुम आप मेरा मेरी मेरे मुझे
तुम्हारा तुम्हारी तुम्हारे तुम्हें हमारा हमारी हमारे हमें उसका उसकी उसके उसे उन्हें इसका इसकी इसके इसे अपना अपनी अपने क्या कौन कब कहाँ क्यों कैसे नहीं मत ना न एक कोई कुछ
गया गई गए रहा रही रहे कर करो करता करती करते किया लिया दिया दो लो जाओ आओ कहता कहती कहते कहा पूछता पूछती पूछा अब फिर यहाँ वहाँ बहुत हाँ जी सब साथ""".split())


def _words(text: str) -> list[str]:
    return [w.replace("\u093c", "").translate({0x095B: "ज", 0x095E: "फ", 0x0958: "क", 0x0959: "ख", 0x095A: "ग"}) for w in _WORD.findall(text or "")]


def _parts(text: str) -> list[str]:
    return [p for p in re.split(r"[.!?।…\"“”\n]+", text or "") if p.strip()]


# "द पर्सन विद ए हैट कहता है": a person called by an English description (31 Dec, real answers).
_CALLED = re.compile(r"(?<![\u0900-\u097F])द(?:\s+[\u0900-\u097F]+){1,4}?\s+(?:विद|विथ|इन\s+(?:ए|द)|इन\s+[\u0900-\u097F]+(?=\s+(?:कह|पूछ|जवाब|बोल|ने)))(?![\u0900-\u097F])")


def _count(text: str) -> tuple[int, int, int]:
    ws = _words(re.sub(r"(?<![\u0900-\u097F])इन(?=\s+द\s)", "इनटू", text or ""))  # "in the", not "these"
    return len(ws), sum(w in _ENGLISH for w in ws), sum(w in _HINDI for w in ws)


def _held_together(part: str) -> bool:
    """A sentence built with English little words."""
    n, en, hi = _count(part)
    return en >= 2 and n >= 4 and en > hi or en >= 4 and en >= hi


_D = {**dict.fromkeys("कखगघक़ख़ग़", "k"), **dict.fromkeys("चछजझशषसज़", "s"), **dict.fromkeys("टठडढतथदधड़ढ़", "t"), **dict.fromkeys("पफबभफ़", "p"),
      **dict.fromkeys("नणङञंँ", "n"), "म": "m", "र": "r", "ल": "l", "व": "p", "ह": ""}
_L = {**dict.fromkeys("kgqc", "k"), **dict.fromkeys("sjzx", "s"), **dict.fromkeys("td", "t"), **dict.fromkeys("pbfvw", "p"), "n": "n", "m": "m", "r": "r", "l": "l"}


def _sound(text: str) -> str:
    """The consonants of a line, roughly as they sound, whatever its letters."""
    low = re.sub(r"[^a-z\u0900-\u097f]", "", re.sub(r"tch|sh|ch", "s", re.sub(r"ph|gh", "p", re.sub(r"ck|ce(?!l)", "k", (text or "").lower()))))
    return re.sub(r"(.)\1+", r"\1", "".join(_D.get(c) or _L.get(c) or "" for c in low))


def _sounds_like(spoken: str, printed: str) -> bool:
    from . import spoken_language as sl

    # Names and titles ("The Evil Butler") are spelled by their sound; sentences are not.
    if re.search(r"[A-Za-z]", spoken) or not _WORD.search(spoken) or not sl._is_sentence(printed, set()):  # noqa: SLF001
        return False
    n, en, hi = _count(spoken)
    a, b = _sound(spoken), _sound(printed)
    return hi * 4 <= n and min(len(a), len(b)) >= 5 and difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.78


def lines_of(data: dict[str, Any]) -> list[str]:
    """What shows that this answer is English in Hindi letters ([]: it is not)."""
    found: list[str] = []
    for d in data.get("dialogue") or []:
        if isinstance(d, dict) and _sounds_like(str(d.get("translation") or ""), str(d.get("text") or "")):
            found.append(str(d["translation"]))
    parts = _parts(str(data.get("narration") or ""))
    called = [p for p in parts if _CALLED.search(p.replace("\u093c", ""))]
    spoken = [p for p in parts if _held_together(p) or p in called]
    # One such sentence alone may be a title or a phrase people say ("द लॉर्ड ऑफ द रिंग्स").
    sure = found or called or len(spoken) >= 2 or any(_count(p)[1] >= 4 for p in spoken)
    return list(dict.fromkeys(found + spoken)) if sure else []


def wrong_line(text: str) -> bool:
    """In an answer where ``lines_of`` found something: must this line be translated?"""
    n, en, hi = _count(text)
    if _CALLED.search((text or "").replace("\u093c", "")):
        return True
    return bool(n) and (en >= max(1, hi) or en >= 2 or hi == 0)
