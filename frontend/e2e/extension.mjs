// Real-browser check of the MangaVerse Capture extension (extension/ folder):
// Chrome loads the unpacked extension (DevTools Extensions.loadUnpacked), a
// local test "chapter" site is opened, and the real popup is driven: pair,
// find images, send, and the chapter appears in the isolated test library.
//
// Test-only instrumentation (stated honestly): the popup is opened as a tab,
// so its chrome.tabs.query({active}) is pointed at the chapter tab; clicks are
// sent with userGesture:true. Nothing else in the extension is replaced.
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { deflateSync } from "node:zlib";
import { fileURLToPath } from "node:url";
const EXTENSION = fileURLToPath(new URL("../../extension", import.meta.url));

const [web, api] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };

// ---- Tiny PNG encoder (solid colour pages, each distinct).
const crcT = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (b) => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
const chunk = (type, data) => { const len = Buffer.alloc(4); len.writeUInt32BE(data.length); const td = Buffer.concat([Buffer.from(type), data]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([len, td, c]); };
function png(w, h, [r, g, b]) {
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  const row = Buffer.alloc(1 + w * 3); for (let x = 0; x < w; x++) { row[1 + x * 3] = r; row[2 + x * 3] = g; row[3 + x * 3] = b; }
  const raw = Buffer.concat(Array.from({ length: h }, () => row));
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", ihdr), chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
}
const images = { "/p1.png": png(400, 600, [200, 30, 30]), "/p2.png": png(400, 600, [30, 200, 30]), "/p3.png": png(400, 600, [30, 30, 200]),
  "/p4.png": png(400, 600, [200, 200, 30]), "/logo.png": png(120, 40, [0, 0, 0]) };
const SITE_PORT = 9381;
const site = createServer((req, res) => {
  const path = req.url.split("?")[0];
  if (images[path]) { res.writeHead(200, { "Content-Type": "image/png" }); return res.end(images[path]); } // no CORS headers
  if (path === "/chapter") {
    res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
    return res.end(`<!doctype html><title>Test Manga Chapter 7</title><img src="/logo.png">
      <img src="/p1.png"><img src="/p2.png"><img src="/p1.png"><img src="/p3.png">
      <img src="http://localhost:${SITE_PORT}/p4.png"><p>end</p>`);
  }
  if (path === "/novel") {
    const para = (i) => `<p>Fang Yue walked up the mountain path for the ${i}th time, and the wind carried the smell of rain across the valley below him.</p>`;
    res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" });
    return res.end(`<!doctype html><title>Reverend Test - Novel Site</title><nav>Home | Login</nav>
      <script>document.cookie = "session=SECRET123";</script>
      <article><h2>Chapter 41: Rain</h2>${[1, 2, 3].map(para).join("")}<h2>Chapter 42: Wind</h2>${[4, 5].map(para).join("")}</article>
      <aside>Ads</aside>`);
  }
  res.writeHead(404); res.end();
});
await new Promise((r) => site.listen(SITE_PORT, "127.0.0.1", r));

// ---- Chrome with the extension.
const port = 9382;
const proc = spawn(process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", ["--headless=new",
  `--remote-debugging-port=${port}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), "mv-ext-"))}`, "--no-first-run",
  "--enable-unsafe-extension-debugging", "about:blank"], { stdio: "ignore" });
let v; for (let i = 0; i < 60 && !v; i++) { try { v = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); } catch { await sleep(200); } }
function connect(url) {
  const ws = new WebSocket(url); let id = 0; const pend = new Map();
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } });
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async (expr) => (await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true, userGesture: true })).result?.result?.value;
  return { ws, send, ev, open: new Promise((r) => ws.addEventListener("open", r)) };
}
const browser = connect(v.webSocketDebuggerUrl); await browser.open;
const loaded = await browser.send("Extensions.loadUnpacked", { path: EXTENSION });
const extId = loaded.result?.id;
ok("Chrome loads the unpacked extension (manifest valid)", !!extId, JSON.stringify(loaded.error ?? ""));

