"""New versions: looked for, fetched and put in place only when the person says so.

- **Look**: ``releases/latest`` of the public repository on GitHub, after a press of the button, or
  once a day if the person switched that on. Nothing about them or their library is sent.
- **Fetch**: the release's ZIP, kept only if its SHA-256 is the one in the release's ``update.json``
  and every file in it is the one its own list names.
- **Put in place**: by the launcher, before the app starts (``--before-start``). The present program
  files are copied first. The library, settings, keys and models are not program files and are never
  written here; the small files of the library (not pages, sound or keys) are copied as well.
- **Back**: a new version that does not start is taken back by the launcher; the person can take one
  back too. Interrupted half-way: the next start restores the version before.

What the checksums prove: that the file arrived as it was published. That it was published by the
maintainer rests on HTTPS and on the maintainer's GitHub account; there is no separate signature.

Only the standard library and config.py are used: it must work when a package is broken."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sys
import threading
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any, Callable

from .config import APP_VERSION, DATA_DIR, LOG_DIR, PROJECT_ROOT

logger = logging.getLogger("mangaverse.updater")
SOURCE = "https://api.github.com/repos/anmolsaini7878-cloud/MangaVerseAI/releases/latest"
HOSTS = ("github.com", "api.github.com")
LIST = "release-files.json"  # in the ZIP: {"version", "files": {path: sha256}}
DIR: Path = LOG_DIR.parent / "updates"
MAX_BYTES = 200_000_000
# Never part of a program version, whatever a list says.
NOT_OURS = ("data", "uploads", "logs", "models", "library", "backups", "updates", ".venv", ".git", "frontend/node_modules", "frontend/dist")
AGAIN = 10  # exit code: the launcher starts anew, because its own files may have changed
DAY = 24 * 3600


class UpdateError(Exception):
    """Could not be done; the text says what to do. Nothing was changed."""


def number(v: str) -> tuple[int, ...]:
    m = re.fullmatch(r"v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})", str(v).strip())
    if not m:
        raise UpdateError(f"The release has no usable version number ({str(v)[:40]!r}).")
    return tuple(int(x) for x in m.groups())


def _source() -> str:
    """Tests may name a server on this same computer, nothing else."""
    test = os.environ.get("MANGAVERSE_UPDATE_SOURCE", "")
    return test if re.match(r"http://127\.0\.0\.1:\d+/", test) else SOURCE


def _allowed(url: str) -> bool:
    if _source() != SOURCE:
        return url.startswith(_source().split("/", 3)[0] + "//" + _source().split("/", 3)[2] + "/")
    return url.startswith("https://") and url.split("/")[2] in HOSTS


# ---- what is remembered --------------------------------------------------------
def _read(name: str) -> dict[str, Any]:
    try:
        v = json.loads((DIR / name).read_text(encoding="utf-8"))
        return v if isinstance(v, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(name: str, v: dict[str, Any]) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    tmp = DIR / f"{name}.{os.getpid()}.tmp"
    tmp.write_text(json.dumps(v, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, DIR / name)


def _newer(v: Any) -> bool:
    try:
        return number(v) > number(APP_VERSION)
    except UpdateError:  # (a damaged note is no version)
        return False


def is_clone() -> bool:
    return (PROJECT_ROOT / ".git").exists()


_lock = threading.Lock()
_job: dict[str, Any] = {"state": "idle", "bytes_done": 0, "bytes_total": 0, "error": None}
_stop = threading.Event()


def _set(**k: Any) -> None:
    with _lock:
        _job.update(k)


def status() -> dict[str, Any]:
    found, ready, last = _read("found.json"), _read("ready.json"), _read("last.json")
    newer = _newer(found.get("version"))
    undo = _read("journal.json")
    with _lock:
        job = dict(_job)
    return {
        "version": APP_VERSION, "clone": is_clone(), "daily": bool(_read("choice.json").get("daily")),
        "looked_at": found.get("looked_at"), "look_error": found.get("error"),
        "newer": {k: found.get(k) for k in ("version", "notes", "page", "size", "backup_advised", "installable", "why_not")} if newer else None,
        "ready": ready.get("version") if _newer(ready.get("version")) else None,
        "can_go_back_to": undo.get("from") if undo.get("phase") == "done" and undo.get("to") == APP_VERSION else None,
        "going_back": (DIR / "undo-asked").exists(), "last": last or None, "job": job, "copies": str(DIR),
    }


# ---- looking --------------------------------------------------------------------
def _get(url: str, limit: int = 2_000_000) -> bytes:
    if not _allowed(url):
        raise UpdateError("The release points to an address that is not on GitHub. Nothing was fetched.")
    req = urllib.request.Request(url, headers={"User-Agent": "MangaVerseAI-updates/1.0", "Accept": "application/vnd.github+json, application/octet-stream;q=0.9, */*;q=0.5"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310 - checked above
            data = r.read(limit + 1)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("No release was found on GitHub.") from e
        if e.code in (403, 429):
            raise UpdateError("GitHub does not answer this connection for now (too many questions). Try again in an hour.") from e
        raise UpdateError(f"GitHub answered with an error ({e.code}). Try again later.") from e
    except OSError as e:
        raise UpdateError("GitHub could not be reached. Without internet the app goes on working as it is; look again later.") from e
    if len(data) > limit:
        raise UpdateError("The answer from GitHub is far too large. Nothing was kept.")
    return data


def _json(url: str) -> dict[str, Any]:
    try:
        v = json.loads(_get(url))
    except ValueError as e:
        raise UpdateError("The answer from GitHub could not be read.") from e
    if not isinstance(v, dict):
        raise UpdateError("The answer from GitHub could not be read.")
    return v


def check() -> dict[str, Any]:
    """Ask GitHub for the newest release. A failure keeps what was known before."""
    try:
        r = _json(_source())
        version = ".".join(map(str, number(r.get("tag_name") or "")))
        found: dict[str, Any] = {"version": version, "notes": str(r.get("body") or "")[:20_000], "page": str(r.get("html_url") or ""),
                                 "installable": False, "why_not": "", "looked_at": time.time(), "error": None}
        if not _allowed(found["page"]):
            found["page"] = ""
        assets = {a.get("name"): a for a in r.get("assets") or [] if isinstance(a, dict)}
        if _newer(version):
            if "update.json" not in assets:
                found["why_not"] = "This release has no package for the app. Get it by hand from its page."
            else:
                u = _json(str(assets["update.json"].get("browser_download_url") or ""))
                pack = assets.get(u.get("zip"))
                if u.get("version") != version or not pack or not re.fullmatch(r"[0-9a-f]{64}", str(u.get("sha256"))):
                    found["why_not"] = "The package of this release is not complete. Get it by hand from its page, or look again later."
                elif number(APP_VERSION) < number(u.get("from_version") or "0.0.0"):
                    found["why_not"] = f"This step is too large: update by hand first to {u['from_version']}, see docs/UPDATING.md."
                else:
                    found.update(installable=True, size=int(u.get("size") or 0), sha256=u["sha256"], url=str(pack.get("browser_download_url") or ""),
                                 backup_advised=bool(u.get("backup_advised")))
        _write("found.json", found)
    except UpdateError as e:
        _write("found.json", {**_read("found.json"), "error": str(e), "tried_at": time.time()})
    return status()


def look_if_daily() -> None:
    """Once a day, only for a person who switched it on."""
    f = _read("found.json")
    if _read("choice.json").get("daily") and time.time() - max(f.get("looked_at") or 0, f.get("tried_at") or 0) > DAY:
        threading.Thread(target=check, name="updates", daemon=True).start()


def set_daily(on: bool) -> dict[str, Any]:
    _write("choice.json", {"daily": bool(on)})
    return status()


# ---- fetching --------------------------------------------------------------------
def _sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _ours(path: str) -> bool:
    """A plain relative path that can belong to the program."""
    p = PurePosixPath(path)
    if not path or "\\" in path or ":" in path or path != str(p) or p.is_absolute() or any(x in ("..", ".") or x != x.rstrip(" .") for x in p.parts):
        return False
    low = path.lower()
    return not any(low == n or low.startswith(n + "/") for n in NOT_OURS) and not (low.startswith(".env") and low != ".env.example")


def unpack(pack: Path, version: str, to: Path) -> dict[str, str]:
    """The files of a package in ``to``, each compared with the package's own list."""
    shutil.rmtree(to, ignore_errors=True)
    try:
        with zipfile.ZipFile(pack) as z:
            names = [i for i in z.infolist() if not i.is_dir()]
            tops = {i.filename.split("/", 1)[0] for i in names}
            if len(tops) != 1 or sum(i.file_size for i in names) > 3 * MAX_BYTES:
                raise UpdateError("This is not a package of MangaVerse AI.")
            top = tops.pop() + "/"
            inside = {i.filename[len(top):]: i for i in names}
            if LIST not in inside:
                raise UpdateError("This ZIP has no list of its files (the \"Source code\" ZIP of GitHub has none). Use the file MangaVerseAI-….zip of the release.")
            lst = json.loads(z.read(inside.pop(LIST)))
            files = lst["files"]
            if lst.get("version") != version and version:
                raise UpdateError("The package holds another version than it says.")
            if set(files) != set(inside) or not all(map(_ours, files)) or not {"backend/main.py", "backend/config.py", "RUN_MANGAVERSE.ps1"} <= set(files):
                raise UpdateError("The package does not hold what its list says. It was not used.")
            for path, info in inside.items():
                f = to / path
                f.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as a, open(f, "wb") as b:
                    shutil.copyfileobj(a, b, 1 << 20)
                if _sha(f) != files[path]:
                    raise UpdateError(f"{path} did not arrive unchanged. The package was not used.")
        (to / LIST).write_text(json.dumps(lst), encoding="utf-8")
        return {"version": str(lst["version"]), **{"n": str(len(files))}}
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError, AttributeError, NotImplementedError, EOFError) as e:
        raise UpdateError("The package is damaged. It was not used.") from e


