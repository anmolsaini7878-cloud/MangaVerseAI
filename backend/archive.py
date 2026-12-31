"""Archive processing for CBZ / ZIP / image manga.

Extracts page images from CBZ/ZIP archives and individual image files into a
per-manga pages directory. Path traversal and unsafe archive members are
rejected. Files are stored server-side under `data/manga/<manga_id>/pages/`.
"""
from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from .config import DATA_DIR, is_within
from .library import MANGA_DIR, _manga_dir, _is_valid_manga_id, LibraryError

PAGE_IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}
THUMBNAIL_SIZE = (400, 400)


class ArchiveError(Exception):
    """Raised when an archive cannot be safely processed."""


@dataclass
class PageRef:
    page_number: int  # 1-based
    file_name: str    # original member/file name (display only)
    stored_name: str  # server-side file name (page-NNNN.ext)
    width: int | None
    height: int | None
    size_bytes: int


@dataclass
class ArchiveResult:
    source_type: str  # cbz | zip | images
    pages: list[PageRef]
    cover_path: str | None
    page_count: int


def _natural_sort_key(name: str) -> list[Any]:
    """Sort page names naturally (page-2.jpg before page-10.jpg)."""
    import re

    parts = re.split(r"(\d+)", name)
    return [int(p) if p.isdigit() else p.lower() for p in parts]


def _is_safe_member_name(name: str) -> bool:
    """Reject absolute paths, drive letters, backslashes, and traversal."""
    if not name or name in (".", ".."):
        return False
    if name.startswith("/") or "\\" in name:
        return False
    # Reject any component that is '..' or absolute.
    parts = name.replace("\\", "/").split("/")
    if any(p in ("", "..") for p in parts):
        return False
    return True


def _extract_pages_from_zip(zip_file: zipfile.ZipFile, pages_dir: Path) -> list[PageRef]:
    pages: list[PageRef] = []
    members = []
    for info in zip_file.infolist():
        if info.is_dir():
            continue
        name = info.filename
        if not _is_safe_member_name(name):
            continue
        ext = Path(name).suffix.lower()
        if ext not in PAGE_IMAGE_EXT:
            continue
        members.append((name, info))

    members.sort(key=lambda m: _natural_sort_key(m[0]))

    for idx, (name, info) in enumerate(members, start=1):
        try:
            data = zip_file.read(info)
        except (KeyError, zipfile.BadZipFile, RuntimeError) as e:
            raise ArchiveError(f"Cannot read archive member {name!r}: {e}") from e
        page = _store_page_image(data, name, idx, pages_dir)
        pages.append(page)
    return pages


def _store_page_image(data: bytes, original_name: str, page_number: int, pages_dir: Path) -> PageRef:
    """Validate image, store as page-NNNN.ext, return PageRef."""
    try:
        image = Image.open(io.BytesIO(data))
        image.load()
    except Exception as e:
        raise ArchiveError(f"Invalid image in {original_name!r}: {e}") from e

    width, height = image.size
    ext = Path(original_name).suffix.lower() or ".png"
    stored_name = f"page-{page_number:04d}{ext}"
    stored_path = pages_dir / stored_name
    # Safety: ensure within pages dir.
    if not is_within(pages_dir.resolve(), stored_path.resolve()):
        raise ArchiveError(f"Unsafe stored path: {stored_name!r}")
    try:
        stored_path.write_bytes(data)
    except OSError as e:
        raise ArchiveError(f"Cannot write page {page_number}: {e}") from e
    return PageRef(
        page_number=page_number,
        file_name=Path(original_name).name,
        stored_name=stored_name,
        width=width,
        height=height,
        size_bytes=len(data),
    )


