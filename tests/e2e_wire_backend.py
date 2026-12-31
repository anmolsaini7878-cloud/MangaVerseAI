"""The app exactly as it is, with a stand-in for GOOGLE only (tests/gemini_wire.py).

e2e_fake_gemini_backend.py replaces the app's narration and translation functions,
so with it a browser never sees the app's own handling of Gemini's answers. Here
nothing of the app is replaced: prompts, client, streams, checks, repairs and saving
are the real ones; only the address of Google points to this computer. The answers
are like a small model's: a fence around the JSON, a name left in the page's
letters, one line left in English, now and then no answer at all.

Usage (e2e_run_all.py --only wire): python tests/e2e_wire_backend.py <port>
"""
from __future__ import annotations

import json
import os
import re
import socket
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
data_dir = os.environ.get("MANGAVERSE_DATA_DIR", "")
if not data_dir or not Path(data_dir).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
    sys.exit("refusing to start: MANGAVERSE_DATA_DIR must be an isolated temp folder")

# No way out of this computer, whatever happens.
_connect = socket.socket.connect


def _guarded(self, address):  # type: ignore[no-untyped-def]
    if isinstance(address, tuple) and str(address[0]) not in ("127.0.0.1", "localhost", "::1"):
        raise ConnectionRefusedError(f"wire backend: outside connection to {address[0]!r} blocked")
    return _connect(self, address)


socket.socket.connect = _guarded  # type: ignore[method-assign]

from backend.settings import settings_service  # noqa: E402
from gemini_wire import Ask, Google, Reply  # noqa: E402

s = settings_service.get()
s.gemini_api_key, s.gemini_enabled, s.consent_mode, s.gemini_model = "stand-in-key", True, "session", "gemini-3.1-flash-lite"

LOG: list[dict] = []
FAULTS: list[str] = []  # what happens to the next requests; "" = answered
SCENES = ("दरवाज़ा धीरे से खुलता है।", "तेज़ हवा चलती है।", "रात और गहरी होती है।", "सब लोग चुप हैं।", "एक घंटी बजती है।", "सुबह हो जाती है।")
_lock = threading.Lock()


def picture(n: int, line: str) -> dict:
    scene, hindi = SCENES[(n - 1) % len(SCENES)], f"यह पन्ना {n} है, आगे चलो!"
    who = "誠" if n == 2 else "मीरा"
    said = f'{scene} {who} कहती है, "{hindi}"'
    extra = [{"speaker": None, "text": "They walk home together in the rain.", "kind": "narration"}] if n == 3 else []
    if extra:
        said += " They walk home together in the rain."
    return {"picture": n, "narration": said, "summary": f"पन्ना {n}: {scene}",
            "dialogue": [{"speaker": who, "text": line, "translation": hindi, "type": "spoken"}],
            "script": [{"speaker": None, "text": f"{scene} {who} कहती है,", "kind": "narration"},
                       {"speaker": who, "text": hindi, "kind": "dialogue"}, *extra],
            "characters": [], "cast": [], "uncertain": []}


