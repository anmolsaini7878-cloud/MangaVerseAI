"""Fetches the models of the line reader (``backend/line_ocr.py``) on request:

    python -m backend.get_ocr_models          says what comes from where, then asks
    python -m backend.get_ocr_models --yes    without asking

They are other people's work and not part of this program's source. Every file is
taken from one fixed revision and kept only if it is byte for byte the one that
was measured. Nothing of yours is sent. The app never starts this by itself: backend/parts.py
calls it after a yes in the launcher or a press of the button in Settings. Without
the models Tesseract reads the pages. An existing folder is never written over.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Callable

HOST = "https://huggingface.co"
MANGA = ("Kellenok/PP-OCRv6_manga", "d65838996a00ef6b1c73ca3a700d7a8c5fbbef8a")
HINDI = ("PaddlePaddle/devanagari_PP-OCRv5_mobile_rec_onnx", "251aec19e36739540d35e2cc943f6aa7503b98e5")
KOREAN = ("Beeam9/korean-ppocrv6-small-rec", "d47e7e9279e7e403b66f61106b2b828e17255b43")
PRINT = ("loay/pg-ocr-devanagari-v1", "a279f8dfb37fc5d63279c1fdd5517e296f079e84")


def _dict_file(raw: bytes) -> bytes:
    return raw.removesuffix(b"\n")


def _yml(raw: bytes) -> bytes:
    """The character list of a PP-OCR ``inference.yml`` (no YAML package needed)."""
    out: list[str] = []
    for line in raw.decode("utf-8").replace("\r\n", "\n").split("character_dict:", 1)[1].split("\n")[1:]:
        m = re.match(r"\s*- (.*)$", line)
        if not m:
            break
        v = m[1]
        out.append(v[1:-1].replace("''", "'") if v[:1] == "'" else json.loads(v) if v[:1] == '"' else v)
    return "\n".join(out).encode("utf-8")


def _vocab(raw: bytes) -> bytes:
    lists = [v for v in json.loads(raw).values() if isinstance(v, list)]
    return "\n".join(max(lists, key=len)).encode("utf-8")


# our name: (where from, file there, SHA-256 of what is kept, how the list is taken out)
FILES: dict[str, tuple[tuple[str, str], str, str, Callable[[bytes], bytes] | None]] = {
    "find.onnx": (MANGA, "det/manga_det.onnx", "97c434ae8deaad83513fb132b605d5085a3af8ffac2cb15e2aa096815c206172", None),
    "cjk.onnx": (MANGA, "rec/manga_rec.onnx", "5288bd221a9a047c6b7d1ff56bb98de8c875fb613df98ebe8754946448bda540", None),
    "cjk.txt": (MANGA, "ppocrv6_dict.txt", "4f84bbb91133748e9423aa4f4429605a7f5205d57f12a663de3a4393bf06d853", _dict_file),
    "korean6.onnx": (KOREAN, "model.onnx", "22727987388a77f450b1cef20bea435f427d3aca63ed5b52c9fe2687b077e941", None),
    "korean6.txt": (KOREAN, "inference.yml", "a7872c929cd25cf615cdfea08579cf800db1943900fe683468df4dcff6f848bb", _yml),
    "devanagari.onnx": (HINDI, "inference.onnx", "cb789212ce96c69d3e74728ae4309d179281d68cb3945d0616b67cafab41c986", None),
    "devanagari.txt": (HINDI, "inference.yml", "c66d17ef6ced6fbfb4413810e75f0f788cfde37d4192bd17af7923fa190066c8", _yml),
    "devanagari_print.onnx": (PRINT, "model_int8.onnx", "69eade7ba2ba6125d2a1bee146fc66a6d290a7f7325442d3f892e5cb8366724e", None),
    "devanagari_print.txt": (PRINT, "vocab.json", "b0ed824adca4d34b6a0dcd3f9454b4b5281fcf15e7d9d167b7e90c3cd2805bbb", _vocab),
}
NOTES = {
    MANGA: "PP-OCRv6 manga text finder and reader; Apache-2.0. Tuned by its author on the Manga109-s research "
           "dataset: check that dataset's terms before commercial use or passing the files on.",
    KOREAN: "Korean reader; Apache-2.0 as its author states, training data not listed.",
    HINDI: "Hindi reader by PaddlePaddle; Apache-2.0.",
    PRINT: "Hindi reader for print; Apache-2.0 as its author states, training data not listed.",
}
SOURCE_KEYS = {"find.onnx": "find", "cjk.onnx": "cjk", "korean6.onnx": "korean", "devanagari.onnx": "devanagari",
               "devanagari_print.onnx": "devanagari_print"}


def _download(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=60) as r:  # noqa: S310 - fixed https addresses above
        return r.read()


def fetch(target: Path, get: Callable[[str], bytes] = _download, say: Callable[[str], None] = print) -> Path:
    """All files, or none: the folder appears only when every one is right."""
    if target.exists():
        raise SystemExit(f"{target} is there already and is left alone. Move it away first to fetch the models again.")
    target.parent.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="line_ocr_", dir=target.parent))
    try:
        source: dict[str, dict[str, str]] = {}
        for name, ((repo, rev), path, want, take) in FILES.items():
            raw = get(f"{HOST}/{repo}/resolve/{rev}/{path}")
            data = take(raw) if take else raw
            if hashlib.sha256(data).hexdigest() != want:
                raise SystemExit(f"{path} of {repo} is not the file that was measured. Nothing was installed.")
            (work / name).write_bytes(data)
            say(f"  {name}: {len(data):,} bytes, right")
            if name in SOURCE_KEYS:
                source[SOURCE_KEYS[name]] = {"name": repo.split("/")[1], "file": path, "repo": repo, "revision": rev,
                                             "licence": "Apache-2.0", "note": NOTES[repo, rev]}
        (work / "SHA256SUMS").write_text("".join(f"{v[2]} *{k}\n" for k, v in FILES.items()), encoding="utf-8", newline="\n")
        (work / "SOURCE.json").write_text(json.dumps(source, indent=1), encoding="utf-8", newline="\n")
        work.rename(target)
    finally:
        shutil.rmtree(work, ignore_errors=True)  # only the folder made above, and only if it was not finished
    return target


def main() -> None:
    from .line_ocr import MODEL_DIR

    print(f"About 72 MB from {HOST} into {MODEL_DIR}:")
    for (repo, rev), note in NOTES.items():
        print(f"- {repo} ({rev[:8]}): {note}")
    if MODEL_DIR.exists():
        raise SystemExit(f"{MODEL_DIR} is there already and is left alone.")
    if "--yes" not in sys.argv[1:] and input("Fetch them now? (y/N) ").strip().lower() not in {"y", "yes"}:
        raise SystemExit("Nothing was fetched.")
    fetch(MODEL_DIR)
    print("Done. Start MangaVerseAI again.")


if __name__ == "__main__":
    main()
