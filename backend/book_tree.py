"""A book page as a safe tree, for the visual Books Reader (27 Dec).

The reader never gets HTML. It gets a tree of a fixed list of tags with a fixed
list of attributes, and builds the page from it, so nothing inside a book can
run, load something from outside, or cover the app's own buttons.

Every piece of text carries the number of the paragraph it belongs to. The
numbers come from the same class that made the text for narration
(``books._TextExtractor``), so what is seen, read aloud, marked and saved is
always the same paragraph.
"""
from __future__ import annotations

import base64
import html as _html
import posixpath
import re
from typing import Any, Callable
from urllib.parse import unquote

from .books import _norm, _TextExtractor

TAGS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl", "dt", "dd", "blockquote", "pre",
        "code", "em", "strong", "b", "i", "u", "s", "del", "ins", "sub", "sup", "small", "span", "a", "br", "hr",
        "img", "figure", "figcaption", "table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "section",
        "article", "aside", "header", "footer", "cite", "q", "abbr", "dfn", "var", "samp", "kbd", "ruby", "rt", "rp",
        "address", "wbr",
        "math", "mi", "mn", "mo", "ms", "mrow", "mfrac", "msup", "msub", "msubsup", "msqrt", "mroot", "mtext",
        "mtable", "mtr", "mtd", "mover", "munder", "munderover", "mspace", "mstyle", "mpadded", "mphantom"}
_AS = {"main": "div", "center": "div", "font": "span", "big": "span", "tt": "code", "strike": "s", "mark": "span",
       "nav": "div", "hgroup": "div", "time": "span", "bdi": "span", "bdo": "span", "details": "div", "summary": "div"}
_VOID = {"br", "hr", "img", "wbr", "col", "input", "meta", "link", "base", "embed", "source", "track", "param", "area",
         "image", "mspace", "frame", "keygen"}
#: Never shown, contents included.
_DROP = {"script", "style", "annotation", "annotation-xml", "title"}
_BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "dl", "dt", "dd", "blockquote", "pre",
           "table", "section", "article", "aside", "header", "footer", "figure", "figcaption", "hr", "address"}
_ENDS_P = _BLOCKS - {"li", "dt", "dd", "figcaption"}
_CLOSES = {"li": ({"li"}, {"ul", "ol"}), "dt": ({"dt", "dd"}, {"dl"}), "dd": ({"dt", "dd"}, {"dl"}),
           "tr": ({"tr", "td", "th"}, {"table"}), "td": ({"td", "th"}, {"tr", "table"}), "th": ({"td", "th"}, {"tr", "table"}),
           "tbody": ({"tr", "td", "th", "thead", "tbody"}, {"table"}), "tfoot": ({"tr", "td", "th", "tbody"}, {"table"})}
MAX_DEPTH = 70


class _T:
    """One piece of text: ``p`` = paragraph number, None = shown but not read."""
    __slots__ = ("s", "p")

    def __init__(self, s: str) -> None:
        self.s, self.p = s, None


class _N:
    __slots__ = ("t", "a", "c")

    def __init__(self, t: str, a: dict[str, Any] | None = None) -> None:
        self.t, self.a, self.c = t, a or {}, []


