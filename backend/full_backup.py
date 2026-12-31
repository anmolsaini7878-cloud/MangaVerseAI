"""Complete backup of a library, and putting it back (27 Dec).

The small JSON backup (backup.py) merges notes and progress into books that are
already here. After a new Windows installation there are no books, so this one
holds everything a person made or imported, in one ZIP file.

Backup: streamed straight to the browser, nothing is written on this computer.
The list of files with size and SHA-256 comes last, so a download that broke
off can never pass for a complete one.

Restore, in three steps, none of which can lose the present library:
1. the file is received next to the data and checked completely (names, list,
   sizes, checksums, the library index). A damaged one is refused and removed;
2. after the user confirmed, it is unpacked beside the present data;
3. at the next start, before anything reads the data, the present folders are
   *moved* aside and the restored ones moved in. Every move is in a journal
   first: an error or a power cut in the middle is undone at the next start.
   What was moved aside stays on disk, and "Undo" puts it back the same way.

API keys, device pairing and consent are of this computer, not of the library:
never in a backup, never changed by a restore.

``apply_pending`` runs before the services load, so this module imports nothing
of the app except ``config``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath
from typing import Any, Iterator

from . import safe_io
from .config import DATA_DIR, UPLOAD_DIR, is_within

logger = logging.getLogger("mangaverse.backup")

FORMAT, VERSION = "mangaverse-full-backup", 1
MANIFEST = "manifest.json"
STAGE = "_restore"  # inside data/ and uploads/, so that every move stays on one disk
ASIDE = "_before_restore_"
RESERVE = 200 * 1024 * 1024
MAX_FILES = 500_000
CHUNK = 1024 * 1024

# What belongs to the library. A new kind of data has to be added here (a test
# compares this list with the folders the app uses); secrets can never slip in.
DATA_DIRS = ("ai", "books", "import_sources", "library", "magic_paste", "manga", "ocr", "pages", "progress",
             "story", "translation", "userdata", "_trash")
DATA_FILES = ("settings.json", "reader_links.json")
NOT_INCLUDED = {
    "secrets.json": "API keys", "lan.json": "paired phones and the PIN", "capture_pairing.json": "browser extension pairing",
    "audio": "ready voice files (made again when you listen)", "_backups": "older safety copies",
    "ocr_rerun": "running jobs", "tessdata_staging": "OCR language downloads",
    "api_requests.jsonl": "request log", "api_usage.json": "usage counters", "gemini_quota_state.json": "quota state",
    "grok_status.json": "provider state", "narration_timeline.jsonl": "diagnostic log", "logs": "log files of the program",
}
# This computer's own choices: kept as they are here when a backup is restored.
_DEVICE_SETTINGS = ("consent_mode", "gemini_enabled", "grok_enabled", "gemini_model_status")
_SECRET = re.compile(r"api_?key|token|secret|password", re.I)
_SKIP_FILE = re.compile(r"\.tmp$|\.tmp[.-]|\.lock$|^\.gitkeep$", re.I)
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.I)
_STORED = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf", ".epub", ".zip", ".cbz"}
_LOCK = threading.RLock()


class FullBackupError(ValueError):
    """Shown to the user as it is; nothing was changed."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---- names ------------------------------------------------------------------

def _root(area: str) -> Path:
    return DATA_DIR if area == "data" else UPLOAD_DIR


def _in_scope(area: str, first: str, is_file: bool) -> bool:
    if area == "data":
        return first in (DATA_FILES if is_file else DATA_DIRS)
    return is_file and not _SKIP_FILE.search(first)


def _safe_name(name: str) -> bool:
    """A plain relative path of the library: no way out of the folder, no name
    Windows would read as something else."""
    if not name or len(name) > 400 or "\\" in name or ":" in name or name.startswith("/"):
        return False
    parts = name.split("/")
    for p in parts:
        if p in ("", ".", "..") or p != p.rstrip(". ") or _RESERVED.match(p) or re.search(r'[\x00-\x1f<>"|?*]', p):
            return False
    if parts[0] not in ("data", "uploads") or len(parts) < 2:
        return False
    return _in_scope(parts[0], parts[1], len(parts) == 2) and parts[-1].lower() != "secrets.json"


