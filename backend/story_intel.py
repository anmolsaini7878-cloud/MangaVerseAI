"""Story intelligence: spoiler-safe memory, recap, summaries and selective
narration (page range, image region, custom text).

Grounding and honesty rules
---------------------------
* Source material per page = cached AI page narration (already grounded in the
  real page image, generated with consent) when present, otherwise the
  *cleaned* OCR text. Nothing else is used.
* Spoiler boundary: memory, recaps and story-so-far summaries only ever use
  pages ``<= furthest page the reader has reached`` for that book. Unread pages
  are never sent to the model and never appear in the output.
* Memory is stored per book (``data/story/<id>/intel_memory.json``); books
  never share memory. Items are tagged ``confirmed`` / ``uncertain`` and carry
  page references. Items citing pages beyond the boundary are dropped.
* Without a Gemini key every AI feature returns ``available: false`` with a
  reason. Where a useful *extractive* fallback exists (recap, region text) it
  is clearly labelled ``source: "extractive"`` and contains only real text.
* Text-only calls send page text, never images. The only image call here is
  region narration, which requires the same external-image consent as the
  rest of the app and sends only the cropped region of one page.
"""
from __future__ import annotations

import asyncio
import io
import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import safe_io
from .content_filter import clean_manga_pages, clean_text
from .settings import settings_service

MEMORY_FILE = "intel_memory.json"
MEMORY_BACKUP_FILE = "intel_memory.prev.json"
BATCH_PAGES = 8

# Friendly, honest explanations for classified provider errors. Never claims a
# quota reset time (the provider does not tell us one reliably).
AI_ERROR_HELP: dict[str, str] = {
    "quota_or_rate_limit": (
        "Gemini reported that your free-tier quota or rate limit is exhausted. "
        "Wait and try again later, or check your usage in Google AI Studio. "
        "Your reading progress and queue are saved."
    ),
    "invalid_key": (
        "Gemini rejected the API key (invalid, revoked or missing permission). "
        "Replace it in Settings → AI Provider."
    ),
    "model_unavailable": (
        "The selected Gemini model id is not available for your key. Choose "
        "another model in Settings → AI Provider and use Verify."
    ),
    "service_unavailable": "Gemini is temporarily unavailable. Try again in a few minutes.",
    "timeout": "Gemini did not finish the answer within the time limit; it is probably overloaded. Try again later.",
    "no_api_key": "No Gemini API key is configured. Add your own key in Settings → AI Provider.",
    "sdk_missing": "The google-genai package is not installed in the backend environment.",
    "no_consent": "External image consent is not granted (Settings → Privacy).",
    "json_parse_failed": "Gemini answered in an unexpected format. Retrying usually helps.",
    "empty_response": "Gemini returned an empty answer. Retrying usually helps.",
    "network": "The backend could not reach Gemini. Check the internet connection.",
}


def explain_error(code: str | None, detail: str = "") -> str:
    if code in AI_ERROR_HELP:
        return AI_ERROR_HELP[code]
    # Every other name the narrator uses (22 Dec: a used-up daily quota was
    # only called "The AI request failed." here).
    from .story_service import GEMINI_ERROR_GUIDANCE

    g = GEMINI_ERROR_GUIDANCE.get(code or "")
    return f"{g['message']} {g['solution']}" if g else "The AI request failed."


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _story_dir(manga_id: str) -> Path:
    from .story_service import STORY_DIR
    from .library import _is_valid_manga_id

    if not _is_valid_manga_id(manga_id):
        raise ValueError("invalid manga id")
    return STORY_DIR / manga_id


def _ai_ready() -> tuple[bool, str | None]:
    from .story_service import GEMINI_AVAILABLE

    s = settings_service.get()
    if not s.gemini_api_key:
        return False, "no_api_key"
    if not GEMINI_AVAILABLE:
        return False, "sdk_missing"
    if not s.gemini_enabled:
        return False, "no_api_key"
    return True, None


