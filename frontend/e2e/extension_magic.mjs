// Real-browser check of the extension's "Send this chapter to Magic
// Copy-Paste" (extension/ folder) against CONTROLLED LOCAL test pages only:
// mixed text + pictures in nested containers with page furniture (menus,
// header, aside, footer, a cookie-setting script, a comment form), lazy
// images (IntersectionObserver), a vertical strip with its own page numbering,
// a missing (404) image, a repeated picture, a long chapter whose images
// are too large for one request (sent in parts); CSS background pictures,
// srcset / <picture>, readable and protected canvases, revoked blob: pictures,
// same-site and other-site frames, shadow DOM, ads / related / comments,
// an inner scroll box with infinite loading, pictures from other sites;
// closing the popup mid-capture, Stop, failure + Resume, multi-page chapters
// and "Open in MangaVerse".
//
// Test-only instrumentation (stated honestly): the popup is opened as a tab,
// so chrome.tabs.query is pointed at the test site tab; clicks are sent with
// userGesture:true. Nothing else in the extension is replaced. No real website
// is contacted.
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { deflateSync } from "node:zlib";
import { randomBytes } from "node:crypto";
import { fileURLToPath } from "node:url";
const EXTENSION = fileURLToPath(new URL("../../extension", import.meta.url));

const [web, api] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };

