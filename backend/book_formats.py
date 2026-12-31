"""Document formats for the Books Reader: DOCX, ODT, RTF, DOC, HTML, Markdown, FB2.

Every parser turns its file into the same thing: a ``Doc`` with HTML sections
and pictures. ``book_view.pack`` then treats it exactly like an EPUB, so there
is one way of numbering, showing, narrating and marking for all formats.
MOBI/AZW3 are in ``book_mobi``.

Standard library only (Markdown: markdown-it-py, MIT). The type is decided by
the contents, never by the name alone. Nothing inside a file is run or fetched;
encrypted files are refused, never opened by force. What a format cannot give
here is written into ``Doc.limits`` and shown to the reader.
"""
from __future__ import annotations

import base64
import html
import io
import posixpath
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass, field
from typing import Any
from xml.etree import ElementTree as ET

from .books import _EXECUTABLE_EXT, _local, _safe_name, BookError
from .config import MAX_ARCHIVE_RATIO, is_real_image

MAX_ENTRIES = 5000
MAX_EXPANDED = 300 * 1024 * 1024
MAX_XML = 60 * 1024 * 1024
esc = html.escape


@dataclass
class Doc:
    title: str = ""
    author: str = ""
    language: str = ""
    #: HTML bodies. One section = to be cut at its headings; more = the file's own chapters.
    sections: list[str] = field(default_factory=list)
    titles: list[str] = field(default_factory=list)
    assets: dict[str, bytes] = field(default_factory=dict)
    css: str = ""
    cover: str = ""
    toc: list[tuple[str, int, str]] = field(default_factory=list)  # (title, depth, "section#id" or "#id")
    limits: list[str] = field(default_factory=list)

    def add(self, data: bytes, name: str = "") -> str:
        """Keeps a picture; the same picture once. '' = no browser can show it."""
        if data[:5] == b"<svg " or b"<svg" in data[:400]:
            ext = "svg"
        elif data.startswith(b"\xff\xd8\xff"):
            ext = "jpg"
        elif is_real_image(data[:16]):
            ext = {b"\x89P": "png", b"GI": "gif", b"RI": "webp", b"BM": "bmp"}.get(data[:2], "tif")
        else:
            self.limit("Pictures in a format browsers cannot show (for example WMF or EMF drawings) are only named.")
            return ""
        for k, v in self.assets.items():
            if v == data:
                return k
        key = f"img{len(self.assets) + 1}.{ext}"
        self.assets[key] = data
        return key

    def limit(self, text: str) -> None:
        if text not in self.limits:
            self.limits.append(text)


# ------------------------------------------------------------------- what is it
def kind_of(data: bytes) -> str:
    """The format by its contents: docx, odt, fb2z, doc, rtf, mobi, fb2, html, pdf, epub, kfx, topaz or ''."""
    head = data[:4096]
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                names = z.namelist()
                if "word/document.xml" in names:
                    return "docx"
                if "META-INF/container.xml" in names:
                    return "epub"
                if "mimetype" in names and z.getinfo("mimetype").file_size < 200 and b"opendocument.text" in z.read("mimetype"):
                    return "odt"
                if any(_local_ct(n) for n in names):
                    return "docx"
                if len([n for n in names if n.lower().endswith(".fb2")]) == 1:
                    return "fb2z"
        except (zipfile.BadZipFile, KeyError, RuntimeError, OSError):
            return "damaged-zip"
        return "zip"
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "ole"
    if head.lstrip()[:5] == b"{\\rtf":
        return "rtf"
    if data[60:68] in (b"BOOKMOBI", b"TEXtREAd"):
        return "mobi"
    if head.startswith(b"TPZ"):
        return "topaz"
    if head.startswith((b"\xeaDRMION\xee", b"CONT")):
        return "kfx"
    text = head.replace(b"\x00", b"").lower()
    if b"<fictionbook" in text:
        return "fb2"
    if re.search(rb"<!doctype html|<html[\s>]|<body[\s>]|<head[\s>]", text):
        return "html"
    return ""


def _local_ct(name: str) -> bool:
    return bool(re.fullmatch(r"word/document\d*\.xml", name))


def parse(data: bytes, name: str) -> tuple[str, Doc]:
    """(format, document). BookError with a plain reason for everything else."""
    ext = posixpath.splitext(name.lower())[1]
    kind = kind_of(data)
    if kind == "docx":
        return "docx", parse_docx(data)
    if kind == "odt":
        return "odt", parse_odt(data)
    if kind == "rtf":
        return "rtf", parse_rtf(data)
    if kind == "ole":
        return "doc", parse_doc(data)
    if kind == "mobi":
        from .book_mobi import parse_mobi

        return ("azw3" if ext in (".azw3", ".azw") else "mobi"), parse_mobi(data)
    if kind in ("fb2", "fb2z"):
        return "fb2", parse_fb2(data, zipped=kind == "fb2z")
    if kind == "html" and ext not in (".md", ".markdown"):
        return "html", parse_html_file(data)
    if ext in (".md", ".markdown"):
        return "md", parse_markdown(data)
    if ext in (".html", ".htm", ".xhtml"):
        if b"<" in data[:4096] and b"\x00" not in data[:512].replace(b"\x00<", b"") and re.search(rb"<\s*(p|div|h1|br|span)\b", data[:200000], re.I):
            return "html", parse_html_file(data)
        raise BookError("This file is named as a web page, but there is no HTML in it.")
    if kind in ("kfx", "topaz"):
        raise BookError("This is a newer or older Kindle file type (KFX or Topaz) that only Amazon's own programs can read. "
                        "MOBI and AZW3 files without copy protection work.")
    if kind in ("pdf", "epub"):
        raise BookError(f"The contents of this file are {kind.upper()}, not {ext.lstrip('.').upper()}. Rename it to .{kind} and import it again.")
    if kind == "damaged-zip":
        raise BookError("This file is damaged or incomplete (for example a download that broke off).")
    raise BookError(f"This is not a readable {ext.lstrip('.').upper() or 'book'} file: its contents do not match its name.")


# -------------------------------------------------------------------- packages
def _open(data: bytes, what: str) -> zipfile.ZipFile:
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        infos = z.infolist()
    except (zipfile.BadZipFile, OSError) as e:
        raise BookError(f"This {what} file is damaged or incomplete.") from e
    if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_EXPANDED:
        raise BookError(f"Not a safe {what} file: it expands to far more than a book.")
    for i in infos:
        if not _safe_name(i.filename):
            raise BookError(f"Not a safe {what} file: unsafe file name inside ({i.filename!r}).")
        if posixpath.splitext(i.filename.lower())[1] in _EXECUTABLE_EXT:
            raise BookError(f"Not a safe {what} file: it contains a program file ({i.filename}).")
        if i.flag_bits & 1:
            raise BookError(f"This {what} file is password-protected; MangaVerse cannot read protected books.")
        # XML of a long, plain document shrinks a lot; only really absurd sizes are refused.
        if i.compress_size and i.file_size > 20_000_000 and i.file_size / i.compress_size > MAX_ARCHIVE_RATIO:
            raise BookError(f"Not a safe {what} file: an entry is compressed suspiciously well.")
    return z


def _part(z: zipfile.ZipFile, name: str, what: str, needed: bool = False) -> ET.Element | None:
    try:
        info = z.getinfo(name)
    except KeyError:
        if needed:
            raise BookError(f"This {what} file is incomplete: its text is missing.") from None
        return None
    if info.file_size > MAX_XML:
        raise BookError(f"This {what} file is too large to open safely.")
    try:
        raw = z.read(name)
        if b"<!ENTITY" in raw or b"<!DOCTYPE" in raw[:2000]:
            raise BookError(f"Not a safe {what} file: it declares XML entities.")
        return ET.fromstring(raw)
    except (ET.ParseError, zipfile.BadZipFile, zlib.error, EOFError) as e:
        if needed:
            raise BookError(f"This {what} file is damaged: its text cannot be read.") from e
        return None


def _get(el: ET.Element | None, name: str, default: str = "") -> str:
    """An attribute whatever its namespace."""
    if el is None:
        return default
    for k, v in el.attrib.items():
        if _local(k) == name:
            return v
    return default


def _kid(el: ET.Element | None, *path: str) -> ET.Element | None:
    for name in path:
        el = next((c for c in el if _local(c.tag) == name), None) if el is not None else None
    return el


def _css(d: dict[str, str]) -> str:
    return f' style="{esc(";".join(f"{k}:{v}" for k, v in d.items()))}"' if d else ""


class _Lists:
    """List items that only know their level -> nested <ul>/<ol>."""

    def __init__(self) -> None:
        self.open: list[tuple[str, str]] = []  # (list id, tag)

    def item(self, ident: str, level: int, ordered: str, start: int, body: str) -> str:
        out = ""
        while len(self.open) > level + 1:
            out += f"</li></{self.open.pop()[1]}>"
        if self.open and len(self.open) == level + 1:
            if self.open[-1][0] == ident:
                return out + f"</li><li>{body}"
            out += f"</li></{self.open.pop()[1]}>"
        while len(self.open) < level + 1:
            tag = "ol" if ordered else "ul"
            last = len(self.open) == level
            out += (f'<{tag} type="{ordered}" start="{start}">' if ordered else "<ul>") + "<li>"
            self.open.append((ident, tag))
            if last:
                break
        return out + body

    def end(self) -> str:
        out = "".join(f"</li></{t}>" for _i, t in reversed(self.open))
        self.open = []
        return out


def _notes_html(notes: list[tuple[str, str]]) -> str:
    return "".join(f'<aside epub:type="footnote" id="{esc(i)}"><p>{t}</p></aside>' for i, t in notes)


