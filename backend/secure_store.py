"""Secure local storage for API keys using Windows DPAPI.

Keys are encrypted with the current Windows user account via
``CryptProtectData`` (DPAPI) and written to ``data/secrets.json`` as
base64 blobs. Plaintext keys are never written to ``settings.json``, logs,
or API responses.

Platform backends (first available wins; plaintext files are never used):

1. ``windows-dpapi`` — Windows (the original implementation, unchanged; keys
   already saved this way keep working).
2. ``os-keyring``    — macOS Keychain / Linux Secret Service / Windows
   Credential Manager through the optional ``keyring`` package, if installed.
3. ``env``           — read-only: ``MANGAVERSE_GEMINI_API_KEY`` (and
   ``MANGAVERSE_GROK_API_KEY``) set by the user for headless installs. The
   app-specific prefix is deliberate, so an unrelated ``GEMINI_API_KEY`` in a
   developer's shell is never picked up silently.

If none is usable the module reports that honestly via :func:`available`
instead of silently falling back to plaintext storage.
"""
from __future__ import annotations

import base64
import ctypes
import json
import os
import sys
import threading
from pathlib import Path
from typing import Any

from . import safe_io
from .config import DATA_DIR

SECRETS_PATH: Path = DATA_DIR / "secrets.json"
_ENTROPY = b"MangaVerseAI::api-keys::v1"

# --- Windows DPAPI bindings -------------------------------------------------

class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_uint32),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


def _dpapi_ready() -> bool:
    if os.name != "nt":
        return False
    try:
        return hasattr(ctypes, "windll") and hasattr(ctypes.windll, "crypt32")
    except Exception:  # noqa: BLE001
        return False


def _make_blob(data: bytes) -> tuple[_DataBlob, Any]:
    buf = ctypes.create_string_buffer(data, len(data))
    blob = _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    return blob, buf


def _crypt_protect(data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.c_wchar_p, ctypes.POINTER(_DataBlob),
        ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptProtectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_blob, _in_buf = _make_blob(data)
    ent_blob, _ent_buf = _make_blob(_ENTROPY)
    out_blob = _DataBlob()
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob), "MangaVerseAI", ctypes.byref(ent_blob),
        None, None, 0, ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptProtectData failed (error {ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


def _crypt_unprotect(data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32  # type: ignore[attr-defined]
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DataBlob), ctypes.POINTER(ctypes.c_wchar_p),
        ctypes.POINTER(_DataBlob), ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_uint32, ctypes.POINTER(_DataBlob),
    ]
    crypt32.CryptUnprotectData.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    in_blob, _in_buf = _make_blob(data)
    ent_blob, _ent_buf = _make_blob(_ENTROPY)
    out_blob = _DataBlob()
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob), None, ctypes.byref(ent_blob),
        None, None, 0, ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError(f"CryptUnprotectData failed (error {ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)


_KEYRING_SERVICE = "MangaVerseAI"
_ENV_NAMES = {"gemini_api_key": "MANGAVERSE_GEMINI_API_KEY", "grok_api_key": "MANGAVERSE_GROK_API_KEY"}


def _keyring():
    try:
        import keyring  # type: ignore[import-not-found]
        from keyring.backends import fail  # type: ignore[import-not-found]

        if isinstance(keyring.get_keyring(), fail.Keyring):
            return None
        return keyring
    except Exception:  # noqa: BLE001 - optional dependency
        return None


def backend_name() -> str:
    """Which secure backend new keys will be written to ("none" if none)."""
    if _dpapi_ready():
        return "windows-dpapi"
    if _keyring() is not None:
        return "os-keyring"
    return "none"


def available() -> bool:
    """True when a real OS-protected secret store is usable on this machine."""
    return backend_name() != "none"


def env_secret(name: str) -> str | None:
    var = _ENV_NAMES.get(name)
    value = os.environ.get(var, "").strip() if var else ""
    return value or None


# --- Secrets file -----------------------------------------------------------

_LOCK = threading.Lock()  # read, changed and saved as one step: two keys at once


def _read_store() -> dict[str, Any]:
    return safe_io.read_saved(SECRETS_PATH, {})


def _entry(name: str) -> Any:
    """One entry, only looked at: a file that stays busy counts as not there now."""
    try:
        return _read_store().get(name)
    except safe_io.FileBusy:
        return None


def _write_store(store: dict[str, Any]) -> None:
    safe_io.write_json(SECRETS_PATH, store)


def save_secret(name: str, value: str) -> bool:
    """Encrypt and persist a secret. Returns False if secure storage is unavailable."""
    scheme = backend_name()
    if scheme == "windows-dpapi":
        blob = _crypt_protect(value.encode("utf-8"))
        with _LOCK:
            store = _read_store()
            store[name] = {
                "scheme": "windows-dpapi",
                "data": base64.b64encode(blob).decode("ascii"),
            }
            _write_store(store)
        return True
    if scheme == "os-keyring":
        kr = _keyring()
        try:
            kr.set_password(_KEYRING_SERVICE, name, value)  # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            return False
        with _LOCK:
            store = _read_store()
            store[name] = {"scheme": "os-keyring"}  # marker only; no secret material
            _write_store(store)
        return True
    return False


def load_secret(name: str) -> str | None:
    """Decrypt a stored secret, or None if missing/unreadable.

    Falls back to the explicit ``MANGAVERSE_*_API_KEY`` environment variable.
    """
    entry = _entry(name)
    if isinstance(entry, dict) and entry.get("scheme") == "windows-dpapi" and _dpapi_ready():
        try:
            raw = base64.b64decode(entry.get("data", ""))
            return _crypt_unprotect(raw).decode("utf-8")
        except Exception:  # noqa: BLE001
            return env_secret(name)
    if isinstance(entry, dict) and entry.get("scheme") == "os-keyring":
        kr = _keyring()
        if kr is not None:
            try:
                value = kr.get_password(_KEYRING_SERVICE, name)
                if value:
                    return value
            except Exception:  # noqa: BLE001
                pass
    return env_secret(name)


def secret_source(name: str) -> str:
    """Where the active value comes from: windows-dpapi | os-keyring | env | none."""
    entry = _entry(name)
    if isinstance(entry, dict) and entry.get("scheme") in ("windows-dpapi", "os-keyring"):
        return str(entry["scheme"])
    return "env" if env_secret(name) else "none"


def delete_secret(name: str) -> bool:
    store = _read_store()
    entry = store.get(name)
    if isinstance(entry, dict) and entry.get("scheme") == "os-keyring":
        kr = _keyring()
        if kr is not None:
            try:
                kr.delete_password(_KEYRING_SERVICE, name)
            except Exception:  # noqa: BLE001
                pass
    with _LOCK:
        store = _read_store()
        if name in store:
            del store[name]
            _write_store(store)
            return True
    return False


def has_secret(name: str) -> bool:
    return bool(load_secret(name))