// ---- PNG encoder: each picture gets its own stripe pattern (distinct by hash).
const crcT = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (b) => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
const chunk = (type, data) => { const len = Buffer.alloc(4); len.writeUInt32BE(data.length); const td = Buffer.concat([Buffer.from(type), data]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([len, td, c]); };
function pngRaw(w, h, raw) {
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", ihdr), chunk("IDAT", deflateSync(raw, { level: 1 })), chunk("IEND", Buffer.alloc(0))]);
}
function page(w, h, seed) {
  const raw = Buffer.alloc((1 + w * 3) * h);
  for (let y = 0; y < h; y++) {
    const o = y * (1 + w * 3);
    for (let x = 0; x < w; x++) {
      const on = (Math.floor(x / (8 + seed * 5)) + Math.floor(y / (11 + seed * 7))) % 2;
      const v = on ? 30 + seed * 20 : 230 - seed * 9;
      raw[o + 1 + x * 3] = v; raw[o + 2 + x * 3] = (v + seed * 40) % 256; raw[o + 3 + x * 3] = 255 - v;
    }
  }
  return pngRaw(w, h, raw);
}
function noise(w, h) { // incompressible: a large real file
  const raw = randomBytes((1 + w * 3) * h);
  for (let y = 0; y < h; y++) raw[y * (1 + w * 3)] = 0;
  return pngRaw(w, h, raw);
}
const img = {};
for (let i = 1; i <= 6; i++) img[`/m/p${i}.png`] = page(500, 700, i);
for (let i = 1; i <= 6; i++) img[`/lazy/l${i}.png`] = page(520, 760, i + 3);
for (let i = 1; i <= 4; i++) img[`/strip/s${i}.png`] = page(700, 1100, i + 1);
for (let i = 1; i <= 4; i++) img[`/big/b${i}.png`] = noise(2300, 2300); // ~15.9 MB each: > 48 MB in all
img["/icon.png"] = page(40, 40, 1);
for (const k of ["bg1", "small", "large", "pic", "fallback", "cv", "blob", "inner", "shadow", "n1", "n2", "n3", "ad", "rel1", "rel2", "avatar", "thumb1", "thumb2"])
  img[`/src/${k}.png`] = page(k === "small" ? 300 : k.startsWith("thumb") ? 180 : 520, k === "small" ? 420 : k.startsWith("thumb") ? 260 : 760, (k.length * 7 + k.charCodeAt(0)) % 9 + 1);
for (let i = 1; i <= 9; i++) img[`/inf/i${i}.png`] = page(480, 700, (i % 8) + 1);
for (let i = 1; i <= 4; i++) img[`/multi/m${i}.png`] = page(500, 720, i + 2);
for (let i = 1; i <= 4; i++) img[`/fail/f${i}.png`] = page(510, 710, i + 4);
const other = { "/x2.png": page(500, 700, 7), "/x3.png": page(500, 700, 8), "/x.png": page(400, 400, 6) };
const sizes = Object.fromEntries(Object.entries(img).map(([k, v]) => [k, v.length]));

const SITE_PORT = 9384;
const furniture = (body) => `<!doctype html><html><head><meta charset="utf-8"><title>TITLE</title></head><body>
  <header><a href="/">Home</a> Sign in</header><nav>Latest | Popular | Login</nav>
  <script>document.cookie = "session=SECRET123; path=/";</script>
  ${body}
  <aside>Sponsored: buy coins now</aside>
  <form><textarea>Leave a comment</textarea><button>Post comment</button></form>
  <footer>© Test site · Privacy</footer></body></html>`;
const pages = {
  "/mixed": furniture(`<h1>Test Saga — Chapter 12</h1>
    <div class="wrap"><div class="reading-content"><article>
      <h2>Chapter 12: The Gate</h2>
      <p>The rain had not stopped for three days.</p>
      <div class="panel"><div class="inner"><img src="/m/p1.png" alt="Page 1"></div></div>
      <p class="dialogue">Open the gate!</p>
      <p><em>Why is it so quiet?</em></p>
      <figure><img src="/m/p2.png"><figcaption>The old gate at dawn</figcaption></figure>
      <img src="/icon.png" alt="like">
      <img src="/m/missing.png" alt="Page 3">
      <section><div><img src="/m/p1.png" alt="Page 1 again"></div></section>
      <p>Mixed: 「行くぞ」 he shouted, and the door gave way.</p>
      <img src="/m/p4.png">
      <p style="display:none">HIDDEN-TEXT</p>
    </article></div></div>`).replace("TITLE", "Test Saga Ch 12"),
  "/lazy": furniture(`<main class="chapter">${[1, 2, 3, 4, 5, 6].map((i) =>
      `<div style="height:1400px"><img class="lz" data-src="/lazy/l${i}.png" alt="Page ${i}" width="520" height="760"></div>`).join("")}</main>
    <script>
      const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.src = e.target.dataset.src; io.unobserve(e.target); } }));
      document.querySelectorAll("img.lz").forEach((x) => io.observe(x));
    </script>`).replace("TITLE", "Lazy Webtoon Ep 3"),
  "/strip": furniture(`<main class="reading-content">
      <img src="/strip/s1.png" data-index="1"><img src="/strip/s3.png" data-index="3">
      <img src="/strip/s2.png" data-index="2"><img src="/strip/s4.png" data-index="4"></main>`).replace("TITLE", "Strip Ep 9"),
  "/long": furniture(`<article><h2>Chapter 99</h2>${[1, 2, 3, 4].map((i) =>
      `<p>Part ${i} of a very long chapter with large pictures.</p><img src="/big/b${i}.png">`).join("")}</article>`).replace("TITLE", "Long Chapter 99"),
};
const lazyPage = (dir, n, title) => furniture(`<main class="chapter">${Array.from({ length: n }, (_, k) =>
    `<div style="height:1400px"><img class="lz" data-src="/${dir}/${k + 1}" alt="Page ${k + 1}" width="520" height="760"></div>`).join("")}</main>
    <script>
      const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.src = e.target.dataset.src; io.unobserve(e.target); } }));
      document.querySelectorAll("img.lz").forEach((x) => io.observe(x));
    </script>`).replace("TITLE", title);
pages["/lazy-auto"] = pages["/lazy"].replace("Lazy Webtoon Ep 3", "Lazy Auto Ep 4");
pages["/slow"] = lazyPage("slow", 12, "Slow Ep 1");
pages["/sources"] = furniture(`<main class="chapter"><h2>Many kinds of pictures</h2>
  <p>One: a CSS background.</p><div class="pg" style="width:520px;height:760px;background-image:url('/src/bg1.png');background-size:cover"></div>
  <p>Two: srcset.</p><img srcset="/src/small.png 300w, /src/large.png 900w" sizes="520px" src="/src/small.png" alt="Page 2">
  <p>Three: picture.</p><picture><source srcset="/src/pic.png" type="image/png"><img src="/src/fallback.png" alt="Page 3"></picture>
  <p>Four: canvas.</p><canvas id="cv" width="520" height="760"></canvas>
  <p>Five: protected canvas.</p><canvas id="tainted" width="520" height="760"></canvas>
  <p>Six: blob picture.</p><img id="blobimg" alt="Page 6" width="520" height="760">
  <p>Seven: frame.</p><iframe src="/frame-inner" width="560" height="800"></iframe>
  <p>Eight: frame from another site.</p><iframe src="http://localhost:${9386}/frame" width="560" height="800"></iframe>
  <p>Nine: shadow.</p><div id="host"></div>
  <p>Ten: picture from an image site the extension may read.</p><img src="http://localhost:9386/x2.png" alt="Page 10">
  <p>Eleven: picture from an image site needing permission.</p><img src="http://img.test:9386/x3.png" alt="Page 11">
  <p>The end of the sources chapter.</p></main>
  <script>
    const a = new Image(); a.onload = () => document.getElementById("cv").getContext("2d").drawImage(a, 0, 0); a.src = "/src/cv.png";
    const t = new Image(); t.onload = () => document.getElementById("tainted").getContext("2d").drawImage(t, 0, 0); t.src = "http://localhost:9386/x.png";
    fetch("/src/blob.png").then((r) => r.blob()).then((b) => { const u = URL.createObjectURL(b); const i = document.getElementById("blobimg");
      i.onload = () => URL.revokeObjectURL(u); i.src = u; });
    document.getElementById("host").attachShadow({ mode: "open" }).innerHTML = '<img src="/src/shadow.png" alt="Page 9">';
  </script>`).replace("TITLE", "Sources Ch 1");
pages["/frame-inner"] = `<!doctype html><body style="margin:0"><img src="/src/inner.png"></body>`;
pages["/noise"] = furniture(`<div class="layout"><main class="chapter-content">
    <h2>Chapter 3</h2><img src="/src/n1.png"><p>She looked back once.</p><img src="/src/n2.png"><img src="/src/n3.png"></main>
  <div class="ad-slot"><img src="/src/ad.png" alt="Advertisement"></div>
  <section class="related-chapters"><h3>You may also like</h3><img src="/src/rel1.png"><img src="/src/rel2.png"></section>
  <div class="recommend-grid"><a href="/other-1"><img src="/src/thumb1.png" width="150"></a><a href="/other-2"><img src="/src/thumb2.png" width="150"></a></div>
  <section id="comments"><img src="/src/avatar.png" width="64" height="64"><p>Great chapter!! first comment</p></section></div>`).replace("TITLE", "Noise Ch 3");
pages["/infinite"] = furniture(`<div class="reader" style="height:600px;overflow-y:auto"><div id="list"></div></div>
  <script>
    const box = document.querySelector(".reader"); const list = document.getElementById("list"); let n = 0;
    const io = new IntersectionObserver((es) => es.forEach((e) => { if (e.isIntersecting) { e.target.src = e.target.dataset.src; io.unobserve(e.target); } }), { root: box });
    const more = () => { for (let k = 0; k < 3 && n < 9; k++) { n++; const d = document.createElement("div"); d.style.height = "900px";
      d.innerHTML = '<img class="lz" width="480" height="700" alt="Page ' + n + '" data-src="/inf/i' + n + '.png">'; list.appendChild(d); io.observe(d.firstChild); } };
    more(); box.addEventListener("scroll", () => { if (box.scrollTop + box.clientHeight > box.scrollHeight - 200) setTimeout(more, 300); });
  </script>`).replace("TITLE", "Infinite Ep 2");
pages["/multi/1"] = furniture(`<article><h2>Chapter 8 (page 1 of 2)</h2><img src="/multi/m1.png"><img src="/multi/m2.png"></article>`).replace("TITLE", "Multi Ch 8");
pages["/multi/2"] = furniture(`<article><h2>Chapter 8 (page 2 of 2)</h2><img src="/multi/m3.png"><img src="/multi/m4.png"></article>`).replace("TITLE", "Multi Ch 8 p2");
pages["/fail"] = furniture(`<article><h2>Chapter 5</h2>${[1, 2, 3, 4].map((i) => `<img src="/fail/f${i}.png">`).join("")}</article>`).replace("TITLE", "Fail Ch 5");
const served = [];
const site = createServer((req, res) => {
  const path = req.url.split("?")[0];
  served.push({ path, cookie: req.headers.cookie || "" });
  if (path.startsWith("/slow/")) { setTimeout(() => { res.writeHead(200, { "Content-Type": "image/png" }); res.end(page(500, 700, Number(path.slice(6)) % 8 + 1)); }, 1500); return; }
  if (img[path]) { res.writeHead(200, { "Content-Type": "image/png", "Cache-Control": "max-age=600" }); return res.end(img[path]); }
  if (pages[path]) { res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }); return res.end(pages[path]); }
  res.writeHead(404); res.end();
});
await new Promise((r) => site.listen(SITE_PORT, "127.0.0.1", r));
const SITE = `http://127.0.0.1:${SITE_PORT}`;
// Another site (no CORS headers): pictures and a frame the page cannot read.
const otherSeen = [];
const otherSite = createServer((req, res) => {
  const path = req.url.split("?")[0];
  otherSeen.push({ path, host: req.headers.host, cookie: req.headers.cookie || "", origin: req.headers.origin || "" });
  if (other[path]) { res.writeHead(200, { "Content-Type": "image/png" }); return res.end(other[path]); }
  if (path === "/frame") { res.writeHead(200, { "Content-Type": "text/html" }); return res.end('<img src="/x2.png">'); }
  res.writeHead(404); res.end();
});
await new Promise((r) => otherSite.listen(9386, "127.0.0.1", r));

