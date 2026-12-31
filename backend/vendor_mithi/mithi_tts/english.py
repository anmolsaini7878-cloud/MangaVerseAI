"""MangaVerseAI (25 Dec 2026): how English words are pronounced, without spaCy.

Why this exists. misaki's English G2P needs spaCy, and on PCs with Windows Smart App
Control spaCy's DLLs are blocked. The front end then fell back - silently - to bare
espeak-ng for EVERY English word. espeak guesses the stress of words it does not know
and writes the American flap for t/d ("Protagonist" -> pɹˈOɾɐɡənˌɪst), which the Hindi
voices say as र: "pro-ra-ganist". The pronunciation dictionary itself (installed with
misaki, plain JSON) was never opened.

Here the dictionary comes first, for every English word of every text:

    word -> dictionary (us_gold, us_silver) -> the same word without its ending
         -> two joined dictionary words -> espeak-ng, with the flap repaired

and one accent step per narration voice:

    English text   the dictionary's own American forms (what misaki gives the model);
    Hindi text     the way Hindi speakers say English words: t/d as ट/ड, every r said,
                   ए/ओ/ऑ for the vowels - in the SAME phoneme inventory espeak-ng's
                   Hindi uses for सिस्टम / डॉक्टर, so both spellings sound alike.

An English word that a narration spells in Devanagari ("प्रोटैगनिस्ट") is recognised by
its sounds and gets the same pronunciation (``devanagari_word``), because espeak-ng's
Hindi rules drop its vowels ("प्रोटैग्निस्ट"). Only long words that match a dictionary
word closely; everything else is read as Hindi, as before.

Nothing here changes any text: only phonemes are produced.
"""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

VERSION = "en-lexicon-2"

_V = "aeiouæɑɐɒɔəɛɜɪʊʌAIOQWYᵊᵻ"
_T_D = re.compile(r"tt|dd|[td]")
_STRESS = "ˈˌ"
_VOWEL = re.compile(f"[{_V}]")


@lru_cache(maxsize=1)
def _data() -> dict[str, dict]:
    """The pronunciation dictionaries installed with misaki ({} when absent)."""
    import importlib.util

    spec = importlib.util.find_spec("misaki")
    if not spec or not spec.origin:
        return {}
    out = {}
    for name in ("us_gold", "us_silver", "gb_gold", "gb_silver"):
        try:
            out[name] = json.loads((Path(spec.origin).parent / "data" / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            out[name] = {}
    return out


def available() -> bool:
    return bool(_data().get("us_gold"))


def _pick(entry, tag: str | None) -> str | None:
    if isinstance(entry, dict):
        return (entry.get(tag) if tag else None) or entry.get("DEFAULT")
    return entry or None


def _find(word: str, accent: str, tag: str | None = None) -> str | None:
    d = _data()
    for name in (f"{accent}_gold", f"{accent}_silver"):
        for w in dict.fromkeys((word, word.lower(), word.capitalize())):
            hit = _pick(d.get(name, {}).get(w), tag)
            if hit:
                return hit
    return None


# ---------------------------------------------------------------- endings
def _s(ps: str) -> str:
    if ps[-1] in "ptkfθ":
        return ps + "s"
    return ps + ("ᵻz" if ps[-1] in "szʃʒʧʤ" else "z")


def _ed(ps: str) -> str:
    if ps[-1] in "pkfθʃsʧ":
        return ps + "t"
    return ps + ("ᵻd" if ps[-1] in "td" else "d")


def _stems(w: str):
    """(stem, how the ending is said) for a word the dictionary has not got."""
    if len(w) > 3 and w.endswith("'s"):
        yield w[:-2], _s
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "'s")):
        yield w[:-1], _s
        if w.endswith("ies"):
            yield w[:-3] + "y", _s
        if w.endswith("es"):
            yield w[:-2], _s
    for end, say in (("ed", _ed), ("ing", lambda p: p + "ɪŋ"), ("er", lambda p: p + "əɹ"), ("ers", lambda p: p + "əɹz")):
        if len(w) > len(end) + 2 and w.endswith(end):
            stem = w[: -len(end)]
            yield stem + "e", say
            yield stem, say
            if len(stem) > 2 and stem[-1] == stem[-2]:
                yield stem[:-1], say
            if end == "ed" and stem.endswith("i"):
                yield stem[:-1] + "y", say
    for end, ps in (("ly", "li"), ("ness", "nəs"), ("less", "ləs"), ("ful", "fəl"), ("ish", "ɪʃ")):
        if len(w) > len(end) + 2 and w.endswith(end):
            yield w[: -len(end)], lambda p, ps=ps: p + ps


