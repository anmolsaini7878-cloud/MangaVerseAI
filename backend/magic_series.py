"""Magic Copy-Paste: series / chapter grouping (Series -> Chapter -> Pages).

Only what the capture states: the page title, the chapter heading and the
page address. Nothing is looked up or guessed from outside knowledge.

Title formats seen on reader sites (all handled):
  "Read Episode 2 - Lantern Harbor King | Tappytoon"   (the owner's real capture)
  "Paper Mountain Chapter 12: The Gate"
  "Iron Harbor - Chapter 1100 - Read Manga Online"
  "Chapter 5 | Paper Mountain"
  "第12話 鬼滅の刃"
The series is decided with a confidence and the reason; when the title does not
say it clearly the chapter goes to the "Unknown series" group instead of a
wrong one. The owner's own grouping (set by hand) always wins.

Grouping is computed when the list is shown: no saved session is rewritten.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import unquote, urlsplit

_MARK = re.compile(r"(?:\b(?:chapter|chap\.?|ch\.?|episode|ep\.?)|第)\s*(\d+(?:\.\d+)?)\s*(?:話|话|화|章|회)?"
                   r"|(\d+(?:\.\d+)?)\s*(?:話|话|화|章|회)", re.I)
_SEP = re.compile(r"\s+[|\-–—~·•]\s+|\s*[|｜]\s*")
# Parts of a title that are about the website, not the story.
_GENERIC = re.compile(
    r"^(?:read|watch|free|online|manga|manhwa|manhua|webtoons?|comics?|raw|english|eng|scans?|"
    r"read\s+(?:manga|manhwa|manhua|comics?)?\s*online(?:\s+(?:for\s+)?free)?|"
    r"(?:read\s+)?(?:manga|manhwa|manhua|comic)s?\s+online.*|.*\bonline\s+free\b.*|home|latest|"
    r"official|new|hd|full)$", re.I)
# Comic portals named at the end of a title after a colon ("… : 네이버웹툰").
_PORTALS = ("네이버웹툰", "네이버 웹툰", "naver webtoon", "카카오웹툰", "카카오페이지", "레진코믹스", "탑툰", "봄툰", "리디",
            "ピッコマ", "lineマンガ", "line マンガ", "少年ジャンプ+", "少年ジャンプ＋", "マガポケ", "コミックシーモア",
            "腾讯动漫", "騰訊動漫", "快看漫画", "快看漫畫", "哔哩哔哩漫画", "bilibili漫画", "有妖气", "咚漫")
_PORTAL_TAIL = re.compile(r"\s*[:：|｜\-–—]\s*(?:" + "|".join(re.escape(x) for x in _PORTALS) + r")\s*$", re.I)
# "156. Ep. 27 …" (Naver): the leading number is the episode's own number.
_LIST_NUMBER = re.compile(r"^\d+\.?$")
_LISTED = re.compile(r"^(\d{1,4})\.\s+(\S.*)$")
_LEAD_VERB = re.compile(r"^(?:read|watch|reading|now\s+reading)\s+", re.I)
_URL_CH = re.compile(r"^(?:chapter|chap|ch|episode|ep|c)[-_]?\d+", re.I)


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s).casefold()
    return re.sub(r"[\W_]+", " ", s).strip()


def _site_words(url: str | None) -> set[str]:
    if not url:
        return set()
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return set()
    labels = [x for x in host.split(".") if x not in ("www", "m", "com", "net", "org", "io", "co", "jp", "kr", "cn", "tw", "to", "me")]
    return {_norm(x) for x in labels if x}


def _clean_part(p: str) -> str:
    p = _LEAD_VERB.sub("", p.strip(" \t-–—:|~·•"))
    return re.sub(r"\s+", " ", p).strip(" \t-–—:|~·•")


def _is_noise_part(p: str, site: set[str]) -> bool:
    n = _norm(p)
    if not n or _GENERIC.match(p.strip()) or n in site or n.replace(" ", "") in site:
        return True
    # "Tappytoon", "MangaDex - Read Manga Online": site name followed by noise.
    first = n.split(" ")[0]
    return first in site and all(_GENERIC.match(w) or w in site for w in n.split(" "))


def _series_from_url(url: str | None) -> str | None:
    """A slug just before a chapter segment: /manga/iron-harbor/chapter-1100."""
    if not url:
        return None
    try:
        segs = [unquote(x) for x in urlsplit(url).path.split("/") if x]
    except ValueError:
        return None
    for i, seg in enumerate(segs):
        if _URL_CH.match(seg) and i > 0:
            slug = re.sub(r"[-_]+", " ", segs[i - 1]).strip()
            if re.search(r"[^\W\d_]", slug) and not _GENERIC.match(slug) and slug.lower() not in ("chapters", "series", "manga", "title", "en", "ja", "ko"):
                return slug.title() if slug == slug.lower() else slug
    return None


def parse_series(title: str | None, heading: str | None = None, url: str | None = None) -> dict[str, Any]:
    """{series, chapter_number, chapter_title, confidence, why}. series None = unknown."""
    site = _site_words(url)
    for cand in (heading, title):
        if not cand:
            continue
        cand = _PORTAL_TAIL.sub("", cand)
        parts = [p for p in _SEP.split(cand) if p and p.strip()]
        for k, part in enumerate(parts):
            m = _MARK.search(part)
            if not m:
                continue
            number = m.group(1) or m.group(2)
            before = _clean_part(part[:m.start()])
            after = _clean_part(part[m.end():])
            chapter_title = after or None
            others = [_clean_part(p) for j, p in enumerate(parts) if j != k]
            others = [p for p in others if p and not _is_noise_part(p, site) and not _MARK.search(p)]
            if before and _LIST_NUMBER.match(before):
                number = before.rstrip(".")
                chapter_title = _clean_part(part[m.start():]) or None
                before = ""
            if before and not _is_noise_part(before, site):
                conf = 0.9 if not others else 0.7
                why = "named before the chapter number in the title" + ("" if not others else
                                                                         f" (the title also says: {', '.join(others)[:80]})")
                return {"series": before, "chapter_number": number, "chapter_title": chapter_title,
                        "confidence": conf, "why": why}
            if len(others) == 1:
                return {"series": others[0], "chapter_number": number, "chapter_title": chapter_title,
                        "confidence": 0.8, "why": "the only other name in the title (site name and \"Read\" ignored)"}
            slug = _series_from_url(url)
            if slug:
                return {"series": slug, "chapter_number": number, "chapter_title": chapter_title,
                        "confidence": 0.6, "why": "from the page address (the title does not name the series)"}
            return {"series": None, "chapter_number": number, "chapter_title": chapter_title, "confidence": 0.0,
                    "why": ("the title names more than one possible series: " + ", ".join(others)[:100]) if others
                    else "the title gives a chapter number but no series name"}
    # "Series - 000. Prologue" (Naver lists): a title part that starts with
    # the episode's own list number, and exactly one other (non-site) part.
    for cand in (heading, title):
        if not cand:
            continue
        parts = [_clean_part(p) for p in _SEP.split(_PORTAL_TAIL.sub("", cand)) if p and p.strip()]
        listed = [p for p in parts if _LISTED.match(p)]
        others = [p for p in parts if p and p not in listed and not _is_noise_part(p, site)]
        if len(listed) == 1 and len(others) == 1:
            m = _LISTED.match(listed[0])
            return {"series": others[0], "chapter_number": str(int(m.group(1))), "chapter_title": m.group(2).strip() or None,
                    "confidence": 0.7, "why": "a numbered episode next to the only other name in the title"}
    slug = _series_from_url(url)
    if slug:
        return {"series": slug, "chapter_number": None, "chapter_title": None, "confidence": 0.5,
                "why": "from the page address only"}
    return {"series": None, "chapter_number": None, "chapter_title": None, "confidence": 0.0,
            "why": "the title and address do not name a series or chapter"}


def _num(v: Any) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


UNKNOWN = "Unknown series"


def group_sessions(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group session summaries (each with "grouping") into series, chapters in
    chapter order. Same series = same name ignoring case, spacing and
    punctuation. Reports repeated and missing chapter numbers; never merges or
    hides a session."""
    groups: dict[str, dict[str, Any]] = {}
    for it in items:
        g = it.get("grouping") or {}
        name = g.get("series")
        key = _norm(name) if name else ""
        grp = groups.setdefault(key, {"series": name if name else UNKNOWN, "known": bool(name), "chapters": []})
        grp["chapters"].append(it)
    out = []
    for key, grp in groups.items():
        chs = grp["chapters"]
        chs.sort(key=lambda x: (_num((x.get("grouping") or {}).get("chapter_number")) is None,
                                _num((x.get("grouping") or {}).get("chapter_number")) or 0.0, x.get("created_at") or ""))
        nums = [_num((x.get("grouping") or {}).get("chapter_number")) for x in chs]
        whole = sorted({int(n) for n in nums if n is not None and float(n).is_integer()})
        notes = []
        seen: dict[float, int] = {}
        for n in nums:
            if n is not None:
                seen[n] = seen.get(n, 0) + 1
        rep = sorted(n for n, c in seen.items() if c > 1)
        if rep and grp["known"]:
            notes.append("chapter " + ", ".join(f"{n:g}" for n in rep) + " was captured more than once (all copies kept)")
        if grp["known"] and len(whole) >= 2:
            gaps = sorted(set(range(whole[0], whole[-1] + 1)) - set(whole))
            if gaps and len(gaps) <= 50:
                notes.append("chapter " + ", ".join(map(str, gaps[:12])) + ("…" if len(gaps) > 12 else "") + " not captured")
        undated = sum(1 for n in nums if n is None)
        if undated and grp["known"]:
            notes.append(f"{undated} chapter{'s' if undated > 1 else ''} without a number (kept at the end)")
        out.append({"series": grp["series"], "known": grp["known"], "notes": notes,
                    "chapters": [c["id"] for c in chs]})
    out.sort(key=lambda g: (not g["known"], g["series"].casefold()))
    return out


def grouping_for(session: dict[str, Any]) -> dict[str, Any]:
    """The grouping shown for one session: the owner's own choice when set,
    otherwise what the capture's title / heading / address state."""
    own = session.get("grouping") if isinstance(session.get("grouping"), dict) else None
    rec = session.get("reconstruction") or {}
    found = parse_series(session.get("title"), rec.get("first_heading"), session.get("source_url"))
    if own and (own.get("series") or own.get("chapter_number")):
        return {"series": own.get("series") or found["series"],
                "chapter_number": own.get("chapter_number") or found["chapter_number"],
                "chapter_title": found["chapter_title"], "confidence": 1.0, "by": "owner",
                "why": "set by you"}
    return dict(found, by="capture")