def _gen_json(prompt: str, temperature: float = 0.2) -> dict[str, Any]:
    """Text-only JSON call through the shared Gemini helper (retry built in)."""
    from .story_service import _gemini_generate_json

    from . import api_usage

    s = settings_service.get()
    with api_usage.feature("story_intel"):
        return _gemini_generate_json(
            api_key=s.gemini_api_key,
            model_name=s.gemini_model,
            prompt=prompt,
            temperature=temperature,
        )


async def _in_language(texts: list[str], lang: str, names: Any = ()) -> list[str]:
    """The same check and repair as for narration (31 Dec: a Hindi recap came in
    English letters, which the Hindi voice cannot read): one small request, only
    when a text is not in ``lang``. What cannot be translated stays as it was."""
    from . import spoken_language, story_service as ss

    try:
        answers = [{"narration": t, "characters": [str(n) for n in names or ()]} for t in texts]
        wrong = [spoken_language.Repair(a, lang, ss._names_in(a)) for a in answers  # noqa: SLF001
                 if a["narration"].strip() and ss._wrong_lines(a, lang)]  # noqa: SLF001
        if wrong:
            await asyncio.to_thread(spoken_language.ask, wrong, lang, send=_gen_json, where="a short account of a story")
        return [str(a["narration"]) for a in answers]
    except Exception:  # noqa: BLE001 - the answer itself is there
        logging.getLogger("mangaverse").exception("the language of a recap or summary could not be checked")
        return texts


def _lang_note(lang: str, storyteller: bool = False) -> str:
    # Shared with page narration: Hindi mode = natural Hinglish (owner
    # preference). Spoken pieces (recaps) also get the human-storyteller voice;
    # factual lists (memory, summaries) only get the language rule.
    from .story_service import HUMAN_STORYTELLER_INSTRUCTION, language_instruction

    note = f"{language_instruction(lang)} Keep character names as written."
    return f"{note} {HUMAN_STORYTELLER_INSTRUCTION}" if storyteller else note


# ---------------------------------------------------------------------------
# Spoiler boundary + page source material
# ---------------------------------------------------------------------------


def reading_boundary(manga_id: str) -> int:
    """Furthest page the reader has actually reached (0 = nothing read)."""
    from . import user_data
    from .progress import progress_service

    furthest = 0
    try:
        furthest = int(user_data.get_book(manga_id).get("stats", {}).get("furthest_page") or 0)
    except Exception:  # noqa: BLE001
        furthest = 0
    prog = progress_service.get(manga_id)
    if prog is not None:
        furthest = max(furthest, int(prog.page_number or 0))
    return furthest


def page_material(manga_id: str, total_pages: int, pages: list[int], lang: str = "en") -> dict[int, dict[str, Any]]:
    """Grounded per-page material: AI narration (if cached) else cleaned OCR."""
    from .story_service import story_service

    ai = {int(x["page_number"]): x for x in story_service.get_ai_narration(manga_id, lang)}
    if lang != "en":  # fall back to English narration cache if present
        for x in story_service.get_ai_narration(manga_id, "en"):
            ai.setdefault(int(x["page_number"]), x)
    cleaned = clean_manga_pages(manga_id, total_pages, pages)
    out: dict[int, dict[str, Any]] = {}
    for n in pages:
        item = ai.get(n)
        ocr = cleaned.get(n).clean_text if cleaned.get(n) is not None else ""
        if item and item.get("narration"):
            out[n] = {
                "page": n,
                "source": "ai_narration",
                "text": str(item.get("narration", "")),
                "dialogue": str(item.get("dialogue", "")),
                "summary": str((item.get("generation_config") or {}).get("summary", "")),
                "ocr": ocr,
            }
        elif ocr:
            out[n] = {"page": n, "source": "ocr", "text": ocr, "dialogue": "", "summary": "", "ocr": ocr}
    return out


def _material_block(material: dict[int, dict[str, Any]], max_chars: int = 24000) -> str:
    parts: list[str] = []
    used = 0
    for n in sorted(material):
        m = material[n]
        chunk = f"[Page {n}] ({m['source']})\n{m['text'].strip()}"
        if m.get("dialogue"):
            chunk += f"\nDialogue: {m['dialogue'].strip()}"
        if used + len(chunk) > max_chars:
            parts.append(f"[Pages {n}+ omitted to keep the request small]")
            break
        parts.append(chunk)
        used += len(chunk)
    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# Story memory