def _joined(w: str, accent: str) -> str | None:
    """Two dictionary words written as one ("shadowblade"): both at least four letters."""
    for k in range(len(w) - 4, 3, -1):
        a, b = _find(w[:k], accent), _find(w[k:], accent)
        if a and b:
            return a + b.replace("ˈ", "ˌ")
    return None


def lookup(word: str, accent: str = "us", tag: str | None = None) -> str | None:
    """The dictionary's pronunciation, also for inflected and joined words."""
    w = word.replace("’", "'").strip("'")
    if not w:
        return None
    hit = _find(w, accent, tag)
    if hit:
        return hit
    low = w.lower()
    for stem, say in _stems(low):
        ps = _find(stem, accent, tag)
        if ps:
            return say(ps)
    return _joined(low, accent) if len(low) >= 8 else None


# ---------------------------------------------------------------- which reading
_NOUN_AFTER = set("the a an this that these those my your his her its our their no any some every".split())
_VERB_AFTER = set("to will would can could shall should may might must let's i you we they don't doesn't didn't won't can't".split())
_PAST_AFTER = set("was were is are been be being has have had having got".split())
_WEAK = {"a": "ɐ", "an": "ɐn", "i": "ˌI"}


def _tag(prev: str) -> str | None:
    p = prev.lower()
    return "NOUN" if p in _NOUN_AFTER else "VERB" if p in _VERB_AFTER else "VBN" if p in _PAST_AFTER else None


# ---------------------------------------------------------------- flap
def _real_td(ps: str, word: str, other: str | None) -> str:
    """The t or d behind an American flap/glottal stop: from the British entry of the
    same word, else from the spelling."""
    if not re.search("[ɾʔT]", ps):
        return ps
    here = re.findall(r"[tdɾʔT]", ps)
    there = re.findall(r"[td]", other or "")
    if len(there) != len(here):
        there = [m[0] for m in _T_D.findall(re.sub(r"th", "", word.lower()))]
    if len(there) != len(here):
        only_d = "d" in word.lower() and "t" not in word.lower()
        there = [c if c in "td" else "d" if only_d else "t" for c in here]
    it = iter(there)
    return re.sub(r"[tdɾʔT]", lambda m: (lambda c: c if m.group() not in "td" else m.group())(next(it)), ps)


# ---------------------------------------------------------------- Hindi speakers' English
_HI = (("ɚ", "əɹ"), ("ɝ", "ɜɹ"), ("ᵊ", "ə"), ("ᵻ", "ɪ"), ("ɐ", "ə"),
       ("ʧ", "c"), ("ʤ", "ɟ"), ("t", "ʈ"), ("d", "ɖ"), ("θ", "tʰ"), ("ð", "d"), ("w", "ʋ"), ("v", "ʋ"),
       ("O", "oː"), ("Q", "oː"), ("A", "eː"), ("æ", "ɛː"), ("ɜ", "ə"), ("i", "iː"), ("u", "uː"))


def _as_written(ps: str, word: str) -> str:
    """Weak American vowels Hindi speakers say as they are written (and as
    Devanagari spells them): कॉन्फिडेंट / डिपार्टमेंट / साइलेंस, प्रोफ़ेसर / प्रोसेस, डिफ़िकल्ट / पॉसिबल.
    60 clips with a local recogniser, both voices: 22 understood before, 28 after."""
    if re.search(r"en(?:ts?|ce|ces|cy|tly)$", word):
        ps = re.sub(rf"(?<=[^{_V}{_STRESS}])[əᵊ](?=n(?:ts?|s|sᵻz|si|tli)$)", "ɛ", ps)
    if word.startswith("pro"):
        ps = re.sub(r"^pɹə", "pɹO", ps)
    written, heard = re.findall(r"[aeiouy]+", re.sub(r"(?<=[^aeiou])e$", "", word)), _VOWEL.findall(ps)
    if word.endswith("le") and len(heard) == len(written) + 1:
        written.append("e")
    if len(written) == len(heard):
        it = iter(written)
        first = heard and _VOWEL.search(ps).start()

        def as_i(m: "re.Match[str]") -> str:
            spelled = next(it)
            weak = m.group() in "əᵊᵻ" and ps[max(0, m.start() - 1):m.start()] not in tuple(_STRESS)
            begins = m.start() == first and len(heard) > 1 and spelled == "e"     # डिपार्टमेंट, इवेंट, इमरजेंसी
            return "ɪ" if weak and (spelled == "i" or begins and ps[m.end():m.end() + 1] != "ɹ") else m.group()
        ps = _VOWEL.sub(as_i, ps)
    return ps


