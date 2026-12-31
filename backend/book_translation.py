"""Books Reader: translate a book section for narration (Gemini, text only).

Efficiency (master prompt Part 9): a section is translated in a few large,
numbered batches (not one request per paragraph); every finished batch is
cached on disk under a content key (source text + target + model + prompt
version), so a retry, a re-import, another device or a voice change never pays
again, and a failed section keeps the batches that already succeeded. While
Gemini's daily quota is used up, no request is sent at all.

Honesty: the output must have exactly one translation per source paragraph and
be in the target language. Paragraphs that are not are asked for once more, by
themselves; the good ones are kept, and nothing untranslated is passed on. Book text only; no images are sent.
"""
from __future__ import annotations

import contextvars
import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from typing import Any

from . import api_usage
from . import book_names, books, gemini_limits, gemini_quota, line_check, title_lines
from . import story_service as ss
from .settings import settings_service

PROMPT_VERSION = 1
# Characters of source text per request. Large enough that a typical web-novel
# chapter needs 1-2 requests, small enough to stay well inside output limits.
# A batch whose reply is cut short is split in two once (bounded).
MAX_BATCH_CHARS = 8000
TARGETS = ss.SUPPORTED_LANGUAGES
_LANG_NAME = {**ss.LANGUAGE_LABELS, "zh": "Mandarin Chinese (Simplified Chinese characters)"}
# Source languages named in the prompt (a known source translates better than
# "the original language"). Not part of the cache key: earlier translations
# stay valid.
_SOURCE_NAME = {**_LANG_NAME, "ja": "Japanese", "zh": "Chinese", "ko": "Korean", "es": "Spanish"}
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()

