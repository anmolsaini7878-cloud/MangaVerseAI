"""Isolated E2E backend with a FAKE Gemini, for AI Story browser tests.

Guarantees (this process only; the real app is untouched):
  * It can NEVER contact Google or any other outside host: every non-loopback
    socket connection is refused before it is made.
  * The real Gemini entry points are replaced; calling one raises at once.
  * It refuses to start unless MANGAVERSE_DATA_DIR points at a temp folder,
    so it can never touch the real library, settings or API key.

The fake narration is GROUNDED in the page's real OCR text (no invented
story) and takes MV_FAKE_GEMINI_DELAY seconds per page, to behave like a slow
network model. MV_FAKE_GEMINI_FAIL_ONCE="3" makes page 3 fail once with a
service error (to test recovery). Calls are listed at GET /__e2e/gemini-calls.

Usage: python tests/e2e_fake_gemini_backend.py <port>
"""
from __future__ import annotations

import re
import dataclasses
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

data_dir = os.environ.get("MANGAVERSE_DATA_DIR", "")
if not data_dir or not Path(data_dir).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
    sys.exit("refusing to start: MANGAVERSE_DATA_DIR must be an isolated temp folder")

# ---- 1. no outside network, ever -------------------------------------------
_real_create = socket.create_connection
_real_connect = socket.socket.connect
_LOCAL = ("127.0.0.1", "localhost", "::1")


def _guard(host: object) -> None:
    if str(host) not in _LOCAL:
        raise ConnectionRefusedError(f"E2E fake backend: outside connection to {host!r} blocked")


def _create_connection(address, *a, **k):  # type: ignore[no-untyped-def]
    _guard(address[0])
    return _real_create(address, *a, **k)


def _connect(self, address):  # type: ignore[no-untyped-def]
    if isinstance(address, tuple):
        _guard(address[0])
    return _real_connect(self, address)


socket.create_connection = _create_connection  # type: ignore[assignment]
socket.socket.connect = _connect  # type: ignore[method-assign]

# ---- 2. fake Gemini --------------------------------------------------------
from backend import gemini_limits as _gl  # noqa: E402
from backend import story_service as ss  # noqa: E402
from backend.settings import settings_service  # noqa: E402

CONFIG = {"delay": float(os.environ.get("MV_FAKE_GEMINI_DELAY", "2.0"))}
FAIL_ONCE = {int(x) for x in os.environ.get("MV_FAKE_GEMINI_FAIL_ONCE", "").split(",") if x.strip()}
CALLS: list[dict] = []
_numbers = __import__("itertools").count(1)
_lock = threading.Lock()


def _failure() -> dict:
    """fail_code: a 503 by default (the app waits and asks again by itself);
    "content_blocked" is about one page only (the story goes on without it)."""
    code = CONFIG.get("fail_code") or "service_unavailable"
    return {"error": code, "detail": "simulated 503 from the fake Gemini" if code == "service_unavailable" else f"simulated: {code}"}


def _never(*_a, **_k):
    raise RuntimeError("E2E: the real Gemini API must never be called")


MEANINGS: list[dict] = []


def _meaning_only(*a, **k):
    """The one request of understand.py; everything else that asks here is a mistake."""
    prompt = str(k.get("prompt") or "")
    if "Selected words:" not in prompt:
        return _never()
    with _lock:
        MEANINGS.append({"prompt": prompt, "pictures": len(k.get("images") or []) + (k.get("image_bytes") is not None)})
    time.sleep(0.3)
    return {"translation": "", "meaning": "Test answer: what these words say at this place.", "uncertain": True, "doubt": "test doubt"}


ss._gemini_generate_json = _meaning_only  # type: ignore[assignment]
ss._gemini_generate_text = _never  # type: ignore[assignment]


STARTED: list[dict] = []