// ---- Chrome with the real unpacked extension.
const port = 9385;
const proc = spawn(process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", ["--headless=new",
  `--remote-debugging-port=${port}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), "mv-extm-"))}`, "--no-first-run",
  "--window-size=1200,900", "--host-resolver-rules=MAP img.test 127.0.0.1, MAP localhost 127.0.0.1", "--enable-unsafe-extension-debugging", "about:blank"], { stdio: "ignore" });
let v; for (let i = 0; i < 60 && !v; i++) { try { v = await (await fetch(`http://127.0.0.1:${port}/json/version`)).json(); } catch { await sleep(200); } }
function connect(url) {
  const ws = new WebSocket(url); let id = 0; const pend = new Map();
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } });
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async (expr) => (await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true, userGesture: true })).result?.result?.value;
  return { ws, send, ev, open: new Promise((r) => ws.addEventListener("open", r)) };
}
const browser = connect(v.webSocketDebuggerUrl); await browser.open;
const extId = (await browser.send("Extensions.loadUnpacked", { path: EXTENSION })).result?.id;
ok("Chrome loads the unpacked extension", !!extId);

await browser.send("Target.createTarget", { url: `${SITE}/mixed` });
let P;
let popupTarget;
const openPopup = async () => {
  popupTarget = (await browser.send("Target.createTarget", { url: `chrome-extension://${extId}/popup.html` })).result.targetId;
  await sleep(1500);
  const t = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((x) => x.id === popupTarget);
  P = connect(t.webSocketDebuggerUrl);
  await P.open; await P.send("Runtime.enable");
  // The popup is a tab here: "the active tab" is pointed at the chapter tab (live address).
  await P.ev(`(async () => { const [t] = await chrome.tabs.query({ url: "${SITE}/*" }); const id = t.id; chrome.tabs.query = async () => [await chrome.tabs.get(id)]; return id; })()`);
};
await openPopup();
const text = (id) => P.ev(`document.getElementById(${JSON.stringify(id)}).textContent`);
const waitText = async (id, re, ms = 30000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { const t = await text(id); if (re.test(t || "")) return t; await sleep(250); } return await text(id); };
const setVal = (id, val) => P.ev(`document.getElementById(${JSON.stringify(id)}).value = ${JSON.stringify(val)}`);
const clickId = (id) => P.ev(`document.getElementById(${JSON.stringify(id)}).click()`);
const goto = async (path) => {
  await P.ev(`(async () => { const [t] = await chrome.tabs.query({}); await chrome.tabs.update(t.id, { url: "${SITE}${path}?token=abc#frag", active: true }); })()`);
  // The chapter tab is the visible one, as when a person clicks the toolbar button
  // (background tabs do not run IntersectionObserver lazy loading).
  const tt = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.url.startsWith(SITE));
  if (tt) await browser.send("Target.activateTarget", { targetId: tt.id });
  await sleep(1800);
};

