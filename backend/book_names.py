"""Character names in Books: consistent pronunciation for narration (R2).

The Books Reader has no AI page analysis, so names come from the book text:

- candidates: words that are written with a capital letter in the middle of
  sentences and (almost) never in lower case — proper nouns by how the book
  itself writes them, not by a word list; multi-word names ("Fang Yue") are
  kept together when the words always appear together;
- source language of the NAMES (not of the book text): the book's declared
  language when it is ja/zh/ko; otherwise evidence in the text — Japanese
  honorifics (-san/-kun), or names whose spelling is distinctive for pinyin
  (x/q/zh, -iang, -uan …) or Korean romanisation (eo/eu/ae …), and only when
  most candidates agree. Unknown → no automatic names (nothing invented);
- Devanagari via ``translit`` (every syllable must parse, else left alone).

Per-book user entries (``data/books/<id>/pronunciations.json``) always win
and can also say "keep the original" (say_as == term). They are also given to
the Hindi translation as a glossary so a name is written the same way in
every chapter.
"""
from __future__ import annotations

import json
import re
import threading
import uuid
from collections import Counter
from typing import Any

from fastapi import APIRouter, Body, HTTPException

from . import safe_io
from . import books
from .translit import TRANSLIT_VERSION, to_devanagari, to_english

router = APIRouter()
_lock = threading.Lock()
NAMES_VERSION = 2  # 2: English-voice respellings (entries_en)
MAX_USER_ENTRIES = 500
_LOW = "a-zà-öø-ÿāēīōūǎěǐǒǔǖǘǚǜ"
_WORD = re.compile(rf"(?<![^\W\d_])[A-ZÀ-ÖØ-ÞĀĒĪŌŪ](?:[{_LOW}]|(?<=n)['’](?=[aiueoyāīūēō])){{1,18}}(?:-[a-z]{{1,10}})?")
_SENT_START = re.compile(r"(^|[.!?…:;\"“”'‘’()\[\]—–-]\s*|\n\s*)$")
_HONORIFIC = re.compile(r"\b[A-Z][a-z]+-(san|kun|chan|sama|senpai|sensei|dono)\b")
_PINYIN_MARK = re.compile(r"(x|q|zh|iang|uan|ian|iao|eng|ong|ui$|^cu|^zi|^ci|^si|uo)", re.I)
_KOREAN_MARK = re.compile(r"(eo|eu|ae|oe|^yeo|^seong|^hyun|^jun|^min|^ji|woo|^soo|^hye)", re.I)


def _text(book: dict[str, Any], limit: int = 600_000) -> str:
    out, n = [], 0
    for ch in book.get("chapters") or []:
        for p in ch.get("paragraphs") or []:
            out.append(p)
            n += len(p)
            if n >= limit:
                return "\n".join(out)
    return "\n".join(out)


def candidates(text: str, min_count: int = 4, top: int = 80) -> list[tuple[str, int]]:
    """Proper nouns by the book's own capitalisation, most frequent first."""
    mid = Counter()
    for m in _WORD.finditer(text):
        before = text[max(0, m.start() - 3):m.start()]
        if _SENT_START.search(before):
            continue
        mid[m.group(0)] += 1
    if not mid:
        return []
    lower = Counter(w for w in re.findall(r"\b[a-z][a-z]{1,15}\b", text))
    names = [(w, c) for w, c in mid.items()
             if c >= min_count and lower.get(w.lower(), 0) <= c * 0.1]
    names.sort(key=lambda t: -t[1])
    return names[:top]


def _pairs(text: str, words: set[str]) -> list[str]:
    """Two-word names whose parts nearly always appear together ("Fang Yue")."""
    pair = Counter(f"{a} {b}" for a, b in re.findall(r"\b([A-Z][a-z]+) ([A-Z][a-z]+)\b", text)
                   if a in words and b in words)
    single = Counter(re.findall(r"\b[A-Z][a-z]+\b", text))
    return [p for p, c in pair.items() if c >= 3 and c >= 0.5 * min(single[p.split()[0]], single[p.split()[1]])]