def _fake_narrate_page(manga_id, page_number, *a, **k):
    """Test control "real_gate": through the app's own request queue and
    repeats, so a request can really be waiting (e2e/stop.mjs)."""
    if not CONFIG.get("real_gate"):
        return _answer_page(manga_id, page_number, *a, **k)
    return _through_the_gate(lambda: _answer_page(manga_id, page_number, *a, **k), manga_id, [page_number])


def _as_slow_as_google(numbers):
    """e2e/slow_gemini.mjs. "slow": {"scale": s, "by_size": {pictures in the request:
    seconds until Google answers}}: real seconds, waited for at ``scale``, and the
    app's OWN real time limit ends the wait as it would on the way to Google.
    "faults": {number: [...]}: what happens to the next requests with this picture."""
    slow = CONFIG.get("slow") or {}
    with _lock:
        plan = next((v for n in numbers if (v := (CONFIG.get("faults") or {}).get(str(n)))), None)
        fault = plan.pop(0) if plan else None
    if not slow and not fault:
        return
    import httpx2
    scale = float(slow.get("scale") or 0.05)
    limit = getattr(_gl, "first_text_s", _gl.request_timeout_s)()
    sizes = slow.get("by_size") or {}
    wait = {"504": limit, "hang": 1e9, "late": limit - 5}.get(fault, float(sizes.get(str(len(numbers))) or sizes.get("more") or 0))
    time.sleep(min(wait, limit) * scale)
    if fault == "429":
        raise RuntimeError("429 RESOURCE_EXHAUSTED. {'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier', 'retryDelay': '3s'} quota")
    if fault == "503":
        raise RuntimeError("503 UNAVAILABLE. The model is overloaded. Please try again later.")
    if fault == "504":
        raise RuntimeError("504 DEADLINE_EXCEEDED. Deadline expired before operation could complete.")
    if fault == "net":
        raise httpx2.ConnectError("[Errno 11001] getaddrinfo failed")
    if wait > limit:
        raise httpx2.ReadTimeout("The read operation timed out")


def _through_the_gate(answer, book, numbers):
    # "slow_start": local work before the request (23 Dec, 14:15:46: 0.2 s for picture 33)
    time.sleep(float((CONFIG.get("slow_start") or {}).get(str(numbers[0]), 0)))

    def send():
        with _gl._slot("e2e"):  # noqa: SLF001
            with _lock:
                STARTED.extend({"book": book, "page": n, "with": len(numbers), "at": time.time()} for n in numbers)
            _as_slow_as_google(numbers)
            out = answer()
            if out.get("error") == "service_unavailable":
                raise RuntimeError("503 UNAVAILABLE. The model is overloaded. Please try again later.")
            if out.get("error") == "timeout":
                raise RuntimeError("504 DEADLINE_EXCEEDED. Deadline expired before operation could complete.")
        return out
    res = ss._gemini_call_with_retry(send, op="e2e", model="e2e")  # noqa: SLF001
    return res["value"] if res.get("ok") else res


_FOREIGN = re.compile("[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")


def _told(text, lang):
    """The page's words in the narration language, as Gemini answers: Chinese, Japanese and Korean
    letters are never handed back as "English" or "Hindi" (the app gives no voice such a text).
    Made-up words of the same length: no meaning is claimed."""
    if (lang or "en")[:2] in ("zh", "ja", "ko"):
        return text

    def word(m):
        s = "".join("aeioulmnrst"[ord(c) % 11] for c in m.group())
        return " ".join(s[i:i + 6] for i in range(0, len(s), 6))
    return _FOREIGN.sub(word, text)


def _lines(text, picture=None, lang="en"):
    """The lettering of the page as the reply's lines (a complete answer)."""
    p = picture or {}
    more = " ".join([*(p.get("second_reading") or []), *((p.get("reread") or {}).get("words") or [])])
    return [{"speaker": None, "text": x, "translation": _told(x, lang), "type": "spoken"} for x in (text, more) if x]