def fetch(moved: Callable[[int], None], stop: Callable[[], bool]) -> str:
    """The found version, checked and waiting for the next start."""
    from . import parts  # its download goes on where it broke off

    if is_clone():
        raise UpdateError("This is a Git clone: close the app and use  git pull --ff-only  instead.")
    f = _read("found.json")
    if not f.get("installable") or not _newer(f.get("version")):
        raise UpdateError("There is no newer version to install.")
    if not _allowed(f["url"]) or not 0 < f["size"] <= MAX_BYTES:
        raise UpdateError("The release points to an address or a file that is not expected. Nothing was fetched.")
    need = f["size"] * 8 + 100_000_000
    DIR.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(DIR).free < need:
        raise UpdateError(f"There is not enough room on the disk: about {need // 1_000_000} MB are needed.")
    part = DIR / f"{f['version']}-{f['sha256'][:12]}.part"
    try:
        parts.download(f["url"], part, moved, stop)
    except parts.PartError as e:
        raise UpdateError(str(e)) from e
    if _sha(part) != f["sha256"]:
        part.unlink(missing_ok=True)
        raise UpdateError("The package did not arrive unchanged and was not kept. Try again; if it happens again, please report it.")
    unpack(part, f["version"], DIR / "new")
    part.unlink(missing_ok=True)
    (DIR / "undo-asked").unlink(missing_ok=True)
    _write("ready.json", {"version": f["version"]})
    return str(f["version"])


