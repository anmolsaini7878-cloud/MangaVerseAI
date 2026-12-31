"""One spoken text for every voice (25 Dec).

Gemini gives a page's narration twice: "narration" as one text and "script"
in parts with speakers. Some voices speak the first, others (the browser's
voices, one voice per character) the second. Real answers were not the same in
both: 20 saved pages had only the dialogue in the script, so the narrator's
words were never heard with those voices, and one answer had two of three
lines in the script only. Here both are made whole from each other. Only words
Gemini itself gave for this page are used; nothing is written new."""
from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Any

GAP_LETTERS = 2        # fewer letters between two parts are punctuation or a stray sign
_OPENING = re.compile(r"""(^|\s)["'“‘«「『(]+\W*$""")  # the quotation mark (and "...") of the part that follows
MOSTLY = 0.9           # this much of one text is found in the other: it is contained in it


def _index(text: str) -> tuple[str, list[int]]:
    """The letters of ``text`` (vowel signs too: "हं" is not "हैं") and where each one stands."""
    letters, at = [], []
    for i, ch in enumerate(text):
        for c in unicodedata.normalize("NFKC", ch).casefold():
            if c.isalnum() or unicodedata.category(c)[0] == "M":
                letters.append(c)
                at.append(i)
    return "".join(letters), at


def _inside_word(text: str, i: int) -> bool:
    """Is position ``i`` (the start of a slice, or just after its end) in the middle of a word?"""
    return 0 < i < len(text) and unicodedata.category(text[i - 1])[0] in "LMN" and unicodedata.category(text[i])[0] in "LMN"


def _find(text: str, letters: str, at: list[int], part: str, pos: int) -> tuple[int, int] | None:
    """Where the letters of ``part`` stand as whole words, from letter ``pos`` on."""
    k = letters.find(part, pos)
    while k >= 0:
        end = at[k + len(part) - 1] + 1
        if not _inside_word(text, at[k]) and not _inside_word(text, end):
            return k, end
        k = letters.find(part, k + 1)
    return None


def _share(part: str, whole: str) -> float:
    if not part:
        return 1.0
    if part in whole:
        return 1.0
    m = difflib.SequenceMatcher(None, part, whole, autojunk=False)
    return sum(b.size for b in m.get_matching_blocks() if b.size >= 3) / len(part)


