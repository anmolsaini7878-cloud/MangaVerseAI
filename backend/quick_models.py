"""The app's own OCR models in the whole-number form Tesseract can compute faster
(28 Dec 2026). Tesseract's own tool rewrites the ``tessdata_best`` files that are
already on this computer (``combine_tessdata -c``); nothing is downloaded and
nothing leaves the computer. Measured on this app's pages: the same accuracy,
less time (see docs/OCR_SPEED_28DEC.md).

    python -m backend.quick_models        make them (again) from models/tessdata

``models/tessdata`` stays as it is. The quick copies are used only while they
match it (same files, same sizes), and only to READ a page: which language it
is in is told by the originals. Delete ``models/tessdata_int`` to go back.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

RECORD = "made_from.json"


def folder(source: Path) -> Path:
    return source.parent / (source.name + "_int")


def usable(source: Path) -> Path | None:
    """The quick copies of exactly these models, or None."""
    quick = folder(source)
    try:
        made = json.loads((quick / RECORD).read_text(encoding="utf-8"))
        now = {p.name: p.stat().st_size for p in source.glob("*.traineddata")}
        if not now or now != {k: v["source_size"] for k, v in made.items()}:
            return None
        if any((quick / k).stat().st_size != v["size"] for k, v in made.items()):
            return None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    return quick


def converted(source: Path) -> frozenset[str]:
    """The models that have a (usable) quick copy of their own."""
    quick = usable(source)
    if quick is None:
        return frozenset()
    return frozenset(p.name.removesuffix(".traineddata") for p in source.glob("*.traineddata")
                     if (quick / p.name).stat().st_size != p.stat().st_size)


def make(source: Path, tool: Path) -> Path:
    """Write the quick copies next to ``source``; the folder appears complete or not at all."""
    quick = folder(source)
    if quick.exists():
        raise FileExistsError(f"{quick} exists; move it away first")
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()  # noqa: E731
    with tempfile.TemporaryDirectory(dir=source.parent) as tmp:
        out, record = Path(tmp) / "new", {}
        out.mkdir()
        for f in sorted(source.glob("*.traineddata")):
            shutil.copyfile(f, out / f.name)
            if f.name != "osd.traineddata":  # (page turning only; not a reading model)
                subprocess.run([str(tool), "-c", str(out / f.name)], check=True, capture_output=True, timeout=300)
                if (out / f.name).stat().st_size > 0.6 * f.stat().st_size:
                    shutil.copyfile(f, out / f.name)  # was in that form already
            record[f.name] = {"source_size": f.stat().st_size, "source_sha256": sha(f),
                              "size": (out / f.name).stat().st_size, "sha256": sha(out / f.name)}
        (out / RECORD).write_text(json.dumps(record, indent=1), encoding="utf-8")
        out.rename(quick)
    return quick


if __name__ == "__main__":
    from .config import LOCAL_TESSDATA_DIR, find_tesseract

    exe = find_tesseract()
    if not exe:
        sys.exit("Tesseract was not found.")
    print("made:", make(LOCAL_TESSDATA_DIR, Path(exe).with_name("combine_tessdata.exe" if exe.lower().endswith(".exe") else "combine_tessdata")))
