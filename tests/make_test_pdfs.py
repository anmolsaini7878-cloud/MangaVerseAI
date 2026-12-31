"""Generate REAL test PDFs inside the project (no external tools, no PyMuPDF).

- samples/test_english_text.pdf    : selectable-text PDF, 2 pages, metadata
- samples/test_scanned_english.pdf : scanned-style image PDF (no text layer)
- samples/test_scanned_hindi.pdf   : scanned-style image PDF, Hindi text

Uses a hand-built minimal PDF writer (correct xref) + Pillow for image PDFs.
Run: python tests/make_test_pdfs.py
"""
from __future__ import annotations

import io
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

SAMPLES = PROJECT_ROOT / "samples"
SAMPLES.mkdir(parents=True, exist_ok=True)

ARIAL = r"C:\Windows\Fonts\arial.ttf"
NIRMALA = r"C:\Windows\Fonts\Nirmala.ttc"


def _esc(s: str) -> str:
    return s.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def build_text_pdf(pages_text: list[str], title: str = "", author: str = "") -> bytes:
    """Minimal valid PDF 1.4 with Helvetica, one content stream per page."""
    objects: list[tuple[int, bytes]] = []
    n = len(pages_text)
    font_num = 2 + 2 * n + 1
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n))
    objects.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    objects.append((2, f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode("latin-1")))
    for i, text in enumerate(pages_text):
        page_num = 3 + 2 * i
        content_num = page_num + 1
        stream = f"BT /F1 24 Tf 72 720 Td ({_esc(text)}) Tj ET".encode("latin-1")
        objects.append((
            page_num,
            (
                f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_num} 0 R >> >> /Contents {content_num} 0 R >>"
            ).encode("latin-1"),
        ))
        objects.append((content_num, b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream"))
    objects.append((font_num, b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"))
    info_num = font_num + 1
    objects.append((info_num, f"<< /Title ({_esc(title)}) /Author ({_esc(author)}) /Producer (MangaVerseAI test) >>".encode("latin-1")))

    buf = io.BytesIO()
    buf.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: dict[int, int] = {}
    for num, body in sorted(objects):
        offsets[num] = buf.tell()
        buf.write(f"{num} 0 obj\n".encode("latin-1"))
        buf.write(body)
        buf.write(b"\nendobj\n")
    xref_start = buf.tell()
    max_num = max(offsets)
    buf.write(f"xref\n0 {max_num + 1}\n".encode("latin-1"))
    buf.write(b"0000000000 65535 f \n")
    for num in range(1, max_num + 1):
        buf.write(f"{offsets.get(num, 0):010d} 00000 n \n".encode("latin-1"))
    buf.write(
        f"trailer\n<< /Size {max_num + 1} /Root 1 0 R /Info {info_num} 0 R >>\n"
        f"startxref\n{xref_start}\n%%EOF\n".encode("latin-1")
    )
    return buf.getvalue()


def render_scanned(text: str, font_path: str, font_size: int, out_path: Path) -> None:
    """Render text to a clean white image and save as a scanned-style PDF (no text layer)."""
    W, H = 1240, 1754  # ~A4 @150dpi
    margin = 100
    line_h = int(font_size * 1.6)
    img = Image.new("RGB", (W, H), "white")
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype(font_path, font_size)
    except OSError:
        font = ImageFont.load_default()
    # Simple word wrap.
    y = margin
    for paragraph in text.split("\n"):
        words = paragraph.split(" ")
        line = ""
        for w in words:
            trial = (line + " " + w).strip()
            try:
                tw = draw.textlength(trial, font=font)
            except Exception:
                tw = len(trial) * font_size * 0.6
            if tw > W - 2 * margin and line:
                draw.text((margin, y), line, font=font, fill="black")
                y += line_h
                line = w
            else:
                line = trial
        if line:
            draw.text((margin, y), line, font=font, fill="black")
            y += line_h
        y += int(line_h * 0.5)
    img.save(out_path, "PDF", resolution=150.0)


def main() -> None:
    eng_pages = [
        "MangaVerse AI test page one. This PDF has selectable text extracted with pypdf.",
        "Page two confirms page-wise extraction and page counting.",
    ]
    pdf = build_text_pdf(eng_pages, title="MangaVerse English Test", author="MangaVerse QA")
    (SAMPLES / "test_english_text.pdf").write_bytes(pdf)

    render_scanned(
        "Scanned English page. No text layer. Tesseract OCR should read this. "
        "MangaVerse local first PDF storytelling.",
        ARIAL, 44, SAMPLES / "test_scanned_english.pdf",
    )

    render_scanned(
        "नमस्ते दुनिया। यह एक परीक्षण है। मंगावर्स एआई हिंदी परीक्षण।",
        NIRMALA, 48, SAMPLES / "test_scanned_hindi.pdf",
    )

    for p in sorted(SAMPLES.glob("test_*.pdf")):
        print(f"created {p} ({p.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