def _answer_page(manga_id, page_number, ocr_text, story_so_far="", lang="en",
                 total_pages=None, style=None, **_kw):
    started = time.time()
    time.sleep(CONFIG.get("delay_magic") or CONFIG["delay"] if manga_id == "magic-copy-paste" else CONFIG["delay"])
    with _lock:
        CALLS.append({"page": page_number, "started": started, "ended": time.time(), "book": manga_id,
                      "failed": page_number in FAIL_ONCE,
                      "style": style or "natural",
                      "had_story_so_far": bool((story_so_far or "").strip())})
        if page_number in FAIL_ONCE:
            FAIL_ONCE.discard(page_number)
            return _failure()
        if page_number in (CONFIG.get("busy") or []):
            CALLS[-1]["failed"] = True
            return _failure()
        if page_number in (CONFIG.get("refuse") or []):  # Gemini refuses this page every time
            CALLS[-1]["failed"] = True
            return {"error": "content_blocked", "detail": "simulated: content_blocked"}
    text = " ".join((ocr_text or "").split()) or f"Page {page_number} has no readable text."
    extra = CONFIG.get("narration_extra") or {}
    if extra.get("book") and extra.get("book") == manga_id:  # bench_narration.mjs only
        nth = ["", "first", "second", "third", "fourth", "fifth", "sixth"][page_number] if page_number <= 6 else str(page_number)
        text += " " + " ".join(x.replace("{nth}", nth) for x in extra.get("paras", []))
    return {
        "narration": f"Page {page_number}. {_told(text, lang)}",
        "dialogue": _lines(text, lang=lang),
        "characters": [],
        "summary": f"Page {page_number}: {_told(text, lang)}",
        "script": [],
        "_model": "synthetic-e2e-fixture",
    }


ss._gemini_narrate_page = _fake_narrate_page  # type: ignore[assignment]


def _fake_narrate_group(pictures, **k):
    if not CONFIG.get("real_gate"):
        if (turn := _gl.TURN.get()) is not None:  # as gemini_limits._slot does
            turn.wait_turn()
        number = next(_numbers)  # in the order they are sent; the clock is too coarse to tell two apart (25 Dec)
        if turn is not None:
            turn.asked()
        return _answer_group(pictures, request=number, **k)
    return _through_the_gate(lambda: _answer_group(pictures, **k), k.get("manga_id", "magic-copy-paste"),
                             [p["number"] for p in pictures])


def _answer_group(pictures, *, story_so_far="", lang="en", total_pages=None, style=None,
                        manga_id="magic-copy-paste", on_picture=None, request=None, **_kw):
    """Several pictures in one request (the app's read-ahead since 20 Dec): one
    wait for all of them; a simulated 503 fails the whole request, as in reality."""
    started = time.time()
    magic = manga_id == "magic-copy-paste"
    time.sleep((CONFIG.get("delay_magic") if magic else 0) or CONFIG["delay"])
    with _lock:
        for p in pictures:
            CALLS.append({"page": p["number"], "started": started, "ended": time.time(), "style": style or "natural",
                          "request": request, "had_story_so_far": bool((story_so_far or "").strip()), "group": len(pictures),
                          "book": manga_id, "failed": p["number"] in FAIL_ONCE,
                          "reread": (p.get("reread") or {}).get("words")})
        bad = [p["number"] for p in pictures if p["number"] in FAIL_ONCE or p["number"] in (CONFIG.get("busy") or [])]
        FAIL_ONCE.difference_update(bad)
        refused = [p["number"] for p in pictures if p["number"] in (CONFIG.get("refuse") or [])]
        if refused and not bad:  # as Google does: the whole request is refused, without saying for which picture
            for c in CALLS[-len(pictures):]:
                c["failed"] = True
    if bad:
        return _failure()
    if refused:
        return {"error": "content_blocked", "detail": "simulated: content_blocked"}
    out = []
    for p in pictures:
        text = " ".join((p.get("ocr_text") or "").split()) or f"Page {p['number']} has no readable text."
        extra = CONFIG.get("narration_extra") or {}
        spoken = text
        if extra.get("book") and extra.get("book") == manga_id:
            n = p["number"]
            nth = ["", "first", "second", "third", "fourth", "fifth", "sixth"][n] if n <= 6 else str(n)
            spoken += " " + " ".join(x.replace("{nth}", nth) for x in extra.get("paras", []))
        out.append({"narration": f"Page {p['number']}. {_told(spoken, lang)}", "dialogue": _lines(text, p, lang), "characters": [],
                    "summary": f"Page {p['number']}: {_told(text, lang)}", "script": [], "_model": "synthetic-e2e-fixture"})
        if on_picture is not None:  # part by part, as the real answer arrives
            on_picture(len(out) - 1, out[-1])
    return {"pictures": out, "_model": "synthetic-e2e-fixture"}


