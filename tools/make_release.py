"""Makes the two files of a release from the committed source (run by .github/workflows/release.yml):

    python tools/make_release.py <out folder> [commit]

MangaVerseAI-<version>.zip  every file of the commit, plus release-files.json (each file's SHA-256)
update.json                 what the app reads before it offers the version
notes.md                    this version's part of MANGAVERSEAI_CHANGELOG.md
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROM = "2.2.0"  # the oldest version that can take this step by itself; raise it only with a reason in docs/UPDATING.md


def notes(version: str, changelog: str) -> str:
    """The part whose heading ends with "(version)"."""
    m = re.search(rf"^### [^\n]*\({re.escape(version)}\)[^\n]*\n(.*?)(?=^##|\Z)", changelog, re.M | re.S)
    if not m or not m[1].strip():
        raise SystemExit(f"MANGAVERSEAI_CHANGELOG.md has no part for version {version}")
    return m[1].strip() + "\n"


def make(out: Path, commit: str = "HEAD", root: Path = ROOT) -> dict:
    raw = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.eol=lf", "archive", "--format=zip", commit], cwd=root, capture_output=True, check=True).stdout
    src = zipfile.ZipFile(io.BytesIO(raw))
    files = {i.filename: src.read(i) for i in src.infolist() if not i.is_dir()}
    version = re.search(r'^APP_VERSION = "(\d+\.\d+\.\d+)"', files["backend/config.py"].decode("utf-8"), re.M)[1]  # type: ignore[index]
    text = notes(version, files["MANGAVERSEAI_CHANGELOG.md"].decode("utf-8").replace("\r\n", "\n"))
    out.mkdir(parents=True, exist_ok=True)
    name = f"MangaVerseAI-{version}.zip"
    lst = {"version": version, "files": {p: hashlib.sha256(b).hexdigest() for p, b in sorted(files.items())}}
    with zipfile.ZipFile(out / name, "w", zipfile.ZIP_DEFLATED) as z:
        for p, b in [*sorted(files.items()), ("release-files.json", json.dumps(lst, indent=1).encode())]:
            info = zipfile.ZipInfo(f"MangaVerseAI/{p}", (2027, 1, 1, 0, 0, 0))
            info.compress_type, info.external_attr = zipfile.ZIP_DEFLATED, 0o644 << 16
            z.writestr(info, b)
    data = (out / name).read_bytes()
    update = {"version": version, "zip": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data),
              "from_version": FROM, "backup_advised": "**Backup advised**" in text}
    (out / "update.json").write_text(json.dumps(update, indent=1), encoding="utf-8")
    (out / "notes.md").write_text(text + f"\n---\nNew here: download **{name}**, unpack it and double-click `START_MANGAVERSE.cmd`.\n"
                                  "Already installed: Settings → Updates (from 2.2.0 on), or `docs/UPDATING.md`.\n"
                                  f"SHA-256 of the ZIP: `{update['sha256']}`\n", encoding="utf-8")
    return update


if __name__ == "__main__":
    print(json.dumps(make(Path(sys.argv[1]), *sys.argv[2:3]), indent=1))
