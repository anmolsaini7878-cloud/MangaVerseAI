"""Magic Copy-Paste — chapter sessions (own page, own storage, own progress).

Storage (local only): ``data/magic_paste/<session id>/``
    session.json          ops, blocks, reconstruction, corrections, progress
    images/<sha256>.<ext> captured images, byte-for-byte as received
    cache/ocr-*.json      OCR + in-page order per image (content-addressed)
    cache/narr-*.json     AI narration per image (key = image + OCR + language + style)
    translations/<t>.json batched text translations (shared Books engine)

Capture paths (both end in ``ingest``):
- the app's own page (clipboard): ``POST /api/magic/sessions/{id}/capture``,
  app origin only (exact host AND port), large pastes in parts;
- the browser extension: ``POST /api/capture/chapter`` — pairing token +
  extension origin + rate limit (``capture.authorize``).
Never: HTML rendered or executed, remote images fetched by the server, keys
or page content logged.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import re
import shutil
import tempfile
import threading
import contextlib
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterator

from fastapi import APIRouter, Body, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse

from . import magic_reconstruct as mr
from . import safe_io
from . import spoken_text
from .config import DATA_DIR

router = APIRouter()

MAGIC_DIR: Path = DATA_DIR / "magic_paste"
# Limits (override with environment variables; reached limits are explained).
MAX_IMAGE_BYTES = int(os.environ.get("MV_MAGIC_MAX_IMAGE_MB", "50")) * 1024 * 1024
MAX_REQUEST_BYTES = int(os.environ.get("MV_MAGIC_MAX_REQUEST_MB", "256")) * 1024 * 1024
MAX_HTML_BYTES = int(os.environ.get("MV_MAGIC_MAX_HTML_MB", "32")) * 1024 * 1024
MAX_SESSION_IMAGES = int(os.environ.get("MV_MAGIC_MAX_IMAGES", "3000"))
MAX_SESSION_BLOCKS = int(os.environ.get("MV_MAGIC_MAX_BLOCKS", "20000"))
NARRATION_VERSION = 1
_ID = re.compile(r"^[0-9a-f]{32}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
_log = logging.getLogger("mangaverse.ocr")
_MIME = {"png": "image/png", "jpg": "image/jpeg", "gif": "image/gif", "webp": "image/webp", "bmp": "image/bmp"}


def _lock(sid: str) -> threading.Lock:
    with _guard:
        return _locks.setdefault(sid, threading.Lock())


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _dir(sid: str) -> Path:
    if not _ID.match(sid or ""):
        raise HTTPException(status_code=422, detail="Invalid session id.")
    return MAGIC_DIR / sid


def _keep(sid: str, path: Path, value: Any) -> None:
    """Save a prepared result, unless its chapter was removed meanwhile: work
    still running then must not bring the folder back (29 Dec: one with only
    ``cache/`` stayed behind)."""
    if _dir(sid).is_dir():
        safe_io.write_json(path, value)


def _path(sid: str) -> Path:
    return _dir(sid) / "session.json"


def _prev_path(sid: str) -> Path:
    return _dir(sid) / "session.prev.json"  # the last good version, for recovery


def _valid_session(s: Any, sid: str) -> bool:
    return isinstance(s, dict) and s.get("id") == sid and isinstance(s.get("blocks"), list)


def load(sid: str) -> dict[str, Any]:
    """Read a chapter session. Reads and saves of the same session are
    serialised (safe_io), so a read never collides with a save on Windows. A
    file that is unreadable (damaged, or missing after an interrupted save) is
    recovered from the previous good version; the damaged file is kept aside,
    never deleted."""
    p, prev = _path(sid), _prev_path(sid)
    try:
        s = safe_io.read_json(p, None)
        if s is not None and _valid_session(s, sid):
            return s
        problem = "missing" if s is None else "not a chapter session"
    except safe_io.FileBusy as e:
        raise HTTPException(status_code=503, detail=(
            "The chapter session file is in use by another program right now (for example antivirus "
            "scanning). Nothing was lost - try again in a moment.")) from e
    except safe_io.FileCorrupt:
        problem = "damaged"
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"This chapter session file could not be read ({type(e).__name__}).") from e
    try:
        old = safe_io.read_json(prev, None)
    except (OSError, ValueError):
        old = None
    if old is None or not _valid_session(old, sid):
        if problem == "missing":
            raise HTTPException(status_code=404, detail="Chapter session not found.")
        raise HTTPException(status_code=500, detail=(
            f"This chapter session file is {problem} and no earlier good copy exists. The file was kept "
            "unchanged; nothing was deleted."))
    if problem == "damaged":
        safe_io.set_aside(p)  # kept for inspection; the next save writes a good file
    info = old.setdefault("info", {})
    info["recovered"] = {"from": "previous saved version", "problem": problem, "at": _now(),
                         "saved_at": old.get("updated_at")}
    return old


def save(s: dict[str, Any]) -> None:
    """Atomic save (unique temp file, flushed, swapped in); the version it
    replaces is kept as session.prev.json for recovery."""
    s["updated_at"] = _now()
    safe_io.write_json(_path(s["id"]), s, keep_previous=_prev_path(s["id"]))


def new_session(title: str = "") -> dict[str, Any]:
    sid = uuid.uuid4().hex
    s = {"id": sid, "created_at": _now(), "updated_at": _now(), "title": (title or "").strip()[:200],
         "source_url": None, "language": None, "ops": [], "blocks": [], "reconstruction": None,
         "corrections": {"moves": [], "skipped": []}, "progress": None, "info": {}}
    save(s)
    return s


def _app_origin(request: Request) -> None:
    from .capture import _app_origin_ok

    if not _app_origin_ok(request):
        raise HTTPException(status_code=403, detail="Not allowed from this origin.")


# ------------------------------------------------------------------ ingest
def _store_image(sid: str, data: bytes, name: str | None, url: str | None) -> dict[str, Any] | str:
    """Store bytes unchanged; returns image info or an error reason."""
    if len(data) > MAX_IMAGE_BYTES:
        return f"larger than {MAX_IMAGE_BYTES // (1024 * 1024)} MB"
    ext = mr.image_type(data)
    if not ext:
        return "not a supported image (PNG, JPEG, WebP, GIF, BMP)"
    sha = hashlib.sha256(data).hexdigest()
    d = _dir(sid) / "images"
    d.mkdir(parents=True, exist_ok=True)
    f = d / f"{sha}.{ext}"
    if not f.exists():
        f.write_bytes(data)
    info = mr.inspect_image(data)
    return {"sha": sha, "ext": ext, "w": info["w"], "h": info["h"], "bytes": len(data),
            "complete": info["complete"], "dhash": info["dhash"], "thumb": info["thumb"],
            "name": (name or "")[:300] or None,
            "url": url}


# Why an image is not captured as data (from the extension; shown and counted).
MISSING_REASONS = {
    "not_loaded": "had not loaded on the page",
    "broken": "missing or broken on the site",
    "http_error": "refused by the site",
    "blocked_cross_site": "blocked: from another site that does not let the page read it",
    "canvas_protected": "drawn on a protected canvas",
    "canvas_empty": "empty canvas",
    "frame_other_site": "inside a frame from another site",
    "too_large": "larger than 30 MB",
    "not_image": "not a supported image",
    "stopped": "capture stopped before it was read",
    "over_limit": "over the capture size limit",
    "timeout": "took too long to download",
    "network": "network problem while downloading",
    "needs_interaction": "the website shows it only after a click",
    "placeholder": "only an empty placeholder was shown in its place",
    "no_permission": "capture permission unavailable",
    "unknown": "could not be read (exact reason unknown)",
}
# What each problem means and what the user can do - shown in the extension
# and on the Magic page. Plain words; the cause is named only when it was
# actually observed ("unknown" says so).
GUIDANCE: dict[str, dict[str, str]] = {
    "http_error": {"group": "restricted", "title": "The website refused these images",
                   "why": "The website refused the image request (for example HTTP 403).",
                   "do": "If the picture is visible on the page, wait for it to finish loading, keep the chapter tab in "
                         "front and press “Retry missing images” in the extension: MangaVerse then copies the picture "
                         "as it is displayed. If it is not shown in your browser either, MangaVerse cannot recover it."},
    "blocked_cross_site": {"group": "restricted", "title": "Browser security blocked direct access",
                           "why": "The picture comes from another website that does not let pages read it "
                                  "(a cross-origin browser restriction).",
                           "do": "Keep the chapter tab in front and press “Retry missing images”: MangaVerse copies the "
                                 "picture as displayed on screen. Or press “Allow the image site” in the extension to "
                                 "fetch the original file (no cookies are sent)."},
    "canvas_protected": {"group": "restricted", "title": "Canvas content cannot be read",
                         "why": "The website draws this picture on a canvas that the browser does not let extensions read.",
                         "do": "Keep the chapter tab in front and press “Retry missing images” (the displayed picture "
                               "may be copied). If that fails, this content cannot be captured with the available "
                               "browser permissions — continue reading on the original website."},
    "frame_other_site": {"group": "restricted", "title": "Frame content is inaccessible",
                         "why": "The picture is inside an embedded frame from another website, which the extension "
                                "cannot read.",
                         "do": "If the website offers it, open the frame's content in its own tab and capture it there; "
                               "otherwise continue reading on the original website."},
    "no_permission": {"group": "restricted", "title": "Capture permission is unavailable",
                      "why": "Chrome did not give the extension permission to read or copy this content.",
                      "do": "Click the MangaVerse icon in Chrome's toolbar while the chapter tab is in front, then press "
                            "“Retry missing images”. Chrome's own pages and the Web Store can never be captured."},
    "not_loaded": {"group": "loading", "title": "Images had not finished loading",
                   "why": "The pictures had not loaded yet (the website loads them while you scroll).",
                   "do": "Scroll through the chapter, or choose “Always scroll through the whole page first”, then "
                         "press “Retry missing images”."},
    "needs_interaction": {"group": "loading", "title": "The website needs a click first",
                          "why": "The website seems to show these pictures only after a click or tap "
                                 "(for example a “Click to load” button).",
                          "do": "Click or tap the pictures on the website so they show, then press “Retry missing images”."},
    "placeholder": {"group": "loading", "title": "Only a loading placeholder was shown",
                    "why": "In these places the website showed an empty placeholder; the page itself had not appeared "
                           "(an empty placeholder is never counted as a captured page).",
                    "do": "Scroll to those pages on the website and wait until you can see them, keep the chapter tab "
                          "in front, then press “Retry missing images”."},
    "canvas_empty": {"group": "loading", "title": "Canvas not drawn yet",
                     "why": "The canvas on the page was still empty.",
                     "do": "Scroll to it, wait until the picture shows, then press “Retry missing images”."},
    "timeout": {"group": "network", "title": "Network timeout",
                "why": "The pictures took too long to download.",
                "do": "Check your internet connection, wait for the page to finish loading, and press "
                      "“Retry missing images”."},
    "network": {"group": "network", "title": "Network problem",
                "why": "The pictures could not be downloaded (the connection failed).",
                "do": "Check your internet connection, wait for the page to finish loading, and press "
                      "“Retry missing images”."},
    "broken": {"group": "broken", "title": "Images are broken on the website",
               "why": "The pictures are missing or broken on the website itself (for example HTTP 404).",
               "do": "Reload the chapter page. If the pictures are broken there too, the website does not have them."},
    "too_large": {"group": "limit", "title": "Image too large", "why": "The picture is larger than 30 MB.",
                  "do": "This picture cannot be added; read it on the original website."},
    "not_image": {"group": "limit", "title": "Unsupported image format",
                  "why": "The file is not a picture format MangaVerse can store, and it could not be converted.",
                  "do": "Keep the chapter tab in front and press “Retry missing images” (the displayed picture may be "
                        "copied)."},
    "over_limit": {"group": "limit", "title": "Chapter too large", "why": "The capture was over the 1 GB limit.",
                   "do": "Capture the chapter in smaller pages (the extension can add each page to the same chapter)."},
    "stopped": {"group": "stopped", "title": "Capture was stopped", "why": "The capture was stopped before these pictures were read.",
                "do": "Press “Resume” or “Retry missing images” in the extension."},
    "reference_only": {"group": "link", "title": "Only a link arrived",
                       "why": "Only a link to the picture arrived, not the picture itself (copy-paste gives links).",
                       "do": "Use “Capture Entire Chapter” in the MangaVerse extension, or copy the picture itself and "
                             "paste it here."},
}
_UNKNOWN_GUIDE = {"group": "unknown", "title": "Some images could not be read",
                  "why": "The exact reason could not be determined.",
                  "do": "Wait for the page to finish loading, keep the chapter tab in front and press “Retry missing "
                        "images”. If it still fails, continue reading on the original website."}
_RESTRICTED = {k for k, g in GUIDANCE.items() if g["group"] == "restricted"}
_HEADLINE = {
    "restricted": "Some chapter images could not be captured because this website restricted access to them.",
    "loading": "Some chapter images had not loaded on the website when they were captured.",
    "network": "Some chapter images could not be downloaded because of a network problem.",
    "broken": "Some chapter images are broken on the website itself.",
    "limit": "Some chapter images were over MangaVerse's limits.",
    "stopped": "The capture was stopped before every image was read.",
    "link": "Some images arrived only as links, not as the pictures themselves.",
    "unknown": "Some chapter images could not be captured. The exact reason could not be determined.",
}


def _page_gaps(s: dict[str, Any]) -> list[dict[str, Any]]:
    """Empty stretches of the reader between consecutive captured chapter
    pictures (positions recorded by the extension), at least 1.5 times as
    tall as a typical page. Measured, never guessed: no positions, no gaps."""
    by = {b["id"]: b for b in s["blocks"]}
    order = (s.get("reconstruction") or {}).get("order") or []
    pics = [(n, by[i]) for n, i in enumerate([i for i in order if by.get(i, {}).get("kind") in ("image", "image_ref")], 1)]
    pos = [(n, (b.get("capture_diag") or {}).get("doc")) for n, b in pics]
    pos = [(n, d) for n, d in pos if isinstance(d, list) and len(d) == 4]
    big = [d for _n, d in pos if d[2] >= 300 and d[3] >= 300]
    if len(big) < 3:
        return []
    hs = sorted(d[3] for d in big)
    med = hs[len(hs) // 2]
    out = []
    # From a page-sized picture to the next picture of any size (a credit
    # or banner after the last page still marks where the reader ends).
    for (n1, a), (_n2, b) in zip(pos, pos[1:]):
        if a[2] < 300 or a[3] < 300:
            continue
        gap = b[1] - (a[1] + a[3])
        if gap >= 1.5 * med:
            out.append({"after": n1, "pages": max(1, round(gap / med))})
    return out


def compatibility(s: dict[str, Any]) -> dict[str, Any] | None:
    """What this capture observed: website compatibility + chapter
    completeness, every problem with its reason and a next step. Not a
    security audit of the website."""
    rec = s.get("reconstruction") or {}
    c = rec.get("counts") or {}
    if not c or not c.get("images_detected") and not c.get("text_blocks"):
        return None
    by = {k: n for k, n in (c.get("images_missing_by_reason") or {}).items() if n}
    missing = sum(by.values())
    captured = c.get("images_as_data") or 0
    restricted = sum(n for k, n in by.items() if k in _RESTRICTED)
    interrupted = any(o.get("status") == "receiving" for o in s.get("ops") or [])
    site = ("compatible" if not restricted else "restricted" if captured == 0 else "partially_compatible")
    comp = (rec.get("completeness") or {}).get("status")
    chapter = ("incomplete" if missing or interrupted or comp == "incomplete" else
               "possibly_incomplete" if comp == "possibly_incomplete" else "complete")
    problems = []
    for k, n in sorted(by.items(), key=lambda kv: (kv[0] not in _RESTRICTED, -kv[1])):
        g = GUIDANCE.get(k, _UNKNOWN_GUIDE)
        problems.append({"code": k, "count": n, "group": g["group"], "title": g["title"], "why": g["why"],
                         "suggestion": g["do"]})
    # "Load more" seen at the end of the latest capture of a page: the chapter
    # may continue after a click the extension never makes for the user.
    caps = [o for o in s.get("ops") or [] if o.get("capture") is not None or o.get("load_more")]
    load_more = caps[-1].get("load_more") if caps else None
    if load_more:
        problems.append({"code": "load_more", "count": 0, "group": "loading",
                         "title": f"The website shows a “{load_more}” button",
                         "why": "The chapter may continue after you click it (MangaVerse never clicks the website's buttons for you).",
                         "suggestion": "Click it on the website, wait for the new pictures, then capture again with “Add to the "
                                       "chapter I captured last” ticked."})
        if chapter == "complete":
            chapter = "possibly_incomplete"
    # Evidence that pages may be missing even though nothing failed:
    flags = rec.get("flags") or []
    gaps = _page_gaps(s)
    numbering = next((f for f in flags if f.get("type") == "missing_numbers"), None)
    last_cap = next((o for o in reversed(s.get("ops") or []) if o.get("capture") is not None), None)
    if last_cap and (last_cap.get("capture") or {}).get("scroll_incomplete"):
        problems.append({"code": "scroll_incomplete", "count": 0, "group": "loading",
                         "title": "Scrolling stopped before the end of the page",
                         "why": "The capture ran out of time before it reached the bottom of the chapter, so pages further "
                                "down may not have been seen.",
                         "suggestion": "Scroll to where the capture stopped, then capture again with “Add to the chapter "
                                       "I captured last” ticked."})
    cap_stats = (last_cap or {}).get("capture") or {}
    unfilled = bool(cap_stats.get("unfilled")) and not cap_stats.get("scrolled")
    if unfilled:
        problems.append({"code": "unfilled", "count": 0, "group": "loading",
                         "title": "The reader had empty space where more pages may be",
                         "why": "Large parts of the reader were empty and the page was not scrolled, so pages there were "
                                "never shown to the capture.",
                         "suggestion": "Choose “Always scroll through the whole page first” (or “Automatic”) in the "
                                       "extension and capture again."})
    if numbering:
        problems.append({"code": "missing_numbers", "count": len(numbering.get("numbers") or []), "group": "loading",
                         "title": "Page numbers are missing from the sequence",
                         "why": f"The pictures' own numbering skips: {numbering['why']}. Those pages were never seen by "
                                "the capture.",
                         "suggestion": "Make sure “Always scroll through the whole page first” is chosen, keep the chapter "
                                       "tab in front until it finishes, then capture again. Pages the website never "
                                       "shows cannot be captured."})
    if gaps:
        problems.append({"code": "page_gaps", "count": len(gaps), "group": "loading",
                         "title": "Parts of the reader were empty when captured",
                         "why": "Between some captured pages, the reader had empty space as tall as "
                                + ", ".join(f"about {g['pages']} page(s) (after picture {g['after']})" for g in gaps[:4])
                                + ". Pages may have been missing there.",
                         "suggestion": "Capture again with “Always scroll through the whole page first”, keeping the chapter "
                                       "tab in front until it finishes."})
    if (gaps or numbering or unfilled or cap_stats.get("scroll_incomplete")) and chapter == "complete":
        chapter = "possibly_incomplete"
    blank = c.get("images_blank") or 0
    if blank:
        problems.append({"code": "blank", "count": blank, "group": "loading",
                         "title": "Some pictures were empty",
                         "why": "These pictures are (nearly) one flat colour: a blank area or a loading placeholder. "
                                "They are shown but not counted as captured pages.",
                         "suggestion": "If the website shows real pages there, scroll to them, wait until they appear, "
                                       "and capture again with “Add to the chapter I captured last” ticked."})
        if chapter == "complete":
            chapter = "possibly_incomplete"
    if interrupted:
        problems.append({"code": "interrupted", "count": 0, "group": "stopped", "title": "Capture interrupted",
                         "why": "Some parts of the capture never arrived.",
                         "suggestion": "Press “Resume” in the extension; what arrived is kept."})
    headline = None
    if problems and problems[0]["code"] == "load_more":
        headline = "The website may have more of this chapter behind a button."
    elif problems:
        headline = _HEADLINE.get(problems[0]["group"], _HEADLINE["unknown"]) if problems[0]["code"] != "interrupted" \
            else "The capture was interrupted before every part arrived."
    imgs = [b for b in s["blocks"] if b["kind"] == "image" and b.get("image") and not b.get("blank")]
    unique = len({b["image"]["sha"] for b in imgs})
    accidental = sum(int((o.get("capture") or {}).get("accidental_removed") or 0) for o in s.get("ops") or [])
    return {"site": site, "chapter": chapter, "headline": headline,
            "images_unique": unique, "repeats_kept": len(imgs) - unique, "accidental_removed": accidental,
            "needs_user_action": by.get("needs_interaction", 0) + (1 if load_more else 0),
            "images_detected": c.get("images_detected") or 0, "images_captured": captured,
            "images_screen": c.get("images_screen") or 0, "images_blank": blank, "images_reencoded": c.get("images_reencoded") or 0,
            "images_missing": missing, "images_restricted": restricted,
            "missing_positions": c.get("missing_positions") or [], "duplicates": c.get("duplicates") or 0,
            "text_blocks": c.get("text_blocks") or 0, "order_confidence": rec.get("order_confidence"),
            "problems": problems,
            "note": "These statuses describe what this capture observed. They are not a security audit of the website."}
_SOURCES = {"img", "picture", "css-background", "canvas", "frame"}
_METHODS = {"original", "page_copy", "screen", "converted"}
_BLOCK_ID = re.compile(r"^b\d{1,6}-\d{1,7}$")

_KNOWN_HINTS = {"dialogue", "thought", "sfx", "caption", "narration", "italic", "quoted_block"}


def _hints(v: Any) -> list[str]:
    """Structure hints from a capture: only known words are kept."""
    return sorted({h for h in v if isinstance(h, str) and h in _KNOWN_HINTS})[:6] if isinstance(v, list) else []


def _diag(d: Any) -> dict[str, Any] | None:
    """Per-picture capture diagnostics from the extension: numbers and flags
    only (element number, document box, layers merged, decoded size, screen
    copy geometry). Anything else is dropped."""
    if not isinstance(d, dict):
        return None
    num = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and -10**8 < v < 10**8 else None  # noqa: E731
    out: dict[str, Any] = {}
    for k in ("el", "layers", "w", "h"):
        if num(d.get(k)) is not None:
            out[k] = d[k]
    if isinstance(d.get("doc"), list) and len(d["doc"]) == 4 and all(num(v) is not None for v in d["doc"]):
        out["doc"] = d["doc"]
    if d.get("vanished") is True:
        out["vanished"] = True
    sh = d.get("shot")
    if isinstance(sh, dict):
        shot = {k: sh[k] for k in ("slices", "top") if num(sh.get(k)) is not None}
        if isinstance(sh.get("scale"), (int, float)) and not isinstance(sh.get("scale"), bool) and 0 < sh["scale"] < 10:
            shot["scale"] = round(float(sh["scale"]), 2)
        out["shot"] = shot
    return out or None


def _capture_stats(c: Any) -> dict[str, Any] | None:
    """What the extension reports about its own capture (numbers only)."""
    if not isinstance(c, dict):
        return None
    out: dict[str, Any] = {}
    for k in ("icons", "furniture", "link_thumbs", "reencoded", "images", "as_data", "accidental_removed", "screen",
              "layers_merged", "placeholders", "blank", "vanished", "site_extras"):
        if isinstance(c.get(k), int) and 0 <= c[k] < 10**6:
            out[k] = c[k]
    for k in ("scrolled", "scroll_incomplete", "unfilled"):
        if isinstance(c.get(k), bool):
            out[k] = c[k]
    if c.get("scroller") in ("window", "inner"):
        out["scroller"] = c["scroller"]
    return out


def _raw_blocks(manifest: dict[str, Any], n_files: int) -> tuple[list[dict[str, Any]], list[str]]:
    """What the capture says, in order. Image blocks point at a file index
    (``file``), embedded data (``data``) or only a link (``url``)."""
    notes: list[str] = []
    blocks = manifest.get("blocks")
    if isinstance(blocks, list) and blocks:
        out = []
        for b in blocks[:MAX_SESSION_BLOCKS]:
            if not isinstance(b, dict):
                continue
            k = b.get("kind")
            if k in ("text", "heading") and isinstance(b.get("text"), str) and b["text"].strip():
                hints = set(_hints(b.get("hints")))
                if isinstance(b.get("ctx"), str):  # extension: the line's own markup words
                    hints |= mr._hint_words({"class": b["ctx"][:300]})  # noqa: SLF001
                if b.get("italic") is True:
                    hints.add("italic")
                if b.get("caption") is True:
                    hints.add("caption")
                out.append({"kind": k, "text": b["text"][:20000], "level": b.get("level"), "hints": sorted(hints)})
            elif k == "image":
                out.append({"kind": "image", "file": b.get("file") if isinstance(b.get("file"), int) else None,
                            "src": str(b.get("url") or "")[:4000], "alt": str(b.get("alt") or "")[:300],
                            "name": str(b.get("name") or "")[:300] or None, "error": b.get("error"),
                            "error_code": b["error_code"] if b.get("error_code") in MISSING_REASONS else
                            ("other" if b.get("error") else None),
                            "source": b["source"] if b.get("source") in _SOURCES else None,
                            "reencoded": b.get("reencoded") is True,
                            "method": b["method"] if b.get("method") in _METHODS else None,
                            "fills": b["fills"] if isinstance(b.get("fills"), str) and _BLOCK_ID.match(b["fills"]) else
                            ("-" if b.get("fills") is not None else None),  # given but malformed: never a new record
                            "ordinal": b["ordinal"] if isinstance(b.get("ordinal"), int) and 0 <= b["ordinal"] < 10**6 else None,
                            "blank": b.get("blank") is True, "diag": _diag(b.get("diag")),
                            "seq": b["seq"] if isinstance(b.get("seq"), int) and 0 <= b["seq"] < 100000 else
                            mr.image_sequence({str(k)[:40]: str(v)[:80] for k, v in (b.get("attrs") or {}).items()})
                            if isinstance(b.get("attrs"), dict) else None})
        return out, notes
    html = manifest.get("html") or ""
    raw = mr.parse_html(html) if html else []
    if html and not any(b["kind"] in ("text", "heading") for b in raw) and (manifest.get("text") or "").strip():
        # HTML had only pictures: keep its image positions, add the plain text after
        raw += mr.parse_text(manifest["text"])
    if not raw and (manifest.get("text") or "").strip():
        raw = mr.parse_text(manifest["text"])
    # Clipboard files: matched to the copied <img> positions only when the
    # counts agree (the browser gives the files without positions).
    linked = [b for b in raw if b["kind"] == "image" and not str(b.get("src", "")).startswith("data:")]
    if n_files:
        if linked and len(linked) == n_files:
            for i, b in enumerate(linked):
                b["file"] = i
        elif not any(b["kind"] == "image" for b in raw):
            raw += [{"kind": "image", "file": i} for i in range(n_files)]
        else:
            raw += [{"kind": "image", "file": i, "position_unknown": True} for i in range(n_files)]
            notes.append(f"{n_files} pasted image file(s) could not be matched to positions in the copied page "
                         f"({len(linked)} image link(s) there); they were placed after the copied content.")
    return raw, notes


def ingest(sid: str, manifest: dict[str, Any], files: list[tuple[int, str, bytes]],
           via: str = "clipboard") -> dict[str, Any]:
    """Add one capture (or one part of it) to a session. ``files``: (global
    index, file name, bytes). Overlap with earlier pastes is not added twice."""
    with _lock(sid):
        s = load(sid)
        part = manifest.get("part") or {}
        op_id = part.get("op")
        op = next((o for o in s["ops"] if o["op"] == op_id), None) if op_id else None
        if op is None:
            op_id = len(s["ops"]) + 1
            raw, notes = _raw_blocks(manifest, int(manifest.get("file_count") or len(files)))
            base_url = str(manifest.get("source_url") or "")
            if re.match(r"^https?://", base_url, re.I):
                from urllib.parse import urljoin

                for r in raw:  # relative picture links (/img/p2.png) resolved against the chapter address
                    src = r.get("src")
                    if r["kind"] == "image" and src and not re.match(r"^(https?|data|blob|file):", src, re.I):
                        r["src"] = urljoin(base_url, src)[:4000]
            op = {"op": op_id, "via": via, "at": _now(), "title": str(manifest.get("title") or "")[:200],
                  "source_url": str(manifest.get("source_url") or "")[:2000] or None, "status": "receiving",
                  "expected_files": int(manifest.get("file_count") or len(files)), "received_files": 0, "parts": 0,
                  "counts": {"received": len(raw), "added": 0, "already_captured": 0, "links_filled": 0},
                  "notes": notes + [str(n)[:300] for n in (manifest.get("notes") or [])][:20],
                  "lazy_not_loaded": int(manifest.get("lazy_not_loaded") or 0),
                  "capture": _capture_stats(manifest.get("capture")),
                  "extension_version": v if isinstance(v := manifest.get("extension_version"), str)
                  and re.fullmatch(r"\d+(\.\d+){0,3}", v) else None,
                  "load_more": re.sub(r"\s+", " ", str(manifest.get("load_more") or ""))[:80] or None,
                  "failed_images": [{"url": str(f.get("url", ""))[:500], "reason": str(f.get("reason", ""))[:200]}
                                    for f in (manifest.get("failed_images") or [])[:200] if isinstance(f, dict)]}
            s["ops"].append(op)
            if not s.get("title"):
                s["title"] = op["title"]
            if op["source_url"] and not s.get("source_url"):
                s["source_url"] = op["source_url"]
            if manifest.get("language") and not s.get("language"):
                s["language"] = str(manifest["language"])[:20]
            # The page's declared <html lang> (extension 1.4.2+): evidence for
            # Simplified vs Traditional Chinese only. A site's interface
            # language says little about a comic's language, so it never
            # overrides the chapter's own text.
            pl = str(manifest.get("page_lang") or "")[:20]
            if re.match(r"^[a-z]{2,3}(?:[-_][A-Za-z0-9]{2,8}){0,2}$", pl, re.I):
                s["page_lang"] = pl
            _add_blocks(s, op, raw, sid)
        op["parts"] = int(op.get("parts") or 0) + 1
        # files for pending image positions (this or a later part)
        if sum(1 for b in s["blocks"] if b["kind"] == "image") + len(files) > MAX_SESSION_IMAGES:
            raise HTTPException(status_code=413, detail=f"A chapter session holds at most {MAX_SESSION_IMAGES} "
                                                        "images (MV_MAGIC_MAX_IMAGES).")
        for idx, name, data in files:
            op["received_files"] += 1
            pend = [b for b in s["blocks"] if b.get("op") == op["op"] and b.get("pending_file") == idx]
            if not pend:
                continue  # not announced in this capture: ignored (nothing stored)
            # One file can stand at several places (a page that shows the same
            # picture twice sends it once): every place gets it.
            info = _store_image(sid, data, name, None)
            for b in pend:
                b.pop("pending_file", None)
                if isinstance(info, str):
                    b.update(kind="image_ref", note=f"image could not be used: {info}")
                    continue
                tgt = next((x for x in s["blocks"] if b.get("fills") and x["id"] == b["fills"] and x["kind"] == "image_ref"), None)
                if tgt is not None:
                    # Retry: the missing picture takes its own place; nothing moves.
                    tgt.update(kind="image", image={**info, "url": tgt.get("url") or b.get("url")}, note=None,
                               filled_from_op=op["op"], recovered_from=tgt.pop("missing_reason", None) or "unavailable")
                    if b.get("capture_diag"):
                        tgt["capture_diag"] = b["capture_diag"]
                    for k in ("reencoded", "capture_method"):
                        if b.get(k):
                            tgt[k] = b[k]
                        else:
                            tgt.pop(k, None)
                    b["kind"] = "_drop"
                    op["counts"]["recovered"] = op["counts"].get("recovered", 0) + 1
                    continue
                if any(x.get("image", {}).get("sha") == info["sha"] and x["id"] != b["id"] and x.get("op") != op["op"]
                       for x in s["blocks"]):
                    b["kind"] = "_drop"  # already captured by an earlier paste
                    op["counts"]["already_captured"] += 1
                    continue
                b.update(kind="image", image={**info, "url": b.get("url")})
                _fill_links(s, b)
        s["blocks"] = [b for b in s["blocks"] if b["kind"] != "_drop"]
        final = part.get("final", True)
        if final:
            for b in s["blocks"]:
                if b.get("op") == op["op"] and "pending_file" in b:
                    b.pop("pending_file")
                    b.update(kind="image_ref", note="this image was announced but never arrived (the paste was "
                                                    "interrupted?) — paste again to add it")
            op["status"] = "done"
            rebuild(s)
        save(s)
        return {"session": summary(s, full=True), "op": op["op"], "final": bool(final)}


def _fill_links(s: dict[str, Any], img_block: dict[str, Any]) -> None:
    """A link-only placeholder from an earlier paste is filled in place when
    the real image arrives later (same URL)."""
    url = (img_block.get("image") or {}).get("url")
    if not url:
        return
    for b in s["blocks"]:
        if (b["kind"] == "image_ref" and b.get("url") == url and b["id"] != img_block["id"]
                and "pending_file" not in b and b.get("op") != img_block["op"]):
            b.update(kind="image", image=img_block["image"], note=None, filled_from_op=img_block["op"])
            img_block["kind"] = "_drop"
            for o in s["ops"]:
                if o["op"] == img_block["op"]:
                    o["counts"]["links_filled"] += 1
            return


def _add_blocks(s: dict[str, Any], op: dict[str, Any], raw: list[dict[str, Any]], sid: str) -> None:
    claimed: set[str] = set()
    existing = {mr.block_key(b) for b in s["blocks"]}
    # Pictures already captured, by their own address: the same page captured
    # again (a screen copy is never byte-identical twice) is not a new picture.
    captured_urls = {b["url"] for b in s["blocks"] if b["kind"] == "image" and b.get("image")
                     and re.match(r"^https?://", b.get("url") or "")}
    existing.discard(None)
    n = 0
    for r in raw:
        n += 1
        bid = f"b{op['op']}-{n}"
        base = {"id": bid, "op": op["op"], "pos": n}
        if r["kind"] in ("text", "heading"):
            b = {**base, "kind": r["kind"], "text": r["text"], "level": r.get("level")}
            if r.get("hints"):
                b["hints"] = r["hints"]
            if r["kind"] == "text":
                b.update(mr.classify_text(r["text"], r.get("hints")))
            k = mr.block_key(b)
            # Overlap with an earlier paste: long paragraphs and headings are
            # not added twice (short lines like "Ah!" may repeat legitimately).
            if k in existing and op["op"] > 1 and (r["kind"] == "heading" or len(r["text"]) >= 20):
                op["counts"]["already_captured"] += 1
                continue
            s["blocks"].append(b)
            op["counts"]["added"] += 1
            continue
        target = None
        if r.get("fills"):
            target = next((x for x in s["blocks"] if x["id"] == r["fills"] and x["kind"] == "image_ref"), None)
            # A retry result for a place that is already filled, or a second
            # result for the same place in one retry: ignored (never a second record).
            if target is None or r["fills"] in claimed:
                op["counts"]["already_captured"] += 1
                continue
            claimed.add(r["fills"])
            if target is not None and not isinstance(r.get("file"), int):
                # Retried and still not captured: the placeholder keeps its
                # place and gets the newest reason.
                if r.get("error_code"):
                    target["missing_reason"] = r["error_code"]
                    target["note"] = f"the page did not give this image: {str(r.get('error') or '')[:200]}"
                target["retried"] = int(target.get("retried") or 0) + 1
                op["counts"]["still_missing"] = op["counts"].get("still_missing", 0) + 1
                continue
        src = str(r.get("src") or "")
        b = {**base, "kind": "image_ref", "url": src if re.match(r"^https?://", src, re.I) else None,
             "alt": r.get("alt") or None}
        if r.get("seq") is not None:
            b["seq"] = r["seq"]
        if r.get("position_unknown"):
            b["position_unknown"] = True
        if r.get("error"):
            b["note"] = f"the page did not give this image: {str(r['error'])[:200]}"
        if r.get("error_code"):
            b["missing_reason"] = r["error_code"]
        if r.get("source"):
            b["source"] = r["source"]
        if r.get("reencoded"):
            b["reencoded"] = True
        if r.get("method"):
            b["capture_method"] = r["method"]
        if r.get("ordinal") is not None:
            b["ordinal"] = r["ordinal"]
        if r.get("blank"):
            b["blank"] = True  # nearly one flat colour: shown, never counted as a captured page
        if r.get("diag"):
            b["capture_diag"] = r["diag"]
        if target is not None:
            b["fills"] = target["id"]
        if src.startswith("data:"):
            data = mr.decode_data_uri(src)
            info = _store_image(sid, data, r.get("name"), None) if data else "embedded image data was unreadable"
            if isinstance(info, dict):
                if "i:" + info["sha"] in existing and op["op"] > 1:
                    op["counts"]["already_captured"] += 1
                    continue
                b.update(kind="image", image=info)
            else:
                b["note"] = f"embedded image could not be used: {info}"
        elif isinstance(r.get("file"), int):
            if op["op"] > 1 and target is None and b["url"] and b["url"] in captured_urls:
                op["counts"]["already_captured"] += 1
                continue
            b["pending_file"] = r["file"]
            if r.get("name"):
                b["name"] = r["name"]
        elif src.startswith("blob:") or src.startswith("file:"):
            b["note"] = ("the browser gave a page-internal link (blob:/file:) that only works inside that tab; "
                         "use the extension or copy the image itself")
        elif b["url"] and ("u:" + b["url"]) in existing and op["op"] > 1:
            op["counts"]["already_captured"] += 1
            continue
        s["blocks"].append(b)
        op["counts"]["added"] += 1
    if len(s["blocks"]) > MAX_SESSION_BLOCKS:
        raise HTTPException(status_code=413, detail=f"A chapter session holds at most {MAX_SESSION_BLOCKS} "
                                                    "blocks (MV_MAGIC_MAX_BLOCKS).")


def _classify_images(sid: str, images: list[dict[str, Any]], s: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """Content kind / direction / webtoon from the image sequence itself,
    with the Manga Reader's page-based direction evidence (22 Dec,
    reading_direction.classify_pages: the language of the lettering read
    inside the pictures, the shape of its words, the classifier's layout
    signals; language never decides alone). Saved in the session ``s`` per
    picture list, so corrections and reopening do not read the pictures again."""
    from . import reading_direction as rd

    shas = [(b.get("image") or {}).get("sha") for b in images]
    key = {"version": rd.DETECTION_VERSION, "images": shas}
    old = (s or {}).get("direction_detection")
    if isinstance(old, dict) and old.get("key") == key and isinstance(old.get("classification"), dict):
        return old["classification"]
    files = [f for f in (_dir(sid) / "images" / f"{b['image']['sha']}.{b['image']['ext']}" for b in images) if f.is_file()]
    if not files:
        return None
    cls, info = rd.classify_pages(files)
    if s is not None:
        s["direction_detection"] = {"key": key, "classification": cls, "info": info}
    return cls


def _edge(sid: str, im: dict[str, Any]) -> dict[str, Any] | None:
    """The first and last three pixel rows of one stored image (full row
    resolution; only the width is reduced), for strip continuity."""
    import numpy as np
    from PIL import Image

    try:
        with Image.open(_image_file(sid, im["sha"])) as pic:
            g = pic.convert("L")
            w = g.width
            g = g.resize((360, g.height), Image.BILINEAR)
            top = np.asarray(g.crop((0, 0, 360, min(3, g.height))), dtype=np.float32)
            bot = np.asarray(g.crop((0, max(0, g.height - 3), 360, g.height)), dtype=np.float32)
    except Exception:  # noqa: BLE001
        return None
    if top.shape[0] < 2 or bot.shape[0] < 2:
        return None
    return {"w": w, "top": top, "bot": bot}


def _joins(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """A strip cut through artwork: the step from a's last row to b's first
    row looks like an ordinary step between two neighbouring rows inside the
    pictures. Plain edges (margins, gutters) are never taken as evidence.
    Measured on rendered strips: real cuts pass; separate pages never join.
    Doubtful joins are harmless: reordering needs one complete, unique chain."""
    import numpy as np

    if a["w"] != b["w"]:
        return False
    last, first = a["bot"][-1], b["top"][0]
    if float(np.std(last)) < 12 or float(np.std(first)) < 12:
        return False
    inside = (float(np.mean(np.abs(a["bot"][-1] - a["bot"][-2]))) + float(np.mean(np.abs(b["top"][1] - b["top"][0])))) / 2
    return float(np.mean(np.abs(last - first))) <= 1.6 * inside + 3


_SAME_CACHE: dict[tuple[str, str], bool] = {}


def _same_picture(sid: str, a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Are two stored pictures the same picture saved differently? (compared
    on the images themselves; result cached by the pair of hashes)."""
    key = tuple(sorted((a["sha"], b["sha"])))
    if key not in _SAME_CACHE:
        try:
            _SAME_CACHE[key] = mr.same_picture(_image_file(sid, a["sha"]).read_bytes(), _image_file(sid, b["sha"]).read_bytes())
        except (OSError, HTTPException):
            return False
        if len(_SAME_CACHE) > 20000:
            _SAME_CACHE.clear()
    return _SAME_CACHE[key]