# ---------------------------------------------------------------------------

_EMPTY_MEMORY: dict[str, Any] = {
    "covered_through_page": 0,
    "characters": [],
    "relationships": [],
    "events": [],
    "chapter_summaries": [],
    "clues": [],
    "mysteries": [],
    "objects_abilities": [],
    "world": [],
    "changes": [],
    "updated_at": None,
    "edited_by_user": False,
}

_MEMORY_PROMPT = """You maintain a compact, factual STORY MEMORY for one book
that a reader is reading. You receive the current memory (JSON) and the text of
the NEXT pages the reader has read (each tagged with its page number).

Update the memory with ONLY what these pages actually show or say:
- Never invent names, relationships, abilities, motives, thoughts or events.
- Each item must cite the page(s) where it is supported ("pages": [n, ...]).
- Use "certainty": "confirmed" only for facts stated or clearly shown;
  otherwise "uncertain" (e.g. a guessed speaker, an implied relationship).
- Keep chronological order for events. Merge duplicates; keep it compact.
- Do not speculate about future chapters.

Return ONLY JSON with exactly these keys (lists may be empty):
{
 "characters": [{"name": "", "description": "", "first_page": 0, "pages": [], "certainty": "confirmed|uncertain"}],
 "relationships": [{"a": "", "b": "", "relation": "", "pages": [], "certainty": ""}],
 "events": [{"page": 0, "text": "", "certainty": ""}],
 "chapter_summaries": [{"pages": [first, last], "summary": ""}],
 "clues": [{"text": "", "pages": [], "certainty": ""}],
 "mysteries": [{"text": "", "pages": [], "resolved": false}],
 "objects_abilities": [{"name": "", "text": "", "pages": [], "certainty": ""}],
 "world": [{"text": "", "pages": [], "certainty": ""}],
 "changes": [{"text": "", "pages": [], "certainty": ""}]
}
"""


def _memory_path(manga_id: str) -> Path:
    return _story_dir(manga_id) / MEMORY_FILE


def get_memory(manga_id: str) -> dict[str, Any]:
    p = _memory_path(manga_id)
    data = json.loads(json.dumps(_EMPTY_MEMORY))
    data.update(safe_io.read_saved(p, {}))
    data["manga_id"] = manga_id
    return data


def _save_memory(manga_id: str, mem: dict[str, Any], backup: bool = True) -> None:
    p = _memory_path(manga_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    if backup and p.is_file():
        (p.parent / MEMORY_BACKUP_FILE).write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
    mem["updated_at"] = _now()
    safe_io.write_json(p, mem)


def _bounded_pages(value: Any, boundary: int) -> list[int]:
    out: list[int] = []
    for v in value if isinstance(value, list) else [value]:
        try:
            n = int(v)
        except (TypeError, ValueError):
            continue
        if 1 <= n <= boundary:
            out.append(n)
    return sorted(set(out))


def _sanitize_memory(raw: dict[str, Any], boundary: int) -> dict[str, Any]:
    """Keep only well-formed items whose page references are within the
    reader's boundary (anything citing an unread page is dropped)."""
    clean: dict[str, Any] = {}
    for key in ("characters", "relationships", "events", "chapter_summaries", "clues",
                "mysteries", "objects_abilities", "world", "changes"):
        items = raw.get(key)
        kept: list[dict[str, Any]] = []
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict):
                continue
            it = {k: v for k, v in it.items() if isinstance(k, str)}
            if key == "events":
                pages = _bounded_pages(it.get("page"), boundary)
                if not pages or not str(it.get("text", "")).strip():
                    continue
                it["page"] = pages[0]
            else:
                pages = _bounded_pages(it.get("pages") or it.get("first_page"), boundary)
                if not pages:
                    continue
                it["pages"] = pages
            if "certainty" in it and it["certainty"] not in ("confirmed", "uncertain"):
                it["certainty"] = "uncertain"
            for k, v in list(it.items()):
                if isinstance(v, str):
                    it[k] = v.strip()[:600]
            kept.append(it)
        clean[key] = kept[:200]
    clean["events"].sort(key=lambda e: e.get("page", 0))
    return clean