def _files() -> Iterator[tuple[str, Path]]:
    for area in ("data", "uploads"):
        root = _root(area)
        if not root.is_dir():
            continue
        for top in sorted(root.iterdir()):
            if top.is_symlink() or not _in_scope(area, top.name, top.is_file()):
                continue
            if top.is_file():
                yield f"{area}/{top.name}", top
                continue
            for d, dirs, names in os.walk(top):  # does not follow links
                dirs[:] = sorted(x for x in dirs if not (Path(d) / x).is_symlink())
                for n in sorted(names):
                    p = Path(d) / n
                    if not _SKIP_FILE.search(n) and not p.is_symlink():
                        yield f"{area}/{p.relative_to(root).as_posix()}", p


# ---- making a backup --------------------------------------------------------

class _Pipe:
    """What zipfile writes, handed on in pieces."""

    def __init__(self) -> None:
        self.parts: list[bytes] = []

    def write(self, b: Any) -> int:
        self.parts.append(bytes(b))
        return len(b)

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        out = b"".join(self.parts)
        self.parts.clear()
        return out


def _settings_bytes(p: Path) -> bytes:
    d = json.loads(p.read_text(encoding="utf-8"))
    return json.dumps({k: v for k, v in d.items() if not _SECRET.search(k)}, ensure_ascii=False, indent=2).encode()


def _open_retry(p: Path):  # type: ignore[no-untyped-def]
    for i in range(20):
        try:
            return p.open("rb")
        except PermissionError:  # being replaced this very moment
            if i == 19:
                raise
            time.sleep(0.05)


def stream() -> Iterator[bytes]:
    """The ZIP, piece by piece. The library stays usable meanwhile."""
    pipe = _Pipe()
    listed: dict[str, list[Any]] = {}
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_DEFLATED, allowZip64=True, compresslevel=4) as z:  # type: ignore[arg-type]
        for name, p in _files():
            try:
                small = _settings_bytes(p) if name == "data/settings.json" else None
                f = None if small is not None else _open_retry(p)
            except FileNotFoundError:
                continue  # removed since the list was made
            info = zipfile.ZipInfo(name, time.localtime()[:6])
            info.compress_type = zipfile.ZIP_STORED if p.suffix.lower() in _STORED else zipfile.ZIP_DEFLATED
            h, size = hashlib.sha256(), 0
            with z.open(info, "w", force_zip64=True) as out:
                while True:
                    b = small if small is not None else f.read(CHUNK)  # type: ignore[union-attr]
                    small = b"" if small is not None else None
                    if not b:
                        break
                    h.update(b)
                    size += len(b)
                    out.write(b)
                    yield pipe.take()
            if f is not None:
                f.close()
            listed[name] = [size, h.hexdigest()]
            yield pipe.take()
        manifest = {"format": FORMAT, "version": VERSION, "created_at": _now(), "contains_api_keys": False,
                    "counts": counts(DATA_DIR), "not_included": NOT_INCLUDED, "files": listed}
        z.writestr(MANIFEST, json.dumps(manifest, ensure_ascii=False))
        yield pipe.take()
    yield pipe.take()


def counts(data: Path) -> dict[str, int]:
    def dirs(name: str, inside: str) -> int:
        d = data / name
        return sum(1 for x in d.iterdir() if (x / inside).is_file()) if d.is_dir() else 0
    try:
        manga = len(json.loads((data / "library" / "index.json").read_text(encoding="utf-8")))
    except (OSError, ValueError):
        manga = 0
    return {"manga": manga, "books": dirs("books", "book.json"), "magic": dirs("magic_paste", "session.json")}


def size_now() -> dict[str, Any]:
    n = total = 0
    for _name, p in _files():
        try:
            total += p.stat().st_size
            n += 1
        except OSError:
            pass
    return {"files": n, "bytes": total, "counts": counts(DATA_DIR)}


# ---- checking a backup ------------------------------------------------------

def _stage(area: str = "data") -> Path:
    return _root(area) / STAGE


