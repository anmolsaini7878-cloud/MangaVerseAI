"""Local Mithi v2 Flash text-to-speech (offline, no cloud TTS).

Mithi v2 Flash (``Oomni/mithi-v2-flash``) is a 99M-parameter Apache-2.0 TTS model
from Oomni.  This service is the *only* local neural narration engine in
MangaVerse AI; browser SpeechSynthesis remains the zero-download default.

Design rules honoured here:

* The model is **downloaded only when the user asks for it** (``install()``),
  into ``models/mithi-v2-flash`` of the program folder.  Nothing is fetched at app
  start, and an already-complete install is never re-downloaded.
* Inference is **lazy**: the model loads on the first real synthesis request and
  then stays in memory for repeated narration.
* Generated audio is cached on disk using manga id + page + language + voice +
  a SHA-256 of the narration text, so a repeated page costs no inference.
* Text is synthesised locally.  Nothing (text or audio) leaves this machine.
* Missing dependencies / missing weights / load failures are reported honestly
  instead of pretending narration is available.

Licence / credits (kept with the model copy in ``models/mithi-v2-flash/LICENSE``):
Apache-2.0.  Built on Maya2-native (Apache-2.0), Kokoro-82M (Apache-2.0),
indic-bert (MIT), the Maya text normaliser (Apache-2.0) and misaki (Apache-2.0).
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Any

import numpy as np

from .config import DATA_DIR, PROJECT_ROOT

MODEL_ID = "Oomni/mithi-v2-flash"
MODEL_REVISION = "1fc0dd68496a2483508ec764d310146c41ff90be"
MODEL_VERSION = "2.0.0"
MODEL_LICENSE = "Apache-2.0"
MODEL_DIR: Path = PROJECT_ROOT / "models" / "mithi-v2-flash"
CACHE_DIR: Path = DATA_DIR / "audio" / "mithi"
BENCHMARK_PATH: Path = CACHE_DIR / "benchmark.json"
INSTALL_MARKER = ".mithi-installed.json"

SAMPLE_RATE = 24000

# ---------------------------------------------------------------- catalog
# Every voice speaks every supported language.  Gender is model metadata, not a
# guess: the upstream README groups them exactly like this.
VOICES: tuple[dict[str, str], ...] = (
    {"id": "satvik", "name": "Satvik", "gender": "male"},
    {"id": "anirban", "name": "Anirban", "gender": "male"},
    {"id": "nakul", "name": "Nakul", "gender": "male"},
    {"id": "vasant", "name": "Vasant", "gender": "male"},
    {"id": "siddhant", "name": "Siddhant", "gender": "male"},
    {"id": "charvi", "name": "Charvi", "gender": "female"},
    {"id": "ahana", "name": "Ahana", "gender": "female"},
    {"id": "vaidehi", "name": "Vaidehi", "gender": "female"},
    {"id": "malini", "name": "Malini", "gender": "female"},
    {"id": "jahnavi", "name": "Jahnavi", "gender": "female"},
)
VOICE_IDS = tuple(v["id"] for v in VOICES)

# Languages exposed by the app (Mithi supports all 11; MangaVerse needs hi/en).
APP_LANGUAGES: tuple[dict[str, str], ...] = (
    {"id": "hi", "name": "Hindi", "native": "हिन्दी"},
    {"id": "en", "name": "English", "native": "English"},
)
MODEL_LANGUAGES = ("hi", "en", "bn", "gu", "kn", "ml", "mr", "or", "pa", "ta", "te")

# Files required for inference.  Sizes are the upstream release sizes and are
# used for a cheap integrity check (and for honest download progress).
MODEL_FILES: tuple[tuple[str, int], ...] = (
    ("run.py", 356050),
    ("config.json", 3812),
    ("decoder.safetensors", 117901964),
    ("writer.safetensors", 37711456),
    ("voices.safetensors", 2611992),
    ("indic_encoder/config.json", 763),
    ("indic_encoder/model.safetensors", 42628896),
    ("indic_encoder/old2new.npy", 1600128),
    ("indic_encoder/spiece.model", 5646064),
    ("LICENSE", 11357),
)

# (SHA-256 of the files above in MODEL_REVISION.)
MODEL_SHA256: dict[str, str] = {
    "run.py": "e36d7d5381d6e5b82f99cfadf05ee1848027dbcf503c6d2ca3443769f5e429ec",
    "config.json": "d8fb1c38620ae5c334149fe62f82e39525ac3fbb7155d63fe6ff34a55f775f95",
    "decoder.safetensors": "ac23543e42b771a985dd835faff45549e798cdce6893675681f9f0a872478cf8",
    "writer.safetensors": "b64ad7c92e8bfe66797f519ad508532a6a314edb51e2c1cc08003d84ea486562",
    "voices.safetensors": "8d0fac38a44762260e2177c188328659fc06c549bd3ff1064ea978d050c6c37f",
    "indic_encoder/config.json": "4b750e58ef4f52e4fe7c218243af6ba0e3ebf65bb0bb2f76c316fd113a69db3e",
    "indic_encoder/model.safetensors": "839472b327c09e1d68d235c654e20e1ebe9d0101f41b9bc22f31fe9032f6ff9c",
    "indic_encoder/old2new.npy": "5aafbba764e27ff63fad04dbb5a297cc00fb01cb63b29a0efcd4a532a8d3aa54",
    "indic_encoder/spiece.model": "3a1173c2b6e144a02c001e289a05b5dbefddf247c50d4dcf42633158b2968fcb",
    "LICENSE": "c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4",
}

# The same weights for ONNX Runtime: what this app speaks with (no PyTorch, no
# downloaded program code). One fixed revision; each file is checked.
ONNX_ID = "AXEUS6354/mithi-v2-flash-onnx"
ONNX_REVISION = "29c78433de07369d6da987fad0a60d645eb4aa0f"
ONNX_FILES: tuple[tuple[str, int, str], ...] = (
    ("onnx/indic_encoder.onnx", 1524532,
     "1069538f46bc017984780a8442738785689b6efab7694d47196e65e38d9460de"),
    ("onnx/indic_encoder.onnx.data", 82897408,
     "4c54d17264e0bb24e94c453ac0956d19aa1e026f3b7be0087f8c1c18aa17bb76"),
    ("onnx/kokoro_decode.onnx", 2060945,
     "016e6ccee9766295ef04319baa8357b36290721c630692b7fd3066483514ef01"),
    ("onnx/kokoro_decode.onnx.data", 213289600,
     "c60208ede47b6543ed5823999463db04cadc60932ba75d625c11d2e41e8c4e06"),
    ("onnx/kokoro_text.onnx", 86872,
     "0a754e0a96dafef68e02257ca326229383905bd2d454634b1efd3745e6c9684a"),
    ("onnx/kokoro_text.onnx.data", 22427648,
     "832f6273c434d51dc1c689a934b9747c35505c25e5cca5576180a7fdbe8ddbb3"),
    ("onnx/writer_read.onnx", 345467,
     "a0bf575796a0c0fb8301857691eca1c974fa121e8c5bb83e838b9f89d7d00f63"),
    ("onnx/writer_read.onnx.data", 29896704,
     "98125bbdcea786164cdcea30229e9c31cc748a0ae44fbed69cee0ad59c0c05c5"),
    ("onnx/writer_step.onnx", 673400,
     "6c0df79d308be3e51c9f8e66d51ecd08bd7108477bf4ac078b8de9ebda9c4f32"),
    ("onnx/writer_step.onnx.data", 39275520,
     "611ccd12f9adbb7a57d93e11950506a960b6c2258c35b44b1ea6a7ef606367ee"),
)
# What the ONNX engine reads of the original release.
_SHARED = {"config.json", "writer.safetensors", "voices.safetensors", "indic_encoder/config.json",
           "indic_encoder/old2new.npy", "indic_encoder/spiece.model", "LICENSE"}

DEPENDENCIES: tuple[tuple[str, str], ...] = (
    ("torch", "PyTorch"),
    ("transformers", "Transformers"),
    ("safetensors", "safetensors"),
    ("sentencepiece", "SentencePiece"),
    ("soundfile", "soundfile"),
    ("misaki", "misaki (English G2P)"),
    ("espeakng_loader", "espeakng-loader (espeak-ng data)"),
    ("phonemizer", "phonemizer-fork (espeak G2P)"),
    ("spacy", "spaCy"),
    ("num2words", "num2words"),
)

_SPEED_NOTE = (
    "Mithi v2 Flash has no supported speed control. Narration plays at the "
    "model's natural rate; speed is not faked by resampling."
)

_SAFE_ID = re.compile(r"[^A-Za-z0-9_-]+")
_SAFE_AUDIO = re.compile(r"^[A-Za-z0-9_.-]+\.wav$")
_SAFE_HASH = re.compile(r"^[a-f0-9]{16}$")


def voice_name(voice_id: str) -> str:
    for v in VOICES:
        if v["id"] == voice_id:
            return v["name"]
    return voice_id


# Clips are trimmed to a fixed edge margin (see _trim_edges); the version is
# part of the cache key so an untrimmed clip is never mixed with trimmed ones.
AUDIO_EDGE_VERSION = "edges-40ms-v1"
EDGE_KEEP_MS = 40
_EDGE_THRESHOLD = 0.01


def _trim_edges(audio: np.ndarray) -> np.ndarray:
    """Cut leading/trailing silence down to EDGE_KEEP_MS on each side.

    Mithi's clips carry 0-150 ms of variable edge silence. Joined clips then
    pause irregularly; with fixed edges the player's deliberate pause between
    clips is exactly the pause the listener hears. Speech itself (including
    pauses inside the clip) is never touched.
    """
    voiced = np.nonzero(np.abs(audio) > _EDGE_THRESHOLD)[0]
    if len(voiced) == 0:
        return audio
    keep = int(SAMPLE_RATE * EDGE_KEEP_MS / 1000)
    start = max(0, int(voiced[0]) - keep)
    end = min(len(audio), int(voiced[-1]) + 1 + keep)
    return audio[start:end]


# English words are pronounced from the dictionary since 25 Dec (vendor_mithi
# english.py). Only clips whose sound that changes get a new key (they are made
# again locally on next play): English text, and Hindi text with an English word
# in either script. Every other clip keeps its key and its saved audio. Old files
# are never deleted.
_LATIN = re.compile(r"[A-Za-z]")
_DEV_WORD = re.compile(r"[\u0900-\u0963\u0970-\u097f]+")


def _english_rules() -> Any:
    if str(_VENDOR_DIR) not in sys.path:
        sys.path.insert(0, str(_VENDOR_DIR))
    from mithi_tts import english  # type: ignore[import-not-found]

    return english


# Numbers beside these words were read digit by digit before 26 Dec (text_norm).
_PHONE_NUMBER = re.compile(r"(?s)^(?=.*\d{2})(?=.*(?:फ़ोन|फ़ोन|फोन|नंबर|नम्बर|मोबाइल|कोड|खाता|खाते|ऑर्डर|खत्म|कॉल|संपर्क))")


# "Tōru", "café": the marks were read out by name before 28 Dec (vendor frontend.plain_letters).
_MARKED_LATIN = re.compile("[\u00c0-\u024f\u1e00-\u1eff]|[A-Za-z][\u0300-\u036f]")


_DEV_LETTER = re.compile(r"[\u0900-\u0963\u0970-\u097f]")
_SAID_AS_WORDS = re.compile(r"[\d%&$€£₹#+=@°]")


def said_text(text: str, lang: str) -> str:
    """What the voice is given. The Hindi voice also reads English stories (the
    story's language and Mithi's are two settings), and its number rules are
    Hindi: "He was 18" was said "He was अठारह", "50% of" "पचास प्रतिशत of" (28 Dec).
    An English sentence gets the English words for its numbers and signs; the
    voice, its accent and names written in Hindi stay as they are. Hindi,
    Hinglish and Hindi in English letters are not touched."""
    if lang != "hi" or not _SAID_AS_WORDS.search(text) or not _LATIN.search(text):
        return text
    from .spoken_language import _ENGLISH, _ONLY_HINDI

    words = re.findall(r"[a-z]+(?:'[a-z]+)?", text.lower())
    if any(w in _ONLY_HINDI for w in words):
        return text
    hindi = len(_DEV_LETTER.findall(text))
    if hindi and (len(_LATIN.findall(text)) <= 2 * hindi or not any(w in _ENGLISH for w in words)):
        return text
    if not hindi and max(map(len, words), default=0) < 3:
        return text
    _english_rules()  # puts the engine's folder on the path
    from mithi_tts.text_norm import normalize_text  # type: ignore[import-not-found]

    return normalize_text(text, "en")


def _pronunciation_version(text: str, lang: str) -> tuple[str, ...]:
    text = text or ""
    if lang not in ("hi", "en"):
        return ()
    rules = _english_rules()
    if _LATIN.search(text) or _MARKED_LATIN.search(text) or _PHONE_NUMBER.search(text) or (lang == "hi" and any(rules.devanagari_word(w) for w in _DEV_WORD.findall(text))):
        return (rules.VERSION, *((rules.ROMAJI_VERSION,) if rules.has_romaji(text) else ()), *(("plain-letters",) if _MARKED_LATIN.search(text) else ()),
                *(("english-numbers",) if said_text(text, lang) != text else ()))
    return ()


def cache_key(
    text: str,
    lang: str,
    voice: str,
    manga_id: str | None,
    page_number: int | None,
) -> str:
    payload = "\x1f".join(
        (
            MODEL_ID,
            MODEL_VERSION,
            AUDIO_EDGE_VERSION,
            *_pronunciation_version(text, lang),
            lang,
            voice,
            manga_id or "preview",
            str(page_number or 0),
            text,
        )
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class _State:
    """Process-wide install / engine state guarded by one lock."""

    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.install_thread: threading.Thread | None = None
        self.install: dict[str, Any] = {
            "state": "idle",  # idle | downloading | ready | error
            "model_id": MODEL_ID,
            "model_dir": str(MODEL_DIR),
            "files_done": 0,
            "files_total": len(MODEL_FILES),
            "bytes_done": 0,
            "bytes_total": sum(size for _, size in MODEL_FILES),  # (wanted_files() decides when it is asked)
            "percent": 0.0,
            "current_file": None,
            "started_at": None,
            "finished_at": None,
            "error": None,
            "message": "Not downloaded yet.",
        }
        self.engine: Any = None
        self.engine_device: str | None = None
        self.engine_load_seconds: float | None = None
        self.engine_error: str | None = None
        self.engine_note: str | None = None
        self.infer_lock = threading.Lock()
        self.torch_probe: dict[str, Any] | None = None
        self.last_generation: dict[str, Any] | None = None


_state = _State()


# ---------------------------------------------------------------- package checks
def dependency_status() -> list[dict[str, Any]]:
    """Cheap ``find_spec`` checks - does not import torch or any heavy module."""
    out: list[dict[str, Any]] = []
    for module, label in DEPENDENCIES:
        try:
            found = importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            found = False
        out.append({"module": module, "label": label, "installed": found})
    return out


# Only the PyTorch engine needs these; the ONNX Runtime engine does not.
_TORCH_ONLY = {"torch", "transformers", "safetensors"}


def _uses_onnx() -> bool:
    """ONNX Runtime, unless a complete PyTorch installation is in use here."""
    def has(m: str) -> bool:
        return importlib.util.find_spec(m) is not None

    if not all(has(m) for m in _TORCH_ONLY):
        return True
    return has("onnxruntime") and (onnx_available() or not all(_file_ok(MODEL_DIR / rel, size) for rel, size in MODEL_FILES))


def wanted_files() -> list[tuple[str, Path, int, str, str | None]]:
    """What has to be on this computer: (name, where, size, address, SHA-256)."""
    onnx = _uses_onnx()
    out = [(rel, MODEL_DIR / rel, size, f"https://huggingface.co/{MODEL_ID}/resolve/{MODEL_REVISION}/{rel}?download=true", MODEL_SHA256[rel])
           for rel, size in MODEL_FILES if not onnx or rel in _SHARED]
    if onnx:
        base = MODEL_DIR.parent / (MODEL_DIR.name + "-onnx")
        out += [(rel, base / rel, size, f"https://huggingface.co/{ONNX_ID}/resolve/{ONNX_REVISION}/{rel}?download=true", sha)
                for rel, size, sha in ONNX_FILES]
    return out


def missing_dependencies() -> list[str]:
    missing = [d["module"] for d in dependency_status() if not d["installed"]]
    if _uses_onnx():
        missing = [m for m in missing if m not in _TORCH_ONLY]
        if importlib.util.find_spec("onnxruntime") is None:
            missing.insert(0, "onnxruntime")
    return missing


def _file_ok(p: Path, expected: int) -> bool:
    try:
        return p.is_file() and p.stat().st_size == expected
    except OSError:
        return False


def is_installed() -> bool:
    return all(_file_ok(p, size) for _rel, p, size, _url, _sha in wanted_files())


def installed_bytes() -> int:
    total = 0
    for _rel, p, _size, _url, _sha in wanted_files():
        try:
            total += p.stat().st_size
        except OSError:
            pass
    return total


def _torch_probe() -> dict[str, Any]:
    with _state.lock:
        if _state.torch_probe is not None:
            return _state.torch_probe
    probe: dict[str, Any] = {
        "installed": importlib.util.find_spec("torch") is not None,
        "version": None,
        "cuda_available": False,
        "cuda_device": None,
        "cuda_total_memory_mb": None,
        "cuda_runtime": None,
        "error": None,
    }
    if probe["installed"]:
        try:
            import torch  # local import: keeps app startup fast

            probe["version"] = getattr(torch, "__version__", None)
            probe["cuda_available"] = bool(torch.cuda.is_available())
            probe["cuda_runtime"] = getattr(torch.version, "cuda", None)
            if probe["cuda_available"]:
                props = torch.cuda.get_device_properties(0)
                probe["cuda_device"] = props.name
                probe["cuda_total_memory_mb"] = round(props.total_memory / (1024 * 1024))
        except Exception as exc:  # pragma: no cover - environment specific
            probe["error"] = f"{type(exc).__name__}: {exc}"
    with _state.lock:
        _state.torch_probe = probe
    return probe


def _benchmark() -> dict[str, Any] | None:
    try:
        data = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def preferred_device() -> str:
    """Device used for inference.

    A real benchmark is written by :meth:`benchmark_devices`.  If it exists and
    measured a working GPU, CUDA is preferred; otherwise CPU is used.  Without a
    benchmark we pick CUDA when PyTorch reports it, which is the documented
    behaviour of the upstream ``Mithi()`` API.
    """
    probe = _torch_probe()
    bench = _benchmark()
    if bench:
        gpu = bench.get("devices", {}).get("cuda", {})
        if gpu.get("available") and gpu.get("sentences_per_second"):
            return "cuda"
        if bench.get("devices", {}).get("cpu", {}).get("sentences_per_second"):
            return "cpu"
    return "cuda" if probe.get("cuda_available") else "cpu"


def status() -> dict[str, Any]:
    """Honest, side-effect-light status for the UI and API clients."""
    installed = is_installed()
    missing = missing_dependencies()
    probe = _torch_probe() if installed else {
        "installed": importlib.util.find_spec("torch") is not None,
        "cuda_available": False,
        "cuda_device": None,
        "cuda_total_memory_mb": None,
    }
    with _state.lock:
        engine_loaded = _state.engine is not None
        engine_device = _state.engine_device
        load_seconds = _state.engine_load_seconds
        engine_error = _state.engine_error
        install = dict(_state.install)
        last_generation = _state.last_generation
    reasons: list[str] = []
    if not installed:
        reasons.append("Model files are not downloaded yet.")
    if missing:
        reasons.append("Missing Python packages: " + ", ".join(missing))
    if engine_error:
        reasons.append(f"Model failed to load: {engine_error}")
    return {
        "engine": "mithi",
        "label": "Mithi v2 Flash (Local)",
        "model_id": MODEL_ID,
        "model_version": MODEL_VERSION,
        "model_dir": str(MODEL_DIR),
        "license": MODEL_LICENSE,
        "installed": installed,
        "installed_bytes": installed_bytes(),
        "download_bytes_total": sum(f[2] for f in wanted_files()),
        "dependencies": dependency_status(),
        "dependencies_ready": not missing,
        "missing_dependencies": missing,
        "install": install,
        "engine_loaded": engine_loaded,
        "engine_device": engine_device,
        "engine_load_seconds": load_seconds,
        "engine_error": engine_error,
        "engine_note": _state.engine_note,
        "onnx_fallback_available": onnx_available(),
        "preferred_device": preferred_device(),
        "torch": probe,
        "benchmark": _benchmark(),
        "last_generation": last_generation,
        "sample_rate": SAMPLE_RATE,
        "voices": [dict(v) for v in VOICES],
        "languages": [dict(l) for l in APP_LANGUAGES],
        "all_model_languages": list(MODEL_LANGUAGES),
        "speed_supported": False,
        "speed_note": _SPEED_NOTE,
        "local_only": True,
        "cloud_tts": False,
        "available": bool(installed and not missing and not engine_error),
        "reasons": reasons,
        "acknowledgements": [
            "Mithi v2 Flash (Oomni) - Apache-2.0",
            "Maya2-native (Maya Research) - Apache-2.0",
            "Kokoro-82M (hexgrad) - Apache-2.0",
            "indic-bert (AI4Bharat) - MIT",
            "Maya text normaliser - Apache-2.0",
            "misaki + espeak-ng - Apache-2.0 / GPL-3.0 (espeak-ng binary data)",
        ],
    }


# ---------------------------------------------------------------- download
def _download_file(url: str, dest: Path, expected: int, on_chunk, sha: str | None = None) -> None:
    """Stream one file with resume support. ``on_chunk`` gets the byte delta."""
    import requests

    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(dest.suffix + ".part")
    existing = part.stat().st_size if part.is_file() else 0
    if existing == expected and existing > 0 and _is_sha(part, sha):
        # A previous run finished writing but crashed before the rename.
        os.replace(part, dest)
        return
    if existing >= expected:
        part.unlink(missing_ok=True)
        existing = 0
    headers = {"User-Agent": "MangaVerseAI-local-mithi-installer/1.0"}
    mode = "wb"
    if existing:
        headers["Range"] = f"bytes={existing}-"
        mode = "ab"
    with requests.get(url, headers=headers, stream=True, timeout=60) as r:
        if existing and r.status_code == 200:
            # Server ignored the Range header: restart cleanly.
            mode = "wb"
            existing = 0
        elif existing and r.status_code != 206:
            r.raise_for_status()
        else:
            r.raise_for_status()
        written = existing
        with open(part, mode) as fh:
            for chunk in r.iter_content(chunk_size=1024 * 1024):
                if not chunk:
                    continue
                fh.write(chunk)
                written += len(chunk)
                on_chunk(len(chunk))
        if written != expected:
            raise OSError(
                f"{dest.name}: expected {expected} bytes, received {written}"
            )
    if not _is_sha(part, sha):
        part.unlink(missing_ok=True)
        raise OSError(f"{dest.name}: the downloaded file is not the expected one; it was not kept")
    os.replace(part, dest)


def _is_sha(path: Path, sha: str | None) -> bool:
    if sha is None:
        return True
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest() == sha


PACKAGES = PROJECT_ROOT / "backend" / "requirements-tts.txt"


def _get_packages() -> None:
    """The voice's Python packages, into the app's own Python (the .venv), in the tested versions."""
    if not missing_dependencies():
        return
    with _state.lock:
        _state.install["message"] = "Installing the voice's Python packages (a few minutes)…"
    r = subprocess.run([sys.executable, "-m", "pip", "install", "--no-input", "--disable-pip-version-check", "-r", str(PACKAGES)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800, cwd=str(PROJECT_ROOT), check=False)
    importlib.invalidate_caches()
    if missing_dependencies():
        last = [x for x in (r.stderr or r.stdout or "").splitlines() if x.strip()][-1:] or ["no message"]
        raise RuntimeError(f"the Python packages {', '.join(missing_dependencies())} could not be installed: {last[0][:300]}")


def install_state() -> dict[str, Any]:
    with _state.lock:
        return dict(_state.install)


def _install_worker(reset: bool) -> None:
    files = wanted_files()
    with _state.lock:
        _state.install["bytes_total"] = sum(f[2] for f in files)
        _state.install["files_total"] = len(files)
        _state.install.update(
            {
                "state": "downloading",
                "started_at": time.time(),
                "finished_at": None,
                "error": None,
                "message": "Preparing download…",
                "files_done": 0,
                "bytes_done": 0,
                "percent": 0.0,
                "current_file": None,
            }
        )
        total = _state.install["bytes_total"]
    done_base = 0
    try:
        _get_packages()
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        if reset:
            marker = MODEL_DIR / INSTALL_MARKER
            if marker.is_file():
                marker.unlink(missing_ok=True)
        for index, (rel, dest, size, url, sha) in enumerate(files, start=1):
            if dest.is_file() and dest.stat().st_size == size:
                done_base += size
                with _state.lock:
                    _state.install.update(
                        {
                            "files_done": index,
                            "bytes_done": min(done_base, total),
                            "percent": round(min(done_base, total) * 100 / total, 2),
                            "message": f"{rel} already present.",
                        }
                    )
                continue
            with _state.lock:
                _state.install.update(
                    {
                        "current_file": rel,
                        "message": f"Downloading {rel}…",
                    }
                )
            got = [done_base]

            def on_chunk(n: int, got: list[int] = got) -> None:
                got[0] += n
                with _state.lock:
                    _state.install["bytes_done"] = min(total, got[0])
                    _state.install["percent"] = round(min(total, got[0]) * 100 / total, 2)

            _download_file(url, dest, size, on_chunk, sha)
            done_base += size
            with _state.lock:
                _state.install["files_done"] = index
                _state.install["bytes_done"] = min(done_base, total)
                _state.install["percent"] = round(min(done_base, total) * 100 / total, 2)
        with _state.lock:
            _state.install.update(
                {
                    "state": "ready",
                    "message": "Model downloaded. It loads on the first narration.",
                    "finished_at": time.time(),
                    "current_file": None,
                    "percent": 100.0,
                }
            )
            _state.engine_error = None
        marker = MODEL_DIR / INSTALL_MARKER
        marker.write_text(
            json.dumps(
                {
                    "model_id": MODEL_ID,
                    "model_version": MODEL_VERSION,
                    "license": MODEL_LICENSE,
                    "installed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "files": [f[0] for f in files],
                    "source": sorted({f[3].split("/resolve/")[0] for f in files}),
                },
                indent=2,
            ),
            encoding="utf-8",
        )
    except Exception as exc:  # pragma: no cover - network/environment specific
        with _state.lock:
            _state.install.update(
                {
                    "state": "error",
                    "error": f"{type(exc).__name__}: {exc}",
                    "finished_at": time.time(),
                    "message": "Download failed. Existing files were kept; retry to resume.",
                }
            )


def install(reset: bool = False) -> dict[str, Any]:
    """Start (or report) the background download.  Idempotent."""
    with _state.lock:
        if _state.install_thread and _state.install_thread.is_alive():
            return dict(_state.install)
        if is_installed() and not reset and not missing_dependencies():
            _state.install.update(
                {
                    "state": "ready",
                    "percent": 100.0,
                    "bytes_done": _state.install["bytes_total"],
                    "files_done": len(wanted_files()),
                    "message": "Model already installed.",
                }
            )
            return dict(_state.install)
        if not set(missing_dependencies()) & _TORCH_ONLY:
            # Ensure the model dir exists before the thread reports progress.
            MODEL_DIR.mkdir(parents=True, exist_ok=True)
            _state.install.update({"state": "downloading", "error": None, "message": "Preparing…"})
            _state.install_thread = threading.Thread(
                target=_install_worker,
                args=(reset,),
                name="mithi-download",
                daemon=True,
            )
            _state.install_thread.start()
        else:
            _state.install.update(
                {
                    "state": "error",
                    "error": "Missing Python packages: " + ", ".join(missing_dependencies()),
                    "message": "Install the Python packages first.",
                }
            )
        return dict(_state.install)


# ---------------------------------------------------------------- inference
ONNX_DIR = MODEL_DIR.parent / (MODEL_DIR.name + "-onnx") / "onnx"
_VENDOR_DIR = Path(__file__).resolve().parent / "vendor_mithi"


def onnx_available() -> bool:
    return ONNX_DIR.is_dir() and importlib.util.find_spec("onnxruntime") is not None


def _load_onnx_engine() -> Any:
    """Same Apache-2.0 Mithi weights, run through ONNX Runtime (CPU).

    Used when the PyTorch path cannot load, e.g. when Windows Smart App
    Control blocks unsigned native DLLs pulled in by ``transformers``.
    ONNX Runtime's DLLs are Microsoft-signed, so this path still works.
    """
    # A failed PyTorch attempt leaves run.py's embedded importer and its
    # `mithi_tts` package (whose __init__ imports torch) registered; remove
    # both so `mithi_tts` resolves to the vendored ONNX-only package.
    sys.meta_path[:] = [f for f in sys.meta_path if type(f).__name__ != "_Embedded"]
    for name in [m for m in sys.modules if m == "mithi_tts" or m.startswith("mithi_tts.")]:
        sys.modules.pop(name, None)
    sys.modules.pop("mithi_run", None)
    if str(_VENDOR_DIR) not in sys.path:
        sys.path.insert(0, str(_VENDOR_DIR))
    from mithi_tts.onnx_engine import MithiOnnx  # type: ignore[import-not-found]

    return MithiOnnx(str(MODEL_DIR), onnx_dir=str(ONNX_DIR))


_LOAD_LOCK = threading.Lock()  # the model is loaded by one caller at a time


def _load_engine(device: str | None = None) -> Any:
    with _state.lock:
        if _state.engine is not None and (
            device is None or _state.engine_device == device
        ):
            return _state.engine
    # Single flight: a warm-up and a narration request arriving together load
    # the model ONCE (two parallel loads doubled memory and CPU).
    with _LOAD_LOCK:
        with _state.lock:
            if _state.engine is not None and (device is None or _state.engine_device == device):
                return _state.engine
        return _load_engine_now(device)


def _load_engine_now(device: str | None = None) -> Any:
    if not is_installed():
        raise RuntimeError("Mithi model files are not downloaded yet.")
    missing = missing_dependencies()
    if missing:
        raise RuntimeError("Missing Python packages: " + ", ".join(missing))

    target = device or preferred_device()
    started = time.perf_counter()
    force_onnx = os.environ.get("MANGAVERSE_MITHI_BACKEND", "").lower() == "onnx"
    if (force_onnx or importlib.util.find_spec("torch") is None or not all(
            importlib.util.find_spec(m) for m in _TORCH_ONLY)) and onnx_available():
        engine = _load_onnx_engine()
        target = "cpu-onnx"
        with _state.lock:
            _state.engine, _state.engine_device = engine, target
            _state.engine_load_seconds = round(time.perf_counter() - started, 2)
            _state.engine_error = None
        return engine
    try:
        run_py = MODEL_DIR / "run.py"
        spec = importlib.util.spec_from_file_location("mithi_run", run_py)
        if spec is None or spec.loader is None:
            raise RuntimeError(f"Cannot load {run_py}")
        module = importlib.util.module_from_spec(spec)
        # A plain module name keeps the embedded 'mithi_tts' package isolated
        # from any other 'run' module in this environment.
        sys.modules["mithi_run"] = module
        spec.loader.exec_module(module)
        engine = module.Mithi(str(MODEL_DIR), device=target)
    except Exception as exc:
        # Honest failure.  CUDA problems fall back to CPU once, then stop.
        if target == "cuda":
            try:
                spec = importlib.util.spec_from_file_location(
                    "mithi_run", MODEL_DIR / "run.py"
                )
                module = importlib.util.module_from_spec(spec)  # type: ignore[arg-type]
                sys.modules["mithi_run"] = module
                spec.loader.exec_module(module)  # type: ignore[union-attr]
                engine = module.Mithi(str(MODEL_DIR), device="cpu")
                target = "cpu"
                with _state.lock:
                    _state.engine_error = (
                        f"CUDA load failed ({type(exc).__name__}: {exc}); "
                        "using CPU."
                    )
            except Exception as exc2:
                engine, target = _onnx_fallback_or_raise(exc2)
        else:
            engine, target = _onnx_fallback_or_raise(exc)
    elapsed = time.perf_counter() - started
    with _state.lock:
        _state.engine = engine
        _state.engine_device = target
        _state.engine_load_seconds = round(elapsed, 2)
        if target == "cuda":
            _state.engine_error = None
    return engine


def _onnx_fallback_or_raise(exc: Exception) -> tuple[Any, str]:
    """PyTorch path failed: try ONNX Runtime once, else report honestly."""
    torch_err = f"{type(exc).__name__}: {exc}"
    if onnx_available():
        try:
            engine = _load_onnx_engine()
        except Exception as onnx_exc:  # noqa: BLE001
            with _state.lock:
                _state.engine_error = (
                    f"PyTorch load failed ({torch_err}); ONNX fallback failed "
                    f"({type(onnx_exc).__name__}: {onnx_exc})"
                )
            raise RuntimeError(_state.engine_error) from onnx_exc
        with _state.lock:
            # Not an error any more, but keep the reason visible in status.
            _state.engine_error = None
            _state.engine_note = (
                "Running on ONNX Runtime (CPU) because the PyTorch engine could "
                f"not load: {torch_err}"
            )
        return engine, "cpu-onnx"
    with _state.lock:
        _state.engine_error = torch_err
    raise RuntimeError(torch_err) from exc


def release_engine() -> None:
    with _state.lock:
        _state.engine = None
        _state.engine_device = None
        _state.engine_load_seconds = None
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:
        pass


def _validate(lang: str, voice: str) -> tuple[str, str]:
    lang = (lang or "").strip().lower()
    voice = (voice or "").strip().lower()
    if lang not in {l["id"] for l in APP_LANGUAGES}:
        raise ValueError(f"Unsupported language '{lang}'. Use hi or en.")
    if voice not in VOICE_IDS:
        raise ValueError(f"Unknown voice '{voice}'.")
    return lang, voice


def _audio_paths(
    text: str, lang: str, voice: str, manga_id: str | None, page_number: int | None
) -> tuple[Path, Path]:
    key = cache_key(text, lang, voice, manga_id, page_number)
    mid = _SAFE_ID.sub("", manga_id or "preview")[:40] or "preview"
    stem = f"{mid}_{int(page_number or 0):04d}_{lang}_{voice}_{key}"
    return CACHE_DIR / f"{stem}.wav", CACHE_DIR / f"{stem}.json"


def _write_wav(path: Path, audio: np.ndarray) -> None:
    import soundfile as sf

    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(path), np.clip(audio, -1.0, 1.0), SAMPLE_RATE, subtype="PCM_16")


class SynthesisCancelled(Exception):
    """The request was abandoned before generation started (nothing written)."""


def synthesize(
    text: str,
    lang: str = "hi",
    voice: str = "charvi",
    *,
    manga_id: str | None = None,
    page_number: int | None = None,
    force: bool = False,
    cancelled: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Generate (or reuse) narration audio for one text/page.

    ``cancelled`` is checked once this request's turn comes: a request whose
    listener has gone (page changed, Stop) is skipped instead of making the
    audio someone is waiting for queue behind it (SynthesisCancelled).

    Raises ``ValueError`` for bad input and ``RuntimeError`` with an honest
    message when the model or its dependencies are unavailable.
    """
    lang, voice = _validate(lang, voice)
    clean = " ".join((text or "").split())
    if not clean:
        raise ValueError("No narration text was provided.")
    wav_path, meta_path = _audio_paths(clean, lang, voice, manga_id, page_number)
    if not force:
        hit = _cached_meta(wav_path, meta_path, clean)
        if hit is not None:
            return hit

    engine = _load_engine()
    queued = time.perf_counter()
    # One inference at a time: avoids two requests competing for 6 GB VRAM and
    # keeps page order deterministic.
    with _state.infer_lock:
        # The same text may have been generated while this request waited
        # (e.g. a next-page prefetch and the page's own request): never twice.
        if not force:
            hit = _cached_meta(wav_path, meta_path, clean)
            if hit is not None:
                return {**hit, "queue_ms": round((time.perf_counter() - queued) * 1000)}
        if cancelled is not None and cancelled():
            raise SynthesisCancelled("The listener left before this audio was generated.")
        started = time.perf_counter()  # pure generation time, not queueing
        try:
            audio = engine.synthesize(said_text(clean, lang), lang=lang, voice=voice)
        except Exception as exc:
            raise RuntimeError(
                f"Mithi synthesis failed ({type(exc).__name__}): {exc}"
            ) from exc
        generation_ms = round((time.perf_counter() - started) * 1000)
        queue_ms = round((started - queued) * 1000)
        audio = _trim_edges(np.asarray(audio, dtype=np.float32).reshape(-1))
        duration = round(len(audio) / SAMPLE_RATE, 3)
        _write_wav(wav_path, audio)
        meta = _new_meta(wav_path, clean, lang, voice, manga_id, page_number,
                         duration, generation_ms, queue_ms)
        # Atomic-ish metadata write so a half-written JSON is never served.
        tmp = meta_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(meta, indent=2), encoding="utf-8")
        os.replace(tmp, meta_path)
    with _state.lock:
        _state.last_generation = dict(meta)
    return meta