def strip_joins(sid: str, imgs: list[dict[str, Any]]) -> list[list[bool]] | None:
    if len(imgs) > 400:
        return None  # bounded work: very long runs keep their captured order
    edges = [_edge(sid, b["image"]) for b in imgs]
    if any(e is None for e in edges):
        return None
    return [[i != j and _joins(edges[i], edges[j]) for j in range(len(edges))] for i in range(len(edges))]


def _layout_index_path(sid: str, lang: str) -> Path:
    return _dir(sid) / "cache" / f"layout-index-{re.sub(r'[^a-z_+]', '', lang)}.json"


def picture_layouts(s: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """In-picture layouts already analysed (OCR language chosen on the page),
    by block id. Nothing is computed here."""
    lang = (s.get("analysis") or {}).get("ocr_lang")
    if not lang:
        return {}
    try:
        idx = safe_io.read_json(_layout_index_path(s["id"], lang), missing_ok=False)
    except (OSError, ValueError):
        return {}
    out = {}
    for b in s["blocks"]:
        key = idx.get((b.get("image") or {}).get("sha", ""))
        if not key:
            continue
        try:
            d = safe_io.read_json(_dir(s["id"]) / "cache" / f"ocr-{key}.json", missing_ok=False)
        except (OSError, ValueError):
            continue
        lay = d.get("layout") or {}
        if lay:
            out[b["id"]] = {**lay, "ai_order": d.get("ai_order")}
    return out


_PROBE_SCRIPTS = {"ko": re.compile(r"[\uac00-\ud7a3]"), "ja": re.compile(r"[\u3040-\u30ff]"),
                  "zh": re.compile(r"[\u4e00-\u9fff]"), "en": re.compile(r"[A-Za-z]")}
_PROBE_MODELS = {"ko": "kor", "ja": "jpn", "zh": "chi_sim", "en": "eng"}
PICTURE_LANGUAGE_VERSION = 2  # 25 Dec: kana with kanji = Japanese; Spanish told from English
SCRIPT_CHECK_S = 8.0  # at most this long, once per chapter whose script is not told otherwise
PROBE_WORKERS = max(1, min(3, (os.cpu_count() or 2) - 1))


def _picture_language(s: dict[str, Any], images: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Language of the text INSIDE the pictures of a pictures-only chapter
    (20 Dec: a Naver chapter translated by the browser declared "en" and its
    website text was English, while every picture is Korean; Korean pictures
    were then read with the English OCR model). Evidence only: up to 8
    pictures, spread over the chapter, read once with the Korean, Japanese,
    Chinese and English models together; confident characters are counted by
    script. A decision needs a clear margin, else None (nothing changes).
    Saved in the session, so it runs once."""
    from .ocr import available_languages, tesseract_call
    from .reading_direction import picture_script_vote, probe_picks, source_language

    shas = [b["image"]["sha"] for b in images if (b.get("image") or {}).get("sha")]
    old = s.get("picture_language")
    if isinstance(old, dict) and old.get("version") == PICTURE_LANGUAGE_VERSION and old.get("images") == len(shas):
        return old
    # The chapter's direction detection (reading_direction.classify_pages,
    # shared with the Manga Reader) has just read these same pictures with the
    # same models and the same counting (23 Dec: the chapter's pictures were
    # read twice when a capture was opened, 4.2 s of 11.6 s measured). Its
    # vote is reused when it covered exactly these pictures; otherwise the
    # pictures are read here as before.
    det = s.get("direction_detection") or {}
    info = det.get("info") or {}
    if (isinstance(info.get("votes"), dict) and info.get("sampled")
            and sorted((det.get("key") or {}).get("images") or []) == sorted(shas)):
        out = {"version": PICTURE_LANGUAGE_VERSION, "images": len(shas), "sampled": info["sampled"],
               "votes": info["votes"], "lang": info["source_language"] if "source_language" in info else source_language(info["votes"]),
               "mixed": None if info.get("source_language") else info.get("mixed_languages"), "from": "direction detection"}
        s["picture_language"] = out
        return out
    avail = set(available_languages() or ())
    models = [m for m in _PROBE_MODELS.values() if m in avail]
    if len(models) < 2 or not shas:
        return None
    import pytesseract

    from PIL import Image

    def read(sha: str) -> dict[str, Any] | None:
        try:
            f = _image_file(s["id"], sha)
            with Image.open(f) as im:
                rgb = im.convert("RGB")
            return tesseract_call(pytesseract.image_to_data, rgb, lang="+".join(models), config="--psm 6",
                                  kind="page", output_type=pytesseract.Output.DICT)
        except Exception:  # noqa: BLE001 - evidence only; a failed sample counts for nothing
            return None

    # The vote is shared with the Manga Reader's CBZ/ZIP import (22 Dec,
    # reading_direction.picture_script_vote): up to PROBE_WORKERS samples are
    # read at the same time, counted strictly in sample order with the same
    # stopping rule, so the votes are exactly those of a one-by-one check.
    votes, sampled, words = picture_script_vote(read, probe_picks(shas), PROBE_WORKERS, keep_words=True)
    lang = source_language(votes, " ".join(w for w, _, _ in words))
    out = {"version": PICTURE_LANGUAGE_VERSION, "images": len(shas), "sampled": sampled, "votes": votes, "lang": lang}
    s["picture_language"] = out
    return out


def rebuild(s: dict[str, Any]) -> None:
    from .content_classifier import is_spanish, script_language

    c = s.get("corrections") or {}
    txt = " ".join(b.get("text", "") for b in s["blocks"] if b["kind"] in ("text", "heading"))[:20000]
    text_lang = script_language(txt)
    if text_lang == "en" and is_spanish(txt):
        text_lang = "es"
    rec = mr.reconstruct(s["blocks"], classify_images=lambda imgs: _classify_images(s["id"], imgs, s),
                         skipped=set(c.get("skipped") or []), moves=c.get("moves") or [],
                         strip_joins=lambda imgs: strip_joins(s["id"], imgs), text_language=text_lang,
                         confirm_same=lambda a, b: _same_picture(s["id"], a, b),
                         source_url=s.get("source_url"), picture_layouts=picture_layouts(s),
                         page_title=s.get("title"), kept=set(c.get("kept") or []))
    if c.get("direction") in ("rtl", "ltr"):
        rec["layout"]["direction"] = c["direction"]
        rec["layout"]["direction_set_by_user"] = True
        rec["layout"]["direction_confidence"] = 1.0
        rec["flags"] = [f for f in rec["flags"] if f["type"] != "uncertain_direction"]
    if c.get("view") in ("strip", "pages", "flow"):
        rec["layout"]["view"] = c["view"]
    s["reconstruction"] = rec
    s["info"] = mr.chapter_info(s.get("title") or "", rec.get("first_heading"), s.get("source_url"))
    if not s.get("language"):
        s["language"] = text_lang or (rec["layout"].get("language") if rec else None)
    # A chapter whose story is only in its pictures: the website text and the
    # page's language tag describe the website (possibly machine-translated by
    # the browser), not the pictures - the pictures' own script decides.
    skipped_now = set(rec.get("skipped") or [])
    images = [b for b in s["blocks"] if b["kind"] == "image" and b["id"] not in skipped_now]
    story_text = [b for b in s["blocks"] if b["kind"] in ("text", "heading") and b["id"] not in skipped_now]
    s["mixed_languages"] = None
    if images and not story_text and (len(images) >= 3 or not s.get("language")):
        found = _picture_language(s, images)
        s["mixed_languages"] = (found or {}).get("mixed")
        if found and found.get("lang") and found["lang"] != (s.get("language") or "")[:2]:
            s["language"] = found["lang"]
            s["language_evidence"] = "pictures"
    pl = (s.get("page_lang") or "").lower()
    if not s.get("language") and pl[:2] in ("zh", "ja", "ko"):
        s["language"] = s["page_lang"]  # pictures only: the page's own tag is the best evidence there is
    # Simplified vs Traditional Chinese, from evidence only (the shapes drawn in
    # the pictures, the page's own language tag, or characters that exist in only
    # one script). None = not known: the pictures are read with both models.
    s["chinese_script"] = None
    if (s.get("language") or "").lower().startswith("zh"):
        from . import zh_variant

        tag = s.get("language") if zh_variant.from_tag(s.get("language")) else (s.get("page_lang") if pl.startswith("zh") else None)
        told = zh_variant.detect(tag=tag, text=txt)
        # A chapter of pictures: what they show comes before the website's tag.
        drawn = None if story_text and told else _drawn_script(s, images, look_closer=told is None or not story_text)
        s["chinese_script"] = drawn or told


def _drawn_script(s: dict[str, Any], images: list[dict[str, Any]], look_closer: bool) -> dict[str, Any] | None:
    """The script drawn in a pictures-only chapter (chinese_script): first from
    the reading the direction check already made, then (``look_closer``) from a
    few more pictures. Kept with the chapter, so it is found out once."""
    from . import chinese_script as cs

    shas = [b["image"]["sha"] for b in images if (b.get("image") or {}).get("sha")]
    old = s.get("chinese_script_check") or {}
    same = old.get("version") == cs.VERSION and set(shas) <= set(old.get("images") or [])  # leaving a picture out asks nothing new
    r = old.get("result") if same else ((s.get("direction_detection") or {}).get("info") or {}).get("chinese_script")
    if look_closer and shas and not (r or {}).get("variant") and not (same and old.get("closer")):
        files = [f for f in (_dir(s["id"]) / "images" / f"{b['image']['sha']}.{b['image']['ext']}" for b in images
                             if b.get("image")) if f.is_file()]
        r = cs.from_pictures(files, budget_s=SCRIPT_CHECK_S)
        s["chinese_script_check"] = {"version": cs.VERSION, "images": shas, "closer": True, "result": r}
    if not (r or {}).get("variant"):
        return None
    return {"variant": r["variant"], "source": "pictures", "detail": r["detail"]}


def _needs_script_check(s: dict[str, Any]) -> bool:
    """A Chinese chapter saved before the pictures' own script was looked at."""
    return (str(s.get("language") or "").lower().startswith("zh") and not s.get("chinese_script")
            and not s.get("chinese_script_check") and any(b.get("kind") == "image" for b in s.get("blocks") or []))


def session_source_language(s: dict[str, Any]) -> tuple[str | None, str]:
    """(canonical source_language, evidence wording) for a captured chapter,
    from what the session already recorded: its language (the chapter's own
    text, or the page's declared language tag for picture-only chapters) and,
    for Chinese, the Simplified / Traditional evidence. Chinese without script
    evidence -> None (unknown), never a guess."""
    from . import book_language

    lang = str(s.get("language") or "")
    cs = s.get("chinese_script") if isinstance(s.get("chinese_script"), dict) else {}
    code = book_language.canonical(lang, cs.get("variant"))
    if not code:
        return None, ""
    if code.startswith("zh") and cs.get("variant"):
        why = f"from the captured chapter ({cs.get('source') or 'evidence'})"
    elif lang and lang == s.get("page_lang"):
        why = "from the page's declared language"
    else:
        why = "from the captured chapter's own text"
    return code, why


# The "image text" language the reader chose (not the English default, which
# is used when nothing was chosen): Book Reader pages get their source language
# the same way, so both workflows send Gemini the same facts for one image.
_OCR_CHOICE = {"jpn": "ja", "jpn_vert": "ja", "kor": "ko", "kor_vert": "ko", "chi_sim": "zh-Hans",
               "chi_sim_vert": "zh-Hans", "chi_tra": "zh-Hant", "chi_tra_vert": "zh-Hant", "hin": "hi", "spa": "es"}


def ocr_choice_language(ocr_lang: str | None) -> tuple[str | None, str]:
    parts = re.split(r"[+,]", (ocr_lang or "").strip().lower())
    codes = {_OCR_CHOICE.get(p) for p in parts if p != "eng"}
    code = codes.pop() if len(codes) == 1 else None  # several (script not known, mixed pages): not one language
    return (code, "from the image-text language chosen for this chapter") if code else (None, "")


def _public_block(b: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in b.items() if k != "pending_file"}
    if out.get("image"):
        out["image"] = {k: v for k, v in out["image"].items() if k not in ("thumb", "dhash")}
    return out


def _grouping(s: dict[str, Any]) -> dict[str, Any] | None:
    from .magic_series import grouping_for

    try:
        return grouping_for(s)
    except Exception:  # noqa: BLE001 - grouping is a view; a session never fails to list because of it
        return None


def summary(s: dict[str, Any], full: bool = False) -> dict[str, Any]:
    rec = s.get("reconstruction") or {}
    out = {"id": s["id"], "title": s.get("title") or (s.get("info") or {}).get("title") or "Untitled chapter",
           "created_at": s["created_at"], "updated_at": s["updated_at"], "info": s.get("info") or {},
           "language": s.get("language"), "chinese_script": s.get("chinese_script"),
           "mixed_languages": s.get("mixed_languages"), "source_url": s.get("source_url"),
           "counts": rec.get("counts"), "layout": rec.get("layout"), "completeness": rec.get("completeness"),
           "progress": s.get("progress"), "ops": len(s.get("ops") or []),
           "receiving": any(o.get("status") == "receiving" for o in s.get("ops") or []),
           "compatibility": compatibility(s), "grouping": _grouping(s)}
    if full:
        out.update(blocks=[_public_block(b) for b in s["blocks"]],
                   reconstruction=rec, ops=s.get("ops"), corrections=s.get("corrections"),
                   analysis=s.get("analysis"))
    return out


# ------------------------------------------------------------------ routes
@router.get("/api/magic/sessions")
def list_sessions() -> dict[str, Any]:
    out = []
    if MAGIC_DIR.is_dir():
        for d in MAGIC_DIR.iterdir():
            if _ID.match(d.name) and ((d / "session.json").is_file() or (d / "session.prev.json").is_file()):
                try:
                    out.append(summary(load(d.name)))  # serialised read; recovers a damaged file
                except (HTTPException, OSError, ValueError, KeyError):
                    continue
    out.sort(key=lambda x: x["updated_at"], reverse=True)
    from .magic_series import group_sessions

    # Series -> chapters, computed for the view only (no session is rewritten).
    return {"sessions": out, "series": group_sessions(out)}


@router.put("/api/magic/sessions/{sid}/grouping")
def put_grouping(sid: str, request: Request, series: str | None = Body(None, embed=True),
                 chapter_number: str | None = Body(None, embed=True)) -> dict[str, Any]:
    """The owner's own series name / chapter number for a chapter (wins over
    what the title says). Empty values clear it. Nothing else is changed."""
    _app_origin(request)
    name = re.sub(r"\s+", " ", (series or "")).strip()[:200] or None
    num = (chapter_number or "").strip()[:20] or None
    if num is not None and not re.fullmatch(r"\d+(?:\.\d+)?", num):
        raise HTTPException(status_code=422, detail="The chapter number must be a number such as 12 or 12.5.")
    with _lock(sid):
        s = load(sid)
        if name or num:
            s["grouping"] = {"series": name, "chapter_number": num, "at": _now()}
        else:
            s.pop("grouping", None)
        save(s)
        return {"grouping": _grouping(s)}


@router.post("/api/magic/sessions", status_code=201)
def create_session(request: Request, title: str = Body("", embed=True)) -> dict[str, Any]:
    _app_origin(request)
    return summary(new_session(title), full=True)


@router.get("/api/magic/sessions/{sid}")
def get_session(sid: str) -> dict[str, Any]:
    s = load(sid)
    if _needs_script_check(s):
        with _lock(sid):
            s = load(sid)
            if _needs_script_check(s):
                rebuild(s)
                save(s)
    if (s.get("reconstruction") or {}).get("version", 0) < mr.RECONSTRUCT_VERSION and s.get("blocks"):
        # Built by older rules (20 Dec: website text in other languages was
        # read as story): checked again once. The owner's moves, skips and
        # restores are kept; nothing is deleted - left-out text can be
        # restored with Unskip.
        with _lock(sid):
            s = load(sid)
            if (s.get("reconstruction") or {}).get("version", 0) < mr.RECONSTRUCT_VERSION:
                rebuild(s)
                save(s)
    return summary(s, full=True)


def _check_size(request: Request) -> None:
    try:
        n = int(request.headers.get("content-length") or 0)
    except ValueError:
        n = 0
    if n > MAX_REQUEST_BYTES:
        raise HTTPException(status_code=413, detail=f"This part is larger than {MAX_REQUEST_BYTES // (1024 * 1024)} "
                                                    "MB. Paste fewer images at a time (the rest can be added to "
                                                    "the same chapter).")


def _html_too_large() -> HTTPException:
    return HTTPException(status_code=413, detail=f"The copied page is larger than {MAX_HTML_BYTES // (1024 * 1024)} "
                                                 "MB of HTML.")


async def _read_capture(manifest: str, files: list[UploadFile], file_index: str) -> tuple[dict[str, Any], list]:
    if len(manifest.encode("utf-8")) > MAX_HTML_BYTES:
        raise _html_too_large()
    try:
        m = json.loads(manifest)
        assert isinstance(m, dict)
    except (ValueError, AssertionError) as e:
        raise HTTPException(status_code=422, detail="The capture description is not valid JSON.") from e
    try:
        idx = json.loads(file_index) if file_index else list(range(len(files)))
        assert isinstance(idx, list) and len(idx) == len(files) and all(isinstance(i, int) for i in idx)
    except (ValueError, AssertionError) as e:
        raise HTTPException(status_code=422, detail="file_index must list one number per file.") from e
    out = []
    for i, f in zip(idx, files):
        data = await f.read(MAX_IMAGE_BYTES + 1)
        await f.close()
        out.append((i, f.filename or "", data))
    return m, out


async def _read_away(request: Request) -> None:
    """The rest of a refused upload is read and thrown away: an answer sent while
    the browser is still sending is lost ("Failed to fetch" instead of the reason)."""
    n = 0
    try:
        async for chunk in request.stream():
            n += len(chunk)
            if n > MAX_REQUEST_BYTES:
                return
    except Exception:  # noqa: BLE001 - the sender has gone: nobody waits for the reason
        return


async def _form(request: Request, pasted: bool = False) -> tuple[str, list[UploadFile], str]:
    """Size is checked BEFORE the body is read; then the multipart form.

    pasted: the copied page's HTML can hold the pictures themselves, so its
    description may be as large as MAX_HTML_BYTES (the form reader alone stops
    at 1 MB). Then only a few fields are read, so that they stay bounded."""
    _check_size(request)
    limits = {"max_fields": 4, "max_part_size": MAX_HTML_BYTES} if pasted else {"max_fields": 50}
    try:
        form = await request.form(max_files=MAX_SESSION_IMAGES, **limits)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        if pasted and "exceeded maximum size" in str(getattr(e, "detail", e)):
            await _read_away(request)
            raise _html_too_large() from e
        raise HTTPException(status_code=422, detail="The capture could not be read (malformed upload).") from e
    manifest = form.get("manifest")
    if not isinstance(manifest, str):
        raise HTTPException(status_code=422, detail="The capture description (manifest) is missing.")
    files = [f for f in form.getlist("files") if not isinstance(f, str)]
    fi = form.get("file_index")
    return manifest, files, fi if isinstance(fi, str) else ""


@router.post("/api/magic/sessions/{sid}/capture")
async def capture(sid: str, request: Request) -> dict[str, Any]:
    """A paste (or one part of a large paste) from the app's own page."""
    _app_origin(request)
    load(sid)
    manifest, files, file_index = await _form(request, pasted=True)
    m, fl = await _read_capture(manifest, files, file_index)
    if not (m.get("blocks") or m.get("html") or (m.get("text") or "").strip() or fl or (m.get("part") or {}).get("op")):
        raise HTTPException(status_code=422, detail="Nothing usable was pasted (no text, no images).")
    return await asyncio.to_thread(ingest, sid, m, fl, "clipboard")


@router.post("/api/capture/chapter", status_code=201)
async def capture_from_extension(request: Request) -> dict[str, Any]:
    """Structured chapter from the MangaVerse extension (paired, user-initiated)."""
    from . import capture as cap

    cap.authorize(request)
    manifest, files, file_index = await _form(request)
    m, fl = await _read_capture(manifest, files, file_index)
    part = m.get("part") if isinstance(m.get("part"), dict) else {}
    if not (part.get("op") and part.get("session")):
        # New captures are rate-limited; the later parts of one capture are not
        # (a long chapter arrives in many parts).
        cap._rate_limit()  # noqa: SLF001
    if not m.get("blocks") and not (part.get("op") and part.get("session")):
        raise HTTPException(status_code=422, detail="The capture has no chapter content.")
    sid = part.get("session")
    if sid:
        load(sid)
    elif m.get("continue_session"):
        # The user chose to add this page to an earlier capture (multi-page
        # chapter, Resume, or pictures allowed later).
        sid = str(m["continue_session"])
        load(sid)  # 404 if unknown, 422 if malformed
    else:
        # The same chapter page captured again recently: added to that session
        # (overlap is detected), otherwise a new session.
        url = str(m.get("source_url") or "")
        sid = None
        if url:
            import calendar

            for x in list_sessions()["sessions"]:
                at = calendar.timegm(time.strptime(x["updated_at"], "%Y-%m-%dT%H:%M:%SZ"))
                if x.get("source_url") == url and time.time() - at < 6 * 3600:
                    sid = x["id"]
                    break
        if not sid:
            sid = new_session(str(m.get("title") or ""))["id"]
    res = await asyncio.to_thread(ingest, sid, m, fl, "extension")
    if res["final"]:
        ses = res["session"]
        cap._note_event("magic", sid, ses["title"], (ses.get("counts") or {}).get("images", 0), True,  # noqa: SLF001
                        text_blocks=(ses.get("counts") or {}).get("text_blocks", 0))
    return {"session_id": sid, "op": res["op"], "final": res["final"],
            "counts": res["session"].get("counts"), "completeness": res["session"].get("completeness"),
            "report": res["session"].get("compatibility")}


@router.post("/api/capture/chapter/{sid}/missing")
def capture_missing(sid: str, request: Request) -> dict[str, Any]:
    """For "Retry missing images" in the extension: the placeholders of one
    captured chapter (only position data and the image's own address)."""
    from . import capture as cap

    cap.authorize(request)
    s = load(sid)
    rec = s.get("reconstruction") or {}
    order = rec.get("order") or [b["id"] for b in s["blocks"]]
    by = {b["id"]: b for b in s["blocks"]}
    src = {o["op"]: o.get("source_url") for o in s.get("ops") or []}
    items, pos = [], 0
    for i in order:
        b = by.get(i)
        if not b or b["kind"] not in ("image", "image_ref"):
            continue
        pos += 1
        if b["kind"] == "image_ref":
            items.append({"id": b["id"], "position": pos, "url": b.get("url") or "", "source": b.get("source"),
                          "ordinal": b.get("ordinal"), "reason": b.get("missing_reason") or
                          ("reference_only" if b.get("url") else "unknown"), "source_url": src.get(b.get("op")) or ""})
    return {"session_id": s["id"], "title": s.get("title"), "source_url": s.get("source_url"),
            "source_urls": sorted({u for u in src.values() if u}), "items": items[:5000]}


@router.post("/api/magic/sessions/{sid}/corrections")
def corrections(sid: str, request: Request, action: str = Body(..., embed=True), id: str = Body("", embed=True),
                before: str | None = Body(None, embed=True), value: str | None = Body(None, embed=True)) -> dict[str, Any]:
    """Small fixes only: skip / unskip a block, move one, set direction or view."""
    _app_origin(request)
    with _lock(sid):
        s = load(sid)
        c = s.setdefault("corrections", {"moves": [], "skipped": []})
        ids = {b["id"] for b in s["blocks"]}
        if action in ("skip", "unskip", "move") and id not in ids:
            raise HTTPException(status_code=404, detail="Block not found.")
        if action == "skip":
            c["skipped"] = sorted(set(c.get("skipped") or []) | {id})
            c["kept"] = [x for x in c.get("kept") or [] if x != id]
        elif action == "unskip":
            c["skipped"] = [x for x in c.get("skipped") or [] if x != id]
            # also keeps a block that was left out automatically as website text
            c["kept"] = sorted(set(c.get("kept") or []) | {id})
        elif action == "move":
            if before is not None and before not in ids:
                raise HTTPException(status_code=404, detail="Target block not found.")
            c["moves"] = [m for m in c.get("moves") or [] if m.get("id") != id] + [{"id": id, "before": before}]
        elif action == "direction" and value in ("rtl", "ltr"):
            c["direction"] = value
        elif action == "view" and value in ("strip", "pages", "flow"):
            c["view"] = value
        elif action == "reset":
            s["corrections"] = {"moves": [], "skipped": []}
        else:
            raise HTTPException(status_code=422, detail="Unknown correction.")
        rebuild(s)
        save(s)
        return summary(s, full=True)


@router.put("/api/magic/sessions/{sid}/progress")
def put_progress(sid: str, request: Request, block: str | None = Body(None, embed=True),
                 lang: str = Body("en", embed=True), ai: bool = Body(False, embed=True),
                 mode: str = Body("auto", embed=True), ai_chosen: bool = Body(True, embed=True),
                 offset: int | None = Body(None, embed=True, ge=0, le=10_000_000),
                 check: str | None = Body(None, embed=True, max_length=40),
                 client_ts: float | None = Body(None, embed=True, allow_inf_nan=False)) -> dict[str, Any]:
    _app_origin(request)
    now = time.time() * 1000
    ts = min(client_ts, now) if client_ts is not None else now
    with _lock(sid):
        s = load(sid)
        have = s.get("progress") or {}
        if ts < (have.get("client_ts") or 0) <= now:
            return have  # a slow request that arrives after a newer one
        s["progress"] = {"block": block, "lang": lang if lang in _narration_languages() else "en", "ai": bool(ai),
                         "ai_chosen": bool(ai_chosen),  # False: the app's own default, not the listener's choice
                         "mode": mode if mode in ("auto", "manual") else "auto", "at": _now(), "client_ts": ts}
        if block and offset and check:  # how far this part was heard, in the text ``check`` stands for
            s["progress"].update(offset=offset, check=check)
        save(s)
        return s["progress"]


@router.delete("/api/magic/sessions/{sid}")
def remove_session(sid: str, request: Request) -> dict[str, Any]:
    """Moved to data/magic_paste/_removed/ (recoverable), never erased."""
    _app_origin(request)
    with _lock(sid):
        d = _dir(sid)
        if not d.is_dir():
            raise HTTPException(status_code=404, detail="Chapter session not found.")
        dest = MAGIC_DIR / "_removed"
        dest.mkdir(parents=True, exist_ok=True)
        shutil.move(str(d), str(dest / f"{sid}-{int(time.time())}"))
    return {"removed": sid}


def _image_file(sid: str, sha: str) -> Path:
    if not _SHA.match(sha or ""):
        raise HTTPException(status_code=422, detail="Invalid image id.")
    for f in (_dir(sid) / "images").glob(f"{sha}.*"):
        if f.suffix.lstrip(".") in _MIME:
            return f
    raise HTTPException(status_code=404, detail="Image not found.")


@router.get("/api/magic/sessions/{sid}/images/{sha}")
def get_image(sid: str, sha: str) -> FileResponse:
    f = _image_file(sid, sha)
    return FileResponse(f, media_type=_MIME[f.suffix.lstrip(".")],
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400"})


# ---------------------------------------------------------- OCR / narration
def _block(s: dict[str, Any], bid: str) -> dict[str, Any]:
    b = next((x for x in s["blocks"] if x["id"] == bid), None)
    if b is None:
        raise HTTPException(status_code=404, detail="Block not found.")
    return b


AI_ORDER_VERSION = 1
AI_ORDER_MIN_CONFIDENCE = 0.6   # an AI order is used only at or above this
UNCERTAIN_BELOW = 0.6           # pictures below this local order confidence may be checked by AI


def _ordered_text(d: dict[str, Any]) -> tuple[str, str]:
    """The picture's text in reading order: the AI-checked order when one was
    accepted (same OCR blocks, never new text), else the local layout order."""
    lay = d.get("layout") or {}
    blocks = lay.get("blocks") or []
    ai = d.get("ai_order")
    if blocks and ai and ai.get("accepted"):
        by = {x["order"]: x for x in blocks}
        return lay.get("joiner", "\n\n").join(by[n]["text"] for n in ai["order"] if n in by), "ai"
    return d.get("text", ""), "local"


# Before 2026-12-14 an OCR run that FAILED (Tesseract missing, crashed or not
# startable) was saved here as an empty reading whose only note was the error.
# Such an entry is not "a picture without text": it is read again. A picture
# Tesseract read and found no text in has no such note and stays as it is.
_FAILED_READING_NOTES = ("Tesseract failed:", "Tesseract invocation failed:", "Tesseract is not available",
                         "Tesseract executable not found")


# Version of the rules that decide a picture has NO text. 2 (20 Dec): a
# picture with a single speech bubble is read bubble by bubble when the page
# pass found nothing (real Korean webtoon: a line of dialogue and
# "존경합니다!" were saved as "no text"). An empty reading saved under older
# rules is read again once; a reading WITH text is never re-read, so its
# narration cache stays valid.
EMPTY_READING_RULES = 2


def _failed_reading(d: dict[str, Any]) -> bool:
    if (d.get("text") or "").strip():
        return False
    try:
        rules = int(d.get("rules") or 1)
    except (TypeError, ValueError):
        rules = 1
    if rules < EMPTY_READING_RULES:
        return True
    return any(isinstance(n, str) and n.startswith(_FAILED_READING_NOTES) for n in (d.get("notes") or []))


def _ocr_cache_usable(cache: Path) -> bool:
    """A saved reading that can be used as it is (not a saved failure)."""
    if not cache.is_file():
        return False
    try:
        return not _failed_reading(safe_io.read_json(cache, missing_ok=False))
    except Exception:  # noqa: BLE001 - unreadable here: left to image_ocr, as before
        return True


# --- each picture in its own language (27 Dec 2026, page_language) ----------
# "auto" is what the reader's page sends unless a language was chosen by hand.
# A chapter can change its language half way; every picture is then read with
# its own models. The decision is kept per picture (by the image's hash).
AUTO = "auto"
_language_checks = ThreadPoolExecutor(max_workers=3, thread_name_prefix="magic-language")


def _norm_lang(lang: str | None) -> str:
    return re.sub(r"[^a-z_+]", "", (lang or "eng").lower())[:60] or "eng"


def chapter_ocr_lang(s: dict[str, Any]) -> str:
    """The OCR language(s) for what is known about the whole chapter (the same
    rule as frontend lib/magicOcrLang.ts ``ocrLangFor``). For a picture it is
    only the first guess, and the answer where a picture shows nothing."""
    variant = (s.get("chinese_script") or {}).get("variant")

    def one(lang: str | None) -> str:
        low = (lang or "").lower()
        if low.startswith("zh"):
            from . import zh_variant

            v = variant or zh_variant.from_tag(low)
            return zh_variant.OCR_LANG[v] if v in zh_variant.OCR_LANG else "chi_sim+chi_tra"
        return {"ja": "jpn", "ko": "kor", "hi": "hin", "en": "eng", "es": "spa"}.get(low[:2], "eng")

    mixed = s.get("mixed_languages") or []
    if len(mixed) > 1:
        return "+".join(dict.fromkeys(one(m) for m in mixed))
    return one(s.get("language"))


def _language_file(sid: str, sha: str) -> Path:
    return _dir(sid) / "cache" / f"lang-{sha[:40]}.json"


def picture_language(sid: str, b: dict[str, Any]) -> dict[str, Any] | None:
    """The saved decision for one picture (None: not looked at yet)."""
    from . import page_language

    try:
        d = safe_io.read_json(_language_file(sid, b["image"]["sha"]), missing_ok=False)
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict) or d.get("version") != page_language.VERSION or not d.get("ocr_lang"):
        return None
    if d.get("unsure") and d.get("missing_models"):
        from .ocr import available_languages

        if set(d["missing_models"]) & set(available_languages() or ()):
            return None  # more languages can be read now: looked at again
    return d


def _find_picture_language(sid: str, b: dict[str, Any], s: dict[str, Any]) -> dict[str, Any]:
    """Decide (once) with which models one picture is read. The chapter's own
    language is tried first: a reading that is sure of nearly everything in that
    writing system needs no second look, so ordinary chapters cost no more."""
    from . import page_language
    from .content_classifier import is_spanish
    from .ocr import OcrError
    from .ocr_service import ocr_service

    chapter = chapter_ocr_lang(s)
    known = page_language.languages_of(chapter)
    out: dict[str, Any] | None = None
    r: Any = None
    saved = _ocr_cache(sid, b, s, chapter)[0]
    if saved.is_file() and _read_well_before(saved, known):
        # Read before 27 Dec in the right language: kept as it is.
        out = {"languages": known, "ocr_lang": chapter, "confidence": "high", "note": "kept from an earlier reading"}
    check, runs = None, {}
    if out is None and len(known) == 1 and page_language.family(known[0]) in ("ja", "zh"):
        # (Measured 28 Dec: no Japanese or Chinese page was ever read so surely
        # that the check could be left out; so it runs beside the reading.)
        check = _language_checks.submit(ocr_service.page_language, _image_file(sid, b["image"]["sha"]), known[0], runs)
        if _check_reads(_image_file(sid, b["image"]["sha"]), chapter):
            check.result()  # ... or is the reading itself
    if out is None and len(known) == 1 and chapter not in runs:
        r = _read_picture(sid, b, s, chapter)
        if r is not None and page_language.reads_well(r.words, chapter) and not (
                known[0] == "en" and is_spanish(" ".join(w.text for w in r.words))) and not (
                known[0] in ("ko", "hi") and _english_beside(_image_file(sid, b["image"]["sha"]))):
            out = {"languages": known, "ocr_lang": chapter, "confidence": "high", "note": "the reading itself confirms it"}
    if out is None:
        d = check.result() if check else ocr_service.page_language(
            _image_file(sid, b["image"]["sha"]), known[0] if len(known) == 1 else None, runs)
        if d is None:
            raise OcrError("The picture's language could not be checked.")
        out = {k: d.get(k) for k in ("languages", "ocr_lang", "confidence", "note", "scores", "missing_models")}
        if not d["languages"]:
            out["ocr_lang"] = chapter  # nothing readable: as the chapter
            # Nobody knows the chapter's language either, and the reading is not sure of
            # anything: wrong letters, not text (the Manga Reader's rule, main._page_ocr_language).
            # A short word whose letters are sure ("NO!") is text.
            if r is not None and (r.text or "").strip() and page_language.quality(r.words or [], chapter) < page_language.STRONG \
                    and page_language._share([(w.text, w.confidence) for w in r.words or []], known[0])[1] < 0.5:  # noqa: SLF001
                out["unsure"] = True
        if out["ocr_lang"] in runs:
            _read_picture(sid, b, s, out["ocr_lang"], runs[out["ocr_lang"]])
        if d.get("incomplete"):
            return out  # one check was stopped: good for now, looked at again next time
    out["version"] = page_language.VERSION
    f = _language_file(sid, b["image"]["sha"])
    _keep(sid, f, out)
    return out


def _check_reads(file: Path, lang: str) -> bool:
    from PIL import Image

    from . import page_language

    with Image.open(file) as im:
        return page_language.check_reads(im.size, lang)


def _english_beside(file: Path) -> bool:
    from PIL import Image

    from . import page_language

    with Image.open(file) as im:
        return page_language.english_beside(im)


def _read_well_before(cache: Path, languages: list[str]) -> bool:
    """A saved reading (no word boxes) whose text is clearly in these languages."""
    from . import page_language as pl

    try:
        d = safe_io.read_json(cache, missing_ok=False)
    except (OSError, ValueError):
        return False
    text = str(d.get("text") or "")
    letters = [ch for ch in text if ch.isalpha()]
    if len(languages) != 1 or len(letters) < pl.CLEAN_CHARS or float(d.get("confidence") or 0) < pl.SURE:
        return False
    fam = pl.family(languages[0]) or ""
    if fam not in pl.FAMILIES:
        return False
    own = len(pl.SCRIPTS[pl.FAMILIES[fam][0]].findall(text)) + (len(pl.SCRIPTS["han"].findall(text)) if fam == "ja" else 0)
    return own >= pl.CLEAN_SHARE * len(letters)


def _ocr_lang_of_picture(sid: str, b: dict[str, Any], s: dict[str, Any], lang: str | None) -> str | None:
    """The models one picture is read with; None = automatic, not decided yet."""
    norm = _norm_lang(lang)
    if norm != AUTO:
        return norm
    d = picture_language(sid, b)
    return _norm_lang(d["ocr_lang"]) if d else None


def _ocr_cache(sid: str, b: dict[str, Any], s: dict[str, Any], lang: str) -> tuple[Path, str]:
    lang = _ocr_lang_of_picture(sid, b, s, lang) or AUTO  # (no reading is ever saved under "auto")
    lay = (s.get("reconstruction") or {}).get("layout") or {}
    key = hashlib.sha256(f"{b['image']['sha']}|{lang}|{lay.get('direction')}|{lay.get('view')}|v3".encode()).hexdigest()[:32]
    return _dir(sid) / "cache" / f"ocr-{key}.json", key


def _note_layout(sid: str, lang: str, sha: str, key: str) -> None:
    with _lock(sid + ":layout"):
        p = _layout_index_path(sid, lang)
        try:
            idx = safe_io.read_json(p, {})
        except safe_io.FileCorrupt:
            safe_io.set_aside(p)  # rebuilt from here; the old file is kept
            idx = {}
        except OSError:
            return  # busy: never overwrite the index with a near-empty one (it is noted next time)
        idx[sha] = key
        _keep(sid, p, idx)


def image_ocr(sid: str, bid: str, lang: str, force: bool = False) -> dict[str, Any]:
    """One picture's OCR + layout, at most once at a time per picture: the
    background preparation and narration asking for the same picture together
    run Tesseract ONCE; the second waits and reads the saved result."""
    s = load(sid)
    b = _block(s, bid)
    if b["kind"] != "image":
        raise HTTPException(status_code=422, detail="Not a captured image.")
    if _norm_lang(lang) == AUTO:
        with _lock(f"{sid}:lang:{b['image']['sha']}"):
            found = picture_language(sid, b) or _find_picture_language(sid, b, s)
        got = image_ocr(sid, bid, found["ocr_lang"], force)
        _note_layout(sid, AUTO, b["image"]["sha"], _ocr_cache(sid, b, s, found["ocr_lang"])[1])
        if found.get("unsure") and not s.get("language") and not s.get("mixed_languages"):
            got = {**got, "text": "", "layout": None, "unsure": _unsure_note(found)}
            got["notes"] = [*(got.get("notes") or []), got["unsure"]]
        return {**got, "language": found, "read_as": _norm_lang(found["ocr_lang"])}
    _cache, key = _ocr_cache(sid, b, s, _norm_lang(lang))
    with _lock(f"{sid}:ocr:{key}"):
        return _image_ocr_now(sid, bid, lang, force)


def _unsure_note(found: dict[str, Any]) -> str:
    from . import page_language

    names = {m: page_language.LABELS[f] for f, (_s, m) in page_language.FAMILIES.items()}
    missing = [names[m] for m in found.get("missing_models") or [] if m in names]
    return ("no text could be recognised with certainty in this picture, so nothing is read out rather than wrong letters"
            + (f". The text recognition data for {', '.join(missing)} is not installed: a picture in "
               f"{'one of these languages' if len(missing) > 1 else 'that language'} cannot be read without it (Settings, \"OCR Configuration\")"
               if missing else ""))


def _read_picture(sid: str, b: dict[str, Any], s: dict[str, Any], lang: str, ready: dict[str, Any] | None = None) -> Any:
    """Read one picture in ``lang`` and save the reading as image_ocr does;
    returns the word boxes too (None: a usable reading was already saved)."""
    kept: list[Any] = []
    with _lock(f"{sid}:ocr:{_ocr_cache(sid, b, s, lang)[1]}"):
        _image_ocr_now(sid, b["id"], lang, seen=kept, ready=ready)
    return kept[0] if kept else None


def _image_ocr_now(sid: str, bid: str, lang: str, force: bool = False, seen: list[Any] | None = None,
                   ready: dict[str, Any] | None = None) -> dict[str, Any]:
    """Local OCR + in-picture reading order (panels, bubbles, kinds) for one
    captured image, cached by the image's own hash. The direction comes from
    the chapter's combined evidence; the OCR language alone never makes a
    picture right-to-left here (vertical lettering still does)."""
    from .ocr_service import ocr_service, page_layout

    s = load(sid)
    b = _block(s, bid)
    if b["kind"] != "image":
        raise HTTPException(status_code=422, detail="Not a captured image.")
    lay = (s.get("reconstruction") or {}).get("layout") or {}
    lang = _norm_lang(lang)
    cache, key = _ocr_cache(sid, b, s, lang)
    if cache.is_file() and not force:
        d = safe_io.read_json(cache, missing_ok=False)
        if not _failed_reading(d):
            text, src = _ordered_text(d)
            _note_layout(sid, lang, b["image"]["sha"], key)
            return {**d, "text": text, "order_source": src, "cached": True}
        # A saved failure (see _FAILED_READING_NOTES): read the picture again.
    from .ocr import LanguageDataMissing, OcrError

    f = _image_file(sid, b["image"]["sha"])
    try:
        # strict: a FAILED run raises (nothing is saved below, the per-picture
        # lock is released by the caller's ``with``); a run that worked and
        # found no text is still saved as an empty reading.
        r = ocr_service.ocr_image_file(f, lang=lang, strict=True, **({"ready": ready} if ready else {}))
        if seen is not None:
            seen.append(r)
    except LanguageDataMissing as e:
        # Not saved: read once the data is there. Gemini can still narrate the picture.
        return {"text": "", "lang": "", "confidence": None, "notes": [str(e)], "rules": EMPTY_READING_RULES, "layout": None,
                "order_source": "local", "cached": False, "model_missing": lang.split("+")[0]}
    except OcrError as e:
        _log.warning("Magic picture OCR failed, nothing saved (Retry reads it again): sid=%s block=%s lang=%s %s: %s",
                     sid, bid, lang, type(e).__name__, str(e)[:160])
        raise
    except Exception as e:  # noqa: BLE001 - any other failure is a failed run too, never "no text"
        _log.warning("Magic picture OCR failed, nothing saved (Retry reads it again): sid=%s block=%s lang=%s %s",
                     sid, bid, lang, type(e).__name__)
        raise OcrError(f"Text recognition (OCR) failed ({type(e).__name__}).") from e
    # The same rule as the Manga Reader (Japanese reads right to left) unless
    # the chapter's own evidence decided the direction (confidence >= 0.6, the
    # threshold of its "uncertain direction" flag) or it is a vertical strip:
    # both readers then order the same Japanese page the same way (audit R4).
    strip = lay.get("view") == "strip"
    weak = float(lay.get("direction_confidence") or 0.0) < 0.6
    layout = page_layout(f, r.words, r.lang, lay.get("direction") or "ltr", webtoon=strip,
                         lang_implies_rtl=weak and not strip, line_boxes=r.engine == "ppocr")
    # The Manga Reader's own reading-order rules (ocr_service.reader_text_order,
    # 21 Dec): panels; else Japanese order; else right to left; else the
    # left-to-right comic order. Before, Magic kept Tesseract's raw order
    # whenever no panels were found (real comic picture: the two
    # readers ordered the same words differently).
    from .ocr_service import reader_text_order

    direction = (layout or {}).get("direction") or lay.get("direction") or "ltr"
    text, order_notes = reader_text_order(r.text, r.words, r.lang, layout, direction, strip, r.engine or "tesseract")
    out = {"text": text, "lang": r.lang, "confidence": r.confidence, "notes": list(r.notes or []) + order_notes,
           "rules": EMPTY_READING_RULES,
           "layout": {k: layout.get(k) for k in ("blocks", "method", "order_confidence", "uncertain", "direction",
                                                  "continues", "vertical_text_blocks", "joiner", "panels")}
           if layout else None}
    _keep(sid, cache, out)
    _note_layout(sid, lang, b["image"]["sha"], key)
    return {**out, "order_source": "local", "cached": False}


_AI_ORDER_PROMPT = """You are checking the READING ORDER of the text inside one comic / manga / webtoon page.
The page image is attached. Below are the text blocks that OCR found on it, numbered, with their
pixel boxes [left, top, right, bottom] and the OCR text (which may contain errors).

Decide the order in which a reader reads these blocks (panels first, then bubbles inside a panel),
judging from the drawing itself: panel borders, bubble tails, gutters, and the page's direction.

Rules:
- Use ONLY the block numbers given. List EVERY number exactly once. Never add, merge or rewrite text.
- If you cannot tell, keep the given order for those blocks and lower your confidence.
- Return ONLY JSON: {{"order": [numbers], "direction": "rtl" | "ltr" | "ttb", "confidence": 0.0-1.0,
  "why": "one short sentence about the visual evidence"}}

Blocks:
{blocks}
"""


def ai_picture_order(sid: str, bid: str, lang: str) -> dict[str, Any]:
    """Targeted AI check of ONE picture's in-picture order, only when the local
    analysis is uncertain. The answer must be a permutation of the OCR blocks
    (no new text); it is stored and used only at confidence >= 0.6."""
    from . import api_usage
    from . import book_translation as bt
    from . import story_service as ss
    from .settings import settings_service

    s = load(sid)
    b = _block(s, bid)
    if b["kind"] != "image":
        raise HTTPException(status_code=422, detail="Not a captured image.")
    d = image_ocr(sid, bid, lang)
    lay = d.get("layout") or {}
    blocks = lay.get("blocks") or []
    if len(blocks) < 2:
        return {"ok": False, "error_code": "nothing_to_order", "error": "This picture has fewer than two text blocks."}
    if (lay.get("order_confidence") or 0) >= UNCERTAIN_BELOW and not lay.get("uncertain"):
        return {"ok": False, "error_code": "not_uncertain",
                "error": "The local analysis is confident about this picture; no AI request was made."}
    if d.get("ai_order") and d["ai_order"].get("version") == AI_ORDER_VERSION:
        api_usage.note_cache_hit("magic_layout")
        return {"ok": True, "cached": True, **d["ai_order"]}
    reason = bt._availability()  # noqa: SLF001 - the shared Gemini availability check
    if reason:
        return {"ok": False, "error_code": "unavailable", "error": reason}
    if not ss._check_consent():  # noqa: SLF001
        return {"ok": False, "error_code": "no_consent",
                "error": "Sending page images to Gemini needs your consent (Settings → AI Provider)."}
    blocked = bt.quota_blocked()
    if blocked:
        return {"ok": False, "error_code": "quota_exhausted", "quota": blocked,
                "error": "Gemini's daily quota is used up, so nothing was sent. The local order is kept."}
    f = _image_file(sid, b["image"]["sha"])
    data, mime = ss._shrink_for_narration(f.read_bytes(), _MIME[f.suffix.lstrip(".")],  # noqa: SLF001
                                         b["image"].get("w") or 0, b["image"].get("h") or 0)
    listing = "\n".join(f'{x["order"]}. box {x["box"]}: {json.dumps(x["text"][:300], ensure_ascii=False)}' for x in blocks)
    st = settings_service.get()
    with api_usage.feature("magic_layout"):
        res = ss._gemini_generate_json(api_key=st.gemini_api_key, model_name=st.gemini_model or "gemini-3.6-flash",  # noqa: SLF001
                                       prompt=_AI_ORDER_PROMPT.format(blocks=listing), image_bytes=data,
                                       mime_type=mime, temperature=0.1)
    if "error" in res:
        return {"ok": False, "error_code": res.get("error"), "error": res.get("detail") or res.get("error")}
    numbers = sorted(x["order"] for x in blocks)
    got = res.get("order")
    if not (isinstance(got, list) and all(isinstance(n, int) for n in got) and sorted(got) == numbers):
        return {"ok": False, "error_code": "bad_answer",
                "error": "The AI answer did not list every text block exactly once, so it was not used. "
                         "The local order is kept."}
    try:
        conf = max(0.0, min(1.0, float(res.get("confidence", 0))))
    except (TypeError, ValueError):
        conf = 0.0
    ai = {"version": AI_ORDER_VERSION, "order": got, "confidence": round(conf, 2),
          "direction": res.get("direction") if res.get("direction") in ("rtl", "ltr", "ttb") else None,
          "why": str(res.get("why") or "")[:300], "model": res.get("_model"), "at": _now(),
          "accepted": conf >= AI_ORDER_MIN_CONFIDENCE, "changed": got != numbers}
    cache, _key = _ocr_cache(sid, b, s, re.sub(r"[^a-z_+]", "", (lang or "eng").lower())[:60] or "eng")
    stored = safe_io.read_json(cache, missing_ok=False)
    stored["ai_order"] = ai
    safe_io.write_json(cache, stored)
    with _lock(sid):
        s2 = load(sid)
        rebuild(s2)
        save(s2)
    return {"ok": True, "cached": False, **ai}


# ------------------------------------------------- background preparation
# Text recognition + layout of a picture takes ~1-2 s on this PC (Tesseract;
# measured 13 Dec 2026) and was only done when narration reached the picture,
# so the first picture waited for it before Gemini was even asked. While the
# reader looks at the chapter, ONE background worker now recognises the
# pictures in reading order from the current place. Local only: no AI request,
# no quota. A new request (another place, another chapter, or stop) replaces
# the old one; obsolete work stops before its next picture.
PREPARE_AHEAD_MAX = int(os.environ.get("MV_MAGIC_PREPARE_AHEAD", "40"))
# Background OCR pictures at once (measured, see _prepare_worker). 2 since
# 28 Dec: since a picture's language is checked too, one worker needed 1.2 s
# (English) to 4.4 s (Japanese) per picture; two need 0.85 to 2.8 s, with
# about 150 MB more memory (a third: little gain). While somebody waits for a
# picture, no new one is begun (FOREGROUND_PAUSE_MAX_S).
PREPARE_WORKERS = 2
_prep_cv = threading.Condition()
_prep: dict[str, Any] = {"gen": 0, "job": None, "status": None, "thread": None, "foreground": 0}
# Foreground priority (23 Dec): while a narration the reader is waiting for
# ("now") is being prepared, background preparation starts no new picture, so
# the two do not share the processor (measured: play pressed during
# preparation 1.0 s before sending vs 0.55 s without preparation). A picture
# already being read finishes. The pause is limited, so preparation always
# continues.
FOREGROUND_PAUSE_MAX_S = 15.0


@contextlib.contextmanager
def _foreground_work() -> Iterator[None]:
    """Held while a "now" narration prepares its request; released when the
    request is queued for sending (gemini_limits.BEFORE_SEND) or when the
    narration ends without one (cache hit, failure)."""
    from . import gemini_limits

    held = [True]

    def release() -> None:
        with _prep_cv:
            if held[0]:
                held[0] = False
                _prep["foreground"] -= 1
                _prep_cv.notify_all()
    with _prep_cv:
        _prep["foreground"] += 1
    token = gemini_limits.BEFORE_SEND.set(release)
    try:
        yield
    finally:
        gemini_limits.BEFORE_SEND.reset(token)
        release()


def _look_ahead(sid: str, order: list[dict[str, Any]], ocr_lang: str, lang: str) -> None:
    """The local look at the next pictures that Gemini has not narrated yet
    (preparation.look_ahead). ``order``: the pictures from the current place on."""
    from . import preparation

    def one(b: dict[str, Any]) -> tuple[str, Any]:
        return b["image"]["sha"], _opener(sid, b)

    todo = []
    for i, b in enumerate(order[:preparation.LOOK_AHEAD]):
        f = _narr_cache_file(sid, b, lang, "natural", None)
        if f is None or not f.is_file():
            todo.append((one(b), [one(x) for x in order[i + 1:i + 1 + preparation.SPAN]], ocr_lang))
    preparation.look_ahead(f"magic:{sid}", todo)


def prepare_pictures_in_background(sid: str, ocr_lang: str, from_block: str | None = None,
                                   narrated_in: str | None = None) -> dict[str, Any]:
    """``narrated_in``: AI narration in this language is on, so the pictures are
    also looked at ahead for its requests (local, nothing is sent)."""
    from . import story_service as ss

    ss.warm_client()  # the first narration request does not build it (local only, nothing sent)
    s = load(sid)
    lang = _norm_lang(ocr_lang)
    order = [b for b in reading_order(s) if b["kind"] == "image"]
    ids = [b["id"] for b in order]
    start = ids.index(from_block) if from_block in ids else 0
    if narrated_in:
        _look_ahead(sid, order[start:], chapter_ocr_lang(s) if lang == AUTO else ocr_lang, narrated_in)
    todo = []
    for b in order[start:start + PREPARE_AHEAD_MAX]:
        cache, _k = _ocr_cache(sid, b, s, lang)
        if not _ocr_cache_usable(cache):
            todo.append(b["id"])
    with _prep_cv:
        _prep["gen"] += 1
        gen = _prep["gen"]
        _prep["job"] = {"gen": gen, "sid": sid, "lang": lang, "ids": todo} if todo else None
        _prep["status"] = {"sid": sid, "lang": lang, "total": len(todo), "done": 0, "failed": 0,
                           "current": None, "running": bool(todo)}
        if todo and (_prep["thread"] is None or not _prep["thread"].is_alive()):
            _prep["thread"] = threading.Thread(target=_prepare_worker, name="magic-prepare", daemon=True)
            _prep["thread"].start()
        _prep_cv.notify_all()
    return dict(_prep["status"], already_ready=len(order[start:start + PREPARE_AHEAD_MAX]) - len(todo))


def stop_background_preparation(sid: str | None = None) -> None:
    with _prep_cv:
        job = _prep["job"]
        if sid is None or (job and job["sid"] == sid) or ((_prep["status"] or {}).get("sid") == sid):
            _prep["gen"] += 1
            _prep["job"] = None
            if _prep["status"]:
                _prep["status"]["running"] = False
        _prep_cv.notify_all()


def _prepare_worker() -> None:
    while True:
        with _prep_cv:
            while _prep["job"] is None:
                if not _prep_cv.wait(timeout=60):
                    if _prep["job"] is None:
                        _prep["thread"] = None
                        return  # idle: the thread ends; a new request starts another
            job = _prep["job"]
        # PREPARE_WORKERS pictures at once, handed out in reading order (the
        # next picture is always taken first). Measured 20 Dec on the owner's
        # 78-picture capture, cold: 1 worker 103 s, 2 workers 54 s, 3 workers
        # 39 s (per picture 1.27 / 1.30 / 1.47 s). Each picture keeps its own
        # lock in image_ocr, so playback asking for one never runs it twice.
        queue = list(job["ids"])

        def take() -> str | None:
            with _prep_cv:
                until = time.monotonic() + FOREGROUND_PAUSE_MAX_S
                while _prep["foreground"] > 0 and _prep["gen"] == job["gen"] and time.monotonic() < until:
                    _prep_cv.wait(timeout=max(0.01, until - time.monotonic()))
                if _prep["gen"] != job["gen"] or not queue:
                    return None  # replaced: obsolete work stops here
                bid = queue.pop(0)
                _prep["status"]["current"] = bid
                return bid

        def run() -> None:
            while (bid := take()) is not None:
                try:
                    image_ocr(job["sid"], bid, job["lang"])
                    ok = True
                except Exception:  # noqa: BLE001 - narration retries this picture itself and reports
                    ok = False
                with _prep_cv:
                    if _prep["gen"] == job["gen"]:
                        _prep["status"]["done" if ok else "failed"] += 1

        helpers = [threading.Thread(target=run, name=f"magic-prepare-{i}", daemon=True)
                   for i in range(1, PREPARE_WORKERS)]
        for h in helpers:
            h.start()
        run()
        for h in helpers:
            h.join()
        with _prep_cv:
            if _prep["gen"] == job["gen"]:
                _prep["job"] = None
                _prep["status"]["running"] = False
                _prep["status"]["current"] = None


@router.post("/api/magic/sessions/{sid}/prepare-pictures")
async def prepare_pictures_endpoint(sid: str, request: Request, ocr_lang: str = Body("eng", embed=True),
                                    from_block: str | None = Body(None, embed=True),
                                    stop: bool = Body(False, embed=True),
                                    narrated_in: str | None = Body(None, embed=True)) -> dict[str, Any]:
    """The reader asks for local picture preparation from its current place
    (or stops it when leaving). Local OCR only - never an AI request."""
    _app_origin(request)
    if stop:
        from . import gemini_limits, preparation

        stop_background_preparation(sid)
        preparation.look_ahead(f"magic:{sid}", [])
        gemini_limits.cancel_waiting(f"magic:{sid}")  # requests not sent yet; one already sent finishes and is saved
        return {"running": False}
    if narrated_in is not None:
        _check_narration_language(narrated_in)
    return await asyncio.to_thread(prepare_pictures_in_background, sid, ocr_lang, from_block, narrated_in)


@router.get("/api/magic/sessions/{sid}/prepare-pictures")
def prepare_pictures_status(sid: str) -> dict[str, Any]:
    st = _prep["status"]
    return dict(st) if st and st.get("sid") == sid else {"sid": sid, "running": False, "total": 0, "done": 0}


_NAMES_MEMO: dict[tuple[str, str], tuple[tuple, list[dict[str, str]]]] = {}


def auto_names(sid: str, voice: str = "hi") -> dict[str, Any]:
    """Names in this chapter's narration said the way their language says
    them, for the voice only (speech_names). Read-only; no Gemini request:
    it reads the chapter's saved narration and translations. Remembered
    until those files change."""
    from . import speech_names

    if voice not in _narration_languages():
        raise HTTPException(status_code=422, detail=f"lang must be one of: {', '.join(_narration_languages())}")
    s = load(sid)
    if voice not in ("hi", "en"):  # those voices read names in their own script
        return {"entries": [], "source_language": s.get("language")}
    d = _dir(sid)
    files = sorted((d / "cache").glob("narr-*.json")) + [d / "translations" / f"{voice}.json"]
    files = [f for f in files if f.is_file()]
    sig = tuple((f.name, f.stat().st_mtime_ns) for f in files) + (s.get("language"),)
    memo = _NAMES_MEMO.get((sid, voice))
    if memo and memo[0] == sig:
        return {"entries": memo[1], "source_language": s.get("language")}
    texts: list[str] = []
    for f in files:
        try:
            doc = safe_io.read_json(f, default=None)
        except (OSError, ValueError):
            continue  # busy or damaged: names from the rest (never blocks narration)
        if not isinstance(doc, dict):
            continue
        if "narration" in doc:
            texts.append(str(doc.get("narration") or ""))
        for batch in (doc.get("batches") or {}).values():
            if isinstance(batch, list):
                texts.extend(str(x) for x in batch)
    entries = speech_names.auto_entries(texts, s.get("language"), voice)
    _NAMES_MEMO[(sid, voice)] = (sig, entries)
    while len(_NAMES_MEMO) > 8:
        _NAMES_MEMO.pop(next(iter(_NAMES_MEMO)))
    return {"entries": entries, "source_language": s.get("language")}


@router.get("/api/magic/sessions/{sid}/pronunciations/auto")
def auto_names_endpoint(sid: str, lang: str = "hi") -> dict[str, Any]:
    return auto_names(sid, lang)


@router.post("/api/magic/sessions/{sid}/blocks/{bid}/ai-order")
async def ai_order_endpoint(sid: str, bid: str, request: Request, lang: str = Body("eng", embed=True)) -> dict[str, Any]:
    _app_origin(request)  # can use quota: only the app's own page may ask
    return await asyncio.to_thread(ai_picture_order, sid, bid, lang)


@router.post("/api/magic/sessions/{sid}/analysis")
def set_analysis(sid: str, request: Request, ocr_lang: str = Body("eng", embed=True)) -> dict[str, Any]:
    """Pictures were (re)analysed on the page: remember the OCR language and
    reconstruct again so in-picture evidence (vertical lettering, uncertain
    order) is used."""
    _app_origin(request)
    with _lock(sid):
        s = load(sid)
        # "script": what was known of the Chinese script then. Without it (saved
        # before 25 Dec) "chi_sim" may be the app's old assumption, not a choice.
        s["analysis"] = {"ocr_lang": _norm_lang(ocr_lang), "at": _now(),
                         "script": (s.get("chinese_script") or {}).get("variant")}
        rebuild(s)
        save(s)
        return summary(s, full=True)


@router.post("/api/magic/sessions/{sid}/blocks/{bid}/ocr")
def ocr_endpoint(sid: str, bid: str, request: Request, lang: str = "eng", force: bool = False) -> dict[str, Any]:
    _app_origin(request)
    return image_ocr(sid, bid, lang, force)


OCR_LANG_NAMES = {"kor": "Korean", "jpn": "Japanese", "jpn_vert": "Japanese", "chi_sim": "Simplified Chinese",
                  "chi_tra": "Traditional Chinese", "chi_sim_vert": "Simplified Chinese",
                  "chi_tra_vert": "Traditional Chinese", "eng": "English", "hin": "Hindi", "spa": "Spanish"}


def _narration_languages() -> tuple[str, ...]:
    """The app's narration languages (the same list as Story Mode and Books)."""
    from .story_service import SUPPORTED_LANGUAGES

    return SUPPORTED_LANGUAGES


def _check_narration_language(lang: str) -> None:
    if lang not in _narration_languages():
        raise HTTPException(status_code=422, detail=f"Narration language must be one of: {', '.join(_narration_languages())}.")


def _script_fits(text: str, lang: str, source: str | None = None) -> bool:
    """Can this text be spoken as-is in the narration language?"""
    from .story_service import spoken_script_fits

    return spoken_script_fits(text, lang, source)


def reading_order(s: dict[str, Any]) -> list[dict[str, Any]]:
    rec = s.get("reconstruction") or {}
    by = {b["id"]: b for b in s["blocks"]}
    skip = set(rec.get("skipped") or [])
    return [by[i] for i in rec.get("order") or [] if i in by and i not in skip]


def prepare_text(sid: str, lang: str, ai: bool) -> dict[str, Any]:
    """Spoken form of every heading/text block for the narration language.
    Text already in that language is spoken as written; other text is
    translated (only when AI is allowed) in batches through the shared Books
    translation engine (cached by content). Nothing is spoken untranslated."""
    from . import book_translation as bt

    s = load(sid)
    blocks = [b for b in reading_order(s) if b["kind"] in ("text", "heading")]
    out: dict[str, Any] = {}
    need = [b for b in blocks if not _script_fits(b["text"], lang, s.get("language"))]
    for b in blocks:
        if b not in need:
            out[b["id"]] = {"spoken": b["text"], "source": "original"}
    status: dict[str, Any] = {"ok": True, "translated": 0, "needs_translation": len(need)}
    if need and ai:
        try:
            res = bt.translate_paragraphs([b["text"] for b in need],
                                          session_source_language(s)[0] or (s.get("language") or "")[:2], lang,
                                          store_path=_dir(sid) / "translations" / f"{lang}.json",
                                          lock_key=f"magic:{sid}:{lang}", title=s.get("title") or "",
                                          section=(s.get("info") or {}).get("title") or "",
                                          headings=[i for i, b in enumerate(need) if b["kind"] == "heading"],
                                          strict=not any(b["kind"] in ("image", "image_ref") for b in reading_order(s)))
        except OSError:
            res = dict(bt.STORE_BUSY)
        if res.get("ok"):
            for b, t in zip(need, res["paragraphs"]):
                out[b["id"]] = {"spoken": t, "source": "translation"}
            status.update(translated=len(need), needs_translation=0, cached=res.get("cached"))
        else:
            status.update(ok=False, error_code=res.get("error_code"), error=res.get("error"), quota=res.get("quota"),
                          retry_after_s=res.get("retry_after_s"), not_sent=bool(res.get("not_sent")))
    for b in need:
        out.setdefault(b["id"], {"spoken": None, "source": "needs_translation"})
    return {"units": out, **status}


@router.get("/api/magic/sessions/{sid}/narration/text/arrived")
def arrived_text(sid: str, lang: str = "en") -> dict[str, Any]:
    """What can be spoken already while the text is still being translated:
    text in the narration language, and finished translations. Only reads."""
    from . import book_translation as bt

    _check_narration_language(lang)
    s = load(sid)
    blocks = [b for b in reading_order(s) if b["kind"] in ("text", "heading")]
    need = [b for b in blocks if not _script_fits(b["text"], lang, s.get("language"))]
    ids = {b["id"] for b in need}
    out = {b["id"]: {"spoken": b["text"], "source": "original"} for b in blocks if b["id"] not in ids}
    for b, t in zip(need, bt.arrived(f"magic:{sid}:{lang}")):
        if t:
            out[b["id"]] = {"spoken": t, "source": "translation"}
    return {"units": out}


@router.post("/api/magic/sessions/{sid}/narration/text")
async def narration_text(sid: str, request: Request, lang: str = Body("en", embed=True),
                         ai: bool = Body(False, embed=True), priority: str = Body("now", embed=True),
                         session: str | None = Body(None, embed=True)) -> dict[str, Any]:
    _app_origin(request)  # AI requests can use quota: only the app's own page may start them
    _check_narration_language(lang)
    from . import gemini_limits

    gemini_limits.set_priority(priority)
    gemini_limits.set_scope(gemini_limits.reader_scope("magic", sid, session))
    from . import narration_log

    with narration_log.work(f"magic:{sid}:text", clicked=priority == "user", priority=priority), \
            gemini_limits.waited_for() as asked:
        return asked(await asyncio.to_thread(prepare_text, sid, lang, ai))


def _story_so_far(s: dict[str, Any], upto: str, lang: str, style: str, ocr_lang: str = "eng") -> str:
    from . import spoken_language

    parts: list[str] = []
    coming: list[tuple[int, str]] = []
    n = 0
    for b in reading_order(s):
        if b["id"] == upto:
            break
        if b["kind"] == "image":
            n += 1
            c = _narr_cache_file(s["id"], b, lang, style, None)
            if c and c.is_file():
                try:
                    told = safe_io.read_json(c, missing_ok=False)
                    parts.append(spoken_language.usable_summary(told, str(told.get("summary") or ""), lang))
                except (OSError, ValueError):
                    pass
            elif _being_narrated(s["id"], b["id"], lang, style):
                coming.append((n, _any_reading(s["id"], b, s, ocr_lang)))
        elif b["kind"] in ("text", "heading") and len(b["text"]) > 30:
            parts.append(b["text"][:300])
    if coming:
        from . import preparation

        parts.append(preparation.being_told(coming))
    return " ".join(p for p in parts if p)[-3000:]


def _any_reading(sid: str, b: dict[str, Any], s: dict[str, Any], ocr_lang: str) -> str:
    """The picture's saved text recognition (nothing is read anew here)."""
    lang = _norm_lang(ocr_lang)
    try:
        f = _ocr_cache(sid, b, s, lang)[0]
        return str(safe_io.read_json(f, missing_ok=False).get("text") or "") if f.is_file() else ""
    except (OSError, ValueError):
        return ""


def _session_characters(s: dict[str, Any], upto: str, lang: str, style: str) -> str:
    """The shared character memory (backend/character_memory.py) for a captured
    chapter: names the narration of EARLIER pictures gave, in this narration
    language. A name counts only when it appears on two or more pictures."""
    from . import character_memory as cm

    obs: list[tuple[int, str]] = []
    cast: list[tuple[int, dict[str, Any]]] = []
    n = 0
    for b in reading_order(s):
        if b["id"] == upto:
            break
        if b["kind"] != "image":
            continue
        n += 1
        c = _narr_cache_file(s["id"], b, lang, style, None)
        if c and c.is_file():
            try:
                d = safe_io.read_json(c, missing_ok=False)
            except (OSError, ValueError):
                continue
            obs += cm.observations_from_items([{"page_number": n, "script": d.get("script") or [],
                                                "characters": d.get("characters") or []}])
            cast += cm.cast_from_items([{"page_number": n, "cast": d.get("cast") or []}])
    try:
        return cm.prompt_block(cm.build([], obs, cast=cast))
    except Exception:  # noqa: BLE001 - advice only
        return ""


_people_memo: dict[tuple[str, str, str], tuple[int, list[dict[str, Any]]]] = {}


def _known_people(s: dict[str, Any], lang: str, style: str) -> list[dict[str, Any]]:
    """Who is a woman and who a man, from every narrated picture of the chapter.
    Kept until another picture is saved (the index file changes then)."""
    from . import story_service as ss

    key = (s["id"], lang, style)
    try:
        stamp = (_dir(s["id"]) / "cache" / f"narr-index-{lang}-{style}.json").stat().st_mtime_ns
    except (OSError, HTTPException):
        return []  # wording only: never a reason not to play what is saved
    kept = _people_memo.get(key)
    if kept and kept[0] == stamp:
        return kept[1]
    items, n = [], 0
    for b in reading_order(s):
        if b["kind"] != "image":
            continue
        n += 1
        c = _narr_cache_file(s["id"], b, lang, style, None)
        try:
            if c and c.is_file():
                items.append({"page_number": n, "cast": safe_io.read_json(c, missing_ok=False).get("cast") or []})
        except (OSError, ValueError):
            continue
    facts = ss._known_people(items)  # noqa: SLF001 - one rule for both readers
    if len(_people_memo) > 50:
        _people_memo.clear()
    _people_memo[key] = (stamp, facts)
    return facts


def _with_gender_check(d: dict[str, Any], ocr_text: str) -> dict[str, Any]:
    """quality_fields of a saved picture; pictures saved before the gender check
    (20 Dec) are checked now against the picture's own OCR text - shown as a
    warning, the saved narration is never rewritten."""
    from . import story_service as ss
    from .narration_checks import gender_doubts, page_text_of

    q = ss.quality_fields(d)
    if "gender_doubts" not in d:
        try:
            gd = gender_doubts(d, page_text_of(d, ocr_text))
        except Exception:  # noqa: BLE001 - a display warning must never break playback
            gd = []
        if gd:
            q["gender_doubts"] = gd
            q["warnings"] = ss.quality_fields({**d, "gender_doubts": gd}).get("warnings", [])
    return q


def _narr_cache_file(sid: str, b: dict[str, Any], lang: str, style: str, ocr_text: str | None) -> Path | None:
    idx = _dir(sid) / "cache" / f"narr-index-{lang}-{style}.json"
    if ocr_text is None:  # look-up only: the last key stored for this image
        try:
            key = safe_io.read_json(idx, missing_ok=False).get(b["image"]["sha"])
        except (OSError, ValueError):
            return None
        return _dir(sid) / "cache" / f"narr-{key}.json" if key else None
    key = hashlib.sha256(f"{b['image']['sha']}|{ocr_text}|{lang}|{style}|{NARRATION_VERSION}".encode()).hexdigest()[:32]
    return _dir(sid) / "cache" / f"narr-{key}.json"


_NARR_LOCKS: dict[str, threading.Lock] = {}
_NARR_LOCKS_GUARD = threading.Lock()


def _narr_lock(sid: str, bid: str, lang: str, style: str, ocr_lang: str) -> threading.Lock:
    key = f"{sid}|{bid}|{lang}|{style}|{ocr_lang}"
    with _NARR_LOCKS_GUARD:
        lock = _NARR_LOCKS.setdefault(key, threading.Lock())
        if len(_NARR_LOCKS) > 2000:  # bounded: drop idle locks
            for k in [k for k, v in _NARR_LOCKS.items() if k != key and not v.locked()][:1000]:
                _NARR_LOCKS.pop(k, None)
    return lock


def _being_narrated(sid: str, bid: str, lang: str, style: str) -> bool:
    start, end = f"{sid}|{bid}|", f"|{lang}|{style}|"
    with _NARR_LOCKS_GUARD:
        return any(k.startswith(start) and end in k and v.locked() for k, v in _NARR_LOCKS.items())


def _claim_beyond(sid: str, bid: str, lang: str, style: str, ocr_lang: str, slow: bool = False) -> tuple[str, threading.Lock] | None:
    """The first picture after ``bid`` that is neither narrated nor in the
    running request, its lock taken; None: nothing to do beside it now."""
    from . import preparation

    if not preparation.beside(f"magic:{sid}:{lang}:{style}", third=slow):
        return None
    pics = [x for x in reading_order(load(sid)) if x["kind"] == "image"]
    ids = [x["id"] for x in pics]
    for b in pics[ids.index(bid) + 1:] if bid in ids else []:
        saved = _narr_cache_file(sid, b, lang, style, None)
        if saved is not None and saved.is_file():
            continue
        lock = _narr_lock(sid, b["id"], lang, style, ocr_lang)
        if lock.acquire(blocking=False):
            return b["id"], lock
    return None


def narrate_beyond(sid: str, claim: tuple[str, threading.Lock], lang: str, style: str, ocr_lang: str,
                   group: int) -> dict[str, Any]:
    """The group that starts at a claimed picture, beside the running request."""
    from . import preparation

    try:
        with preparation.Lane(f"magic:{sid}:{lang}:{style}") as lane:
            return {**_narrate_image(sid, claim[0], lang, True, style, ocr_lang, group, lane), "picture": claim[0]}
    finally:
        claim[1].release()


def narrate_image(sid: str, bid: str, lang: str, ai: bool, style: str = "natural", ocr_lang: str = "eng",
                  group: int = 1) -> dict[str, Any]:
    """One picture's narration. The same picture is never sent to Gemini twice
    at once: a second request (background preparation and playback asking
    together) waits for the first and is answered from its saved result.

    ``group`` > 1 (read-ahead): when this picture needs Gemini, the next
    pictures in reading order that are not narrated yet and not being read
    right now are read in the SAME request (story_service.GROUP_MAX at most).
    Each is saved on its own, so asking for them later is a cache hit."""
    if not ai:
        return _narrate_image(sid, bid, lang, ai, style, ocr_lang)
    from . import gemini_limits, preparation

    if gemini_limits.PRIORITY.get() == "ahead":
        preparation.wait_until_planned(f"magic:{sid}:{lang}:{style}")
    foreground = _foreground_work() if gemini_limits.PRIORITY.get() == "now" else contextlib.nullcontext()
    with foreground, gemini_limits.waited_lock(_narr_lock(sid, bid, lang, style, ocr_lang), workflow="magic_copy_paste",
                                               op="picture_narration", key=f"{sid}:{bid}:{lang}:{style}"), \
            preparation.Lane(f"magic:{sid}:{lang}:{style}") as lane:
        return _narrate_image(sid, bid, lang, ai, style, ocr_lang, group, lane)


def _picture_job(sid: str, s: dict[str, Any], b: dict[str, Any], lang: str, style: str,
                 ocr_lang: str) -> dict[str, Any]:
    """What narrating one picture needs: its OCR text and the page text printed
    next to it. ``{"fail": result}`` when its OCR failed."""
    from . import narration_log
    from .ocr import OcrError, OcrTimeout

    try:
        t0 = time.monotonic()
        ocr = image_ocr(sid, b["id"], ocr_lang)
        narration_log.event("ocr_ready", picture=b["id"], seconds=time.monotonic() - t0)
    except OcrTimeout as e:
        # Stopped at its time limit: this picture fails (Retry reads it again);
        # it is never narrated from an empty reading, and nothing was saved.
        return {"fail": {"ok": False, "error_code": "ocr_timeout", "error": str(e)}}
    except OcrError as e:
        # The OCR run failed (Tesseract missing, crashed, could not start):
        # the same - an explicit failure, nothing saved, Retry reads it again.
        return {"fail": {"ok": False, "error_code": "ocr_failed",
                         "error": "Text recognition (OCR) failed for this picture, so nothing was saved; press "
                                  f"Retry to try again. ({str(e)[:200]})"}}
    text = (ocr.get("text") or "").strip()
    # The Manga Reader's own noise filter (content_filter.clean_text, 21 Dec):
    # watermarks, scanlation credits, site addresses and website/app screens
    # drawn INTO the picture are not story. The saved OCR reading is never
    # changed; what was left out is returned so it can be inspected. When
    # nothing is left out the text is used exactly as read (same saved key).
    removed: list[dict[str, Any]] = []
    if text:
        from .content_filter import clean_text as _reader_clean

        cl = _reader_clean(text)
        if cl.removed:
            removed = [{"text": x.text, "reason": x.reason} for x in cl.removed]
            text = cl.clean_text
    # Text the page shows with this picture (captions / its lines pasted under
    # it): context for the narrator, read aloud separately, never repeated.
    assoc = (s.get("reconstruction") or {}).get("associations") or {}
    by = {x["id"]: x for x in s["blocks"]}
    near = [by[t]["text"] for t, img in assoc.items() if img == b["id"] and t in by]
    scope = ""
    if near:
        scope = ("Text printed next to this picture on the page (context only: it is read aloud separately, so do "
                 "not repeat it, and do not add anything it does not say):\n" + "\n".join(f"- {x[:300]}" for x in near[:6]))
    # How the page is read. Story Mode always told Gemini; here nothing did (a pasted chapter is no book of
    # the library), and a real answer of 31 Dec told the reply before the question on two manga pages of five.
    # Kept apart from "scope": that is part of a saved narration's key, and saved ones stay valid.
    from . import story_service as ss

    lay = (s.get("reconstruction") or {}).get("layout") or {}
    ordered = bool(text) and ss.reliable_order(ocr.get("notes"), ocr.get("confidence")) is not None
    way = ss.layout_note(ocr.get("layout")) if ordered else ""
    if not way and lay.get("view") != "strip" and float(lay.get("direction_confidence") or 0.0) >= 0.6:
        way = ss.direction_sentence(lay.get("direction"))
    # The language actually used: Tesseract falls back to another installed
    # language when the requested model is missing (ocr.resolve_lang).
    read_as = str(ocr.get("read_as") or ocr_lang or "eng")  # automatic: what this picture was read with
    want = read_as.split("+")[0]
    used = [t for t in str(ocr.get("lang") or "").split("+") if t]
    missing = bool(ocr.get("model_missing")) or bool(used) and not any(t == want or t.startswith(want + "_") for t in used)
    return {"text": text, "scope": scope, "model_missing": want if missing else None, "removed": removed,
            "read_as": read_as, "unsure": ocr.get("unsure"),
            "missing_models": (ocr.get("language") or {}).get("missing_models") or [], "language": _certain_language(ocr.get("language")),
            "places": (ocr.get("layout") or {}).get("blocks") or [], "ordered": ordered, "way": way}


def _certain_language(found: dict[str, Any] | None) -> str | None:
    """The main language seen in the picture itself, when that was certain."""
    langs = (found or {}).get("languages") or []
    return langs[0] if langs and (found or {}).get("confidence") == "high" and langs[0] != "zh" else None


def _language_differs(one: str | None, other: str | None) -> bool:
    return bool(one and other) and one.split("-")[0] != other.split("-")[0]


def _job_cache(sid: str, b: dict[str, Any], lang: str, style: str, job: dict[str, Any]) -> Path | None:
    """The picture's narration cache file (only needed when AI narrates)."""
    return _narr_cache_file(sid, b, lang, style, job["text"] + ("\n#ctx\n" + job["scope"] if job["scope"] else ""))


def _picture_bytes(sid: str, b: dict[str, Any]) -> tuple[bytes, str]:
    from . import story_service as ss

    f = _image_file(sid, b["image"]["sha"])
    w, h = b["image"].get("w") or 0, b["image"].get("h") or 0
    return ss._shrink_for_narration(f.read_bytes(), _MIME[f.suffix.lstrip(".")], w, h)  # noqa: SLF001


def _opener(sid: str, b: dict[str, Any]) -> Any:
    def look() -> Any:
        from PIL import Image

        with Image.open(_image_file(sid, b["image"]["sha"])) as im:
            im.load()
            return im.convert("RGB")
    return look


def _cut_neighbours(sid: str, s: dict[str, Any], units: list[Any], lang: str, style: str) -> tuple[Any, Any]:
    """The pictures around a request, for bubbles cut by its first or last edge:
    the one before, when its narration already told such a bubble whole; the one
    after, when it is not narrated yet (a saved one tells its own half)."""
    pics = [x for x in reading_order(s) if x["kind"] == "image"]
    ids = [x["id"] for x in pics]
    if units[0].id not in ids:
        return None, None

    def saved(b: dict[str, Any]) -> dict[str, Any] | None:
        f = _narr_cache_file(sid, b, lang, style, None)
        try:
            return safe_io.read_json(f, missing_ok=False) if f is not None and f.is_file() else None
        except (OSError, ValueError):
            return None

    a, z = ids.index(units[0].id) - 1, ids.index(units[-1].id) + 1
    prev = pics[a] if a >= 0 and (saved(pics[a]) or {}).get("cut_after") else None
    if prev is None and a >= 0 and saved(pics[a]) is None and _being_narrated(sid, pics[a]["id"], lang, style):
        prev = pics[a]  # the request beside this one has it, and tells a bubble cut at its end whole
    later = saved(pics[z]) if z < len(pics) else None
    nxt = pics[z] if z < len(pics) and (later is None or later.get("begun_before")) else None
    return tuple((b["image"]["sha"], _opener(sid, b)) if b else None for b in (prev, nxt))  # type: ignore[return-value]


def _save_narration(sid: str, b: dict[str, Any], lang: str, style: str, cache: Path, res: dict[str, Any],
                    src_lang: str | None) -> dict[str, Any]:
    """Save one picture's checked narration (and point the index at it)."""
    from . import story_service as ss

    script = ss._clean_script(res.get("script"))  # noqa: SLF001
    out = {"narration": str(res.get("narration", "")).strip(), "summary": str(res.get("summary", "")).strip(),
           "script": script, "model": res.get("_model"), "at": _now(), "source_language": src_lang,
           "characters": [str(c) for c in (res.get("characters") or []) if isinstance(c, str) and c][:20],
           "sequence": res.get("sequence") or [], "reading_order": res.get("reading_order"),
           "uncertain": [str(u) for u in (res.get("uncertain") or []) if u][:10],
           "dialogue": [{k: x.get(k) for k in ("speaker", "text", "translation", "type")}
                        for x in (res.get("dialogue") or []) if isinstance(x, dict)][:40],
           **ss.quality_fields(res), "order_check": [str(m) for m in res.get("order_check") or []][:5], "prompt_version": ss.PROMPT_VERSION}
    if res.get("_group"):
        out["group"] = res["_group"]
    _keep(sid, cache, out)
    idx = _dir(sid) / "cache" / f"narr-index-{lang}-{style}.json"
    with _lock(sid):
        try:
            cur = safe_io.read_json(idx, {})
        except safe_io.FileCorrupt:
            safe_io.set_aside(idx)
            cur = {}
        except OSError:
            cur = None  # busy: the saved answer itself is kept; never wipe the index
        if cur is not None:
            cur[b["image"]["sha"]] = cache.stem[5:]
            _keep(sid, idx, cur)
    return out


def _group_followers(sid: str, s: dict[str, Any], bid: str, lang: str, style: str, ocr_lang: str,
                     size: int) -> list[tuple[dict[str, Any], threading.Lock, dict[str, Any]]]:
    """The next pictures after ``bid`` that can join its Gemini request: in
    reading order, consecutive, not narrated yet, OCR ready, and not being
    narrated by anyone else right now (their lock is taken WITHOUT waiting, so
    two requests can never wait on each other). Stops at the first that
    cannot join. The caller releases the returned locks."""
    pics = [x for x in reading_order(s) if x["kind"] == "image"]
    ids = [x["id"] for x in pics]
    if bid not in ids:
        return []
    candidates = pics[ids.index(bid) + 1: ids.index(bid) + size]
    _ocr_together(sid, s, candidates, ocr_lang)
    out = []
    for b in candidates:
        lock = _narr_lock(sid, b["id"], lang, style, ocr_lang)
        if not lock.acquire(blocking=False):
            break
        try:
            job = _picture_job(sid, s, b, lang, style, ocr_lang)
            if "fail" not in job:
                job["cache"] = _job_cache(sid, b, lang, style, job)
        except Exception:  # noqa: BLE001 - a follower is optional
            job = {"fail": True}
        if "fail" in job or not job["cache"] or job["cache"].is_file():
            lock.release()
            break
        out.append((b, lock, job))
    return out


def _ocr_together(sid: str, s: dict[str, Any], pictures: list[dict[str, Any]], ocr_lang: str) -> None:
    """Read the pictures that may join a group request at the same time
    (23 Dec: they were read one after another inside the request, 6.0 s for 3
    measured). Only pictures without a usable saved reading; each goes through
    image_ocr, whose per-picture lock means a picture the background
    preparation is reading is never read twice. Errors are left to the normal
    path, which reads the picture again and reports."""
    lang = _norm_lang(ocr_lang)
    todo = [b for b in pictures if not _ocr_cache_usable(_ocr_cache(sid, b, s, lang)[0])]
    if len(todo) < 2:
        return  # one picture: read where it is needed, exactly as before

    def read(b: dict[str, Any]) -> None:
        try:
            image_ocr(sid, b["id"], ocr_lang)
        except Exception:  # noqa: BLE001 - the follower check reads it again and decides
            pass

    # Three at a time, as when a group had three pictures: eight Tesseract runs
    # at once would slow the whole computer down (memory).
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="magic-group-ocr") as ex:
        list(ex.map(read, todo))


def _narrate_image(sid: str, bid: str, lang: str, ai: bool, style: str = "natural", ocr_lang: str = "eng",
                   group: int = 1, lane: Any = None) -> dict[str, Any]:
    """One image's narration. AI (when allowed): Story Mode's own page narrator
    with this image (consent, quota, language checks and usage counting are the
    shared ones). Without AI: the image's own OCR text, only if it is already
    in the narration language."""
    from . import api_usage
    from . import story_service as ss

    s = load(sid)
    b = _block(s, bid)
    if b["kind"] != "image":
        raise HTTPException(status_code=422, detail="Not a captured image.")
    if ai and int(group or 1) > 1:
        # A read-ahead group: this picture and the ones that may join it are
        # read at the same time (each still once, under its own lock).
        pics = [x for x in reading_order(s) if x["kind"] == "image"]
        ids = [x["id"] for x in pics]
        if bid in ids:
            _ocr_together(sid, s, pics[ids.index(bid): ids.index(bid) + min(int(group), ss.GROUP_MAX)], ocr_lang)
    job = _picture_job(sid, s, b, lang, style, ocr_lang)
    if "fail" in job:
        return job["fail"]
    text, scope = job["text"], job["scope"]
    asked_auto, ocr_lang = _norm_lang(ocr_lang) == AUTO, job.get("read_as") or ocr_lang
    if not ai:
        if text and _script_fits(text, lang, job["language"] or ocr_choice_language(ocr_lang)[0] or s.get("language")):
            spoken = text
            if lang == "en":
                # Lettering misreads ("ME?P/", "BASTARD/") and art-noise lines
                # are not spoken as dialogue; the saved OCR is unchanged.
                from .lettering import clean_for_speech

                spoken = clean_for_speech(text) or text
            elif lang == "ja":
                from .lettering import drop_drawing_lines

                spoken = drop_drawing_lines(text) or text
            return {"ok": True, "spoken": spoken, "source": "ocr", "script": None}
        # Two different things (20 Dec, real Korean webtoon): text that WAS
        # read but is in another language (translation needs AI, which is off)
        # vs. a picture where the OCR found no text. Never call readable text
        # "unreadable".
        name = ("Chinese" if ocr_choice_language(ocr_lang)[0] is None and "chi_" in ocr_lang
                else OCR_LANG_NAMES.get(ocr_lang.split("+")[0], ocr_lang))
        if job.get("model_missing"):
            return {"ok": False, "error_code": "ocr_model_missing", "reason": "ocr_model_missing",
                    "error": f"the {name} text-recognition model ({job['model_missing']}.traineddata) is not "
                             "installed, so this picture could not be read in its language"}
        if job.get("unsure") and (job.get("missing_models") or not text):
            return {"ok": False, "error_code": "needs_ai", "reason": "not_sure" if job.get("missing_models") else "no_text",
                    "error": job["unsure"]}
        if not text:
            return {"ok": False, "error_code": "needs_ai", "reason": "no_text",
                    "error": f"no text found by the {name} text recognition (pictures with only art are normal)"}
        target = ss.LANGUAGE_LABELS.get(lang, lang)
        return {"ok": False, "error_code": "needs_ai", "reason": "translation_required", "read_chars": len(text),
                "error": f"{name} text was read, but speaking it in {target} needs translation and AI narration is "
                         "off (nothing was sent anywhere; it is not spoken untranslated)"}
    cache = _job_cache(sid, b, lang, style, job)
    if not (cache and cache.is_file()):
        # The same picture was already narrated in this language and style,
        # but its local OCR text has changed since (the chapter's OCR language
        # or the OCR rules changed - Magic has no hand-edited OCR): reuse that
        # narration instead of spending a new Gemini request on an identical
        # picture (20 Dec: a language fix would otherwise have re-sent every
        # narrated picture). Gemini narrated it from the picture itself.
        prev = _narr_cache_file(sid, b, lang, style, None)
        if prev is not None and prev.is_file():
            cache = prev
    if cache and cache.is_file():
        api_usage.note_cache_hit("story_narration")
        d = safe_io.read_json(cache, missing_ok=False)
        spoken_text.complete_saved(d, ss.foreign_line(lang, d))  # saved before 25 Dec; not the saved file
        ss.as_known(d, _known_people(s, lang, style), lang)
        return {"ok": True, "spoken": d["narration"], "script": d.get("script"), "source": "ai", "cached": True,
                "style": style, "uncertain": d.get("uncertain") or [], **_with_gender_check(d, text)}
    order = [x["id"] for x in reading_order(s) if x["kind"] == "image"]
    src_lang, src_why = session_source_language(s)
    chosen, chosen_why = ocr_choice_language(ocr_lang)
    if (src_lang or "").startswith("zh") and (chosen or "").startswith("zh") and chosen != src_lang:
        src_lang, src_why = chosen, chosen_why  # the listener's own "image text" choice wins
    if not src_lang:
        src_lang, src_why = ocr_choice_language(ocr_lang)
    if _language_differs(job["language"], src_lang) or (job["language"] and not src_lang):
        src_lang, src_why = job["language"], "from the lettering in this picture"
    chars = _session_characters(s, bid, lang, style)
    so_far = _story_so_far(s, bid, lang, style, AUTO if asked_auto else ocr_lang)
    number = (order.index(bid) + 1) if bid in order else 1
    src = {"source_language": src_lang, "source_evidence": src_why} if src_lang else {}
    from . import narration_log, preparation

    size = preparation.group_size(f"magic:{sid}", group)
    followers = _group_followers(sid, s, bid, lang, style, AUTO if asked_auto else ocr_lang, size) if size > 1 else []
    for k, (_b, _l, fj) in enumerate(followers):
        if _language_differs(fj.get("language"), src_lang):  # another language: its own request says so
            for _x, lock, _j in followers[k:]:
                lock.release()
            followers = followers[:k]
            break
    keep = preparation.fits([text] + [fj["text"] for _b, _l, fj in followers], least=preparation.MIN_GROUP)
    for _b, lock, _j in followers[keep - 1:]:  # much text: the rest goes into the next request
        lock.release()
    followers = followers[:keep - 1]
    first: dict[str, Any] = {}

    def unit(mb: dict[str, Any], mj: dict[str, Any], lock: threading.Lock | None) -> preparation.Unit:
        def save(r: dict[str, Any]) -> None:
            saved = _save_narration(sid, mb, lang, style, mj["cache"], r, src_lang)
            # Only pictures whose own part was good and saved are "done".
            api_usage.note_pages_done("story_narration")
            if lock is None:
                first["out"] = saved

        return preparation.Unit(
            id=mb["id"], number=order.index(mb["id"]) + 1 if mb["id"] in order else 1, image=_picture_bytes(sid, mb),
            ocr_text=mj["text"], scope_note="\n".join(x for x in (mj.get("way"), mj["scope"]) if x), mark=mb["image"]["sha"], open=_opener(sid, mb), save=save,
            free=lock.release if lock is not None else (lambda: None), places=mj.get("places") or [], ordered=bool(mj.get("ordered")))

    units: list[preparation.Unit] = []
    try:
        units.append(unit(b, {"text": text, "scope": scope, "cache": cache, "places": job.get("places"), "ordered": job.get("ordered"),
                              "way": job.get("way")}, None))
        units += [unit(fb, fj, lk) for fb, lk, fj in followers]
    except BaseException:
        for _b, lock, _j in followers:
            lock.release()
        raise
    before, after = _cut_neighbours(sid, s, units, lang, style)
    if lane is not None:
        lane.planned()
    group_ids = [u.id for u in units]
    if followers:
        narration_log.also([f"magic:{sid}:{u.id}" for u in units[1:]])

    def narrate(pictures: list[dict[str, Any]], on_picture: Any = None) -> dict[str, Any]:
        def part(i: int, r: dict[str, Any]) -> None:
            on_picture(i, {**r, "_group": group_ids} if "error" not in r and len(group_ids) > 1 else r)

        known = {**src, **({"known_characters": chars} if chars else {})}
        one = pictures[0]
        if len(pictures) == 1 and not any(one.get(k) for k in ("cut_after", "cut_before", "reread")):
            # One ordinary picture: the shared page narrator, its prompt unchanged.
            r = ss._gemini_narrate_page(  # noqa: SLF001
                "magic-copy-paste", one["number"], one["ocr_text"], story_so_far=so_far, lang=lang,
                total_pages=len(order), style=style, image_override=one["image"], scope_note=one["scope_note"],
                **({"speakers": one["speakers"]} if one.get("speakers") else {}),
                **({"ordered": True} if one.get("ordered") else {}), **known)
            if "error" in r:
                return r
            part(0, r)
            return {"pictures": [r]}
        return ss._gemini_narrate_group(  # noqa: SLF001 - the shared narrator, several pictures
            pictures, story_so_far=so_far, lang=lang, total_pages=len(order), style=style, on_picture=part, **known)

    res = preparation.prepare(units, book=f"magic:{sid}", narrate=narrate, ocr_lang=ocr_lang, before=before, after=after,
                              lane=lane)
    if "error" in res:
        return {"ok": False, "error_code": res.get("error"), "error": res.get("message") or res.get("detail") or res.get("error"),
                "quota": res.get("quota"), "retry_after_s": res.get("retry_after_s"), "not_sent": bool(res.get("not_sent"))}
    out = dict(first["out"])  # (the saved one stays as Gemini gave it)
    ss.as_known(out, _known_people(s, lang, style), lang)
    return {"ok": True, "spoken": out["narration"], "script": out["script"], "source": "ai", "cached": False,
            "style": style, "uncertain": out["uncertain"], "group": len(followers) + 1, **ss.quality_fields(out),
            **({"ocr_left_out": job["removed"]} if job.get("removed") else {})}


@router.post("/api/magic/sessions/{sid}/blocks/{bid}/narration")
async def narration_image(sid: str, bid: str, request: Request, lang: str = Body("en", embed=True),
                          ai: bool = Body(False, embed=True),
                          style: str = Body("natural", embed=True), ocr_lang: str = Body("eng", embed=True),
                          group: int = Body(1, embed=True),
                          priority: str = Body("now", embed=True),
                          session: str | None = Body(None, embed=True),
                          beyond: bool = Body(False, embed=True),
                          slow: bool = Body(False, embed=True)) -> dict[str, Any]:
    """``beyond``: the next group AFTER the request that is running for ``bid``
    (preparation.py, two requests side by side); ``nothing`` when there is none.
    ``slow``: beside two running ones, because Gemini is slow."""
    _app_origin(request)
    _check_narration_language(lang)
    from .story_service import GROUP_MAX

    if not 1 <= group <= GROUP_MAX:
        raise HTTPException(status_code=422, detail=f"group must be 1 to {GROUP_MAX}.")
    # "ahead": read-ahead; the shared Gemini gate serves pictures someone is
    # waiting for first (gemini_limits). Anything else is "now".
    from . import gemini_limits

    gemini_limits.set_priority(priority)
    gemini_limits.set_scope(gemini_limits.reader_scope("magic", sid, session))
    from . import narration_log

    if beyond:
        gemini_limits.set_priority("ahead")
        gemini_limits.BESIDE.set(2 if slow else 1)
        claim = await asyncio.to_thread(_claim_beyond, sid, bid, lang, style, ocr_lang, slow) if ai else None
        if claim is None:
            return {"ok": True, "nothing": True}
        with narration_log.work(f"magic:{sid}:{claim[0]}", clicked=False, priority="ahead"), \
                gemini_limits.waited_for() as asked:
            return asked(await asyncio.to_thread(narrate_beyond, sid, claim, lang, style, ocr_lang, group))
    with narration_log.work(f"magic:{sid}:{bid}", clicked=priority == "user", priority=priority), \
            gemini_limits.waited_for() as asked:
        return asked(await asyncio.to_thread(narrate_image, sid, bid, lang, ai, style, ocr_lang, group))