def upload_path() -> Path:
    d = _stage()
    d.mkdir(parents=True, exist_ok=True)
    return d / f"upload-{uuid.uuid4().hex}.zip"


def free_bytes() -> int:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    return shutil.disk_usage(DATA_DIR).free


def _load_manifest(z: zipfile.ZipFile) -> dict[str, Any]:
    try:
        info = z.getinfo(MANIFEST)
        if info.file_size > 200 * 1024 * 1024:
            raise FullBackupError("This backup's file list is unreasonably large.")
        m = json.loads(z.read(info))
    except KeyError as e:
        raise FullBackupError("This is not a complete MangaVerse backup (its file list is missing).") from e
    except ValueError as e:
        raise FullBackupError(str(e) if isinstance(e, FullBackupError) else "This backup's file list is damaged.") from e
    if not isinstance(m, dict) or m.get("format") != FORMAT or not isinstance(m.get("files"), dict):
        raise FullBackupError("Not a complete MangaVerse backup.")
    if not isinstance(m.get("version"), int) or m["version"] > VERSION:
        raise FullBackupError("This backup was made by a newer MangaVerse version.")
    return m


def _checked_entries(z: zipfile.ZipFile, m: dict[str, Any]) -> list[tuple[zipfile.ZipInfo, int, str]]:
    infos = [i for i in z.infolist() if i.filename != MANIFEST]
    if len(infos) > MAX_FILES:
        raise FullBackupError("This backup holds too many files.")
    listed, seen, out = m["files"], set(), []
    for i in infos:
        low = i.filename.lower()
        if not _safe_name(i.filename) or low in seen or (i.external_attr >> 16) & 0o170000 == 0o120000 or i.flag_bits & 1:
            raise FullBackupError(f"This backup contains a file that does not belong in it ({i.filename[:80]!r}). Nothing was changed.")
        seen.add(low)
        want = listed.get(i.filename)
        if not (isinstance(want, list) and len(want) == 2 and isinstance(want[0], int) and want[0] == i.file_size):
            raise FullBackupError(f"This backup is damaged: {i.filename[:80]!r} is not as listed. Nothing was changed.")
        out.append((i, want[0], str(want[1])))
    if len(out) != len(listed):
        raise FullBackupError("This backup is incomplete: files are missing from it. Nothing was changed.")
    return out


def _copy_checked(z: zipfile.ZipFile, info: zipfile.ZipInfo, size: int, sha: str, dst: Path | None) -> None:
    h, got = hashlib.sha256(), 0
    out = dst.open("wb") if dst else None
    try:
        with z.open(info) as f:
            while b := f.read(CHUNK):
                got += len(b)
                if got > size:
                    break
                h.update(b)
                if out:
                    out.write(b)
    finally:
        if out:
            out.close()
    if got != size or h.hexdigest() != sha:
        raise FullBackupError(f"This backup is damaged: {info.filename[:80]!r} does not match its checksum. Nothing was changed.")


def _index_of(z: zipfile.ZipFile) -> dict[str, Any]:
    try:
        d = json.loads(z.read("data/library/index.json"))
    except KeyError:
        return {}
    except ValueError as e:
        raise FullBackupError("This backup's library list is damaged. Nothing was changed.") from e
    if not isinstance(d, dict) or not all(re.fullmatch(r"[0-9a-f]{32}", k) and isinstance(v, dict)
                                          and v.get("manga_id") == k and isinstance(v.get("title"), str)
                                          and isinstance(v.get("source_type"), str) for k, v in d.items()):
        raise FullBackupError("This backup's library list is not readable by this version. Nothing was changed.")
    return d


