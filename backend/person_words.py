"""What a narration calls the people in it, and lines said twice (26 Dec).

Real Hindi answers of 26 Dec, one chapter: a noble young woman stayed "सुनहरे
बालों वाला व्यक्ति" after the page itself had called her 贵族少女; she said "कर रही
थी" on one picture and "कर रहा था" on the next; and 10 of 31 pictures had their
lines twice, "..." ("...").

Used when an answer comes in and when a saved one is handed out (the saved file
stays as it is). Only wording is made right here, from facts found elsewhere
(character_memory.gender_facts): nobody's gender is decided in this file.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any, Iterable

_LETTER = r"[\u0900-\u0963\u0966-\u097F]"  # without "।"
_WS, _WE = f"(?<!{_LETTER})", f"(?!{_LETTER})"  # whole Hindi words
_NEUTRAL_HI = r"(?:व्यक्ति|इंसान|इन्सान|शख़्स|शख्स)"
_NEUTRAL_EN = r"(?:person|figure|individual)"
_YOUNG = re.compile(r"少女|女孩|姑娘|女の子|소녀|少年|男孩|男の子|소년|लड़क|\b(?:girl|boy|lad|teen\w*|young)\b", re.I)
_OLD = re.compile(r"老|婆|爺|爷|할머니|할아버지|बुज़ुर्ग|बूढ़|\b(?:old|elderly|aged|grand\w+)\b", re.I)
_STOPS = "।.!?…"


def _hindi(text: str) -> bool:
    return bool(re.search(r"[\u0900-\u097F]", text or ""))


def noun(gender: str, evidence: str, hindi: bool) -> str:
    """The word for this person; the age only when the evidence itself says it."""
    young, old = bool(_YOUNG.search(evidence or "")), bool(_OLD.search(evidence or ""))
    if hindi:
        if gender == "female":
            return "लड़की" if young else "बुज़ुर्ग महिला" if old else "महिला"
        return "लड़का" if re.search(r"少年|男孩|男の子|소년|लड़क|\bboy\b", evidence or "", re.I) else "बुज़ुर्ग आदमी" if old else "आदमी"
    if gender == "female":
        return "young woman" if young else "old woman" if old else "woman"
    return "boy" if re.search(r"少年|男孩|男の子|소년|\bboy\b", evidence or "", re.I) else "old man" if old else "man"


def named(who: str, gender: str | None, evidence: str = "") -> str:
    """A neutral description with the person's own word in it ("काले बालों वाला
    व्यक्ति" -> "काले बालों वाला आदमी"); any other name stays as it is."""
    who = str(who or "").strip()
    if gender not in ("female", "male"):
        return who
    hi = _hindi(who)
    pat = rf"{_WS}{_NEUTRAL_HI}{_WE}" if hi else rf"\b{_NEUTRAL_EN}\b"
    if not re.search(pat, who, re.I):
        return who
    word = noun(gender, evidence, hi)
    if word == "लड़का" and re.search(rf"{_WS}वाले\s+{_NEUTRAL_HI}{_WE}", who):
        word = "लड़के"
    out = re.sub(pat, word, who, count=1, flags=re.I)
    return re.sub(rf"{_WS}वाल[ाे]{_WE}(?=\s+(?:बुज़ुर्ग\s+)?(?:महिला|लड़की))", "वाली", out) if hi and gender == "female" else out


_ANY_HI = re.compile(rf"\s*{_WS}(?:वाल[ाेी]\s+)?(?:(?:बुज़ुर्ग|युवा)\s+)?(?:व्यक्ति|इंसान|इन्सान|शख़्स|शख्स|लड़की|लड़का|लड़के|महिला|औरत|युवती|आदमी|पुरुष|युवक){_WE}")
_ANY_EN = re.compile(r"\b(?:(?:young|old)\s+)?(?:person|figure|individual|woman|man|girl|boy|lady)\b", re.I)