const token = (await (await fetch(`${api}/api/capture/pairing`, { method: "POST" })).json()).token;
await setVal("app", api); await setVal("token", token); await clickId("connectBtn");
ok("connects with the pairing code", /Connected/.test(await waitText("connectMsg", /Connected|Could not/)));

const sessions = async () => (await (await fetch(`${api}/api/magic/sessions`)).json()).sessions;
const full = async (id) => (await fetch(`${api}/api/magic/sessions/${id}`)).json();
const bytesOf = async (sid, sha) => Buffer.from(await (await fetch(`${api}/api/magic/sessions/${sid}/images/${sha}`)).arrayBuffer());
const sendChapter = async (scroll, { continueLast = false, until = /^Sent|Could not|No chapter|Stopped|Sending stopped/ } = {}) => {
  await P.ev(`document.getElementById("scrollMode").value = ${JSON.stringify(scroll === true ? "always" : scroll === false ? "never" : scroll)}`);
  await P.ev(`document.getElementById("continueLast").checked = ${continueLast}`);
  await P.ev(`document.getElementById("chapterMsg").textContent = ""`);
  await clickId("chapterBtn");
  return waitText("chapterMsg", until, 180000);
};
const report = () => text("chapterReport");
const bySource = async (path) => (await sessions()).find((s) => s.source_url === `${SITE}${path}`);

