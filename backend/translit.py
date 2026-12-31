"""Name transliteration to Devanagari for the Hindi voice (Part 8).

Only for romanised NAMES whose source language is known:
- Japanese: Hepburn romaji (``name_pronunciation.romaji_to_devanagari``);
- Chinese: Hanyu Pinyin without tone marks ("Fang Yue", "Xiao Mei");
- Korean: Revised Romanization ("Jinwoo", "Sung", "Hae-in").

Every word must split COMPLETELY into valid syllables of that system, else
``None`` (the name is left alone and listed as uncertain). These are
approximations of the original pronunciation in Devanagari, never claimed to be
exact; the owner's own entries always win.
"""
from __future__ import annotations

import re
import unicodedata

# Bump when any output changes: cached automatic name lists are rebuilt.
TRANSLIT_VERSION = 4  # 4: long vowels (Tōru), Jun'ichi, tone marks, Korean shi

# ---------------------------------------------------------------- Chinese pinyin
_PY_INITIALS = ["zh", "ch", "sh", "b", "p", "m", "f", "d", "t", "n", "l", "g", "k", "h", "j", "q", "x",
                "r", "z", "c", "s", "y", "w", ""]
_PY_FINALS = ["iang", "iong", "uang", "ueng", "ang", "eng", "ing", "ong", "ian", "iao", "uai", "uan", "van",
              "ai", "ei", "ao", "ou", "an", "en", "in", "un", "vn", "ia", "ie", "iu", "ua", "uo", "ui", "ue", "ve",
              "er", "a", "o", "e", "i", "u", "v"]
_PY_CONS = {"zh": "झ", "ch": "च", "sh": "श", "b": "ब", "p": "प", "m": "म", "f": "फ़", "d": "द", "t": "त",
            "n": "न", "l": "ल", "g": "ग", "k": "क", "h": "ह", "j": "ज", "q": "च", "x": "श", "r": "र",
            "z": "ज़", "c": "त्स", "s": "स", "y": "य", "w": "व"}
# final -> (independent vowel form, matra form)
_PY_FIN = {
    "a": ("आ", "ा"), "o": ("ओ", "ो"), "e": ("अ", "े"), "i": ("ई", "ी"), "u": ("ऊ", "ू"), "v": ("यू", "्यू"),
    "ai": ("आई", "ाई"), "ei": ("एई", "ेई"), "ao": ("आओ", "ाओ"), "ou": ("ओउ", "ोउ"), "an": ("आन", "ान"),
    "en": ("एन", "ेन"), "ang": ("आंग", "ांग"), "eng": ("एंग", "ेंग"), "ong": ("ओंग", "ोंग"), "er": ("अर", "र"),
    "ia": ("या", "्या"), "ie": ("ये", "्ये"), "iao": ("याओ", "्याओ"), "iu": ("यो", "्यो"), "ian": ("येन", "्येन"),
    "in": ("इन", "िन"), "iang": ("यांग", "्यांग"), "ing": ("इंग", "िंग"), "iong": ("योंग", "्योंग"),
    "ua": ("वा", "्वा"), "uo": ("वो", "्वो"), "uai": ("वाई", "्वाई"), "ui": ("वेई", "्वेई"), "uan": ("वान", "्वान"),
    "un": ("उन", "ुन"), "uang": ("वांग", "्वांग"), "ueng": ("वंग", "्वंग"), "ue": ("युए", "्युए"),
    "ve": ("युए", "्युए"), "van": ("युआन", "्युआन"), "vn": ("युन", "्युन"),
}
_PY_VALID: set[str] = set()


