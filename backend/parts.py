"""The parts that are not in the source: OCR language data, the comic line reader's
models and the offline voice. One place fetches them, started by the launcher after a
yes, or with the button in Settings. Never by itself.

    python -m backend.parts            says what is missing, asks, fetches
    python -m backend.parts --yes      without asking
    python -m backend.parts --status   only says what is there

- Every file comes from one fixed version at its publisher and is kept only when its
  SHA-256 is the one of the file this app was tested with.
- A broken connection is tried again and goes on where it stopped, also after a restart.
- What is there already is not fetched again, and a working file of yours is never replaced.
- Everything goes into ``models/`` of the program folder. Tesseract's own folder, the
  Windows settings and other programs are not touched.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from . import get_ocr_models, line_ocr, mithi_service, ocr, quick_models
from .config import LOCAL_TESSDATA_DIR, PROJECT_ROOT, find_tesseract

logger = logging.getLogger("mangaverse.parts")

BEST = ("tesseract-ocr/tessdata_best", "e2aad9b983032bb1beff9133104a67cdbb87ca4d")  # tag 4.1.0
FAST = ("tesseract-ocr/tessdata_fast", "65727574dfcd264acbb0c3e07860e4e9e9b22185")  # tag 4.1.0
# English last: the app looks into the folder only once English is in it (ocr.py),
# so a half-finished download never hides the languages Tesseract itself has.
TESSDATA: dict[str, tuple[tuple[str, str], int, str]] = {
    "jpn": (BEST, 14330109, "36bdf9ac823f5911e624c30d0553e890b8abc7c31a65b3ef14da943658c40b79"),
    "jpn_vert": (BEST, 14330809, "1258be6eb2a9851f18043234ad18cca13ed32690bfff62b335c898bbea371548"),
    "kor": (BEST, 12528128, "f888d4038348a0c3d25151e7f452bda0d74ca275b18cab146798bcbb94084fff"),
    "chi_sim": (BEST, 13077423, "4fef2d1306c8e87616d4d3e4c6c67faf5d44be3342290cf8f2f0f6e3aa7e735b"),
    "chi_sim_vert": (BEST, 13077507, "ea672a78157199c333aa12ec4e74550077689b545df5fc770903716850c8b2e5"),
    "chi_tra": (BEST, 12985735, "1aa60488574cafa69486d919284f079ca9b68fcc7f6ad8dc1ff1b318dfd97028"),
    "chi_tra_vert": (BEST, 12985521, "bbe518f94b9e3852109113507357bfe7e257834d88d2d1ead44178046bcd2181"),
    "spa": (BEST, 13570187, "e2c1ffdad8b30f26c45d4017a9183d3a7f9aa69e59918be4f88b126fac99ab2c"),
    "osd": (BEST, 10562727, "9cf5d576fcc47564f11265841e5ca839001e7e6f38ff7f7aacf46d15a96b00ff"),
    "hin": (FAST, 1122751, "4c73ffc59d497c186b19d1e90f5d721d678ea6b2e277b719bee4e2af12271825"),
    "eng": (FAST, 4113088, "7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2"),
}
LINE_BYTES = 72_000_000
ORDER = ("languages", "line_reader", "voice")
WORDS = {
    "languages": ("OCR languages", "English, Hindi, Japanese (also vertical), Korean, Chinese (Simplified and Traditional, also vertical), Spanish.",
                  "Apache-2.0", "github.com/tesseract-ocr (tessdata_best and tessdata_fast 4.1.0)"),
    "line_reader": ("Comic line reader", "Reads comic lettering with clearly fewer mistakes than Tesseract alone.",
                    "Apache-2.0 as the authors state. The manga models were tuned on the Manga109-s research data: check its terms before commercial use.",
                    "huggingface.co (Kellenok, PaddlePaddle, Beeam9, loay; fixed versions)"),
    "voice": ("Offline voice (Mithi)", "Natural Hindi and English storyteller voices without internet.",
              "Voice Apache-2.0. It also installs Python packages, two of them under the GPL-3.0 (phonemizer-fork, espeak-ng).",
              "huggingface.co (Oomni, AXEUS6354; fixed versions) and pypi.org"),
}
TRIES = 5


class Stopped(Exception):
    """Somebody pressed Stop. What was fetched is kept for the next time."""


class PartError(Exception):
    """Could not be finished; the text says what to do."""


# ---- one download ------------------------------------------------------------
def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(url: str, part: Path, moved: Callable[[int], None] = lambda n: None, stop: Callable[[], bool] = lambda: False,
             pause: Callable[[float], None] = time.sleep) -> Path:
    """The whole file in ``part``. Goes on where an earlier try stopped."""
    part.parent.mkdir(parents=True, exist_ok=True)
    moved(part.stat().st_size if part.is_file() else 0)
    last: Exception | None = None
    for n in range(TRIES):
        if n:
            pause(min(30, 2 ** n))
        have = part.stat().st_size if part.is_file() else 0
        req = urllib.request.Request(url, headers={"User-Agent": "MangaVerseAI-parts/1.0", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 - fixed https addresses
                if have and r.status != 206:  # the server starts again from the beginning
                    moved(-have)
                    have = 0
                want = have + int(r.headers["Content-Length"]) if r.headers.get("Content-Length") else None
                with open(part, "ab" if have else "wb") as f:
                    while block := r.read(1 << 18):
                        if stop():
                            raise Stopped
                        f.write(block)
                        moved(len(block))
                        have += len(block)
            if want is None or have == want:
                return part
            last = OSError(f"{have:,} of {want:,} bytes came")
        except urllib.error.HTTPError as e:
            if e.code == 416:  # nothing is left to send: it was complete already
                return part
            if e.code < 500 and e.code not in (408, 429):
                raise PartError(f"{url.split('/')[2]} answered {e.code} for {url.rsplit('/', 1)[-1]}. Please report this.") from e
            last = e
        except OSError as e:
            if getattr(e, "errno", None) == 28:
                raise PartError("The disk is full. Make room and start again; what was fetched is kept.") from e
            last = e
    raise PartError(f"{url.split('/')[2]} could not be reached ({last}). Check the internet connection and start again; "
                    "what was fetched is kept.")


# ---- what is there -----------------------------------------------------------
def missing_languages() -> list[str]:
    """Data the app would not find, whichever folder Tesseract is pointed at."""
    have = set(ocr.available_languages() or ())
    if not have:  # no Tesseract (yet): the files can still be looked at
        have = {n for n in TESSDATA if (LOCAL_TESSDATA_DIR / f"{n}.traineddata").is_file()}
    return [n for n in TESSDATA if n not in have]


def _line_reader_there() -> bool:
    return all((line_ocr.MODEL_DIR / f).is_file() for fs in line_ocr.FILES.values() for f in (*fs, "SHA256SUMS"))


def _runtime_problem() -> str | None:
    """ONNX Runtime computes the line reader and the voice; it needs a Microsoft
    library that a new Windows may not have."""
    if importlib.util.find_spec("onnxruntime") is None:
        return "The Python package onnxruntime is missing: start the app once with RUN_MANGAVERSE.ps1, it installs it."
    try:
        importlib.import_module("onnxruntime")
    except Exception:  # noqa: BLE001 - a DLL that cannot be loaded comes as several kinds
        return ("ONNX Runtime cannot start on this computer. Usually the free Microsoft Visual C++ Redistributable (x64) is missing: "
                "close the app and start it again with RUN_MANGAVERSE.ps1, which offers to install it.")
    return None


def status() -> dict[str, Any]:
    gone = missing_languages()
    voice = mithi_service
    parts = {
        # (all that is not in the app's own folder comes: Tesseract looks into one folder only)
        "languages": (not gone, sum(z for n, (_r, z, _h) in TESSDATA.items() if gone and not (LOCAL_TESSDATA_DIR / f"{n}.traineddata").is_file()), gone),
        "line_reader": (_line_reader_there(), 0 if _line_reader_there() else LINE_BYTES, []),
        "voice": (voice.is_installed() and not voice.missing_dependencies(),
                  sum(size for _r, p, size, _u, _s in voice.wanted_files() if not p.is_file()), voice.missing_dependencies()),
    }
    out = []
    for name in ORDER:
        ok, size, lacks = parts[name]
        title, what, licence, source = WORDS[name]
        out.append({"id": name, "title": title, "what": what, "licence": licence, "source": source, "installed": ok,
                    "download_bytes": size, "missing": lacks,
                    "problem": _runtime_problem() if ok and name != "languages" else None})
    return {"parts": out, "complete": all(p["installed"] for p in out), "tesseract": find_tesseract() is not None,
            "data_folder_in_use": ocr.tessdata_path(), "job": job()}


# ---- getting them ------------------------------------------------------------
Say = Callable[[str], None]
Moved = Callable[[int], None]


def _languages(say: Say, moved: Moved, stop: Callable[[], bool]) -> None:
    gone = missing_languages()
    LOCAL_TESSDATA_DIR.mkdir(parents=True, exist_ok=True)
    staging = LOCAL_TESSDATA_DIR.with_name(LOCAL_TESSDATA_DIR.name + ".part")
    # The app uses ONE folder: what Tesseract has in its own must be in this one too.
    for name, ((repo, rev), size, sha) in TESSDATA.items():
        to = LOCAL_TESSDATA_DIR / f"{name}.traineddata"
        if to.is_file() and (_sha(to) == sha or name not in gone and name not in _broken()):
            continue
        say(f"OCR language {name}")
        part = staging / to.name
        download(f"https://raw.githubusercontent.com/{repo}/{rev}/{to.name}", part, moved, stop)
        if part.stat().st_size != size or _sha(part) != sha:
            part.unlink(missing_ok=True)
            raise PartError(f"The data for {name} did not arrive unchanged and was not kept. Start again.")
        if to.is_file():  # could not be opened: kept beside it, never thrown away
            to.replace(to.with_name(f"{to.name}.damaged-{int(time.time())}"))
        part.replace(to)
    shutil.rmtree(staging, ignore_errors=True)
    ocr.use_new_data()
    _quick_copies(say)


def _broken() -> list[str]:
    from .page_language import broken_models, model_status

    if ocr.tesseract_available():
        model_status()
    return broken_models()


def _quick_copies(say: Say) -> None:
    """The faster form (quick_models). Only speed: without it all pages are read just as well."""
    exe = find_tesseract()
    if not exe or quick_models.usable(LOCAL_TESSDATA_DIR):
        return
    tool = Path(exe).with_name("combine_tessdata" + Path(exe).suffix)
    old = quick_models.folder(LOCAL_TESSDATA_DIR)
    try:
        if old.exists():
            if not (old / quick_models.RECORD).is_file():
                return  # not made by this app
            old.replace(old.with_name(f"{old.name}.old-{int(time.time())}"))
        say("Preparing the faster form of the OCR data")
        quick_models.make(LOCAL_TESSDATA_DIR, tool)
        ocr.use_new_data()
    except (OSError, subprocess.SubprocessError) as e:
        logger.warning("No faster copies of the OCR data: %s", str(e)[:200])


def _line_reader(say: Say, moved: Moved, stop: Callable[[], bool]) -> None:
    to = line_ocr.MODEL_DIR
    if _line_reader_there():
        return
    if to.exists():  # not complete
        to.replace(to.with_name(f"{to.name}.incomplete-{int(time.time())}"))
    staging = to.with_name(to.name + ".part")

    def get(url: str) -> bytes:
        part = staging / hashlib.sha256(url.encode()).hexdigest()[:24]
        say("Comic line reader: " + url.rsplit("/", 1)[-1])
        return download(url, part, moved, stop).read_bytes()

    try:
        get_ocr_models.fetch(to, get, lambda s: None)
    except SystemExit as e:  # not the measured file: fetched anew the next time
        shutil.rmtree(staging, ignore_errors=True)
        raise PartError(str(e)) from e
    shutil.rmtree(staging, ignore_errors=True)
    line_ocr.look_again()


def _voice(say: Say, moved: Moved, stop: Callable[[], bool]) -> None:
    say("Offline voice")
    mithi_service.install()
    seen = 0
    while True:
        i = mithi_service.install_state()
        say(i.get("message") or "Offline voice")
        now = int(i.get("bytes_done") or 0)
        moved(now - seen)
        seen = now
        if i["state"] == "ready":
            return
        if i["state"] == "error":
            raise PartError(f"{i.get('error')}. {i.get('message') or ''}".strip())
        if stop():
            raise Stopped
        time.sleep(0.5)


DO = {"languages": _languages, "line_reader": _line_reader, "voice": _voice}


def get(names: list[str], say: Say, moved: Moved = lambda n: None, stop: Callable[[], bool] = lambda: False,
        began: Callable[[str], None] = lambda n: None) -> dict[str, str]:
    """Fetches the named parts; one that fails does not hold up the others. {part: why not}."""
    wrong: dict[str, str] = {}
    for name in ORDER:
        if name in names:
            began(name)
            try:
                DO[name](say, moved, stop)
            except PartError as e:
                wrong[name] = str(e)
            except OSError as e:
                wrong[name] = f"The files could not be written: {e}"
    return wrong


# ---- in the running app ------------------------------------------------------
_lock = threading.Lock()
_job: dict[str, Any] = {"state": "idle", "part": None, "message": "", "bytes_done": 0, "bytes_total": 0, "errors": {}}
_stop = threading.Event()


def job() -> dict[str, Any]:
    with _lock:
        return {**_job, "errors": dict(_job["errors"])}


def _set(**k: Any) -> None:
    with _lock:
        _job.update(k)


def start(names: list[str]) -> dict[str, Any]:
    """In the background; a second press while it works changes nothing."""
    with _lock:
        if _job["state"] == "running":
            return {**_job}
        _job.update(state="running", part=None, message="Starting…", bytes_done=0, bytes_total=0, errors={})
    _stop.clear()

    def moved(n: int) -> None:
        with _lock:
            _job["bytes_done"] = max(0, _job["bytes_done"] + n)

    def work() -> None:
        try:
            _set(bytes_total=sum(p["download_bytes"] for p in status()["parts"] if p["id"] in names))
            wrong = get(names, lambda s: _set(message=s), moved, _stop.is_set, lambda n: _set(part=n))
            _set(state="error" if wrong else "done", errors=wrong, message="")
        except Stopped:
            _set(state="stopped", message="Stopped. What was fetched is kept.")
        except Exception as e:  # noqa: BLE001 - it must never look as if it were still working
            logger.exception("Fetching parts failed")
            _set(state="error", errors={"": f"{type(e).__name__}: {e}"}, message="")
        finally:
            _set(part=None)

    threading.Thread(target=work, name="parts", daemon=True).start()
    return job()


def cancel() -> dict[str, Any]:
    _stop.set()
    return job()


# ---- in the launcher's window --------------------------------------------------
NO_THANKS = PROJECT_ROOT / "models" / "not-now.txt"


def _mb(n: int) -> str:
    return f"{max(1, round(n / 1e6))} MB"


def main(argv: list[str]) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    todo = [p for p in status()["parts"] if not p["installed"]]
    if "--status" in argv:
        for p in status()["parts"]:
            print(f"{p['title']}: {'there' if p['installed'] else 'missing ' + ', '.join(p['missing'])}{' - ' + p['problem'] if p['problem'] else ''}")
        return 1 if todo else 0
    if not todo or ("--ask-once" in argv and NO_THANKS.exists()):
        return 0
    yes = "--yes" in argv
    names, no = [], False
    print("\nThe complete app also needs these free parts. They are other people's work and come from their publishers;\n"
          "every file is checked. Nothing of yours is sent.")
    for p in todo:
        print(f"\n  {p['title']} (about {_mb(p['download_bytes'])}): {p['what']}\n    From: {p['source']}\n    Licence: {p['licence']}")
    print()
    for group, question in ((("languages", "line_reader"), "Get the text recognition (OCR) parts now? [Y/n] "), (("voice",), "Get the offline voice now? [Y/n] ")):
        here = [p["id"] for p in todo if p["id"] in group]
        if not here:
            continue
        try:
            if yes or input(question).strip().lower() in ("", "y", "yes"):
                names += here
            else:
                no = True
        except EOFError:
            print("(nobody answered: not fetched)")
    if no:  # (said by somebody; silence is no answer, and is asked again)
        NO_THANKS.parent.mkdir(parents=True, exist_ok=True)
        NO_THANKS.write_text("The launcher does not ask again for the missing parts.\nGet them any time: Settings > OCR Configuration.\n", encoding="utf-8")
        print("What is missing can be fetched any time: Settings > OCR Configuration.")
    if not names:
        return 0
    total, got, shown, said = sum(p["download_bytes"] for p in todo if p["id"] in names), [0], [0.0], [""]

    def moved(n: int) -> None:
        got[0] += n
        if n and time.time() - shown[0] > 2:
            shown[0] = time.time()
            print(f"    {_mb(got[0])} of about {_mb(total)}", flush=True)

    def say(s: str) -> None:
        if s != said[0]:
            said[0] = s
            print(f"  {s}", flush=True)

    wrong = get(names, say, moved)
    for name, why in wrong.items():
        print(f"\n  NOT finished - {WORDS[name][0]}: {why}", file=sys.stderr)
    print("\nAll parts are there." if not wrong else "\nThe app works without them. Start it again to go on, or use Settings > OCR Configuration.")
    return 1 if wrong else 0


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUTF8", "1")
    sys.exit(main(sys.argv[1:]))
