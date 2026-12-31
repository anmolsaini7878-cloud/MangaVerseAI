"""Safe local storage for uploaded PDFs.

- Everything is stored inside the upload folder of the person's own data folder.
- Stored filenames are server-generated UUIDs; the original filename is only
  kept as inert metadata in a sidecar JSON file.
- Path traversal, absolute paths, drive letters, symlinks escaping the upload
  root, and weird extensions are rejected.
- Nothing is deleted or overwritten outside the upload root; user data is
  preserved. We never write outside the data folder.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

from .config import MAX_UPLOAD_BYTES, PDF_MAGIC, UPLOAD_DIR, is_within

# Stored ids are lowercase hex UUIDs (no separators). Reject anything else.
_DOC_ID_RE = re.compile(r"^[a-f0-9]{32}$")

# Safe extension check for original filename (we only accept PDFs).
_PDF_EXT_RE = re.compile(r"\.pdf$", re.IGNORECASE)


class StorageError(Exception):
    """Raised for unsafe paths or invalid storage operations."""


@dataclass
class StoredDocument:
    doc_id: str
    stored_path: Path
    original_filename: str
    size_bytes: int
    meta_path: Path


def sanitize_original_filename(name: str | None) -> str:
    """Return a safe display name. Never used as a filesystem path."""
    if not name:
        return "document.pdf"
    # Strip any directory components (both separators) and null bytes.
    name = name.replace("\x00", "").replace("\\", "/").split("/")[-1].strip()
    # Drop control chars.
    name = "".join(ch for ch in name if ord(ch) >= 32)
    if not name:
        name = "document.pdf"
    # Limit length.
    if len(name) > 255:
        name = name[:255]
    return name


def looks_like_pdf_name(name: str) -> bool:
    return bool(_PDF_EXT_RE.search(sanitize_original_filename(name)))


def has_pdf_magic(data: bytes) -> bool:
    """PDF header must appear in the first 1024 bytes (per PDF spec, junk may precede)."""
    return PDF_MAGIC in data[:1024]


def is_valid_doc_id(doc_id: str) -> bool:
    return bool(_DOC_ID_RE.match(doc_id or ""))


def upload_root() -> Path:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    return UPLOAD_DIR.resolve()


def resolve_within_uploads(rel: str) -> Path:
    """Resolve `rel` inside the upload root; reject escaping paths."""
    root = upload_root()
    # Reject absolute paths / drive letters / UNC before joining.
    candidate = (root / rel).resolve()
    if not is_within(root, candidate):
        raise StorageError(f"Path escapes upload root: {rel!r}")
    return candidate


def stored_pdf_path(doc_id: str) -> Path:
    if not is_valid_doc_id(doc_id):
        raise StorageError(f"Invalid document id: {doc_id!r}")
    root = upload_root()
    candidate = (root / f"{doc_id}.pdf").resolve()
    if not is_within(root, candidate):
        raise StorageError("Resolved path escapes upload root")
    # Reject symlink trickery: the real file must still live in the root.
    if candidate.is_symlink():
        raise StorageError("Symlinked uploads are not allowed")
    return candidate


def stored_meta_path(doc_id: str) -> Path:
    if not is_valid_doc_id(doc_id):
        raise StorageError(f"Invalid document id: {doc_id!r}")
    root = upload_root()
    return (root / f"{doc_id}.json").resolve()


def store_pdf(original_filename: str | None, data: bytes) -> StoredDocument:
    """Validate + persist a PDF. Returns a StoredDocument. Raises StorageError."""
    safe_name = sanitize_original_filename(original_filename)
    if not looks_like_pdf_name(safe_name):
        raise StorageError("Only .pdf files are accepted")
    if not data:
        raise StorageError("Empty file")
    if len(data) > MAX_UPLOAD_BYTES:
        raise StorageError(f"File exceeds maximum size of {MAX_UPLOAD_BYTES} bytes")
    if not has_pdf_magic(data):
        raise StorageError("Not a PDF: missing %PDF- header")

    doc_id = uuid.uuid4().hex
    root = upload_root()
    pdf_path = (root / f"{doc_id}.pdf").resolve()
    meta_path = (root / f"{doc_id}.json").resolve()
    if not is_within(root, pdf_path) or not is_within(root, meta_path):
        raise StorageError("Resolved path escapes upload root")

    # Write to a temp name inside the root, then atomically move into place.
    tmp_path = (root / f".{doc_id}.pdf.tmp").resolve()
    try:
        tmp_path.write_bytes(data)
        tmp_path.replace(pdf_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass

    meta = {
        "doc_id": doc_id,
        "original_filename": safe_name,
        "size_bytes": len(data),
        "stored_name": pdf_path.name,
    }
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    return StoredDocument(
        doc_id=doc_id,
        stored_path=pdf_path,
        original_filename=safe_name,
        size_bytes=len(data),
        meta_path=meta_path,
    )


def store_pdf_stream(original_filename: str | None, src, limit: int) -> StoredDocument:
    """Like store_pdf, but copies from a file object in 1 MB pieces so a large
    PDF is never held in memory. Raises StorageError (temp file removed)."""
    safe_name = sanitize_original_filename(original_filename)
    if not looks_like_pdf_name(safe_name):
        raise StorageError("Only .pdf files are accepted")
    doc_id = uuid.uuid4().hex
    root = upload_root()
    pdf_path = (root / f"{doc_id}.pdf").resolve()
    meta_path = (root / f"{doc_id}.json").resolve()
    tmp_path = (root / f".{doc_id}.pdf.tmp").resolve()
    if not all(is_within(root, x) for x in (pdf_path, meta_path, tmp_path)):
        raise StorageError("Resolved path escapes upload root")
    size = 0
    head = b""
    try:
        with tmp_path.open("wb") as out:
            while True:
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                if len(head) < 1024:
                    head += chunk[: 1024 - len(head)]
                size += len(chunk)
                if size > limit:
                    raise StorageError(f"File exceeds the import limit of {limit // 2**20} MB")
                out.write(chunk)
        if size == 0:
            raise StorageError("Empty file")
        if not has_pdf_magic(head):
            raise StorageError("Not a PDF: missing %PDF- header")
        tmp_path.replace(pdf_path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
    meta = {"doc_id": doc_id, "original_filename": safe_name, "size_bytes": size, "stored_name": pdf_path.name}
    meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return StoredDocument(doc_id=doc_id, stored_path=pdf_path, original_filename=safe_name,
                          size_bytes=size, meta_path=meta_path)


def get_document(doc_id: str) -> StoredDocument:
    pdf_path = stored_pdf_path(doc_id)
    meta_path = stored_meta_path(doc_id)
    if not pdf_path.is_file():
        raise StorageError(f"Unknown document id: {doc_id}")
    meta = {}
    if meta_path.is_file():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            meta = {}
    return StoredDocument(
        doc_id=doc_id,
        stored_path=pdf_path,
        original_filename=meta.get("original_filename", pdf_path.name),
        size_bytes=meta.get("size_bytes", pdf_path.stat().st_size),
        meta_path=meta_path,
    )
