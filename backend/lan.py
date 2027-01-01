"""Optional private LAN access (phones/tablets on the same Wi-Fi).

Architecture
------------
* The FastAPI backend ALWAYS listens on 127.0.0.1 only. It is never exposed.
* When LAN mode is on, the launcher binds the Vite web server to the local
  network; Vite proxies ``/api`` to the backend and appends the real client
  address to ``X-Forwarded-For``.
* This module classifies each request as *local* (this computer) or *remote*
  (another device) and enforces:
    - LAN disabled (default)  → every remote request gets 403.
    - LAN enabled             → a remote device must pair once with an 8-digit
      PIN shown on the host computer; it then receives an HttpOnly device
      cookie. Devices can be revoked individually or all at once.
    - Host-only actions (API keys, consent, LAN admin, model downloads, backup
      restore) are refused for remote devices even after pairing.
* Pairing attempts are rate limited per client address.
* The Gemini API key never leaves the host; paired devices use AI features
  through the host exactly like the host browser does.

Limitations (documented honestly): plain HTTP on the home network (no TLS), so
use it only on a trusted Wi-Fi. One server = one user profile; paired devices
share that profile (bookmarks, progress, AI key usage). This is not a
multi-account system.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import safe_io
from .config import DATA_DIR

LAN_PATH: Path = DATA_DIR / "lan.json"
COOKIE_NAME = "mv_device"
PAIRING_SECONDS = 180 * 24 * 3600  # a paired device has to enter the PIN again after this time
MAX_FAILED_PAIRINGS = 8
FAILED_WINDOW_SECONDS = 600

_LOCK = threading.RLock()
_failures: dict[str, list[float]] = {}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _load() -> dict[str, Any]:
    default = {"enabled": False, "pin_hash": None, "pin_created_at": None, "devices": []}
    default.update(safe_io.read_saved(LAN_PATH, {}))
    return default


def _save(data: dict[str, Any]) -> None:
    safe_io.write_json(LAN_PATH, data)


# ---------------------------------------------------------------------------
# Request classification
# ---------------------------------------------------------------------------


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    if host in ("localhost", "testclient"):
        return True
    try:
        return ipaddress.ip_address(host.split("%")[0]).is_loopback
    except ValueError:
        return False


def client_address(peer_host: str | None, forwarded_for: str | None) -> str:
    """The real client address.

    If the TCP peer is not loopback, the peer itself is the client (the backend
    should never be reachable that way, but we stay safe). If the peer is
    loopback and an ``X-Forwarded-For`` header exists, the LAST entry is the
    address appended by our own Vite proxy; earlier entries are client-supplied
    and untrusted.
    """
    if not _is_loopback(peer_host):
        return peer_host or "unknown"
    if forwarded_for:
        last = forwarded_for.split(",")[-1].strip()
        if last:
            return last
    return peer_host or "127.0.0.1"


def is_local_request(peer_host: str | None, forwarded_for: str | None) -> bool:
    return _is_loopback(client_address(peer_host, forwarded_for))


# Paths a remote device may call before pairing.
_PUBLIC_REMOTE = {("GET", "/api/health"), ("POST", "/api/lan/pair"), ("GET", "/api/lan/whoami")}


def host_only(method: str, path: str) -> bool:
    """Actions reserved for the host computer even for paired devices."""
    if path.startswith("/api/lan/") and path not in ("/api/lan/pair", "/api/lan/whoami"):
        return True
    if path.startswith("/api/settings/") and method in ("PUT", "DELETE"):
        key = path.rsplit("/", 1)[-1]
        if key in ("gemini_api_key", "grok_api_key", "consent_mode", "gemini_enabled",
                   "grok_enabled", "gemini_model"):
            return True
    if path.startswith(("/api/tts/mithi/install", "/api/parts/", "/api/updates")) or path == "/api/tts/mithi/benchmark":
        return True
    if path.startswith(("/api/backup/import", "/api/backup/full")):
        return True  # the whole library, and replacing it
    if path.startswith("/api/trash") and method == "DELETE":
        return True  # "Delete forever" / "Empty" cannot be undone
    if path.startswith("/api/ai/gemini/") and method == "POST":
        return True  # key tests / model verification spend the owner's quota
    return False


def check_request(method: str, path: str, peer_host: str | None, forwarded_for: str | None,
                  cookie_value: str | None) -> tuple[bool, int, str]:
    """Return (allowed, status, reason)."""
    if not path.startswith("/api/"):
        return True, 200, ""
    if is_local_request(peer_host, forwarded_for):
        return True, 200, ""
    if (method, path) in _PUBLIC_REMOTE and method != "OPTIONS":
        return True, 200, ""
    state = _load()
    if not state.get("enabled"):
        return False, 403, "LAN access is disabled on the host computer (Settings → Devices)."
    if not device_for_cookie(cookie_value, state):
        return False, 401, "This device is not paired. Enter the pairing PIN shown on the host computer."
    if host_only(method, path):
        return False, 403, "This action is only allowed on the host computer."
    return True, 200, ""


# ---------------------------------------------------------------------------
# Admin (host only)
# ---------------------------------------------------------------------------


def status(port: int | None = None) -> dict[str, Any]:
    s = _load()
    addresses = local_addresses()
    return {
        "enabled": bool(s.get("enabled")),
        "pin_set": bool(s.get("pin_hash")),
        "pin_created_at": s.get("pin_created_at"),
        "devices": [
            {k: d.get(k) for k in ("id", "name", "paired_at", "last_seen_at", "address")}
            for d in s.get("devices", [])
        ],
        "addresses": addresses,
        # Only when asked with the web app's port: does it answer on the network?
        "listening": listening(port, addresses) if port and s.get("enabled") else None,
        "note": (
            "LAN mode exposes only the web app on your Wi-Fi; the backend stays on this "
            "computer. Traffic is plain HTTP — use a trusted home network only."
        ),
    }


def set_enabled(enabled: bool) -> dict[str, Any]:
    with _LOCK:
        s = _load()
        s["enabled"] = bool(enabled)
        out: dict[str, Any] = {}
        if enabled and not s.get("pin_hash"):
            pin = _new_pin()
            s["pin_hash"], s["pin_created_at"] = _hash(pin), _now()
            out["pin"] = pin  # shown once, on the host only
        if not enabled:
            s["devices"] = []  # disabling disconnects every device
        _save(s)
    return {**status(), **out}


def _new_pin() -> str:
    return f"{secrets.randbelow(10**8):08d}"


def regenerate_pin() -> dict[str, Any]:
    with _LOCK:
        s = _load()
        pin = _new_pin()
        s["pin_hash"], s["pin_created_at"] = _hash(pin), _now()
        _save(s)
    return {**status(), "pin": pin}


def revoke_device(device_id: str | None = None) -> dict[str, Any]:
    with _LOCK:
        s = _load()
        s["devices"] = [] if device_id is None else [d for d in s["devices"] if d.get("id") != device_id]
        _save(s)
    return status()


# ---------------------------------------------------------------------------
# Pairing (remote)
# ---------------------------------------------------------------------------


def _rate_limited(address: str) -> bool:
    now = time.time()
    hits = [t for t in _failures.get(address, []) if now - t < FAILED_WINDOW_SECONDS]
    _failures[address] = hits
    return len(hits) >= MAX_FAILED_PAIRINGS


def pair(pin: str, device_name: str, address: str) -> tuple[bool, str, str | None]:
    """Return (ok, message, cookie_token)."""
    with _LOCK:
        s = _load()
        if not s.get("enabled"):
            return False, "LAN access is disabled on the host computer.", None
        if _rate_limited(address):
            return False, "Too many wrong PINs. Wait 10 minutes and try again.", None
        pin = "".join(ch for ch in str(pin or "") if ch.isdigit())
        if not s.get("pin_hash") or not hmac.compare_digest(_hash(pin), s["pin_hash"]):
            _failures.setdefault(address, []).append(time.time())
            return False, "Wrong PIN.", None
        token = secrets.token_urlsafe(32)
        name = "".join(ch for ch in str(device_name or "Device") if ch.isprintable())[:60] or "Device"
        s["devices"].append({
            "id": secrets.token_hex(8), "name": name, "token_hash": _hash(token),
            "paired_at": _now(), "last_seen_at": _now(), "address": address,
        })
        s["devices"] = s["devices"][-20:]
        _save(s)
        _failures.pop(address, None)
        return True, "Paired.", token


def _expired(device: dict[str, Any]) -> bool:
    """The cookie ends after PAIRING_SECONDS by itself, but only in an honest browser: the server counts, too."""
    try:
        return time.time() - datetime.fromisoformat(str(device.get("paired_at"))).timestamp() > PAIRING_SECONDS
    except (ValueError, OverflowError, OSError):
        return False  # no readable date: not a reason to lock out a device the owner can remove


def device_for_cookie(cookie_value: str | None, state: dict[str, Any] | None = None) -> dict[str, Any] | None:
    if not cookie_value:
        return None
    s = state or _load()
    h = _hash(cookie_value)
    for d in s.get("devices", []):
        if hmac.compare_digest(d.get("token_hash", ""), h):
            return None if _expired(d) else d
    return None


# ---------------------------------------------------------------------------
# Network helpers
# ---------------------------------------------------------------------------


def listening(port: int, addresses: list[str]) -> bool | None:
    """Whether the web app answers on this computer's own network addresses.

    Before the restart that LAN mode needs, it listens on 127.0.0.1 only and a
    phone gets "connection refused". Only own addresses are tried; a firewall
    does not show here. ``None``: there is no address to try.
    """
    if not addresses:
        return None
    for a in addresses:
        try:
            socket.create_connection((a, port), 0.5).close()
            return True
        except OSError:
            continue
    return False


def local_addresses() -> list[str]:
    """Private IPv4 addresses of this computer (for the phone URL). The one the
    computer uses for its network traffic comes first: others can belong to
    virtual adapters that no phone can reach."""
    found: set[str] = set()
    main = None
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    try:  # the address used for the default route (no packet is sent)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("10.255.255.255", 1))
            main = sock.getsockname()[0]
            found.add(main)
        finally:
            sock.close()
    except OSError:
        pass
    out = []
    for a in sorted(found, key=lambda x: (x != main, x)):
        try:
            ip = ipaddress.ip_address(a)
        except ValueError:
            continue
        if ip.is_private and not ip.is_loopback and not ip.is_link_local:
            out.append(a)
    return out
