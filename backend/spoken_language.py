"""Is every spoken line really in the narration language? And if not: the
affected lines alone are translated, in one small request (26 Dec).

Why: a novel page in English came back as "Hindi" with every line of dialogue
still in English and the rest spelled in English letters. Such a page was
either refused as a whole (narration stopped, and Retry gave the same), or, when
a few Hindi sentences stood between the English ones, saved as if it were fine.
Hindi, Japanese, Chinese and Korean narration may hold single words in Latin
letters (names, "plan", "phone"), so the letters alone cannot tell; whole
SENTENCES can.

Nothing here writes a story: a line is replaced only by its own translation,
found by its number. No title, book or name is treated specially.
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from typing import Any

from . import title_lines as tl
from .spoken_text import _index as _letters  # vowel signs count as letters: the end of "हैं" is no gap

_FAMILY = {"hindi": "hi", "hinglish": "hi"}
_OWN = {"hi": r"[\u0900-\u097F]", "ja": r"[\u3040-\u30FF\u4E00-\u9FFF]", "zh": r"[\u4E00-\u9FFF]", "ko": r"[\uAC00-\uD7A3]"}
_OTHER_LETTERS = re.compile(r"[^\W\d_A-Za-z\u00C0-\u024F]")
# Little words that hold an English sentence together; a name, a title or a
# borrowed term ("special effect hero suit") has none or one of them.
_ENGLISH = frozenset("""i me my you your we us our he she it they him her his them their this that these those the is are was were
be been am do does did don't didn't doesn't have has had not no can can't could will won't would should must what who why how where
when if but and or so then to of in on at for with from into as by about there here i'm i'll i've i'd you're he's she's it's we're
they're isn't wasn't let's that's what's""".split())
_VERBAL = frozenset("""i me you we he she it they him them is are was were am do does did don't didn't doesn't have has had not can can't
could will won't would should must what who why how i'm i'll i've i'd you're he's she's it's we're they're isn't wasn't let's that's
what's""".split())
_SPANISH = frozenset("el la los las un una que de del y en es era está con por para su sus se le lo no como pero más muy al mi tu yo él ella qué".split())
# The same for Hindi spelled in English letters ("Shiro kehta hai").
_ROMAN_HINDI = frozenset("""hai hain tha thi ka ki ke ko se ne mein aur kya nahi nahin par pe ye yeh wo woh uska uski uske us ek jo kar karta
karti raha rahi rahe hota hoti kehta kehti kehte bhi hi toh gaya gayi gaye apne apni apna mujhe tum hum main lekin""".split())
_ONLY_HINDI = _ROMAN_HINDI - frozenset("us par pe ye hi main he se ne ki no".split())


def family(lang: str | None) -> str:
    low = (lang or "").lower()
    return _FAMILY.get(low, low[:2])


def _names(names: Any) -> set[str]:
    return {w for n in names or () if isinstance(n, str) for w in tl.words(n)}


_SMALL = {"the", "a", "an", "of", "and", "de", "la", "el", "le", "du", "von", "van", "no", "to", "s"}


def is_description(name: Any) -> bool:
    """"The person in the hat", "blonde girl": English words for what somebody looks like,
    not a name. A name or a title has its capitals ("Keeper of the Lamp")."""
    ws = re.findall(r"[A-Za-z][A-Za-z'’-]*", str(name or ""))
    return len(ws) > 1 and not re.search(r"[^\W\d_A-Za-z\u00C0-\u024F]", str(name)) and any(w.islower() and w not in _SMALL for w in ws)


def _bare(description: str) -> str:
    return re.sub(r"^(?:the|an?)\s+", "", str(description).strip().lower())


def says_description(text: Any, names: Any) -> bool:
    """Is somebody called by an English description here, with or without its "the"?"""
    low = str(text or "").lower()
    return any(re.search(rf"(?<![a-z]){re.escape(_bare(n))}(?![a-z])", low) for n in names or () if is_description(n))


def _latin_runs(text: str) -> list[str]:
    """Stretches of Latin words with no letter of another script between them."""
    out = []
    for part in _OTHER_LETTERS.split(text or ""):
        # vowel signs and digits of other scripts are no part of the stretch
        for run in re.split(r"[\u0900-\u097F\u3040-\u30FF\u4E00-\u9FFF\uAC00-\uD7A3]+", part):
            m = re.search(r"[A-Za-z\u00C0-\u024F].*", run, re.S)
            if m:
                out.append(m.group(0).rstrip(" \t\n\"'“‘«「『([{-–—,:;"))
    return out