def _build_pinyin() -> None:
    finals_after_jqx = {"i", "ia", "ie", "iao", "iu", "ian", "in", "iang", "ing", "iong", "u", "ue", "uan", "un"}
    for ini in _PY_INITIALS:
        for fin in _PY_FINALS:
            if ini in ("j", "q", "x") and fin not in finals_after_jqx:
                continue
            if ini == "y" and fin not in {"a", "e", "o", "i", "u", "ao", "ou", "an", "in", "ang", "ing", "ong",
                                          "ue", "uan", "un"}:
                continue
            if ini == "w" and fin not in {"a", "o", "u", "ai", "ei", "an", "en", "ang", "eng"}:
                continue
            if ini == "" and fin not in {"a", "o", "e", "ai", "ei", "ao", "ou", "an", "en", "ang", "eng", "er"}:
                continue
            if ini in ("zh", "ch", "sh", "r", "z", "c", "s") and fin.startswith(("i", "v")) and fin != "i":
                continue
            if fin in ("v", "van", "vn", "ve", "ue") and ini not in ("n", "l", "j", "q", "x", "y"):
                continue
            if ini in ("b", "p", "m", "f") and fin in ("ua", "uo", "ui", "uai", "uan", "un", "uang", "ia", "iang",
                                                       "iong", "ong") and not (ini != "f" and fin in ("ia",)):
                if not (ini in ("b", "p", "m") and fin == "ian"):
                    continue
            if fin == "er" and ini:
                continue
            if fin == "ueng" and ini:
                continue
            _PY_VALID.add(ini + fin)


_build_pinyin()
_PY_SYLS = sorted(_PY_VALID, key=len, reverse=True)


def toneless(word: str) -> str:
    """"Lǐ" -> "li", "Lǚ" -> "lü" (the voices cannot say tones)."""
    s = unicodedata.normalize("NFD", word.lower())
    return unicodedata.normalize("NFC", re.sub("[\u0300\u0301\u0304\u030c]", "", s))


def _pinyin_split(word: str) -> list[str] | None:
    """Longest-match split with backtracking ("xian" stays one syllable;
    "Xian" vs "Xi'an" is genuinely ambiguous and kept as one)."""
    w = toneless(word).replace("ü", "v").replace("'", "").replace("’", "")
    memo: dict[int, list[str] | None] = {}

    def go(i: int) -> list[str] | None:
        if i == len(w):
            return []
        if i in memo:
            return memo[i]
        for syl in _PY_SYLS:
            if w.startswith(syl, i):
                rest = go(i + len(syl))
                if rest is not None:
                    memo[i] = [syl, *rest]
                    return memo[i]
        memo[i] = None
        return None

    return go(0)


def _pinyin_syllable(syl: str) -> str:
    ini = next((x for x in _PY_INITIALS if x and syl.startswith(x)), "")
    fin = syl[len(ini):]
    if ini in ("zh", "ch", "sh", "r") and fin == "i":
        return _PY_CONS[ini] + "ी"  # zhi/chi/shi/ri: Hindi convention (Xi/Shi → शी)
    if ini in ("z", "c", "s") and fin == "i":
        return _PY_CONS[ini] + "ु"  # zi/ci/si: buzzed vowel, closest is a short u
    if ini == "y":  # y + final: ya, ye, yi, yu(=ü), yuan, yun...
        if fin.startswith("u"):
            fin = "v" + fin[1:] if fin != "u" else "v"
            return _PY_FIN.get(fin, ("", ""))[0] or None
        if fin in ("i", "in", "ing"):
            return _PY_FIN[fin][0]
        return "य" + _PY_FIN.get(fin, ("", ""))[1]
    if ini == "w":
        if fin == "u":
            return "वू"
        return "व" + _PY_FIN.get(fin, ("", ""))[1]
    if ini in ("j", "q", "x") and fin.startswith("u"):
        fin = "v" + fin[1:]
    if fin not in _PY_FIN:
        return None  # type: ignore[return-value]
    if not ini:
        return _PY_FIN[fin][0]
    return _PY_CONS[ini] + _PY_FIN[fin][1]


def pinyin_to_devanagari(name: str) -> str | None:
    words = re.split(r"[\s-]+", name.strip())
    out = []
    for w in words:
        if not re.fullmatch(r"[a-zü'’]{1,24}", toneless(w)):
            return None
        syls = _pinyin_split(w)
        # Chinese names in Latin text are written one or two syllables per word
        # ("Fang Yue", "Xiaomei"); longer words are English that happens to
        # split into syllables ("Cicada", "Chinese", "Awakening").
        if not syls or len(syls) > 2:
            return None
        parts = [_pinyin_syllable(s) for s in syls]
        if any(p is None for p in parts):
            return None
        out.append("".join(parts))
    return " ".join(out)