def names_origin(book: dict[str, Any], names: list[str], text: str) -> tuple[str | None, list[str]]:
    """(source language of the names, evidence). None when not clear."""
    declared = (book.get("language") or "")[:2].lower()
    if declared in ("ja", "zh", "ko"):
        return declared, [f"the book is declared as {declared}"]
    ev: list[str] = []
    honor = len(_HONORIFIC.findall(text))
    if honor >= 5:
        ev.append(f"Japanese honorifics in the text ({honor}×)")
        return "ja", ev
    if len(names) < 4:
        return None, ["too few names to tell their origin"]
    top = names[:30]
    zh_ok = [n for n in top if to_devanagari(n, "zh")]
    ko_ok = [n for n in top if to_devanagari(n, "ko")]
    ja_ok = [n for n in top if to_devanagari(n, "ja")]
    ja_only = [n for n in ja_ok if n not in zh_ok and n not in ko_ok]
    if len(ja_ok) >= 0.6 * len(top) and len(ja_only) >= 3 and len(ja_ok) >= max(len(zh_ok), len(ko_ok)):
        ev.append(f"{len(ja_ok)} of {len(top)} names are valid romaji, {len(ja_only)} of them only that "
                  f"(e.g. {', '.join(ja_only[:3])})")
        return "ja", ev
    zh_marked = [n for n in zh_ok if _PINYIN_MARK.search(n)]
    ko_marked = [n for n in ko_ok if _KOREAN_MARK.search(n)]
    if len(zh_ok) >= 0.6 * len(top) and len(zh_marked) >= 3 and len(zh_marked) > len(ko_marked):
        ev.append(f"{len(zh_ok)} of {len(top)} names are valid pinyin, {len(zh_marked)} with distinctly Chinese "
                  f"spellings (e.g. {', '.join(zh_marked[:3])})")
        return "zh", ev
    if len(ko_ok) >= 0.6 * len(top) and len(ko_marked) >= 3:
        ev.append(f"{len(ko_ok)} of {len(top)} names are valid Korean romanisation (e.g. {', '.join(ko_marked[:3])})")
        return "ko", ev
    return None, ["the names do not clearly come from Japanese, Chinese or Korean"]


def auto_names(book_id: str) -> dict[str, Any]:
    d = books._book_dir(book_id)  # noqa: SLF001 - validates the id
    book = books._load(book_id)  # noqa: SLF001
    cache = d / "names_auto.json"
    try:
        c = json.loads(cache.read_text(encoding="utf-8"))
        if (c.get("version"), c.get("translit"), c.get("parser_version")) == (
                NAMES_VERSION, TRANSLIT_VERSION, book.get("parser_version")):
            return c
    except (OSError, ValueError):
        pass
    text = _text(book)
    cands = candidates(text)
    words = [w for w, _ in cands]
    lang, evidence = names_origin(book, words, text)
    entries: list[dict[str, Any]] = []
    entries_en: list[dict[str, Any]] = []
    if lang:
        multi = _pairs(text, set(words))
        seen: set[str] = set()
        for term in multi + words:
            dev = to_devanagari(term, lang)
            if dev and term not in seen:
                seen.add(term)
                entries.append({"term": term, "say_as": dev, "scope": "auto", "source_language": lang})
        honorific = re.compile(r"-(?:san|kun|chan|sama|senpai|sensei|dono|nee|nii)\b")
        for term in multi + words:
            # Japanese final-e respelling only with evidence the word is a name.
            sure = lang != "ja" or bool(re.search(rf"\b{re.escape(term)}{honorific.pattern}", text))
            en = to_english(term, lang, sure_name=sure)
            if en and term not in {e["term"] for e in entries_en}:
                entries_en.append({"term": term, "say_as": en, "scope": "auto", "source_language": lang})
    out = {"version": NAMES_VERSION, "translit": TRANSLIT_VERSION, "parser_version": book.get("parser_version"),
           "source_language": lang,
           "evidence": evidence, "entries": entries[:120], "entries_en": entries_en[:120]}
    with _lock:
        books._write_json(cache, out)  # noqa: SLF001 - derived data; rebuilt if missing
    return out


# ------------------------------------------------------------- user entries
def _user_path(book_id: str):
    return books._book_dir(book_id) / "pronunciations.json"  # noqa: SLF001


def user_entries(book_id: str) -> list[dict[str, Any]]:
    return safe_io.read_saved(_user_path(book_id), [])