def check(path: Path) -> dict[str, Any]:
    """Everything that could be wrong with the file, before it may be used."""
    try:
        with zipfile.ZipFile(path) as z:
            m = _load_manifest(z)
            entries = _checked_entries(z, m)
            _index_of(z)
            total = sum(s for _, s, _ in entries)
            if total + RESERVE > free_bytes():
                raise FullBackupError(f"Not enough free disk space: {(total + RESERVE) / 2**20:.0f} MB is needed. Nothing was changed.")
            for info, size, sha in entries:
                _copy_checked(z, info, size, sha, None)
            books = {"manga": 0, "books": 0, "magic": 0, **{k: v for k, v in (m.get("counts") or {}).items() if isinstance(v, int)}}
    except FullBackupError:
        raise
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError, ValueError) as e:
        raise FullBackupError("This file is damaged or incomplete (for example a download that broke off). Nothing was changed.") from e
    except Exception as e:  # zlib.error and the like
        raise FullBackupError("This file is damaged. Nothing was changed.") from e
    return {"upload": path.stem, "created_at": m.get("created_at"), "files": len(entries), "bytes": total,
            "counts": books, "now": counts(DATA_DIR)}


# ---- unpacking beside the present data --------------------------------------

def _rebase_entry(e: Any, has: set[str], trash: bool = False) -> None:
    """The index keeps full paths. On another computer the folder may be another
    one, and a path in a file from elsewhere must never lead out of the library:
    each is built anew from the file's name alone."""
    mid = str(e.get("manga_id") or "")

    def upload(v: Any) -> str | None:
        name = PureWindowsPath(str(v)).name if v else ""
        return str(UPLOAD_DIR / name) if name and (trash or f"uploads/{name}" in has) else None
    meta = e.get("meta") if isinstance(e.get("meta"), dict) else None
    if "stored_path" in e:
        e["stored_path"] = upload(e["stored_path"])
    if meta and "pdf_path" in meta:
        meta["pdf_path"] = upload(meta["pdf_path"])
    if e.get("cover_path"):
        name = PureWindowsPath(str(e["cover_path"])).name
        e["cover_path"] = str(DATA_DIR / "manga" / mid / name) if trash or f"data/manga/{mid}/{name}" in has else None


def _rebase_trash(rec: dict[str, Any], slot: str) -> None:
    here = {"manga": DATA_DIR / "manga" / slot, "story": DATA_DIR / "story" / slot, "book": DATA_DIR / "books" / slot,
            "progress.json": DATA_DIR / "progress" / f"{slot}.json", "userdata.json": DATA_DIR / "userdata" / f"{slot}.json"}
    moved = {}
    for k, v in (rec.get("moved") or {}).items():
        if k in here:
            moved[k] = str(here[k])
        elif k in ("upload_file", "upload_meta"):
            moved[k] = str(UPLOAD_DIR / PureWindowsPath(str(v)).name)
    rec["moved"], rec["manga_id"] = moved, slot
    if isinstance(rec.get("entry"), dict):
        rec["entry"]["manga_id"] = slot
        _rebase_entry(rec["entry"], set(), trash=True)