def _cached_meta(wav_path: Path, meta_path: Path, clean: str) -> dict[str, Any] | None:
    """The stored clip for exactly this text, or None."""
    if not (wav_path.is_file() and meta_path.is_file()):
        return None
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if meta.get("text_hash") != hashlib.sha256(clean.encode("utf-8")).hexdigest():
        return None
    with _state.lock:
        _state.last_generation = dict(meta)
    return {**meta, "audio_url": _audio_url(wav_path.name), "cached": True}


# Bumped when served audio changes (v2: start click removed), so the browser
# does not keep an older copy from its long-lived cache.
_AUDIO_URL_VERSION = "2"


def _audio_url(name: str) -> str:
    return f"/api/tts/mithi/audio/{name}?v={_AUDIO_URL_VERSION}"


def declick_wav(data: bytes) -> bytes:
    """Remove the vocoder's start-of-clip click.

    Every generated clip can begin with a short full-scale burst (measured on
    all cached clips: within the first 10 ms, then silence until speech starts
    after ~20 ms). Heard before each clip, it sounds like a beep at every page
    turn. The first 10 ms are muted and the next 10 ms faded in; speech is
    untouched. Anything that is not 16-bit PCM WAV is returned unchanged.
    """
    import io
    import wave

    try:
        with wave.open(io.BytesIO(data)) as wf:
            params = wf.getparams()
            frames = wf.readframes(params.nframes)
        if params.sampwidth != 2 or params.nchannels < 1:
            return data
        x = np.frombuffer(frames, dtype="<i2").astype(np.float32).reshape(-1, params.nchannels)
        mute = int(params.framerate * 0.010)
        fade = int(params.framerate * 0.010)
        if len(x) <= mute + fade:
            return data
        x[:mute] = 0.0
        x[mute:mute + fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)[:, None]
        out = io.BytesIO()
        with wave.open(out, "wb") as ww:
            ww.setparams(params)
            ww.writeframes(np.clip(x, -32768, 32767).astype("<i2").tobytes())
        return out.getvalue()
    except Exception:  # noqa: BLE001 - never block playback on this
        return data