def base(who: str) -> tuple[str, bool]:
    """A description without the word for the person ("काले बालों"), and whether
    that word was a neutral one. ("", False) for a name or a bare "व्यक्ति"."""
    who = re.sub(r"^(?:the|an?)\s+", "", str(who or "").strip(), flags=re.I)
    pat = _ANY_HI if _hindi(who) else _ANY_EN
    if not pat.search(who):
        return "", False
    head = " ".join(pat.sub(" ", who, count=1).split()).casefold()
    neutral = re.search(rf"{_WS}{_NEUTRAL_HI}{_WE}" if _hindi(who) else rf"\b{_NEUTRAL_EN}\b", who, re.I)
    return head, bool(neutral)


# ---------------------------------------------------------------- Hindi agreement
# Only forms that can belong to nobody but the person: a finite verb whose
# subject is this person, and "हूँ" (always the speaker). A past participle can
# agree with the object ("उसका हाथ रुका है"), so those are left alone.
_FEM_VERBS = [
    (re.compile(rf"(?<=[\u0900-\u097F])त[ाे](?=\s+(?:है|हैं|था|थे|हुआ|रहता|रहते){_WE})"), "ती"),
    (re.compile(rf"{_WS}रह[ाे](?=\s+(?:है|हैं|था|थे|होता|होगा){_WE})"), "रही"),
    (re.compile(rf"{_WS}खड़[ाे](?=\s+(?:है|हैं|था|थे|होकर|हो|रहत\S*|रही)\b)"), "खड़ी"),
    (re.compile(rf"{_WS}बैठ[ाे](?=\s+(?:है|हैं|था|थे|हुआ|रहत\S*|रही)\b)"), "बैठी"),
    (re.compile(r"(?<=ती\s)हुआ(?![\u0900-\u0963\u0966-\u097F])"), "हुई"),
    (re.compile(r"(?<=ती\s)रहता(?![\u0900-\u0963\u0966-\u097F])"), "रहती"),
    (re.compile(r"(?<=ती\s)था(?![\u0900-\u0963\u0966-\u097F])"), "थी"),
    (re.compile(r"(?<=ती\s)थे(?![\u0900-\u0963\u0966-\u097F])"), "थीं"),
    (re.compile(r"(?<=ही\s)था(?![\u0900-\u0963\u0966-\u097F])"), "थी"),
    (re.compile(r"(?<=ही\s)थे(?![\u0900-\u0963\u0966-\u097F])"), "थीं"),
    (re.compile(r"(?<=ड़ी\s)था(?![\u0900-\u0963\u0966-\u097F])"), "थी"),
    (re.compile(r"(?<=ठी\s)था(?![\u0900-\u0963\u0966-\u097F])"), "थी"),
]
_I = rf"{_WS}मैं{_WE}"
_FIRST = {
    "female": [
        (re.compile(rf"(?<=[\u0900-\u097F])ता(\s+(?:हूँ|हूं)){_WE}"), r"ती\1"),
        (re.compile(rf"{_WS}रहा(\s+(?:हूँ|हूं)){_WE}"), r"रही\1"),
        (re.compile(rf"{_WS}गया(\s+(?:हूँ|हूं)){_WE}"), r"गई\1"),
        (re.compile(rf"(?<=[\u0900-\u097F])(ूँगा|ूंगा|ऊँगा|ऊंगा|ऊंगा){_WE}"), lambda m: m.group(1)[:-1] + "ी"),
        (re.compile(rf"({_I}[^।!?.…\"“”]*?)(ता|{_WS}रहा)\s+था{_WE}"), lambda m: f"{m.group(1)}{'ती' if m.group(2) == 'ता' else 'रही'} थी"),
    ],
    "male": [
        (re.compile(rf"(?<=[\u0900-\u097F])ती(\s+(?:हूँ|हूं)){_WE}"), r"ता\1"),
        (re.compile(rf"{_WS}रही(\s+(?:हूँ|हूं)){_WE}"), r"रहा\1"),
        (re.compile(rf"{_WS}गई(\s+(?:हूँ|हूं)){_WE}"), r"गया\1"),
        (re.compile(rf"(?<=[\u0900-\u097F])(ूँगी|ूंगी|ऊँगी|ऊंगी|ऊंगी){_WE}"), lambda m: m.group(1)[:-1] + "ा"),
        (re.compile(rf"({_I}[^।!?.…\"“”]*?)(ती|{_WS}रही)\s+थी{_WE}"), lambda m: f"{m.group(1)}{'ता' if m.group(2) == 'ती' else 'रहा'} था"),
    ],
}
_OTHER_SUBJECT = re.compile(rf"{_WS}(?:तुम|आप|वह|वो|वे|यह|ये|हम|कोई|उसक[ाीे]|इसक[ाीे]){_WE}")


