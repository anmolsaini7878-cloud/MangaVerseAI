// Real-browser check: Magic Copy-Paste. Real PNG images (drawn on a canvas)
// are put on a paste event's clipboardData together with HTML containing an
// image link and a duplicate, exactly as a browser delivers a paste.
import { launch, sleep } from "./cdp.mjs";
const [web] = process.argv.slice(2);
const b = await launch({ port: 9345 });
const txt = () => b.evaluate("document.body.innerText");
const click = (label) => b.evaluate(`(() => { const el = [...document.querySelectorAll("button")].find((x) => x.innerText.trim().startsWith(${JSON.stringify(label)})); if (!el || el.disabled) return false; el.click(); return true; })()`);
const waitFor = async (fn, ms = 20000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (await fn()) return true; await sleep(300); } return false; };
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };

await fetch(`${web}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });
await b.send("Page.navigate", { url: `${web}/library` }); await sleep(2500);
const before = (await (await fetch(`${web}/api/library`)).json());
const countBefore = (before.items ?? before).length;

// 1. Paste into a text field: normal typing paste, no dialog.
await b.evaluate(`(() => { const i = document.createElement("input"); i.id = "probe"; document.body.appendChild(i); i.focus();
  const dt = new DataTransfer(); dt.setData("text/plain", "x".repeat(500));
  i.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
await sleep(500);
ok("paste inside a text field is left alone", !(await b.evaluate(`!!document.querySelector("[data-testid=magic-paste]")`)));
await b.evaluate(`document.getElementById("probe").remove()`);

// 2. Three real page images + an exact duplicate + an image link.
await b.evaluate(`(async () => {
  const page = async (n) => { const c = document.createElement("canvas"); c.width = 600; c.height = 900;
    const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 600, 900); g.fillStyle = "#000";
    g.font = "bold 60px sans-serif"; g.fillText("PASTED PAGE " + n, 40, 200);
    const blob = await new Promise((r) => c.toBlob(r, "image/png")); return new File([blob], "p" + n + ".png", { type: "image/png" }); };
  const dt = new DataTransfer();
  const p1 = await page(1); dt.items.add(p1); dt.items.add(await page(2)); dt.items.add(await page(3));
  dt.items.add(new File([await p1.arrayBuffer()], "copy.png", { type: "image/png" }));
  dt.setData("text/html", '<img src="https://manga.example/ch1/p4.jpg">');
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
})()`);
ok("dialog shows what was really pasted", await waitFor(async () => (await txt()).includes("3 page images found (1 exact duplicate removed)")),
   (await txt()).match(/[0-9]+ page images?[^\n]*/)?.[0] ?? "");
ok("image link reported, not downloaded", (await txt()).includes("1 image link without image data"));
await b.evaluate(`(() => { const i = document.querySelector("[data-testid=paste-title]"); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set; set.call(i, "Paste Test Chapter"); i.dispatchEvent(new Event("input", { bubbles: true })); })()`);
ok("Import pages clicked", await click("Import 3 pages"));
ok("imported chapter opens in the existing reader", await waitFor(async () => (await b.evaluate("location.pathname")).startsWith("/reader/")));
const mangaId = (await b.evaluate("location.pathname")).split("/")[2];
const lib = await (await fetch(`${web}/api/library`)).json();
const items = lib.items ?? lib;
const m = items.find((x) => x.manga_id === mangaId);
ok("one new chapter with 3 pages in paste order", items.length === countBefore + 1 && m?.total_pages === 3, JSON.stringify({ pages: m?.total_pages, title: m?.title }));

// 3. Long text -> Books.
await b.send("Page.navigate", { url: `${web}/books` }); await sleep(2000);
await b.evaluate(`(() => { const dt = new DataTransfer();
  dt.setData("text/plain", "Chapter 1: Rain\\n\\n" + "It rained all night. ".repeat(15) + "\\n\\nChapter 2: Sun\\n\\nMorning came.");
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
ok("text paste offers a book", await waitFor(async () => (await txt()).includes("Open text as a book")));
await click("Open text as a book");
ok("text opens in Books with its chapters", await waitFor(async () => (await b.evaluate("location.pathname")).startsWith("/books/") && (await txt()).includes("It rained all night.")));
const opts = await b.evaluate(`[...document.querySelectorAll("[data-testid=book-chapter] option")].map((o) => o.textContent)`);
ok("chapters split at headings", JSON.stringify(opts) === JSON.stringify(["1. Chapter 1: Rain", "2. Chapter 2: Sun"]), JSON.stringify(opts));

// 4. Nothing useful: an empty-ish paste does not open anything.
await b.evaluate(`(() => { const dt = new DataTransfer(); dt.setData("text/plain", "   ");
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
await sleep(500);
ok("blank paste opens nothing", !(await b.evaluate(`!!document.querySelector("[data-testid=magic-paste]")`)));

// 5. Visible Paste entries (not only Ctrl+V).
await b.send("Page.navigate", { url: `${web}/library` }); await sleep(2000);
ok("header Paste button visible", await b.evaluate(`!!document.querySelector("[data-testid=paste-button]")?.offsetParent`));
await b.send("Page.navigate", { url: `${web}/books` }); await sleep(2000);
ok("Books page has its own Paste button", await b.evaluate(`!!document.querySelector("[data-testid=books-paste]")?.offsetParent`));

// 6. A web chapter copied as HTML: headings and paragraphs kept, page clutter dropped.
await b.evaluate(`(() => { const dt = new DataTransfer();
  const para = "The lanterns swayed above the river while the ferryman counted coins. ".repeat(4);
  dt.setData("text/html", '<nav>Home | Next chapter</nav><script>alert(1)</script><h1>River Tales</h1>' +
    '<h2>Chapter 1: Lanterns</h2><p>' + para + '</p><p>Second paragraph stays separate.</p>' +
    '<h2>Chapter 2: Coins</h2><p>' + para + '</p><form><button>Subscribe</button></form>');
  dt.setData("text/plain", "River Tales Chapter 1: Lanterns " + para + " Second paragraph stays separate. Chapter 2: Coins " + para);
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
ok("HTML chapter paste offers a book", await waitFor(async () => (await txt()).includes("Open text as a book")));
await click("Open text as a book");
ok("HTML chapter opens in Books", await waitFor(async () => (await b.evaluate("location.pathname")).startsWith("/books/") && (await txt()).includes("Second paragraph stays separate.")));
const hopts = await b.evaluate(`[...document.querySelectorAll("[data-testid=book-chapter] option")].map((o) => o.textContent)`);
ok("chapters from the HTML headings", JSON.stringify(hopts) === JSON.stringify(["1. Chapter 1: Lanterns", "2. Chapter 2: Coins"]), JSON.stringify(hopts));
const body = await txt();
ok("menus, scripts and buttons from the web page not imported", !body.includes("Next chapter") && !body.includes("alert(1)") && !body.includes("Subscribe"));
const bookId = (await b.evaluate("location.pathname")).split("/")[2];
const bk = await (await fetch(`${web}/api/books/${bookId}`)).json();
ok("book title from the page heading", bk.title === "River Tales", bk.title);

// 7. Numbered files out of order, a gap, and an interrupted (cut-off) image.
await b.send("Page.navigate", { url: `${web}/library` }); await sleep(2000);
await b.evaluate(`(async () => {
  const page = async (n) => { const c = document.createElement("canvas"); c.width = 600; c.height = 900 + n;
    const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 600, 900 + n); g.fillStyle = "#000";
    g.font = "bold 60px sans-serif"; g.fillText("NUMBERED " + n, 40, 200);
    return new Uint8Array(await (await new Promise((r) => c.toBlob(r, "image/png"))).arrayBuffer()); };
  const dt = new DataTransfer();
  for (const n of [5, 1, 3]) dt.items.add(new File([await page(n)], "page_" + n + ".png", { type: "image/png" }));
  const cut = await page(2);
  dt.items.add(new File([cut.slice(0, cut.length - 200)], "page_2.png", { type: "image/png" }));
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
})()`);
ok("dialog opens for numbered pages", await waitFor(async () => (await txt()).includes("page images found")));
const t7 = await txt();
ok("put in page-number order", await b.evaluate(`!!document.querySelector("[data-testid=paste-reordered]")`));
ok("missing page 4 reported", /Possibly missing page: 4\b/.test(t7), t7.match(/Possibly missing[^\n]*/)?.[0] ?? "");
ok("cut-off image reported by name", /1 image is cut off[^\n]*page_2\.png/.test(t7), t7.match(/[0-9]+ images? (is|are) cut off[^\n]*/)?.[0] ?? "");
ok("cut-off image left out by default", await click("Import 3 pages"));
ok("numbered chapter opens", await waitFor(async () => (await b.evaluate("location.pathname")).startsWith("/reader/")));
const nid = (await b.evaluate("location.pathname")).split("/")[2];
const heights = await b.evaluate(`(async () => { const out = []; for (let i = 1; i <= 3; i++) {
  const im = new Image(); im.src = "${web}/api/library/${nid}/pages/" + i + "/image"; await im.decode(); out.push(im.naturalHeight); } return out; })()`);
ok("pages stored in number order 1, 3, 5 at full size", JSON.stringify(heights) === JSON.stringify([901, 903, 905]), JSON.stringify(heights));

b.close();
console.log(fails ? `${fails} paste checks failed` : "all paste checks passed");
process.exit(fails ? 1 : 0);