def _sentences(run: str) -> list[str]:
    return [s for s in re.split(r"(?<=[.!?…。])[\"'”’)\]]*\s+", run) if s.strip()]


def _is_sentence(run: str, known: set[str]) -> bool:
    ws = [w for w in tl.words(run) if w not in known and not w.isdigit()]
    if sum(w in _ROMAN_HINDI for w in ws) >= 2 and any(w in _ONLY_HINDI for w in ws):
        return True  # also "Tomas kehta hai" on its own
    if len(ws) < 3:
        return False
    if not tl._plain_words(run):  # noqa: SLF001 - "Keeper of the Lamp": a title
        return False
    verbal, small = sum(w in _VERBAL for w in ws), sum(w in _ENGLISH for w in ws)
    if verbal and small >= 2 or verbal and len(ws) >= 4 or small >= 3 and len(ws) >= 5 or len(ws) >= 12:
        return True
    return len(ws) >= 5 and sum(w in _SPANISH for w in ws) >= 3


# "the man in the suit" is no name, although it stands as the speaker: said in English in a
# Hindi story it is English (31 Dec). A title keeps its capitals ("The Man in the High Castle").
_DESCRIBED = re.compile(r"\b(?:(?:[Tt]he|[Aa]n?)\s+)?(?:[A-Za-z][a-z-]*\s+){0,3}(?:man|woman|boy|girl|person|figure|character|lady|guy|child|kid)\s+(?:in|with|wearing|who)\s+[a-z]")


def foreign_sentences(text: str, lang: str | None, names: Any = ()) -> list[str]:
    """Whole sentences in Latin letters inside a narration of another script.
    Each entry stands in ``text`` exactly as given."""
    if family(lang) not in _OWN or not text:
        return []
    known = _names(n for n in names or () if not is_description(n))
    out: list[str] = []
    for run in _latin_runs(text):
        if _is_sentence(run, known) or _DESCRIBED.search(run) or says_description(run, names):
            out.append(run)
        else:
            out += [s for s in _sentences(run) if len(_sentences(run)) > 1 and _is_sentence(s, known)]
    return list(dict.fromkeys(out))


def roman_hindi(text: str, names: Any = ()) -> bool:
    """A line of Hindi spelled in English letters ("Paani bilkul thanda hai."),
    judged by the dictionary: at least two words, and a good part of the line, that are
    not English. A capital inside the line can be a name nobody listed."""
    from . import hindi_script

    lex = hindi_script._load()  # noqa: SLF001
    known = _names(names)
    ws = [w for i, w in enumerate(re.findall(r"[A-Za-z][A-Za-z']*", text or "")) if w.lower() not in known and (i == 0 or w[0].islower())]
    odd = [w for w in ws if len(w) > 1 and not hindi_script._english(w.lower(), lex)]  # noqa: SLF001
    return bool(lex) and len(odd) >= 2 and len(odd) * 5 >= len(ws) * 2


_EAST_ASIAN = ("kana", "han", "hangul")
_ASIDE = re.compile(r"(?<=[^\s\"“”(（])\s*[(（][\u3040-\u30FF\u3400-\u9FFF\uAC00-\uD7A3々・\s]+[)）]")


def unsayable_letters(text: str, lang: str | None) -> bool:
    """A name (or a word) left in the letters of the page, however short: "誠 जवाब देता
    है". A Hindi voice cannot say 誠; it is silent or spells it."""
    from . import story_service as ss

    allowed = ss.NARRATION_SCRIPTS.get(family(lang))
    return bool(allowed) and any(s in _EAST_ASIAN and s not in allowed for s in map(ss._script_of, text or ""))  # noqa: SLF001


def one_script(data: dict[str, Any], lang: str | None) -> None:
    """A single letter of a neighbouring Indian script inside a Hindi word ("\u0906\u0935\u093e\u0a5b", 31 Dec):
    the voice leaves such a letter out. The same letter in Hindi takes its place; a word that is
    written in the other script as a whole is not touched."""
    if family(lang) != "hi":
        return

    def letter(c: str) -> str:
        if not "\u0980" <= c <= "\u0dff":
            return c
        twin = chr(0x0900 + (ord(c) & 0x7F))
        same = unicodedata.name(c, "?").split(" ", 1)[-1] == unicodedata.name(twin, "!").split(" ", 1)[-1]
        return twin if same else c

    def clean(text: Any) -> Any:
        if not isinstance(text, str):
            return text
        return re.sub(r"[\u0900-\u0dff]+", lambda m: "".join(map(letter, m[0]))
                      if re.search(r"[\u0904-\u0939\u0958-\u0961]", m[0]) else m[0], text)

    for key in ("narration", "summary"):
        if key in data:
            data[key] = clean(data[key])
    for rows, keys in ((data.get("dialogue"), ("speaker", "translation")), (data.get("script"), ("speaker", "text"))):
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict):
                row.update({k: clean(row[k]) for k in keys if k in row})