_PROMPT = """You are translating a published book so it can be read aloud to a listener.
Translate the numbered paragraphs below from {source} into {target}.{script}

{language}

Rules:
- Translate EVERY paragraph completely and faithfully: same meaning, same events, same
  speaker for each line of dialogue, same tone and emotion. Never summarise, skip,
  merge, split, explain or add anything.
- Every person stays who they are: a girl is लड़की in Hindi, a woman महिला, a man आदमी, a boy
  लड़का, and so in every language - never a general word like "person"/"व्यक्ति" where the text
  says or clearly implies more. Work out from the whole passage whether each person is a woman
  or a man (pronouns, titles, relations, forms of address); if the text leaves it open, leave
  it open too, never assume. Verbs and adjectives agree with that person, also in their own
  quoted words (a woman says "मैं जाऊँगी"). Relations, ranks, titles and the respect shown
  between two people (तू/तुम/आप) stay as the text has them.
- Keep singular and plural, negation, questions, tense, and how certain something is. Use the
  meaning a word has in this passage, not its most common one, and say idioms the way a native
  speaker of {target} would, never word for word.
- Keep character names, place names and cultivation/world terms consistent; keep
  names as names (do not translate their meaning).
- Keep quotation marks around dialogue.{glossary}
- Return ONLY valid JSON: {{"paragraphs": ["...", "..."]}} with exactly {n} strings,
  where string i is the translation of paragraph i.

Book: {title}
Section: {section}
{before}
Paragraphs (JSON):
{items}
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:24]


def batches(paragraphs: list[str], limit: int | None = None) -> list[tuple[int, int]]:
    """Deterministic [start, end) ranges of consecutive paragraphs."""
    limit = limit or MAX_BATCH_CHARS
    out: list[tuple[int, int]] = []
    start, size = 0, 0
    for i, p in enumerate(paragraphs):
        if i > start and size + len(p) > limit:
            out.append((start, i))
            start, size = i, 0
        size += len(p)
    if start < len(paragraphs):
        out.append((start, len(paragraphs)))
    return out


def _batch_key(texts: list[str], target: str, model: str) -> str:
    return _sha(json.dumps([texts, target, model, PROMPT_VERSION], ensure_ascii=False))


def _store_path(book_id: str, target: str):
    return books._book_dir(book_id) / "translations" / f"{target}.json"  # noqa: SLF001


def _load_store(book_id: str, target: str) -> dict[str, Any]:
    data = books._read_json(_store_path(book_id, target), {})  # noqa: SLF001
    return data if isinstance(data, dict) else {}


def _parse(text: str, n: int) -> list[str] | None:
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t.split("\n", 1)[1] if "\n" in t else t
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(t[start:end + 1])
    except ValueError:
        return None
    paras = data.get("paragraphs") if isinstance(data, dict) else None
    if not isinstance(paras, list) or len(paras) != n:
        return None
    out = [str(p).strip() for p in paras]
    return out if all(out) else None


def _finished_paragraphs(text: str, n: int) -> list[str]:
    """The paragraphs that had arrived whole when an answer broke off."""
    at = (text or "").find('"paragraphs"')
    at = text.find("[", at) if at >= 0 else -1
    out: list[str] = []
    pos, decode = at + 1, json.JSONDecoder().raw_decode
    while 0 < pos < len(text) and len(out) < n:
        while pos < len(text) and text[pos] in " \r\n\t,":
            pos += 1
        if pos >= len(text) or text[pos] != '"':
            break
        try:
            para, pos = decode(text, pos)
        except ValueError:
            break
        if not para.strip():
            break
        out.append(para.strip())
    return out


class _Arriving:
    """Listener of a streamed translation: remembers what has arrived."""

    def __init__(self) -> None:
        self.text = ""
        self._quotes = 0

    @property
    def kept(self) -> int:
        return len(_finished_paragraphs(self.text, 1))

    def __call__(self, text: str) -> None:
        self.text = text
        use, quotes = _USE_ARRIVING.get(), text.count('"')
        if use is not None and quotes != self._quotes:
            self._quotes = quotes
            use(text)


# Set around one request: called with the whole text so far when a string ended.
_USE_ARRIVING: contextvars.ContextVar[Any] = contextvars.ContextVar("translation_arriving", default=None)
# Checked paragraphs of translations that are being made right now, by lock key:
# reading starts with the first of them instead of after the last (26 Dec).
_arrived: dict[str, list[str | None]] = {}


def arrived(lock_key: str) -> list[str | None]:
    """The finished paragraphs of a running translation (never waits, never asks)."""
    return list(_arrived.get(lock_key) or [])


def in_target_language(src: list[str], out: list[str], target: str) -> bool:
    """Deterministic check that the batch really is in the target language."""
    if target == "hi":
        # Hindi narration is Devanagari (with some English words): a batch with
        # no Devanagari at all was not translated.
        words = sum(len(re.findall(r"[^\W\d_]{2,}", s)) for s in src)
        return words < 2 or any(re.search(r"[\u0900-\u097F]", p) for p in out)
    if any(ss.foreign_runs(p, target) for p in out):
        return False
    # Latin letters are allowed inside Japanese, Chinese and Korean (names), and
    # Spanish shares them with English: a reply left in the source language
    # would pass the check above.
    own = {"ja": r"[\u3040-\u30FF]", "zh": r"[\u4E00-\u9FFF]", "ko": r"[\uAC00-\uD7A3]"}.get(target)
    if own:
        return sum(len(re.findall(r"[^\W\d_]{2,}", s)) for s in src) < 2 or any(re.search(own, p) for p in out)
    if target == "es":
        return [p.strip() for p in out] != [p.strip() for p in src] or sum(len(s.split()) for s in src) < 6
    return True


def bad_lines(src: list[str], out: list[str], target: str, titles: list[bool], *, source: str = "",
              strict: bool = True, whole: bool = True) -> dict[int, str]:
    """Which paragraphs of an answer may not be used, and why (line_check).
    ``whole``: the answer is complete, so the group rule applies as well."""
    bad: dict[int, str] = {}
    for i, (s, o) in enumerate(zip(src, out)):
        why = line_check.problem(s, o, target, title=titles[i], source=source, strict=strict, alone=len(src) == 1)
        if not why and i and len(o) > 40 and o == out[i - 1] and s != src[i - 1]:
            why = "incomplete"  # the paragraph before, once more
        if why:
            bad[i] = why
    if whole and not bad:
        kept = [titles[i] and line_check.title_kept(s, o, target) for i, (s, o) in enumerate(zip(src, out))]
        rest = [i for i, k in enumerate(kept) if not k]
        if rest and not in_target_language([src[i] for i in rest], [out[i] for i in rest], target):
            bad = {i: "language" for i in rest}
    return bad


def _why_refused(text: str, out: list[str] | None, n: int) -> str:
    """format | count | language - for the message and the log, never the text."""
    if out is not None:
        return "language"
    start, end = (text or "").find("{"), (text or "").rfind("}")
    try:
        paras = json.loads(text[start:end + 1]).get("paragraphs") if 0 <= start < end else None
    except (ValueError, AttributeError):
        paras = None
    return "count" if isinstance(paras, list) else "format"


_REFUSED = {
    "language": "Gemini left part of the text untranslated",
    "incomplete": "Gemini left out part of a paragraph",
    "count": "Gemini's reply did not contain one complete translation per paragraph",
    "format": "Gemini's reply was cut short or not in the expected form",
}


def _call(prompt: str, api_key: str, model: str) -> dict[str, Any]:
    """One Gemini text request via the shared retry/quota path; reports the
    provider's own token counts when it returns them."""
    usage: dict[str, Any] = {}
    problem: list[str | None] = [None]

    def call() -> str:
        client = ss._client(api_key)  # noqa: SLF001 - one shared client, not one per request (~0.3 s each)
        resp = gemini_limits.generate_content(client, model=model, contents=prompt)
        api_usage.capture(resp)
        problem[0] = ss._reply_problem(resp)  # noqa: SLF001
        meta = getattr(resp, "usage_metadata", None)
        if meta is not None:
            usage["input_tokens"] = getattr(meta, "prompt_token_count", None)
            usage["output_tokens"] = getattr(meta, "candidates_token_count", None)
        return (getattr(resp, "text", "") or "").strip()

    arriving = _Arriving()
    tok = gemini_limits.ON_TEXT.set(arriving)
    try:
        with api_usage.feature("book_translation"):
            res = ss._gemini_call_with_retry(call, op="translation", model=model)  # noqa: SLF001
    finally:
        gemini_limits.ON_TEXT.reset(tok)
    if not res.get("ok"):
        return {**res, "partial_text": arriving.text} if arriving.text else res
    if problem[0] == "content_blocked":  # Google stopped it: a second request would be stopped as well
        api_usage.note_unusable("book_translation")
        return {"ok": False, "error": "content_blocked", "partial_text": res["value"],
                "message": "Gemini's own content rules stopped its answer. "
                           "Asking again usually gives the same; the original text can be read."}
    return {"ok": True, "text": res["value"], "usage": usage}