def start_fetch() -> dict[str, Any]:
    with _lock:
        if _job["state"] == "running":
            return dict(_job)
        _job.update(state="running", bytes_done=0, bytes_total=int(_read("found.json").get("size") or 0), error=None)
    _stop.clear()

    def moved(n: int) -> None:
        with _lock:
            _job["bytes_done"] = max(0, _job["bytes_done"] + n)

    def work() -> None:
        try:
            fetch(moved, _stop.is_set)
            _set(state="done")
        except UpdateError as e:
            _set(state="error", error=str(e))
        except Exception as e:  # noqa: BLE001 - it must never look as if it were still working
            if type(e).__name__ == "Stopped":
                _set(state="stopped")
                return
            logger.exception("Fetching the update failed")
            _set(state="error", error=f"{type(e).__name__}: {e}")

    threading.Thread(target=work, name="update", daemon=True).start()
    return dict(_job)


def cancel() -> dict[str, Any]:
    """Stops a download, or forgets what waits for the next start."""
    _stop.set()
    if _job["state"] != "running":
        (DIR / "ready.json").unlink(missing_ok=True)
        (DIR / "undo-asked").unlink(missing_ok=True)
        shutil.rmtree(DIR / "new", ignore_errors=True)
        _set(state="idle", error=None)
    return status()