// ---- 1. Mixed chapter in nested containers, with page furniture.
await goto("/mixed");
const m1 = await sendChapter("auto");
ok("automatic mode does not scroll when every picture has loaded", !/scrolled to load/.test(await report()), await report());
ok("mixed chapter sent", /^Sent: 3 image\(s\)/.test(m1), JSON.stringify(m1));
ok("the popup reports the missing image and the ignored icon", /1 image\(s\) could not be captured/.test(m1) && /1 small icon/.test(m1), m1);
const s1 = await bySource("/mixed");
ok("a session exists for the page, query and fragment removed", !!s1, JSON.stringify((await sessions()).map((s) => s.source_url)));
if (s1) {
  const f = await full(s1.id);
  const by = Object.fromEntries(f.blocks.map((b) => [b.id, b]));
  const seq = f.reconstruction.order.map((id) => by[id]);
  const kinds = seq.map((b) => b.kind === "image" ? `img:${b.image.name}` : b.kind === "image_ref" ? "missing" : `${b.kind}:${b.text}`);
  const want = ["heading:Test Saga — Chapter 12", "heading:Chapter 12: The Gate", "text:The rain had not stopped for three days.", "img:p1.png",
    "text:Open the gate!", "text:Why is it so quiet?", "img:p2.png", "text:The old gate at dawn", "missing",
    "img:p1.png", "text:Mixed: 「行くぞ」 he shouted, and the door gave way.", "img:p4.png"];
  ok("text and pictures in the page's reading order", JSON.stringify(kinds) === JSON.stringify(want), JSON.stringify(kinds));
  const all = JSON.stringify(f);
  ok("no menus, header, aside, comment form, footer, hidden text, script or cookie captured",
    !/Sign in|Login|Sponsored|Leave a comment|Post comment|Privacy|HIDDEN-TEXT|SECRET123|document\.cookie/.test(all));
  const roles = Object.fromEntries(seq.filter((b) => b.kind === "text").map((b) => [b.text, b.role]));
  ok("roles from the page's markup: dialogue class, italics, figcaption",
    roles["Open the gate!"] === "dialogue" && roles["Why is it so quiet?"] === "thought" && roles["The old gate at dawn"] === "caption", JSON.stringify(roles));
  const imgs = seq.filter((b) => b.kind === "image");
  const same = await Promise.all(imgs.map(async (b) => (await bytesOf(s1.id, b.image.sha)).equals(img[`/m/${b.image.name}`])));
  ok("image bytes stored unchanged", same.every(Boolean), JSON.stringify(same));
  ok("the repeated picture is stored once and flagged, not dropped",
    imgs[0].image.sha === imgs[2].image.sha && f.reconstruction.flags.some((x) => x.type === "duplicate_exact" && x.blocks.includes(imgs[2].id)), JSON.stringify(f.reconstruction.flags.map((x) => x.type)));
  const miss = seq.find((b) => b.kind === "image_ref");
  ok("the missing image keeps its place with an honest reason", /failed to load on the page itself/.test(miss?.note ?? miss?.error ?? JSON.stringify(miss)), JSON.stringify(miss));
  ok("caption linked to the picture above it", f.reconstruction.associations?.[seq[7].id] === seq[6].id);
}
// The page's own script set a cookie; the captured data must not contain it.
ok("the cookie set by the page is not in anything sent to MangaVerse", !JSON.stringify(await sessions()).includes("SECRET123"));

// ---- 2. Lazy images: without scrolling, then with "scroll first" (same session, links filled).
await goto("/lazy");
const l1 = await sendChapter(false);
const s2a = await bySource("/lazy");
const fa = s2a ? await full(s2a.id) : null;
const loadedA = fa ? fa.blocks.filter((b) => b.kind === "image").length : -1;
const missingA = fa ? fa.blocks.filter((b) => b.kind === "image_ref").length : -1;
ok("without scrolling: unloaded lazy images are placeholders that say so", loadedA >= 1 && loadedA < 6 && loadedA + missingA === 6 && /had not loaded/.test(l1),
  JSON.stringify({ loadedA, missingA, l1 }));
const l2 = await sendChapter(true);
ok("with “scroll first”: every lazy image captured", /^Sent: 6 image\(s\)/.test(l2), l2);
const s2 = await bySource("/lazy");
ok("lazy page session found", !!s2);
if (s2) {
  const f = await full(s2.id);
  ok("the second capture continued the same session", s2.id === s2a?.id && (f.ops?.length ?? 0) === 2, JSON.stringify({ ops: f.ops?.length }));
  const by = Object.fromEntries(f.blocks.map((b) => [b.id, b]));
  const order = f.reconstruction.order.map((id) => by[id]).filter((b) => b.kind === "image" || b.kind === "image_ref");
  const names = order.filter((b) => !f.reconstruction.skipped.includes(b.id)).map((b) => b.image?.name ?? "missing");
  ok("placeholders filled in, 6 pages in order, nothing doubled", JSON.stringify(names) === JSON.stringify(["l1.png", "l2.png", "l3.png", "l4.png", "l5.png", "l6.png"]), JSON.stringify(names));
  ok("lazy-page images all intact", (await Promise.all(order.filter((b) => b.image).map(async (b) => (await bytesOf(s2.id, b.image.sha)).equals(img[`/lazy/${b.image.name}`])))).every(Boolean));
}

// ---- 3. Vertical strip whose page numbering differs from the DOM order.
await goto("/strip");
const t3 = await sendChapter("auto");
ok("strip sent", /^Sent: 4 image\(s\)/.test(t3), t3);
const s3 = await bySource("/strip");
ok("strip page session found", !!s3);
if (s3) {
  const f = await full(s3.id);
  const by = Object.fromEntries(f.blocks.map((b) => [b.id, b]));
  const names = f.reconstruction.order.map((id) => by[id].image?.name);
  ok("ordered by the page's own numbering (data-index)", JSON.stringify(names) === JSON.stringify(["s1.png", "s2.png", "s3.png", "s4.png"]), JSON.stringify(names));
  ok("the order evidence says why", f.reconstruction.order_evidence.some((e) => e.basis === "the page's own image numbering"), JSON.stringify(f.reconstruction.order_evidence));
}