ss._gemini_narrate_group = _fake_narrate_group  # type: ignore[assignment]


def _streamed(items: list, mark: str) -> dict:
    """"stream": {"first": s, "each": s, "leave": [words], "break_after": n}. "leave":
    paragraphs with this word come back untranslated once; "break_after": the
    connection ends once after n paragraphs."""
    import json as _json
    from backend import book_translation as bt
    plan = CONFIG["stream"]
    with _lock:
        STARTED.append({"book": "translation", "page": items[0]["text"], "n": len(items), "at": time.time()})
    listener = getattr(bt, "_Arriving", lambda: (lambda _t: None))()
    out: list = []
    time.sleep(float(plan["first"]))
    for x in items:
        word = next((w for w in plan.get("leave") or [] if w in x["text"]), None)
        if word:
            plan["leave"].remove(word)
        out.append(x["text"] if word else mark + x["text"])
        listener(_json.dumps({"paragraphs": out}, ensure_ascii=False)[:-2])
        if plan.get("break_after") and len(out) == plan["break_after"]:
            plan["break_after"] = 0
            return {"ok": False, "error": "service_unavailable", "message": "simulated: the answer broke off", "retry_after_s": 3,
                    "partial_text": _json.dumps({"paragraphs": out}, ensure_ascii=False)[:-2]}
        time.sleep(float(plan["each"]))
    return {"ok": True, "usage": {"input_tokens": 0, "output_tokens": 0}, "text": _json.dumps({"paragraphs": out}, ensure_ascii=False)}


# e2e/zero_skip.mjs, Spanish read in English: a real translation. The Spanish line
# again behind "In English:" is refused by the app, as it should be.
_ENGLISH = {
    "La puerta estaba": "The door was open, but there was nobody in the house. She did not know what to do.",
    "Cuando el hombre": "When the man arrived, everyone was in the street and he said nothing.",
    "Ahora tengo que": "Now I have to go, but tomorrow I will come back with them to see what happens.",
}


def _in_english(text: str, mark: str) -> str:
    return next((en for es, en in _ENGLISH.items() if "English" in mark and text.startswith(es)), text)