def own_words(text: str, gender: str | None) -> str:
    """A person's own line: "मैं" agrees with the one who says it."""
    if gender not in _FIRST or not _hindi(text):
        return text
    for pat, to in _FIRST[gender]:
        text = pat.sub(lambda m, to=to: m.group(0) if "मैं" in m.group(0) and _OTHER_SUBJECT.search(m.group(0).split("मैं", 1)[1])
                       else (to(m) if callable(to) else m.expand(to)), text)
    return text


_QUOTED = re.compile(r"(\"[^\"]*\"|“[^”]*”)")
_PRONOUN = re.compile(rf"{_WS}(?:वह|वो){_WE}")
_OF_THEM = re.compile(rf"{_WS}(?:उसक[ाीे]|उनक[ाीे]|जिसक[ाीे]|इसक[ाीे]|जो|जिस|जिन){_WE}")
_CLAUSE = re.compile(rf"([,;।.!?…—]|{_WS}(?:और|जबकि|लेकिन|मगर|पर|तो|तभी|जब){_WE})")


_VERB = re.compile(rf"(?:{_WS}(?:है|हैं|हूँ|था|थी|थे|थीं|हो|गया|गई|गए|रहा|रही|रहे)|(?:ता|ती|ते|कर)){_WE}")


def _agree(text: str, words: list[str], others: list[str]) -> str:
    """The finite verbs of ``words``' (a woman's names) own clauses, feminine."""
    out: list[str] = []
    hers = False  # the clause before was about her
    before = ""  # that clause, when only "और" stands between
    joined = False
    for k, piece in enumerate(_QUOTED.split(text)):
        if k % 2:
            out.append(piece)
            continue
        for part in _CLAUSE.split(piece):
            if not part:
                continue
            if _CLAUSE.fullmatch(part):
                # "X और Y देखते हैं": two people do it, the verb is not hers alone.
                joined = part == "और" and bool(before.strip()) and not _VERB.search(before)
                out.append(part)
                continue
            if part.strip():
                before = part
                if joined:
                    out.append(part)  # nobody's verb alone; who the talk is about stays
                    continue
                if any(re.search(rf"{re.escape(w)}(?!\s+(?:क[ाीे]|को|से|ने|पर|में)(?![\u0900-\u0963\u0966-\u097F]))", part) for w in words):
                    mine = True
                elif any(o in part for o in others) or any(w in part for w in words):
                    mine = False
                elif _PRONOUN.search(part):
                    mine = hers
                else:
                    mine = hers and not _OF_THEM.search(part)
                    if not mine and _OF_THEM.search(part):  # "her hand ...": the verb is the hand's; she stays in view
                        out.append(part)
                        continue
                hers = mine
                if mine:
                    for pat, to in _FEM_VERBS:
                        part = pat.sub(to, part)
            out.append(part)
    return "".join(out)


def _own_pronoun(text: str, gender: dict[str, str]) -> str:
    """"The main character thinks to themselves" -> "himself", when known."""
    word = {"female": "herself", "male": "himself"}
    out = _QUOTED.split(text)
    for who, g in gender.items():
        name = re.sub(r"^(?:the|an?)\s+", "", who)
        if len(name) < 3:
            continue
        pat = re.compile(rf"(\b{re.escape(name)}\b (?:\w+ ){{1,3}}?)(?:themselves|themself)\b", re.I)
        for i in range(0, len(out), 2):
            out[i] = pat.sub(lambda m, g=g: m.group(0) if re.search(r"\band\b", m.group(1)) else m.group(1) + word[g], out[i])
    return "".join(out)


