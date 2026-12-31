"""Book formats of the Books Reader (27 Dec): import, layout, search, safety.

The Word files are real (Microsoft Word 16); the others are made by
``book_samples`` after the formats' descriptions.
"""
import io
import random
import re
import struct
import sys
import unittest
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testenv  # noqa: E402,F401

from fastapi.testclient import TestClient  # noqa: E402

import book_samples as bs  # noqa: E402
from backend import book_formats as bf  # noqa: E402
from backend import book_tree as bt  # noqa: E402
from backend import book_view as bv  # noqa: E402
from backend import books  # noqa: E402
from backend.main import app  # noqa: E402

client = TestClient(app)


def words(nodes, sep="", out=None):
    """paragraph number -> the words shown for it."""
    out = {} if out is None else out

    def walk(ns, own):
        for n in ns:
            if isinstance(n, str):
                if own is not None:
                    out[own] = out.get(own, "") + n
            elif n["t"] != "rt":  # the small reading above a word is shown, not read
                walk(n.get("c", []), n.get("p", own))
    walk(nodes, None)
    return out


def tags(nodes):
    for n in nodes:
        if not isinstance(n, str):
            yield n
            yield from tags(n.get("c", []))


def send(name, data, **params):
    return client.post("/api/import", files={"files": (name, data)}, params=params)