def _fake_book_call(prompt: str, api_key: str, model: str) -> dict:
    """Books translation stand-in: grounded (each original paragraph, marked as
    the target language), one paragraph out per paragraph in."""
    import json as _json
    # Test control: the next N translation attempts fail like an overloaded
    # Gemini (HTTP 503), through the app's REAL retry/backoff path.
    with _lock:
        failing = CONFIG.get("translate_fail", 0) > 0
    if failing:
        def _attempt() -> str:
            with _lock:
                if CONFIG.get("translate_fail", 0) > 0:
                    CONFIG["translate_fail"] -= 1
                    CALLS.append({"translation_failed": True, "started": time.time()})
                    raise RuntimeError("503 UNAVAILABLE. The model is overloaded. Please try again later.")
            return ""
        res = ss._gemini_call_with_retry(_attempt)  # noqa: SLF001
        if not res.get("ok"):
            return res
    items = _json.loads(prompt.split("Paragraphs (JSON):", 1)[1].strip())
    if CONFIG.get("stream"):  # e2e/early_text.mjs: the answer arrives paragraph by paragraph, as Gemini's does
        return _streamed(items, "हिंदी में: " if "into Hindi" in prompt else "In English: ")
    if CONFIG.get("real_gate"):  # e2e/books_flow.mjs: every request stands in the app's own queue
        def _send() -> str:
            with _gl._slot("e2e"):  # noqa: SLF001
                with _lock:
                    STARTED.append({"book": "translation", "page": items[0]["text"], "at": time.time()})
                time.sleep(CONFIG["delay"])
            return ""
        res = ss._gemini_call_with_retry(_send, op="e2e", model="e2e")  # noqa: SLF001
        if not res.get("ok"):
            return res
    mark = "हिंदी में: " if "into Hindi" in prompt else "In English: "
    time.sleep(0.2)
    return {"ok": True, "usage": {"input_tokens": 0, "output_tokens": 0},
            "text": _json.dumps({"paragraphs": [mark + _in_english(x["text"], mark) for x in items]}, ensure_ascii=False)}


from backend import book_translation as _bt  # noqa: E402

_bt._call = _fake_book_call  # type: ignore[assignment]

# The stand-in's "translation" is the English text behind a mark. The app rightly refuses whole English
# sentences in Hindi (tests/test_spoken_language.py), so only text with this mark is let through here.
from backend import spoken_language as _sl  # noqa: E402

_real_foreign_sentences = _sl.foreign_sentences
_sl.foreign_sentences = lambda text, lang, names=(): (
    [] if "हिंदी में: " in (text or "") else _real_foreign_sentences(text, lang, names))
from backend import preparation as _prep  # noqa: E402

_real_group_size = _prep.group_size
_prep.group_size = lambda book, wanted: min(_real_group_size(book, wanted), CONFIG.get("group") or 99)
_prep.LANES = int(os.environ.get("MV_LANES") or _prep.LANES)  # 1: measured without the second request
_prep.THIN_WORDS = 0.0  # the stand-in's short texts say nothing about Gemini's descriptions
ss.GEMINI_AVAILABLE = True
ss._check_consent = lambda: True  # type: ignore[assignment]

_real_get = settings_service.get


def _get():  # type: ignore[no-untyped-def]
    s = _real_get()
    if not s.gemini_api_key or not s.gemini_enabled:
        s = dataclasses.replace(s, gemini_api_key="e2e-fake-key-never-sent", gemini_enabled=True)
    return s


settings_service.get = _get  # type: ignore[method-assign]

# Test control "session_fail": the next N text preparations fail exactly as the
# reported Windows collision did ("This chapter session file could not be read."),
# to check that the page stops at the right place and Retry continues from it.
from fastapi import HTTPException as _HTTPException  # noqa: E402
from backend import magic_paste as _mp  # noqa: E402

_real_prepare_text = _mp.prepare_text


def _prepare_text(sid, lang, ai):  # type: ignore[no-untyped-def]
    with _lock:
        fail = CONFIG.get("session_fail", 0) > 0
        if fail:
            CONFIG["session_fail"] -= 1
    if fail:
        raise _HTTPException(status_code=500, detail="This chapter session file could not be read.")
    return _real_prepare_text(sid, lang, ai)


_mp.prepare_text = _prepare_text

# ---- 3. serve ----------------------------------------------------------------
from backend.main import app  # noqa: E402


@app.get("/__e2e/gemini-calls")
def _calls() -> list[dict]:
    with _lock:
        return sorted(CALLS, key=lambda c: c.get("request") or 0) if all(c.get("request") for c in CALLS) else list(CALLS)