def without_asides(data: dict[str, Any], lang: str | None) -> None:
    """"सैतो (斉藤)": the name is there already, the letters in brackets are not for a voice."""
    def clean(t: str) -> str:
        return _ASIDE.sub(lambda m: "" if unsayable_letters(m.group(0), lang) else m.group(0), t)

    for d in (data, *(p for p in data.get("script") or [] if isinstance(p, dict))):
        for k in ("narration", "text"):
            if isinstance(d.get(k), str):
                d[k] = clean(d[k])


def left_as_printed(data: dict[str, Any], lang: str | None, names: Any = ()) -> list[str]:
    """Spoken lines that only repeat the page's own words in Latin letters
    ("Follow the fox." in Hindi narration): too short to be told as sentences by
    their build, but the page itself shows that they were not translated. One word
    ("Okay!") and the sounds may stay."""
    own = _OWN.get(family(lang))
    if not own:
        return []
    known = _names(names)
    printed = {_letters(str(d.get("text") or ""))[0] for d in data.get("dialogue") or []
               if isinstance(d, dict) and str(d.get("type") or "").lower() not in ("sfx", "sound", "sign", "title")}
    out = []
    for p in data.get("script") or []:
        t = p.get("text") if isinstance(p, dict) else None
        if not isinstance(t, str) or p.get("kind") != "dialogue" or re.search(own, t) or _letters(t)[0] not in printed:
            continue
        if len([w for w in tl.words(t) if w not in known and not w.isdigit()]) >= 2 and not tl.is_title(t):
            out.append(t)
    return out


def name_once(data: dict[str, Any], names: Any = ()) -> None:
    """The storyteller's "Tomoe Tomoe says": the name is said once. A name called
    twice by somebody on the page stays."""
    lines = " ".join(str(d.get(k) or "") for d in data.get("dialogue") or [] if isinstance(d, dict) for k in ("text", "translation"))
    for n in {str(n).strip() for n in names if n and len(str(n).strip()) > 1}:
        twice = re.compile(rf"(?<!\w)({re.escape(n)})\s+{re.escape(n)}(?!\w)")
        if twice.search(lines):
            continue
        if isinstance(data.get("narration"), str):
            data["narration"] = twice.sub(r"\1", data["narration"])
        for p in data.get("script") or []:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                p["text"] = twice.sub(r"\1", p["text"])


def too_much(text: str, found: list[str]) -> bool:
    """So much of the narration is in another language that it cannot be kept."""
    letters = sum(c.isalpha() for c in text or "")
    return sum(c.isalpha() for f in found for c in f) * 5 > letters


def usable_summary(item: dict[str, Any] | None, summary: str, lang: str | None) -> str:
    """The line carried into the next pages. A summary in the wrong language is
    an example the model follows, so the page's own checked narration stands in
    for it: the same facts, in the right language."""
    def fine(t: str) -> bool:
        from . import story_service as ss

        own = _OWN.get(family(lang))
        return bool(t) and not ss.foreign_runs(t, family(lang)) and not foreign_sentences(t, lang) \
            and (not own or bool(re.search(own, t)))

    if not summary or fine(summary):
        return summary
    told = str((item or {}).get("narration") or (item or {}).get("text") or "")
    good = [s for s in re.findall(r"[^.!?।。！？]+[.!?।。！？]+[\"”’」』]?", told) if fine(s.strip())]
    return " ".join(s.strip() for s in good[-2:])[-300:]


# ------------------------------------------------------------------ repair
_OPEN, _CLOSE = " \t\n\"'“‘«「『(.…", " \t\n\"'”’»」』)"
_ENDS = ".!?…,;:。！？、।"


_SAID_BY = re.compile(r"^[^\"“”:：]{1,60}[:：]\s*(?=[\"“‘])")