def quota_blocked() -> dict[str, Any] | None:
    """The saved quota state says the daily quota is used up and its reset time
    has not passed: no request may be sent."""
    st = gemini_quota.status(settings_service.get().gemini_model)
    if st.get("state") != "exhausted" or st.get("quota_type") != "RPD":
        return None
    reset = st.get("reset_at")
    try:
        if reset and datetime.fromisoformat(reset) <= datetime.now(timezone.utc):
            return None
    except ValueError:
        return None
    return st


def _availability() -> str | None:
    s = settings_service.get()
    if not s.gemini_api_key:
        return "No Gemini API key is configured. Add one in Settings → AI Provider."
    if not getattr(s, "gemini_enabled", True):
        return "Gemini is disabled in Settings → AI Provider."
    if not ss.GEMINI_AVAILABLE:
        return "The Gemini SDK is not installed."
    return None


def translate_section(book_id: str, index: int, target: str, *, cached_only: bool = False) -> dict[str, Any]:
    """Translated paragraphs of one book section, from cache or Gemini."""
    book = books._load(book_id)  # noqa: SLF001 - raises 404 for unknown ids
    chapters = book.get("chapters") or []
    if not 0 <= index < len(chapters):
        return {"ok": False, "error_code": "not_found", "error": "Section not found."}
    if target not in TARGETS:
        return {"ok": False, "error_code": "unsupported_target",
                "error": f"Book narration can be translated to: {', '.join(TARGETS)}."}
    source = (book.get("language") or "")[:2].lower()
    paragraphs: list[str] = chapters[index]["paragraphs"]
    base = {"book_id": book_id, "index": index, "target": target, "source_language": source or "unknown"}
    if source == target:
        return {**base, "ok": True, "same_language": True, "paragraphs": paragraphs, "cached": True}
    if books.is_accessibility_only(book):
        # Text taken under a PDF's accessibility-only permission stays on this
        # computer: it is never sent to an online service (owner decision).
        return {**base, "ok": False, "error_code": "accessibility_only",
                "error": "This PDF allows its text to be used only for accessible reading on this computer, so it "
                         "is not sent to Gemini for translation. Read it in its own language, or open it as pages."}

    try:
        res = translate_paragraphs(
            paragraphs, book.get("language") or source, target, store_path=_store_path(book_id, target),
            lock_key=f"{book_id}:{index}:{target}",
            title=book.get("title", ""), section=chapters[index]["title"], known_titles=(book.get("author"),),
            glossary=lambda texts: book_names.glossary_for(book_id, texts, target), cached_only=cached_only)
    except OSError:
        res = STORE_BUSY
    return {**base, **res}