async def update_memory(manga_id: str, total_pages: int, lang: str = "en",
                        max_batches: int = 6) -> dict[str, Any]:
    """Incrementally extend memory up to the reader's boundary.

    Processes at most ``max_batches`` batches of pages per call so a long book
    does not burn the free-tier quota in one click; call again to continue.
    """
    ok, code = _ai_ready()
    boundary = min(reading_boundary(manga_id), total_pages)
    mem = get_memory(manga_id)
    if not ok:
        return {"ok": False, "available": False, "error_code": code, "error": explain_error(code),
                "memory": mem, "boundary": boundary, "invented_content": False}
    if boundary <= 0:
        return {"ok": False, "available": True, "error_code": "nothing_read",
                "error": "Read at least one page first — memory only covers pages you have reached.",
                "memory": mem, "boundary": boundary, "invented_content": False}

    start = int(mem.get("covered_through_page") or 0) + 1
    batches = 0
    pages_without_text: list[int] = []
    while start <= boundary and batches < max_batches:
        end = min(boundary, start + BATCH_PAGES - 1)
        pages = list(range(start, end + 1))
        material = page_material(manga_id, total_pages, pages, lang)
        pages_without_text += [p for p in pages if p not in material]
        if material:
            current = {k: mem.get(k, []) for k in _EMPTY_MEMORY if isinstance(_EMPTY_MEMORY[k], list)}
            prompt = (
                f"{_MEMORY_PROMPT}\n{_lang_note(lang)}\n\nCURRENT MEMORY:\n"
                f"{json.dumps(current, ensure_ascii=False)[:20000]}\n\nNEXT PAGES ({start}-{end}):\n"
                f"{_material_block(material)}"
            )
            res = await asyncio.to_thread(_gen_json, prompt)
            # An answer without any memory in it is no memory: taken as one, it emptied what was known (31 Dec).
            if "error" not in res and (not any(isinstance(res.get(k), list) for k in current)
                                       or any(current.values()) and not any(_sanitize_memory(res, end)[k] for k in current)):
                res = {"error": "empty_response"}
            if "error" in res:
                _save_memory(manga_id, mem, backup=False) if batches else None
                return {"ok": False, "available": True, "error_code": res.get("error"),
                        "error": explain_error(res.get("error")), "memory": mem,
                        "stopped_at_page": start, "boundary": boundary, "invented_content": False}
            # What the reader corrected while the answer was on its way counts, too.
            mem.update(_keep_user_characters(get_memory(manga_id), _sanitize_memory(res, end)))
        mem["covered_through_page"] = end
        batches += 1
        start = end + 1
    _save_memory(manga_id, mem)
    remaining = max(0, boundary - int(mem["covered_through_page"]))
    return {
        "ok": True, "available": True, "memory": mem, "boundary": boundary,
        "remaining_pages": remaining, "pages_without_text": pages_without_text,
        "note": (
            f"Memory covers pages 1–{mem['covered_through_page']} (you have reached page {boundary})."
            + (f" {remaining} more page(s) can be added — run update again." if remaining else "")
            + (" Pages without OCR text or AI narration were skipped." if pages_without_text else "")
        ),
        "invented_content": False,
    }


def _char_key(item: dict[str, Any]) -> str:
    from .character_memory import key

    return key(str(item.get("name") or ""))