def answer(ask: Ask) -> Reply:
    p = ask.prompt
    with _lock:
        fault = FAULTS.pop(0) if FAULTS else ""
        kind = ("narration" if ask.pictures and "master storyteller" in p else "lines" if p.startswith("You translate lines") else
                "book" if "Paragraphs (JSON):" in p else "translate" if "professional manga translator" in p else
                "meaning" if "Selected words:" in p else "assistant" if "Reader's question" in p else "memory" if "STORY MEMORY for one book" in p else "recap" if "returning to a book" in p else
                "summary" if "Summarise the material below" in p else "order" if "READING ORDER of the text" in p else "analysis" if ask.pictures else "other")
        LOG.append({"kind": kind, "pictures": ask.pictures, "fault": fault, "stream": ask.stream})
    if fault.isdigit():
        return Reply(http=int(fault), message="This model is currently experiencing high demand.")
    if fault == "sign_in":
        return Reply(html=True)
    if kind == "narration":
        ocr = re.split(r"OCR text[^\n]*:\n", p)[1:]
        lines = [next((x for x in o.splitlines() if x.strip()), "").strip() for o in ocr]
        if "--- Picture 1 (" in p:
            numbers = [int(x) for x in re.findall(r"^--- Picture \d+ \(picture (\d+) of the chapter\)", p, re.M)]
            lines += [""] * len(numbers)
            text = json.dumps({"pictures": [{**picture(n, lines[i]), "picture": i + 1} for i, n in enumerate(numbers)]}, ensure_ascii=False)
        else:
            n = int((re.search(r"^(?:Page|Picture) (\d+)", p, re.M) or [0, 1])[1])
            text = json.dumps({k: v for k, v in picture(n, (lines or [""])[0]).items() if k != "picture"}, ensure_ascii=False)
        text = f"```json\n{text}\n```"
    elif kind == "lines":
        rows = [json.loads(x) for x in p.splitlines() if x.startswith('{"n"')]
        text = json.dumps({"lines": [{"n": r["n"], "text": r["text"].replace("誠", "माकोतो") if "誠" in r["text"] else "वे बारिश में साथ-साथ घर जाते हैं।"}
                                     for r in rows if r["do"] == "translate"]}, ensure_ascii=False)
    elif kind == "book":
        items = json.loads(p.split("Paragraphs (JSON):", 1)[1].strip())
        text = json.dumps({"paragraphs": [f"यह वाक्य {len(x['text'])} अक्षरों वाला अनुवाद है और पूरा है।" for x in items]}, ensure_ascii=False)
    elif kind == "translate":
        text = "यह पूरा अनुवाद है।"
    elif kind == "assistant":
        text = "The answer of the stand-in is complete."
    elif kind == "meaning":
        text = json.dumps({"translation": "", "meaning": "A stand-in meaning.", "uncertain": False, "doubt": ""})
    elif kind == "memory":
        text = json.dumps({"characters": [{"name": "Mira", "description": "keeps the gate", "pages": [1], "certainty": "confirmed"}],
                           "relationships": [{"a": "Mira", "b": "Kael", "relation": "sister and brother", "pages": [1], "certainty": "confirmed"}],
                           "events": [{"text": "The gate opens.", "pages": [1], "certainty": "confirmed"}]})
    elif kind == "recap":
        text = json.dumps({"recap": "Mira stands at the gate and waits.", "stopped_at_page": 1, "characters": ["Mira"]})
    elif kind == "summary":
        text = json.dumps({"title": "At the gate", "summary": "Mira waits at the gate.", "bullets": ["She waits (p. 1)."]})
    elif kind == "order":
        text = json.dumps({"order": [int(n) for n in re.findall(r"^(\d+)\. box", p, re.M)][::-1], "direction": "ltr", "confidence": 0.9, "why": "the panel borders"})
    elif kind == "analysis":
        text = json.dumps({"panels": [{"panel_number": 1, "description": "A person at a gate.", "dialogue": [{"text": "COME WITH ME", "speaker_id": None}]}], "scene_description": "A gate."})
    else:
        text = "OK"
    if fault == "cut":
        return Reply(text[:len(text) * 2 // 3], finish="MAX_TOKENS")
    if fault == "stopped":
        return Reply(text[:len(text) * 2 // 3], finish="SAFETY")
    if fault == "broken":
        return Reply(text, broken=True)
    return Reply(text, wait=0.6 if kind == "narration" else 0.2)


google = Google()
google.reply = answer
google.__enter__()

from backend import mithi_service  # noqa: E402

# No voice model here, so Settings offers its download; it can only fail (no way out), and never touches the real folder.
mithi_service.MODEL_DIR = Path(data_dir) / "models" / "mithi-v2-flash"

from backend.main import app  # noqa: E402


@app.get("/__e2e/asked")
def _asked() -> list[dict]:
    with _lock:
        return list(LOG)


FAIL: list[dict] = []  # {"method", "path" (a pattern), "status", "times"}: the server itself refuses


@app.middleware("http")
async def _refuse(request, call_next):  # type: ignore[no-untyped-def]
    with _lock:
        hit = next((f for f in FAIL if f["times"] > 0 and f["method"] == request.method and re.search(f["path"], request.url.path)), None)
        if hit:
            hit["times"] -= 1
    if hit:
        from fastapi.responses import JSONResponse
        return JSONResponse({"detail": "The disk is full (test)."}, status_code=hit["status"])
    return await call_next(request)


@app.post("/__e2e/fail")
def _fail(payload: dict) -> dict:
    with _lock:
        FAIL[:] = payload["next"]
    return {"ok": True}


@app.post("/__e2e/faults")
def _faults(payload: dict) -> dict:
    with _lock:
        FAULTS[:] = payload["next"]
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=int(sys.argv[1]), log_level="info")
