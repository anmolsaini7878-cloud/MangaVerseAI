"""Reading-file fixtures shared by unit tests and the browser e2e runner:
text-PDF novel (wrapped lines, running header, page numbers, a paragraph across a
page break), picture-only PDF, comic (fixed-layout) EPUB, illustrated novel EPUB.
No test-environment side effects on import."""
from __future__ import annotations

import io
import zipfile

from PIL import Image


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def novel_pdf(pages: list[list[str]], title: str = "A Novel") -> bytes:
    """PDF whose pages carry real text lines (Helvetica 11pt, 14pt leading)."""
    objs: list[tuple[int, bytes]] = []
    n = len(pages)
    font = 3 + 2 * n
    objs.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    objs.append((2, f"<< /Type /Pages /Kids [{' '.join(f'{3 + 2 * i} 0 R' for i in range(n))}] /Count {n} >>".encode()))
    for i, lines in enumerate(pages):
        body = "BT /F1 11 Tf 14 TL 72 740 Td " + " ".join(f"({_esc(ln)}) Tj T*" for ln in lines) + " ET"
        stream = body.encode("latin-1")
        objs.append((3 + 2 * i, f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 {font} 0 R >> >> /Contents {4 + 2 * i} 0 R >>".encode()))
        objs.append((4 + 2 * i, b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"))
    objs.append((font, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"))
    objs.append((font + 1, f"<< /Title ({_esc(title)}) >>".encode()))
    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n")
    off = {}
    for num, b in sorted(objs):
        off[num] = buf.tell()
        buf.write(f"{num} 0 obj\n".encode() + b + b"\nendobj\n")
    x = buf.tell()
    m = max(off)
    buf.write(f"xref\n0 {m + 1}\n0000000000 65535 f \n".encode())
    for k in range(1, m + 1):
        buf.write(f"{off.get(k, 0):010d} 00000 n \n".encode())
    buf.write(f"trailer\n<< /Size {m + 1} /Root 1 0 R /Info {font + 1} 0 R >>\nstartxref\n{x}\n%%EOF\n".encode())
    return buf.getvalue()


LONG = ("The rain had not stopped for three days and the river was rising fast toward the old stone "
        "bridge that the village had built long before anyone could remember")


def novel_pages(n: int = 6) -> list[list[str]]:
    pages = []
    for p in range(1, n + 1):
        lines = ["THE RIVER BOOK"]  # running header
        if p == 1:
            lines += ["Chapter 1: Rain", ""]
        if p == 4:
            lines += ["Chapter 2: The Bridge", ""]
        for k in range(4):
            words = LONG.split()
            lines += [" ".join(words[:12]), " ".join(words[12:24]), " ".join(words[24:]) + f" page {p} part {k}.", ""]
        lines += [str(p)]  # page number footer
        pages.append(lines)
    # A paragraph that continues onto the next page.
    pages[1][-2:-1] = ["She looked at the water and thought about the long road"]
    pages[2][1:1] = ["home that waited for her beyond the hills."]
    return pages


def picture_pdf(n: int = 3) -> bytes:
    imgs = [Image.new("RGB", (600, 900), (40 * i, 80, 120)) for i in range(n)]
    buf = io.BytesIO()
    imgs[0].save(buf, "PDF", save_all=True, append_images=imgs[1:])
    return buf.getvalue()


def png(color) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", (600, 900), color).save(b, "PNG")
    return b.getvalue()


def epub(docs: list[str], images: dict[str, bytes], fixed: bool = False, title: str = "Pic Book") -> bytes:
    meta = '<meta property="rendition:layout">pre-paginated</meta>' if fixed else ""
    man = "".join(f'<item id="d{i}" href="t/d{i}.xhtml" media-type="application/xhtml+xml"/>' for i in range(len(docs)))
    man += "".join(f'<item id="i{k}" href="{name}" media-type="image/png"/>' for k, name in enumerate(images))
    spine = "".join(f'<itemref idref="d{i}"/>' for i in range(len(docs)))
    opf = (f'<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata '
           f'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title><dc:language>ja</dc:language>{meta}'
           f'</metadata><manifest>{man}</manifest><spine>{spine}</spine></package>')
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        z.writestr(zipfile.ZipInfo("mimetype", (2026, 1, 1, 0, 0, 0)), "application/epub+zip")
        z.writestr(zipfile.ZipInfo("META-INF/container.xml", (2026, 1, 1, 0, 0, 0)),
                   '<container><rootfiles><rootfile full-path="OEBPS/c.opf"/></rootfiles></container>')
        z.writestr(zipfile.ZipInfo("OEBPS/c.opf", (2026, 1, 1, 0, 0, 0)), opf)
        for i, d in enumerate(docs):
            z.writestr(zipfile.ZipInfo(f"OEBPS/t/d{i}.xhtml", (2026, 1, 1, 0, 0, 0)), d)
        for name, data in images.items():
            z.writestr(zipfile.ZipInfo(f"OEBPS/{name}", (2026, 1, 1, 0, 0, 0)), data)
    return b.getvalue()


def comic_epub() -> bytes:
    imgs = {f"img/p{i}.png": png((30 * i, 10, 10)) for i in range(1, 4)}
    docs = [f'<html><body><img src="../img/p{i}.png"/></body></html>' for i in range(1, 4)]
    docs.append('<html><body><img src="../img/p1.png"/></body></html>')  # repeated picture
    return epub(docs, imgs, fixed=True, title="Comic Vol 1")


def illustrated_novel_epub() -> bytes:
    text = "<p>" + ("Words of the story go here and there. " * 30) + "</p>"
    docs = [f"<html><body><h1>Chapter {i}</h1>{text}{text}" + ('<img src="../img/a.png"/>' if i == 1 else "")
            + "</body></html>" for i in range(1, 4)]
    return epub(docs, {"img/a.png": png((1, 2, 3))}, title="Lit Novel")




# ---------------------------------------------------------------------------
# Rendered comic/text pages for the multi-signal classifier (R5). Real fonts,
# real scripts, real panel/bubble geometry; colour varies independently of
# origin on purpose (colour must not decide manga vs manhwa).
# ---------------------------------------------------------------------------
import random as _random
from pathlib import Path as _Path

from PIL import ImageDraw, ImageFont

FONTS = {
    "ja": r"C:\Windows\Fonts\YuGothM.ttc",
    "ko": r"C:\Windows\Fonts\malgun.ttf",
    "zh": r"C:\Windows\Fonts\msyh.ttc",
    "zh_tra": r"C:\Windows\Fonts\msjh.ttc",
    "en": r"C:\Windows\Fonts\arialbd.ttf",
    "serif": r"C:\Windows\Fonts\times.ttf",
}
LINES = {
    "ja": ["おまえは誰だ", "ここから逃げろ", "まだ終わってない", "信じてくれ"],
    "ko": ["너는 누구야", "여기서 도망쳐", "아직 끝나지 않았어", "나를 믿어"],
    "zh": ["你是谁", "快从这里逃走", "还没有结束", "相信我吧"],
    "zh_tra": ["你是誰", "快從這裡逃走", "還沒有結束", "相信我吧"],
    "en": ["WHO ARE YOU?", "RUN, NOW!", "IT'S NOT OVER YET!", "TRUST ME."],
}


def fonts_available() -> bool:
    return all(_Path(p).exists() for p in FONTS.values())


def _art(d: ImageDraw.ImageDraw, box, rnd, colour: bool):
    x0, y0, x1, y1 = box
    for _ in range(6):  # figures/background shapes
        cx, cy = rnd.randint(x0, x1), rnd.randint(y0, y1)
        r = rnd.randint(15, max(16, (x1 - x0) // 4))
        fill = tuple(rnd.randint(40, 220) for _ in range(3)) if colour else (rnd.choice([90, 130, 160]),) * 3
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=fill, outline=(0, 0, 0), width=3)
    for yy in range(y0 + 4, y1 - 4, 7):  # screentone / shading strip
        for xx in range(x0 + 4, x0 + (x1 - x0) // 3, 7):
            d.ellipse([xx, yy, xx + 3, yy + 3], fill=(60, 60, 60))


def _bubble(d, img, box, text, font_path, vertical, size):
    x0, y0, x1, y1 = box
    font = ImageFont.truetype(font_path, size)
    if vertical:
        cols = [text[i:i + 6] for i in range(0, len(text), 6)][:3]
        w = len(cols) * (size + 6) + 30
        h = max(len(c) for c in cols) * (size + 2) + 40
    else:
        w = min(x1 - x0 - 10, int(font.getlength(text)) + 40)
        h = size + 40
    bx, by = x0 + (x1 - x0 - w) // 2, y0 + 10
    d.ellipse([bx - 10, by - 10, bx + w + 10, by + h + 10], fill=(255, 255, 255), outline=(0, 0, 0), width=3)
    if vertical:
        for ci, col in enumerate(cols):  # columns right → left
            cx = bx + w - 25 - ci * (size + 6) - size
            for ri, ch in enumerate(col):
                d.text((cx, by + 20 + ri * (size + 2)), ch, font=font, fill=(0, 0, 0))
    else:
        d.text((bx + 20, by + 18), text, font=font, fill=(0, 0, 0))


def comic_page(lang: str, *, vertical_text: bool, colour: bool, seed: int, size=(900, 1350)) -> Image.Image:
    rnd = _random.Random(seed)
    W, H = size
    img = Image.new("RGB", size, (255, 255, 255))
    d = ImageDraw.Draw(img)
    m, g = 30, 18
    rows = [(m, 420), (420 + g, 860), (860 + g, H - m)]
    boxes = [(m, rows[0][0], W - m, rows[0][1]),
             (m, rows[1][0], W // 2 - g // 2, rows[1][1]), (W // 2 + g // 2, rows[1][0], W - m, rows[1][1]),
             (m, rows[2][0], W // 3, rows[2][1]), (W // 3 + g, rows[2][0], W - m, rows[2][1])]
    for i, b in enumerate(boxes):
        _panel(img, b, rnd, colour, lambda dd, bb: _bubble(dd, None, bb, LINES[lang][i % 4], FONTS[lang], vertical_text, 30))
    return img


def _panel(img: Image.Image, b, rnd, colour: bool, bubble) -> None:
    """Draw one bordered panel; its art is clipped to the panel."""
    w, h = b[2] - b[0], b[3] - b[1]
    pan = Image.new("RGB", (w, h), (250, 250, 250) if not colour else (235, 225, 210))
    pd = ImageDraw.Draw(pan)
    _art(pd, (10, 120, w - 10, h - 10), rnd, colour)
    bubble(pd, (0, 0, w, h))
    pd.rectangle([0, 0, w - 1, h - 1], outline=(0, 0, 0), width=4)
    img.paste(pan, (b[0], b[1]))


def webtoon_strip(lang: str, *, colour: bool, seed: int, panels: int = 6, width=800) -> Image.Image:
    rnd = _random.Random(seed)
    H = panels * 700
    img = Image.new("RGB", (width, H), (255, 255, 255))
    d = ImageDraw.Draw(img)
    for p in range(panels):
        y0 = p * 700 + 120
        box = (60, y0, width - 60, y0 + 460)
        _panel(img, box, rnd, colour, lambda dd, bb, p=p: _bubble(dd, None, bb, LINES[lang][p % 4], FONTS[lang], False, 32))
        d.line([(0, p * 700 + 650), (width, p * 700 + 30 + 650)], fill=(200, 200, 230), width=1)
    return img


def cut_strip(img: Image.Image, piece_h: int = 1280) -> list[Image.Image]:
    return [img.crop((0, y, img.width, min(img.height, y + piece_h))) for y in range(0, img.height, piece_h)]


def text_scan_page(seed: int, size=(900, 1300)) -> Image.Image:
    """A scanned page of running text (no text layer)."""
    rnd = _random.Random(seed)
    img = Image.new("RGB", size, (252, 250, 245))
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONTS["serif"], 24)
    words = LONG.split()
    y = 90
    while y < size[1] - 100:
        line = " ".join(rnd.choice(words) for _ in range(11))
        d.text((90, y), line, font=font, fill=(20, 20, 20))
        y += 36
    return img


def _jpg(img: Image.Image) -> bytes:
    b = io.BytesIO()
    img.save(b, "JPEG", quality=88)
    return b.getvalue()


def cbz(images: list[Image.Image], comicinfo: str | None = None) -> bytes:
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for i, im in enumerate(images, 1):
            z.writestr(zipfile.ZipInfo(f"{i:03d}.jpg", (2026, 1, 1, 0, 0, 0)), _jpg(im))
        if comicinfo:
            z.writestr(zipfile.ZipInfo("ComicInfo.xml", (2026, 1, 1, 0, 0, 0)), comicinfo)
    return b.getvalue()


def comicinfo(lang: str, manga: str = "Unknown") -> str:
    return (f'<?xml version="1.0"?><ComicInfo><Series>Sample</Series><LanguageISO>{lang}</LanguageISO>'
            f'<Manga>{manga}</Manga></ComicInfo>')


def light_novel_epub() -> bytes:
    """English translation of a Japanese light novel: dialogue, honorifics,
    a colour insert illustration between chapters."""
    body = ("<p>\u201cGood morning, Haruto-kun,\u201d Yui-san said with a smile.</p>"
            "<p>He looked at the classroom window and thought about the festival. Takeda-senpai waved.</p>"
            "<p>\u201cAre you coming, Aoi-chan?\u201d she asked. He nodded and walked out.</p>") * 25
    docs = [f"<html><body><h1>Chapter {i}</h1>{body}</body></html>" for i in range(1, 6)]
    docs.insert(2, '<html><body><img src="../img/insert.png"/></body></html>')
    return epub(docs, {"img/insert.png": png((200, 120, 160))}, title="My Light Novel Vol 1")


def scanned_text_pdf(n: int = 4) -> bytes:
    pages = [text_scan_page(i) for i in range(n)]
    b = io.BytesIO()
    pages[0].save(b, "PDF", save_all=True, append_images=pages[1:])
    return b.getvalue()


def manga_pdf_rtl(n: int = 4) -> bytes:
    """Picture-only manga PDF (no metadata, no text layer)."""
    pages = [comic_page("ja", vertical_text=True, colour=False, seed=90 + i) for i in range(n)]
    b = io.BytesIO()
    pages[0].save(b, "PDF", save_all=True, append_images=pages[1:])
    return b.getvalue()


XIANXIA_TXT = "\n\n".join(["Chapter 1: The Mountain"] + [
    "Fang Yue looked at the mountain. The Silver Moth moved in his hand.",
    "“Brother,” Fang Zhong said, “the clan elder Gu Yuan Bo is waiting.”",
    "Fang Yue smiled coldly. Xiao Lan walked past them and Fang Zhong bowed.",
    "In spring the village of Qing Shan held its ceremony. Fang Yue and Fang Zhong stood with Xiao Lan.",
    "Later Gu Yuan Bo called for Fang Yue again, and Xiao Lan followed Fang Zhong to the hall.",
] * 3)


def restricted_pdf(accessibility: bool, algorithm: str = "AES-128") -> bytes:
    """A full-page text novel PDF that opens without a password but forbids
    copying (bit 5 off). ``accessibility`` sets bit 10 (accessibility
    extraction). Owner password is a throwaway value used only here."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.constants import UserAccessPermissions as U

    flags = U.PRINT | U.MODIFY | U.ADD_OR_MODIFY | U.FILL_FORM_FIELDS | U.ASSEMBLE_DOC | U.PRINT_TO_REPRESENTATION
    if accessibility:
        flags |= U.EXTRACT_TEXT_AND_GRAPHICS
    pages = [p + p[:12] + p[:10] for p in novel_pages()]
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(novel_pdf(pages, title="Restricted Novel"))))
    w.encrypt(user_password="", owner_password="fixture-owner", permissions_flag=flags, algorithm=algorithm)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def layout_page(size=(900, 1300)) -> tuple[Image.Image, dict[str, list[dict]]]:
    """A comic page with KNOWN reading order and text kinds, for in-page order
    tests. Panels: two on top, one wide, two at the bottom. Returns the image
    and the text boxes (as OCR would report them) with the expected order for
    right-to-left and left-to-right books and each block's kind."""
    rnd = _random.Random(7)
    W, H = size
    img = Image.new("RGB", size, (255, 255, 255))
    d = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONTS["en"], 28)
    big = ImageFont.truetype(FONTS["en"], 96)
    m, g = 30, 24
    P = {"TL": (m, m, W // 2 - g // 2, 420), "TR": (W // 2 + g // 2, m, W - m, 420),
         "MID": (m, 420 + g, W - m, 840),
         "BL": (m, 840 + g, W // 2 - g // 2, H - m), "BR": (W // 2 + g // 2, 840 + g, W - m, H - m)}
    boxes: list[dict] = []

    def text_at(x, y, s, f, kind):
        l, t, r, b = d.textbbox((x, y), s, font=f)
        d.text((x, y), s, font=f, fill=(0, 0, 0))
        boxes.append({"text": s, "l": l, "t": t, "r": r, "b": b, "kind": kind, "confidence": 90 if f is font else 40})

    def bubble(p, s, kind="dialogue"):
        w = int(font.getlength(s)) + 60
        x0, y0 = p[0] + (p[2] - p[0] - w) // 2, p[1] + 30
        d.ellipse([x0, y0, x0 + w, y0 + 90], fill=(255, 255, 255), outline=(0, 0, 0), width=3)
        text_at(x0 + 30, y0 + 28, s, font, kind)

    for name, p in P.items():
        d.rectangle(p, outline=(0, 0, 0), width=4)
        for _ in range(4 + (p[2] - p[0]) // 50):  # art in the lower part of the panel
            cx, cy = rnd.randint(p[0] + 50, p[2] - 50), rnd.randint(p[1] + 200, p[3] - 50)
            r = rnd.randint(25, 45)
            d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(120, 120, 120), outline=(0, 0, 0), width=3)
    bubble(P["TL"], "WHERE IS HE?")
    bubble(P["TR"], "BEHIND YOU!")
    # Wide panel: a narration caption box at its top-left, then a bubble.
    cx0, cy0 = P["MID"][0] + 12, P["MID"][1] + 12
    d.rectangle([cx0, cy0, cx0 + 420, cy0 + 60], fill=(255, 255, 255), outline=(0, 0, 0), width=3)
    text_at(cx0 + 14, cy0 + 16, "MEANWHILE, AT THE GATE", font, "caption")
    w = int(font.getlength("OPEN THE GATE NOW!")) + 60
    bx, by = P["MID"][2] - w - 30, P["MID"][1] + 100
    d.ellipse([bx, by, bx + w, by + 90], fill=(255, 255, 255), outline=(0, 0, 0), width=3)
    text_at(bx + 30, by + 28, "OPEN THE GATE NOW!", font, "dialogue")
    bubble(P["BL"], "(I MUST HURRY)", "thought")
    text_at(P["BR"][0] + 60, P["BR"][1] + 200, "BOOM", big, "sfx")
    bubble(P["BR"], "GET DOWN!")
    by_text = {b["text"]: b for b in boxes}
    rtl = ["BEHIND YOU!", "WHERE IS HE?", "MEANWHILE, AT THE GATE", "OPEN THE GATE NOW!",
           "GET DOWN!", "BOOM", "(I MUST HURRY)"]
    ltr = ["WHERE IS HE?", "BEHIND YOU!", "MEANWHILE, AT THE GATE", "OPEN THE GATE NOW!",
           "(I MUST HURRY)", "GET DOWN!", "BOOM"]
    return img, {"boxes": boxes, "rtl": [by_text[t] for t in rtl], "ltr": [by_text[t] for t in ltr]}


def two_column_pdf(left: list[str], right: list[str], interleave: bool = True, title_line: str | None = None) -> bytes:
    """One page, two text columns. ``interleave``: the PDF draws row by row
    across both columns (what makes plain extraction merge the columns)."""
    seq = []
    if title_line:
        seq.append((200, 770, title_line))
    if interleave:
        for i in range(max(len(left), len(right))):
            if i < len(left):
                seq.append((72, 740 - 14 * i, left[i]))
            if i < len(right):
                seq.append((320, 740 - 14 * i, right[i]))
    else:
        seq += [(72, 740 - 14 * i, t) for i, t in enumerate(left)] + [(320, 740 - 14 * i, t) for i, t in enumerate(right)]
    body = "BT /F1 10 Tf " + " ".join(f"1 0 0 1 {x} {y} Tm ({_esc(t)}) Tj" for x, y, t in seq) + " ET"
    old = "BT /F1 11 Tf 14 TL 72 740 Td (x) Tj T* ET"
    pdf = novel_pdf([["x"]], title="Two Columns")
    return pdf.replace(old.encode(), body.encode("latin-1")).replace(
        b"/Length " + str(len(old)).encode(), b"/Length " + str(len(body)).encode())