def _core(text: str) -> tuple[int, int]:
    """Where the words stand, without the quotation marks around them."""
    a, b = 0, len(text)
    while a < b and text[a] in _OPEN:
        a += 1
    while b > a and text[b - 1] in _CLOSE:
        b -= 1
    return a, b


class Repair:
    """The lines of ONE answer that must be translated, and their places in it."""

    def __init__(self, data: dict[str, Any], lang: str, names: Any = ()) -> None:
        self.data, self.lang, self.names = data, lang, [n for n in names if n]
        from . import spelled_english

        self.spelled = family(lang) == "hi" and bool(spelled_english.lines_of(data))  # English in Hindi letters
        self.lines: list[dict[str, Any]] = []   # what is sent, in the order of the page
        self._by: dict[str, dict[str, Any]] = {}
        self._cut()

    def _wrong(self, text: str) -> bool:
        from . import story_service as ss

        if ss.foreign_runs(text, family(self.lang), self.names) or foreign_sentences(text, self.lang, self.names):
            return True
        if family(self.lang) == "hi" and roman_hindi(text, self.names) or unsayable_letters(text, self.lang):
            return True
        if self.spelled:
            from . import spelled_english

            if spelled_english.wrong_line(text):
                return True
        own = _OWN.get(family(self.lang))
        known = _names(self.names)
        ws = [w for w in tl.words(text) if w not in known and not w.isdigit()]
        return bool(own and ws and not re.search(own, text))

    def _line(self, text: str, who: str | None = None) -> dict[str, Any] | None:
        a, b = _core(text)
        key = _letters(text[a:b])[0]
        if not key:
            return None
        got = self._by.get(key)
        if got is None:
            got = self._by[key] = {"text": text[a:b], "who": who, "wrong": self._wrong(text[a:b]), "new": None}
            self.lines.append(got)
        got["who"] = got["who"] or who
        return got

    def _cut(self) -> None:
        """The narration as a row of pieces: the parts of the script where they
        stand in it, and the storyteller's words between them."""
        told = str(self.data.get("narration") or "")
        flat, at = _letters(told)
        self.pieces: list[tuple[int, int, dict[str, Any]]] = []
        self.parts: list[tuple[dict[str, Any], dict[str, Any]]] = []
        k = done = 0

        def between(end: int) -> None:
            nonlocal done
            a, b = _core(told[done:end])
            if any(c.isalpha() for c in told[done + a:done + b]):
                line = self._line(told[done + a:done + b])
                if line:
                    self.pieces.append((done + a, done + b, line))
            done = end

        for part in self.data.get("script") or []:
            if not isinstance(part, dict) or not isinstance(part.get("text"), str):
                continue
            key = _letters(part["text"])[0]
            hit = flat.find(key, k) if key else -1
            if hit >= 0:
                a, b = at[hit], at[hit + len(key) - 1] + 1
                while b < len(told) and told[b] in _ENDS:
                    b += 1
                between(a)
                line = self._line(part["text"], part.get("speaker"))
                self.pieces.append((a, b, line))
                k, done = hit + len(key), b
            else:
                line = self._line(part["text"], part.get("speaker"))
            if line:
                self.parts.append((part, line))
        between(len(told))
        self.told = told
        self.marks: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for d in self.data.get("dialogue") or []:
            if isinstance(d, dict) and str(d.get("translation") or "").strip() and (
                    d.get("from_page") or self._wrong(str(d["translation"]))):
                line = self._line(str(d["translation"]), d.get("speaker"))
                if line:
                    self.marks.append((d, line))
        self.summary = self._line(str(self.data.get("summary") or ""))
        # How somebody is called goes to the next pages' notes and would come back in English from there.
        who = self.data.get("who") if isinstance(self.data.get("who"), dict) else {}
        looks = [*(p.get("said") for p in self.data.get("people") or [] if isinstance(p, dict) and p.get("said_from_look")), *who.values(), *(d.get("speaker") for k in ("dialogue", "script") for d in self.data.get(k) or [] if isinstance(d, dict)),
                 *(c.get("who") for c in self.data.get("cast") or [] if isinstance(c, dict))]
        self.looks: list[tuple[str, dict[str, Any]]] = []
        if family(self.lang) in _OWN:
            for name in dict.fromkeys(str(x).strip() for x in looks if isinstance(x, str) and is_description(x)):
                line = self._line(name)
                if line:
                    line["wrong"] = line["look"] = True
                    self.looks.append((name, line))

    @property
    def wanted(self) -> list[dict[str, Any]]:
        return [x for x in self.lines if x["wrong"]]

    def take(self, line: dict[str, Any], text: Any) -> bool:
        """One translated line, used only when it really is one."""
        from . import line_check, story_service as ss

        if not isinstance(text, str) or not text.strip():
            return False
        text = text.strip()
        if not _SAID_BY.match(line["text"]):
            text = _SAID_BY.sub("", text)  # the speaker's name put in front once more
        a, b = _core(text)
        new = text[a:b]
        fam = family(self.lang)
        if (not any(c.isalpha() for c in new) or ss.foreign_runs(new, fam, self.names)
                or foreign_sentences(new, self.lang, self.names) or line_check._other_latin(new, fam)  # noqa: SLF001
                or line_check._too_short(line["text"], new, fam)):  # noqa: SLF001
            return False
        if len(new) > 60 + 6 * len(line["text"]):
            return False  # far more than was there: something was added
        if self.spelled:
            from . import spelled_english

            if spelled_english.lines_of({"narration": new, "dialogue": [{"text": line["text"], "translation": new}]}):
                return False  # English in Hindi letters once more
        if fam == "hi" and roman_hindi(new, self.names):
            line["spare"] = new  # better than nothing, but the voice reads it as English: asked once more
            return False
        if unsayable_letters(new, self.lang):
            line["nearly"] = new  # used, but not worth another request
            return False
        line["new"] = new
        return True

    def drop_untranslated(self) -> None:
        """A sentence of the page that could not be translated is reported, not spoken."""
        lost = [d for d, line in self.marks if d.get("from_page") and line["wrong"] and not line["new"]]
        if lost:
            self.data["dialogue"] = [d for d in self.data["dialogue"] if not any(d is x for x in lost)]
            unc = self.data.get("uncertain") if isinstance(self.data.get("uncertain"), list) else []
            self.data["uncertain"] = [*unc, *(f"Not told (missing in Gemini's answer): {d['text'][:200]}" for d in lost[:8])]

    def put_back(self) -> int:
        """Write the translated lines into the answer; returns how many are still wrong."""
        out, last, before = [], 0, ""
        for line in self.wanted:
            line["new"] = line["new"] or line.get("spare") or line.get("nearly")
        for a, b, line in self.pieces:
            if line["new"] and line["who"]:
                line["new"] = _without_said_by(line["new"], line["text"], before)
            before = line["new"] or self.told[a:b]
            out += [self.told[last:a], line["new"] or self.told[a:b]]
            last = b
        self.data["narration"] = "".join([*out, self.told[last:]]).strip()
        for part, line in self.parts:
            if line["new"]:
                a, b = _core(part["text"])
                part["text"] = part["text"][:a] + line["new"] + part["text"][b:]
        for d, line in self.marks:
            if line["new"]:
                d["translation"] = line["new"]
        if self.summary and self.summary["new"]:
            self.data["summary"] = self.summary["new"]
        self._describe({name.lower(): str(line["new"]).strip(" .।。") for name, line in self.looks if line["new"]})
        return sum(1 for x in self.wanted if not x["new"])

    def _describe(self, new: dict[str, str]) -> None:
        """The translated descriptions wherever the answer calls somebody by the English one."""
        if not new:
            return
        new = {_bare(k): v for k, v in new.items()}
        find = re.compile(r"(?:(?<![A-Za-z])(?:the|an?)\s+|द\s+)?(?<![A-Za-z])(" + "|".join(re.escape(n) for n in sorted(new, key=len, reverse=True))
                          + r")(?![A-Za-z])", re.I)
        put = lambda t: find.sub(lambda m: new[m.group(1).lower()], t) if isinstance(t, str) else t  # noqa: E731
        d = self.data
        for k in ("narration", "summary"):
            if k in d:
                d[k] = put(d[k])
        for k, fields in (("dialogue", ("speaker",)), ("script", ("speaker", "text")), ("cast", ("who", "before")), ("people", ("said",))):
            for x in d.get(k) or []:
                if isinstance(x, dict):
                    x.update({f: put(x[f]) for f in fields if f in x})
        if isinstance(d.get("who"), dict):
            d["who"] = {k: put(v) for k, v in d["who"].items()}
        if isinstance(d.get("characters"), list):
            d["characters"] = [put(x) for x in d["characters"]]