def _generate_thumbnail(image: Image.Image, out_path: Path) -> None:
    """Create a square cover thumbnail (server-side)."""
    img = ImageOps.exif_transpose(image).convert("RGB")
    img.thumbnail(THUMBNAIL_SIZE, Image.LANCZOS)
    # Square canvas on white background.
    canvas = Image.new("RGB", THUMBNAIL_SIZE, (255, 255, 255))
    canvas.paste(img, ((THUMBNAIL_SIZE[0] - img.width) // 2, (THUMBNAIL_SIZE[1] - img.height) // 2))
    canvas.save(out_path, "JPEG", quality=85)


def process_cbz(file_path: Path, manga_id: str) -> ArchiveResult:
    """Process a CBZ archive into page images."""
    return _process_zip(file_path, manga_id, "cbz")


def process_zip(file_path: Path, manga_id: str) -> ArchiveResult:
    """Process a ZIP archive into page images."""
    return _process_zip(file_path, manga_id, "zip")


def _process_zip(file_path: Path, manga_id: str, source_type: str) -> ArchiveResult:
    if not _is_valid_manga_id(manga_id):
        raise LibraryError(f"Invalid manga id: {manga_id!r}")
    pages_dir = _manga_dir(manga_id) / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(file_path, "r") as zf:
            # Test archive integrity first.
            bad = zf.testzip()
            if bad is not None:
                raise ArchiveError(f"Corrupt archive member: {bad}")
            pages = _extract_pages_from_zip(zf, pages_dir)
    except zipfile.BadZipFile as e:
        raise ArchiveError(f"Not a valid {source_type.upper()} archive: {e}") from e

    if not pages:
        raise ArchiveError(f"No supported images found in {source_type.upper()} archive")

    cover_path = _make_cover(pages_dir, pages[0], manga_id)
    return ArchiveResult(
        source_type=source_type,
        pages=pages,
        cover_path=str(cover_path) if cover_path else None,
        page_count=len(pages),
    )


def process_images(file_paths: list[Path], manga_id: str) -> ArchiveResult:
    """Process a list of individual image files into page images."""
    if not _is_valid_manga_id(manga_id):
        raise LibraryError(f"Invalid manga id: {manga_id!r}")
    pages_dir = _manga_dir(manga_id) / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    # Sort by file name naturally.
    sorted_files = sorted(file_paths, key=lambda p: _natural_sort_key(p.name))

    pages: list[PageRef] = []
    for idx, fp in enumerate(sorted_files, start=1):
        data = fp.read_bytes()
        page = _store_page_image(data, fp.name, idx, pages_dir)
        pages.append(page)

    if not pages:
        raise ArchiveError("No supported images provided")

    cover_path = _make_cover(pages_dir, pages[0], manga_id)
    return ArchiveResult(
        source_type="images",
        pages=pages,
        cover_path=str(cover_path) if cover_path else None,
        page_count=len(pages),
    )


def _make_cover(pages_dir: Path, first_page: PageRef, manga_id: str) -> Path | None:
    """Generate a cover thumbnail from the first page image."""
    first_path = pages_dir / first_page.stored_name
    if not first_path.is_file():
        return None
    try:
        with Image.open(first_path) as img:
            cover_path = _manga_dir(manga_id) / "cover.jpg"
            _generate_thumbnail(img, cover_path)
            return cover_path
    except Exception:
        return None


def list_pages(manga_id: str) -> list[PageRef]:
    """List stored page references for a manga (from disk)."""
    if not _is_valid_manga_id(manga_id):
        raise LibraryError(f"Invalid manga id: {manga_id!r}")
    pages_dir = _manga_dir(manga_id) / "pages"
    if not pages_dir.is_dir():
        return []
    pages: list[PageRef] = []
    files = sorted(
        [p for p in pages_dir.iterdir() if p.is_file() and p.suffix.lower() in PAGE_IMAGE_EXT],
        key=lambda p: _natural_sort_key(p.name),
    )
    for idx, fp in enumerate(files, start=1):
        try:
            with Image.open(fp) as img:
                w, h = img.size
        except Exception:
            w = h = None
        pages.append(
            PageRef(
                page_number=idx,
                file_name=fp.name,
                stored_name=fp.name,
                width=w,
                height=h,
                size_bytes=fp.stat().st_size,
            )
        )
    return pages


def page_image_path(manga_id: str, page_number: int) -> Path | None:
    """Return the stored path for a 1-based page number, or None."""
    pages = list_pages(manga_id)
    for p in pages:
        if p.page_number == page_number:
            return _manga_dir(manga_id) / "pages" / p.stored_name
    return None