@app.get("/__e2e/started")
def _started() -> list[dict]:
    with _lock:
        return list(STARTED)


@app.get("/__e2e/gate")
def _gate_now() -> dict:
    """Threads that stand in the app's request queue right now."""
    import traceback
    waiting = [i for i, f in sys._current_frames().items()  # noqa: SLF001
               if any(x.name == "_slot" for x in traceback.extract_stack(f)) and
               not any(x.name == "_answer_page" for x in traceback.extract_stack(f))]
    return {"queued": waiting, "sending": [r["scope"] for r in list(_gl._running)]}  # noqa: SLF001


@app.get("/__e2e/meanings")
def _meanings() -> list:
    return MEANINGS


@app.post("/__e2e/config")
def _config(payload: dict) -> dict:
    """Test control: per-page delay (seconds) and pages that fail once."""
    if payload.get("outage_s") is not None:
        # Starts when nothing is on its way: the good answer of a running request
        # would (rightly) end the outage at once. Nothing new is sent meanwhile.
        with _gl._gate:  # noqa: SLF001
            end = time.monotonic() + 20
            while _gl._active and time.monotonic() < end:  # noqa: SLF001
                _gl._gate.wait(0.5)  # noqa: SLF001
            time.sleep(0.15)  # its answer is noted just after it leaves the gate
            return _set_config(payload)
    return _set_config(payload)


def _set_config(payload: dict) -> dict:
    with _lock:
        if "delay" in payload:
            CONFIG["delay"] = float(payload["delay"])
        CONFIG["fail_code"] = payload.get("fail_code", "")
        CONFIG["stream"] = payload.get("stream")
        if "real_gate" in payload:
            CONFIG["real_gate"] = bool(payload["real_gate"])
        CONFIG["delay_magic"] = float(payload.get("delay_magic") or 0)
        CONFIG["slow_start"] = payload.get("slow_start")
        from backend import gemini_health as _h
        _h.DELAYS = (float(payload.get("first_pause") or 4.0), *_h.DELAYS[1:])
        if "outage_s" in payload:  # an earlier request got no answer; the common pause lasts this long
            from backend import gemini_health as _gh
            _gh.reset()
            if payload["outage_s"] is not None:
                _gh.note_failure("timeout")
                _gh._until = time.monotonic() + float(payload["outage_s"])  # noqa: SLF001
                _gh._last_failure = time.monotonic() - 40  # noqa: SLF001
        if "one_slot" in payload:  # as after a rate-limit answer
            _gl._limited_until_successes = 10 ** 6 if payload["one_slot"] else 0  # noqa: SLF001
        # Pages per request (0 = the app's own choice). 1: checks about ONE page's
        # request (its waiting, its failure) stay about that page.
        CONFIG["group"] = int(payload.get("group") or 0)
        # Gemini stays busy for these pages; "pauses": the common pauses, shorter.
        CONFIG["busy"] = [int(x) for x in payload.get("busy") or []]
        CONFIG["slow"], CONFIG["faults"] = payload.get("slow"), payload.get("faults")
        if payload.get("pauses"):
            _h.DELAYS = tuple(float(x) for x in payload["pauses"])
        CONFIG["refuse"] = [int(x) for x in payload.get("refuse") or []]
        if payload.get("fail_clear"):
            FAIL_ONCE.clear()
        for page in payload.get("fail_once", []):
            FAIL_ONCE.add(int(page))
        if "translate_fail" in payload:
            CONFIG["translate_fail"] = int(payload["translate_fail"])
        if "narration_extra" in payload:  # measurement only: equal content in both readers
            CONFIG["narration_extra"] = payload["narration_extra"]
        if "session_fail" in payload:
            CONFIG["session_fail"] = int(payload["session_fail"])
        return {"delay": CONFIG["delay"], "fail_once": sorted(FAIL_ONCE), "translate_fail": CONFIG.get("translate_fail", 0)}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="warning")