// ---- 4. Long chapter: ~64 MB of pictures, sent in parts to one session.
await goto("/long");
// Start, then close the popup at once: the capture runs in the background worker.
await P.ev(`document.getElementById("scrollMode").value = "auto"; document.getElementById("continueLast").checked = false`);
await clickId("chapterBtn");
await sleep(400);
P.ws.close();
await browser.send("Target.closeTarget", { targetId: popupTarget });
let s4 = null;
for (let i = 0; i < 240 && !s4; i++) { s4 = (await sessions()).find((x) => x.source_url === `${SITE}/long` && !x.receiving && x.counts?.images === 4) ?? null; if (!s4) await sleep(500); }
ok("closing the popup does not stop the capture: the long chapter arrives complete", !!s4);
await openPopup();
const t4 = await waitText("chapterMsg", /^Sent|Could not/, 20000);
ok("the reopened popup shows the finished capture", /^Sent: 4 image\(s\)/.test(t4), t4);
ok("long chapter session found", !!s4);
if (s4) {
  const f = await full(s4.id);
  const imgs = f.reconstruction.order.map((id) => f.blocks.find((b) => b.id === id)).filter((b) => b.kind === "image");
  ok("it arrived in more than one part, as one operation", (f.ops?.length ?? 0) === 1 && (f.ops[0].parts ?? 0) >= 2 && f.ops[0].status !== "receiving", JSON.stringify(f.ops?.map((o) => ({ p: o.parts, s: o.status }))));
  ok("four large pictures, in order, bytes intact", imgs.length === 4 && (await Promise.all(imgs.map(async (b, i) => b.image.name === `b${i + 1}.png` && (await bytesOf(s4.id, b.image.sha)).equals(img[`/big/b${i + 1}.png`])))).every(Boolean),
    JSON.stringify(imgs.map((b) => b.image.name)));
  ok("text kept between the pictures", f.blocks.filter((b) => b.kind === "text").length === 4);
}

// ---- 5. Every kind of picture source.
await goto("/sources");
await sleep(1500);
const t5 = await sendChapter("auto");
const s5 = await bySource("/sources");
ok("sources chapter sent", !!s5 && /^Sent: /.test(t5), t5);
if (s5) {
  const f = await full(s5.id);
  const by = Object.fromEntries(f.blocks.map((b) => [b.id, b]));
  const seq = f.reconstruction.order.map((id) => by[id]).filter((b) => b.kind === "image" || b.kind === "image_ref");
  const bytes = async (b) => b.image ? await bytesOf(s5.id, b.image.sha) : null;
  const want = async (b, path, from = img) => (await bytes(b))?.equals(from[path]) ?? false;
  ok("10 pictures + 1 frame from another site found, in page order", seq.length === 11, JSON.stringify(seq.map((b) => b.source ?? b.kind)));
  ok("CSS background picture captured as data", seq[0]?.source === "css-background" && await want(seq[0], "/src/bg1.png"), JSON.stringify(seq[0]?.source));
  ok("srcset: the picture the page displays (the large one)", await want(seq[1], "/src/large.png"));
  ok("<picture>: the chosen source", await want(seq[2], "/src/pic.png"));
  const cv = seq[3];
  ok("readable canvas captured as a picture", cv?.kind === "image" && cv.source === "canvas" && cv.image.w === 520 && cv.image.h === 760, JSON.stringify(cv?.image ?? cv));
  ok("protected canvas: honest reason, not a fake picture", seq[4]?.kind === "image_ref" && seq[4].missing_reason === "canvas_protected", JSON.stringify(seq[4]));
  ok("revoked blob: picture copied from the displayed picture (marked re-encoded)", seq[5]?.kind === "image" && seq[5].reencoded === true, JSON.stringify(seq[5]));
  ok("same-site frame: its picture captured", await want(seq[6], "/src/inner.png"));
  ok("frame from another site: reported, not read", seq[7]?.kind === "image_ref" && seq[7].missing_reason === "frame_other_site", JSON.stringify(seq[7]));
  ok("open shadow DOM picture captured", await want(seq[8], "/src/shadow.png"));
  ok("picture from an allowed image site read by the extension (no cookies)", await want(seq[9], "/x2.png", other) &&
    otherSeen.filter((x) => x.path === "/x2.png").every((x) => !/SECRET/.test(x.cookie)), JSON.stringify(seq[9]?.kind));
  ok("picture from a site without permission: blocked, with the reason", seq[10]?.kind === "image_ref" && seq[10].missing_reason === "blocked_cross_site" && seq[10].url === "http://img.test:9386/x3.png", JSON.stringify(seq[10]));
  ok("text kept between the pictures", f.blocks.some((b) => b.text === "Seven: frame.") && f.blocks.some((b) => b.text === "The end of the sources chapter."));
  ok("counts: as data vs blocked vs protected", f.counts.images_as_data === 8 && f.counts.images_missing_by_reason.blocked_cross_site === 1 &&
    f.counts.images_missing_by_reason.canvas_protected === 1 && f.counts.images_missing_by_reason.frame_other_site === 1 && f.counts.images_reencoded >= 2, JSON.stringify(f.counts));
  ok("popup offers to allow the blocked image site", (await P.ev(`!document.getElementById("allowChapterBtn").classList.contains("hidden")`)) === true);
  const rep5 = await report();
  ok("popup report lists the reasons", /captured as data: 8/.test(rep5) && /blocked \(another site\): 1/.test(rep5) && /protected canvas: 1/.test(rep5), rep5);
  // "Allow" opens Chrome's own permission prompt. Automated Chrome cannot answer
  // it (it stays open), so this checks the part that matters for consent: until
  // the user says yes, nothing is read. The after-yes path is unit-tested
  // (lib.test.mjs, background with a fake browser).
  const before = (await full(s5.id)).counts;
  const seenBefore = otherSeen.filter((x) => x.host?.startsWith("img.test")).length;
  await clickId("allowChapterBtn");
  await sleep(4000);
  const after = (await full(s5.id)).counts;
  console.log("INFO permission prompt in automated Chrome:", JSON.stringify(await text("chapterMsg")));
  ok("before the user answers Chrome's prompt nothing is read or added", JSON.stringify(after) === JSON.stringify(before) &&
    otherSeen.filter((x) => x.host?.startsWith("img.test")).length === seenBefore, JSON.stringify({ before, after }));
}