_SCRIPT_NOTE = {"zh-Hans": " The Chinese text is written in Simplified Chinese characters (zh-Hans).",
                "zh-Hant": " The Chinese text is written in Traditional Chinese characters (zh-Hant); read it as "
                           "Traditional Chinese, never as Simplified."}


def _source_name(source: str | None) -> str:
    """The source language named in the prompt (two-letter family, as before)."""
    return _SOURCE_NAME.get((source or "")[:2].lower(), "the book's original language")


def _script_note(source: str | None) -> str:
    """One extra sentence naming the Chinese script when the book's language
    tag states it (zh-TW -> Traditional); empty otherwise, so every other
    prompt is unchanged. Cached batches are keyed by text, target, model and
    prompt version, so nothing is translated again."""
    from . import book_language

    return _SCRIPT_NOTE.get(book_language.canonical(source) or "", "")


def _before(paragraphs: list[str], first: int, ready: list[str | None]) -> str:
    """The text right before this batch, so "she" and "the man" stay the people
    they were. Not part of the key a translation is kept under."""
    rows: list[str] = []
    size = 0
    for i in range(first - 1, -1, -1):
        size += len(paragraphs[i]) + len(ready[i] or "")
        if len(rows) == 6 or size > 2400:
            break
        rows.insert(0, json.dumps({"text": paragraphs[i], **({"translated": ready[i]} if ready[i] else {})}, ensure_ascii=False))
    return ("\nWhat comes right before (only so that you know who is who and how names were written; do NOT "
            "translate it again, it is not one of the numbered paragraphs):\n" + "\n".join(rows) + "\n") if rows else ""


_AGAIN = "\n- An earlier answer left these paragraphs untranslated or incomplete. Every one of them must be in {target}."


def _save_store(path: Any, store: dict[str, Any]) -> None:
    with books._lock:  # noqa: SLF001
        books._write_json(path, store)  # noqa: SLF001


def _some(paragraphs: list[str], a: int, b: int, done: dict[str, list[str]], target: str, model: str) -> list[str]:
    """The good paragraphs of an answer that was not good as a whole ("" = missing)."""
    from .settings import SUPPORTED_GEMINI_MODELS

    for m in (model, *SUPPORTED_GEMINI_MODELS):
        got = done.get("some:" + _batch_key(paragraphs[a:b], target, m))
        if got and len(got) == b - a:
            return list(got)
    return [""] * (b - a)