def _filled(narration: str, letters: str, at: list[int], parts: list[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """The parts with the narrator's words between them; None when a part does
    not stand in the narration word for word and in order."""
    out: list[dict[str, Any]] = []
    pos = start = 0  # the next letter, the next character

    def narrator(to: int) -> None:
        gap = narration[start:to]
        while gap and not gap[0].isalnum():
            gap = gap[1:]
        gap = _OPENING.sub("", gap).rstrip()
        if sum(c.isalnum() for c in gap) >= GAP_LETTERS:
            out.append({"speaker": None, "text": gap, "kind": "narration", "tone": "neutral"})

    for p in parts:
        key = _index(str(p["text"]))[0]
        if key:
            hit = _find(narration, letters, at, key, pos)
            if hit is None:
                return None
            narrator(at[hit[0]])
            pos, start = hit[0] + len(key), hit[1]
        out.append(p)
    narrator(len(narration))
    return out


def whole(narration: str, script: Any) -> tuple[str, list[dict[str, Any]]]:
    """``narration`` and ``script`` so that every voice speaks all of it."""
    narration = str(narration or "").strip()
    parts = [p for p in script or [] if isinstance(p, dict) and str(p.get("text") or "").strip()] if isinstance(script, list) else []
    if not parts or not narration:
        return narration, parts
    letters, at = _index(narration)
    said = "".join(_index(str(p["text"]))[0] for p in parts)
    if not letters or not said or letters == said:
        return narration, parts
    if len(said) < len(letters):
        filled = _filled(narration, letters, at, parts)
        if filled is not None:
            return narration, filled
        if len(said) < MOSTLY * len(letters) and all(_share(_index(str(p["text"]))[0], letters) >= MOSTLY for p in parts):
            return narration, []  # not word for word: one voice reads the whole narration
        return narration, parts
    if len(letters) < MOSTLY * len(said) and _share(letters, said) >= MOSTLY:
        return " ".join(str(p["text"]).strip() for p in parts), parts
    return narration, parts


_CLOSING = "\"'”’»」』)]"
NOTE = "Read from Gemini's own list of the page's lines, because its narration had left it out"


def _covered(part: str, whole: str) -> bool:
    return bool(part) and _share(part, whole) >= 0.6


_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _figures(text: str) -> set[str]:
    """The numbers that carry something (10 and more, or with a decimal point), "3,149" = "3149"."""
    t = "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() and unicodedata.digit(c, None) is not None else c for c in text)
    out = set()
    for m in _NUMBER.findall(t):
        m = re.sub(r",(?=\d{2,3}(?:\D|$))", "", m)
        if len(m) > 1:
            out.add(m)
    return out


def figures_told(d: dict[str, Any], spoken: str) -> bool:
    """A list or a table on a screen that the narrator told in own words: every
    one of its numbers is in the spoken text. Real answer of 25 Dec: "Chapter 1389,
    1388, 1387, 1386... हर एक chapter पर सिर्फ एक view" was told, and the same list was
    then read once more, row by row. Never for speech or a thought, and only with
    at least two such numbers (one can be there by chance)."""
    if str(d.get("type") or "spoken") != "narration" or str(d.get("speaker") or "").strip():
        return False
    want = _figures(_said(d))
    return len(want) >= 2 and want <= _figures(spoken)


_PAIR = re.compile(r"(?<=\d)[ \t]+(?=[^\W\d][^\d:\n,]*:)")  # "comments: 1 views: 1"


def _rows(text: str) -> str:
    """The rows of a list, one after another for the ear: rows that differ only
    in their first number are said together, with every number kept. "Chapter
    1385 comments: 1 views: 1 / Chapter 1384 comments: 1 views: 1" is heard as
    "Chapter 1385, 1384: comments: 1, views: 1"."""
    out: list[tuple[str, list[str], str]] = []
    for row in (r.strip() for r in text.split("\n")):
        if not row:
            continue
        m = _NUMBER.search(row)
        head, first, rest = (row[:m.start()], [m.group()], row[m.end():]) if m else (row, [], "")
        if out and first and out[-1][1] and (out[-1][0], out[-1][2]) == (head, rest):
            out[-1][1].extend(first)
        else:
            out.append((head, first, rest))
    said = []
    for head, numbers, rest in out:
        if len(numbers) > 1 and rest[:1].isspace():
            rest = ": " + rest.lstrip()
        said.append(re.sub(r"\s*\|\s*", ", ", _PAIR.sub(", ", head + ", ".join(numbers) + rest)))
    return ", ".join(said)


def _is_line(d: Any) -> bool:
    return isinstance(d, dict) and str(d.get("type") or "spoken") in ("spoken", "thought", "narration")


def _said(d: dict[str, Any]) -> str:
    return str(d.get("translation") or d.get("text") or "").strip()


def _quoted(text: str) -> str:
    if _NUMBER.search(text):
        text = re.sub(r"(?<=\w)[ \t]*\n\s*(?=\w)", ", ", text)
    return "\"" + text.strip("\"“”") + "\""


def voice_left_out(data: dict[str, Any], foreign: Any = None) -> list[str]:
    """Lines Gemini read on the page and translated ("dialogue") but put in
    neither spoken text: they are said where they belong, after the line before
    them, in Gemini's own words with the speaker it named. In place; returns
    the lines added. Not added (they keep their warning): a line Gemini itself
    was unsure of or saw cut off, one that is spoken in its original wording,
    one ``foreign`` finds in another script, and one with no place next to a
    spoken line."""
    if data.get("cut_before") or data.get("begun_before"):
        return []
    lines = [d for d in data.get("dialogue") or [] if _is_line(d)]
    unsure = _index(" ".join(str(u) for u in data.get("uncertain") or []
                            if not str(u).startswith("Not voiced in the narration")))[0]
    added: list[str] = []
    for i, d in enumerate(lines):
        narration = str(data.get("narration") or "")
        letters, at = _index(narration)
        script = data.get("script") if isinstance(data.get("script"), list) else []
        parts = [_index(str(p.get("text") or ""))[0] if isinstance(p, dict) else "" for p in script]
        if script and "".join(parts) != letters:
            return added  # the two differ: a place in one says nothing about the other
        said, original = _index(_said(d))[0], _index(str(d.get("text") or ""))[0]
        if len(said) < 2 or not letters or _covered(said, letters) or _covered(original, letters) or figures_told(d, narration):
            continue
        if original and original in unsure or said in unsure or (foreign is not None and foreign(_said(d))):
            continue

        def place(j: int) -> tuple[int, int] | None:
            key = _index(_said(lines[j]))[0]
            k = letters.find(key) if key else -1
            return (k, k + len(key)) if k >= 0 and letters.count(key) == 1 else None
        before, after = place(i - 1) if i else None, place(i + 1) if i + 1 < len(lines) else None
        same = lines[i - 1 if before else i + 1].get("speaker") == d.get("speaker") if before or after else False
        if before:
            k = before[1]
        elif after:
            # The same person goes on speaking: right before their line. Somebody
            # else: before the narrator's words that lead to it.
            k = after[0]
            if not same:
                total = 0
                starts = []
                for p in parts:
                    starts.append(total)
                    total += len(p)
                n = next((n for n, s in enumerate(starts) if s == k), None)
                if n is None:
                    continue
                k = starts[n - 1] if n and not script[n - 1].get("speaker") else k
        else:
            continue
        if script:
            total, n = 0, 0
            while n < len(parts) and total < k:
                total += len(parts[n])
                n += 1
            if total != k:
                continue  # inside a part
        who = str(d.get("speaker") or "").strip()
        # The rows of a list are separate for the ear as well; rows that are alike are
        # said together when it is a list on a screen and not somebody's words.
        rows = _rows(_said(d).strip("\"“”"))
        if "\n" in _said(d) and figures_told(d, rows):
            quote = f"\"{rows}\""
        else:
            quote = _quoted(_said(d))
        if d.get("from_page") and str(d.get("type")) == "narration":
            quote = _said(d)  # the storyteller's own sentence, nobody's words
        text = quote if same or not who else f"{who}: {quote}"
        pos = at[k] if k < len(at) else len(narration)
        if before:
            pos = at[k - 1] + 1
            while pos < len(narration) and not narration[pos].isspace() and not narration[pos].isalnum():
                pos += 1
        else:
            while pos > 0 and narration[pos - 1] in "\"'“‘«「『([":
                pos -= 1
        data["narration"] = f"{narration[:pos].rstrip()} {text} {narration[pos:].lstrip()}".strip()
        if script:
            data["script"] = [*script[:n], {"speaker": who or None, "text": text, "kind":
                              {"spoken": "dialogue", "thought": "thought"}.get(str(d.get("type") or "spoken"), "narration"),
                              "tone": "neutral"}, *script[n:]]
        added.append(_said(d))
    return added


def complete_saved(data: dict[str, Any], foreign: Any = None) -> None:
    """A saved answer as it is spoken today (in place, the file stays as it is):
    narration and script completed from each other, lines left out are said, and
    the old warning that they are not heard goes. ``foreign``: as above."""
    make_whole(data)
    added = voice_left_out(data, foreign)
    if not added:
        return
    if data.get("unvoiced_lines"):
        data["unvoiced_lines"] = [x for x in data["unvoiced_lines"] if x not in added]
    old = {f"Not voiced in the narration: {x}" for x in added}
    data["uncertain"] = [*(u for u in data.get("uncertain") or [] if u not in old), *(f"{NOTE}: {x}" for x in added)]


def make_whole(data: dict[str, Any]) -> bool:
    """The same for one answer, in place; True when something was completed."""
    before = (data.get("narration"), data.get("script"))
    if not isinstance(before[1], list) or not before[1]:
        return False
    narration, script = whole(str(before[0] or ""), before[1])
    if narration == str(before[0] or "").strip() and script == before[1]:
        return False
    data["narration"], data["script"] = narration, script
    return True