// ---- 6. Ads, related chapters, recommendations and comments are left out.
await goto("/noise");
const t6 = await sendChapter("auto");
const s6 = await bySource("/noise");
if (s6) {
  const f = await full(s6.id);
  const names = f.reconstruction.order.map((id) => f.blocks.find((b) => b.id === id)).filter((b) => b.image).map((b) => b.image.name);
  ok("only the chapter's own pictures", JSON.stringify(names) === JSON.stringify(["n1.png", "n2.png", "n3.png"]), JSON.stringify(names));
  ok("no ad, related, recommendation or comment text", !/You may also like|Great chapter|Advertisement/.test(JSON.stringify(f.blocks)));
} else ok("noise page session found", false, t6);

// ---- 7. Inner scroll box with infinite loading.
await goto("/infinite");
const t7 = await sendChapter("auto");
const s7 = await bySource("/infinite");
if (s7) {
  const f = await full(s7.id);
  const names = f.reconstruction.order.map((id) => f.blocks.find((b) => b.id === id)).filter((b) => b.image).map((b) => b.image.name);
  ok("inner scroll box scrolled; all 9 pictures (6 added while scrolling) captured in order", JSON.stringify(names) === JSON.stringify([1, 2, 3, 4, 5, 6, 7, 8, 9].map((i) => `i${i}.png`)), JSON.stringify(names) + " " + t7);
  ok("it says it scrolled the page's own scroll box", f.ops[0].capture?.scroller === "inner" && f.ops[0].capture?.scrolled === true, JSON.stringify(f.ops[0].capture));
} else ok("infinite page session found", false, t7);

// ---- 8. Automatic mode scrolls only when pictures still need to load.
await goto("/lazy-auto");
const t8 = await sendChapter("auto");
ok("automatic mode scrolled and captured all 6 lazy pictures", /^Sent: 6 image\(s\)/.test(t8) && /scrolled to load/.test(await report()), t8);

// ---- 9. Stop during scrolling: nothing half-sent.
await goto("/slow");
await P.ev(`document.getElementById("scrollMode").value = "always"; document.getElementById("continueLast").checked = false; document.getElementById("chapterMsg").textContent = ""`);
await clickId("chapterBtn");
await waitText("chapterMsg", /Scrolling/, 20000);
ok("Stop is offered while capturing", (await P.ev(`!document.getElementById("stopBtn").classList.contains("hidden")`)) === true);
await clickId("stopBtn");
const t9 = await waitText("chapterMsg", /^Stopped/, 30000);
ok("Stop ends the capture and says nothing was sent", /^Stopped\. Nothing was sent\.|^Stopped before anything was sent/.test(t9), t9);
ok("no half chapter was created", !(await bySource("/slow")));
ok("Resume is offered after Stop", (await P.ev(`!document.getElementById("resumeBtn").classList.contains("hidden")`)) === true);

// ---- 10. The app is not reachable: honest failure, then Resume completes it.
await goto("/fail");
const goodApp = await P.ev(`chrome.storage.local.get("app").then((s) => s.app)`);
await P.ev(`chrome.storage.local.set({ app: "http://127.0.0.1:9" })`);
const t10 = await sendChapter("auto", { until: /Sending stopped|Could not capture|^Sent/ });
ok("app unreachable: the capture fails with a clear reason (after retries)", /could not be reached/.test(t10), t10);
ok("Resume is offered", (await P.ev(`!document.getElementById("resumeBtn").classList.contains("hidden")`)) === true);
await P.ev(`chrome.storage.local.set({ app: ${JSON.stringify(goodApp)} })`);
await P.ev(`document.getElementById("chapterMsg").textContent = ""`);
await clickId("resumeBtn");
const t10b = await waitText("chapterMsg", /^Sent|Could not|Sending stopped/, 60000);
const s10 = await bySource("/fail");
ok("Resume sends the chapter", /^Sent: 4 image\(s\)/.test(t10b) && s10?.counts?.images === 4, t10b);

