"""Source-grounded checks on a narrated page (flag only - never rewrite meaning).

Added 19 Dec after the second live round:

* ``subject_doubts``      a subject-less Japanese/Korean line (or a Chinese line
                          that says 我) whose translation puts "he"/"she"/"वो"
                          ANYWHERE in the sentence ("Isn't he just worried…?").
* ``identity_mismatches`` the translation names a different person than the
                          source line (王太太 -> "Mrs Li").
* ``name_variants``       one page calls one person two ways ("मिस ली" and
                          "मिसेस ली", सैतो / साइटो). Never merged automatically.
* ``reading_check``       Gemini's own transcription vs the local OCR. A model's
                          transcription agreeing with its own translation is NOT
                          verification; only independent OCR is. Garbage OCR gives
                          "too poor to check", never false confidence.
* ``clean_spoken_marks``  a stray Japanese long-vowel mark (ー) or wave dash left
                          inside Hindi/English text (V3: "चूー").
* ``warning_list``        one ordered, de-duplicated, readable list of every
                          finding, so no important warning is cut off by a cap.

Everything here is deterministic and local (no request of any kind).
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Any

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_HI = ("hi", "hindi", "hinglish")


def _is_hi(lang: str | None) -> bool:
    return (lang or "").lower() in _HI


def _lines(data: dict[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    return [(i, d) for i, d in enumerate(data.get("dialogue") or [], 1) if isinstance(d, dict)]


def _kind(d: dict[str, Any]) -> str:
    return str(d.get("type") or "spoken")


_CJK = re.compile(r"[぀-ヿ㐀-䶿一-鿿豈-﫿가-힯]")
_KANA = re.compile(r"[぀-ヿ]")
_HANGUL = re.compile(r"[가-힯]")


# ---------------------------------------------------------------------------
# 1. Grammatical person (whole sentence, not just the first word)
# ---------------------------------------------------------------------------

# Words in the SOURCE that make a third-person reading legitimate.
_JA_THIRD = re.compile(
    r"彼|あいつ|こいつ|そいつ|あの人|この人|その人|あの子|この子|その子|奴|やつ|あの方|この方|その方|"
    r"さん|くん|君|ちゃん|様|さま|先生|殿|父|母|兄|姉|弟|妹|爺|婆|[ァ-ヺー]{2,}")
_JA_FIRST = re.compile(r"私|僕|俺|あたし|わたし|おれ|ぼく|わし|うち|自分|わたくし|オレ|ボク")
_KO_THIRD = re.compile(r"그녀|그는|그가|그를|그의|걔|그 사람|저 사람|이 사람|그분|씨|님|선생|형|누나|오빠|언니|"
                       r"아버지|어머니|엄마|아빠|할머니|할아버지")
_KO_FIRST = re.compile(r"(?<![가-힣])(나|내가|내|저는|제가|저|제|우리)(?![가-힣])")
_ZH_THIRD = re.compile(r"他|她|它|牠|伊|渠|佢")
_ZH_FIRST = re.compile(r"我|咱|俺|吾")

# Third-person subjects ANYWHERE in the translated sentence.
_EN_THIRD = re.compile(r"\b(he|she)\b(?:'s|'d|'ll)?", re.I)
_EN_THEY_START = re.compile(r"^[\s.…\"'“‘(\-]*they\b", re.I)
_HI_THIRD = re.compile(r"(?<![ऀ-ॿ])(वो|वह|वे|उसे|उसको|उन्हें|उनको|उसने|उन्होंने)(?![ऀ-ॿ])")
# A person named or described BEFORE the pronoun in the same translation: the
# pronoun then refers to them ("Even Father worries; he...").
_EN_ANTECEDENT = re.compile(
    r"\b(father|mother|dad|mom|mum|brother|sister|teacher|doctor|boss|master|friend|man|woman|boy|girl|guy|"
    r"kid|priest|sensei|king|queen|old man|grandpa|grandma|uncle|aunt)\b", re.I)


_NOT_NAMES = {"The", "Then", "But", "And", "What", "Why", "Even", "Just", "Isn", "Hey", "Well", "Yes", "Wait",
              "Brother", "Sister"}  # vocatives address the listener, they are not the "he"


def _antecedent_before(tr: str, pos: int, names: list[str]) -> bool:
    before = tr[:pos]
    if _EN_ANTECEDENT.search(before):
        return True
    # A capitalised word that does not start a sentence (a name).
    for m in re.finditer(r"\b([A-Z][a-z]{2,})\b", before):
        prefix = before[:m.start()]
        if re.fullmatch(r"[\W_]*", prefix) or re.search(r"[.!?\u2026][\s\"'\u201c\u2018(]*$", prefix):
            continue
        if m.group(1) not in _NOT_NAMES:
            return True
    low = before.casefold()
    return any(n and n.casefold() in low for n in names)


# ---------------------------------------------------------------------------
# Sound effects and people that get lost inside one reply (24 Dec, real answers)
# ---------------------------------------------------------------------------

def sounds_as_lines(data: dict[str, Any]) -> list[str]:
    """Sound effects noted in ``sounds`` that are missing from ``dialogue`` are
    added there as "sfx" lines. They are listed only: what is spoken does not
    change, and one nobody noted is not found (this computer cannot read
    lettering drawn over artwork)."""
    lines = data.get("dialogue")
    if not isinstance(lines, list) or not isinstance(data.get("sounds"), list):
        return []

    def k(t: Any) -> str:
        return "".join(ch for ch in unicodedata.normalize("NFKC", str(t or "")).casefold() if ch.isalnum())

    have = [k(d.get("text")) for d in lines if isinstance(d, dict)]
    added = []
    for s in data["sounds"][:12]:
        text = " ".join(str(s or "").split())
        key = k(text)
        if not key or len(text) > 24 or len(text.split()) > 3 or any(key in h for h in have):
            continue
        if any(h and h in key and len(h) >= 0.5 * len(key) for h in have):
            continue  # "TP" is listed, "TP TP" was noted
        lines.append({"speaker": None, "text": text, "translation": text, "type": "sfx", "panel": None})
        have.append(key)
        added.append(text)
    if added:
        data["sounds_added"] = added
    return added


_WE = r"(?![\w\u0900-\u097f])"
_WS = r"(?<![\w\u0900-\u097f])"
_THINKS_HI = re.compile(rf"{_WS}मन\s+(?:में|ही\s+मन)(?=\s+(?:\S+\s+){{0,3}}?(?:ख़याल|ख़्याल|खयाल|ख्याल|विचार|सवाल|बात){_WE})")
_SOMEBODY_HI = re.compile(rf"{_WS}(?:वह|वो|वे|उस\S*|उन\S*|इस(?:के|की|का|ने)|जिस(?:के|की|का|ने)|अपने|मेरे){_WE}")
LEAD_HI = "मुख्य किरदार"
_LEAD_HI = re.compile(rf"{_WS}मुख्य (?:किरदार|पात्र){_WE}")
_THINKS_EN = re.compile(r"\b(A|a) thought (?:comes to mind|crosses the mind)\b")


_WORDS = re.compile(r"[\u0900-\u0963\u0970-\u097f]+|[A-Za-z][A-Za-z'’]+")
_DEV_SOUND = {**dict(zip("कखगघङचछजझञटठडढणतथदधनपफबभमंँरलवशषस", "kkggnccjjnttddnttddnpfbbmnnrlvsss"))}


def _skeleton(word: str) -> str:
    """The consonants as they sound, the same for both scripts (the voice uses
    the same rule: frontend/src/lib/speechHints.ts)."""
    if re.search(r"[\u0900-\u097f]", word):
        s = "".join(_DEV_SOUND.get(c, "") for c in unicodedata.normalize("NFD", word))
    else:
        s = word.lower()
        for a, b in ((r"ph", "f"), (r"tch|ch", "c"), (r"sh", "s"), (r"ck|q", "k"), (r"c(?=[eiy])", "s"), (r"c(?=[aoulrkt])", "k"),
                     (r"x", "ks"), (r"z", "j"), (r"w", "v"), (r"[aeiouyh'’]", "")):
            s = re.sub(a, b, s)
    return re.sub(r"(.)\1+", r"\1", s)


def same_noun(a: str, b: str) -> bool:
    """The same word in Devanagari and in English letters ("प्रोटागनिस्ट" / "Protagonist")?"""
    if bool(re.search(r"[\u0900-\u097f]", a)) == bool(re.search(r"[\u0900-\u097f]", b)):
        return False
    x = _skeleton(a)
    return len(x) >= 2 and x == _skeleton(b)


def name_the_thinker(data: dict[str, Any], lang: str) -> list[str]:
    """"मन में खयाल आता है" without anybody (24 Dec, pictures 68-75: the hero was
    never named, a listener could not know whose thought it is). When the very
    next part of the SAME reply is a thought with a clear speaker, that speaker
    is put in. Only a name, or the lead of the story ("मुख्य किरदार", "the main
    character"); nobody is guessed and no gender is said."""
    from .character_memory import usable_name

    hi = _is_hi(lang)
    if not hi and (lang or "")[:2].lower() != "en":
        return []
    parts = [p for p in data.get("script") or [] if isinstance(p, dict)]
    narration, done = str(data.get("narration") or ""), []
    for p, q in zip(parts, parts[1:]):
        text, who = str(p.get("text") or ""), str(q.get("speaker") or "").strip()
        if p.get("speaker") or not who or str(q.get("kind") or "") not in ("thought", "dialogue"):
            continue
        lead = who.casefold() == "protagonist"
        if lead:
            who = "Protagonist" if hi else "the main character"
        elif usable_name(who) is None:
            continue
        m = (_THINKS_HI if hi else _THINKS_EN).search(text)
        if not m or who.casefold() in text.casefold() or narration.count(text.strip()) != 1:
            continue
        sentence = re.split(r"[।.!?]\s", text[:m.start()])[-1]
        # Somebody stands there already, in either script (25 Dec, real answer:
        # "प्रोटागनिस्ट के Protagonist के मन में").
        if hi and (_SOMEBODY_HI.search(sentence) or (lead and _LEAD_HI.search(sentence)) or re.search(rf"{_WS}(?:के|ही){_WE}\s*$", sentence)
                   or any(same_noun(w, x) for w in _WORDS.findall(sentence) for x in who.split())):
            continue
        # The spelling this narration already uses for the same person.
        if hi:
            known = next((w for w in _WORDS.findall(narration) if " " not in who and (same_noun(w, who) or lead and w.casefold() == "protagonist")), None)
            said = _LEAD_HI.search(narration) if lead else None
            who = said.group(0) if said else known or (LEAD_HI if lead else who)
        put = f"{who} के मन में" if hi else f"{m.group(1)} thought crosses {who}'s mind"
        new = text[:m.start()] + put + text[m.end():]
        narration = narration.replace(text.strip(), new.strip(), 1)
        p["text"] = new
        done.append(who)
    if done:
        data["narration"] = narration
        data["named"] = done
    return done


# Notes of what is drawn -> words that tell it (Hindi/Hinglish, English).
_FEATURES = {
    "open mouth": (r"mouth[^;.]*open|yell|shout", r"मुँह|मुंह|चिल्ला|चीख|होंठ|mouth|shout|yell|scream|cr(?:y|ies)"),
    "sweat": (r"sweat", r"पसीन|sweat"),
    "smile": (r"smil|smirk|grin", r"मुस्क|हँस|हंस|smil|smirk|grin|laugh"),
    "eyes": (r"\b(?:eyes?|look\w*|gaz\w*|glar\w*|star\w*)\b", r"आँख|आंख|नज़र|नजर|देख|निगाह|घूर|eye|look|gaz|glar|star|watch"),
    "brows": (r"brow\w* (?:drawn|raised|furrow)|frown", r"भौं|भौंह|तेवर|माथ|त्योरी|brow|frown"),
    "hands": (r"\b(?:hands?|fists?|wrists?|palm|arm)\b", r"हाथ|मुट्ठ|कलाई|पंच|मुक्क|हथेली|बाँह|बांह|जेब|hand|fist|wrist|palm|arm|punch"),
}


def untold_notes(data: dict[str, Any]) -> list[str]:
    """Kinds of drawn detail Gemini noted itself and then told nowhere. A
    measure of completeness that a word count is not; nothing is added."""
    seen = " ; ".join(re.sub(r"\bnot visible\b[^;.]*", " ", f"{x.get('face') or ''} ; {x.get('body') or ''}")
                      for x in data.get("seen") or [] if isinstance(x, dict)).casefold()
    told = str(data.get("narration") or "").casefold()
    return [k for k, (note, words) in _FEATURES.items() if re.search(note, seen) and not re.search(words, told)]


# "me" that became "us": two short bubbles told as one common request (real answer, 30 Dec:
# "Bring me with you." -> "हमें अपने साथ ले चलिए"). Only when the line itself speaks of one person
# and of nobody together with them, and the translation has no "I" at all.
_ONE = re.compile(r"\b(?:I|I['’](?:m|ll|ve|d)|me|my|mine|myself|yo|mi|mí|conmigo)\b|(?:私|僕|俺|ぼく|おれ|わたし|オレ|ボク)(?!たち|達|ら|等)|(?<![가-힣])(?:나|내가|나를|나도|저는|제가|저를|저도)(?![가-힣])|我(?!们|們|等|俩|倆|国|國)")
_TOGETHER = re.compile(r"\b(?:we|us|our|ours|let['’]?s|and I|and me|both|together|everyone|nos|nosotr[oa]s|nuestr\w+|vamos)\b|たち|達|我々|みんな|皆|우리|们|們|咱|一起", re.I)
_WE_HI = re.compile(r"(?<![ऀ-ॿ])(हम|हमें|हमको|हमने|हमसे|हमारा|हमारी|हमारे)(?![ऀ-ॿ])")
_I_HI = re.compile(r"(?<![ऀ-ॿ])(मैं|मैंने|मुझे|मुझको|मुझसे|मुझ|मेरा|मेरी|मेरे)(?![ऀ-ॿ])")
_WE_EN = re.compile(r"\b(we|us|our|ours)\b", re.I)
_I_EN = re.compile(r"\b(I|me|my|mine|myself)\b")


def one_became_many(src: str, tr: str, hi: bool) -> str | None:
    """The "we"/"us" of a translation whose source speaks of one person only, or None."""
    if not _ONE.search(src) or _TOGETHER.search(src) or (_I_HI if hi else _I_EN).search(tr):
        return None
    m = (_WE_HI if hi else _WE_EN).search(tr)
    return m.group(1) if m else None


def subject_doubts(data: dict[str, Any], lang: str) -> list[dict[str, Any]]:
    """Lines whose translation adds a third person the source does not state.

    Returns findings ``{"line", "speaker", "source", "translation", "level",
    "message"}``. level "likely": nothing on the page supports a third person
    here (or the source itself says "I"); "possible": a neighbouring line
    mentions someone else, so it may be a real reference. Text is never changed."""
    hi = _is_hi(lang)
    lines = _lines(data)
    names = [str(c.get("name")) for c in data.get("characters") or [] if isinstance(c, dict) and c.get("name")]
    out: list[dict[str, Any]] = []
    for k, (i, d) in enumerate(lines):
        if _kind(d) not in ("spoken", "thought"):
            continue
        src = str(d.get("text") or "")
        tr = str(d.get("translation") or "").strip()
        if not tr:
            continue
        we = one_became_many(src, tr, hi) if hi or str(lang or "").lower().startswith("en") else None
        if we:
            who = d.get("speaker") if isinstance(d.get("speaker"), str) and d.get("speaker") else None
            out.append({"line": i, "speaker": who, "source": src[:80], "translation": tr[:120], "level": "likely",
                        "message": f"Check the subject - line {i}{f' ({who})' if who else ''}: \"{tr[:90]}\" says "
                                   f"\"{we}\" (several people), but the line on the page speaks of one person."})
            continue
        if _KANA.search(src):
            third, first = _JA_THIRD, _JA_FIRST
        elif _HANGUL.search(src):
            third, first = _KO_THIRD, _KO_FIRST
        elif _CJK.search(src):
            # Chinese states its subjects: only a line that says "I" counts.
            if not _ZH_FIRST.search(src):
                continue
            third, first = _ZH_THIRD, _ZH_FIRST
        else:
            continue
        if third.search(src):
            continue
        m = (_HI_THIRD if hi else _EN_THIRD).search(tr)
        if not m and not hi:
            m = _EN_THEY_START.search(tr)
        if not m:
            continue
        if not hi and _antecedent_before(tr, m.start(), names):
            continue
        says_i = bool(first.search(src))
        neighbours = [str(x[1].get("text") or "") for x in lines[max(0, k - 1):k] + lines[k + 1:k + 2]]
        nearby = any(third.search(n) for n in neighbours)
        level = "likely" if says_i or not nearby else "possible"
        who = d.get("speaker") if isinstance(d.get("speaker"), str) and d.get("speaker") else None
        why = ("the source says \"I\"" if says_i else
               "the source does not say who" + ("; a nearby line mentions someone else, so it may be them"
                                                if nearby else ", and nothing nearby points to another person"))
        out.append({"line": i, "speaker": who, "source": src[:80], "translation": tr[:120], "level": level,
                    "message": f"Check the subject - line {i}{f' ({who})' if who else ''}: "
                               f"\"{tr[:90]}\" says \"{m.group(0).strip()}\", but {why}. It may be the "
                               f"speaker's own \"I\"."})
    return out


# ---------------------------------------------------------------------------
# 2. Who a line names: source vs translation
# ---------------------------------------------------------------------------

# Common family names: source character(s) -> spellings a translation may use
# (Latin romanisations and Devanagari). Not exhaustive; a name outside the
# table is simply not checked.
_SURNAMES: dict[str, tuple[str, ...]] = {
    "王": ("wang", "wong", "वांग", "वाँग", "वैंग", "वाङ"),
    "李": ("li", "lee", "lei", "ली"),
    "張张": ("zhang", "chang", "cheung", "झांग", "झाँग", "चांग"),
    "劉刘": ("liu", "lau", "ल्यू", "लियू", "लिउ"),
    "陳陈": ("chen", "chan", "चेन", "चान"),
    "楊杨": ("yang", "yeung", "यांग", "याँग"),
    "黃黄": ("huang", "wong", "हुआंग"),
    "趙赵": ("zhao", "chiu", "झाओ", "चाओ"),
    "吳吴": ("wu", "ng", "वू"),
    "周": ("zhou", "chou", "chow", "झोउ", "झोऊ", "चाउ"),
    "林": ("lin", "lam", "लिन"),
    "孫孙": ("sun", "suen", "सुन"),
    "朱": ("zhu", "chu", "झू", "चू"),
    "馬马": ("ma", "मा"),
    "胡": ("hu", "हू"),
    "郭": ("guo", "kwok", "गुओ"),
    "何": ("he", "ho", "हो", "हे"),
    "高": ("gao", "ko", "गाओ"),
    "羅罗": ("luo", "law", "lo", "लुओ"),
    "鄭郑": ("zheng", "cheng", "झेंग"),
    "謝谢": ("xie", "tse", "शिए"),
    "宋": ("song", "sung", "सोंग"),
    "唐": ("tang", "tong", "तांग"),
    "許许": ("xu", "hui", "शू"),
    "韓韩": ("han", "हान"),
    "김": ("kim", "gim", "किम", "गिम"),
    "이": ("lee", "yi", "rhee", "ली", "यी"),
    "박": ("park", "pak", "bak", "पार्क", "पाक"),
    "최": ("choi", "choe", "चोई"),
    "정": ("jung", "jeong", "chung", "जंग", "जोंग"),
    "강": ("kang", "gang", "कांग"),
    "조": ("cho", "jo", "चो", "जो"),
    "윤": ("yoon", "yun", "यून"),
    "장": ("jang", "chang", "जांग"),
    "임": ("lim", "im", "लिम"),
    "한": ("han", "हान"),
    "신": ("shin", "शिन"),
    "권": ("kwon", "क्वोन"),
    "황": ("hwang", "ह्वांग"),
    "송": ("song", "सोंग"),
    "홍": ("hong", "होंग"),
}
_CHAR_KEY = {ch: chars for chars in _SURNAMES for ch in chars}
_ZH_TITLE = r"(?:太太|女士|先生|小姐|老師|老师|夫人|阿姨|老闆|老板|同學|同学|伯伯|叔叔|大哥|大姐|姐姐|哥哥|嫂|婆婆|公公)"
_ZH_NAMED = re.compile("([" + "".join(c for c in _CHAR_KEY if not _HANGUL.match(c)) + "])" + _ZH_TITLE
                       + "|[老小]([" + "".join(c for c in _CHAR_KEY if not _HANGUL.match(c)) + "])")
_KO_NAMED = re.compile("(?<![가-힣])([" + "".join(c for c in _CHAR_KEY if _HANGUL.match(c)) + "])[가-힣]{0,2}\\s?"
                       r"(?:씨|님|선생님?|교수님?|선배|사장님?|부장님?|과장님?|양|군)")
_SPELLING_KEY: dict[str, set[str]] = {}
for _chars, _spellings in _SURNAMES.items():
    for _s in _spellings:
        _SPELLING_KEY.setdefault(_s, set()).add(_chars)

_EN_TITLES = r"(?:Mr|Mrs|Ms|Miss|Missus|Mister|Madam|Madame|Auntie|Aunt|Uncle|Teacher|Professor|Dr|Old|Little|Grandma|Grandpa)"
_EN_TITLED = re.compile(r"\b(" + _EN_TITLES + r")\.?\s+([A-Z][a-z]+)\b")
_HI_TITLES = r"(?:मिस्टर|मिसेस|मिसेज़|मिसेज|मिसिज़|मिस|श्रीमती|श्री|मैडम|मास्टर|आंटी|अंकल|टीचर)"
_HI_TITLED = re.compile(r"(?<![ऀ-ॿ])(" + _HI_TITLES + r")\s+([ऀ-ॿ]+)")
_HI_SUFFIXED = re.compile(r"(?<![ऀ-ॿ])([ऀ-ॿ]+)\s+(जी|साहब|मैडम|आंटी|अंकल)(?![ऀ-ॿ])")
# Romanisations that are also common English words: only counted with a title.
_EN_WORDS = {"he", "ho", "ma", "song", "sun", "law", "lo", "hu", "ng", "oh", "jo", "ko", "im", "han", "hui", "chu",
             "tang", "wu", "gang", "yu", "lin", "lee", "li", "lam", "yi", "cho"}


def _source_names(src: str) -> list[tuple[str, str]]:
    """(surname key, the source's own words) for every titled name in a line."""
    out = []
    for m in _ZH_NAMED.finditer(src):
        ch = m.group(1) or m.group(2)
        out.append((_CHAR_KEY[ch], m.group(0)))
    for m in _KO_NAMED.finditer(src):
        out.append((_CHAR_KEY[m.group(1)], m.group(0)))
    return out


def _translated_names(tr: str) -> list[tuple[set[str], str]]:
    """(possible surname keys, the translation's words) for names it uses."""
    out: list[tuple[set[str], str]] = []
    for m in _EN_TITLED.finditer(tr):
        keys = _SPELLING_KEY.get(m.group(2).casefold())
        if keys:
            out.append((keys, m.group(0)))
    for m in re.finditer(r"\b([A-Z][a-z]+)\b", tr):
        w = m.group(1).casefold()
        if w in _SPELLING_KEY and w not in _EN_WORDS and not any(m.group(0) in t for _, t in out):
            out.append((_SPELLING_KEY[w], m.group(0)))
    for m in _HI_TITLED.finditer(tr):
        keys = _SPELLING_KEY.get(m.group(2))
        if keys:
            out.append((keys, m.group(0)))
    for m in _HI_SUFFIXED.finditer(tr):
        keys = _SPELLING_KEY.get(m.group(1))
        if keys and not any(m.group(1) in t for _, t in out):
            out.append((keys, m.group(0)))
    return out


def identity_mismatches(data: dict[str, Any], known: str = "") -> list[dict[str, Any]]:
    """Lines whose translation names a person the source line does not.

    Only names whose family name is in the table above are compared, and only
    when the source line is in Chinese or Korean (Japanese kanji names have no
    single reading). A spelling difference of the SAME name (Wang / Wong / वांग)
    is never flagged. A pairing the reader confirmed (a known-characters line
    that holds both forms) is accepted."""
    out: list[dict[str, Any]] = []
    known_lines = [ln for ln in (known or "").splitlines() if ln.strip()]
    for i, d in _lines(data):
        src = str(d.get("text") or "")
        tr = str(d.get("translation") or "")
        if not tr or not _CJK.search(src) or _KANA.search(src):
            continue
        src_names = _source_names(src)
        src_keys = {k for k, _ in src_names}
        for keys, words in _translated_names(tr):
            if keys & src_keys:
                continue
            # Every spelling of the translated name also absent as a bare
            # character from the source (李 without a title still counts).
            if any(ch in src for k in keys for ch in k):
                continue
            if any(words.casefold() in ln.casefold() and any(w in ln for _, w in src_names) for ln in known_lines):
                continue
            if src_names:
                msg = (f"Line {i}: the source names {', '.join(w for _, w in src_names)} but the translation "
                       f"says \"{words}\" - a different person. Check this line; nothing was changed.")
            else:
                msg = (f"Line {i}: the translation names \"{words}\", who is not named in this line's source "
                       f"\"{src[:40]}\". Check this line; nothing was changed.")
            out.append({"line": i, "source": src[:80], "translation": tr[:120], "translated_name": words,
                        "source_names": [w for _, w in src_names], "message": msg})
    return out


# ---------------------------------------------------------------------------
# 3. One person, one name on a page
# ---------------------------------------------------------------------------

_TITLE_GROUP = {
    "miss": "unmarried", "मिस": "unmarried",
    "mrs": "married", "missus": "married", "मिसेस": "married", "मिसेज़": "married", "मिसेज": "married",
    "मिसिज़": "married", "श्रीमती": "married",
    "mr": "male", "mister": "male", "मिस्टर": "male", "श्री": "male",
}
# Devanagari consonants that listeners hear as one sound, for spotting two
# spellings of one name (सैतो / साइटो).
_DEVA_CLASS = str.maketrans({"ट": "त", "ठ": "थ", "ड": "द", "ढ": "ध", "ण": "न", "श": "स", "ष": "स", "व": "ब"})


def _deva_skeleton(name: str) -> str:
    # Nukta dropped (ज़ = ज, ड़ = ड), then sound-alike consonants folded; vowels dropped.
    n = unicodedata.normalize("NFD", name).replace("\u093c", "").translate(_DEVA_CLASS)
    return "".join(ch for ch in n if 0x915 <= ord(ch) <= 0x939)


def _page_texts(data: dict[str, Any]) -> list[str]:
    texts = [str(data.get("narration") or "")]
    texts += [str(p.get("text") or "") for p in data.get("script") or [] if isinstance(p, dict)]
    texts += [str(d.get("translation") or "") for _, d in _lines(data)]
    return texts


def name_variants(data: dict[str, Any], known: str = "") -> list[dict[str, Any]]:
    """Two forms for (probably) one person on one page. Flag only: two forms are
    never merged, because they may be two people. A form found in the
    known-characters note (reader-confirmed or established) is named as the one
    to keep."""
    out: list[dict[str, Any]] = []
    titles: dict[str, set[str]] = {}
    shown: dict[str, set[str]] = {}
    for t in _page_texts(data):
        for m in list(_EN_TITLED.finditer(t)) + list(_HI_TITLED.finditer(t)):
            title = m.group(1).rstrip(".")
            g = _TITLE_GROUP.get(title.casefold()) or _TITLE_GROUP.get(title)
            if g:
                key = m.group(2).casefold()
                titles.setdefault(key, set()).add(g)
                shown.setdefault(key, set()).add(m.group(0))
    for key, groups in titles.items():
        if len(groups) > 1:
            forms = sorted(shown[key])
            out.append({"forms": forms, "kind": "title",
                        "message": f"One page calls {key if not _CJK.search(key) else key} "
                                   f"{' and '.join(chr(34) + f + chr(34) for f in forms)} - the same person should "
                                   "keep one form of address (check the source's title). Nothing was merged."})
    # Spellings: speakers, listed characters and titled names only (never
    # ordinary words).
    cands: set[str] = set()
    for _, d in _lines(data):
        if isinstance(d.get("speaker"), str) and d["speaker"].strip():
            cands.add(d["speaker"].strip())
    for p in data.get("script") or []:
        if isinstance(p, dict) and isinstance(p.get("speaker"), str) and p["speaker"].strip():
            cands.add(p["speaker"].strip())
    for c in data.get("characters") or []:
        if isinstance(c, dict) and isinstance(c.get("name"), str) and c["name"].strip():
            cands.add(c["name"].strip())
    for forms in shown.values():
        cands |= {f.split(None, 1)[1] for f in forms if " " in f}
    # Proper names only: descriptions ("the older brother") are not names.
    cands = {c for c in cands if not re.search(r"\b(unknown|narrator|voice|man|woman|girl|boy)\b", c, re.I)
             and not re.search(r"(?:^|\s)[a-z]", c)}
    items = sorted(cands)
    known_low = (known or "").casefold()
    for a_i, a in enumerate(items):
        for b in items[a_i + 1:]:
            if a.casefold() == b.casefold():
                continue
            ta, tb = set(a.casefold().split()), set(b.casefold().split())
            if ta <= tb or tb <= ta:
                continue  # "Haruto" / "Haruto Morikawa": the surname check covers that
            deva = bool(re.search(r"[ऀ-ॿ]", a)) and bool(re.search(r"[ऀ-ॿ]", b))
            if deva:
                sa, sb = _deva_skeleton(a), _deva_skeleton(b)
                close = len(sa) >= 2 and sa == sb
            elif re.fullmatch(r"[A-Za-z .'-]+", a) and re.fullmatch(r"[A-Za-z .'-]+", b):
                close = difflib.SequenceMatcher(None, a.casefold(), b.casefold()).ratio() >= 0.8
            else:
                close = False
            if close:
                keep = [x for x in (a, b) if x.casefold() in known_low]
                tail = (f" The known characters use \"{keep[0]}\"." if len(keep) == 1 else "")
                out.append({"forms": [a, b], "kind": "spelling",
                            "message": f"Two spellings on one page: \"{a}\" and \"{b}\" - probably one person, "
                                       f"but they were not merged.{tail}"})
    return out


# ---------------------------------------------------------------------------
# 4. Gemini's reading vs the local OCR
# ---------------------------------------------------------------------------

# Common Simplified -> Traditional pairs: an OCR set to the other Chinese script
# must not look like a misreading (电/電). Not complete; see _script_mismatch.
_SIMP = "这们个说时来对会么为国学过还没发经开见电话让动东车长门问间给关头气书现灯费贵钱买卖听觉认识谁吗吧乐爱应该里后从样题实点处难两"
_TRAD = "這們個說時來對會麼為國學過還沒發經開見電話讓動東車長門問間給關頭氣書現燈費貴錢買賣聽覺認識誰嗎吧樂愛應該裡後從樣題實點處難兩"
_S2T = str.maketrans(_SIMP, _TRAD)


def _fold(s: str) -> str:
    from . import story_service as ss

    return ss._fold(s).translate(_S2T)  # noqa: SLF001 - one shared compare form


def _script_mismatch(ocr_raw: str, lines_raw: str) -> bool:
    """The OCR is in one Chinese script and Gemini's reading in the other."""
    simp = set(_SIMP) - set(_TRAD)
    trad = set(_TRAD) - set(_SIMP)
    o_s, o_t = sum(ch in simp for ch in ocr_raw), sum(ch in trad for ch in ocr_raw)
    l_s, l_t = sum(ch in simp for ch in lines_raw), sum(ch in trad for ch in lines_raw)
    return (o_s >= 2 and o_t == 0 and l_t >= 2 and l_s == 0) or (o_t >= 2 and o_s == 0 and l_s >= 2 and l_t == 0)


def _best_window(line: str, ocr: str) -> tuple[float, str]:
    n = len(line)
    if not ocr or n == 0:
        return 0.0, ""
    best, best_at = 0.0, 0
    sm = difflib.SequenceMatcher(autojunk=False)
    sm.set_seq2(line)
    step = max(1, n // 4)
    starts = list(range(0, max(1, len(ocr) - n + 1), step))
    for s in starts:
        sm.set_seq1(ocr[s:s + n])
        if sm.real_quick_ratio() <= best or sm.quick_ratio() <= best:
            continue
        r = sm.ratio()
        if r > best:
            best, best_at = r, s
    for s in range(max(0, best_at - step), min(len(ocr), best_at + step + 1)):
        for width in (n - 1, n, n + 1):
            sm.set_seq1(ocr[s:s + width])
            r = sm.ratio()
            if r > best:
                best, best_at = r, s
    seg = ocr[best_at:best_at + n + 1]
    return best, seg


_HAN = re.compile(r"^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+$")
_HANGUL_ONLY = re.compile(r"^[\uac00-\ud7af]{2,}$")


def _meaningful(gemini: str, ocr: str) -> bool:
    """A disagreement worth a warning: a word-bearing character swapped for
    another real one (電燈 / 電話, a different number). Kana swaps (か/た, い/し)
    and OCR junk ("eS", "の7") are typical Tesseract misreads, not evidence
    against Gemini (measured on a Japanese page p10 and a Japanese test book p8, 19 Dec)."""
    if _HAN.match(gemini) and _HAN.match(ocr):
        return True
    if gemini.isdigit() and ocr.isdigit():
        return True
    return bool(_HANGUL_ONLY.match(gemini) and _HANGUL_ONLY.match(ocr))


def reading_check(data: dict[str, Any], ocr_text: str, *, ocr_withheld: bool) -> dict[str, Any]:
    """Compare each dialogue line Gemini READ (its "text") with the local OCR.

    status (page): "image_only" - OCR unreadable, nothing to compare with;
    "ocr_too_poor" - OCR found too few of the lines to be a fair judge;
    "not_read" - there is no OCR text at all;
    "cross_checked" - every checked line agrees; "partly_checked" - the lines
    found agree but OCR missed some; "disagreements" - at least one
    line differs; "not_checked" - no line long enough to compare.
    Per line: "matched", "differs" (with the differing characters), "not_found"
    (OCR may simply have missed it), "unverified" (no usable OCR)."""
    lines = [(i, d) for i, d in _lines(data) if _kind(d) != "sfx"]
    checked = [(i, d, _fold(str(d.get("text") or ""))) for i, d in lines]
    checked = [(i, d, f) for i, d, f in checked if len(f) >= 4 and _CJK.search(f)]
    if ocr_withheld:
        return {"status": "image_only",
                "lines": [{"line": i, "status": "unverified"} for i, _, _ in checked]}
    ocr = _fold(ocr_text or "")
    if not checked:
        return {"status": "not_checked", "lines": []}
    if not ocr:
        return {"status": "not_read", "lines": [{"line": i, "status": "unverified"} for i, _, _ in checked]}
    if len(ocr) < 4 or not _CJK.search(ocr):
        return {"status": "ocr_too_poor", "lines": [{"line": i, "status": "unverified"} for i, _, _ in checked]}
    if _script_mismatch(ocr_text or "", "".join(str(d.get("text") or "") for _, d, _ in checked)):
        return {"status": "script_mismatch", "lines": [{"line": i, "status": "unverified"} for i, _, _ in checked]}
    scored = [(i, d, f, *_best_window(f, ocr)) for i, d, f in checked]
    found = [x for x in scored if x[3] >= 0.5]
    if len(found) < max(1, round(0.4 * len(scored))):
        return {"status": "ocr_too_poor", "lines": [{"line": i, "status": "unverified"} for i, _, _ in checked]}
    out_lines: list[dict[str, Any]] = []
    for i, _d, f, score, seg in scored:
        if score >= 0.9:
            out_lines.append({"line": i, "status": "matched"})
        elif score >= 0.5:
            diffs = []
            for op, a1, a2, b1, b2 in difflib.SequenceMatcher(None, f, seg, autojunk=False).get_opcodes():
                if op == "replace" and (a2 - a1) <= 4 and (b2 - b1) <= 4 and _meaningful(f[a1:a2], seg[b1:b2]):
                    diffs.append({"gemini": f[a1:a2], "ocr": seg[b1:b2]})
            out_lines.append({"line": i, "status": "differs" if diffs else "matched", "differences": diffs[:4]})
        else:
            out_lines.append({"line": i, "status": "not_found"})
    status = ("disagreements" if any(x["status"] == "differs" for x in out_lines) else
              "partly_checked" if any(x["status"] == "not_found" for x in out_lines) else "cross_checked")
    return {"status": status, "lines": out_lines}


def reading_messages(check: dict[str, Any], data: dict[str, Any]) -> list[str]:
    msgs: list[str] = []
    texts = {i: str(d.get("text") or "") for i, d in _lines(data)}
    for x in check.get("lines") or []:
        if x.get("status") == "differs":
            pairs = "; ".join(f"OCR \"{p['ocr']}\" vs Gemini \"{p['gemini']}\"" for p in x.get("differences") or [])
            msgs.append(f"Line {x['line']} may be misread: the local OCR and Gemini's reading of "
                        f"\"{texts.get(x['line'], '')[:40]}\" disagree ({pairs}). A key word or fact in this line "
                        "is unverified.")
    missing = [x["line"] for x in check.get("lines") or [] if x.get("status") == "not_found"]
    if missing and check.get("status") in ("cross_checked", "partly_checked", "disagreements"):
        many = len(missing) > 1
        msgs.append(f"Line{'s' if many else ''} {', '.join(map(str, missing))} not found in the local OCR (the OCR "
                    f"may have missed {'them' if many else 'it'}; {'they rely' if many else 'it relies'} on "
                    "Gemini's reading alone).")
    if check.get("status") == "script_mismatch":
        msgs.append("Unverified reading: the local OCR used the other Chinese script (Simplified/Traditional), "
                    "so Gemini's reading could not be compared line by line.")
    if check.get("status") == "not_read":
        msgs.append("Unverified reading: there was no local OCR text of this page to check Gemini's reading with "
                    "(not read yet, or no lettering found).")
    if check.get("status") == "ocr_too_poor":
        msgs.append("Unverified reading: the local OCR was too poor to check Gemini's reading of this page "
                    "(its agreement with its own translation is not a check).")
    if check.get("status") == "image_only":
        msgs.append("Unverified reading: OCR could not read this page, so every line comes from Gemini's reading "
                    "of the picture alone.")
    return msgs


# ---------------------------------------------------------------------------
# 5. Stray marks in spoken text
# ---------------------------------------------------------------------------

_STRAY_MARKS = re.compile(r"(?<![぀-ヿ㐀-鿿])[ーｰ〜～]+(?![぀-ヿ㐀-鿿])")


def clean_spoken_marks(text: str) -> str:
    """Drop a Japanese long-vowel mark / wave dash that is not part of any
    Japanese word (V3: "चूー"). Real Japanese text is left alone."""
    return _STRAY_MARKS.sub("", text) if text else text


def clean_marks_in(data: dict[str, Any], lang: str) -> int:
    """Clean the spoken text and translations (never the source "text")."""
    from . import story_service as ss

    if "kana" in ss.NARRATION_SCRIPTS.get((lang or "").lower(), frozenset({"latin"})):
        return 0
    n = 0

    def fix(s: Any) -> Any:
        nonlocal n
        if not isinstance(s, str):
            return s
        t = clean_spoken_marks(s)
        if t != s:
            n += 1
        return t

    data["narration"] = fix(data.get("narration"))
    for p in data.get("script") or []:
        if isinstance(p, dict):
            p["text"] = fix(p.get("text"))
    for d in data.get("dialogue") or []:
        if isinstance(d, dict) and "translation" in d:
            d["translation"] = fix(d.get("translation"))
    return n


# ---------------------------------------------------------------------------
# 6. One readable list for the reader
# ---------------------------------------------------------------------------

def warning_list(result: dict[str, Any]) -> list[str]:
    """Every finding, most serious first, de-duplicated, never cut short by the
    10-item "uncertain" cap (at most 40)."""
    w: list[str] = []
    for x in result.get("untranslated_lines") or []:
        if isinstance(x, dict):
            w.append(f"Not voiced - Gemini left this line untranslated: {x.get('text', '')}")
    w += [str(x.get("message")) for x in result.get("identity_mismatches") or [] if isinstance(x, dict)]
    w += [str(x.get("message")) for x in result.get("gender_doubts") or [] if isinstance(x, dict)
          and x.get("level") == "contradiction"]
    w += [str(m) for m in result.get("speaker_warnings") or []]
    if result.get("missing_lettering"):
        w.append("May be incomplete: this computer read words in the picture that the narration does not have: "
                 + ", ".join(str(x) for x in result["missing_lettering"][:12]).upper())
    w += [str(m) for m in result.get("reading_warnings") or []]
    w += [str(x.get("message")) for x in result.get("gender_doubts") or [] if isinstance(x, dict)
          and x.get("level") != "contradiction"]
    w += [f"Not voiced in the narration: {m}" for m in result.get("unvoiced_lines") or []]
    subj = result.get("subject_doubts")
    if subj:
        w += [str(x.get("message")) for x in subj if isinstance(x, dict)]
    else:
        w += [str(m) for m in result.get("pronoun_doubts") or []]
    w += [str(m) for m in result.get("unsupported_names") or []]
    w += [str(x.get("message")) for x in result.get("name_variants") or [] if isinstance(x, dict)]
    if result.get("ocr_withheld") and not any(m.startswith("Unverified reading") for m in w):
        w.append("Unverified reading: OCR could not read this page, so every line comes from Gemini's reading "
                 "of the picture alone.")
    if result.get("latin_hindi_words"):
        w.append("Hindi words written in English letters (the Hindi voice may mispronounce them): "
                 + ", ".join(map(str, result["latin_hindi_words"][:12])))
    w += [str(m) for m in result.get("order_check") or []]
    seen: set[str] = set()
    out = []
    for m in w:
        if m and m not in seen:
            seen.add(m)
            out.append(m)
    return out[:40]


# ---------------------------------------------------------------------------
# 7. Gender and identity: only from evidence (20 Dec)
# ---------------------------------------------------------------------------
# Root cause (Lantern Harbor King, Magic Copy-Paste, saved narrations 9-18): the
# parent in the green coat was called "an angry man" on picture 9 with nothing on
# the page saying so; that summary was then passed on as "story so far" and every
# later picture repeated "man / father". The page text says "CALM DOWN, LADY" only
# on picture 23. Rules here: a gendered word for a person needs words on the page
# (or the reader's / established notes); a drawing alone or an earlier summary is
# not evidence. These checks only flag - the text is never rewritten.

# Narration words that state a person's gender, by kind. EN + HI (narration
# languages); the page-text evidence below also covers JA/KO/ZH.
_GENDER_TERMS: dict[str, tuple[str, str]] = {}
for _kind_, _g, _words in (
    ("man", "male", "man men guy guys gentleman mister sir आदमी पुरुष सज्जन मर्द"),
    ("woman", "female", "woman women lady ladies madam ma'am औरत महिला स्त्री लेडी मैडम"),
    ("father", "male", "father dad daddy papa पिता पापा बाप अब्बा"),
    ("mother", "female", "mother mom mum mommy mama माँ मां मम्मी माता अम्मी"),
    ("boy", "male", "boy लड़का"),
    ("girl", "female", "girl लड़की"),
    ("husband", "male", "husband पति"),
    ("wife", "female", "wife पत्नी बीवी"),
    ("son", "male", "son बेटा"),
    ("daughter", "female", "daughter बेटी"),
    ("brother", "male", "brother भाई"),
    ("sister", "female", "sister बहन"),
):
    for _w in _words.split():
        _GENDER_TERMS[_w] = (_kind_, _g)

# Page-text evidence per kind (any language the page may be in).
_EVIDENCE: dict[str, str] = {
    # Generic words: only words that name or address a man / a woman as such.
    "man": r"\b(?:man|men|guy|gentleman|mister|mr|sir|dude)\b|男|おじさん|아저씨|남자|先生|大叔|叔叔|伯伯",
    "woman": r"\b(?:woman|women|lady|ladies|madam|ma'?am|miss|mrs|ms)\b|女|おばさん|아줌마|여자|女士|太太|小姐|夫人|阿姨",
    "father": r"\b(?:father|dad|daddy|papa|pop)\b|父|親父|パパ|아빠|아버지|爸",
    "mother": r"\b(?:mother|mom|mum|mommy|mama)\b|母|ママ|엄마|어머니|妈|媽",
    "boy": r"\b(?:boy|kid|son)\b|少年|男の子|소년|男孩",
    "girl": r"\b(?:girl|daughter)\b|少女|女の子|소녀|女孩",
    "husband": r"\b(?:husband)\b|夫|旦那|남편|丈夫|老公",
    "wife": r"\b(?:wife)\b|妻|嫁|아내|老婆|妻子",
    "son": r"\b(?:son|boy)\b|息子|아들|儿子|兒子",
    "daughter": r"\b(?:daughter|girl)\b|娘|딸|女儿|女兒",
    "brother": r"\b(?:brother|bro)\b|兄|弟|형|오빠|남동생|哥|弟",
    "sister": r"\b(?:sister|sis)\b|姉|妹|누나|언니|여동생|姐|妹",
}
_EN_TERM = re.compile(r"\b(" + "|".join(sorted((w for w in _GENDER_TERMS if w.isascii()), key=len, reverse=True))
                      + r")\b", re.I)
_HI_TERM = re.compile(r"(?<![\u0900-\u097F])(" + "|".join(sorted((w for w in _GENDER_TERMS if not w.isascii()),
                                                                   key=len, reverse=True)) + r")(?![\u0900-\u0963\u0966-\u097F])")  # "।" ends a word


_GENERIC_KINDS = {"man", "woman", "father", "mother"}
_FAMILY = {"male": r"\b(?:brother|father|dad|son|husband|uncle|grandpa)\b|父|兄|息子|오빠|아빠|아버지|형|아들|爸|哥",
           "female": r"\b(?:sister|mother|mom|mum|daughter|wife|aunt|grandma)\b|母|姉|妹|娘|妻|언니|누나|엄마|"
                     r"어머니|딸|아내|妈|媽|姐"}
_OPPOSITE = {"man": "woman", "woman": "man", "father": "mother", "mother": "father"}
_PRONOUN = {"male": r"\b(?:he|him|his|himself)\b|彼(?!女)|他",
            "female": r"\b(?:she|her|hers|herself)\b|彼女|她|그녀"}


def _terms_in(text: str) -> list[str]:
    return [m.group(1).lower() for m in _EN_TERM.finditer(text or "")] + [m.group(1) for m in _HI_TERM.finditer(text or "")]


def page_text_of(data: dict[str, Any], ocr_text: str = "") -> str:
    """Everything the PAGE says (not the narrator): dialogue as read and as
    translated, plus the local OCR."""
    parts = [ocr_text or ""]
    for _, d in _lines(data):
        parts += [str(d.get("text") or ""), str(d.get("translation") or "")]
    if isinstance(data.get("dialogue"), str):  # saved Story pages keep the lines as text
        parts.append(data["dialogue"])
    return "\n".join(parts)


def gender_doubts(data: dict[str, Any], page_text: str, notes: str = "") -> list[dict[str, Any]]:
    """Gendered words in the narration that the page does not support.

    A word is supported when the page text says the same kind of thing
    ("lady" supports "woman", "your son" supports "son") or a verified cast
    entry / the character notes state that gender. When the page text states
    the OPPOSITE gender (only "lady", narration says "man"), that is reported
    as a contradiction."""
    spoken = " ".join([str(data.get("narration") or "")] + [str(p.get("text") or "") for p in data.get("script") or []
                                                             if isinstance(p, dict)])
    # Quoted dialogue is the characters' own words (already in the page text).
    narr_only = re.sub(r"[\"\u201c][^\"\u201d]*[\"\u201d]", " ", spoken)
    found = _terms_in(narr_only)
    if not found:
        return []
    low = (page_text or "").lower()
    verified = {str(c.get("gender")) for c in data.get("cast") or []
                if isinstance(c, dict) and c.get("evidence") in ("text", "notes", "drawn") and c.get("verified")}
    notes_low = (notes or "").lower()
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for term in found:
        kind, g = _GENDER_TERMS[term]
        if kind in seen:
            continue
        seen.add(kind)
        if re.search(_EVIDENCE[kind], low, re.I) or g in verified:
            continue
        # Only the generic pairs can contradict (a sister and her brother are
        # both normal on one page): "lady" and no "sir/man" on a page whose
        # narration says "man" is reported even if a son is mentioned too.
        opp_kind = _OPPOSITE.get(kind)
        opp_words = (sorted({m.group(0) for m in re.finditer(_EVIDENCE[opp_kind], low, re.I)})[:3]
                     if opp_kind else [])
        # A family word (her son, my sister) on the page says someone of that
        # gender is there: it supports man/woman and family words, unless the
        # page's own address words say the opposite.
        if not opp_words and re.search(_FAMILY[g], low, re.I) and kind in ("man", "woman"):
            continue
        # A family word (his sister, her son) is also supported by a pronoun of
        # that gender on the page; a generic "man/woman/father/mother" is not -
        # a pronoun may be about anyone.
        if kind not in _GENERIC_KINDS and re.search(_PRONOUN[g], low, re.I):
            continue
        if re.search(rf": {g} \([^)]*\) \((?:stated|confirmed|drawn)", notes_low):
            continue  # the notes establish someone of this gender; who it is cannot be told here
        if opp_words:
            msg = (f"Check gender: the narration calls someone \"{term}\", but this page's text says nothing like "
                   f"that and does say {', '.join(chr(34) + w + chr(34) for w in opp_words)} (check who each word "
                   "is about). Nothing was changed.")
            level = "contradiction"
        else:
            msg = (f"Check gender: the narration calls someone \"{term}\", but nothing on this page says so - it "
                   "may come from the drawing or an earlier guess. Nothing was changed.")
            level = "unsupported"
        out.append({"term": term, "kind": kind, "gender": g, "level": level, "message": msg})
    return out


_CAST_GENDER_WORD = {"female": r"\b(?:she|her|hers|herself|woman|lady|girl|mother|mom|mum|madam|ma'?am|miss|mrs|ms|"
                               r"sister|daughter|wife|aunt)\b|彼女|女|母|姉|妹|娘|妻|그녀|여자|엄마|어머니|누나|언니|딸|"
                               r"她|女士|太太|小姐|妈|媽|姐|妹",
                     "male": r"\b(?:he|him|his|himself|man|guy|boy|father|dad|sir|mister|mr|brother|son|husband|"
                             r"uncle)\b|彼|男|父|兄|弟|息子|夫|그|남자|아빠|아버지|형|오빠|아들|他|先生|爸|哥|弟"}


# What a "drawn" entry has to name (English, see the prompt).
_DRAWN = {"female": r"\b(?:woman|girl|lady|female|women|girls)\b", "male": r"\b(?:man|boy|male|gentleman|men|boys)\b"}


# "I am his mother" is about the one who says it; "Does your brother have a dog?"
# is not (a real answer of 26 Dec took it as proof that the pupil is a boy).
_ABOUT_SELF = re.compile(r"\bi(?:'|’)?\s?a?m\b|\bas (?:a|an|your|his|her)\b|私は|わたしは|俺は|僕は|我是|저는|나는|난\b", re.I)


def _about_others(data: dict[str, Any], who: str, quote: str) -> bool:
    """The quote is this person's own line, and it does not speak of them."""
    own = any(str(d.get("speaker") or "").strip().casefold() == who.casefold()
              and quote.lower() in f"{d.get('text') or ''}\n{d.get('translation') or ''}".lower() for _, d in _lines(data))
    return own and not _ABOUT_SELF.search(quote)


def verify_cast(data: dict[str, Any], page_text: str, notes: str = "") -> list[str]:
    """Keep a cast gender only when its stated evidence is really there: a
    "text" quote that is on this page AND says that gender, or "notes" that
    state it, or "drawn" with what is drawn. Anything else becomes "unknown" (the guess is never kept as a
    fact). Returns notes about downgraded entries."""
    cast = data.get("cast")
    if not isinstance(cast, list):
        data.pop("cast", None)
        return []
    low = (page_text or "").lower()
    notes_low = (notes or "").lower()
    clean, downgraded = [], []
    for c in cast[:20]:
        if not isinstance(c, dict) or not str(c.get("who") or "").strip():
            continue
        who = str(c["who"]).strip()[:80]
        g = str(c.get("gender") or "unknown").lower()
        ev = str(c.get("evidence") or "none").lower()
        quote = str(c.get("quote") or "").strip()[:160]
        ok = False
        other = "male" if g == "female" else "female"
        if g in ("female", "male"):
            if ev == "text" and quote and quote.lower() in low and re.search(_CAST_GENDER_WORD[g], quote.lower()):
                ok = not _about_others(data, who, quote)
            elif ev == "notes" and any(who.lower() in row and f": {g} (" in row for row in notes_low.splitlines()):
                ok = True  # the notes say it about THIS person
            elif ev == "drawn" and len(quote.split()) >= 2 and re.search(_DRAWN[g], quote, re.I) \
                    and not re.search(_DRAWN["male" if g == "female" else "female"], quote, re.I) \
                    and not any(who.lower() in row and f": {other} (" in row and ") (drawn" not in row
                                for row in notes_low.splitlines()):
                ok = True  # plainly drawn, and it says what is drawn; words that say otherwise win
        if g in ("female", "male") and not ok:
            downgraded.append(f"Gender for \"{who}\" was not stated on the page (evidence: {ev}); kept as unknown.")
        before = str(c.get("before") or "").strip()[:80]
        if before and before.casefold() != who.casefold() and before.lower() in notes_low:
            known_as = {"before": before}  # one person, called differently from here on
        else:
            known_as = {}
        if str(c.get("look") or "").strip():
            known_as["look"] = str(c["look"]).strip()[:120]  # speaker_sheet: how the next pages recognise this person
        clean.append({**known_as, "who": who, "gender": g if ok else "unknown", "evidence": ev if ok else
                      ("visual" if ev == "visual" else "none"), "quote": quote if ok else "", "verified": ok})
    data["cast"] = clean
    return downgraded