await browser.send("Target.createTarget", { url: `http://127.0.0.1:${SITE_PORT}/chapter` });
await browser.send("Target.createTarget", { url: `chrome-extension://${extId}/popup.html` });
await sleep(2000);
const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const popupT = targets.find((t) => t.url.startsWith(`chrome-extension://${extId}/popup.html`));
const P = connect(popupT.webSocketDebuggerUrl); await P.open; await P.send("Runtime.enable");
const text = (id) => P.ev(`document.getElementById(${JSON.stringify(id)}).textContent`);
const waitText = async (id, re, ms = 20000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { const t = await text(id); if (re.test(t || "")) return t; await sleep(250); } return await text(id); };
const setVal = (id, val) => P.ev(`document.getElementById(${JSON.stringify(id)}).value = ${JSON.stringify(val)}`);
const clickId = (id) => P.ev(`document.getElementById(${JSON.stringify(id)}).click()`);

// Point "the active tab" at the chapter tab (the popup is a tab here, not a popup).
await P.ev(`(async () => { const [t] = await chrome.tabs.query({ url: "http://127.0.0.1:${SITE_PORT}/*" });
  chrome.tabs.query = async () => [t]; return t.id; })()`);

// Pairing created from the app (local, no Origin header).
const token = (await (await fetch(`${api}/api/capture/pairing`, { method: "POST" })).json()).token;

await setVal("app", "https://evil.example"); await setVal("token", token); await clickId("connectBtn");
ok("refuses a non-local app address", /only talks to MangaVerse/.test(await waitText("connectMsg", /./)));
await setVal("app", api); await setVal("token", "mvp_" + "x".repeat(43)); await clickId("connectBtn");
ok("wrong pairing code is refused by the app", /Could not connect/.test(await waitText("connectMsg", /Could not/)));
await setVal("token", token); await clickId("connectBtn");
ok("connects with the pairing code", /Connected/.test(await waitText("connectMsg", /Connected/)));
const st = await (await fetch(`${api}/api/capture/pairing`)).json();
ok("app shows the extension as bound", st.extension_bound === true);

await clickId("findBtn");
const found = await waitText("findMsg", /found|No page/);
ok("finds the 4 page images in page order; icon and repeat ignored", /^4 page images found/.test(found), found);
ok("title taken from the tab", (await P.ev(`document.getElementById("title").value`)) === "Test Manga Chapter 7");

await clickId("sendBtn");
const partial = await waitText("sendMsg", /could not be read/);
ok("cross-site image without permission is reported, not forced", /1 image\(s\) could not be read through the page/.test(partial), partial);
ok("offers to allow that one image site", (await P.ev(`!document.getElementById("allowBtn").classList.contains("hidden")`)) === true);
await clickId("allowBtn");
ok("after allowing, the image is read without cookies", /All images read/.test(await waitText("sendMsg", /All images|still/)));
await clickId("sendBtn");
const done = await waitText("sendMsg", /Imported|failed|already/, 60000);
ok("chapter imported into MangaVerse", /Imported “Test Manga Chapter 7” with 4 pages/.test(done), done);

const lib = await (await fetch(`${api}/api/library`)).json();
const m = (lib.items ?? lib).find((x) => x.title === "Test Manga Chapter 7");
ok("library has the chapter with 4 pages", m?.total_pages === 4, JSON.stringify({ pages: m?.total_pages }));
if (m) {
  const pageBytes = await (await fetch(`${api}/api/library/${m.manga_id}/pages/1/image`)).arrayBuffer().catch(() => null);
  ok("page 1 is served by the reader", pageBytes && pageBytes.byteLength > 100);
  const order = [];
  for (let n = 1; n <= 4; n++) {
    const b = Buffer.from(await (await fetch(`${api}/api/library/${m.manga_id}/pages/${n}/image`)).arrayBuffer());
    order.push(Object.keys(images).find((k) => images[k].equals(b)) ?? "re-encoded");
  }
  ok("pages kept in the chapter's order, bytes unchanged", JSON.stringify(order) === JSON.stringify(["/p1.png", "/p2.png", "/p3.png", "/p4.png"]), JSON.stringify(order));
}

await clickId("sendBtn");
ok("sending the same chapter again is caught as a duplicate", /already in your library/i.test(await waitText("sendMsg", /already|Imported .*Chapter 7.* with 4 pages\.\n?$/, 30000)));