# --------------------------------------------------- Korean Revised Romanization
_KO_INITIAL = {"kk": "क्क", "tt": "त्त", "pp": "प्प", "ss": "स्स", "jj": "ज्ज", "ch": "च", "sh": "श", "g": "ग", "k": "क",
               "n": "न", "d": "द", "t": "त", "r": "र", "l": "ल", "m": "म", "b": "ब", "p": "प", "s": "स",
               "j": "ज", "h": "ह", "": ""}
_KO_VOWEL = {  # (independent, matra)
    "yeo": ("यो", "्यो"), "yae": ("ये", "्ये"), "wae": ("वे", "्वे"), "eo": ("ओ", "ो"), "eu": ("उ", "ु"),
    "ae": ("ए", "े"), "oe": ("वे", "्वे"), "wi": ("वी", "्वी"), "ya": ("या", "्या"), "yo": ("यो", "्यो"),
    "yu": ("यू", "्यू"), "ye": ("ये", "्ये"), "wa": ("वा", "्वा"), "wo": ("वो", "्वो"), "we": ("वे", "्वे"),
    "ui": ("उई", "ुई"), "yoo": ("यू", "्यू"),
    # Common (non-RR) "-young" for 영 (Sooyoung, Jaeyoung): one syllable, said
    # "yəng" (20 Dec: was split as yo+u+ng -> "योउंग").
    "you": ("य", "्य"), "woo": ("वू", "्वू"), "oo": ("ऊ", "ू"), "ee": ("ई", "ी"), "a": ("आ", "ा"), "o": ("ओ", "ो"), "u": ("ऊ", "ू"), "i": ("ई", "ी"), "e": ("ए", "े"),
}
_KO_FINAL = {"ng": "ंग", "k": "क", "n": "न", "t": "त", "l": "ल", "m": "म", "p": "प", "": ""}
_KO_INI_KEYS = sorted(_KO_INITIAL, key=len, reverse=True)
_KO_VOW_KEYS = sorted(_KO_VOWEL, key=len, reverse=True)
_KO_FIN_KEYS = sorted(_KO_FINAL, key=len, reverse=True)


def _ko_split(w: str) -> list[tuple[str, str, str]] | None:
    memo: dict[int, list | None] = {}

    def go(i: int):
        if i == len(w):
            return []
        if i in memo:
            return memo[i]
        for ini in _KO_INI_KEYS:
            if not w.startswith(ini, i) or (ini == "sh" and not w.startswith("shi", i)):
                continue
            j = i + len(ini)
            for v in _KO_VOW_KEYS:
                if not w.startswith(v, j):
                    continue
                k = j + len(v)
                for fin in _KO_FIN_KEYS:
                    if fin and not w.startswith(fin, k):
                        continue
                    rest = go(k + len(fin))
                    if rest is not None:
                        memo[i] = [(ini, v, fin), *rest]
                        return memo[i]
        memo[i] = None
        return None

    return go(0)


# Conventional spellings of common surnames that do not follow RR.
_KO_SURNAMES = {"park": "पार्क", "lee": "ली", "yi": "यी", "rhee": "री", "choi": "चोई", "kim": "किम",
                "jung": "जुंग", "chung": "चुंग", "kang": "कांग", "yoon": "यून", "shin": "शिन", "oh": "ओह",
                "han": "हान", "seo": "सो", "cho": "चो", "jang": "जांग", "lim": "लिम", "hwang": "ह्वांग"}
_SHORT = {"ी": "ि", "ू": "ु"}


def korean_to_devanagari(name: str) -> str | None:
    words = re.split(r"[\s]+", name.strip())
    out = []
    for word in words:
        if word.lower() in _KO_SURNAMES:
            out.append(_KO_SURNAMES[word.lower()])
            continue
        parts = []
        for w in word.split("-"):
            if not re.fullmatch(r"[A-Za-z]{1,20}", w):
                return None
            sy = _ko_split(w.lower())
            if not sy or len(sy) > 4:
                return None
            s = ""
            for ini, v, fin in sy:
                vow = _KO_VOWEL[v][1] if ini else _KO_VOWEL[v][0]
                if fin and v in ("i", "u"):  # Jin → जिन, Sung → सुंग, -in → इन
                    vow = _SHORT[vow] if ini else {"ई": "इ", "ऊ": "उ"}[vow]
                s += (_KO_INITIAL[ini] + vow) if ini else vow
                s += _KO_FINAL[fin]
            parts.append(s)
        out.append("".join(parts))
    return " ".join(out)