def ask_back() -> dict[str, Any]:
    """The version before, at the next start."""
    if not status()["can_go_back_to"]:
        raise UpdateError("There is no earlier version to go back to.")
    (DIR / "undo-asked").write_text("", encoding="utf-8")
    return status()


# ---- putting in place (the app is not running) -------------------------------------
def _put(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".mvnew")
    shutil.copyfile(src, tmp)
    for n in range(20):  # a virus scanner can hold a new file for a moment
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:
            if n == 19:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.25)


def _listed(folder: Path) -> dict[str, str]:
    try:
        v = json.loads((folder / LIST).read_text(encoding="utf-8"))["files"]
        return {k: h for k, h in v.items() if _ours(k)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _keep_small_data(to: Path) -> None:
    """Places, notes, settings, texts: what a person wrote. Not pages, sound or keys."""
    with zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED) as z:
        for root, dirs, names in os.walk(DATA_DIR):
            dirs[:] = [d for d in dirs if d not in ("audio", "tts_cache", "logs", "updates")]
            for n in names:
                f = Path(root) / n
                if n != "secrets.json" and f.suffix in (".json", ".jsonl", ".txt") and f.stat().st_size < 30_000_000:
                    z.write(f, f.relative_to(DATA_DIR).as_posix())


def _restore(j: dict[str, Any]) -> None:
    old = DIR / j["kept"]
    for path in j["replaced"]:
        if _ours(path) and (old / path).is_file():
            _put(old / path, PROJECT_ROOT / path)
    for path in j["added"]:
        if _ours(path):
            (PROJECT_ROOT / path).unlink(missing_ok=True)
    if (old / LIST).is_file():
        _put(old / LIST, PROJECT_ROOT / LIST)
    else:
        (PROJECT_ROOT / LIST).unlink(missing_ok=True)


def apply() -> str:
    """The waiting version in place of this one. All or nothing."""
    new = DIR / "new"
    version = _read("ready.json").get("version")
    files = _listed(new)
    if not files or not _newer(version):
        raise UpdateError("No checked version is waiting.")
    for path, sha in files.items():  # (looked at again: it may have waited for weeks)
        if not (new / path).is_file() or _sha(new / path) != sha:
            raise UpdateError("The waiting version was changed or is not complete. Fetch it again.")
    gone = [p for p in _listed(PROJECT_ROOT) if p not in files and (PROJECT_ROOT / p).is_file()]
    change = [p for p, sha in files.items() if not (PROJECT_ROOT / p).is_file() or _sha(PROJECT_ROOT / p) != sha]
    there = [p for p in change if (PROJECT_ROOT / p).is_file()] + gone
    kept = f"before-{version}"
    shutil.rmtree(DIR / kept, ignore_errors=True)
    for p in there:
        f = DIR / kept / p
        f.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PROJECT_ROOT / p, f)
    (DIR / kept).mkdir(parents=True, exist_ok=True)
    if (PROJECT_ROOT / LIST).is_file():
        shutil.copyfile(PROJECT_ROOT / LIST, DIR / kept / LIST)
    _keep_small_data(DIR / f"data-before-{version}.zip")
    j = {"phase": "working", "from": APP_VERSION, "to": version, "kept": kept, "replaced": there,
         "added": [p for p in change if not (PROJECT_ROOT / p).is_file()], "at": time.time()}
    _write("journal.json", j)
    try:
        for p in sorted(change, key=lambda p: p == "backend/updater.py"):
            _put(new / p, PROJECT_ROOT / p)
        for p in gone:
            (PROJECT_ROOT / p).unlink()
        _put(new / LIST, PROJECT_ROOT / LIST)
    except OSError as e:
        _restore(j)
        (DIR / "journal.json").unlink(missing_ok=True)
        raise UpdateError(f"A program file could not be replaced ({e}). The version before is in place again. Close programs that use the folder and start again.") from e
    _write("journal.json", {**j, "phase": "trial"})
    (DIR / "ready.json").unlink(missing_ok=True)
    shutil.rmtree(new, ignore_errors=True)
    _write("last.json", {"what": "updated", "from": APP_VERSION, "to": version, "at": time.time()})
    for kind in ("before-*", "data-before-*.zip"):  # the three newest copies stay
        for f in sorted(DIR.glob(kind), key=lambda f: f.stat().st_mtime)[:-3]:
            shutil.rmtree(f, ignore_errors=True) if f.is_dir() else f.unlink(missing_ok=True)
    return str(version)