def _hindi_accent(ps: str, other: str | None, word: str = "") -> str:
    """American dictionary phonemes -> as said inside a Hindi sentence."""
    ps = ps.replace("ː", "")
    # Indian English is taught from British, so the British entry decides where the two differ:
    # प्रोटैगनिस्ट (not प्र॰), कॉन्फिडेंट (फि, but only for a written i: सिस्टम), डॉक्टर / फ़ादर, क्लास / मास्टर.
    here, there = _VOWEL.findall(ps), _VOWEL.findall(other or "")
    gb = iter(there if len(here) == len(there) else [""] * len(here))
    letters = word.lower()

    def said(m: "re.Match[str]") -> str:
        v, g = m.group(), next(gb)
        if v == "ə" and (g == "Q" or g == "ɪ" and "i" in letters):
            return g
        if v == "æ" and g == "ɑ":
            return "aː"
        if v == "ɑ":
            return "ɔ" if g in ("ɒ", "Q") or not g and "o" in letters and ps[m.end():m.end() + 1] != "ɹ" else "aː"
        return v

    ps = _as_written(_VOWEL.sub(said, ps), letters)
    for x, y in _HI:
        ps = ps.replace(x, y)
    # An r is always said (वर्ल्ड, ऑफ़िसर), as the Hindi r.
    ps = ps.replace("ɹ", "ɾ")
    return re.sub("ː+", "ː", ps)


# ---------------------------------------------------------------- one word
def _by_rule(word: str, espeak) -> str:
    ps = (espeak(word)[0] or "").strip().replace("ɚɹ", "ɚ").replace("ɝɹ", "ɝ").replace("ɜː", "ɝ")
    return ps.replace("ɚ", "əɹ").replace("ɝ", "ɜɹ").replace(" ", "")


# ---------------------------------------------------------------- romanised names
# "Makoto", "Takeshi", "Minami" are in no English dictionary, and espeak guesses them by
# English spelling: "mack-OH-ro", "TAKE-shee", "min-AM-ee" (30 Dec). A word that
# reads completely as such syllables is said with their plain vowels. The dictionary
# always comes first, so no English word it knows changes.
ROMAJI_VERSION = "romaji-1"
_MORA = re.compile(r"(ch|sh|ts|[kgnhbpmr]y|[kgsztdjnhbpmrfwy]|)([aiueo])([aiueo]?)(n(?![aiueoy]))?")
_ON = {"ch": "ʧ", "sh": "ʃ", "j": "ʤ", "g": "ɡ", "r": "ɹ", "y": "j"}
_ON_HI = {"ch": "c", "sh": "ʃ", "j": "ɟ", "g": "ɡ", "r": "ɾ", "y": "j", "w": "ʋ"}
_TWO = {"ai": "I", "ei": "A", "au": "W", "ou": "O", "oo": "O", "uu": "u", "ii": "i", "aa": "ɑ"}


def _syllables(word: str) -> list[tuple[str, str, bool]] | None:
    """(consonants, vowels, closed by n), or None when the word is not made of them."""
    w = word.lower().replace("'", "").replace("’", "").replace("-", "")
    # The respellings of long vowels and the final e (backend/translit.py): Ryooji, Kyohko, Junpay, Sasukeh.
    w = w.replace("oo", "uu").replace("ee", "ii")
    w = re.sub(r"ay(?=[^aiueo]|$)", "ei", w)
    w = re.sub(r"(?<=[ao])h(?=[^aiueoy]|$)|(?<=e)h$|(?<=e)h(?=[^aiueoy])", "", w)
    w = re.sub(r"([kstp])\1|t(?=ch)", lambda m: m.group(1) or "", w)
    out, at = [], 0
    while at < len(w):
        m = _MORA.match(w, at)
        if not m:
            return None
        on, v, second, n = m.groups()
        if second and v + second not in _TWO:      # "Kaede": a, e are two syllables
            second, n = "", None
        end = m.end() if n or second == m.group(3) else m.start(3)
        out.append((on, v + second, bool(n)))
        at = end
    return out