def _label_pattern(who: str) -> re.Pattern[str] | None:
    """Every form in which a neutral description stands in a Hindi or English text."""
    if _hindi(who):
        m = re.fullmatch(rf"(.*?)\s*(वाल[ाे])?\s*{_NEUTRAL_HI}", who)
        if not m or not m.group(1).strip():
            return None  # only "व्यक्ति": it can be anybody
        head = r"\s+".join(re.escape(w) for w in m.group(1).split())
        return re.compile(rf"{_WS}{head}\s+" + (r"वाल[ाे]\s+" if m.group(2) else "") + _NEUTRAL_HI + _WE)
    m = re.fullmatch(rf"(?:the\s+|an?\s+)?(.*?)\b{_NEUTRAL_EN}\b(.*)", who, re.I)
    if not m or not (m.group(1).strip() or m.group(2).strip()):
        return None
    return re.compile(rf"\b{re.escape(m.group(1))}{_NEUTRAL_EN}{re.escape(m.group(2))}\b", re.I)


def call_them(data: dict[str, Any], facts: Iterable[dict[str, Any]], lang: str) -> list[str]:
    """People whose gender is established get their own word instead of a neutral
    description, and Hindi agrees with it - in place. Returns what was changed."""
    lang = (lang or "").lower()
    hi = lang.startswith("hi")
    if not hi and not lang.startswith("en"):
        return []
    known = [f for f in facts if f.get("gender") in ("female", "male") and str(f.get("who") or "").strip()]
    if not known:
        return []
    before = (data.get("narration"), [dict(p) for p in data.get("script") or [] if isinstance(p, dict)])
    changed: list[str] = []
    swaps: list[tuple[re.Pattern[str], str, str]] = []
    gender: dict[str, str] = {}
    women: list[str] = []
    people = [str(c.get("who") or "").strip() for c in data.get("cast") or [] if isinstance(c, dict)]
    for f in known:
        for who in dict.fromkeys([str(f["who"]).strip(), *f.get("also", [])]):
            new = named(f.get("called") or who, f["gender"], str(f.get("quote") or ""))
            gender[who.casefold()] = gender[new.casefold()] = f["gender"]
            pat = _label_pattern(who)
            if new != who and pat is not None and _hindi(who) == hi:
                swaps.append((pat, f["gender"], str(f.get("quote") or "")))
            if f["gender"] == "female" and base(new)[0]:
                # Only people who go by a description: about somebody with a name
                # the narrator had no reason to waver (26 Dec, tried on every
                # saved narration: it would have changed right sentences).
                women += [new, who]
    swaps.sort(key=lambda s: -len(s[0].pattern))
    women = [w for w in dict.fromkeys(women) if len(w) > 1]
    others = [p for p in dict.fromkeys([*people, *(str(f["who"]) for f in known if f["gender"] == "male"),
                                        *(named(str(f["who"]), "male", str(f.get("quote") or "")) for f in known if f["gender"] == "male"),
                                        "मुख्य किरदार"]) if len(p) > 1 and p not in women]

    def swap(text: str) -> str:
        for pat, g, why in swaps:
            # Each place keeps its own case ("वाले व्यक्ति का" -> "वाले आदमी का").
            new = pat.sub(lambda m, g=g, why=why: named(m.group(0), g, why), text)
            if new != text:
                changed.append(g)
                text = new
        return text

    def narrated(text: str) -> str:
        text = swap(text)
        if not hi:
            return _own_pronoun(text, gender)
        return _agree(text, women, others) if hi and women else text

    said: list[tuple[str, str]] = []
    if hi:
        for d in data.get("dialogue") or []:
            if isinstance(d, dict) and str(d.get("translation") or "").strip():
                g = gender.get(str(d.get("speaker") or "").strip().casefold())
                old = str(d["translation"]).strip()
                new = own_words(old, g)
                if new != old:
                    said.append((old.strip("\"“”"), new.strip("\"“”")))
                    d["translation"] = new
    text = narrated(str(data.get("narration") or ""))
    for old, new in said:
        text = text.replace(old, new)
    script = data.get("script")
    for p in script if isinstance(script, list) else []:
        if not isinstance(p, dict) or not isinstance(p.get("text"), str):
            continue
        old = p["text"]
        if str(p.get("speaker") or "").strip():
            g = gender.get(str(p["speaker"]).strip().casefold())
            p["text"] = own_words(old, g) if hi else old
            if p["text"] != old and old in text:
                text = text.replace(old, p["text"])
            p["speaker"] = swap(str(p["speaker"]))
        else:
            p["text"] = narrated(old)
            for a, b in said:
                p["text"] = p["text"].replace(a, b)
    data["narration"] = text
    for key in ("dialogue", "sequence"):
        for d in data.get(key) or [] if isinstance(data.get(key), list) else []:
            if isinstance(d, dict) and isinstance(d.get("speaker"), str):
                d["speaker"] = swap(d["speaker"])
    if isinstance(data.get("characters"), list):
        data["characters"] = [swap(c) if isinstance(c, str) else c for c in data["characters"]]
    after = (data.get("narration"), [dict(p) for p in data.get("script") or [] if isinstance(p, dict)])
    return list(dict.fromkeys(changed)) or (["agreement"] if after != before else [])