def _clean(v: Any, name: str, n: int) -> str:
    s = str(v or "").strip()
    if not s or len(s) > n or any(ord(c) < 32 for c in s):
        raise HTTPException(status_code=422, detail=f"{name} must be 1-{n} characters")
    return s


_DEVANAGARI = re.compile("[\u0900-\u097f]")


def entry_applies(e: dict[str, Any], voice: str) -> bool:
    """An owner entry is for one voice ("hi"/"en") or, without ``voice``, for
    every voice that can say it: a Devanagari spelling only for Hindi."""
    v = e.get("voice")
    if v in ("hi", "en"):
        return v == voice
    return voice == "hi" or not _DEVANAGARI.search(str(e.get("say_as", "")))


def effective(book_id: str, target: str = "hi") -> list[dict[str, str]]:
    """Automatic entries for this voice + the owner's; the owner's entries win."""
    out: dict[str, dict[str, str]] = {}
    auto = auto_names(book_id)
    for e in auto["entries"] if target == "hi" else auto.get("entries_en", []) if target == "en" else []:
        out[e["term"].lower()] = {"term": e["term"], "say_as": e["say_as"]}
    for e in user_entries(book_id):
        if entry_applies(e, target):
            out[e["term"].lower()] = {"term": e["term"], "say_as": e["say_as"]}
    return list(out.values())


def glossary_for(book_id: str, texts: list[str], target: str) -> str:
    """Names present in these paragraphs, as the translation should write them."""
    if target != "hi":
        return ""
    joined = "\n".join(texts)
    lines = []
    for e in effective(book_id, target):
        if e["term"] != e["say_as"] and re.search(rf"(?<![\w]){re.escape(e['term'])}(?![\w])", joined):
            lines.append(f"- {e['term']} → {e['say_as']}")
    return "\n".join(lines[:60])


@router.get("/api/books/{book_id}/pronunciations")
def get_pronunciations(book_id: str) -> dict[str, Any]:
    auto = auto_names(book_id)
    return {"user": user_entries(book_id), "auto": auto["entries"], "auto_en": auto.get("entries_en", []),
            "source_language": auto["source_language"], "evidence": auto["evidence"],
            "note": "Automatic names: written in Devanagari for the Hindi voice and respelt in English letters for "
                    "the English voice (only where English spelling rules would misread them) — approximations of "
                    "the original sound; the text on screen is unchanged. Your own entries always win; set the same "
                    "spelling to keep a name unchanged."}


@router.post("/api/books/{book_id}/pronunciations", status_code=201)
def add_pronunciation(book_id: str, term: str = Body(..., embed=True), say_as: str = Body(..., embed=True),
                      voice: str | None = Body(None, embed=True),
                      context: str | None = Body(None, embed=True)) -> dict[str, Any]:
    books._load(book_id)  # noqa: SLF001 - 404 for unknown books
    if voice not in (None, "", "hi", "en"):
        raise HTTPException(status_code=422, detail="voice must be hi, en or empty (both)")
    item: dict[str, Any] = {"id": uuid.uuid4().hex, "term": _clean(term, "term", 120),
                            "say_as": _clean(say_as, "say_as", 200)}
    if voice:
        item["voice"] = voice
    if context and context.strip():
        item["context"] = _clean(context, "context", 120)  # only in sentences that also contain this
    with _lock:
        # One entry per name, voice and context: a new one replaces the old.
        lst = [e for e in user_entries(book_id)
               if not (e["term"].lower() == item["term"].lower() and e.get("voice") == item.get("voice")
                       and (e.get("context") or "").lower() == (item.get("context") or "").lower())]
        if len(lst) >= MAX_USER_ENTRIES:
            raise HTTPException(status_code=422, detail=f"At most {MAX_USER_ENTRIES} entries per book.")
        lst.append(item)
        books._write_json(_user_path(book_id), lst)  # noqa: SLF001
    return item


@router.delete("/api/books/{book_id}/pronunciations/{item_id}")
def delete_pronunciation(book_id: str, item_id: str) -> dict[str, Any]:
    with _lock:
        lst = user_entries(book_id)
        keep = [e for e in lst if e["id"] != item_id]
        if len(keep) == len(lst):
            raise HTTPException(status_code=404, detail="Item not found")
        books._write_json(_user_path(book_id), keep)  # noqa: SLF001
    return {"deleted": True}