@lru_cache(maxsize=20000)
def romaji_word(word: str, hindi: bool = False) -> str | None:
    """Phonemes of a romanised name, or None: English spelling rules decide."""
    bare = re.sub(r"['’]s$", "", word)
    if bare != word:
        ps = romaji_word(bare, hindi)
        return _s(ps) if ps else None
    # "API", "UI" are letters; "goPage" is no name.
    if not (word.islower() or word[1:].islower() or word.isupper() and len(word) > 3):
        return None
    sy = _syllables(word)
    # One syllable, or two that end in e ("Kane", "Rune"), can be an English name;
    # a word without a capital needs three, and no final e ("denoise").
    if not sy or len(sy) < (2 if word[:1].isupper() else 3) or word.lower().endswith("e") and (len(sy) == 2 or word.islower()):
        return None
    out = []
    for i, (on, v, n) in enumerate(sy):
        last = i == len(sy) - 1
        head = "".join((_ON_HI if hindi else _ON).get(c, c) for c in ([on] if on in ("ch", "sh") else on))
        if hindi:
            long = last or len(v) > 1
            say = {"a": "aː", "e": "eː", "o": "oː", "i": "iː" if long else "ɪ", "u": "uː" if long else "ʊ"}[v[0]]
            say = {"ai": "ɛː", "ei": "eː", "au": "ɔː"}.get(v, say)
        else:
            say = _TWO.get(v) or {"a": "ɑ", "e": "A" if last and not n else "ɛ"}.get(v, "O" if v == "o" else v)
        stress = "ˈ" if i == len(sy) - 2 else "ˌ" if i == 0 and len(sy) > 3 else ""
        out.append(head + stress + say + ("n" if n else ""))
    return "".join(out)


def has_romaji(text: str) -> bool:
    """Whether the rule above changes how something in this text is said."""
    return any(romaji_word(w) and not _dictionary_word(w, None) for w in re.findall(r"[A-Za-z]+(?:['’][A-Za-z]+)*", text))


@lru_cache(maxsize=20000)
def _dictionary_word(word: str, tag: str | None) -> tuple[str, str | None] | None:
    ps = lookup(word, "us", tag)
    return (ps, lookup(word, "gb", tag)) if ps else None


def say_word(word: str, espeak, hindi: bool, tag: str | None = None) -> str:
    """One Latin word -> phonemes without a space (one group per written word)."""
    capitals = len(word) > 1 and word.isupper()
    # Letters that are spelled (HP, NPC): espeak names them; a word in capitals is a word.
    hit = None if capitals and not re.search(r"[AEIOUY]", word) else _dictionary_word(word, tag)
    name = None if hit else romaji_word(word, hindi)
    if name:
        return name
    ps, other = hit if hit else (_by_rule(word, espeak), None)
    if hindi:
        return _hindi_accent(_real_td(ps, word, other), other, word)
    # An "o" that American speech swallows before the stress ("pruh-TAG-onist"): these voices
    # lose the syllable (8 clips with a local recogniser: 3 understood, 6 with the full o).
    # Said in full where the British entry has it; both are correct English.
    here, there = _VOWEL.findall(ps), _VOWEL.findall(other or "")
    if len(here) == len(there) and here and here[0] == "ə" and there[0] == "Q":
        ps = ps.replace("ə", "ˌO", 1)
    # What misaki hands this model version for the flap and the glottal stop.
    return ps.replace("ɾ", "T").replace("ʔ", "t")


def say_run(run: str, espeak, hindi: bool) -> str:
    """Several Latin words. The n-th group stays the n-th word."""
    words, out = run.split(), []
    for i, w in enumerate(words):
        low = w.lower()
        after = words[i + 1].lower() if i + 1 < len(words) else ""
        if not hindi and low == "the":
            out.append("ði" if after[:1] in tuple("aeiou") else "ðə")
        elif not hindi and low == "to" and after:
            out.append("tʊ" if after[:1] in tuple("aeiou") else "tə")
        elif not hindi and low in _WEAK and (low != "a" or after) and (low == "i" or w.islower() or i == 0):
            out.append(_WEAK[low])
        else:
            out.append(say_word(w, espeak, hindi, _tag(words[i - 1]) if i else None))
    return " ".join(x for x in out if x)


# ---------------------------------------------------------------- English words spelled in Devanagari
# Consonant classes both spellings share. English t/d are ट/ड in Devanagari and th is थ/द;
# त and the aspirates (भ, ध, ठ ...) are never used for English, so such a word is Hindi.
_DEV_C = {"क": "k", "ग": "g", "ङ": "n", "च": "c", "ज": "j", "ट": "t", "ड": "d", "थ": "T", "द": "T", "न": "n", "प": "p", "फ": "f", "ब": "b",
          "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v", "श": "S", "स": "s", "ह": "h", "ञ": "n"}