def _without_said_by(new: str, old: str, before: str) -> str:
    """'She says, "X says, "Run!"': the translation of a line of dialogue came back with
    the storyteller's words, which already stand before it."""
    m = re.match(r"([^\"“”]{2,90}?)[\s,:]*[\"“](.+)$", new, re.S)
    if not m or re.search(r"[\"“”]", old):
        return new
    a, b = _letters(m.group(1))[0], _letters(before)[0]
    if not a or not b or not (a in b or difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.75):
        return new
    x, y = _core(m.group(2))
    return m.group(2)[x:y] or new


_PROMPT = """You translate lines of a story for a listener. They are the lines of {where}, in reading order.
{language}

{people}Lines marked "translate" are not in {label} yet. Give each of them in {label}: its whole meaning, nothing
added, nothing left out, nothing explained; the same person speaking, the same tone, tense, negation, singular or
plural. {letters}A line
begins and ends where it does here, also when it is only the beginning of a sentence such as "he says,". Names
stay names, written in the letters of {label} the way they are said (誠 is Makoto / माकोतो; never 誠 itself); a
description ("the person in the hat", "blonde girl") is no name and is translated, each time in the same words; "said_by" is for you and never part of the text. Lines marked "fine" are only there so that you can follow the scene: do not return them.

{lines}

{letters}Return ONLY valid JSON: {{"lines": [{{"n": 1, "text": "the line in {label}"}}]}} with exactly these numbers: {numbers}."""
# A line of Hindi in English letters came back as it was: it looked finished to the model.
_LETTERS = {"hi": "Every line you return is written in Devanagari letters (देवनागरी), only names may stay in English letters: "
                  "\"Tomas kehta hai,\" becomes \"Tomas कहता है,\" and \"I will wait.\" becomes \"मैं रुकूँगा।\". "
                  "English that is only spelled in Hindi letters is not translated either: \"द मैप इज़ वेट।\" becomes \"नक्शा गीला है।\". "}


