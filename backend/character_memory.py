"""Shared character memory for narration (Story Mode, single pages, Reader
regions and Magic Copy-Paste).

Why: page narration kept names consistent only through a short chain of page
summaries (story_service._tail, 2,500 characters), so a long chapter could
drift (Lin Yun / Lin Yuen, सैतो / साइटो). Reliable names already existed in
three places that the narrator never read; this module joins them, with rules
that never let a guess overwrite a trusted name.

Trust levels, strongest first:

1. ``owner``: a name the reader confirmed: this book's own pronunciation
   entries, and Story Intelligence characters the reader added or edited.
2. ``confirmed``: a Story Intelligence character marked "confirmed" (stated
   or clearly shown on a cited page).
3. ``established``: an "established candidate": the SAME name given to a
   character on two or more DISTINCT pages of saved narration (repeats on one
   page count once). Not confirmed: it only keeps the spelling steady.

Never used: names seen on one page only, descriptions ("the girl", "Senior
Doctor"), placeholders ("unknown"), and names that conflict.

Conflicts: two near-identical spellings (Lin Yun / Lin Yuen) with no trusted
form are both held back as "unresolved": the narrator is told not to merge or
choose them without evidence on the page. A spelling close to a trusted name
is dropped in favour of the trusted one.

The memory is advice for the narrator, never content: it is used only for
characters the page itself shows, and nothing is invented from it.
"""
from __future__ import annotations

import difflib
import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Iterable

MAX_NAMES = 25
MAX_RELATIONS = 8
MIN_PAGES = 2  # owner rule (15 Dec): two or more distinct pages
_LEVELS = ("owner", "confirmed", "established")


def key(name: str) -> str:
    """Comparison key: NFKC, case-folded, letters and digits only. Hindi vowel
    signs are letters too (26 Dec: "राम"/"रमा" and "लड़का"/"लड़की" were one), and
    "main character" is "the main character"."""
    name = re.sub(r"^(?:the|an?)\s+(?=\S+\s)", "", (name or "").strip(), flags=re.I)
    return "".join(c for c in unicodedata.normalize("NFKC", name or "").casefold()
                   if c.isalnum() or "\u0900" <= c <= "\u0963")


# Lower-case words allowed inside a Latin-script name ("Lady de Winter").
_PARTICLES = {"de", "da", "di", "du", "del", "van", "von", "der", "den", "la", "le", "el", "al", "bin", "binti",
              "no", "ibn", "y", "ten", "ter",
              # honorifics written as separate words ("Hiramatsu sensei", "Jiwoo ssi")
              "san", "kun", "chan", "sama", "sensei", "senpai", "dono", "ssi", "nim", "hyung", "noona", "oppa",
              "unnie", "sunbae", "gege", "jiejie", "shixiong", "shijie", "laoshi", "ji"}


def _word_set(name: str) -> str:
    """Words in any order: 'Hayato Takigawa' == 'Takigawa Hayato'."""
    return " ".join(sorted(key(w) for w in name.split() if key(w)))


def _close(a: str, b: str) -> bool:
    """Two spellings of probably the same name (not equal keys)."""
    ka, kb = key(a), key(b)
    if not ka or not kb or ka == kb:
        return False
    if min(len(ka), len(kb)) < 3:
        return False
    return difflib.SequenceMatcher(None, ka, kb, autojunk=False).ratio() >= 0.8


def usable_name(raw: Any) -> str | None:
    """A character NAME (not a description, placeholder or sentence)."""
    from .story_service import _descriptive_speaker, _real_speaker

    name = _real_speaker(raw)
    if not name:
        return None
    name = re.sub(r"\s+", " ", name).strip(" \"'“”‘’「」『』:：-")
    if not name or len(name) > 40 or any(c in name for c in "()[]{}/,;.!?。，、！？"):
        return None
    if len(name.split()) > 3 or _descriptive_speaker(name) or not key(name):
        return None
    if name.isdigit():
        return None
    # Latin script: a name is written with capital letters ("Saito", "Lin
    # Yun"); a lower-case word makes it a description ("Medical graduates",
    # measured on a real saved narration, 15 Dec).
    for w in name.split():
        if w.isascii() and w[:1].isalpha() and not w[:1].isupper() and w.lower() not in _PARTICLES:
            return None
    return name


