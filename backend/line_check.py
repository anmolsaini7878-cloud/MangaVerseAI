"""Is one translated paragraph really a translation? (26 Dec)

One rule for every reader. It looks at the letters, the length and the build of
a paragraph, never at a particular book. Names, titles and labels may stay as
they are (title_lines); a sentence of the story may not.
"""
from __future__ import annotations

import re

from . import story_service as ss
from . import title_lines as tl

_OWN = {"hi": r"[\u0900-\u097F]", "ja": r"[\u3040-\u30FF\u4E00-\u9FFF]", "zh": r"[\u4E00-\u9FFF]", "ko": r"[\uAC00-\uD7A3]"}
_CJK = re.compile(r"[\u3040-\u30FF\u3400-\u9FFF]")
_HANGUL = re.compile(r"[\uAC00-\uD7A3]")
_KANA = re.compile(r"[\u3040-\u30FF]")
_EN = frozenset("the and was were is are he she they his her with of to in that this have had not you what for but my your will would".split())
_ES = frozenset("el la los las un una que de del y en es era está con por para su sus se le lo no como pero más muy al mi tu".split())


def _family(lang: str | None) -> str:
    return (lang or "")[:2].lower()


def _count(text: str) -> int:
    """Words; without spaces between them, two Chinese or Japanese characters."""
    return len([w for w in tl.words(_CJK.sub(" ", text)) if not w.isdigit()]) + len(_CJK.findall(text)) // 2


def _other_latin(text: str, target: str) -> bool:
    """A sentence in English where Spanish was asked for, or the reverse."""
    if target not in ("en", "es"):
        return False
    ws = tl.words(text)
    en, es = sum(w in _EN for w in ws), sum(w in _ES for w in ws)
    mine, other = (en, es) if target == "en" else (es, en)
    return len(ws) >= 5 and other >= 2 and other >= 3 * mine + 2


def _other_cjk(text: str, target: str) -> bool:
    """Japanese where Chinese was asked for, or the reverse. They share most
    characters; only Japanese has kana, and no Japanese sentence is without it."""
    kana, han = len(_KANA.findall(text)), len(re.findall(r"[\u4E00-\u9FFF]", text))
    if target == "zh":
        return kana >= 3 and kana * 10 >= han
    return target == "ja" and not kana and han >= 10


def _story_sentence(text: str, strict: bool) -> bool:
    """A sentence, not a name or a menu entry. ``strict``: the text is known to
    be a story, so a short plain line counts too."""
    ws = tl.words(text)
    caps = not any(c.islower() for c in text)
    plain = [w for w in ws if w not in tl._SMALL] if caps else tl._plain_words(text)  # noqa: SLF001
    said = set(ws) & tl._SPEECH  # noqa: SLF001
    ended = bool(tl._END.search(text)) or any(q in text for q in tl._QUOTES)  # noqa: SLF001
    if strict:
        return len(ws) >= 3 and bool(plain or said)
    if caps:
        return len(ws) >= 3 and ended and bool(said)
    return len(plain) >= 2 and (ended or len(ws) >= 8) or bool(said and plain and ended and len(ws) >= 4)


def title_kept(src: str, out: str, target: str) -> bool:
    """A title that came back as it was, in letters the voice can say."""
    return tl.kept_as_title(src, out) and not ss.foreign_runs(out, target) and not (target == "hi" and _CJK.search(out))


def _too_short(src: str, out: str, target: str) -> bool:
    """Far less text than any translation of this paragraph needs: part of it is
    missing. Wide limits; they differ because scripts differ in letters per word."""
    a, b = sum(c.isalnum() for c in src), sum(c.isalnum() for c in out)
    dense = len(_CJK.findall(src)) * 2 > a
    if dense:
        return target not in ("ja", "zh") and a >= 60 and b < (0.3 if target == "ko" else 0.6) * a or a >= 60 and b < 0.3 * a
    if len(_HANGUL.findall(src)) * 2 > a:
        return a >= 80 and b < (0.2 if target in ("ja", "zh") else 0.5) * a
    return a >= 200 and b < {"ja": 0.12, "zh": 0.1, "ko": 0.15, "hi": 0.25}.get(target, 0.3) * a


def problem(src: str, out: str, target: str, *, title: bool = False, source: str = "", strict: bool = True,
            alone: bool = False) -> str | None:
    """None when the paragraph may be used, else "language" or "incomplete"."""
    target = _family(target)
    if title and title_kept(src, out, target):
        return None
    if ss.foreign_runs(out, target):
        return "language"
    own = _OWN.get(target)
    if own and not re.search(own, out):
        if alone and _count(src) >= 2 or _story_sentence(out, strict):
            return "language"
    if _other_latin(out, target) or _other_cjk(out, target):
        return "language"
    from . import spelled_english, spoken_language

    if target == "hi" and spelled_english.lines_of({"narration": out, "dialogue": [{"text": src, "translation": out}]}):
        return "language"  # English in Hindi letters is no translation
    # Lines of dialogue left as they were between translated words.
    left = spoken_language.foreign_sentences(out, target)
    if left and spoken_language.too_much(out, left):
        return "language"
    if {_family(source), target} == {"en", "es"} and tl.words(src) == tl.words(out) and _story_sentence(out, strict):
        return "language"  # the same Latin letters: only the words can tell
    # Chinese and Japanese share characters: the same line again is no translation.
    if {_family(source), target} == {"zh", "ja"} and tl.words(src) == tl.words(out) and len(_CJK.findall(out)) >= 5 \
            and not (target == "ja" and _KANA.search(out)):
        return "language"
    return "incomplete" if _too_short(src, out, target) else None


def wrong_language(text: str, lang: str) -> bool:
    """A whole narration in another language (letters the voice could read, so
    no foreign run shows it)."""
    lang = _family(lang)
    own = _OWN.get(lang)
    if own:
        return len(tl.words(text)) >= 6 and not re.search(own, text) or _other_cjk(text, lang)
    return _other_latin(text, lang)


def page_left_untranslated(src: str, out: str, target: str, source: str = "") -> bool:
    """For a whole page of text in one piece: a sound word may stay in it, the
    page as a whole may not."""
    lang = _family(target)
    if tl.is_title(src) and tl.kept_as_title(src, out):
        return False
    foreign = sum(len(r) for r in ss.foreign_runs(out, lang))
    if foreign * 2 > sum(c.isalpha() for c in out):
        return True
    from . import spoken_language

    if spoken_language.too_much(out, spoken_language.foreign_sentences(out, lang)):
        return True
    own = _OWN.get(lang)
    if own and not re.search(own, out):
        return _story_sentence(out, True)
    return _other_latin(out, lang) or problem(src, out, lang, source=source) == "language" and not foreign