# ------------------------------------------------------------------------ DOCX
_NUM = {"decimal": "1", "decimalZero": "1", "upperRoman": "I", "lowerRoman": "i", "upperLetter": "A", "lowerLetter": "a"}


class _Docx:
    def __init__(self, z: zipfile.ZipFile) -> None:
        self.z, self.doc = z, Doc()
        self.main = next((n for n in z.namelist() if n == "word/document.xml"), "") or next(
            (n for n in z.namelist() if _local_ct(n)), "word/document.xml")
        self.rels: dict[str, dict[str, tuple[str, str]]] = {}
        self.styles: dict[str, dict[str, Any]] = {}
        self.nums: dict[str, dict[int, tuple[str, int]]] = {}
        self.notes: dict[str, str] = {}
        self.used: list[tuple[str, str]] = []
        self.lists = _Lists()
        self.instr: list[list[Any]] = []  # fields: [code, showing its result]
        self._styles()
        self._numbering()
        for part, kind in (("footnotes", "footnote"), ("endnotes", "endnote")):
            root = _part(z, f"word/{part}.xml", "DOCX")
            for n in root if root is not None else []:
                if _get(n, "type") not in ("separator", "continuationSeparator", "continuationNotice"):
                    self.notes[f"{kind}{_get(n, 'id')}"] = " ".join(
                        x for x in (self.runs(p, f"word/{part}.xml") for p in n.iter() if _local(p.tag) == "p") if x)

    def rel(self, part: str, rid: str) -> tuple[str, str]:
        if part not in self.rels:
            d, f = posixpath.split(part)
            root = _part(self.z, f"{d}/_rels/{f}.rels", "DOCX")
            self.rels[part] = {r.get("Id", ""): (r.get("Target", ""), r.get("TargetMode", "")) for r in (root if root is not None else [])}
        return self.rels[part].get(rid, ("", ""))

    def _styles(self) -> None:
        root = _part(self.z, "word/styles.xml", "DOCX")
        for s in root if root is not None else []:
            if _local(s.tag) != "style":
                continue
            self.styles[_get(s, "styleId")] = {
                "name": _get(_kid(s, "name"), "val").lower(), "base": _get(_kid(s, "basedOn"), "val"),
                "ppr": _kid(s, "pPr"), "rpr": _kid(s, "rPr"), "default": _get(s, "default") in ("1", "true") and _get(s, "type") == "paragraph"}

    def _numbering(self) -> None:
        root = _part(self.z, "word/numbering.xml", "DOCX")
        if root is None:
            return
        abstract: dict[str, dict[int, tuple[str, int]]] = {}
        for a in root:
            if _local(a.tag) == "abstractNum":
                lv = {}
                for x in a:
                    if _local(x.tag) == "lvl":
                        s = _get(_kid(x, "start"), "val", "1")
                        lv[int(_get(x, "ilvl", "0") or 0)] = (_get(_kid(x, "numFmt"), "val"), int(s) if s.isdigit() else 1)
                abstract[_get(a, "abstractNumId")] = lv
        for n in root:
            if _local(n.tag) == "num":
                self.nums[_get(n, "numId")] = abstract.get(_get(_kid(n, "abstractNumId"), "val"), {})

    def chain(self, sid: str) -> list[dict[str, Any]]:
        out, seen = [], set()
        while sid in self.styles and sid not in seen:
            seen.add(sid)
            out.append(self.styles[sid])
            sid = self.styles[sid]["base"]
        return out

    @staticmethod
    def _on(el: ET.Element | None) -> bool | None:
        return None if el is None else _get(el, "val", "1") not in ("0", "false", "none", "off")

    def look(self, rpr: ET.Element | None, sid: str) -> dict[str, Any]:
        """Bold, italic … of a run: its own setting, else its character style's."""
        out: dict[str, Any] = {}
        rs = _get(_kid(rpr, "rStyle"), "val")
        for src in [rpr, *[s["rpr"] for s in self.chain(rs)], *[s["rpr"] for s in self.chain(sid)]]:
            for c in src if src is not None else []:
                k = _local(c.tag)
                if k in ("b", "i", "u", "strike", "dstrike", "vanish", "caps", "smallCaps"):
                    out.setdefault(k, self._on(c))
                elif k in ("color", "sz", "vertAlign", "highlight"):
                    out.setdefault(k, _get(c, "val"))
        return out

    def picture(self, el: ET.Element, part: str) -> str:
        out = ""
        for x in el.iter():
            k = _local(x.tag)
            rid = _get(x, "embed") if k == "blip" else _get(x, "id") if k == "imagedata" else ""
            if not rid:
                continue
            target, mode = self.rel(part, rid)
            alt = next((_get(d, "descr") for d in el.iter() if _local(d.tag) == "docPr"), "")
            key = ""
            if target and mode != "External":
                name = posixpath.normpath(posixpath.join(posixpath.dirname(part), target.lstrip("/") if not target.startswith("/word") else target[len("/word/"):]))
                try:
                    if self.z.getinfo(name).file_size <= 50 * 1024 * 1024:
                        key = self.doc.add(self.z.read(name))
                except KeyError:
                    pass
            ext = next((d for d in el.iter() if _local(d.tag) == "extent"), None)
            cx = _get(ext, "cx")
            w = f' width="{min(2000, int(cx) // 9525)}"' if cx.isdigit() else ""
            out += f'<img src="{key}" alt="{esc(alt)}"{w}/>'
        return out

    def runs(self, p: ET.Element, part: str, sid: str = "") -> str:
        out: list[str] = []
        for c in p:
            k = _local(c.tag)
            if k == "r":
                out.append(self.run(c, part, sid))
            elif k == "hyperlink":
                target, mode = self.rel(part, _get(c, "id"))
                href = target if mode == "External" else "#" + _get(c, "anchor") if _get(c, "anchor") else ""
                body = self.runs(c, part, sid)
                out.append(f'<a href="{esc(href)}">{body}</a>' if href and body else body)
            elif k == "bookmarkStart":
                if _get(c, "name") and _get(c, "name") != "_GoBack":
                    out.append(f'<a id="{esc(_get(c, "name"))}"></a>')
            elif k in ("ins", "smartTag", "sdt", "sdtContent", "moveTo", "customXml", "fldSimple", "dir", "bdo"):
                out.append(self.runs(c, part, sid))
            elif k in ("oMath", "oMathPara"):
                out.append(esc("".join(t.text or "" for t in c.iter() if _local(t.tag) == "t")))
                self.doc.limit("Formulas are shown as plain text.")
        return "".join(out)

    def run(self, r: ET.Element, part: str, sid: str) -> str:
        look = self.look(_kid(r, "rPr"), sid)
        if look.get("vanish"):
            return ""
        out = ""
        for c in r:
            k = _local(c.tag)
            if k == "fldChar":
                t = _get(c, "fldCharType")
                if t == "begin":
                    self.instr.append(["", False])
                elif t == "separate" and self.instr:
                    self.instr[-1][1] = True
                elif t == "end" and self.instr:
                    self.instr.pop()
                continue
            if k == "instrText":
                if self.instr:
                    self.instr[-1][0] += c.text or ""
                continue
            if self.instr and not self.instr[-1][1]:
                continue
            if k == "t":
                out += esc(c.text or "")
            elif k == "tab":
                out += "\u2003"
            elif k == "br":
                out += '<hr class="mv-page"/>' if _get(c, "type") == "page" else "<wbr/>\n" if _get(c, "type") == "column" else "\u2028"
            elif k == "cr":
                out += "\u2028"
            elif k == "noBreakHyphen":
                out += "\u2011"
            elif k == "sym":
                try:
                    n = int(_get(c, "char"), 16)
                    out += esc(chr(n)) if n < 0xF000 else "•"
                except ValueError:
                    pass
            elif k in ("footnoteReference", "endnoteReference"):
                ident = k[:-9] + _get(c, "id")
                if ident in self.notes:
                    self.used.append((f"n-{ident}", self.notes[ident]))
                    out += f'<a epub:type="noteref" href="#n-{ident}"><sup>{len(self.used)}</sup></a>'
            elif k in ("drawing", "pict", "object"):
                out += self.picture(c, part) + self.boxes(c, part)
            elif k == "AlternateContent":
                pick = _kid(c, "Choice")
                pick = pick if pick is not None and len(pick) else _kid(c, "Fallback")
                if pick is not None:
                    out += self.picture(pick, part) + self.boxes(pick, part)
        if not out:
            return ""
        if out.strip() and not out.startswith("<img") and 'epub:type="noteref"' not in out:
            for k, tag in (("b", "strong"), ("i", "em"), ("u", "u"), ("strike", "s"), ("dstrike", "s")):
                if look.get(k):
                    out = f"<{tag}>{out}</{tag}>"
            if look.get("vertAlign") in ("superscript", "subscript"):
                tag = look["vertAlign"][:3]
                out = f"<{tag}>{out}</{tag}>"
            css = {}
            if look.get("caps"):
                css["text-transform"] = "uppercase"
            if look.get("smallCaps"):
                css["font-variant"] = "small-caps"
            if re.fullmatch(r"[0-9A-Fa-f]{6}", look.get("color") or "") and look["color"] != "000000":
                css["color"] = "#" + look["color"]
            if (look.get("sz") or "").isdigit() and int(look["sz"]) not in range(20, 25):
                css["font-size"] = f"{min(3.0, max(0.6, int(look['sz']) / 22)):.2g}em"
            if css:
                out = f"<span{_css(css)}>{out}</span>"
        return out

    def boxes(self, el: ET.Element, part: str) -> str:
        """Text boxes: their words belong to the document."""
        words = [self.runs(p, part) for x in el.iter() if _local(x.tag) == "txbxContent" for p in x.iter() if _local(p.tag) == "p"]
        words = [w for w in words if w]
        return "".join(f"<div>{w}</div>" for w in words)

    def paragraph(self, p: ET.Element) -> str:
        ppr = _kid(p, "pPr")
        sid = _get(_kid(ppr, "pStyle"), "val") or next((k for k, v in self.styles.items() if v["default"]), "")
        chain = self.chain(sid)
        props = [ppr, *[s["ppr"] for s in chain]]
        names = [s["name"] for s in chain]
        level = next((int(m[1]) for n in names if (m := re.fullmatch(r"heading (\d)", n))), 0)
        if not level:
            o = next((_get(_kid(x, "outlineLvl"), "val") for x in props if _kid(x, "outlineLvl") is not None), "")
            level = int(o) + 1 if o.isdigit() and int(o) < 6 else 0
        title = bool(names) and names[0] == "title"
        # A heading's own look comes from the reader, not from the run settings of its style.
        body = self.runs(p, self.main, "" if level or title else sid)
        numpr = next((_kid(x, "numPr") for x in props if _kid(x, "numPr") is not None), None)
        num, lvl = _get(_kid(numpr, "numId"), "val"), _get(_kid(numpr, "ilvl"), "val", "0")
        if names and (names[0].startswith("toc ") or names[0] == "table of figures"):
            return self.lists.end() + f'<p class="mv-mute mv-toc">{body}</p>' if body else ""
        if any(i[0].strip().upper().startswith("TOC") for i in self.instr) and body:
            return self.lists.end() + f'<p class="mv-mute mv-toc">{body}</p>'
        css: dict[str, str] = {}
        jc = next((_get(_kid(x, "jc"), "val") for x in props if _kid(x, "jc") is not None), "")
        if jc in ("center", "right", "end", "both"):
            css["text-align"] = {"both": "justify", "end": "right"}.get(jc, jc)
        ind = next((_kid(x, "ind") for x in props if _kid(x, "ind") is not None), None)
        left, first = _get(ind, "left") or _get(ind, "start"), _get(ind, "firstLine")
        if not num and left.isdigit() and int(left) > 0:
            css["margin-left"] = f"{min(8.0, int(left) / 240):.2g}em"
        if first.isdigit() and int(first) > 0:
            css["text-indent"] = f"{min(4.0, int(first) / 240):.2g}em"
        before = "".join('<hr class="mv-page"/>' for x in [ppr] if self._on(_kid(x, "pageBreakBefore")))
        if not re.sub(r"<(?!img)[^>]*>|\s", "", body):
            brk = "".join(re.findall(r'<hr class="mv-page"/>|<a id="[^"]*"></a>', body))
            return before + brk  # an empty line: the reader has its own spacing
        if level or title:
            tag = "h1" if title else f"h{min(6, level)}"
            return self.lists.end() + before + f"<{tag}{_css(css)}>{body}</{tag}>"
        fmt, start = self.nums.get(num, {}).get(int(lvl) if lvl.isdigit() else 0, ("", 1))
        if num and num != "0" and fmt != "none":
            return before + self.lists.item(num, int(lvl) if lvl.isdigit() else 0, _NUM.get(fmt, "1") if fmt not in ("bullet", "") else "", start, f"<p{_css(css)}>{body}</p>")
        quote = names and names[0] in ("quote", "intense quote")
        return self.lists.end() + before + (f"<blockquote><p{_css(css)}>{body}</p></blockquote>" if quote else f"<p{_css(css)}>{body}</p>")

    def table(self, t: ET.Element) -> str:
        rows: list[list[dict[str, Any]]] = []
        for tr in t:
            if _local(tr.tag) != "tr":
                continue
            row, col = [], 0
            for tc in (x for c in tr for x in ([c] if _local(c.tag) == "tc" else c.iter() if _local(c.tag) == "sdt" else []) if _local(x.tag) == "tc"):
                pr = _kid(tc, "tcPr")
                span = int(_get(_kid(pr, "gridSpan"), "val", "1") or 1)
                vm = _kid(pr, "vMerge")
                goes_on = vm is not None and _get(vm, "val", "continue") != "restart"
                above = next((c for r in reversed(rows) for c in r if c["col"] == col and not c["gone"]), None) if goes_on else None
                if above:
                    above["rows"] += 1
                row.append({"col": col, "span": span, "rows": 1, "gone": bool(above), "body": "" if above else self.blocks(tc)})
                col += span
            rows.append(row)
        def cell(c: dict[str, Any]) -> str:
            sp = "".join(f' {k}="{c[v]}"' for k, v in (("colspan", "span"), ("rowspan", "rows")) if c[v] > 1)
            return f"<td{sp}>{c['body']}</td>"

        out = "".join("<tr>" + "".join(cell(c) for c in row if not c["gone"]) + "</tr>" for row in rows)
        return f'<table class="mv-grid"><tbody>{out}</tbody></table>' if out else ""

    def blocks(self, parent: ET.Element) -> str:
        out: list[str] = []
        keep, self.lists = self.lists, _Lists()
        for c in parent:
            k = _local(c.tag)
            if k == "p":
                out.append(self.paragraph(c))
            elif k == "tbl":
                out.append(self.lists.end() + self.table(c))
            elif k in ("sdt", "sdtContent", "ins", "customXml", "moveTo"):
                out.append(self.lists.end() + self.blocks(c))
        out.append(self.lists.end())
        self.lists = keep
        return "".join(out)