def back(why: str) -> str | None:
    """The version before, in place again; None when there is none."""
    j = _read("journal.json")
    if not j.get("kept") or not (DIR / j["kept"]).is_dir():
        return None
    _restore(j)
    (DIR / "journal.json").unlink(missing_ok=True)
    (DIR / "undo-asked").unlink(missing_ok=True)
    _write("last.json", {"what": "went back", "from": j["to"], "to": j["from"], "why": why, "at": time.time()})
    return str(j["from"])


def main(argv: list[str]) -> int:
    for s in (sys.stdout, sys.stderr):
        if hasattr(s, "reconfigure"):
            s.reconfigure(encoding="utf-8", errors="replace")
    try:
        if "--started" in argv:  # the app runs: the new version stays
            j = _read("journal.json")
            if j.get("phase") == "trial":
                _write("journal.json", {**j, "phase": "done"})
            return 0
        if "--failed" in argv:  # the app does not run: only a version on trial is taken back
            j = _read("journal.json")
            if j.get("phase") == "trial" and back("it did not start"):
                print(f"Version {j['to']} did not start. Version {j['from']} is in place again; your library was not changed.")
                return AGAIN
            return 0
        if "--undo" in argv:
            v = back("you asked for it")
            print(f"Version {v} is in place again." if v else "There is no earlier version to go back to.")
            return 0 if v else 1
        if "--from-file" in argv:
            if is_clone():
                raise UpdateError("This is a Git clone: use  git pull --ff-only  instead.")
            got = unpack(Path(argv[argv.index("--from-file") + 1]), "", DIR / "new")
            if not _newer(got["version"]):
                raise UpdateError(f"Version {got['version']} is not newer than this one ({APP_VERSION}).")
            _write("ready.json", {"version": got["version"]})
        # --before-start
        if _read("journal.json").get("phase") == "working":
            v = back("the update was interrupted")
            print(f"An update was interrupted. Version {v} is in place again; your library was not changed.")
            return AGAIN
        if (DIR / "undo-asked").exists():
            v = back("you asked for it")
            (DIR / "undo-asked").unlink(missing_ok=True)
            if v:
                print(f"Version {v} is in place again, as you asked.")
                return AGAIN
        if _read("ready.json") and not is_clone():
            print(f"Version {apply()} is being put in place. Your library and settings are not touched.")
            return AGAIN
        return 0
    except (UpdateError, OSError) as e:
        for n in ("ready.json", "undo-asked"):  # never the same trouble at every start
            (DIR / n).unlink(missing_ok=True)
        if DIR.is_dir():
            _write("last.json", {"what": "not updated", "why": str(e), "at": time.time()})
        print(f"The update was not put in place: {e}", file=sys.stderr)
        return 1 if "--from-file" in argv else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
