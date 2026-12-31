"""Which web page may talk to this app (27 Dec).

The backend listens on this computer only, but every website open in the same
browser can still send it requests. Two ways in were reproduced and are closed
here, before any route runs:

* DNS rebinding: a website whose name is made to point at 127.0.0.1 becomes
  "same origin" with the app and could read the library. Its name is still in
  the Host header, so only this computer's own names and plain IP addresses
  (a paired phone in LAN mode uses the IP) are accepted.
* Cross-site requests: a website cannot read the answer (CORS), but the action
  was carried out all the same (replace the pairing PIN, import a backup, use
  up AI requests). A request that a foreign page sent is refused.

Programs on this computer that send no Origin (scripts, tests) work as before.
"""
from __future__ import annotations

import ipaddress
from typing import Mapping
from urllib.parse import urlsplit

from .config import CORS_ORIGINS

_NAMES = {"localhost", "testserver"}  # the second: Starlette's in-process test client
_FOREIGN = "This request came from another website, so MangaVerse did not carry it out."

# Sent with every answer. nosniff: an uploaded file is only ever what we say it is.
HEADERS = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "SAMEORIGIN", "Referrer-Policy": "same-origin"}


def _hostname(host: str) -> str | None:
    try:
        return urlsplit("//" + host.strip()).hostname
    except ValueError:
        return None


def host_ok(host: str | None) -> bool:
    if not host:
        return True  # HTTP/1.0 tools; a browser always sends it
    name = _hostname(host)
    if not name:
        return False
    if name in _NAMES or name.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(name.split("%")[0])
        return True
    except ValueError:
        return False


def _own_origin(origin: str, host: str | None) -> bool:
    if origin in CORS_ORIGINS:
        return True
    try:
        o = urlsplit(origin)
    except ValueError:
        return False
    return o.scheme in ("http", "https") and bool(host) and o.netloc.lower() == host.strip().lower()


def refuse(path: str, headers: Mapping[str, str]) -> tuple[int, str] | None:
    """None = go on; else the status and the reason."""
    host = headers.get("host")
    if not host_ok(host):
        return 421, "MangaVerse answers only under this computer's own address (127.0.0.1 or localhost)."
    if not path.startswith("/api/"):
        return None
    origin = headers.get("origin")
    if origin is not None:
        if _own_origin(origin, host):
            return None
        # The browser extension; its token and identity are checked in capture.py.
        if path.startswith("/api/capture/") and origin.startswith("chrome-extension://"):
            return None
        return 403, _FOREIGN
    # A picture tag, a link or a form of a foreign page may come without Origin.
    if (headers.get("sec-fetch-site") or "").lower() == "cross-site":
        referer = headers.get("referer") or ""
        parts = urlsplit(referer) if referer else None
        if parts and _own_origin(f"{parts.scheme}://{parts.netloc}", host):
            return None
        if path.startswith("/api/capture/") and headers.get("authorization"):
            return None
        return 403, _FOREIGN
    return None