// ---- 11. Multi-page chapter: page 2 added to the chapter captured last.
await goto("/multi/1");
await sendChapter("auto");
await goto("/multi/2");
await sendChapter("auto", { continueLast: true });
const s11 = await bySource("/multi/1");
if (s11) {
  const f = await full(s11.id);
  const names = f.reconstruction.order.map((id) => f.blocks.find((b) => b.id === id)).filter((b) => b.image).map((b) => b.image.name);
  ok("both pages of the chapter in one session, in order", JSON.stringify(names) === JSON.stringify(["m1.png", "m2.png", "m3.png", "m4.png"]), JSON.stringify(names));
  ok("no separate session for page 2", !(await bySource("/multi/2")));
} else ok("multi-page session found", false);

// ---- 12. "Open in MangaVerse" opens this chapter's Magic Copy-Paste page with the capture report.
await fetch(`${api}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });
await clickId("openBtn");
await sleep(3000);
const appT = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === "page" && t.url.startsWith(`${web}/magic-paste/${s11?.id}`));
ok("Open in MangaVerse opens the chapter in Magic Copy-Paste", !!appT, JSON.stringify((await (await fetch(`http://127.0.0.1:${port}/json`)).json()).map((t) => t.url)));
if (appT) {
  const A = connect(appT.webSocketDebuggerUrl); await A.open;
  let shown = "";
  for (let i = 0; i < 60; i++) { shown = await A.ev(`document.querySelector("[data-testid=magic-capture-report]")?.innerText ?? ""`); if (/Captured as actual image data/.test(shown)) break; await sleep(250); }
  ok("the Magic page shows the capture report", /Images detected: 4/.test(shown) && /Captured as actual image data: 4/.test(shown) && /Capture status: complete \(2 captures\)/.test(shown), shown);
  // What was captured (lazy, infinite, strip, mixed, several pages) is what the player shows (28 Dec).
  for (const [what, s] of [["mixed page", s1], ["lazy pictures", s2], ["vertical strip", s3], ["infinite loading", s7], ["two-page chapter", s11]]) {
    if (!s) { ok(`player, ${what}: captured`, false); continue; }
    await A.ev(`location.assign("/magic-paste/${s.id}")`).catch(() => undefined);
    let x = null;
    for (let i = 0; i < 80 && !x; i++) {
      await sleep(250);
      x = await A.ev(`(async () => {
        const sel = document.querySelector("[data-testid=magic-page-select]"); if (!sel || !location.pathname.endsWith("${s.id}")) return null;
        const wait = (ms) => new Promise((r) => setTimeout(r, ms));
        const pre = [...document.querySelectorAll("[data-testid=magic-blocks] [data-block]")].filter((l) => !l.className.includes("opacity-40")).map((l) => l.dataset.block);
        const units = () => [...document.querySelectorAll("[data-testid=magic-reader] [data-unit]")];
        const paged = !!document.querySelector("[data-testid=magic-page-view]"); const got = []; let broken = 0;
        for (let p = 0; p < (paged ? sel.options.length : 1); p++) {
          if (paged) { Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(sel, String(p)); sel.dispatchEvent(new Event("change", { bubbles: true })); await wait(120); }
          for (const e of units()) { if (e.tagName === "IMG") { e.scrollIntoView({ block: "center", behavior: "instant" }); for (let k = 0; k < 80 && !e.complete; k++) await wait(50); if (!e.naturalWidth) broken++; } got.push(e.dataset.unit); }
        }
        return { pre, got, broken };
      })()`).catch(() => null);
    }
    ok(`player, ${what}: every captured part is shown, in order, once, pictures loaded`, !!x && x.pre.length > 0 && JSON.stringify(x.pre) === JSON.stringify(x.got) && !x.broken, JSON.stringify(x));
  }
  A.ws.close();
}

// ---- 13. Security: a website cannot use the chapter endpoint, even with the code.
const fd = new FormData(); fd.append("manifest", JSON.stringify({ blocks: [{ kind: "text", text: "x" }] }));
const r5 = await fetch(`${api}/api/capture/chapter`, { method: "POST", body: fd, headers: { Origin: SITE, Authorization: `Bearer ${token}` } });
ok("a website origin is refused by the chapter endpoint", r5.status === 403, String(r5.status));
const r6 = await fetch(`${api}/api/capture/chapter`, { method: "POST", body: fd, headers: { Origin: `chrome-extension://${extId}` } });
ok("the extension without its pairing code is refused", r6.status === 401 || r6.status === 403, String(r6.status));
ok("the extension stores no MangaVerse API key", !/gemini|api[_-]?key|AIza/i.test(JSON.stringify(await P.ev(`chrome.storage.local.get(null)`))));
ok("image sizes were what the site served", sizes["/big/b1.png"] > 15e6, String(sizes["/big/b1.png"]));

P.ws.close(); browser.ws.close(); proc.kill(); site.close(); otherSite.close();
console.log(fails ? `${fails} extension chapter checks failed` : "all extension chapter checks passed");
process.exit(fails ? 1 : 0);