def _new_meta(wav_path: Path, clean: str, lang: str, voice: str, manga_id: str | None,
              page_number: int | None, duration: float, generation_ms: int,
              queue_ms: int) -> dict[str, Any]:
    return {
        "audio_id": wav_path.name,
        "audio_url": _audio_url(wav_path.name),
        "voice": voice,
        "voice_name": voice_name(voice),
        "language": lang,
        "manga_id": manga_id,
        "page_number": page_number,
        "duration_seconds": duration,
        "sample_rate": SAMPLE_RATE,
        "format": "wav",
        "chars": len(clean),
        "text_hash": hashlib.sha256(clean.encode("utf-8")).hexdigest(),
        "cached": False,
        "generation_ms": generation_ms,
        "queue_ms": queue_ms,
        "device": _state.engine_device,
        "model_id": MODEL_ID,
        "local_only": True,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


_WARMED: set[str] = set()
_WARM_LOCK = threading.Lock()  # one warm-up at a time; a second caller waits for it
# A sentence of ordinary narration length: warming with a single word left the
# first real sentence ~3x slower than later ones (1.3 s vs 0.44 s, measured
# 13 Dec 2026 on this PC); a normal sentence pays that one-time cost up front.
_WARM_TEXT = {"hi": "नमस्ते। यह कहानी का पहला हिस्सा है, और हम धीरे-धीरे आगे बढ़ते हैं।",
              "en": "Hello. This is the first part of the story, and we slowly move on."}


def warmup(lang: str = "hi") -> dict[str, Any]:
    """Load the model and the language's text front end once, so the first real
    narration does not pay the start-up cost. Writes no audio file. Cheap no-op
    once a language is warm. Honest failure: returns ``ok: False`` + reason.
    """
    lang, voice = _validate(lang, "charvi")
    if lang in _WARMED and _state.engine is not None:
        return {"ok": True, "already_warm": True, "device": _state.engine_device, "ms": 0}
    if not is_installed():
        return {"ok": False, "error": "Mithi model files are not downloaded yet."}
    started = time.perf_counter()
    with _WARM_LOCK:
        if lang in _WARMED and _state.engine is not None:  # warmed while this call waited
            return {"ok": True, "already_warm": True, "device": _state.engine_device,
                    "ms": round((time.perf_counter() - started) * 1000)}
        try:
            engine = _load_engine()
            with _state.infer_lock:
                engine.synthesize(_WARM_TEXT.get(lang, _WARM_TEXT["en"]), lang=lang, voice=voice)
        except Exception as exc:  # noqa: BLE001 - reported, never hidden
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        _WARMED.add(lang)
    return {
        "ok": True,
        "already_warm": False,
        "device": _state.engine_device,
        "ms": round((time.perf_counter() - started) * 1000),
    }


def warmup_in_background(lang: str = "hi") -> bool:
    """Start loading Mithi for ``lang`` without waiting (when the app starts
    with Mithi as the voice, or Mithi is chosen in Settings), so the first
    Play does not pay the model start-up (~3.8 s cold on this PC). Nothing
    happens when the model is not installed or is already warm."""
    try:
        lang, _v = _validate(lang, "charvi")
    except Exception:  # noqa: BLE001
        return False
    if os.environ.get("MANGAVERSE_NO_PREWARM") == "1":  # unit tests: no model load behind their back
        return False
    if (lang in _WARMED and _state.engine is not None) or not is_installed():
        return False
    threading.Thread(target=warmup, args=(lang,), name=f"mithi-warmup-{lang}", daemon=True).start()
    return True


def preview(lang: str = "hi", voice: str = "charvi") -> dict[str, Any]:
    lang, voice = _validate(lang, voice)
    name = voice_name(voice)
    if lang == "hi":
        text = (
            f"नमस्ते! मैं {name} हूँ। यह मेरी आवाज़ का नमूना है। "
            "मैं हिन्दी और अंग्रेज़ी दोनों में कहानी सुना सकती हूँ।"
        )
    else:
        text = (
            f"Hello! I am {name}. This is a sample of my voice. "
            "I can narrate your manga story in English and Hindi."
        )
    return synthesize(text, lang=lang, voice=voice, manga_id=None, page_number=0)


def resolve_audio(audio_id: str) -> Path:
    """Safe lookup of a cached WAV (no path traversal)."""
    name = Path(audio_id).name
    if not _SAFE_AUDIO.match(name):
        raise ValueError("Invalid audio id")
    path = (CACHE_DIR / name).resolve()
    root = CACHE_DIR.resolve()
    if not str(path).startswith(str(root) + os.sep) or not path.is_file():
        raise FileNotFoundError(name)
    return path


def cached_audio_count() -> int:
    try:
        return sum(1 for p in CACHE_DIR.glob("*.wav"))
    except OSError:
        return 0


def delete_manga_cache(manga_id: str) -> int:
    """Remove cached narration audio for one manga (regenerable cache only)."""
    mid = _SAFE_ID.sub("", manga_id or "")[:40]
    if not mid:
        return 0
    removed = 0
    try:
        for pattern in (f"{mid}_*.wav", f"{mid}_*.json"):
            for path in CACHE_DIR.glob(pattern):
                try:
                    path.unlink()
                    removed += 1
                except OSError:
                    pass
    except OSError:
        pass
    return removed


# ---------------------------------------------------------------- benchmark
_BENCH_TEXT = {
    "hi": "यह एक छोटा वाक्य है जो गति मापने के लिए पढ़ा जा रहा है।",
    "en": "This is a short sentence read to measure local speech speed.",
}


def benchmark_devices(device: str, sentences: int = 3) -> dict[str, Any]:
    """Measure real load time + generation speed on one device.

    Results are written to ``data/audio/mithi/benchmark.json`` so the default
    device can be chosen from evidence rather than assumption.
    """
    device = device.lower()
    if device not in ("cpu", "cuda"):
        raise ValueError("device must be 'cpu' or 'cuda'")
    result: dict[str, Any] = {
        "device": device,
        "available": False,
        "error": None,
        "load_seconds": None,
        "sentences": 0,
        "audio_seconds": 0.0,
        "generation_seconds": 0.0,
        "real_time_factor": None,
        "sentences_per_second": None,
        "peak_memory_mb": None,
        "measured_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    try:
        import torch

        if device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError("CUDA is not available to PyTorch.")
        started = time.perf_counter()
        engine = _load_engine(device)
        result["load_seconds"] = round(time.perf_counter() - started, 2)
        if device == "cuda":
            torch.cuda.reset_peak_memory_stats()
        audio_total = 0.0
        gen_total = 0.0
        with _state.infer_lock:
            for i in range(max(1, sentences)):
                text = _BENCH_TEXT["hi"] if i % 2 == 0 else _BENCH_TEXT["en"]
                t0 = time.perf_counter()
                audio = engine.synthesize(
                    text, lang="hi" if i % 2 == 0 else "en", voice="ahana"
                )
                gen_total += time.perf_counter() - t0
                audio_total += len(audio) / SAMPLE_RATE
        result.update(
            {
                "available": True,
                "sentences": max(1, sentences),
                "audio_seconds": round(audio_total, 2),
                "generation_seconds": round(gen_total, 2),
                "real_time_factor": round(gen_total / audio_total, 3)
                if audio_total
                else None,
                "sentences_per_second": round(max(1, sentences) / gen_total, 3)
                if gen_total
                else None,
            }
        )
        if device == "cuda":
            result["peak_memory_mb"] = round(
                torch.cuda.max_memory_allocated() / (1024 * 1024)
            )
    except Exception as exc:
        result["error"] = f"{type(exc).__name__}: {exc}"

    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    data: dict[str, Any] = {"model_id": MODEL_ID, "model_version": MODEL_VERSION, "devices": {}}
    if BENCHMARK_PATH.is_file():
        try:
            existing = json.loads(BENCHMARK_PATH.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and isinstance(existing.get("devices"), dict):
                data = existing
        except (OSError, json.JSONDecodeError):
            pass
    data.setdefault("devices", {})[device] = result
    data["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    tmp = BENCHMARK_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, BENCHMARK_PATH)
    return data


def reset_for_tests() -> None:
    """Test hook: drop the loaded engine without touching user data."""
    release_engine()
    with _state.lock:
        _state.engine_error = None
        _state.last_generation = None