def _ask(paragraphs: list[str], work: list[tuple[int, int]], done: dict[str, list[str]], ready: list[str | None],
         stats: dict[str, Any], save: Any, *, source: str, target: str, model: str, titles: list[bool], strict: bool,
         title: str, section: str, glossary: Any) -> dict[str, Any] | None:
    """Ask for the batches in ``work``. None when all are done, else the failure.
    A batch costs one request; when its answer cannot be read it is halved once,
    when single paragraphs are not good only those are asked for once more."""
    from . import narration_log

    api_key = settings_service.get().gemini_api_key
    second: set[tuple[int, int]] = set()  # had its second chance
    kana = "kana" in ss.NARRATION_SCRIPTS.get(target, frozenset({"latin"}))

    def clean(lines: list[str]) -> list[str]:
        if kana:
            return lines
        # A stray Japanese long-vowel mark ("चूー") is not untranslated text.
        from .narration_checks import clean_spoken_marks

        return [clean_spoken_marks(p) for p in lines]

    while work:
        a, b = work.pop(0)
        key = _batch_key(paragraphs[a:b], target, model)
        have = _some(paragraphs, a, b, done, target, model)
        at = [i for i in range(a, b) if not have[i - a]]
        for i in range(a, b):
            ready[i] = have[i - a] or ready[i]
        texts, marks = [paragraphs[i] for i in at], [titles[i] for i in at]
        names = glossary(texts) if glossary else ""
        prompt = _PROMPT.format(
            glossary=(("\n- Write these names exactly like this, in every chapter:\n" + names) if names else "")
            + (_AGAIN.format(target=_LANG_NAME[target]) if any(have) else ""),
            source=_source_name(source), target=_LANG_NAME[target], script=_script_note(source),
            language=ss.language_instruction(target), n=len(texts), title=title, before=_before(paragraphs, at[0], ready),
            section=section,
            items=json.dumps([{"i": i, "text": t} for i, t in enumerate(texts)], ensure_ascii=False))

        def use(text: str) -> None:
            part = clean(_finished_paragraphs(text, len(texts)))
            bad = bad_lines(texts[:len(part)], part, target, marks, source=source, strict=strict, whole=False)
            for n, line in enumerate(part):
                if n not in bad:
                    ready[at[n]] = line

        t0 = time.perf_counter()
        tok = _USE_ARRIVING.set(use)
        try:
            res = _call(prompt, api_key, model)
        finally:
            _USE_ARRIVING.reset(tok)
        stats["requests"] += 1
        stats["ms"] += round((time.perf_counter() - t0) * 1000)
        if not res.get("ok"):
            # What had arrived whole before the answer broke off is kept;
            # the next try asks only for the rest.
            part = clean(_finished_paragraphs(res.get("partial_text") or "", len(texts)))
            bad = bad_lines(texts[:len(part)], part, target, marks, source=source, strict=strict)
            part = part[:min(bad)] if bad else part
            if part and any(have):
                for n, line in enumerate(part):
                    have[at[n] - a] = line
                done["some:" + key] = have
            elif 0 < len(part) < len(texts):
                done[_batch_key(texts[:len(part)], target, model)] = part
                done["cut:" + key] = [str(len(part))]
            return {"error_code": res.get("error", "gemini_call_failed"),
                    "error": res.get("message") or res.get("detail") or "Gemini request failed.",
                    "quota": res.get("quota"), "retry_after_s": res.get("retry_after_s"),
                    "not_sent": bool(res.get("not_sent"))}
        for k in ("input_tokens", "output_tokens"):
            stats[k] += int(res["usage"].get(k) or 0)
        out = _parse(res["text"], len(texts))
        bad = {}
        if out is not None:
            out = clean(out)
            bad = bad_lines(texts, out, target, marks, source=source, strict=strict)
            for n, i in enumerate(at):
                ready[i] = have[i - a] = "" if n in bad else out[n]
                ready[i] = ready[i] or None
            if not bad:
                done[key] = have
                done.pop("some:" + key, None)
                save()
                continue
            if any(have):
                done["some:" + key] = have
        why = _why_refused(res["text"], out, len(texts)) if out is None else "language" if "language" in bad.values() else "incomplete"
        api_usage.note_unusable("book_translation")
        narration_log.event("reply_refused", reason=why, paragraphs=len(texts), titles=sum(marks), refused=len(bad) or len(texts))
        if (a, b) not in second and len(texts) > 1:
            second.add((a, b))
            if out is not None:
                work.insert(0, (a, b))
                continue
            if not any(have):
                mid = (a + b) // 2  # cut short or miscounted: try two halves once
                second.update({(a, mid), (mid, b)})
                work[:0] = [(a, mid), (mid, b)]
                continue
        return {"error_code": "bad_translation", "reason": why,
                "error": _REFUSED[why] + ", so that part was not used. Press Retry, or read the original."}
    return None