def to_devanagari(name: str, source_lang: str) -> str | None:
    """Dispatch by the book's source language. Unknown language → None."""
    if source_lang in ("ja", "jpn"):
        from .name_pronunciation import romaji_to_devanagari

        words = name.split()
        res = [romaji_to_devanagari(w) for w in words]
        return " ".join(res) if all(res) else None  # type: ignore[arg-type]
    if source_lang in ("zh", "chi", "chi_sim", "chi_tra"):
        return pinyin_to_devanagari(name)
    if source_lang in ("ko", "kor"):
        return korean_to_devanagari(name)
    return None


# ------------------------------------------------------- English-voice hints
# English voices read romanised names with English spelling rules: "Xiao" as
# "zee-ow", "Qin" as "kwin", "Seo" as "see-oh", "Sasuke" with a silent e. A
# respelling in plain English letters fixes only that; the displayed text is
# never changed. None means "English reads it acceptably as written" — such
# names (and every ordinary English word) are left untouched.

_EN_INI = {"zh": "j", "ch": "ch", "sh": "sh", "j": "j", "q": "ch", "x": "sh", "z": "dz", "c": "ts", "r": "r",
           "b": "b", "p": "p", "m": "m", "f": "f", "d": "d", "t": "t", "n": "n", "l": "l", "g": "g", "k": "k",
           "h": "h", "s": "s", "y": "y", "w": "w", "": ""}
_EN_FIN = {"a": "ah", "o": "aw", "e": "uh", "i": "ee", "u": "oo", "v": "yoo", "ai": "eye", "ei": "ay", "ao": "ow",
           "ou": "oh", "an": "ahn", "en": "un", "ang": "ahng", "eng": "ung", "ong": "oong", "er": "ar",
           "ia": "yah", "ie": "yeh", "iao": "yow", "iu": "yoh", "ian": "yen", "in": "in", "iang": "yahng",
           "ing": "ing", "iong": "yoong", "ua": "wah", "uo": "waw", "uai": "why", "ui": "way", "uan": "wahn",
           "un": "wun", "uang": "wahng", "ueng": "wung", "ue": "yoo-eh", "ve": "yoo-eh", "van": "yoo-en",
           "vn": "yoon"}


def _pinyin_english(syl: str) -> str:
    ini = next((x for x in _PY_INITIALS if x and syl.startswith(x)), "")
    fin = syl[len(ini):]
    if ini in ("zh", "ch", "sh", "r") and fin == "i":
        return _EN_INI[ini] + "r"            # zhi/chi/shi/ri: "jr", "chr", "shr", "rr"
    if ini in ("z", "c", "s") and fin == "i":
        return _EN_INI[ini] + "uh"           # zi/ci/si
    if ini == "y":
        if fin.startswith("u"):              # yu = yü: yu, yue, yuan, yun
            return {"u": "yoo", "ue": "yoo-eh", "uan": "yoo-en", "un": "yoon"}.get(fin, "")
        if fin in ("i", "in", "ing"):
            return {"i": "ee", "in": "yin", "ing": "ying"}[fin]
        return "y" + {"a": "ah", "e": "eh", "o": "aw", "ao": "ow", "ou": "oh", "an": "en", "ang": "ahng",
                      "ong": "oong"}.get(fin, _EN_FIN.get(fin, fin))
    if ini == "w":
        return "w" + {"u": "oo", "a": "ah", "o": "aw", "ai": "eye", "ei": "ay", "an": "ahn", "en": "un",
                      "ang": "ahng", "eng": "ung"}.get(fin, fin)
    if ini in ("j", "q", "x") and fin.startswith("u"):
        fin = "v" + fin[1:]                  # ju/qu/xu = jü/qü/xü
    if ini and fin in ("ai", "uai"):        # Bai -> "Bye", Kuai -> "Kwye" (not "Beye")
        return _EN_INI[ini] + ("ye" if fin == "ai" else "wye")
    return _EN_INI[ini] + _EN_FIN.get(fin, fin)