def observations_from_items(items: Iterable[Any]) -> list[tuple[int, str]]:
    """(page, name) pairs from saved narration items: their script speakers
    and their ``characters`` lists."""
    out: list[tuple[int, str]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            page = int(it.get("page_number") or it.get("page") or 0)
        except (TypeError, ValueError):
            continue
        if page <= 0:
            continue
        for part in it.get("script") or []:
            if isinstance(part, dict):
                n = usable_name(part.get("speaker"))
                if n:
                    out.append((page, n))
        for c in it.get("characters") or []:
            n = usable_name(c)
            if n:
                out.append((page, n))
    return out


# ---------------------------------------------------------------------------
# Gender, only from words on the pages (20 Dec)
# ---------------------------------------------------------------------------
# Each narrated page/picture records its "cast": who is shown or speaks, with a
# gender ONLY when its evidence was verified (narration_checks.verify_cast: a
# quote that is on the page and says it, or the notes). A drawing alone, or an
# earlier summary, never makes a gender a fact. Facts per person (by the same
# label/name the narrator reuses):
#   owner     - the reader set it (Story Intelligence character edited by the reader)
#   stated    - words on a page say it, and no page's words say otherwise
#   shown     - no words say it, but it is plainly drawn (26 Dec, the owner's
#               request); words on any page win over it, a second picture that
#               shows otherwise makes it "conflict"
#   conflict  - pages' words disagree: the narrator is told to stay neutral
#   unknown   - seen, never stated: the narrator is told to stay neutral
# One person's facts never touch another's (keyed by name/label).
MAX_CAST = 12


def cast_from_items(items: Iterable[Any]) -> list[tuple[int, dict[str, Any]]]:
    out: list[tuple[int, dict[str, Any]]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            page = int(it.get("page_number") or it.get("page") or 0)
        except (TypeError, ValueError):
            continue
        cast = it.get("cast")
        if cast is None and isinstance(it.get("generation_config"), dict):
            cast = it["generation_config"].get("cast")
        for c in cast or []:
            if isinstance(c, dict) and str(c.get("who") or "").strip():
                out.append((page, c))
    return out


def gender_facts(cast_obs: Iterable[tuple[int, dict[str, Any]]],
                 owner: Iterable[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    people: dict[str, dict[str, Any]] = {}
    for o in owner:
        who = str(o.get("who") or "").strip()
        if who and o.get("gender") in ("female", "male"):
            people[key(who)] = {"who": who, "gender": o["gender"], "status": "owner", "pages": [], "quote": ""}
    for page, c in cast_obs:
        who = str(c.get("who") or "").strip()[:80]
        k = key(who)
        if not k:
            continue
        was = key(str(c.get("before") or ""))
        if was in people and k not in people and people[was]["status"] != "owner":
            # The narrator says: the same person, called differently from here on.
            e = people[k] = people.pop(was)
            e.setdefault("also", []).append(e["who"])
            e["who"] = who
        e = people.setdefault(k, {"who": who, "gender": None, "status": "unknown", "pages": [], "quote": "",
                                  "_stated": {}})
        if page and page not in e["pages"]:
            e["pages"].append(page)
        if c.get("look"):
            e["look"] = str(c["look"])[:120]  # the newest: clothes change
        if e["status"] == "owner":
            continue
        g = c.get("gender")
        if c.get("verified") and g in ("female", "male") and c.get("evidence") in ("text", "drawn"):
            e.setdefault("_stated" if c["evidence"] == "text" else "_shown", {}).setdefault(
                g, (page, str(c.get("quote") or "")[:80]))
    _same_person(people)
    out = []
    for e in people.values():
        stated, shown = e.pop("_stated", {}) or {}, e.pop("_shown", {}) or {}
        if e["status"] != "owner":
            if len(stated) == 1:
                g, (page, quote) = next(iter(stated.items()))
                e.update(gender=g, status="stated", quote=quote, stated_on=page)
            elif not stated and len(shown) == 1:
                g, (page, quote) = next(iter(shown.items()))
                e.update(gender=g, status="shown", quote=quote, stated_on=page)
            elif len(stated) > 1 or len(shown) > 1:
                e.update(gender=None, status="conflict")
        out.append(e)
    rank = {"owner": 0, "stated": 1, "shown": 2, "conflict": 3, "unknown": 4}
    out.sort(key=lambda e: (rank[e["status"]], -(max(e["pages"]) if e["pages"] else 0)))
    return out[:MAX_CAST]


def _same_person(people: dict[str, dict[str, Any]]) -> None:
    """"The blond person" and, once it is known, "the blond young woman" are one
    person: put together (in place). Not when two different people carry the same
    description, or when the pages disagree."""
    from .person_words import base

    groups: dict[str, list[str]] = {}
    for k, e in people.items():
        head = base(e["who"])[0]
        if head:
            groups.setdefault(head, []).append(k)
    for keys in groups.values():
        neutral = [k for k in keys if base(people[k]["who"])[1]]
        others = [k for k in keys if k not in neutral]
        # "The girl in the green dress" and "the young woman in the green dress"
        # (one person in the real answers of 26 Dec) - never a woman and a girl.
        if others and all(re.search(r"\b(?:girl|young woman)\b|लड़की|युवती", people[k]["who"], re.I) for k in others):
            neutral, others = [k for k in keys if k != others[-1]], others[-1:]
        genders = {g for k in keys for g in (*people[k].get("_stated", {}), *people[k].get("_shown", {}))}
        if len(keys) < 2 or not neutral or len(others) > 1 or len(genders) > 1 \
                or any(people[k]["status"] == "owner" for k in keys):
            continue
        first = people[others[0] if others else neutral[0]]
        for k in keys:
            e = people[k]
            if e is first:
                continue
            first["pages"] = sorted({*first["pages"], *e["pages"]})
            for kind in ("_stated", "_shown"):
                for g, v in e.get(kind, {}).items():
                    first.setdefault(kind, {}).setdefault(g, v)
            first.setdefault("also", []).append(e["who"])
            if e.get("look"):
                first.setdefault("look", e["look"])
            del people[k]


_GENDER_WORDS = {"female": "female (she/her; Hindi: feminine forms)", "male": "male (he/him; Hindi: masculine forms)"}


def gender_lines(facts: list[dict[str, Any]]) -> list[str]:
    if not facts:
        return []
    from .person_words import named

    lines = ["Gender of people seen so far - from words on the pages, or plainly drawn where that is said. "
             "Keep each person's own gender and call them by it on every page (a woman is never just \"a person\"); "
             "words on this page win over what was only drawn. For anyone not known, use their name or the same "
             "neutral description and no gendered words - but always say who it is, never leave the person out:"]
    for e in facts:
        # A description that is still neutral ("the blond person") gets the word
        # that is known now, and the narrator is told that it is the same person.
        now = named(e["who"], e.get("gender"), str(e.get("quote") or ""))
        old = [w for w in dict.fromkeys([e["who"], *e.get("also", [])]) if w != now]
        if old and e.get("gender"):
            e = {**e, "who": f"{now} (called {', '.join(chr(34) + w + chr(34) for w in old[:2])} before: the same person)"}
        if e["status"] == "owner":
            lines.append(f"- {e['who']}: {_GENDER_WORDS[e['gender']]} (confirmed by the reader)")
        elif e["status"] == "shown":
            lines.append(f"- {e['who']}: {_GENDER_WORDS[e['gender']]} (drawn on page {e.get('stated_on')}: "
                         f"\"{e.get('quote')}\"; no words say it yet)")
        elif e["status"] == "stated":
            lines.append(f"- {e['who']}: {_GENDER_WORDS[e['gender']]} (stated on page {e.get('stated_on')}: "
                         f"\"{e.get('quote')}\")")
        elif e["status"] == "conflict":
            lines.append(f"- {e['who']}: not settled (pages disagree) - stay neutral")
        else:
            lines.append(f"- {e['who']}: not stated yet - stay neutral")
        if e.get("look"):
            lines[-1] += f" - looks like: {e['look']}"
    if any(e.get("look") for e in facts):
        lines.append('"looks like" says who is who on the next page: whoever looks like that there has that name, and nobody else.')
    return lines


def build(trusted: Iterable[dict[str, Any]], observations: Iterable[tuple[int, str]],
          relations: Iterable[dict[str, Any]] = (), cast: Iterable[tuple[int, dict[str, Any]]] = (),
          owner_genders: Iterable[dict[str, Any]] = ()) -> dict[str, Any]:
    """Join trusted names and page observations by the rules above.

    ``trusted``: ``{"name", "level": "owner"|"confirmed", "pages"?}``.
    Returns ``{"names": [{"name", "level", "pages"}], "unresolved": [[a, b]],
    "relations": [...]}``."""
    names: dict[str, dict[str, Any]] = {}
    for t in trusted:
        n = usable_name(t.get("name")) if isinstance(t, dict) else None
        level = t.get("level") if isinstance(t, dict) else None
        if not n or level not in ("owner", "confirmed"):
            continue
        k = key(n)
        cur = names.get(k)
        pages = sorted({int(p) for p in (t.get("pages") or []) if isinstance(p, int) or str(p).isdigit()})
        if cur is None or _LEVELS.index(level) < _LEVELS.index(cur["level"]):
            names[k] = {"name": n, "level": level, "pages": pages}
        else:
            cur["pages"] = sorted(set(cur["pages"]) | set(pages))

    seen: dict[str, dict[str, Any]] = {}
    for page, raw in observations:
        n = usable_name(raw)
        if not n:
            continue
        k = key(n)
        e = seen.setdefault(k, {"name": n, "pages": set()})
        e["pages"].add(int(page))
    for k, e in seen.items():
        if k in names:
            names[k]["pages"] = sorted(set(names[k]["pages"]) | e["pages"])

    trusted_names = [v["name"] for v in names.values()]
    trusted_sets = {_word_set(t) for t in trusted_names}
    candidates = [e for k, e in seen.items() if k not in names and len(e["pages"]) >= MIN_PAGES
                  and _word_set(e["name"]) not in trusted_sets]
    # The same words in another order are one name: keep the form used on the
    # most pages (then the earliest), the others as "also written".
    by_set: dict[str, list[dict[str, Any]]] = {}
    for e in candidates:
        by_set.setdefault(_word_set(e["name"]), []).append(e)
    candidates = []
    for group in by_set.values():
        group.sort(key=lambda e: (-len(e["pages"]), min(e["pages"]), e["name"]))
        main = dict(group[0], pages=set().union(*(g["pages"] for g in group)),
                    aliases=[g["name"] for g in group[1:]])
        candidates.append(main)
    # A spelling close to a trusted name never competes with it.
    candidates = [e for e in candidates if not any(_close(e["name"], t) for t in trusted_names)]
    unresolved: list[list[str]] = []
    held: set[str] = set()
    for i, a in enumerate(candidates):
        for b in candidates[i + 1:]:
            if _close(a["name"], b["name"]):
                unresolved.append(sorted([a["name"], b["name"]]))
                held.update({key(a["name"]), key(b["name"])})
    for e in candidates:
        if key(e["name"]) not in held:
            names[key(e["name"])] = {"name": e["name"], "level": "established", "pages": sorted(e["pages"]),
                                     **({"aliases": e["aliases"]} if e.get("aliases") else {})}

    ordered = sorted(names.values(), key=lambda v: (_LEVELS.index(v["level"]),
                                                    (v["pages"] or [10**6])[0], v["name"].casefold()))
    kept = ordered[:MAX_NAMES]
    known = {key(v["name"]) for v in kept}
    rels: list[dict[str, Any]] = []
    for r in relations:
        if not isinstance(r, dict) or r.get("certainty") != "confirmed":
            continue
        a, b, rel = str(r.get("a") or "").strip(), str(r.get("b") or "").strip(), str(r.get("relation") or "").strip()
        if a and b and rel and key(a) in known and key(b) in known and len(rel) <= 60:
            rels.append({"a": a, "b": b, "relation": rel})
        if len(rels) >= MAX_RELATIONS:
            break
    out = {"names": kept, "unresolved": unresolved[:6], "relations": rels}
    facts = gender_facts(cast, owner_genders)
    if facts:
        out["cast"] = facts
    return out


_LEVEL_WORDS = {"owner": "confirmed by the reader", "confirmed": "confirmed on earlier pages",
                "established": "same name on earlier pages"}


def prompt_block(mem: dict[str, Any] | None) -> str:
    """The narrator's character note. Empty when nothing is known, so the
    prompt is then exactly as before."""
    if not mem or not (mem.get("names") or mem.get("unresolved") or mem.get("cast")):
        return ""
    if not (mem.get("names") or mem.get("unresolved")):
        return "\n".join(gender_lines(mem.get("cast") or []))
    lines = ["Characters already known in this story (from earlier pages). Use this ONLY for characters this "
             "page actually shows or names; never add a character because it is listed, and attribute a line "
             "to a listed character only with evidence on this page (speech-bubble tail, a name, a consistent "
             "speech style). When a listed character appears, refer to them by the same name every time, "
             "written in the narration language's script as before:"]
    for v in mem.get("names") or []:
        pages = v.get("pages") or []
        where = f"; pages {', '.join(str(p) for p in pages[:6])}" if pages else ""
        also = f"; also written {', '.join(v['aliases'])}: use {v['name']}" if v.get("aliases") else ""
        lines.append(f"- {v['name']} ({_LEVEL_WORDS.get(v['level'], v['level'])}{where}{also})")
    for r in mem.get("relations") or []:
        lines.append(f"- {r['a']} and {r['b']}: {r['relation']} (confirmed)")
    if mem.get("unresolved"):
        pairs = "; ".join(" / ".join(p) for p in mem["unresolved"])
        lines.append(f"Unresolved, possibly the same or different characters: {pairs}. Do not merge them or pick "
                     "one spelling without evidence on this page.")
    lines += gender_lines(mem.get("cast") or [])
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Sources for a library book (Story Mode, single pages, Reader regions)
# ---------------------------------------------------------------------------

def _read_items(path: Path) -> list[Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return data if isinstance(data, list) else []


def trusted_for_manga(manga_id: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(trusted names, relationships) from the reader's own entries and Story
    Intelligence memory. Failures mean "nothing trusted", never a guess."""
    trusted: list[dict[str, Any]] = []
    relations: list[dict[str, Any]] = []
    try:
        from . import user_data

        for p in user_data.get_book(manga_id).get("pronunciations") or []:
            if isinstance(p, dict) and p.get("term"):
                trusted.append({"name": p["term"], "level": "owner"})
    except Exception:  # noqa: BLE001
        pass
    try:
        from . import story_intel

        mem = story_intel.get_memory(manga_id)
        for c in mem.get("characters") or []:
            if not isinstance(c, dict):
                continue
            if c.get("edited_by_user"):
                level = "owner"
            elif c.get("certainty") == "confirmed":
                level = "confirmed"
            else:
                continue
            trusted.append({"name": c.get("name"), "level": level, "pages": c.get("pages") or []})
        relations = [r for r in mem.get("relationships") or [] if isinstance(r, dict)]
    except Exception:  # noqa: BLE001
        pass
    return trusted, relations


def for_manga(manga_id: str, lang: str, *, story_dir: Path | None = None) -> dict[str, Any]:
    """Character memory for one library book and narration language. Names are
    observed in that language's saved narration (every style), so spellings
    stay in the language the listener hears."""
    from . import story_service as ss

    base = (story_dir or ss.STORY_DIR) / manga_id
    obs: list[tuple[int, str]] = []
    cast: list[tuple[int, dict[str, Any]]] = []
    if base.is_dir() and re.fullmatch(r"[A-Za-z0-9_-]{1,40}", lang or ""):
        for f in sorted(base.glob(f"ai_narration_{lang}.json")) + sorted(base.glob(f"ai_narration_{lang}_*.json")):
            items = _read_items(f)
            obs += observations_from_items(items)
            cast += cast_from_items(items)
    trusted, relations = trusted_for_manga(manga_id)
    return build(trusted, obs, relations, cast, owner_genders_for_manga(manga_id))


def owner_genders_for_manga(manga_id: str) -> list[dict[str, Any]]:
    """Genders the reader set on Story Intelligence characters (``gender``:
    female/male on a character the reader edited). Nothing else counts."""
    try:
        from . import story_intel

        return [{"who": c.get("name"), "gender": str(c.get("gender")).lower()}
                for c in story_intel.get_memory(manga_id).get("characters") or []
                if isinstance(c, dict) and c.get("edited_by_user") and c.get("name")
                and str(c.get("gender") or "").lower() in ("female", "male")]
    except Exception:  # noqa: BLE001 - nothing trusted, never a guess
        return []


def block_for_manga(manga_id: str, lang: str) -> str:
    try:
        return prompt_block(for_manga(manga_id, lang))
    except Exception:  # noqa: BLE001 - memory is advice; never block narration
        return ""