def parse_docx(data: bytes) -> Doc:
    z = _open(data, "DOCX")
    d = _Docx(z)
    root = _part(z, d.main, "DOCX", needed=True)
    body = _kid(root, "body")
    if body is None:
        raise BookError("This DOCX file has no text.")
    d.doc.sections = [d.blocks(body) + _notes_html(d.used)]
    core = _part(z, "docProps/core.xml", "DOCX")
    for x in core if core is not None else []:
        k, v = _local(x.tag), (x.text or "").strip()
        if k == "title":
            d.doc.title = v
        elif k == "creator":
            d.doc.author = v
    if any(n.startswith(("word/header", "word/footer")) for n in z.namelist()):
        d.doc.limit("Page headers and footers are left out.")
    if "word/comments.xml" in z.namelist():
        d.doc.limit("Comments are left out; text marked as deleted is not shown.")
    return d.doc


# ------------------------------------------------------------------------- ODT
def parse_odt(data: bytes) -> Doc:
    z = _open(data, "ODT")
    manifest = z.read("META-INF/manifest.xml") if "META-INF/manifest.xml" in z.namelist() else b""
    if b"encryption-data" in manifest:
        raise BookError("This ODT file is password-protected; MangaVerse cannot read protected books.")
    doc = Doc()
    root = _part(z, "content.xml", "ODT", needed=True)
    styles: dict[str, dict[str, Any]] = {}
    lists: dict[str, dict[int, tuple[str, int]]] = {}
    for part in (_part(z, "styles.xml", "ODT"), root):
        for s in part.iter() if part is not None else []:
            k = _local(s.tag)
            if k == "style":
                tp, pp = _kid(s, "text-properties"), _kid(s, "paragraph-properties")
                styles[_get(s, "name")] = {"base": _get(s, "parent-style-name"), "tp": tp, "pp": pp, "level": _get(s, "default-outline-level")}
            elif k == "list-style":
                lv = {}
                for x in s:
                    n = _get(x, "level", "1")
                    lv[int(n) if n.isdigit() else 1] = ((_get(x, "num-format") or "") if _local(x.tag).endswith("number") else "",
                                                       int(_get(x, "start-value", "1") or 1))
                lists[_get(s, "name")] = lv
    used: list[tuple[str, str]] = []

    def prop(name: str, group: str, key: str) -> str:
        seen = set()
        while name in styles and name not in seen:
            seen.add(name)
            v = _get(styles[name][group], key)
            if v:
                return v
            name = styles[name]["base"]
        return ""

    def looks(name: str, body: str) -> str:
        if not body.strip() or not name or 'epub:type="noteref"' in body:
            return body
        if prop(name, "tp", "font-weight") in ("bold", "700", "800", "900"):
            body = f"<strong>{body}</strong>"
        if prop(name, "tp", "font-style") in ("italic", "oblique"):
            body = f"<em>{body}</em>"
        if prop(name, "tp", "text-underline-style") not in ("", "none"):
            body = f"<u>{body}</u>"
        if prop(name, "tp", "text-line-through-style") not in ("", "none"):
            body = f"<s>{body}</s>"
        pos = prop(name, "tp", "text-position")
        if pos.startswith(("super", "sub")) or re.match(r"-?\d", pos) and not pos.startswith("0"):
            tag = "sub" if pos.startswith(("sub", "-")) else "sup"
            body = f"<{tag}>{body}</{tag}>"
        c = prop(name, "tp", "color")
        return f'<span style="color:{c}">{body}</span>' if re.fullmatch(r"#[0-9a-fA-F]{6}", c) and c != "#000000" else body

    def inline(el: ET.Element) -> str:
        out = esc(el.text or "")
        for c in el:
            k = _local(c.tag)
            if k == "span":
                out += looks(_get(c, "style-name"), inline(c))
            elif k == "s":
                n = _get(c, "c", "1")
                out += " " * min(50, int(n) if n.isdigit() else 1)
            elif k == "tab":
                out += "\u2003"
            elif k == "line-break":
                out += "\u2028"
            elif k == "a":
                out += f'<a href="{esc(_get(c, "href"))}">{inline(c)}</a>'
            elif k in ("bookmark", "bookmark-start"):
                out += f'<a id="{esc(_get(c, "name"))}"></a>'
            elif k == "note":
                body = _kid(c, "note-body")
                ident = f"n-{_get(c, 'id') or len(used)}"
                words = " ".join(inline(p) for p in body.iter() if _local(p.tag) in ("p", "h")) if body is not None else ""
                if words:
                    used.append((ident, words))
                    out += f'<a epub:type="noteref" href="#{esc(ident)}"><sup>{len(used)}</sup></a>'
            elif k in ("frame", "g", "custom-shape", "rect"):
                out += frame(c)
            elif k in ("annotation", "annotation-end", "tracked-changes", "change", "change-start", "change-end",
                       "soft-page-break", "sequence-decls"):
                if k == "annotation":
                    doc.limit("Comments are left out; text marked as deleted is not shown.")
            elif k == "ruby":
                b, t = _kid(c, "ruby-base"), _kid(c, "ruby-text")
                out += f"<ruby>{inline(b) if b is not None else ''}<rt>{inline(t) if t is not None else ''}</rt></ruby>"
            else:
                out += inline(c)  # fields (dates, page numbers …) show their saved text
            out += esc(c.tail or "")
        return out

    def frame(el: ET.Element) -> str:
        out = ""
        for x in el:
            k = _local(x.tag)
            if k == "image" and not out:
                name = posixpath.normpath(_get(x, "href"))
                key = doc.add(z.read(name)) if name in z.namelist() and z.getinfo(name).file_size <= 50 * 1024 * 1024 else ""
                alt = next((t.text or "" for t in el if _local(t.tag) in ("title", "desc")), "")
                out += f'<img src="{key}" alt="{esc(alt)}"/>'
            elif k == "text-box":
                out += f"<div>{blocks(x)}</div>"
        return out

    def blocks(el: ET.Element, depth: int = 0) -> str:
        out = ""
        for c in el:
            k = _local(c.tag)
            if k in ("p", "h"):
                name = _get(c, "style-name")
                body = inline(c)
                brk = '<hr class="mv-page"/>' if prop(name, "pp", "break-before") == "page" else ""
                if not re.sub(r"<(?!img)[^>]*>|\s", "", body):
                    out += brk + "".join(re.findall(r'<a id="[^"]*"></a>', body))
                    continue
                align = {"end": "right", "center": "center", "justify": "justify", "right": "right"}.get(prop(name, "pp", "text-align"), "")
                css = f' style="text-align:{align}"' if align else ""
                n = _get(c, "outline-level")
                base = name
                while base in styles and base != "Title" and styles[base]["base"]:
                    base = styles[base]["base"]
                if name == "Title" or base == "Title":
                    out += f"{brk}<h1{css}>{body}</h1>"
                elif k == "h":
                    out += f"{brk}<h{min(6, int(n) if n.isdigit() else 1)}{css}>{body}</h{min(6, int(n) if n.isdigit() else 1)}>"
                else:
                    out += f"{brk}<p{css}>{looks(name, body)}</p>"
            elif k == "list":
                name = _get(c, "style-name") or getattr(blocks, "list", "")
                before = getattr(blocks, "list", "")
                blocks.list = name  # type: ignore[attr-defined]
                fmt, start = lists.get(name, {}).get(depth + 1, ("", 1))
                tag = f'ol type="{fmt}" start="{start}"' if fmt in ("1", "a", "A", "i", "I") else "ul"
                items = "".join(f"<li>{blocks(i, depth + 1)}</li>" for i in c if _local(i.tag) in ("list-item", "list-header"))
                blocks.list = before  # type: ignore[attr-defined]
                if re.fullmatch(r"(<li>(<h[1-6][^>]*>.*?</h[1-6]>)</li>)+", items, re.S):
                    out += re.sub(r"</?li>", "", items)  # numbered headings are headings
                else:
                    out += f"<{tag}>{items}</{tag.split()[0]}>"
            elif k == "table":
                rows = ""
                for tr in (x for x in c.iter() if _local(x.tag) == "table-row"):
                    cells = ""
                    for td in tr:
                        if _local(td.tag) == "table-cell":
                            sp = "".join(f' {a}="{_get(td, b)}"' for a, b in (("colspan", "number-columns-spanned"), ("rowspan", "number-rows-spanned")) if _get(td, b, "1") != "1")
                            cells += f"<td{sp}>{blocks(td)}</td>"
                    rows += f"<tr>{cells}</tr>"
                out += f'<table class="mv-grid"><tbody>{rows}</tbody></table>'
            elif k in ("table-of-content", "alphabetical-index", "illustration-index", "table-index"):
                body = _kid(c, "index-body")
                if body is not None:
                    inner = re.sub(r"<(/?)h\d", r"<\1p", blocks(body))
                    out += f'<div class="mv-mute mv-toc">{inner}</div>'
            elif k in ("section", "index-title", "text-box"):
                out += blocks(c)
            elif k in ("frame", "g", "custom-shape"):
                out += f"<div>{frame(c)}</div>"
        return out

    body = _kid(root, "body", "text")
    if body is None:
        raise BookError("This ODT file has no text.")
    doc.sections = [blocks(body) + _notes_html(used)]
    meta = _part(z, "meta.xml", "ODT")
    for x in meta.iter() if meta is not None else []:
        k = _local(x.tag)
        if k == "title" and x.text:
            doc.title = x.text.strip()
        elif k in ("initial-creator", "creator") and x.text and not doc.author:
            doc.author = x.text.strip()
    return doc