def pinyin_to_english(name: str) -> str | None:
    words = re.split(r"\s+", name.strip())
    out = []
    for w in words:
        if not re.fullmatch(r"[a-zü'’-]{1,24}", toneless(w)):
            return None
        syls = _pinyin_split(w.replace("-", ""))
        if not syls or len(syls) > 2:        # same rule as the Hindi side
            return None
        out.append("-".join(_pinyin_english(x) for x in syls).capitalize())
    res = " ".join(out)
    return None if res.lower() == name.strip().lower() else res


# Korean RR: only the vowels English letters get wrong are respelt.
_KO_EN_VOWEL = {"eo": "uh", "eu": "u", "ae": "eh", "oe": "weh", "ui": "wee", "yeo": "yuh", "yae": "yeh",
                "wae": "weh"}
_KO_EN_SURNAMES = {"seo": "Suh", "jeon": "Juhn", "baek": "Behk", "yeo": "Yuh", "eom": "Uhm", "jeong": "Juhng"}


def korean_to_english(name: str) -> str | None:
    words = re.split(r"\s+", name.strip())
    out, changed = [], False
    for word in words:
        if word.lower() in _KO_EN_SURNAMES:
            out.append(_KO_EN_SURNAMES[word.lower()])
            changed = True
            continue
        if word.lower() in _KO_SURNAMES:     # Park, Lee, Kim, Choi...: English already says these
            out.append(word)
            continue
        parts = []
        for w in word.split("-"):
            if not re.fullmatch(r"[A-Za-z]{1,20}", w):
                return None
            sy = _ko_split(w.lower())
            if not sy or len(sy) > 4:
                return None
            seg = ""
            for ini, v, fin in sy:
                if v in _KO_EN_VOWEL:
                    changed = True
                seg += ini + _KO_EN_VOWEL.get(v, v) + fin
            parts.append(seg.capitalize() if w[:1].isupper() else seg)
        out.append("-".join(parts))
    return " ".join(out) if changed else None


def romaji_to_english(name: str, final_e: bool = True) -> str | None:
    """Hepburn romaji: long vowels and the final e English would silence.

    ``final_e=False`` when nothing shows the word is a Japanese name: English
    words such as "Same" or "Make" are valid romaji too, so the final-e rule is
    applied only with that evidence (a marked character name, or an honorific)."""
    from .name_pronunciation import plain_romaji, romaji_to_devanagari

    out, changed = [], False
    for word in name.split():
        base = plain_romaji(word)
        if romaji_to_devanagari(base) is None or base.lower().endswith("ese"):  # Chinese, Japanese...
            return None
        w = base.lower().replace("'", "")   # "Shun-ichi" was read as two words, "shun ick-eye" (30 Dec)
        new = re.sub(r"ou|oo", "oh", w)
        new = new.replace("uu", "oo").replace("aa", "ah")
        new = re.sub(r"ei", "ay", new).replace("ii", "ee")
        if final_e:
            new = re.sub(r"(?<=[bcdfghjkmnprstvwz])e$", "eh", new)   # Sasuke, Kanade, Rize
            new = re.sub(r"(?<=[aiou])e$", "-eh", new)                # Tomoe, Kaede stays (consonant before e)
        if new != w:
            changed = True
        out.append(new.capitalize() if word[:1].isupper() else new)
    return " ".join(out) if changed else None


def to_english(name: str, source_lang: str, *, sure_name: bool = True) -> str | None:
    """English-voice respelling of a romanised name, or None if not needed.
    ``sure_name``: there is evidence this is a name (not an English word)."""
    if source_lang in ("ja", "jpn"):
        return romaji_to_english(name, final_e=sure_name)
    if source_lang in ("zh", "chi", "chi_sim", "chi_tra"):
        return pinyin_to_english(name)
    if source_lang in ("ko", "kor"):
        return korean_to_english(name)
    return None