def ask(repairs: list[Repair], lang: str, *, send: Any, where: str, known_characters: str = "") -> dict[str, Any]:
    """One text-only request for all wrong lines of ``repairs``. Returns {} or
    the request's error. What is not a real translation is left as it was, for
    the caller's checks to judge."""
    res = _ask(repairs, lang, send=send, where=where, known_characters=known_characters)
    # A small model gives Hindi in English letters now and then: those lines are asked for
    # once more. Whatever comes, there is no third time.
    if "error" not in res and any(x.get("spare") and not x["new"] for r in repairs for x in r.lines):
        _ask(repairs, lang, send=send, where=where, known_characters=known_characters)
    for r in repairs:
        if "error" not in res:
            r.put_back()
        r.drop_untranslated()
    return res if "error" in res else {}


def _ask(repairs: list[Repair], lang: str, *, send: Any, where: str, known_characters: str) -> dict[str, Any]:
    from . import story_service as ss

    rows, wanted = [], {}
    for r in repairs:
        for line in r.lines:
            n = len(rows) + 1
            todo = line["wrong"] and not line["new"]
            rows.append(json.dumps({"n": n, "do": "translate" if todo else "fine", **({"what": "how a person looks, not a name"} if todo and line.get("look") else {}),
                                    **({"said_by": str(line["who"])[:60]} if line["who"] else {}), "text": line["new"] or line["text"]},
                                   ensure_ascii=False))
            if todo:
                wanted[n] = (r, line)
    if not wanted:
        return {}
    # A note about "the young woman" made it look like a name, and it came back as it was (31 Dec).
    people = "\n".join(x for x in known_characters.strip().splitlines() if not (x.startswith("- ") and is_description(x[2:].split(":")[0])))
    res = send(_PROMPT.format(
        where=where, letters=_LETTERS.get(family(lang), ""), language=ss.language_instruction(lang), label=ss.LANGUAGE_LABELS.get(family(lang), "the narration language"),
        people=f"{people[:3500]}\n\n" if people else "", lines="\n".join(rows), numbers=", ".join(map(str, wanted))))
    if "error" in res:
        return res
    seen: set[int] = set()
    for x in res.get("lines") if isinstance(res.get("lines"), list) else []:
        n = x.get("n") if isinstance(x, dict) else None
        n = int(n) if isinstance(n, (int, str)) and str(n).strip().isdigit() else None
        if n in wanted and n not in seen:
            seen.add(n)
            wanted[n][0].take(wanted[n][1], x.get("text"))
    return {}