// The MangaVerse app is open in another tab while the user captures.
await fetch(`${api}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });
await browser.send("Target.createTarget", { url: `${web}/books` });
await sleep(3500);
let appT; for (let i = 0; i < 80 && !appT; i++) { appT = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === "page" && t.url.startsWith(`${web}/books`)); if (!appT) await sleep(250); } // a slow computer needs longer to get there
const A = appT ? connect(appT.webSocketDebuggerUrl) : null; if (A) await A.open;
// Open means: shown, and it has asked once what was captured before (a loaded computer needs more than 3.5 s).
for (let i = 0; i < 120 && A; i++) { if (await A.ev(`(document.querySelector("main")?.innerText ?? "").length > 40 && performance.getEntriesByType("resource").some((x) => x.name.includes("/api/capture/events") && x.responseEnd)`)) break; await sleep(250); }
await sleep(300);

ok("a chapter captured before the app was opened is not announced as new", !!A && !/Captured from the browser/.test(await A.ev("document.body.innerText")));

// Novel chapter text: same tab, now on a web-novel page.
const before = (await (await fetch(`${api}/api/capture/events`)).json()).seq;
await P.ev(`(async () => { const [t] = await chrome.tabs.query({}); await chrome.tabs.update(t.id, { url: "http://127.0.0.1:${SITE_PORT}/novel" }); })()`);
await sleep(1500);
await clickId("textBtn");
const tdone = await waitText("textMsg", /Added|Already|Could not|Not enough/, 30000);
ok("chapter text captured as a book with its 2 chapters", /Added .*\(2 chapters\)/.test(tdone), tdone);
const bl = (await (await fetch(`${api}/api/books`)).json()).books;
const nb = bl.find((b) => b.chapter_count === 2 && /Reverend Test/.test(b.title));
ok("book is in the Books library", !!nb, JSON.stringify(bl.map((b) => b.title)));
if (nb) {
  const det = await (await fetch(`${api}/api/books/${nb.book_id}`)).json();
  const all = JSON.stringify(det);
  ok("chapter titles kept", JSON.stringify(det.chapters.map((c) => c.title)) === JSON.stringify(["Chapter 41: Rain", "Chapter 42: Wind"]));
  ok("no cookie, navigation, script or ads captured", !/SECRET123|session=|Login|Ads|document\.cookie/.test(all));
}
const evs = (await (await fetch(`${api}/api/capture/events?after=${before}`)).json()).events;
ok("the app is told about the capture", evs.some((e) => e.kind === "book" && e.id === nb?.book_id), JSON.stringify(evs));
let shown = "";
for (let i = 0; i < 40 && A; i++) { shown = await A.ev("document.body.innerText"); if (/Captured from the browser/.test(shown)) break; await sleep(250); }
ok("the app is open in another tab", !!A);
ok("the open app shows a notice naming the captured book", /Captured from the browser/.test(shown) && /Reverend Test[^\n]*2 chapters/.test(shown), (shown.match(/Captured from the browser[^]*?chapters[^\n]*/) ?? [""])[0].slice(0, 160));
for (let i = 0; i < 40 && A && !/Reverend Test/.test(await A.ev("document.querySelector('main')?.innerText ?? ''")); i++) await sleep(250); // the list is asked for after the notice
ok("the open Books list refreshes with the new book", !!A && /Reverend Test/.test(await A.ev("document.querySelector('main')?.innerText ?? ''")));
const evWeb = await fetch(`${api}/api/capture/events`, { headers: { Origin: `http://127.0.0.1:${SITE_PORT}` } });
ok("a website cannot read the capture notices", evWeb.status === 403, String(evWeb.status));
A?.ws.close();

// The endpoint refuses a website origin even with the right code.
const r = await fetch(`${api}/api/capture/hello`, { method: "POST", headers: { Origin: `http://127.0.0.1:${SITE_PORT}`, Authorization: `Bearer ${token}` } });
ok("a website cannot use the capture endpoint", r.status === 403, String(r.status));

await clickId("forgetBtn");
ok("Disconnect removes the saved code", (await P.ev(`chrome.storage.local.get(["token"]).then((s) => !s.token)`)) === true);

P.ws.close(); browser.ws.close(); proc.kill(); site.close();
console.log(fails ? `${fails} extension checks failed` : "all extension checks passed");
process.exit(fails ? 1 : 0);
