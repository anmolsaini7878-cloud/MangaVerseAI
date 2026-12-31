"""Bookmarks, highlights and notes in text: Books and Magic Copy-Paste (27 Dec).

The Manga Reader has its own (user_data.py, by page). Here a mark belongs to a
place in the text: the section, the paragraph (Books) or part (Magic), and the
words themselves, so it can still be found if the numbering ever changes.
Stored next to the book it belongs to; nothing leaves this computer.
"""
from __future__ import annotations

import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, HTTPException

from . import books, magic_paste, safe_io
from .user_data import HIGHLIGHT_COLORS, UserDataError, _now, _text

router = APIRouter()
_LOCK = threading.RLock()
KINDS = ("bookmark", "highlight", "note")
MAX_MARKS = 5000


def _file(kind: str, item_id: str) -> Path:
    if kind == "book":
        d = books._book_dir(item_id)  # noqa: SLF001 - validates the id
        there = (d / "book.json").is_file()
    elif kind == "magic":
        d = magic_paste._dir(item_id)  # noqa: SLF001 - validates the id
        there = (d / "session.json").is_file()
    else:
        raise HTTPException(status_code=404, detail="Unknown kind")
    if not there:
        raise HTTPException(status_code=404, detail="Book not found")
    return d / "marks.json"


def _read(path: Path) -> list[dict[str, Any]]:
    # A busy file raises (503, nothing changed); a damaged one is kept aside.
    try:
        data = safe_io.read_json(path, None)
    except safe_io.FileCorrupt:
        safe_io.set_aside(path)
        data = None
    items = data.get("marks") if isinstance(data, dict) else None
    return [m for m in items if isinstance(m, dict)] if isinstance(items, list) else []


def _write(path: Path, marks: list[dict[str, Any]]) -> None:
    safe_io.write_json(path, {"schema_version": 1, "marks": marks})


@router.get("/api/marks/{kind}/{item_id}")
def list_marks(kind: str, item_id: str) -> dict[str, Any]:
    with _LOCK:
        return {"marks": _read(_file(kind, item_id))}


@router.post("/api/marks/{kind}/{item_id}", status_code=201)
def add_mark(kind: str, item_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    path = _file(kind, item_id)
    try:
        what = str(payload.get("type") or "")
        if what not in KINDS:
            raise UserDataError(f"type must be one of {', '.join(KINDS)}")
        color = str(payload.get("color") or "yellow")
        if color not in HIGHLIGHT_COLORS:
            raise UserDataError(f"color must be one of {', '.join(HIGHLIGHT_COLORS)}")
        section = int(payload.get("section") or 0)
        if not 0 <= section < 100_000:
            raise UserDataError("section out of range")
        mark = {"id": uuid.uuid4().hex, "type": what, "section": section,
                "anchor": _text(payload.get("anchor"), "anchor", 100, required=True),
                "quote": _text(payload.get("quote"), "quote", 2000, required=what == "highlight"),
                "text": _text(payload.get("text"), "note", 10000, required=what == "note"),
                "color": color, "created_at": _now(), "updated_at": _now()}
    except (TypeError, ValueError) as e:  # UserDataError is a ValueError
        raise HTTPException(status_code=400, detail=str(e)) from e
    with _LOCK:
        marks = _read(path)
        for m in marks:  # the same place marked twice stays one mark
            if what != "note" and all(m.get(k) == mark[k] for k in ("type", "section", "anchor", "quote")):
                return m
        if len(marks) >= MAX_MARKS:
            raise HTTPException(status_code=400, detail=f"This book already has {MAX_MARKS} marks.")
        marks.append(mark)
        _write(path, marks)
    return mark


@router.patch("/api/marks/{kind}/{item_id}/{mark_id}")
def edit_mark(kind: str, item_id: str, mark_id: str, text: str = Body(..., embed=True)) -> dict[str, Any]:
    path = _file(kind, item_id)
    try:
        new = _text(text, "note", 10000, required=True)
    except UserDataError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    with _LOCK:
        marks = _read(path)
        for m in marks:
            if m.get("id") == mark_id:
                m["text"], m["updated_at"] = new, _now()
                _write(path, marks)
                return m
    raise HTTPException(status_code=404, detail="Item not found")


@router.delete("/api/marks/{kind}/{item_id}/{mark_id}")
def delete_mark(kind: str, item_id: str, mark_id: str) -> dict[str, Any]:
    path = _file(kind, item_id)
    with _LOCK:
        marks = _read(path)
        left = [m for m in marks if m.get("id") != mark_id]
        if len(left) == len(marks):
            raise HTTPException(status_code=404, detail="Item not found")
        _write(path, left)
    return {"deleted": mark_id}