_HINDI_ONLY = re.compile("[खघछझठढणतधभषळृऋ]")
_ENGLISH_SIGN = re.compile("[टडॉॅऑऍ]")
_DEV_V = {"ा": "a", "ि": "i", "ी": "i", "ु": "u", "ू": "u", "े": "e", "ै": "E", "ो": "o", "ौ": "O", "ॉ": "O", "ॅ": "E", "ृ": "ri",
          "अ": "x", "आ": "a", "इ": "i", "ई": "i", "उ": "u", "ऊ": "u", "ए": "e", "ऐ": "E", "ओ": "o", "औ": "O", "ऑ": "O", "ऍ": "E"}
_EN = {"ɹ": "r", "ɾ": "t", "ʔ": "t", "ʃ": "S", "ʒ": "z", "ʤ": "j", "ʧ": "c", "θ": "T", "ð": "T", "ŋ": "n", "w": "v", "ɡ": "g", "j": "y",
       "I": "ai", "O": "o", "A": "e", "W": "au", "Y": "Oi", "ɪ": "i", "ᵻ": "i", "ʊ": "u", "ɑ": "a", "ɔ": "O", "æ": "E", "ɛ": "e",
       "ə": "x", "ᵊ": "x", "ʌ": "x", "ɜ": "x", "ɐ": "x"}
_KEY_V = re.compile("[aiueEoOx]")
_NEAR = {frozenset(p) for p in ("xa", "xe", "xi", "xu", "xo", "xO", "xE", "eE", "aO", "ie", "oO", "uo", "aE", "ao")}
_LOOSE = str.maketrans("zSf", "jsp")          # ज for z, स for sh and फ for p are common spellings
MIN_CONSONANTS = 5
MAX_DISTANCE = 1.0                            # with a letter only English words need (ट, ड, ऑ)
MAX_DISTANCE_PLAIN = 0.4                      # without one: practically the same sounds


def _dev_key(word: str) -> str:
    w = unicodedata.normalize("NFD", word).replace("ज़", "Z").replace("़", "")
    out = []
    for i, ch in enumerate(w):
        nxt = w[i + 1:i + 2]
        if ch in _DEV_C or ch == "Z":
            out.append("z" if ch == "Z" else _DEV_C[ch])
            if nxt and nxt != "्" and (nxt not in _DEV_V or nxt in "अआइईउऊएऐओऔऑऍ"):
                out.append("x")
        elif ch in _DEV_V:
            out.append(_DEV_V[ch])
        elif ch in "ंँ":
            out.append("n")
    return "".join(out)


def _consonants(key: str) -> str:
    return _KEY_V.sub("", key).translate(_LOOSE)


@lru_cache(maxsize=1)
def _by_sound() -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {}
    for w, entry in _data().get("us_gold", {}).items():
        if len(w) < 6 or not (w.isascii() and w.isalpha() and w.islower()):
            continue
        ps = _pick(entry, None)
        if not ps:
            continue
        key = "".join(_EN.get(c, c) for c in ps if c not in _STRESS)
        cons = _consonants(key)
        if len(cons) >= MIN_CONSONANTS:
            out.setdefault(cons, []).append((w, key))
    return out


def _distance(a: str, b: str) -> float:
    total = sum(0.0 if x == y else 0.9 if "z" in x + y else 0.3 for x, y in zip(_KEY_V.sub("", a), _KEY_V.sub("", b)))
    for x, y in zip(re.split("[^aiueEoOx]", a), re.split("[^aiueEoOx]", b)):
        if x == y:
            continue
        if len(x) == len(y) == 1:
            total += 0.4 if frozenset(x + y) in _NEAR else 1.0
        else:
            total += 0.5 if len(x) + len(y) == 1 else 1.0
    return total


@lru_cache(maxsize=20000)
def devanagari_word(word: str) -> str | None:
    """The English word a Devanagari spelling stands for, or None (read as Hindi)."""
    if len(word) < 6 or _HINDI_ONLY.search(word):
        return None
    if word.endswith("ट्स"):                  # a plural: only as the plural of a word that is found
        one = devanagari_word(word[:-2])
        return one + "s" if one and lookup(one + "s") else None
    key = _dev_key(word)
    cons = _consonants(key)
    if len(cons) < MIN_CONSONANTS:
        return None
    limit = MAX_DISTANCE if _ENGLISH_SIGN.search(word) else MAX_DISTANCE_PLAIN
    if len(cons) >= 7 and limit == MAX_DISTANCE:
        limit += 0.3                          # the longer the word, the less an accident
    best = min(((_distance(key, k), w) for w, k in _by_sound().get(cons, ())), default=None)
    return best[1] if best and best[0] <= limit else None