class EveryFormat(unittest.TestCase):
    def check(self, name, data):
        r = send(name, data)
        self.assertEqual(r.status_code, 201, f"{name}: {r.text[:300]}")
        d = r.json()
        self.assertEqual(d["reader"], "books", name)
        book = client.get(f"/api/books/{d['id']}").json()
        for c in book["chapters"]:
            ch = client.get(f"/api/books/{d['id']}/chapters/{c['index']}").json()
            v = client.get(f"/api/books/{d['id']}/view/{c['index']}").json()
            if v["kind"] in ("text", "pdf"):
                continue
            shown = {}
            for p in v["pages"]:
                words(p["nodes"], out=shown)
            self.assertEqual(sorted(shown), list(range(len(ch["paragraphs"]))), f"{name} section {c['index']}: another number of paragraphs on the page")
            for i, t in enumerate(ch["paragraphs"]):
                a, b = books._norm(shown[i]), books._norm(t.removeprefix("Note: "))  # noqa: SLF001
                self.assertEqual(re.sub(r"\d", "", a), re.sub(r"\d", "", b), f"{name} {c['index']}:{i}")
        return d, book

    def test_every_format_imports_and_shows_the_words_it_reads(self):
        for name, data in bs.all_files().items():
            with self.subTest(name):
                self.check(name, data)

    def test_word_files_keep_their_structure(self):
        for ext in ("docx", "odt", "rtf", "doc"):
            with self.subTest(ext):
                d, book = self.check(f"word.{ext}", (bs.FIXTURES / f"word.{ext}").read_bytes())
                self.assertEqual((book["title"], book["author"]), ("The Word Sample", "Test Writer"))
                self.assertEqual([c["title"] for c in book["chapters"]], ["Chapter One: Beginnings", "अध्याय दो: बहुभाषी"])
                paras = client.get(f"/api/books/{d['id']}/chapters/0").json()["paragraphs"]
                self.assertEqual(paras[-1], "Note: The words of the footnote.")
                self.assertNotIn("Chapter One: Beginnings 1", " ".join(paras), "the printed table of contents is not read aloud")
                ns = list(tags(client.get(f"/api/books/{d['id']}/view/0").json()["pages"][0]["nodes"] + client.get(f"/api/books/{d['id']}/view/0").json()["pages"][-1]["nodes"]))
                kinds = [n["t"] for n in ns]
                for t in ("strong", "em", "ol", "ul", "table", "img", "a", "sup"):
                    self.assertIn(t, kinds)
                other = client.get(f"/api/books/{d['id']}/chapters/1").json()["paragraphs"]
                for w in ("यह हिन्दी का एक अनुच्छेद है।", "日本語の段落です。", "这是一个中文段落。", "이것은 한국어 문단입니다.", "¿verdad?", "“quotation” – with dashes—and… dots"):
                    self.assertIn(w, " ".join(other))

    def test_kindle_files(self):
        for name, data in (("a.mobi", bs.mobi()), ("b.mobi", bs.mobi(compression=17480)), ("c.mobi", bs.mobi(compression=1)), ("d.azw3", bs.azw3()), ("e.azw", bs.azw3())):
            with self.subTest(name):
                d, book = self.check(name, data)
                self.assertEqual(book["author"], "Test Writer")
                self.assertIn("Chapter Two", [c["title"] for c in book["chapters"]])
                self.assertEqual(client.get(f"/api/books/{d['id']}/cover").headers["content-type"], "image/jpeg")
                links = [n["a"] for c in book["chapters"] for p in client.get(f"/api/books/{d['id']}/view/{c['index']}").json()["pages"] for n in tags(p["nodes"]) if n["t"] == "a" and "to" in n.get("a", {})]
                self.assertEqual(links[0]["to"], len(book["chapters"]) - 1, "a link inside the book leads to its section")

    def test_the_same_file_twice_is_one_book(self):
        a, b = send("x.fb2", bs.fb2()).json(), send("other name.fb2", bs.fb2()).json()
        self.assertEqual(a["id"], b["id"])
        self.assertFalse(b["created"])

    def test_contents_decide_not_the_name(self):
        for name, data, why in (("a.docx", b"MZ" + b"\0" * 500, "does not match|do not match"), ("a.doc", bs.epub(), "EPUB"), ("a.mobi", b"%PDF-1.4 x", "PDF"),
                                ("a.html", b"MZ\x90\0" + b"\0" * 300, "no HTML"), ("a.odt", b"PK\x03\x04rubbish", "damaged"), ("a.azw3", b"\xeaDRMION\xee" + b"\0" * 99, "KFX")):
            with self.subTest(name):
                r = send(name, data)
                self.assertEqual(r.status_code, 422)
                self.assertRegex(r.json()["detail"], why)
        self.assertEqual(send("really a word file.doc", (bs.FIXTURES / "word.docx").read_bytes()).status_code, 201)

    def test_protected_files_are_refused(self):
        odt = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO((bs.FIXTURES / "word.odt").read_bytes())) as z, zipfile.ZipFile(odt, "w") as w:
            for i in z.infolist():
                w.writestr(i, z.read(i).replace(b"</manifest:manifest>", b"<manifest:encryption-data/></manifest:manifest>") if i.filename.endswith("manifest.xml") else z.read(i))
        doc = bytearray((bs.FIXTURES / "word.doc").read_bytes())
        at = doc.index(struct.pack("<H", 0xA5EC))
        doc[at + 0x0B] |= 1
        enc = '<encryption xmlns="urn:x"><EncryptedData><EncryptionMethod Algorithm="http://www.w3.org/2001/04/xmlenc#aes256-cbc"/><CipherData><CipherReference URI="OPS/text/c1.xhtml"/></CipherData></EncryptedData></encryption>'
        for name, data in (("a.mobi", bs.mobi(encryption=2)), ("a.azw3", bs.azw3(encryption=2)), ("a.odt", odt.getvalue()), ("a.doc", bytes(doc)),
                           ("a.epub", bs.epub({"META-INF/encryption.xml": enc}))):
            with self.subTest(name):
                r = send(name, data)
                self.assertEqual(r.status_code, 422)
                self.assertRegex(r.json()["detail"], "protect")

    def test_an_epub_with_only_scrambled_fonts_opens(self):
        enc = '<encryption xmlns="urn:x"><EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/><CipherData><CipherReference URI="OPS/f.otf"/></CipherData></EncryptedData></encryption>'
        r = send("f.epub", bs.epub({"META-INF/encryption.xml": enc, "OPS/f.otf": b"OTTOxxxx", "OPS/css/s.css": "@font-face{font-family:X;src:url(../f.otf)} p{color:red}"}))
        self.assertEqual(r.status_code, 201, r.text)
        self.assertNotIn("f.otf", client.get(f"/api/books/{r.json()['id']}/view/0").json()["css"])

    def test_unsafe_archives_are_refused(self):
        def docx(**extra):
            b = io.BytesIO()
            with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("word/document.xml", extra.pop("body", '<w:document xmlns:w="w"><w:body><w:p><w:r><w:t>Hi</w:t></w:r></w:p></w:body></w:document>'))
                for k, v in extra.get("files", {}).items():
                    z.writestr(k, v)
            return b.getvalue()

        self.assertEqual(send("ok.docx", docx()).status_code, 201)
        for name, data, why in (("bomb.docx", docx(files={"word/media/x.bin": b"\0" * 30_000_000}), "compressed"),
                                ("path.docx", docx(files={"../../evil.txt": "x"}), "unsafe file name"),
                                ("exe.docx", docx(files={"word/setup.exe": "x"}), "program file"),
                                ("xxe.docx", docx(body='<!DOCTYPE x [<!ENTITY a SYSTEM "file:///c:/windows/win.ini">]><w:document xmlns:w="w"><w:body><w:p><w:r><w:t>&a;</w:t></w:r></w:p></w:body></w:document>'), "entities"),
                                ("xxe.fb2", b'<!DOCTYPE x [<!ENTITY a "b">]><FictionBook><body><section><p>&a;</p></section></body></FictionBook>', "entities"),
                                ("empty.docx", docx(body='<w:document xmlns:w="w"><w:body/></w:document>'), "no readable text")):
            with self.subTest(name):
                r = send(name, data)
                self.assertEqual(r.status_code, 422, r.text)
                self.assertRegex(r.json()["detail"], why)

    def test_damaged_files_never_crash(self):
        rnd = random.Random(5)
        files = {k: v for k, v in bs.all_files().items() if not k.endswith((".epub", ".pdf", ".txt", ".md"))}
        for name, data in files.items():
            for k in range(25):
                b = bytearray(data)
                if k % 3 == 0:
                    b = b[:rnd.randrange(50, len(b))]
                else:
                    for _ in range(rnd.choice([1, 8, 80])):
                        b[rnd.randrange(len(b))] = rnd.randrange(256)
                try:
                    _f, doc = bf.parse(bytes(b), name)
                    bv.pack(doc, "x")
                except books.BookError:
                    pass
                except (zipfile.BadZipFile, ValueError, bf.zlib.error):
                    pass  # told as "damaged" by store_document (next line)
            with self.assertRaises(books.BookError):
                bv.store_document(data[:len(data) // 3] if name.startswith(("word.d", "word.o", "sample.a", "sample.m", "huff")) else b"\x00" * 90, name)


class SafePages(unittest.TestCase):
    def test_nothing_of_a_book_can_run_or_load(self):
        evil = """<p onclick="x()" style="background:url(http://e/x);position:fixed;color:red" class="mv-overlay a">Text
          <a href="javascript:x()">j</a><a href="data:text/html,x">d</a><a href="https://e.org/a">out</a><img src="http://e/x.png"/>
          <img src="data:text/html;base64,AAAA"/><object data="x"></object><embed src="x"/><form action="http://e"><input/><button>b</button></form>
          <svg onload="x()"><script>x()</script><circle r="1"/></svg><base href="http://e/"/><meta http-equiv="refresh" content="0"/></p><script>bad()</script><style>@import url(http://e)</style>"""
        b = bt.read(evil)
        nodes, n = bt.finish(b, "t")
        self.assertEqual(n, len(b.paragraphs))
        for x in tags(nodes):
            self.assertIn(x["t"], bt.TAGS)
            for k in x.get("a", {}):
                self.assertIn(k, {"class", "id", "style", "colour", "title", "lang", "dir", "colspan", "rowspan", "start", "value", "type", "width", "height", "src", "alt", "href", "to", "at"})
            self.assertTrue(all(c.startswith(("bk-", "mv-gone")) for c in x.get("a", {}).get("class", "").split()))
        flat = str(nodes)
        for bad in ("javascript", "http://", "data:text", "onclick", "position", "bad()"):
            self.assertNotIn(bad, flat)

    def test_style_sheets(self):
        lay, col = bt.stylesheet("@import url(http://e/x.css);*{position:fixed}body{margin:3em;background:url(http://e)}p{display:none;font-size:12pt;color:#111}"
                                 ".a>p:hover{color:red}</style><script>x</script>.b{content:'\\3c'}h1,h2.c#d{text-align:center}@media print{p{margin:0}}", ".mv-bk")
        for bad in ("http", "fixed", "none", "script", "hover", "</", "\\"):
            self.assertNotIn(bad, lay + col)
        self.assertIn(".mv-bk p{font-size:1em}", lay)
        self.assertIn("#111", col)
        for line in lay.splitlines():
            self.assertTrue(all(s.strip().startswith(".mv-bk") for s in line.split("{")[0].split(",")), line)

    def test_only_pictures_and_fonts_are_served(self):
        i = send("g.epub", bs.epub()).json()["id"]
        get = lambda p: client.get(f"/api/books/{i}/asset/{p}")  # noqa: E731
        r = get("OPS/img/pic.png")
        self.assertEqual((r.status_code, r.headers["content-type"]), (200, "image/png"))
        self.assertIn("sandbox", r.headers["content-security-policy"])
        self.assertEqual(r.headers["x-content-type-options"], "nosniff")
        for p in ("OPS/p.opf", "OPS/text/c1.xhtml", "../book.json", "..%2Fbook.json", "%2e%2e/%2e%2e/secrets.json", "nothing.png", "C:/Windows/win.ini"):
            self.assertEqual(get(p).status_code, 404, p)
        self.assertEqual(client.get("/api/books/zzz/asset/x").status_code, 404)


class Reading(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.id = send("g.epub", bs.epub()).json()["id"]

    def test_contents_and_titles(self):
        l = client.get(f"/api/books/{self.id}/layout").json()
        self.assertEqual([(t["title"], t["depth"], t["chapter"], t.get("id")) for t in l["toc"]],
                         [("One: The Gate", 0, 0, None), ("The Wall", 1, 0, "b-wall"), ("Two: Many Tongues", 0, 1, None), ("Three: The End", 0, 2, None)])
        self.assertEqual(l["titled"], [True, True, True])

    def test_search(self):
        s = lambda q: client.get(f"/api/books/{self.id}/search", params={"q": q}).json()  # noqa: E731
        r = s("END  of the garden")
        self.assertEqual((r["total"], r["hits"][0]["chapter"], r["hits"][0]["paragraph"], r["hits"][0]["match"]), (1, 2, 1, "end of the garden"))
        self.assertEqual(s("हिन्दी")["total"], 1)
        self.assertEqual(s("comi\u006f\u0301 pin\u0303as")["total"], 1, "letters written in two parts are the same letters")
        self.assertEqual(s("   ")["total"], 0)
        self.assertEqual(s(".*")["total"], 0)
        many = client.get(f"/api/books/{self.id}/search", params={"q": "garden", "limit": 5}).json()
        self.assertGreater(many["total"], 100)
        self.assertEqual(len(many["hits"]), 5)

    def test_a_book_imported_before_opens_in_its_layout(self):
        d = books.BOOKS_DIR / self.id
        for n in ("view.json", "cover.jpg"):
            (d / n).unlink(missing_ok=True)
        before = (d / "book.json").read_bytes()
        self.assertEqual(client.get(f"/api/books/{self.id}/view/0").json()["kind"], "epub")
        self.assertEqual((d / "book.json").read_bytes(), before, "the stored text is never changed")

    def test_a_page_that_does_not_match_the_text_is_not_shown(self):
        b = {"chapters": [{"title": "a", "paragraphs": ["x"]}] * 3, "format": "epub", "book_id": self.id}
        old, books._load = books._load, lambda _i: b  # noqa: SLF001
        try:
            v = bv.chapter_view(self.id, 0)
        finally:
            books._load = old  # noqa: SLF001
        self.assertEqual((v["kind"], v["pages"]), ("text", []))
        self.assertIn("does not match", v["note"])

    def test_the_complete_backup_has_the_layout_files_too(self):
        i = send("b.azw3", bs.azw3()).json()["id"]
        names = zipfile.ZipFile(io.BytesIO(client.get("/api/backup/full").content)).namelist()
        for n in ("book.json", "content.zip", "view.json", "cover.jpg", "source.azw3"):
            self.assertTrue(any(x.endswith(f"books/{i}/{n}") for x in names), n)

    def test_how_far(self):
        def at(c, p):
            client.put(f"/api/books/{self.id}/progress", json={"chapter": c, "paragraph": p})
            return client.get(f"/api/books/{self.id}").json()["percent"]
        self.assertEqual(at(0, 0), 0)
        self.assertTrue(0 < at(0, 12) < at(2, 0) < 100)
        self.assertEqual(at(2, 2), 100)


class PdfPages(unittest.TestCase):
    def test_pages_lines_and_sections(self):
        i = send("p.pdf", bs.pdf(), as_kind="book").json()["id"]
        b = client.get(f"/api/books/{i}").json()
        self.assertEqual([c["title"] for c in b["chapters"]], ["Chapter 1", "Chapter 2", "Chapter 3"])
        l = client.get(f"/api/books/{i}/layout").json()
        self.assertEqual(l["starts"], [[0], [1], [2]])
        self.assertEqual([(t["chapter"], t["page"]) for t in l["toc"]], [(0, 0), (1, 1), (2, 2)])
        r = client.get(f"/api/books/{i}/pdf/1/image", params={"w": 900})
        self.assertEqual((r.headers["content-type"], r.content[:2]), ("image/jpeg", b"\xff\xd8"))
        lines = client.get(f"/api/books/{i}/pdf/1/lines").json()["lines"]
        own = [x for x in lines if x.get("c") == 1 and x.get("p") == 0]
        self.assertIn("silver river", " ".join(x["text"] for x in own))
        self.assertTrue(all(0 <= x["x"] <= 1 and 0 <= x["y"] <= 1 for x in lines))
        for u in ("pdf/9/image", "pdf/9/lines", "pdf/-1/image"):
            self.assertIn(client.get(f"/api/books/{i}/{u}").status_code, (404, 422))

    def test_a_paragraph_over_two_pages(self):
        s = "".join(random.Random(3).choices("abcdefghijklmnopqrstuvwxyz", k=120))
        self.assertEqual(bv._spans(s, "zz" + s[70:] + "yy", 0), [(2, 52)])  # noqa: SLF001
        self.assertEqual(bv._spans(s, "head" + s[:60] + "||" + s[60:], 0), [(4, 64), (66, 126)])  # noqa: SLF001

    def test_printed_contents_lines_are_not_chapters(self):
        t = "Contents\n\nChapter One ........ 3\n\nChapter Two . . . . . 9\n\nChapter One\n\nIt begins.\n\nChapter Two\n\nIt ends."
        self.assertEqual([c["title"] for c in books.parse_text(t)["chapters"]], ["Section 1", "Chapter One", "Chapter Two"])


class TextFiles(unittest.TestCase):
    def test_encodings(self):
        for text, names in (("第1章 はじまり。むかしむかし、あるところにおじいさんがいました。", ("cp932", "euc_jp", "utf-16")),
                            ("옛날 옛적에 할아버지가 살았습니다. 그는 산으로 갔다.", ("cp949",)), ("他不是一个普通的人，我们都知道这件事是真的。", ("gb18030",)),
                            ("他不是一個普通的人，我們都知道這件事是真的。", ("big5",)), ("Жил был старик со своею старухой у самого синего моря.", ("cp1251",)),
                            ("¿Dónde está el niño? Mañana comeremos piñas en la montaña con José.", ("cp1252", "utf-16-le", "utf-16-be"))):
            for n in names:
                self.assertEqual(books.decode_text_file(text.encode(n)), text, n)

    def test_a_long_text_without_chapters_is_cut_nothing_lost(self):
        ps = [f"Line {i}." for i in range(7001)]
        ch = books.parse_text("\n\n".join(ps))["chapters"]
        self.assertEqual([p for c in ch for p in c["paragraphs"]], ps)
        self.assertLessEqual(max(len(c["paragraphs"]) for c in ch), books.LONG_SECTION)


if __name__ == "__main__":
    unittest.main()