def _keep_user_characters(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    """An AI memory update never overwrites or drops a character the reader
    added or edited (``edited_by_user``): the reader's item is kept as it is
    (the AI's page references for the same name are added to it)."""
    mine = [c for c in old.get("characters") or [] if isinstance(c, dict) and c.get("edited_by_user")]
    if not mine or "characters" not in new:
        return new
    ai = {(_char_key(c)): c for c in new["characters"] if isinstance(c, dict)}
    out: list[dict[str, Any]] = []
    used: set[str] = set()
    for c in mine:
        k = _char_key(c)
        merged = dict(c)
        if k in ai:
            pages = sorted({*(c.get("pages") or []), *(ai[k].get("pages") or [])})
            merged["pages"] = pages
        out.append(merged)
        used.add(k)
    out += [c for c in new["characters"] if isinstance(c, dict) and _char_key(c) not in used]
    return {**new, "characters": out[:200]}


def edit_memory(manga_id: str, patch: dict[str, Any]) -> dict[str, Any]:
    """User edits (characters, events, ...). Page refs are kept as given but
    bounded to the book's real page count by the caller. A character the
    reader adds or changes is marked ``edited_by_user``: it is then trusted by
    the narrator's character memory and kept through later AI updates."""
    mem = get_memory(manga_id)
    before = {json.dumps({k: v for k, v in c.items() if k != "edited_by_user"}, sort_keys=True, ensure_ascii=False):
              bool(c.get("edited_by_user")) for c in mem.get("characters") or [] if isinstance(c, dict)}
    for key, val in patch.items():
        if key in _EMPTY_MEMORY and isinstance(_EMPTY_MEMORY[key], list) and isinstance(val, list):
            items = [dict(v) for v in val if isinstance(v, dict)][:300]
            if key == "characters":
                for c in items:
                    plain = json.dumps({k: v for k, v in c.items() if k != "edited_by_user"}, sort_keys=True,
                                       ensure_ascii=False)
                    if plain not in before or before[plain]:
                        c["edited_by_user"] = True  # new, changed, or already the reader's
            mem[key] = items
    mem["edited_by_user"] = True
    _save_memory(manga_id, mem)
    return mem


def reset_memory(manga_id: str) -> dict[str, Any]:
    """Reset to empty; the previous memory is kept as intel_memory.prev.json."""
    p = _memory_path(manga_id)
    if p.is_file():
        p.parent.joinpath(MEMORY_BACKUP_FILE).write_text(p.read_text(encoding="utf-8"), encoding="utf-8")
        p.unlink()
    return get_memory(manga_id)


def restore_previous_memory(manga_id: str) -> dict[str, Any]:
    prev = _story_dir(manga_id) / MEMORY_BACKUP_FILE
    if not prev.is_file():
        raise FileNotFoundError("No previous memory snapshot")
    p = _memory_path(manga_id)
    safe_io.write_json(p, json.loads(prev.read_text(encoding="utf-8")))  # whole or not at all
    return get_memory(manga_id)


# ---------------------------------------------------------------------------
# Recap
# ---------------------------------------------------------------------------

_RECAP_PROMPT = """The reader is returning to a book after a break. Write a SHORT
recap (4 to 7 sentences, spoken style) that reminds them:
1) the important events so far, 2) the relevant characters, 3) where they
stopped and what was happening right before that point.
Use ONLY the memory and page text below. Never mention anything after the
reader's stopping page. Never invent events, names or dialogue. If the material
is thin, keep the recap short and say only what is known. Do not add how
somebody feels, how urgent or important something is, or what it will change,
unless the text says so ("a message is written on the kite", not "a desperate
message that changes everything").
Return ONLY JSON: {"recap": "...", "stopped_at_page": n, "characters": ["..."]}
"""


async def recap(manga_id: str, total_pages: int, lang: str = "en") -> dict[str, Any]:
    boundary = min(reading_boundary(manga_id), total_pages)
    if boundary <= 0:
        return {"available": True, "ok": False, "error_code": "nothing_read",
                "error": "Nothing has been read yet, so there is nothing to recap.",
                "invented_content": False}
    recent_pages = list(range(max(1, boundary - 3), boundary + 1))
    material = page_material(manga_id, total_pages, recent_pages, lang)
    mem = get_memory(manga_id)
    ok, code = _ai_ready()
    if ok:
        mem_view = {k: mem.get(k) for k in ("characters", "events", "chapter_summaries", "mysteries")}
        prompt = (
            f"{_RECAP_PROMPT}\n{_lang_note(lang, storyteller=True)}\nReader stopped at page {boundary}.\n\n"
            f"MEMORY (pages 1-{mem.get('covered_through_page', 0)}):\n"
            f"{json.dumps(mem_view, ensure_ascii=False)[:12000]}\n\n"
            f"LAST PAGES BEFORE THE STOP:\n{_material_block(material, 8000) or '(no text available)'}"
        )
        res = await asyncio.to_thread(_gen_json, prompt, 0.3)
        if "error" not in res and str(res.get("recap", "")).strip():
            told, = await _in_language([str(res["recap"]).strip()], lang, res.get("characters"))
            return {
                "available": True, "ok": True, "source": "ai",
                "recap": told, "stopped_at_page": boundary,
                "characters": [str(c) for c in (res.get("characters") or [])][:12],
                "memory_covered_through": mem.get("covered_through_page", 0),
                "invented_content": False,
            }
        code = res.get("error", "empty_response")
    # Extractive fallback: real text only, clearly labelled.
    last_text = " ".join(
        (material[n].get("summary") or material[n]["text"])[:400] for n in sorted(material)
    ).strip()
    events = [e.get("text", "") for e in mem.get("events", [])][-5:]
    recap_text = (
        (f"So far: {' '.join(events)} " if events else "")
        + (f"Right before you stopped at page {boundary}: {last_text}" if last_text
           else f"You stopped at page {boundary}. No text is available for the pages before it yet.")
    )
    return {
        "available": True, "ok": True, "source": "extractive",
        "recap": recap_text.strip(), "stopped_at_page": boundary,
        "note": "Extractive recap from your pages' real text (AI unavailable: "
                f"{explain_error(code)})",
        "error_code": code, "invented_content": False,
    }


# ---------------------------------------------------------------------------
# Summaries
# ---------------------------------------------------------------------------

SUMMARY_KINDS = ("page", "range", "chapter", "story_so_far", "characters", "events", "clues", "mysteries")

_SUMMARY_PROMPT = """Summarise the material below for a manga/novel reader.
Kind: {kind}. Detail: {detail} ({detail_hint}).
Use ONLY the supplied page text and memory. Never invent events, names,
dialogue or motives. Mark anything uncertain as uncertain. Cite pages like
(p. 4) where helpful. No spoilers: nothing beyond page {boundary}.
Return ONLY JSON: {{"title": "...", "summary": "...", "bullets": ["..."]}}
"""


async def summarize(manga_id: str, total_pages: int, kind: str, lang: str = "en",
                    page_start: int | None = None, page_end: int | None = None,
                    detail: str = "concise") -> dict[str, Any]:
    if kind not in SUMMARY_KINDS:
        raise ValueError(f"kind must be one of {', '.join(SUMMARY_KINDS)}")
    detail = "detailed" if detail == "detailed" else "concise"
    boundary = min(reading_boundary(manga_id), total_pages)
    explicit = kind in ("page", "range")
    if explicit:
        if not page_start:
            raise ValueError("page_start is required for page/range summaries")
        start = max(1, int(page_start))
        end = min(total_pages, int(page_end or page_start))
        # Pages the user explicitly selected are allowed; the boundary for the
        # *memory* context remains what they have read.
        pages = list(range(start, end + 1))
        bound_for_prompt = max(end, boundary)
    else:
        if boundary <= 0:
            return {"available": True, "ok": False, "error_code": "nothing_read",
                    "error": "Read some pages first — summaries never include unread pages.",
                    "invented_content": False}
        pages = list(range(1, boundary + 1))
        bound_for_prompt = boundary

    ok, code = _ai_ready()
    if not ok:
        return {"available": False, "ok": False, "error_code": code, "error": explain_error(code),
                "invented_content": False}

    mem = get_memory(manga_id)
    if kind in ("characters", "events", "clues", "mysteries") and mem.get("covered_through_page"):
        # Memory already holds structured facts: summarise from it (cheap).
        material_text = json.dumps({kind: mem.get(kind if kind != "events" else "events")},
                                   ensure_ascii=False)[:16000]
    else:
        material = page_material(manga_id, total_pages, pages, lang)
        if not material:
            return {"available": True, "ok": False, "error_code": "no_text",
                    "error": "These pages have no OCR text or AI narration yet. Run OCR or AI "
                             "narration on them first.", "invented_content": False}
        material_text = _material_block(material, 30000 if detail == "detailed" else 18000)
    prompt = _SUMMARY_PROMPT.format(
        kind=kind, detail=detail, boundary=bound_for_prompt,
        detail_hint="3-6 sentences" if detail == "concise" else "a thorough multi-paragraph summary",
    ) + f"\n{_lang_note(lang)}\n\nMATERIAL:\n{material_text}"
    res = await asyncio.to_thread(_gen_json, prompt, 0.25)
    if "error" not in res and not str(res.get("summary") or "").strip():
        res = {"error": "empty_response"}  # nothing was shown, and nothing said why
    if "error" in res:
        return {"available": True, "ok": False, "error_code": res.get("error"),
                "error": explain_error(res.get("error")), "invented_content": False}
    title, summary, *bullets = await _in_language(
        [str(res.get("title", "")).strip()[:200], str(res.get("summary", "")).strip(),
         *[str(b).strip() for b in (res.get("bullets") or []) if str(b).strip()][:30]], lang)
    return {
        "available": True, "ok": True, "source": "ai", "kind": kind, "detail": detail,
        "title": title, "summary": summary, "bullets": bullets,
        "pages": [pages[0], pages[-1]] if pages else [],
        "boundary": boundary, "invented_content": False,
    }


# ---------------------------------------------------------------------------
# Selective narration: region of a page, custom text
# ---------------------------------------------------------------------------


def crop_region(image_bytes: bytes, region: dict[str, float]) -> tuple[bytes, tuple[int, int, int, int]]:
    """Crop a normalized region (0..1) from an image. Returns JPEG bytes and the
    pixel box. The original image file is never modified."""
    from PIL import Image

    with Image.open(io.BytesIO(image_bytes)) as im:
        im = im.convert("RGB")
        w, h = im.size
        left = max(0, int(region["x"] * w))
        top = max(0, int(region["y"] * h))
        right = min(w, int((region["x"] + region["w"]) * w))
        bottom = min(h, int((region["y"] + region["h"]) * h))
        if right - left < 8 or bottom - top < 8:
            raise ValueError("Selected region is too small")
        crop = im.crop((left, top, right, bottom))
        buf = io.BytesIO()
        crop.save(buf, "JPEG", quality=90)
        return buf.getvalue(), (left, top, right, bottom)


def ocr_text_in_box(manga_id: str, page_number: int, box: tuple[int, int, int, int]) -> str:
    """Words from the cached OCR whose centre lies inside the pixel box,
    in reading order (top-to-bottom, then left-to-right)."""
    from .ocr_service import ocr_service

    cached = ocr_service._load_cache(manga_id, page_number)  # noqa: SLF001
    if cached is None or not cached.words:
        return ""
    left, top, right, bottom = box
    words = []
    for w in cached.words:
        cx = w.left + w.width / 2
        cy = w.top + w.height / 2
        if left <= cx <= right and top <= cy <= bottom and (w.text or "").strip():
            words.append(w)
    if not words:
        return ""
    if cached.engine == "ppocr":  # whole lines, saved in the order they are read
        return ("" if any(x in (cached.lang or "") for x in ("jpn", "chi_")) else " ").join(w.text.strip() for w in words)
    words.sort(key=lambda w: (round(w.top / max(8, w.height or 8)), w.left))
    return " ".join(w.text.strip() for w in words)


def _region_text(manga_id: str, page_number: int, crop_bytes: bytes, box: tuple[int, int, int, int]) -> str:
    """The words inside the box: from the page's saved OCR, else read now from
    the cut-out. On this computer only."""
    local_text = ocr_text_in_box(manga_id, page_number, box)
    if not local_text:
        try:
            from .ocr_service import ocr_service

            if ocr_service.tesseract_available():
                from PIL import Image

                with Image.open(io.BytesIO(crop_bytes)) as im:
                    im.load()
                    saved = ocr_service._load_cache(manga_id, page_number)  # noqa: SLF001
                    lines = ocr_service._read_lines(im, saved.lang) if saved and saved.lang else None  # noqa: SLF001
                    local_text = ((lines or ocr_service._ocr_pil(im.copy())).text or "").strip()  # noqa: SLF001
        except Exception:  # noqa: BLE001 - local OCR is best-effort here
            local_text = ""
    return clean_text(local_text).clean_text


def local_region_text(manga_id: str, page_number: int, region: dict[str, float]) -> tuple[str, str]:
    """(text, why there is none) for a selected area, without any AI request."""
    from .story_service import _get_page_image_bytes

    img = _get_page_image_bytes(manga_id, page_number)
    if img is None:
        return "", f"Page {page_number} image is unavailable."
    try:
        crop_bytes, box = crop_region(img[0], region)
    except ValueError as e:
        return "", str(e)
    text = _region_text(manga_id, page_number, crop_bytes, box)
    return text, "" if text else "No readable text was found in that area."


async def narrate_region(manga_id: str, page_number: int, region: dict[str, float],
                         lang: str = "en", style: str | None = None,
                         direction: str = "ltr") -> dict[str, Any]:
    """Narrate only a selected rectangle of one page.

    With AI + consent: the cropped region (not the whole page) is sent.
    Otherwise: local OCR text inside the region (cached words, or a fresh
    Tesseract pass on the crop) is returned as ``source: "ocr"``.
    """
    from .story_service import _get_page_image_bytes, _check_consent, _gemini_narrate_page
    from .story_service import quality_fields as ss_quality_fields

    img = _get_page_image_bytes(manga_id, page_number)
    if img is None:
        return {"ok": False, "error_code": "image_unavailable",
                "error": f"Page {page_number} image is unavailable.", "invented_content": False}
    image_bytes, _mime, _w, _h = img
    try:
        crop_bytes, box = crop_region(image_bytes, region)
    except ValueError as e:
        return {"ok": False, "error_code": "bad_region", "error": str(e), "invented_content": False}

    local_clean = _region_text(manga_id, page_number, crop_bytes, box)

    ok, code = _ai_ready()
    if ok and not _check_consent():
        ok, code = False, "no_consent"
    if ok:
        note = (
            "IMPORTANT: The image is a CROPPED REGION (one panel or part of a page), not the "
            f"whole page. Narrate only what is inside it. Manga reading direction: {direction}."
        )
        from .story_service import narrator_context

        extra, src_lang = narrator_context(manga_id, page_number, lang)
        res = await asyncio.to_thread(
            _gemini_narrate_page, manga_id=manga_id, page_number=page_number,
            ocr_text=local_clean, story_so_far="", lang=lang, style=style,
            image_override=(crop_bytes, "image/jpeg"), scope_note=note, **extra,
        )
        if "error" not in res:
            from .story_service import _clean_script, _dialogue_to_lines

            return {
                "ok": True, "source": "ai", "page_number": page_number, "region": region,
                "narration": str(res.get("narration", "")).strip(),
                "script": _clean_script(res.get("script")),
                "dialogue": "\n".join(_dialogue_to_lines(res.get("dialogue"))),
                "ocr_text": local_clean, "invented_content": False, "source_language": src_lang,
                "uncertain": [str(u) for u in (res.get("uncertain") or []) if u][:10],
                **ss_quality_fields(res),
            }
        code = res.get("error")
    if local_clean:
        return {"ok": True, "source": "ocr", "page_number": page_number, "region": region,
                "narration": local_clean, "script": [], "dialogue": "", "ocr_text": local_clean,
                "note": f"Reading the region's OCR text. AI storytelling unavailable: {explain_error(code)}",
                "error_code": code, "invented_content": False}
    return {"ok": False, "source": "none", "error_code": code or "no_text",
            "error": "No readable text was found in the selected region"
                     + (f", and AI storytelling is unavailable: {explain_error(code)}" if code else "."),
            "invented_content": False}


def prepare_custom_text(text: str) -> dict[str, Any]:
    """Pasted / selected text → cleaned narration text (no AI, nothing added)."""
    result = clean_text(text)
    return {
        "ok": bool(result.clean_text),
        "source": "user_text",
        "narration": result.clean_text,
        "removed": [line.to_dict() for line in result.removed],
        "invented_content": False,
    }
