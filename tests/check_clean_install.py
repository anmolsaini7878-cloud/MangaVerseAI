"""Uses a running, freshly installed app like a new person: empty library, no key, every
part there, and a drawn comic page in every language read for real (no stand-ins).

    python tests/check_clean_install.py http://127.0.0.1:5173

It imports its own pictures into the library of THAT app: only for a test installation.
Accuracy on these clean drawn pages says that the data is there and works, not how well
real comics are read (docs/OCR_ACCURACY_28DEC.md)."""
from __future__ import annotations

import difflib
import io
import json
import re
import sys
import urllib.request
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS = Path("C:/Windows/Fonts")
LEAST = 0.85
# name: (language chosen by hand, [(fonts to try, size, lines or columns, vertical)])
LATIN, HINDI, JA = ("comicbd.ttf", "arialbd.ttf"), ("Nirmala.ttc", "Nirmala.ttf", "mangal.ttf"), ("YuGothM.ttc", "msgothic.ttc", "meiryo.ttc")
KO, HANS, HANT = ("malgunbd.ttf", "malgun.ttf", "gulim.ttc"), ("msyh.ttc", "simsun.ttc"), ("msjh.ttc", "mingliu.ttc", "mingliub.ttc")
PAGES = {
    "English": ("eng", [(LATIN, 44, ["WHERE DID YOU", "HIDE THE LETTER?"], 0), (LATIN, 44, ["IT IS UNDER THE", "OLD WOODEN TABLE."], 0)]),
    "Hindi": ("hin", [(HINDI, 50, ["तुम इतनी रात को", "कहाँ जा रहे हो?"], 0), (HINDI, 50, ["मुझे अपने भाई को", "ढूँढना है।"], 0)]),
    "Spanish": ("spa", [(LATIN, 44, ["¿POR QUÉ NO ME", "DIJISTE LA VERDAD?"], 0), (LATIN, 44, ["MAÑANA VOLVERÉ", "CON MI HERMANO."], 0)]),
    "Japanese": ("jpn", [(JA, 50, ["どうして黙って", "いたんですか？"], 0), (JA, 50, ["明日の朝までに", "必ず帰ります。"], 0)]),
    "Japanese, vertical": ("jpn_vert", [(JA, 50, ["どうして黙って", "いたんですか"], 1), (JA, 50, ["明日の朝までに", "必ず帰ります"], 1)]),
    "Korean": ("kor", [(KO, 48, ["왜 나에게 사실을", "말하지 않았어?"], 0), (KO, 48, ["내일 아침까지", "꼭 돌아올게."], 0)]),
    "Chinese, Simplified": ("chi_sim", [(HANS, 50, ["你为什么没有", "告诉我这件事？"], 0), (HANS, 50, ["明天早上我们", "一定会回来。"], 0)]),
    "Chinese, Traditional": ("chi_tra", [(HANT, 50, ["你為什麼沒有", "告訴我這件事？"], 0), (HANT, 50, ["明天早上我們", "一定會回來。"], 0)]),
    "Japanese and English": (None, [(JA, 50, ["どうして黙って", "いたんですか？"], 0), (LATIN, 44, ["PLEASE WAIT FOR", "ME AT THE STATION."], 0)]),
    "Hindi and English": (None, [(HINDI, 50, ["तुम इतनी रात को", "कहाँ जा रहे हो?"], 0), (LATIN, 44, ["PLEASE WAIT FOR", "ME AT THE STATION."], 0)]),
}


def font(names: tuple[str, ...], size: int):  # type: ignore[no-untyped-def]
    for n in names:
        if (FONTS / n).is_file():
            return ImageFont.truetype(str(FONTS / n), size)
    return None