def prepare(upload: str) -> dict[str, Any]:
    """Unpack a checked upload beside the data; it is put in place at the next start."""
    if not re.fullmatch(r"upload-[0-9a-f]{32}", upload or ""):
        raise FullBackupError("Choose the backup file again.")
    src = _stage() / f"{upload}.zip"
    with _LOCK:
        if not src.is_file():
            raise FullBackupError("Choose the backup file again.")
        if pending():
            raise FullBackupError("A restore is already waiting for the next start.")
        new = {a: _stage(a) / "new" for a in ("data", "uploads")}
        try:
            for d in new.values():
                shutil.rmtree(d, ignore_errors=True)
                d.mkdir(parents=True)
            with zipfile.ZipFile(src) as z:
                m = _load_manifest(z)
                entries = _checked_entries(z, m)
                has = {i.filename for i, _, _ in entries}
                for info, size, sha in entries:
                    area, rel = info.filename.split("/", 1)
                    dst = new[area] / rel
                    if not is_within(new[area].resolve(), dst.resolve()):
                        raise FullBackupError("This backup contains an unsafe name. Nothing was changed.")
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    _copy_checked(z, info, size, sha, dst)
                index = _index_of(z)
            for e in index.values():
                _rebase_entry(e, has)
            if index:
                (new["data"] / "library" / "index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
            for f in (new["data"] / "_trash").glob("*/entry.json"):
                rec = json.loads(f.read_text(encoding="utf-8"))
                if not re.fullmatch(r"[0-9a-f]{32}", f.parent.name) or not isinstance(rec, dict):
                    raise FullBackupError("This backup's deleted-books list is damaged. Nothing was changed.")
                _rebase_trash(rec, f.parent.name)
                f.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            _write_json(_stage() / "ready.json", {"kind": "restore", "from": m.get("created_at"), "at": _now()})
        except BaseException as e:
            for d in new.values():
                shutil.rmtree(d, ignore_errors=True)
            if isinstance(e, (OSError, zipfile.BadZipFile, ValueError)) and not isinstance(e, FullBackupError):
                raise FullBackupError(f"The backup could not be unpacked ({type(e).__name__}). Nothing was changed.") from e
            raise
        src.unlink(missing_ok=True)
        return {"restart_needed": True}


def cancel() -> None:
    """Forget a waiting restore. The present data was never touched."""
    with _LOCK:
        if (_stage() / "journal.json").exists():
            raise FullBackupError("The restore has already begun.")
        p = pending()
        _remove(_stage() / "ready.json")
        if p and p.get("kind") == "restore":
            for a in ("data", "uploads"):
                shutil.rmtree(_stage(a) / "new", ignore_errors=True)


def drop_uploads(keep: str | None = None) -> None:
    for f in _stage().glob("upload-*.zip") if _stage().is_dir() else ():
        if f.stem != keep:
            f.unlink(missing_ok=True)


def request_undo() -> dict[str, Any]:
    with _LOCK:
        last = last_result()
        if pending():
            raise FullBackupError("A restore is already waiting for the next start.")
        if not last or not last.get("ok") or not _undoable(last):
            raise FullBackupError("There is no earlier library to go back to.")
        _write_json(_stage() / "ready.json", {"kind": "undo", "aside": last["aside"], "at": _now()})
        return {"restart_needed": True}


# ---- state ------------------------------------------------------------------

def _write_json(p: Path, v: Any) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(v, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    with safe_io.file_lock(p):
        safe_io._retry(lambda: os.replace(tmp, p), p)  # noqa: SLF001


def _remove(p: Path) -> None:
    """Delete a state file. Windows refuses while anybody reads it: "Do not
    restore" failed when the page asked for the state at that moment (28 Dec)."""
    with safe_io.file_lock(p):
        safe_io._retry(lambda: p.unlink(missing_ok=True), p)  # noqa: SLF001


def _read_json(p: Path) -> dict[str, Any] | None:
    try:
        with safe_io.file_lock(p):
            text = safe_io._retry(lambda: p.read_text(encoding="utf-8"), p)  # noqa: SLF001
        d = json.loads(text)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def pending() -> dict[str, Any] | None:
    return _read_json(_stage() / "ready.json")


def last_result() -> dict[str, Any] | None:
    return _read_json(_stage() / "result.json")


def _undoable(last: dict[str, Any]) -> bool:
    name = str(last.get("aside") or "")
    return bool(re.fullmatch(re.escape(ASIDE) + r"[0-9-]+", name)) and (DATA_DIR / name).is_dir()


def status() -> dict[str, Any]:
    last = last_result()
    p = pending()
    return {"pending": p and p.get("kind"), "last": last and {k: last.get(k) for k in ("ok", "kind", "at", "error")},
            "can_undo": bool(last and last.get("ok") and not p and _undoable(last)),
            "aside": str(DATA_DIR / last["aside"]) if last and _undoable(last) else None}


# ---- at the next start ------------------------------------------------------

def _move(src: Path, dst: Path) -> None:
    for i in range(40):
        try:
            dst.parent.mkdir(parents=True, exist_ok=True)
            os.rename(src, dst)
            return
        except PermissionError:  # a virus scanner or a preview still has it open
            if i == 39:
                raise
            time.sleep(0.1)


def _roll_back(moves: list[list[str]]) -> None:
    """Undo whatever part of the moves has happened (each is all or nothing)."""
    for src, dst in reversed(moves):
        if Path(dst).exists() and not Path(src).exists():
            _move(Path(dst), Path(src))


def _here(area: str) -> list[Path]:
    r = _root(area)
    return [p for p in sorted(r.iterdir()) if _in_scope(area, p.name, p.is_file())] if r.is_dir() else []


def _keep_device_settings(new_data: Path) -> None:
    """Consent and switches stay as they are on this computer."""
    mine, theirs = _read_json(DATA_DIR / "settings.json") or {}, _read_json(new_data / "settings.json")
    if theirs is None:
        return
    for k in _DEVICE_SETTINGS:
        theirs.pop(k, None)
        if k in mine:
            theirs[k] = mine[k]
    _write_json(new_data / "settings.json", theirs)


def apply_pending() -> dict[str, Any] | None:
    """Called once, before any service opens the data. Never raises: whatever
    happens, the app starts with a whole library, the old one or the new one."""
    stage = _stage()
    if not stage.is_dir():
        return None
    journal = stage / "journal.json"
    try:
        half = _read_json(journal)
        if half:
            _roll_back(half.get("moves") or [])
            journal.unlink()
            return _finish({"ok": False, "kind": half.get("kind"),
                            "error": "The restore was interrupted, so your earlier library was put back."}, half)
        ready = pending()
        if not ready:
            return None
        undo = ready.get("kind") == "undo"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        aside = ASIDE + stamp
        n = 1
        while any((_root(a) / aside).exists() for a in ("data", "uploads")):  # twice in one second
            n += 1
            aside = f"{ASIDE}{stamp}-{n}"
        if undo and not _undoable(ready):
            return _finish({"ok": False, "kind": "undo", "error": "The earlier library is no longer there."}, ready)
        new = {a: _root(a) / ready["aside"] if undo else _stage(a) / "new" for a in ("data", "uploads")}
        if not new["data"].is_dir():
            return _finish({"ok": False, "kind": ready.get("kind"), "error": "The unpacked backup is no longer there."}, ready)
        if not undo:
            _keep_device_settings(new["data"])
        moves: list[list[str]] = []
        for a in ("data", "uploads"):
            moves += [[str(p), str(_root(a) / aside / p.name)] for p in _here(a)]
        for a in ("data", "uploads"):
            if new[a].is_dir():
                moves += [[str(p), str(_root(a) / p.name)] for p in sorted(new[a].iterdir()) if _in_scope(a, p.name, p.is_file())]
        for a in ("data", "uploads"):
            (_root(a) / aside).mkdir(parents=True, exist_ok=True)
        _write_json(journal, {"kind": ready.get("kind"), "moves": moves, "aside": ready.get("aside")})
        try:
            for src, dst in moves:
                _move(Path(src), Path(dst))
        except Exception as e:  # noqa: BLE001
            logger.error("Restore failed (%s); putting the earlier library back", type(e).__name__)
            _roll_back(moves)
            journal.unlink(missing_ok=True)
            return _finish({"ok": False, "kind": ready.get("kind"),
                            "error": f"The restore failed ({type(e).__name__}), so your earlier library was put back."}, ready)
        out = _finish({"ok": True, "kind": ready.get("kind"), "aside": aside}, ready)
        journal.unlink(missing_ok=True)
        return out
    except Exception as e:  # noqa: BLE001 - a start must not fail here
        logger.error("Restore could not be completed: %s", type(e).__name__)
        return {"ok": False, "error": type(e).__name__}


def _finish(result: dict[str, Any], ready: dict[str, Any]) -> dict[str, Any]:
    stage = _stage()
    prev = last_result()
    if not result["ok"] and prev and prev.get("ok"):
        result.setdefault("aside", prev.get("aside"))
    _write_json(stage / "result.json", {**result, "at": _now()})
    _remove(stage / "ready.json")
    for a in ("data", "uploads"):  # only what was unpacked for this restore, and emptied folders
        if ready.get("kind") != "undo":
            shutil.rmtree(_stage(a) / "new", ignore_errors=True)
        for d in _root(a).glob(ASIDE + "*"):
            if a == "uploads" or d.name != result.get("aside"):
                try:
                    d.rmdir()  # empty ones only
                except OSError:
                    pass
    return result