# ------------------------------------------------------------------------- RTF
_RTF = re.compile(rb"\\([a-zA-Z]{1,32})(-?\d{1,10})? ?|\\'([0-9a-fA-F]{2})|\\([^a-zA-Z])|([{}])|([^\\{}]+)", re.S)
_CHARSET = {0: "cp1252", 128: "cp932", 129: "cp949", 134: "gbk", 136: "cp950", 161: "cp1253", 162: "cp1254",
            163: "cp1258", 177: "cp1255", 178: "cp1256", 186: "cp1257", 204: "cp1251", 222: "cp874", 238: "cp1250"}
_RTF_SKIP = {"fonttbl", "colortbl", "stylesheet", "info", "header", "footer", "headerl", "headerr", "headerf", "footerl",
             "footerr", "footerf", "generator", "listtable", "listoverridetable", "rsidtbl", "themedata", "colorschememapping",
             "datastore", "latentstyles", "xmlnstbl", "filetbl", "revtbl", "pntext", "listtext", "nonshppict", "objdata", "bkmkend",
             "fldinst", "pict", "object", "annotation", "atnid", "atnauthor", "atntime", "atnref", "atndate", "ftnsep",
             "ftnsepc", "aftnsep", "aftnsepc", "wgrffmtfilter", "mmathPr", "tc", "xe", "sp", "sn", "sv", "shpinst", "pnseclvl",
             "background", "do", "passwordhash", "docvar", "userprops", "nextfile", "template", "falt", "panose"}
_RTF_CHAR = {"emdash": "—", "endash": "–", "lquote": "‘", "rquote": "’", "ldblquote": "“", "rdblquote": "”", "bullet": "•",
             "tab": "\u2003", "line": "\u2028", "emspace": "\u2003", "enspace": "\u2002", "~": "\u00a0", "_": "\u2011", "-": "\u00ad"}