def page(groups) -> bytes | None:  # type: ignore[no-untyped-def]
    im = Image.new("RGB", (1200, 1700), "white")
    d = ImageDraw.Draw(im)
    high = 1660 // len(groups)
    for i, (names, size, lines, vertical) in enumerate(groups):
        f = font(names, size)
        if f is None:
            return None
        y = 20 + i * high
        d.rectangle((20, y, 1180, y + high - 20), outline="black", width=5, fill=(214, 214, 214))
        if vertical:
            w, h = len(lines) * (size + 16) + 90, max(map(len, lines)) * (size + 4) + 110
        else:
            w, h = int(max(d.textlength(t, font=f) for t in lines)) + 150, len(lines) * int(size * 1.5) + 100
        x0, y0 = (1200 - w) // 2, y + (high - 20 - h) // 2
        d.ellipse((x0 - 40, y0 - 20, x0 + w + 40, y0 + h + 20), fill="white", outline="black", width=4)
        for k, t in enumerate(lines):
            if vertical:  # the first column is on the right
                for j, c in enumerate(t):
                    d.text((x0 + w - 45 - (k + 1) * (size + 16), y0 + 55 + j * (size + 4)), c, font=f, fill="black")
            else:
                d.text((x0 + (w - d.textlength(t, font=f)) / 2, y0 + 50 + k * int(size * 1.5)), t, font=f, fill="black")
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def plain(s: str) -> str:  # (Hindi vowel signs are no "letters" for \W: only spaces and marks go)
    return re.sub(r"[\s?？!！.,。、।¿¡…·]+", "", s).lower()


def main(web: str) -> int:
    def call(method: str, path: str, data: bytes | None = None, kind: str | None = None):  # type: ignore[no-untyped-def]
        r = urllib.request.Request(web + path, data=data, method=method, headers={"Origin": web, **({"Content-Type": kind} if kind else {})})
        with urllib.request.urlopen(r, timeout=300) as x:  # noqa: S310 - this computer
            return json.loads(x.read() or b"null")

    bad: list[str] = []

    def must(what: str, ok: bool, seen: object = "") -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {what} {seen}", flush=True)
        if not ok:
            bad.append(what)

    must("the library is empty", not re.search(r'"manga_id"', json.dumps(call("GET", "/api/library"))))
    must("no books", not re.search(r'"book_id"', json.dumps(call("GET", "/api/books"))))
    s = call("GET", "/api/settings")
    must("no key, no AI provider on", not s.get("gemini_api_key_set") and not s.get("grok_api_key_set") and not s.get("grok_enabled"))
    for p in call("GET", "/api/parts")["parts"]:
        must(f"part: {p['title']}", p["installed"] and not p["problem"], p["missing"] or p["problem"] or "")
    m = call("GET", "/api/ocr/models")
    must("every OCR language opens", not m["missing"] and not m["unusable"], m)
    must("the app's own data folder is in use", "models" in (call("GET", "/api/ocr/languages")["tessdata_dir"] or ""))
    for name, (chosen, groups) in PAGES.items():
        picture = page(groups)
        if picture is None:
            print(f"SKIP {name}: this Windows has no font for it")
            continue
        edge = uuid.uuid4().hex
        body = (f'--{edge}\r\nContent-Disposition: form-data; name="files"; filename="{uuid.uuid4().hex}.png"\r\nContent-Type: image/png\r\n\r\n'
                .encode() + picture + f"\r\n--{edge}--\r\n".encode())
        got = call("POST", "/api/library/import?allow_duplicate=true", body, f"multipart/form-data; boundary={edge}")
        book = (got.get("manga") or got)["manga_id"]
        want = plain("".join(t for g in groups for t in g[2]))
        for lang in ("auto", *([chosen] if chosen else [])):
            r = call("POST", f"/api/library/{book}/pages/1/ocr?lang={lang}&force=true")
            right = difflib.SequenceMatcher(None, want, plain(r.get("text") or ""), autojunk=False).ratio()
            must(f"{name} ({lang})", right >= LEAST, f"{right:.0%}, read as {r.get('lang')}: {(r.get('text') or '').strip()[:90]!r}")
    if call("GET", "/api/tts/mithi/status").get("available"):
        for lang, text in (("hi", "नमस्ते, यह एक परीक्षा है।"), ("en", "Hello, this is a test.")):
            a = call("POST", "/api/tts/mithi/synthesize", json.dumps({"text": text, "language": lang, "voice": "charvi"}).encode(), "application/json")
            must(f"offline voice speaks ({lang})", (a.get("duration_seconds") or 0) > 0.8, f"{a.get('duration_seconds')} s")
    print("\nFAILED: " + ", ".join(bad) if bad else "\nAll right.")
    return 1 if bad else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.exit(main(sys.argv[1].rstrip("/")))