def translate_paragraphs(paragraphs: list[str], source: str, target: str, *, store_path: Any, lock_key: str,
                         title: str = "", section: str = "", glossary: Any = None,
                         headings: Any = (), known_titles: Any = (), strict: bool = True,
                         cached_only: bool = False) -> dict[str, Any]:
    """Batched, cached, quota-aware translation of ordered paragraphs (shared by
    Books and Magic Copy-Paste). ``store_path``: where finished batches are kept
    (content-addressed by text + target + model + prompt version).
    ``headings``: positions the page itself marks as headings; ``known_titles``:
    further names of this text. They only decide what may stay unchanged.
    ``strict=False``: the text comes with pictures and may contain a website's
    own menus, so only clear sentences are held to be story text."""
    marked = set(headings)
    titles = [title_lines.is_title(p, marked=i in marked, known=(title, section, *known_titles))
              for i, p in enumerate(paragraphs)]
    model = settings_service.get().gemini_model or "gemini-3.6-flash"
    ranges = batches(paragraphs)
    with _locks_guard:
        lock = _locks.setdefault(lock_key, threading.Lock())
    # The same section is never requested twice at once (a long wait is logged).
    with gemini_limits.waited_lock(lock, workflow="magic_copy_paste" if lock_key.startswith("magic:") else "books",
                                   op="translation", key=lock_key):
        store = _read_store(store_path)
        done: dict[str, list[str]] = store.setdefault("batches", {})
        keys = [_batch_key(paragraphs[a:b], target, model) for a, b in ranges]
        missing = [(r, k) for r, k in zip(ranges, keys)
                   if _resolve(paragraphs, r[0], r[1], done, target, model) is None]
        stats = {"requests": 0, "cached_batches": len(ranges) - len(missing), "batches": len(ranges),
                 "input_tokens": 0, "output_tokens": 0, "ms": 0}
        if not cached_only:
            # Batches a translation request was answered from without a request.
            api_usage.note_cache_hit("book_translation", stats["cached_batches"])
        if missing and cached_only:
            return {"ok": False, "cached": False, "error_code": "not_cached",
                    "error": "This section has not been translated yet.", "stats": stats}
        for (a, b), k in list(missing):
            # Only names the voice can say as they are: nothing to translate, so
            # no request, no quota and no wait (26 Dec: 29 s for one title).
            if all(titles[i] and line_check.title_kept(paragraphs[i], paragraphs[i], target) for i in range(a, b)):
                done[k] = [p.strip() for p in paragraphs[a:b]]
                missing.remove(((a, b), k))
        if missing:
            reason = _availability()
            if reason:
                return {"ok": False, "available": False, "error_code": "unavailable", "error": reason}
            blocked = quota_blocked()
            if blocked:
                return {"ok": False, "error_code": "quota_exhausted", "quota": blocked,
                        "error": "Gemini's daily quota is used up, so nothing was sent. Already translated "
                                 "sections still work; try again after the reset."}
            ready: list[str | None] = [None] * len(paragraphs)
            for a, b in ranges:
                ready[a:b] = _resolve(paragraphs, a, b, done, target, model) or [None] * (b - a)
            _arrived[lock_key] = ready
            try:
                problem = _ask(paragraphs, [x for (a, b), _k in missing for x in _open_parts(paragraphs, a, b, done, target, model)],
                               done, ready, stats, lambda: _save_store(store_path, store), source=source, target=target,
                               model=model, titles=titles, strict=strict, title=title, section=section, glossary=glossary)
            finally:
                if _arrived.get(lock_key) is ready:
                    del _arrived[lock_key]
            if problem:
                _save_stats_at(store_path, store, stats)
                return {"ok": False, **problem, "stats": stats}
        # Assemble from cache (half-batches too, after a split).
        result = _assemble(paragraphs, ranges, done, target, model)
        _save_stats_at(store_path, store, stats)
        if result is None:
            return {"ok": False, "error_code": "bad_translation", "stats": stats,
                    "error": "The translation is incomplete. Press Retry."}
        return {"ok": True, "paragraphs": result, "cached": stats["requests"] == 0,
                "model": model, "stats": stats}


def _assemble(paragraphs: list[str], ranges: list[tuple[int, int]], done: dict[str, list[str]],
              target: str, model: str) -> list[str] | None:
    out: list[str] = []
    for a, b in ranges:
        got = _resolve(paragraphs, a, b, done, target, model)
        if got is None:
            return None
        out.extend(got)
    return out if len(out) == len(paragraphs) else None


def _cut_at(paragraphs: list[str], a: int, b: int, done: dict[str, list[str]], target: str, model: str) -> int:
    """How many paragraphs of this batch an earlier, broken-off answer gave."""
    from .settings import SUPPORTED_GEMINI_MODELS

    for m in (model, *SUPPORTED_GEMINI_MODELS):
        got = done.get("cut:" + _batch_key(paragraphs[a:b], target, m))
        if got and str(got[0]).isdigit() and 0 < int(got[0]) < b - a:
            return int(got[0])
    return 0


def _open_parts(paragraphs: list[str], a: int, b: int, done: dict[str, list[str]], target: str,
                model: str) -> list[tuple[int, int]]:
    """What is still to be asked for of the batch a..b."""
    cut = _cut_at(paragraphs, a, b, done, target, model)
    if not cut or _resolve(paragraphs, a, a + cut, done, target, model, 1) is None:
        return [(a, b)]
    return _open_parts(paragraphs, a + cut, b, done, target, model)