def parse_rtf(data: bytes) -> Doc:
    doc = Doc()
    if b"\\passwordhash" in data[:200000] and b"\\enforceprot1" in data[:200000]:
        doc.limit("This file asks programs not to edit it; it is only read here.")
    fonts: dict[int, str] = {}
    styles: dict[int, dict[str, Any]] = {}
    codepage = "cp1252"
    deff = 0
    notes: list[tuple[str, str]] = []
    out: list[str] = []         # finished blocks
    lists, inner = _Lists(), _Lists()  # in the text; inside a table cell
    base = {"dest": "", "b": 0, "i": 0, "u": 0, "s": 0, "v": "", "hide": 0, "f": None, "uc": 1, "sty": 0, "jc": "", "ol": 9,
            "ls": 0, "lv": 0, "tbl": 0, "cf": 0}
    st = dict(base)
    stack: list[dict[str, Any]] = []
    para: list[tuple[str, str]] = []  # (look, text or html)
    saved: list[tuple[list[Any], str]] = []
    cells: list[str] = []
    rows: list[str] = []
    cell: list[str] = []
    raw = bytearray()
    skip = 0
    pict: dict[str, Any] | None = None
    text_dest: dict[str, str] = {}
    field_url: list[str | None] = []
    colors: list[str] = []
    listinfo: dict[int, dict[int, str]] = {}
    overrides: dict[int, int] = {}

    def enc() -> str:
        return fonts.get(st["f"] if st["f"] is not None else deff, codepage) or codepage

    def flush_raw() -> None:
        nonlocal raw
        if raw:
            b, raw = bytes(raw), bytearray()
            put(b.decode(enc(), "replace"))

    def put(t: str) -> None:
        d = st["dest"]
        if d in ("title", "author", "styledef", "fontdef", "fld", "bkm", "ltext"):
            text_dest[d] = text_dest.get(d, "") + t
            return
        if d or st["hide"]:
            return
        url = next((u for u in reversed(field_url) if u), "")
        look = "".join(k for k in "bius" if st[k]) + "|" + st["v"] + "|" + (url or "") + "|" + (colors[st["cf"]] if 0 < st["cf"] < len(colors) else "")
        if para and para[-1][0] == look:
            para[-1] = (look, para[-1][1] + esc(t))
        else:
            para.append((look, esc(t)))

    def body() -> str:
        res = ""
        for look, t in para:
            if look == "html":
                res += t
                continue
            marks, v, rest = look.split("|", 2)
            url, _, colour = rest.rpartition("|")
            for k, tag in (("b", "strong"), ("i", "em"), ("u", "u"), ("s", "s")):
                if k in marks and t.strip() and not (k == "u" and url):
                    t = f"<{tag}>{t}</{tag}>"
            if v:
                t = f"<{v}>{t}</{v}>"
            if colour:
                t = f'<span style="color:{colour}">{t}</span>'
            res += f'<a href="{esc(url)}">{t}</a>' if url else t
        para.clear()
        return res

    def block() -> str:
        lists = here()
        b = body()
        if not re.sub(r"<(?!img)[^>]*>|\s", "", b):
            return "".join(re.findall(r'<a id="[^"]*"></a>', b))
        s = styles.get(st["sty"], {})
        name = s.get("name", "")
        css = f' style="text-align:{st["jc"]}"' if st["jc"] else ""
        m = re.fullmatch(r"heading (\d)", name)
        level = int(m[1]) if m else st["ol"] + 1 if st["ol"] < 6 else s.get("ol", 9) + 1 if s.get("ol", 9) < 6 else 0
        if name.startswith("toc "):
            return lists.end() + f'<p class="mv-mute mv-toc">{b}</p>'
        if name == "title" or level:
            b = re.sub(r"</?strong>|</?span[^>]*>", "", b)
            tag = "h1" if name == "title" else f"h{min(6, level)}"
            return lists.end() + f"<{tag}{css}>{b}</{tag}>"
        if st["ls"]:
            fmt = listinfo.get(overrides.get(st["ls"], -1), {}).get(st["lv"], "")
            return lists.item(str(st["ls"]), st["lv"], fmt, 1, f"<p{css}>{b}</p>")
        return lists.end() + f"<p{css}>{b}</p>"

    def here() -> _Lists:
        return inner if st["tbl"] else lists

    def end_table() -> None:
        if rows:
            out.append(lists.end() + f'<table class="mv-grid"><tbody>{"".join(rows)}</tbody></table>')
            rows.clear()

    def end_par() -> None:
        flush_raw()
        if saved:  # inside a footnote
            if para:
                para.append(("html", " "))
        elif st["tbl"]:
            cell.append(block())
        else:
            if para or rows:
                end_table()
            b = block()
            if b:
                out.append(b)

    curlist: list[Any] = [0, -1]  # list id, level while the list table is read
    pos, n = 0, len(data)
    while pos < n:
        m = _RTF.match(data, pos)
        if not m:
            pos += 1
            continue
        pos = m.end()
        word, num, hexa, sym, brace, plain = m.groups()
        if brace == b"{":
            flush_raw()
            stack.append(dict(st))
            if len(stack) > 500:
                raise BookError("This RTF file is damaged: its groups are nested too deeply.")
            continue
        if brace == b"}":
            flush_raw()
            if not stack:
                break
            was, st_new = st, stack.pop()
            if pict is not None and was["dest"] == "pict" and st_new["dest"] != "pict":
                digits = re.sub(rb"[^0-9a-fA-F]", b"", b"".join(pict["hex"])).decode()
                blob = bytes(pict["bin"]) or bytes.fromhex(digits[:len(digits) // 2 * 2])
                key = doc.add(blob) if pict["ok"] and blob else ""
                if not key:
                    doc.limit("Pictures in a format browsers cannot show (for example WMF or EMF drawings) are only named.")
                para.append(("html", f'<img src="{key}" alt=""/>'))
                pict = None
            if was["dest"] == "styledef" and text_dest.get("styledef", "").strip():
                styles[was["sty"]] = {"name": text_dest.pop("styledef", "").strip().rstrip(";").strip().lower(), "ol": was["ol"]}
            if was["dest"] == "fontdef" and st_new["dest"] != "fontdef":
                text_dest.pop("fontdef", None)
            if was["dest"] == "fld" and st_new["dest"] != "fld":
                u = re.search(r'HYPERLINK\s+(?:\\l\s+)?"([^"]+)"', text_dest.pop("fld", ""))
                if field_url and u:
                    field_url[-1] = ("#" if "\\l" in u[0] else "") + u[1]
            if was["dest"] == "bkm" and st_new["dest"] != "bkm":
                para.append(("html", f'<a id="{esc(text_dest.pop("bkm", "").strip())}"></a>'))
            if was.get("isfield") and not st_new.get("isfield") and field_url:
                field_url.pop()
            if was.get("isnote") and not st_new.get("isnote") and saved:
                words = body()
                before, ident = saved.pop()
                para[:] = before
                if words.strip():
                    notes.append((ident, words))
                    para.append(("html", f'<a epub:type="noteref" href="#{ident}"><sup>{len(notes)}</sup></a>'))
            st = st_new
            continue
        if plain is not None:
            t = plain.replace(b"\r", b"").replace(b"\n", b"")
            if skip and t:
                k = min(skip, len(t))
                t, skip = t[k:], skip - k
            if pict is not None and st["dest"] == "pict":
                pict["hex"].append(t)
            elif t:
                raw += t
            continue
        if hexa is not None:
            if skip:
                skip -= 1
            else:
                raw.append(int(hexa, 16))
            continue
        if sym is not None:
            if sym == b"*":
                # An unknown optional destination is skipped; the known ones follow as words.
                nxt = _RTF.match(data, pos)
                w = (nxt.group(1) or b"").decode() if nxt else ""
                if w not in ("bkmkstart", "shppict", "listtable", "listoverridetable", "cs", "fldinst", "picprop"):
                    st["dest"] = "skip"
            elif sym in (b"\n", b"\r"):
                end_par()
            else:
                flush_raw()
                c = sym.decode("latin-1")
                put(_RTF_CHAR.get(c, c if c in "\\{}" else ""))
            continue
        w, v = word.decode(), int(num) if num is not None else None
        if w == "u" and v is not None:
            if raw:
                flush_raw()
            code = v & 0xFFFF
            if 0xD800 <= code < 0xDC00:
                text_dest["_hi"] = chr(code)
            elif 0xDC00 <= code < 0xE000 and "_hi" in text_dest:
                hi = ord(text_dest.pop("_hi"))
                put(chr(0x10000 + ((hi - 0xD800) << 10) + code - 0xDC00))
            else:
                put(chr(code) if code < 0xF000 or code > 0xF0FF else "•")
            skip = st["uc"]
            continue
        if w == "bin":
            size = max(0, v or 0)
            if pict is not None:
                pict["bin"] = data[pos:pos + size]
            pos += size
            continue
        if raw:
            flush_raw()
        skip = 0
        if w in _RTF_CHAR:
            put(_RTF_CHAR[w])
        elif w == "par":
            end_par()
        elif w in ("page", "sect"):
            end_par()
            if not st["dest"] and not st["tbl"]:
                out.append(lists.end() + '<hr class="mv-page"/>')
        elif w == "pard":
            st.update(jc="", ol=9, ls=0, lv=0, tbl=0, sty=0)
        elif w == "plain":
            st.update(b=0, i=0, u=0, s=0, v="", hide=0, cf=0, f=None)
        elif w in ("b", "i"):
            st[w] = 0 if v == 0 else 1
        elif w in ("ul", "uld", "uldb", "ulw"):
            st["u"] = 0 if v == 0 else 1
        elif w == "ulnone":
            st["u"] = 0
        elif w in ("strike", "striked"):
            st["s"] = 0 if v == 0 else 1
        elif w in ("super", "sub"):
            st["v"] = "" if v == 0 else w[:3] if w == "sub" else "sup"
        elif w == "nosupersub":
            st["v"] = ""
        elif w == "v":
            st["hide"] = 0 if v == 0 else 1
        elif w == "f" and v is not None:
            st["f"] = v
        elif w == "fcharset" and st["dest"] == "fontdef" and st["f"] is not None:
            fonts[st["f"]] = _CHARSET.get(v or 0, "cp1252") if v != 2 else "cp1252"
        elif w == "ansicpg" and v:
            try:
                b"".decode(f"cp{v}")
                codepage = f"cp{v}" if v != 65001 else "utf-8"
            except LookupError:
                pass
        elif w == "deff":
            deff = v or 0
        elif w == "uc":
            st["uc"] = max(0, v or 0)
        elif w in ("s", "cs", "ts", "ds") and v is not None:
            if w == "s" or st["dest"] == "styledef":
                st["sty"] = v if w == "s" else -1
        elif w == "outlinelevel" and v is not None:
            st["ol"] = v
        elif w in ("qc", "qr", "qj", "ql"):
            st["jc"] = {"qc": "center", "qr": "right", "qj": "justify", "ql": ""}[w]
        elif w == "cf":
            st["cf"] = v or 0
        elif w == "intbl":
            st["tbl"] = 1
        elif w == "ls" and st["dest"] == "lover":
            overrides[v or 0] = curlist[0]
        elif w == "ls":
            st["ls"] = v or 0
        elif w == "ilvl":
            st["lv"] = min(8, v or 0)
        elif w == "cell":
            b = block()
            cells.append("".join([*cell, b]) + inner.end())
            cell.clear()
        elif w == "row":
            if cells:
                rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
            cells.clear()
        elif w == "fonttbl":
            st["dest"] = "fontdef"
        elif w == "stylesheet":
            st["dest"] = "styledef"
            st["sty"] = 0
        elif w == "colortbl":
            end = data.find(b"}", pos)
            colors = []
            for part in data[pos:end].split(b";")[:-1]:
                rgb = [int(x) for x in re.findall(rb"\\(?:red|green|blue)(\d+)", part)]
                colors.append("#%02x%02x%02x" % tuple(rgb[:3]) if len(rgb) >= 3 and rgb[:3] != [0, 0, 0] else "")
            st["dest"] = "skip"
            pos = end
        elif w == "listtable":
            st["dest"] = "ltab"
        elif w == "list" and st["dest"] == "ltab":
            curlist = [0, -1]
            text_dest["_l"] = "x"
            levels: dict[int, str] = {}
            listinfo[-1] = levels
        elif w == "listlevel":
            curlist[1] += 1
        elif w in ("levelnfc", "levelnfcn") and st["dest"] == "ltab":
            listinfo.setdefault(-1, {})[curlist[1]] = {0: "1", 1: "I", 2: "i", 3: "A", 4: "a", 23: "", 255: ""}.get(v or 0, "1")
        elif w == "listid" and st["dest"] == "ltab":
            listinfo[v or 0] = listinfo.pop(-1, {})
        elif w == "listoverridetable":
            st["dest"] = "lover"
        elif w == "listid" and st["dest"] == "lover":
            curlist = [v or 0, -1]
        elif w == "info":
            st["dest"] = "skip"
            st["ininfo"] = 1
        elif w in ("title", "author") and st.get("ininfo"):
            st["dest"] = w
        elif w == "pict":
            if not st["dest"]:
                st["dest"], pict = "pict", {"hex": [], "bin": b"", "ok": False}
        elif w in ("pngblip", "jpegblip") and pict is not None:
            pict["ok"] = True
        elif w == "field":
            st["isfield"] = len(field_url) + 1
            field_url.append(None)
        elif w == "fldinst":
            st["dest"] = "fld"
        elif w == "bkmkstart":
            st["dest"] = "bkm"
        elif w == "footnote" and not st["dest"]:
            saved.append((list(para), f"n-{len(notes) + 1}"))
            para.clear()
            st["isnote"] = len(saved)
        elif w == "chftn":
            pass
        elif w == "shptxt" or w == "shppict":
            st["dest"] = ""
        elif w in _RTF_SKIP:
            st["dest"] = "skip"
    end_par()
    end_table()
    out.append(lists.end())
    doc.title = text_dest.get("title", "").strip()
    doc.author = text_dest.get("author", "").strip()
    doc.sections = ["".join(out) + _notes_html(notes)]
    if re.search(rb"\\(header|footer)[lrf]?\b", data):
        doc.limit("Page headers and footers are left out.")
    return doc


# ----------------------------------------------------------------- DOC (Word 97)
def _ole(data: bytes) -> dict[str, bytes]:
    """The streams of an OLE file. Chains are bounded by the size of the file."""
    try:
        shift, mshift = struct.unpack_from("<HH", data, 30)
        if shift not in (9, 12) or mshift != 6:
            raise BookError("This DOC file is damaged.")
        size, per = 1 << shift, (1 << shift) // 4
        nfat, dirstart = struct.unpack_from("<I", data, 44)[0], struct.unpack_from("<I", data, 48)[0]
        cutoff, ministart, _n, difstart, ndif = struct.unpack_from("<IIIII", data, 56)
        sect = lambda i: data[(i + 1) << shift:(i + 2) << shift]  # noqa: E731
        limit = len(data) // size + 1
        dif = list(struct.unpack_from("<109I", data, 76))
        seen = 0
        while difstart < 0xFFFFFFFA and seen < min(ndif, limit):
            block = struct.unpack(f"<{per}I", sect(difstart))
            dif += block[:-1]
            difstart = block[-1]
            seen += 1
        fat: list[int] = []
        for i in [x for x in dif if x < 0xFFFFFFFA][:min(nfat, limit)]:
            fat += struct.unpack(f"<{per}I", sect(i))

        def chain(i: int, table: list[int], get: Any, most: int) -> bytes:
            parts = []
            while i < 0xFFFFFFFA and len(parts) < most and i < len(table):
                parts.append(get(i))
                i = table[i]
            return b"".join(parts)

        entries = chain(dirstart, fat, sect, limit)
        minifat_raw = chain(ministart, fat, sect, limit)
        minifat = list(struct.unpack(f"<{len(minifat_raw) // 4}I", minifat_raw[:len(minifat_raw) // 4 * 4]))
        out: dict[str, bytes] = {}
        mini = b""
        for o in range(0, len(entries) - 127, 128):
            e = entries[o:o + 128]
            ln = struct.unpack_from("<H", e, 64)[0]
            name = e[:max(0, ln - 2)].decode("utf-16-le", "replace")
            start, length = struct.unpack_from("<II", e, 116)
            if e[66] == 5:
                mini = chain(start, fat, sect, limit)[:length]
            elif e[66] == 2 and name not in out:
                out[name] = (chain(start, minifat, lambda i: mini[i << 6:(i + 1) << 6], len(mini) // 64 + 1) if length < cutoff
                             else chain(start, fat, sect, limit))[:length]
        return out
    except (struct.error, IndexError) as e:
        raise BookError("This DOC file is damaged.") from e


def _sprms(b: bytes) -> dict[int, bytes]:
    out, i = {}, 0
    while i + 2 <= len(b):
        op = struct.unpack_from("<H", b, i)[0]
        i += 2
        size = (1, 1, 2, 4, 2, 2, -1, 3)[op >> 13]
        if size < 0:
            if i >= len(b):
                break
            if op == 0xD608 and i + 2 <= len(b):
                size = struct.unpack_from("<H", b, i)[0] - 1
                i += 2
            else:
                size = b[i]
                i += 1
        out[op] = b[i:i + size]
        i += max(0, size)
    return out


def parse_doc(data: bytes) -> Doc:
    ole = _ole(data)
    if "EncryptedPackage" in ole:
        raise BookError("This file is password-protected; MangaVerse cannot read protected books.")
    w = ole.get("WordDocument")
    if not w or len(w) < 0x400:
        raise BookError("This is not a Word document (another kind of Office file).")
    try:
        return _doc(w, ole)
    except (struct.error, IndexError, ValueError, OverflowError) as e:
        if isinstance(e, BookError):
            raise
        raise BookError("This DOC file is damaged, or made by a Word version older than 97. "
                        "Open it in a word processor and save it as DOCX.") from e


def _doc(w: bytes, ole: dict[str, bytes]) -> Doc:
    u32 = lambda o: struct.unpack_from("<I", w, o)[0]  # noqa: E731
    ident, nfib = struct.unpack_from("<HH", w, 0)
    flags = struct.unpack_from("<H", w, 0x0A)[0]
    if ident != 0xA5EC or nfib < 0xC0:
        raise BookError("This DOC file was made by a Word version older than 97. Open it in a word processor and save it as DOCX.")
    if flags & 0x0100:
        raise BookError("This DOC file is password-protected; MangaVerse cannot read protected books.")
    tbl = ole.get("1Table" if flags & 0x0200 else "0Table", b"")
    doc = Doc()
    clx = tbl[u32(0x1A2):u32(0x1A2) + u32(0x1A6)]
    i = 0
    while i < len(clx) and clx[i] == 1:
        i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
    if i >= len(clx) or clx[i] != 2:
        raise BookError("This DOC file is damaged: its text cannot be found.")
    plc = clx[i + 5:i + 5 + struct.unpack_from("<I", clx, i + 1)[0]]
    n = (len(plc) - 4) // 12
    cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
    chars: list[str] = []
    fcs: list[int] = []
    for k in range(n):
        fc = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * k + 2)[0]
        count = cps[k + 1] - cps[k]
        if not 0 <= count <= len(w):
            raise BookError("This DOC file is damaged.")
        if fc & 0x40000000:
            start = (fc & 0x3FFFFFFF) // 2
            chars += w[start:start + count].decode("cp1252", "replace")
            fcs += range(start, start + count)
        else:
            raw = w[fc:fc + 2 * count]
            # one entry per UTF-16 unit, so positions stay right
            chars += [chr(x) for x in struct.unpack(f"<{len(raw) // 2}H", raw[:len(raw) // 2 * 2])]
            fcs += range(fc, fc + 2 * count, 2)
    main, ftn, hdd, _mcr, atn, edn = (u32(o) for o in (0x4C, 0x50, 0x54, 0x58, 0x5C, 0x60))

    def fkp(at: int, size: int, paps: bool) -> list[tuple[int, int, bytes]]:
        b = tbl[at:at + size]
        k = (len(b) - 4) // 8
        out = []
        for pn in struct.unpack_from(f"<{k}I", b, 4 * (k + 1)) if k > 0 else ():
            pg = w[(pn & 0x3FFFFF) * 512:(pn & 0x3FFFFF) * 512 + 512]
            if len(pg) < 512:
                continue
            run = pg[511]
            fc = struct.unpack_from(f"<{run + 1}I", pg, 0)
            for x in range(run):
                o = pg[4 * (run + 1) + x * (13 if paps else 1)] * 2
                body = b""
                if o:
                    if paps:
                        cb = pg[o]
                        body = pg[o + 1:o + 2 * cb] if cb else pg[o + 2:o + 2 + 2 * pg[o + 1]]
                    else:
                        body = pg[o + 1:o + 1 + pg[o]]
                out.append((fc[x], fc[x + 1], body))
        return sorted(out)

    import bisect

    paps, chps = fkp(u32(0x102), u32(0x106), True), fkp(u32(0xFA), u32(0xFE), False)
    pk, ck = [p[0] for p in paps], [c[0] for c in chps]

    def find(rows: list[Any], keys: list[int], fc: int) -> bytes:
        j = bisect.bisect_right(keys, fc) - 1
        return rows[j][2] if j >= 0 and rows[j][0] <= fc < rows[j][1] else b""

    # styles: which numbers are headings, title, table of contents
    sty: dict[int, int] = {}
    s = tbl[u32(0xA2):u32(0xA2) + u32(0xA6)]
    if len(s) > 6:
        o = 2 + struct.unpack_from("<H", s, 0)[0]
        for k in range(struct.unpack_from("<H", s, 2)[0]):
            if o + 2 > len(s):
                break
            cb = struct.unpack_from("<H", s, o)[0]
            if cb >= 2:
                sty[k] = struct.unpack_from("<H", s, o + 2)[0] & 0xFFF
            o += 2 + cb + (cb & 1)
    nfc = _doc_lists(tbl, w)
    refs = [struct.unpack_from("<I", tbl, u32(0xAA) + 4 * k)[0] for k in range((u32(0xAE) - 4) // 6 if u32(0xAE) > 4 else 0)]
    ends = [struct.unpack_from("<I", tbl, u32(0x20A) + 4 * k)[0] for k in range((u32(0x20E) - 4) // 6 if u32(0x20E) > 4 else 0)]
    spans: dict[int, tuple[str, int, int]] = {}
    for kind, at, first, plcat in (("f", refs, main, 0xB2), ("e", ends, main + ftn + hdd + atn, 0x212)):
        for k, cp in enumerate(at):
            a, b = struct.unpack_from("<II", tbl, u32(plcat) + 4 * k)
            spans[cp] = (f"n-{kind}{k + 1}", first + a, first + b)
    used: list[tuple[str, str]] = []
    dat = ole.get("Data", b"")

    def text(a: int, b: int) -> str:
        """Characters with their look; fields show their result only."""
        out, buf, now, depth = "", [], (), []
        link = ""

        def flush() -> None:
            nonlocal out, buf
            if buf:
                t = esc("".join(buf).encode("utf-16", "surrogatepass").decode("utf-16", "replace"))
                for tag in now:
                    if t.strip():
                        t = f"<{tag}>{t}</{tag}>"
                out += f'<a href="{esc(link)}">{t}</a>' if link and t.strip() else t
                buf = []

        for cp in range(a, min(b, len(chars))):
            c = chars[cp]
            o = ord(c)
            if o == 0x13:
                flush()
                depth.append(["", False])
                continue
            if o == 0x14 and depth:
                depth[-1][1] = True
                m = re.search(r'HYPERLINK\s+(\\l\s+)?"([^"]+)"', depth[-1][0])
                link = ("#" if m[1] else "") + m[2] if m else link
                continue
            if o == 0x15 and depth:
                flush()
                if "HYPERLINK" in depth.pop()[0]:
                    link = ""
                continue
            if depth and not depth[-1][1]:
                depth[-1][0] += c
                continue
            sp = _sprms(find(chps, ck, fcs[cp]))
            if sp.get(0x083C, b"\0")[:1] == b"\1" or sp.get(0x0800, b"\0")[:1] == b"\1":  # hidden, or marked as deleted
                continue
            if o == 1 and 0x6A03 in sp and len(sp[0x6A03]) == 4:
                flush()
                at = struct.unpack("<I", sp[0x6A03])[0]
                size = struct.unpack_from("<I", dat, at)[0] if at + 4 <= len(dat) else 0
                blob = dat[at:at + min(size, 60_000_000)]
                p, j = blob.find(b"\x89PNG\r\n\x1a\n"), blob.find(b"\xff\xd8\xff")
                key = doc.add(blob[p:blob.find(b"IEND", p) + 8]) if p >= 0 else doc.add(blob[j:blob.rfind(b"\xff\xd9") + 2]) if j >= 0 else ""
                out += f'<img src="{key}" alt=""/>'
                continue
            if o == 2 and cp in spans:
                flush()
                name, x, y = spans[cp]
                words = text(x, y).strip()
                if words:
                    used.append((name, words))
                    out += f'<a epub:type="noteref" href="#{name}"><sup>{len(used)}</sup></a>'
                continue
            if o in (0x08,):
                doc.limit("Drawings that float over the text are left out.")
            c = {0x09: "\u2003", 0x0B: "\u2028", 0x1E: "\u2011", 0x1F: "\u00ad", 0xA0: "\u00a0"}.get(o, c if o >= 32 else "")
            if not c:
                continue
            look = tuple(t for t, code in (("strong", 0x0835), ("em", 0x0836)) if sp.get(code, b"\0")[:1] in (b"\1", b"\x81"))
            if sp.get(0x2A3E, b"\0")[:1] not in (b"\0", b"") and not link:
                look += ("u",)
            if sp.get(0x0837, b"\0")[:1] == b"\1":
                look += ("s",)
            iss = sp.get(0x2A48, b"\0")[:1]
            look += ("sup",) if iss == b"\1" else ("sub",) if iss == b"\2" else ()
            if look != now:
                flush()
                now = look
            buf.append(c)
        flush()
        return out

    out: list[str] = []
    lists = _Lists()
    cells: list[str] = []
    cell: list[str] = []
    rows: list[str] = []
    a = 0
    for cp in range(min(main, len(chars))):
        o = ord(chars[cp])
        if o not in (0x0D, 0x07, 0x0C):
            continue
        pap = find(paps, pk, fcs[cp])
        istd = struct.unpack_from("<H", pap)[0] if len(pap) >= 2 else 0
        sp = _sprms(pap[2:])
        body = re.sub(r"^(<\w+>)?\s*(</\w+>)?$", "", text(a, cp))
        a = cp + 1
        table = sp.get(0x2416, b"\0")[:1] == b"\1"
        if o == 0x07 and sp.get(0x2417, b"\0")[:1] == b"\1":
            rows.append("<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
            cells = []
            continue
        if rows and not table:
            out.append(f'<table class="mv-grid"><tbody>{"".join(rows)}</tbody></table>')
            rows = []
        if table:
            out.append(lists.end())
            cell.append(f"<p>{body}</p>" if body else "")
            if o == 0x07:
                cells.append("".join(cell))
                cell = []
            continue
        kind = sty.get(istd, 0)
        jc = (sp.get(0x2461) or sp.get(0x2403) or b"\0")[:1]
        css = {b"\1": ' style="text-align:center"', b"\2": ' style="text-align:right"'}.get(jc, "")
        ilfo = struct.unpack("<h", sp[0x460B][:2])[0] if len(sp.get(0x460B, b"")) >= 2 else 0
        lvl = min(8, sp.get(0x260A, b"\0")[0])
        if body:
            if 1 <= kind <= 9 or kind == 62:
                tag = "h1" if kind == 62 else f"h{min(6, kind)}"
                out.append(lists.end() + f"<{tag}{css}>{re.sub(r'</?strong>', '', body)}</{tag}>")
            elif 19 <= kind <= 27:
                out.append(lists.end() + f'<p class="mv-mute mv-toc">{body}</p>')
            elif ilfo > 0:
                out.append(lists.item(str(ilfo), lvl, nfc.get((ilfo, lvl), ""), 1, f"<p{css}>{body}</p>"))
            else:
                out.append(lists.end() + f"<p{css}>{body}</p>")
        if o == 0x0C:
            out.append(lists.end() + '<hr class="mv-page"/>')
    if rows:
        out.append(f'<table class="mv-grid"><tbody>{"".join(rows)}</tbody></table>')
    tail = text(a, main)
    if tail.strip():
        out.append(lists.end() + f"<p>{tail}</p>")
    out.append(lists.end())
    doc.sections = ["".join(out) + _notes_html(used)]
    doc.title, doc.author = _doc_info(ole.get("\x05SummaryInformation", b""))
    doc.limit("Old Word format (.doc): text, headings, lists, tables, notes and most pictures are kept; fonts, colours, "
              "merged table cells and page headers are not.")
    return doc


def _doc_lists(tbl: bytes, w: bytes) -> dict[tuple[int, int], str]:
    """(list of a paragraph, level) -> number format ('' = bullets)."""
    out: dict[tuple[int, int], str] = {}
    try:
        o, size, lfo = *struct.unpack_from("<II", w, 0x2E2), struct.unpack_from("<I", w, 0x2EA)[0]
        if not size:
            return out
        k = struct.unpack_from("<H", tbl, o)[0]
        lst = [(struct.unpack_from("<I", tbl, o + 2 + 28 * i)[0], tbl[o + 2 + 28 * i + 26] & 1) for i in range(k)]
        p = o + 2 + 28 * k
        fmt: dict[int, dict[int, str]] = {}
        for ident, simple in lst:
            for lv in range(1 if simple else 9):
                nfc, chpx, papx = tbl[p + 4], tbl[p + 24], tbl[p + 25]
                p += 28 + chpx + papx
                p += 2 + 2 * struct.unpack_from("<H", tbl, p)[0]
                fmt.setdefault(ident, {})[lv] = {0: "1", 1: "I", 2: "i", 3: "A", 4: "a", 23: "", 255: ""}.get(nfc, "1")
        for i in range(struct.unpack_from("<I", tbl, lfo)[0]):
            for lv, f in fmt.get(struct.unpack_from("<I", tbl, lfo + 4 + 16 * i)[0], {}).items():
                out[(i + 1, lv)] = f
    except (struct.error, IndexError):
        pass
    return out


def _doc_info(s: bytes) -> tuple[str, str]:
    try:
        o = struct.unpack_from("<I", s, 44)[0]
        props = dict(struct.unpack_from("<II", s, o + 8 + 8 * i) for i in range(min(50, struct.unpack_from("<I", s, o + 4)[0])))
        cp = struct.unpack_from("<h", s, o + props[1] + 4)[0] & 0xFFFF if 1 in props else 1252

        def get(i: int) -> str:
            if i not in props:
                return ""
            n = struct.unpack_from("<I", s, o + props[i] + 4)[0]
            return s[o + props[i] + 8:o + props[i] + 8 + min(n, 1000)].decode("utf-8" if cp == 65001 else f"cp{cp}", "replace").split("\0")[0].strip()

        return get(2), get(4)
    except (struct.error, LookupError):
        return "", ""


# --------------------------------------------------------------- HTML, Markdown
def decode_html(data: bytes) -> str:
    from .books import decode_text_file

    if data[:3] != b"\xef\xbb\xbf" and data[:2] not in (b"\xff\xfe", b"\xfe\xff"):
        m = re.search(rb"<(?:meta|\?xml)[^>]*?(?:charset|encoding)\s*=\s*[\"']?\s*([\w-]+)", data[:4096], re.I)
        if m:
            try:
                name = m[1].decode().lower()
                return data.decode({"gb2312": "gb18030", "shift_jis": "cp932", "iso-8859-1": "cp1252", "ks_c_5601-1987": "cp949"}.get(name, name), "replace" if name != "utf-8" else "strict")
            except (LookupError, UnicodeDecodeError):
                pass
    return decode_text_file(data)


def _inline_pictures(doc: Doc, text: str) -> str:
    """data: pictures become ordinary ones; others are not in a single file."""
    def one(m: re.Match[str]) -> str:
        try:
            return m[1] + (doc.add(base64.b64decode(re.sub(r"\s|%0[aAdD]", "", m[3]))) or "none") + m[4]
        except ValueError:
            return m[0]
    return re.sub(r"""(<img\b[^>]*?\bsrc\s*=\s*(["']))data:image/[\w.+-]+;base64,([^"']+)(\2)""", one, text, flags=re.I | re.S)


def parse_html_file(data: bytes) -> Doc:
    doc = Doc()
    text = _inline_pictures(doc, decode_html(data))
    m = re.search(r"<title[^>]*>(.*?)</title>", text, re.I | re.S)
    doc.title = re.sub(r"\s+", " ", html.unescape(m[1])).strip() if m else ""
    m = re.search(r"""<meta[^>]*name\s*=\s*["']?author["']?[^>]*content\s*=\s*["']([^"']*)""", text, re.I)
    doc.author = html.unescape(m[1]).strip() if m else ""
    m = re.search(r"<html[^>]*\blang\s*=\s*[\"']?([\w-]+)", text, re.I)
    doc.language = m[1] if m else ""
    # Word leaves its own instructions between conditional comments.
    doc.sections = [re.sub(r"<!--\[if.*?<!\[endif\]-->|<!\[if[^>]*>|<!\[endif\]>", "", text, flags=re.S)]
    if "MsoNormal" in text:  # saved by Word: it marks titles, contents and notes only by its own class names
        s = doc.sections[0]
        s = re.sub(r"<p\b(?=[^>]*\bclass=[\"']?MsoTitle\b)([^>]*)>(.*?)</p>", r"<h1\1>\2</h1>", s, flags=re.S | re.I)
        s = re.sub(r"(<p\b[^>]*\bclass=)[\"']?(MsoToc\d)[\"']?", r'\1"\2 mv-mute"', s, flags=re.I)
        s = re.sub(r"<a\b(?=[^>]*\bhref=[\"']?#_(?:ftn|edn)\d)", '<a epub:type="noteref"', s, flags=re.I)
        doc.sections = [re.sub(r"<div\b(?=[^>]*\bid=[\"']?(?:ftn|edn)\d)", '<div epub:type="footnote"', s, flags=re.I)]
    if re.search(r"""<img\b[^>]*\bsrc\s*=\s*["']?(?!data:|img\d+\.)[^"'>\s]""", text, re.I):
        doc.limit("A single HTML file does not contain its pictures: they are only named. An EPUB or DOCX of the same text has them inside.")
    return doc


def parse_markdown(data: bytes) -> Doc:
    from .books import decode_text_file

    text = decode_text_file(data)
    doc = Doc()
    m = re.match(r"---\s*\n(.*?)\n(?:---|\.\.\.)\s*\n", text, re.S)
    if m and ":" in m[1]:  # front matter: about the text, not part of it
        for k in ("title", "author", "language", "lang"):
            x = re.search(rf"^{k}\s*:\s*[\"']?(.*?)[\"']?\s*$", m[1], re.M | re.I)
            if x and x[1]:
                setattr(doc, "language" if k == "lang" else k, x[1])
        text = text[m.end():]
    try:
        from markdown_it import MarkdownIt
    except ImportError as e:
        raise BookError("Markdown needs the package markdown-it-py. Run setup again (pip install -r backend/requirements.txt).") from e
    out = MarkdownIt("commonmark", {"html": True}).enable(["table", "strikethrough"]).render(text)
    doc.sections = [_inline_pictures(doc, out.replace("<table>", '<table class="mv-grid">'))]
    if re.search(r"<img\b", doc.sections[0]) and not doc.assets:
        doc.limit("A Markdown file does not contain its pictures: they are only named.")
    return doc


# ------------------------------------------------------------------------- FB2
def parse_fb2(data: bytes, *, zipped: bool = False) -> Doc:
    if zipped:
        z = _open(data, "FB2")
        name = next(n for n in z.namelist() if n.lower().endswith(".fb2"))
        if z.getinfo(name).file_size > MAX_XML:
            raise BookError("This FB2 file is too large to open safely.")
        data = z.read(name)
    if b"<!ENTITY" in data:
        raise BookError("Not a safe FB2 file: it declares XML entities.")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as e:
        raise BookError(f"This FB2 file is damaged ({e}).") from e
    doc = Doc()
    pics: dict[str, str] = {}
    for b in root:
        if _local(b.tag) == "binary":
            try:
                pics[b.get("id", "")] = doc.add(base64.b64decode(re.sub(r"\s", "", b.text or "")))
            except ValueError:
                pass
    info = _kid(root, "description", "title-info")
    doc.title = ("".join(_kid(info, "book-title").itertext()) if _kid(info, "book-title") is not None else "").strip()
    a = _kid(info, "author")
    doc.author = " ".join((x.text or "").strip() for x in (a if a is not None else []) if _local(x.tag) in ("first-name", "middle-name", "last-name") and x.text)
    doc.language = ("".join(_kid(info, "lang").itertext()) if _kid(info, "lang") is not None else "").strip()
    img = lambda x: f'<img src="{pics.get(_get(x, "href").lstrip("#"), "")}" alt="{esc(x.get("alt", ""))}"/>'  # noqa: E731
    cover = _kid(info, "coverpage", "image")
    if cover is not None:
        doc.cover = pics.get(_get(cover, "href").lstrip("#"), "")
    inl = {"emphasis": "em", "strong": "strong", "strikethrough": "s", "sub": "sub", "sup": "sup", "code": "code"}
    notes: dict[str, str] = {}
    used: list[tuple[str, str]] = []

    def inline(el: ET.Element) -> str:
        out = esc(el.text or "")
        for c in el:
            k = _local(c.tag)
            if k == "a":
                ref = _get(c, "href").lstrip("#")
                if ref in notes:
                    used.append((f"n-{ref}", notes[ref]))
                    out += f'<a epub:type="noteref" href="#n-{esc(ref)}"><sup>{esc("".join(c.itertext())) or len(used)}</sup></a>'
                else:
                    out += f'<a href="{esc(_get(c, "href"))}">{inline(c)}</a>'
            elif k == "image":
                out += img(c)
            else:
                out += f"<{inl[k]}>{inline(c)}</{inl[k]}>" if k in inl else inline(c)
            out += esc(c.tail or "")
        return out

    def blocks(el: ET.Element, depth: int) -> str:
        out = f'<a id="{esc(el.get("id"))}"></a>' if el.get("id") else ""
        for c in el:
            k = _local(c.tag)
            if k == "title":
                out += f"<h{min(6, depth)}>" + " ".join(inline(p) for p in c if _local(p.tag) == "p") + f"</h{min(6, depth)}>"
            elif k == "section":
                out += blocks(c, depth + 1)
            elif k in ("p", "text-author", "date"):
                out += f"<p>{inline(c)}</p>"
            elif k == "v":
                out += f"<p>{inline(c)}</p>"
            elif k == "subtitle":
                out += f"<h{min(6, depth + 1)}>{inline(c)}</h{min(6, depth + 1)}>"
            elif k in ("epigraph", "cite", "annotation", "poem", "stanza"):
                out += f"<blockquote>{blocks(c, depth)}</blockquote>" if k != "stanza" else f"<div>{blocks(c, depth)}</div>"
            elif k == "image":
                out += f"<div>{img(c)}</div>"
            elif k == "table":
                out += '<table class="mv-grid"><tbody>' + "".join("<tr>" + "".join(f"<td>{inline(d)}</td>" for d in r) + "</tr>" for r in c) + "</tbody></table>"
        return out

    bodies = [b for b in root if _local(b.tag) == "body"]
    for b in bodies[1:]:
        if b.get("name") in ("notes", "comments"):
            for s in b.iter():
                if _local(s.tag) == "section" and s.get("id"):
                    notes[s.get("id", "")] = " ".join(inline(p) for p in s if _local(p.tag) == "p")
    for b in bodies:
        if b.get("name") in ("notes", "comments") and b is not bodies[0]:
            continue
        lead = "".join(blocks_one for blocks_one in [blocks(_only(b, lambda k: k != "section"), 1)])
        if lead.strip():
            doc.sections.append(lead)
        for s in b:
            if _local(s.tag) == "section":
                used.clear()
                body = blocks(s, 2)
                doc.sections.append(body + _notes_html(used))
    if not doc.sections:
        raise BookError("This FB2 file has no text.")
    return doc


def _only(el: ET.Element, keep: Any) -> ET.Element:
    out = ET.Element(el.tag)
    out.extend([c for c in el if keep(_local(c.tag))])
    return out