class TreeBuilder(_TextExtractor):
    """The narration text and the page, made in one pass."""

    def __init__(self, asset: Callable[[str], str | None] | None = None,
                 link: Callable[[str], dict[str, Any] | None] | None = None, *, fixed: bool = False) -> None:
        super().__init__()
        self.root = _N("root")
        self._stack = [self.root]
        self._asset = asset or (lambda ref: None)
        self._link = link or (lambda ref: None)
        self._fixed = fixed
        self._run: list[_T] = []
        self._note_run: list[_T] = []
        self._drop = 0
        self._svg: list[str] | None = None
        self._svg_names: list[str] = []
        self._svg_picture = False
        self.sheets: list[Any] = []   # ("link", href) / ("css", text), in document order
        self._css: list[str] | None = None
        self.viewport: tuple[float, float] | None = None
        self.pictures = 0

    # ---- numbering: exactly where the narration text is cut
    def _flush(self) -> None:
        n, run = len(self.paragraphs), self._run
        self._run = []
        super()._flush()
        if len(self.paragraphs) > n:
            for t in run:
                t.p = n

    # ---- the page
    def _push(self, node: _N, void: bool) -> None:
        self._stack[-1].c.append(node)
        if not void and len(self._stack) < MAX_DEPTH:
            self._stack.append(node)

    def _pop_to(self, names: set[str], stop: set[str]) -> None:
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].t in names:
                del self._stack[i:]
                return self._pop_to(names, stop)
            if self._stack[i].t in stop:
                return None
        return None

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "style":
            self._css = []
        elif tag == "link" and "stylesheet" in a.get("rel", "").lower() and "alternate" not in a.get("rel", "").lower():
            self.sheets.append(("link", a.get("href", "")))
        elif tag == "meta" and a.get("name", "").lower() == "viewport":
            w, h = (re.search(rf"{k}\s*=\s*([\d.]+)", a.get("content", "")) for k in ("width", "height"))
            if w and h:
                self.viewport = (float(w[1]), float(h[1]))
        if self._svg is not None:
            self._svg_open(tag, a)
        elif tag == "svg":
            self._svg, self._svg_names, self._svg_picture = [], [], False
            self._svg_open(tag, a)
        super().handle_starttag(tag, attrs)
        if self._svg is not None:
            return
        if tag in _DROP:
            if tag not in _VOID:
                self._drop += 1
            return
        if self._drop:
            return
        name = _AS.get(tag, tag)
        if name == "input" or name not in TAGS and name not in ("image",):
            return
        if name in _ENDS_P:
            self._pop_to({"p"}, {"table", "li", "blockquote", "div", "td", "th", "section", "aside", "figure", "root"})
        if name in _CLOSES:
            self._pop_to(*_CLOSES[name])
        node = _N("img" if name == "image" else name, self._attrs(name, tag, a))
        if node.t == "img" and not self._picture(node, a):
            return
        self._push(node, name in _VOID)

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID or self._svg is not None:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == "style" and self._css is not None:
            self.sheets.append(("css", "".join(self._css)))
            self._css = None
        notes = len(self.notes)
        super().handle_endtag(tag)
        if not self._note and self._note_run:
            if len(self.notes) > notes:
                for t in self._note_run:
                    t.p = -notes - 2  # the n-th note: placed behind the chapter when all is known
            self._note_run = []
        if self._svg is not None:
            self._svg_close(tag)
            return
        if tag in _DROP:
            self._drop = max(0, self._drop - 1)
            return
        if self._drop or tag in _VOID:
            return
        name = _AS.get(tag, tag)
        for i in range(len(self._stack) - 1, 0, -1):
            if self._stack[i].t == name:
                del self._stack[i:]
                return
            if name not in ("table", "div", "section", "article") and self._stack[i].t in ("td", "th", "table"):
                return  # a stray end tag inside a cell never closes the table

    def handle_data(self, data: str) -> None:
        skipped, ref, note, title = self._skip, bool(self._ref), bool(self._note), self._in_title
        silent = self._reading or bool(self._mute)
        super().handle_data(data)
        if self._css is not None:
            self._css.append(data)
        if self._svg is not None:
            self._svg.append(_html.escape(data))
            return
        if self._drop or title:
            return
        pre = any(n.t == "pre" for n in self._stack)
        text = data if pre else re.sub(r"[ \t\r\n\f]+", " ", data)
        if not text or (text == " " and self._stack[-1].t in ("root", "ul", "ol", "table", "tr", "tbody", "thead", "dl")):
            return
        t = _T(text)
        self._stack[-1].c.append(t)
        if note:
            self._note_run.append(t)
        elif not skipped and not ref and not silent and text.strip():
            self._run.append(t)

    # ---- drawings: a picture of their own (a picture cannot run or load anything)
    def _svg_open(self, tag: str, a: dict[str, str]) -> None:
        if tag == "image":
            ref = a.get("xlink:href") or a.get("href") or ""
            src = self._asset(ref) if ref else None
            if src:
                self._svg_picture = True
                self.pictures += 1
                self._stack[-1].c.append(_N("img", {"src": src, "alt": a.get("title", "")}))
        raw = self.get_starttag_text() or ""
        m = re.match(r"<\s*([\w:.-]+)", raw)
        name = m[1] if m else tag
        if tag in ("script", "foreignobject", "iframe"):
            name = "desc"
            raw = "<desc>"
        raw = re.sub(r"/\s*>$", ">", raw)
        if tag == "svg" and "xmlns=" not in raw:
            raw = re.sub(r"^<\s*[\w:.-]+", lambda x: x[0] + ' xmlns="http://www.w3.org/2000/svg"', raw)
        self._svg.append(raw)
        self._svg_names.append(name)

    def _svg_close(self, tag: str) -> None:
        while self._svg_names:
            name = self._svg_names.pop()
            self._svg.append(f"</{name}>")
            if name.lower() == tag or (name == "desc" and tag in ("script", "foreignobject", "iframe")):
                break
        if not self._svg_names:
            raw = "".join(self._svg)
            self._svg = None
            if not self._svg_picture and len(raw) < 2_000_000 and not self._drop:
                data = base64.b64encode(raw.encode("utf-8", "replace")).decode()
                self.pictures += 1
                self._stack[-1].c.append(_N("img", {"src": "data:image/svg+xml;base64," + data, "alt": "drawing"}))

    def _picture(self, node: _N, a: dict[str, str]) -> bool:
        ref = a.get("src") or a.get("xlink:href") or a.get("href") or a.get("recindex") or ""
        alt = a.get("alt", "").strip()
        src = self._asset(ref) if ref else None
        if src:
            self.pictures += 1
            node.a["src"], node.a["alt"] = src, alt[:500]
            return True
        # Said, never silently left out.
        gone = _N("span", {"class": "mv-gone"})
        gone.c.append(_T(f"[picture not available{': ' + alt[:200] if alt else ''}]"))
        self._stack[-1].c.append(gone)
        return False

    def _attrs(self, name: str, tag: str, a: dict[str, str]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        cls = [f"bk-{c}" for c in a.get("class", "").split()[:12] if re.fullmatch(r"[\w-]{1,80}", c)]
        if cls:
            out["class"] = " ".join(cls)
        ident = a.get("id") or (a.get("name", "") if tag == "a" else "")
        if ident and len(ident) < 200:
            out["id"] = "b-" + ident
        layout, colour = style(a.get("style", ""), fixed=self._fixed)
        align = a.get("align", "").lower()
        if tag == "center":
            layout["textAlign"] = "center"
        elif align in ("left", "right", "center", "justify") and name != "img":
            layout.setdefault("textAlign", align)
        elif align in ("left", "right") and name == "img":
            layout.setdefault("float", align)
        if tag == "font" and re.fullmatch(r"#?\w{3,20}", a.get("color", "")):
            colour.setdefault("color", a["color"])
        if tag == "big":
            layout.setdefault("fontSize", "1.2em")
        if layout:
            out["style"] = layout
        if colour:
            out["colour"] = colour
        for k in ("title", "lang", "dir"):
            v = a.get(k) or (a.get("xml:lang", "") if k == "lang" else "")
            if v and len(v) < 300:
                out[k] = v
        for k in ("colspan", "rowspan", "start", "value") + (("width", "height") if name == "img" else ()):
            m = re.fullmatch(r"\s*(\d{1,4})(?:px)?\s*", a.get(k, ""))
            if m and name in ("td", "th", "ol", "li", "img"):
                out[k] = min(int(m[1]), 100 if k.endswith("span") else 9999)
        if name == "ol" and a.get("type") in ("1", "a", "A", "i", "I"):
            out["type"] = a["type"]
        if name == "a":
            out.update(self._link(a.get("href", "")) or {} if a.get("href") else {})
        return out


# ------------------------------------------------------------------- finishing
def read(html: str, **kw: Any) -> TreeBuilder:
    b = TreeBuilder(**kw)
    b.feed(html)
    b.close()
    return b


def title_of(b: Any, n: int) -> str:
    return (b.headings[0] if b.headings else b.title.strip()) or f"Section {n}"


def cut_title(paragraphs: list[str], title: str) -> int:
    """How many first paragraphs only repeat the title."""
    k = 0
    while k < len(paragraphs) and _norm(paragraphs[k]) == _norm(title):
        k += 1
    return k


def finish(b: TreeBuilder, title: str) -> tuple[list[Any], int]:
    """(nodes for the reader, number of paragraphs): the numbers as in book.json."""
    drop = cut_title(b.paragraphs, title)
    kept = len(b.paragraphs) - drop
    total: dict[int, int] = {}

    def number(t: _T) -> int:
        """-1 not read; -2 the title."""
        if t.p is None:
            return -1
        if t.p < 0:
            return kept + (-t.p - 2)
        return t.p - drop if t.p >= drop else -2

    def count(n: _N) -> None:
        for c in n.c:
            if isinstance(c, _T):
                if c.p is not None:
                    total[number(c)] = total.get(number(c), 0) + 1
            else:
                count(c)

    count(b.root)

    def look(n: _N) -> tuple[dict[int, int], bool]:
        seen: dict[int, int] = {}
        big = n.t in ("img", "hr", "table", "ul", "ol")
        for c in n.c:
            if isinstance(c, _T):
                if c.s.strip():
                    k = number(c)
                    seen[k] = seen.get(k, 0) + 1
            else:
                s, g = look(c)
                big = big or g
                for k, v in s.items():
                    seen[k] = seen.get(k, 0) + v
        return seen, big

    def out(n: _N, own: int | None) -> list[Any]:
        res: list[Any] = []
        for c in n.c:
            if isinstance(c, _T):
                k = number(c)
                if own is not None or k == -1 or not c.s.strip():
                    if res and isinstance(res[-1], str):
                        res[-1] += c.s
                    else:
                        res.append(c.s)
                else:
                    res.append({"t": "span", **({"h": 1} if k == -2 else {"p": k}), "c": [c.s]})
                continue
            d: dict[str, Any] = {"t": c.t}
            if c.a:
                d["a"] = c.a
            mine = own
            if own is None and c.t not in ("br", "hr", "img", "table", "ul", "ol", "tr", "dl"):
                seen, big = look(c)
                read_ = [k for k in seen if k != -1]
                if len(read_) == 1 and not big and seen[read_[0]] == total.get(read_[0]):
                    mine = read_[0]
                    d.update({"h": 1} if mine == -2 else {"p": mine})
            kids = out(c, mine)
            if kids:
                d["c"] = kids
            res.append(d)
        return res

    return out(b.root, None), kept + len(b.notes)


# ------------------------------------------------------------------------- CSS
_LAYOUT = {"font-style", "font-weight", "font-variant", "font-size", "font-family", "line-height", "letter-spacing",
           "word-spacing", "text-align", "text-align-last", "text-indent", "text-decoration", "text-decoration-line",
           "text-decoration-style", "text-transform", "vertical-align", "white-space", "margin", "margin-top",
           "margin-right", "margin-bottom", "margin-left", "padding", "padding-top", "padding-right", "padding-bottom",
           "padding-left", "border", "border-top", "border-right", "border-bottom", "border-left", "border-width",
           "border-style", "border-top-width", "border-bottom-width", "border-left-width", "border-right-width",
           "border-top-style", "border-bottom-style", "border-left-style", "border-right-style", "border-collapse",
           "border-spacing", "border-radius", "width", "max-width", "min-width", "height", "max-height", "min-height",
           "display", "float", "clear", "list-style", "list-style-type", "list-style-position", "page-break-before",
           "page-break-after", "page-break-inside", "break-before", "break-after", "break-inside", "direction",
           "content", "hyphens", "caption-side", "empty-cells", "table-layout", "orphans", "widows"}
_FIXED = {"position", "left", "top", "right", "bottom", "transform", "transform-origin", "z-index", "overflow"}
_COLOUR = {"color", "background-color", "background", "border-color", "border-top-color", "border-bottom-color",
           "border-left-color", "border-right-color", "text-decoration-color"}
_DISPLAY = {"block", "inline", "inline-block", "table", "table-row", "table-cell", "table-caption", "list-item",
            "table-row-group", "table-header-group", "inline-table"}


def _value(prop: str, v: str, fixed: bool) -> str | None:
    v = re.sub(r"\s*!\s*important", "", v).strip()
    if not v or len(v) > 300 or re.search(r"[\\<>{}@]|url\s*\(|expression|javascript|var\s*\(|env\s*\(|attr\s*\(", v, re.I):
        return None
    if prop == "display":
        return v if v in _DISPLAY else None  # nothing that is read aloud may be hidden
    if prop == "content":
        return v if re.fullmatch(r"(\"[^\"]*\"|'[^']*'|none|normal|(open|close)-quote|\s)+", v) else None
    if prop == "position":
        return v if v in ("absolute", "relative", "static") else None
    if prop == "white-space" and v == "nowrap" and not fixed:
        return None
    if prop.startswith(("margin", "text-indent")) and not fixed and "-" in v and not prop.startswith("text"):
        return None  # a negative margin would push text out of the page
    if prop == "font-size" and not fixed:
        m = re.fullmatch(r"([\d.]+)(px|pt)", v)  # so the reader's own text size works on it
        if m:
            return f"{min(4.0, max(0.6, float(m[1]) / (16 if m[2] == 'px' else 12))):.3g}em"
        if re.search(r"v[wh]", v):
            return None
    if prop == "line-height" and re.search(r"(px|pt)$", v) and not fixed:
        return None
    if prop in ("height", "min-height", "max-height") and not fixed and re.search(r"%$", v):
        return None
    return v


def declarations(text: str, *, fixed: bool = False) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    layout: list[tuple[str, str]] = []
    colour: list[tuple[str, str]] = []
    for part in re.split(r";(?=(?:[^\"']*[\"'][^\"']*[\"'])*[^\"']*$)", text):
        k, _, v = part.partition(":")
        k = k.strip().lower()
        if k in _LAYOUT or fixed and k in _FIXED:
            x = _value(k, v, fixed)
            if x is not None:
                layout.append((k, x))
        elif k in _COLOUR:
            x = _value(k, v, fixed)
            if x is not None:
                colour.append((k, x))
    return layout, colour


def _camel(k: str) -> str:
    return re.sub(r"-(\w)", lambda m: m[1].upper(), k)


def style(text: str, *, fixed: bool = False) -> tuple[dict[str, str], dict[str, str]]:
    if not text or len(text) > 5000:
        return {}, {}
    a, b = declarations(text, fixed=fixed)
    return {_camel(k): v for k, v in a}, {_camel(k): v for k, v in b}


_SELECTOR = re.compile(r"[\w\s.#>+~*:()\-]+")
_PSEUDO = re.compile(r":{1,2}(first-letter|first-line|before|after|first-child|last-child|only-child|first-of-type|"
                     r"last-of-type|nth-child\([\dn+\s-]*\)|nth-of-type\([\dn+\s-]*\)|link|visited)")


def _selector(sel: str, scope: str) -> str | None:
    sel = re.sub(r"\s+", " ", sel.strip())
    if not sel or len(sel) > 300 or not _SELECTOR.fullmatch(sel) or ":" in _PSEUDO.sub("", sel):
        return None
    sel = re.sub(r"([.#])([\w-]+)", lambda m: f"{m[1]}{'bk-' if m[1] == '.' else 'b-'}{m[2]}", sel)
    sel = re.sub(r"^(html|:root)\b\s*>?\s*(?=body\b)", "", sel, flags=re.I)
    m = re.match(r"(html|body)\b", sel, re.I)
    return scope + sel[m.end():] if m else f"{scope} {sel}"


def _rules(css: str):
    """(prelude, body) of each rule; bodies may hold rules again (@media)."""
    i, n = 0, len(css)
    while i < n:
        semi, brace = css.find(";", i), css.find("{", i)
        if brace < 0:
            for part in css[i:].split(";"):
                if part.strip():
                    yield part.strip(), None
            return
        if 0 <= semi < brace and css[i:semi].lstrip().startswith("@"):
            yield css[i:semi].strip(), None
            i = semi + 1
            continue
        depth, j = 1, brace + 1
        while j < n and depth:
            depth += {"{": 1, "}": -1}.get(css[j], 0)
            j += 1
        yield css[i:brace].strip(), css[brace + 1:j - 1]
        i = j


def stylesheet(css: str, scope: str, *, fixed: bool = False, load: Callable[[str], str | None] | None = None,
               font: Callable[[str], str | None] | None = None, depth: int = 0) -> tuple[str, str]:
    """A book's CSS -> (layout, colours): only known properties, only inside ``scope``."""
    if len(css) > 2_000_000 or depth > 3:
        return "", ""
    css = re.sub(r"/\*.*?\*/|<!--|-->", " ", css, flags=re.S)
    lay: list[str] = []
    col: list[str] = []
    for head, body in _rules(css):
        low = head.lower()
        if low.startswith("@"):
            if low.startswith("@import") and load:
                m = re.search(r"[\"'(]\s*[\"']?([^\"')]+)", head)
                more = load(m[1].strip()) if m else None
                if more:
                    a, b = stylesheet(more, scope, fixed=fixed, load=load, font=font, depth=depth + 1)
                    lay.append(a)
                    col.append(b)
            elif low.startswith("@media") and body:
                cond = low[6:].strip()
                if re.search(r"print|amzn-mobi|speech|dark", cond) or not re.fullmatch(r"[\w\s():,.\-]*", cond):
                    continue
                a, b = stylesheet(body, scope, fixed=fixed, load=load, font=font, depth=depth + 1)
                plain = not cond or cond in ("all", "screen") or "amzn-kf8" in cond
                lay.append(a if plain or not a else f"@media {cond}{{{a}}}")
                col.append(b if plain or not b else f"@media {cond}{{{b}}}")
            elif low.startswith("@font-face") and body and font:
                fam = re.search(r"font-family\s*:\s*[\"']?([\w \-]{1,80})", body)
                src = next((s for s in (font(u.strip("\"' ")) for u in re.findall(r"url\(([^)]+)\)", body)) if s), None)
                if fam and src:
                    more = "".join(f"{k}:{m[1].strip()};" for k in ("font-weight", "font-style")
                                   if (m := re.search(rf"{k}\s*:\s*([\w ]{{1,20}})", body)))
                    lay.append(f"@font-face{{font-family:\"{fam[1].strip()}\";src:url(\"{src}\");{more}font-display:swap}}")
            continue
        if not body:
            continue
        sels = [s for s in (_selector(x, scope) for x in head.split(",")) if s]
        if not sels:
            continue
        a, b = declarations(body, fixed=fixed)
        for rules, to in ((a, lay), (b, col)):
            if rules:
                to.append(",".join(sels) + "{" + ";".join(f"{k}:{v}" for k, v in rules) + "}")
    return "\n".join(x for x in lay if x), "\n".join(x for x in col if x)


def resolve(base: str, ref: str) -> str:
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), unquote(ref.split("#")[0].split("?")[0])))
