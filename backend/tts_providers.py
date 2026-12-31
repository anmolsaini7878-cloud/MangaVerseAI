"""Provider-independent text-to-speech registry.

Story Mode and every other narration feature talk to *this* interface, never to
one engine directly, so engines can be added or removed without breaking
narration. Each provider declares honestly:

* ``cost``      – ``free-offline`` (runs on this computer, no account),
                  ``free-browser`` (the device's own system voices),
                  ``limited-free`` (cloud free tier with quotas) or ``paid``.
                  The app never selects a ``paid`` provider by itself, and
                  none is registered (AGENTS.md forbids paid services).
* ``runs_on``   – ``client`` (speech happens in the browser/phone) or
                  ``server`` (audio is generated on this computer and streamed
                  to whichever device is listening, which is how phones get
                  offline voices in LAN mode).
* ``controls``  – which of speed / pitch / volume are *really* supported.
                  Server audio speed uses the browser's pitch-preserving
                  playback rate (``preservesPitch``), not resampling.

Optional engines (Piper, Kokoro) are detected only. Nothing is downloaded or
installed automatically: model downloads are large and voice licences differ,
so the owner must opt in. See docs/TTS_PROVIDERS.md.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any

from . import mithi_service
from .config import PROJECT_ROOT

MODELS_DIR = PROJECT_ROOT / "models"
PIPER_DIR = MODELS_DIR / "piper"
KOKORO_DIR = MODELS_DIR / "kokoro"

COST_LABELS = {
    "free-offline": "Free · offline (runs on this computer)",
    "free-browser": "Free · uses this device's built-in voices",
    "limited-free": "Free tier · limited quota (internet)",
    "paid": "Paid",
}


def _browser() -> dict[str, Any]:
    return {
        "id": "browser",
        "name": "Device voices (Browser Speech)",
        "cost": "free-browser",
        "cost_label": COST_LABELS["free-browser"],
        "runs_on": "client",
        "offline": "depends-on-device",
        "license": "Provided by the operating system / browser",
        "available": True,  # actual voices are enumerated in the browser
        "installed": True,
        "default": True,
        "controls": {"speed": True, "pitch": True, "volume": True},
        "voices": [],  # browser-side: speechSynthesis.getVoices()
        "languages": [],
        "notes": [
            "Always-available fallback. Voice list, accents and Hindi support depend on the device.",
            "On iPhone/Android the phone's own voices are used.",
        ],
        "reasons": [],
    }


def _mithi() -> dict[str, Any]:
    st = mithi_service.status()
    langs = [{"code": lang["id"], "name": lang.get("name") or lang["id"], "native": lang.get("native")}
             for lang in st["languages"]]
    voices = [
        {
            "id": v["id"],
            "name": v.get("name") or v["id"],
            "gender": v.get("gender"),  # gender *presentation* as labelled by the model authors
            "languages": [lang["code"] for lang in langs],
            "accent": "Indian",
        }
        for v in st["voices"]
    ]
    return {
        "id": "mithi",
        "name": "Mithi v2 Flash (local)",
        "cost": "free-offline",
        "cost_label": COST_LABELS["free-offline"],
        "runs_on": "server",
        "offline": True,
        "license": st.get("license") or "Apache-2.0",
        "available": bool(st.get("available")),
        "installed": bool(st.get("installed")),
        "default": False,
        "controls": {"speed": True, "pitch": False, "volume": True},
        "control_notes": {
            "speed": "Playback rate with pitch preserved (browser time-stretch); the model itself has no speed input.",
            "pitch": "Not supported by this model; not faked.",
        },
        "voices": voices,
        "languages": langs,
        "engine_device": st.get("engine_device"),
        "engine_note": st.get("engine_note"),
        "notes": ["Hindi + English (and 9 more Indian languages) offline. Built on Kokoro-82M."],
        "reasons": list(st.get("reasons") or []),
    }


def _read_piper_voices() -> list[dict[str, Any]]:
    """Voices the owner placed in models/piper (``*.onnx`` + ``*.onnx.json``).

    The licence comes from a ``MODEL_CARD`` / ``LICENSE`` file next to the
    voice; voices without one are listed as ``license: unknown`` and marked
    unusable until the owner confirms the licence in the voice's JSON.
    """
    out: list[dict[str, Any]] = []
    if not PIPER_DIR.is_dir():
        return out
    for onnx in sorted(PIPER_DIR.glob("*.onnx")):
        cfg_path = onnx.with_suffix(".onnx.json")
        try:
            cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        lang = (cfg.get("language") or {}).get("code") or cfg.get("espeak", {}).get("voice") or "?"
        license_text = cfg.get("mangaverse_license_confirmed")
        out.append({
            "id": onnx.stem,
            "name": onnx.stem,
            "gender": None,
            "languages": [str(lang).split("_")[0]],
            "accent": str(lang),
            "license": license_text or "unknown — confirm in the voice's MODEL_CARD",
            "usable": bool(license_text),
        })
    return out


def _piper() -> dict[str, Any]:
    has_pkg = importlib.util.find_spec("piper") is not None
    voices = _read_piper_voices()
    reasons = []
    if not has_pkg:
        reasons.append("Optional: the 'piper-tts' Python package is not installed.")
    if not voices:
        reasons.append("No Piper voices in models/piper.")
    elif not any(v["usable"] for v in voices):
        reasons.append("Piper voices found, but none has a confirmed licence yet.")
    return {
        "id": "piper",
        "name": "Piper (optional)",
        "cost": "free-offline",
        "cost_label": COST_LABELS["free-offline"],
        "runs_on": "server",
        "offline": True,
        "license": "Engine GPL-3.0 (piper1-gpl); each voice has its own licence",
        "available": False,  # adapter intentionally not enabled until tested on this machine
        "installed": has_pkg and bool(voices),
        "default": False,
        "controls": {"speed": True, "pitch": False, "volume": True},
        "voices": voices,
        "languages": sorted({lang for v in voices for lang in v["languages"]}),
        "notes": [
            "Many languages, fast on CPU. Voice licences vary (some are non-commercial, e.g. "
            "en_US-lessac and the hi_IN pratham/priyamvada voices). See docs/TTS_PROVIDERS.md.",
        ],
        "reasons": reasons or ["Detected, but the Piper adapter has not been verified on this computer yet."],
    }


def _kokoro() -> dict[str, Any]:
    has_pkg = importlib.util.find_spec("kokoro_onnx") is not None
    has_model = KOKORO_DIR.is_dir() and any(KOKORO_DIR.glob("*.onnx"))
    reasons = []
    if not has_pkg:
        reasons.append("Optional: the 'kokoro-onnx' package (MIT) is not installed.")
    if not has_model:
        reasons.append("Kokoro-82M model files (Apache-2.0) are not in models/kokoro.")
    return {
        "id": "kokoro",
        "name": "Kokoro-82M (optional)",
        "cost": "free-offline",
        "cost_label": COST_LABELS["free-offline"],
        "runs_on": "server",
        "offline": True,
        "license": "Apache-2.0 weights; kokoro-onnx MIT; uses espeak-ng (GPL-3.0) for phonemes",
        "available": False,
        "installed": has_pkg and has_model,
        "default": False,
        "controls": {"speed": True, "pitch": False, "volume": True},
        "voices": [],
        "languages": [],
        "notes": [
            "Would add US/UK English voices. Not needed: the Mithi voice below already speaks Hindi and English.",
        ],
        "reasons": reasons or ["Detected, but the Kokoro adapter has not been verified on this computer yet."],
    }


PROVIDERS = {"browser": _browser, "mithi": _mithi, "piper": _piper, "kokoro": _kokoro}


def list_providers() -> list[dict[str, Any]]:
    out = []
    for build in PROVIDERS.values():
        try:
            out.append(build())
        except Exception as exc:  # noqa: BLE001 - one broken engine must not hide the others
            out.append({"id": build.__name__.strip("_"), "available": False,
                        "reasons": [f"Status check failed: {type(exc).__name__}"]})
    return out


def get_provider(provider_id: str) -> dict[str, Any] | None:
    build = PROVIDERS.get(provider_id)
    return build() if build else None


def resolve_choice(requested: str | None) -> dict[str, Any]:
    """Pick the engine for narration. Falls back ONLY to the free browser voice,
    never to anything paid, and reports that a fallback happened."""
    if requested and requested in PROVIDERS:
        p = get_provider(requested)
        if p and p.get("available"):
            return {"provider": requested, "fallback": False, "reason": None}
        reason = "; ".join((p or {}).get("reasons") or []) or "not available"
        return {"provider": "browser", "fallback": True,
                "reason": f"{requested} is unavailable ({reason}). Using device voices instead."}
    return {"provider": "browser", "fallback": False, "reason": None}