# ---------------------------------------------------------------- a line said twice
def _letters(text: str) -> tuple[str, list[int]]:
    out, at = [], []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch).casefold():
            if c.isalnum() or unicodedata.category(c)[0] == "M":
                out.append(c)
                at.append(i)
    return "".join(out), at


_PAREN = re.compile(r"\s*[(（]\s*([\"“'‘「『«])?([^()（）]{2,}?)([\"”'’」』»])?\s*[)）]")
_OPEN, _CLOSE = "\"“「『«‘'", "\"”」』»’'"


def said_once(text: str, lines: Iterable[tuple[str, str]] = (), own_script: str = "") -> str:
    """`"line" ("line")` -> `"line"`, and `"source line" ("line")` -> `"line"`.
    ``lines``: (source, translation) of the page; ``own_script``: a character
    class of the narration language's letters when it has a script of its own."""
    known = {_letters(t)[0] for _s, t in lines if t}
    pos = 0
    while True:
        m = _PAREN.search(text, pos)
        if m is None:
            return text
        inner = m.group(2).strip()
        key = _letters(inner)[0]
        left = text[:m.start()]
        have, at = _letters(left)
        if len(key) >= 2 and have.endswith(key) and (m.group(1) or key in known or len(key) >= 8):
            text = left + text[m.end():]
            pos = m.start()
            continue
        if key and key in known and (m.group(1) or m.group(3)) and own_script:
            # The page's own words (or what a repair left of them) stand before
            # their translation: only the translation is spoken.
            last = max((x.end() for x in re.finditer(f"[{own_script}]", left)), default=0)
            junk = left[last:]
            if (re.search(r"[\u3040-\u30FF\u3400-\u9FFF\uAC00-\uD7A3\"“”「」『』]", junk) or re.match(r"\s*[,:]", junk)) \
                    and re.search(r"[^\W\d_]", junk):
                lead = re.match(r"\s*[,:।.!?…—-]*", junk).group(0).rstrip()
                text = f"{left[:last]}{lead} \"{inner}\"{text[m.end():]}"
                pos = last + len(lead) + len(inner) + 3
                continue
        pos = m.end()


_SCRIPT_OF = {"hi": r"\u0900-\u097F", "ko": r"\uAC00-\uD7A3", "ja": r"\u3040-\u30FF"}


def once(data: dict[str, Any], lang: str) -> bool:
    """``said_once`` for the narration and every script part, in place."""
    own = _SCRIPT_OF.get((lang or "")[:2].lower(), "")
    lines = [(str(d.get("text") or ""), str(d.get("translation") or "")) for d in data.get("dialogue") or []
             if isinstance(d, dict)] if isinstance(data.get("dialogue"), list) else []
    old = str(data.get("narration") or "")
    data["narration"] = said_once(old, lines, own)
    done = data["narration"] != old
    script = data.get("script")
    if isinstance(script, list):
        kept: list[Any] = []
        for p in script:
            if isinstance(p, dict) and isinstance(p.get("text"), str):
                t = said_once(p["text"], lines, own)
                last = next((x for x in reversed(kept) if isinstance(x, dict)), None)
                if re.fullmatch(r"\s*[(（].*[)）]\s*", t, re.S) and last is not None:
                    key = _letters(t)[0]
                    if len(key) >= 2 and _letters(str(last.get("text") or ""))[0].endswith(key):
                        done = True
                        continue
                if t != p["text"]:
                    done = True
                    p["text"] = t
            kept.append(p)
        data["script"] = kept
    return done