def _resolve(paragraphs: list[str], a: int, b: int, done: dict[str, list[str]],
             target: str, model: str, depth: int = 0) -> list[str] | None:
    """Translation of paragraphs[a:b] from cache: the whole batch, or its two
    halves when the batch had to be split (one level)."""
    got = done.get(_batch_key(paragraphs[a:b], target, model))
    if got is not None:
        return got
    # The same text, target and prompt, translated by another Gemini model:
    # choosing another model does not discard finished work (the Story rule;
    # 22 Dec: it re-sent every section already translated).
    from .settings import SUPPORTED_GEMINI_MODELS

    for other in SUPPORTED_GEMINI_MODELS:
        got = done.get(_batch_key(paragraphs[a:b], target, other)) if other != model else None
        if got is not None:
            return got
    cut = _cut_at(paragraphs, a, b, done, target, model)
    if cut:
        left = _resolve(paragraphs, a, a + cut, done, target, model, 1)
        right = _resolve(paragraphs, a + cut, b, done, target, model, 0)
        return left + right if left is not None and right is not None else None
    if b - a <= 1 or depth >= 1:
        return None
    mid = (a + b) // 2
    left = _resolve(paragraphs, a, mid, done, target, model, depth + 1)
    right = _resolve(paragraphs, mid, b, done, target, model, depth + 1)
    return left + right if left is not None and right is not None else None


STORE_BUSY = {"ok": False, "error_code": "store_busy",
               "error": "The saved translations file is in use by another program right now, so nothing was "
                        "translated or overwritten. Your place is kept - try again in a moment."}


def _read_store(path: Any) -> dict[str, Any]:
    """Saved translations. A store that cannot be read right now raises (the
    request fails and can be retried) instead of looking empty: "empty" would
    re-translate everything (quota) and the next save would overwrite the
    saved translations. A damaged store is set aside (kept), then rebuilt."""
    from . import safe_io

    try:
        data = safe_io.read_json(path, {})
    except safe_io.FileCorrupt:
        safe_io.set_aside(path)
        return {}
    return data if isinstance(data, dict) else {}


def _save_stats(book_id: str, target: str, store: dict[str, Any], stats: dict[str, Any]) -> None:
    _save_stats_at(_store_path(book_id, target), store, stats)


def _save_stats_at(path: Any, store: dict[str, Any], stats: dict[str, Any]) -> None:
    """Running totals per store (measured, shown in the efficiency panel later)."""
    tot = store.setdefault("totals", {})
    tot["requests"] = tot.get("requests", 0) + stats["requests"]
    tot["cache_hits"] = tot.get("cache_hits", 0) + (1 if stats["requests"] == 0 else 0)
    for k in ("input_tokens", "output_tokens", "ms"):
        tot[k] = tot.get(k, 0) + stats[k]
    tot["updated_at"] = _now()
    with books._lock:  # noqa: SLF001
        books._write_json(path, store)  # noqa: SLF001


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------
import asyncio  # noqa: E402

from fastapi import APIRouter, Body  # noqa: E402

router = APIRouter()


@router.get("/api/books/{book_id}/chapters/{index}/translate/arrived")
def arrived_endpoint(book_id: str, index: int, target: str) -> dict[str, Any]:
    """Finished paragraphs of a translation that is being made now. Only reads."""
    return {"paragraphs": arrived(f"{book_id}:{index}:{target}")}


@router.post("/api/books/{book_id}/chapters/{index}/translate")
async def translate_endpoint(book_id: str, index: int, target: str = Body(..., embed=True),
                             cached_only: bool = Body(False, embed=True),
                             priority: str = Body("now", embed=True),
                             session: str | None = Body(None, embed=True)) -> dict[str, Any]:
    gemini_limits.set_priority(priority)  # "ahead": the next section, prepared while this one is read
    gemini_limits.set_scope(gemini_limits.reader_scope("book", book_id, session))
    if cached_only:  # opening a section: only looks for a saved translation
        return await asyncio.to_thread(translate_section, book_id, index, target, cached_only=True)
    from . import narration_log

    with narration_log.work(f"book:{book_id}:{index}", clicked=priority == "user", priority=priority), \
            gemini_limits.waited_for() as asked:
        return asked(await asyncio.to_thread(translate_section, book_id, index, target, cached_only=cached_only))
