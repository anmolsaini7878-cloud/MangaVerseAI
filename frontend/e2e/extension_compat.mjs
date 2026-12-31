// Real-browser check of the capture compatibility features against
// CONTROLLED LOCAL test pages only (no real website is contacted):
// A. the in-page picture reader's failure reasons, run in a real page:
//    original bytes, HTTP 403 with the picture displayed, cross-origin block,
//    HTTP 403 from a CORS-enabled site with a displayed (tainted) picture,
//    404, timeout, network failure, unknown, and format conversion (SVG);
// B. a full capture with screen copy (a fixed bar over the page, a picture
//    taller than the window), the compatibility report and suggestions in the
//    popup and on the Magic page, the "incomplete chapter" narration warning,
//    a "click to load" picture, and Retry missing images (only the missing
//    pictures, each in its own place);
// C. update: an older installed copy sees the newer version in the project
//    folder and offers "Update now" (which calls chrome.runtime.reload).
//
// Test-only instrumentation (stated honestly): Chrome allows copying the
// visible tab only after the user clicks the toolbar icon on that tab
// (activeTab), which automation cannot do. This test therefore loads a
// temporary COPY of the extension whose manifest adds "<all_urls>" (the other
// way Chrome allows it) and an older version number (for the update check).
// The code is the same files. The popup is opened as a tab and pointed at the
// test site tab, as in extension_magic.mjs.
import { spawn, execFileSync } from "node:child_process";
import { createServer } from "node:http";
import { cpSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { deflateSync } from "node:zlib";
import { fileURLToPath } from "node:url";
const EXTENSION = fileURLToPath(new URL("../../extension", import.meta.url));
const PYTHON = process.env.MV_PYTHON || fileURLToPath(new URL("../../.venv/Scripts/python.exe", import.meta.url));

const [web, api] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };

// ---- PNG encoder (patterns without pure red, so a red bar would show).
const crcT = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (b) => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
const chunk = (type, data) => { const len = Buffer.alloc(4); len.writeUInt32BE(data.length); const td = Buffer.concat([Buffer.from(type), data]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td)); return Buffer.concat([len, td, c]); };
function page(w, h, seed) {
  const raw = Buffer.alloc((1 + w * 3) * h);
  for (let y = 0; y < h; y++) {
    const o = y * (1 + w * 3);
    for (let x = 0; x < w; x++) {
      const on = (Math.floor(x / (10 + seed * 4)) + Math.floor(y / (12 + seed * 6))) % 2;
      const v = on ? 40 + seed * 15 : 220 - seed * 8;
      raw[o + 1 + x * 3] = Math.min(v, 200); raw[o + 2 + x * 3] = (v + seed * 30) % 200 + 40; raw[o + 3 + x * 3] = 255 - v;
    }
  }
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 2;
  return Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", ihdr), chunk("IDAT", deflateSync(raw, { level: 1 })), chunk("IEND", Buffer.alloc(0))]);
}
// JPEG / WebP / GIF / AVIF test pictures, made with Pillow (already a project dependency).
const fmtDir = mkdtempSync(join(tmpdir(), "mv-fmt-"));
execFileSync(PYTHON, ["-c", `
import sys
from PIL import Image, ImageDraw
d = sys.argv[1]
for i, (name, fmt, kw) in enumerate([("f1.jpg", "JPEG", {"quality": 90}), ("f2.webp", "WEBP", {"quality": 90}), ("f3.gif", "GIF", {}), ("f4.avif", "AVIF", {"quality": 80})]):
    im = Image.new("RGB", (480, 680), (30 + i * 50, 200 - i * 30, 90 + i * 25))
    g = ImageDraw.Draw(im)
    for k in range(0, 680, 34 + i * 6):
        g.rectangle([20 + i * 9, k, 460 - i * 11, k + 12], fill=(240 - i * 40, 40 + i * 50, 30))
    im.save(d + "/" + name, fmt, **kw)
`, fmtDir]);
// A near-white checkerboard "loading" placeholder, the size of a page (as seen on a real reader).
execFileSync(PYTHON, ["-c", `
import sys
from PIL import Image
im = Image.new("L", (600, 1100), 247)
px = im.load()
for y in range(1100):
    for x in range(600):
        if (x // 8 + y // 8) % 2: px[x, y] = 240
im.save(sys.argv[1] + "/ph.jpg", "JPEG", quality=90)
`, fmtDir]);
const PH = readFileSync(join(fmtDir, "ph.jpg"));
const fmt = Object.fromEntries(["f1.jpg", "f2.webp", "f3.gif", "f4.avif"].map((n) => [n, readFileSync(join(fmtDir, n))]));
const SVG = Buffer.from('<svg xmlns="http://www.w3.org/2000/svg" width="400" height="500"><rect width="400" height="500" fill="#2a6"/><circle cx="200" cy="250" r="120" fill="#fff"/></svg>');

// ---- The chapter site (same origin) and an image site (another origin).
const SITE_PORT = 9394, OTHER_PORT = 9396, CHROME_PORT = 9395;
const SITE = `http://127.0.0.1:${SITE_PORT}`;
const OTHER = `http://localhost:${OTHER_PORT}`;
const img = { "/d/cover.png": page(500, 700, 6), "/d/same-a.png": page(500, 700, 3), "/d/logo.png": page(400, 300, 2), "/d/ad.png": page(300, 250, 4),
  "/a/p1.png": page(500, 700, 1), "/a/refuse.png": page(500, 700, 2), "/a/hang.png": page(400, 400, 3), "/a/lazy.png": page(500, 700, 4),
  "/a/click.png": page(500, 700, 5), "/a/reset.png": page(400, 400, 6) };
const oimg = { "/tall.png": page(500, 1500, 7), "/cors403.png": page(500, 700, 8), "/plain.png": page(400, 400, 9), "/corshang.png": page(400, 400, 2) };
const furniture = (title, body) => `<!doctype html><html><head><meta charset="utf-8"><title>${title}</title>
  <style>body{margin:0;font:16px sans-serif} .bar{position:fixed;top:0;left:0;right:0;height:60px;background:#ff0000;color:#fff;z-index:9}</style></head>
  <body><div class="bar">Site menu · Login</div><div style="height:70px"></div>${body}<footer>© Test site</footer></body></html>`;
img["/d/same-b.png"] = img["/d/same-a.png"]; // the same bytes under another address
// (pages["/virtual-inner-2"] is the same reader under another address: a separate chapter page)
// Virtualised reader pages: same size, different content; page 9 repeats page 3 (the same bytes).
const vimg = Object.fromEntries([1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => [`/v/p${n}.png`, page(600, 1100, n === 9 ? 3 : n)]));
// The same kind of reader inside its own scroll box (no "still loading" picture
// anywhere: far pages simply do not exist), followed by recommended series.
const RECS = [1, 2, 3, 4, 5, 6];
for (const n of RECS) img[`/d/r${n}.png`] = page(294, 427, 10 + n);
const pages = {
  "/virtual-inner": `<!doctype html><html><head><title>Virtual Ch 5</title><style>body{margin:0;overflow:hidden} #box{height:100vh;overflow-y:auto}
    #v{position:relative;width:600px;margin:0 auto} .pg{position:absolute;left:0;width:600px;height:1100px}
    .pg img{position:absolute;left:0;top:0;width:600px;height:1100px} .pg img.real{z-index:2}
    .recs{display:flex;gap:8px;justify-content:center} .recs img{width:133px;height:192px}</style></head>
    <body><div id="box"><main class="reader"><h1>Chapter 5</h1><div id="v" style="height:${10 * 1150}px"></div>
    <section><p>People who read this also like</p><div class="recs">${RECS.map((n) => `<div><img src="/d/r${n}.png" alt=""><p>Series ${n}</p></div>`).join("")}</div></section></main></div><script>
    let ph = null; const box = document.getElementById("box");
    fetch("/v/ph.jpg").then((r) => r.blob()).then((b) => { ph = b; draw(); });
    const shown = new Map();
    function draw() {
      if (!ph) return;
      const top = box.scrollTop - 900, bottom = box.scrollTop + box.clientHeight + 900;
      for (let i = 0; i < 10; i++) {
        const y = 80 + i * 1150, near = y + 1100 > top && y < bottom;
        if (near && !shown.has(i)) {
          const d = document.createElement("div"); d.className = "pg"; d.style.top = y + "px";
          d.innerHTML = '<img class="ph" alt=""><img class="ph" alt=""><img class="real" alt="">';
          d.querySelectorAll("img.ph").forEach((x) => { x.src = URL.createObjectURL(ph); });
          d.querySelector("img.real").src = "${OTHER}/v/p" + (i + 1) + ".png";
          document.getElementById("v").append(d); shown.set(i, d);
        } else if (!near && shown.has(i)) { shown.get(i).remove(); shown.delete(i); }
      }
    }
    box.addEventListener("scroll", draw);</script></body></html>`,
  // Only the pages near the screen are in the page (others removed); each page is
  // two identical placeholder pictures (blob: addresses) under the real page;
  // even pages refuse a script's download (HTTP 403) but display normally;
  // page 5's real picture is in the page twice (a duplicated element).
  "/virtual": `<!doctype html><html><head><title>Virtual Ch 4</title><style>body{margin:0}#v{position:relative;width:600px;margin:0 auto}
    .pg{position:absolute;left:0;width:600px;height:1100px} .pg img{position:absolute;left:0;top:0;width:600px;height:1100px} .pg img.real{z-index:2}</style></head>
    <body><main class="reader"><h1>Chapter 4</h1><div id="v" style="height:${10 * 1150}px"></div></main><script>
    let ph = null;
    fetch("/v/ph.jpg").then((r) => r.blob()).then((b) => { ph = b; draw(); });
    const shown = new Map();
    function draw() {
      if (!ph) return;
      const top = scrollY - 900, bottom = scrollY + innerHeight + 900;
      for (let i = 0; i < 10; i++) {
        const y = 80 + i * 1150, near = y + 1100 > top && y < bottom;
        if (near && !shown.has(i)) {
          const d = document.createElement("div"); d.className = "pg"; d.style.top = y + "px";
          d.innerHTML = '<img class="ph" alt=""><img class="ph" alt="">' + '<img class="real" alt="">'.repeat(i === 4 ? 2 : 1);
          d.querySelectorAll("img.ph").forEach((x) => { x.src = URL.createObjectURL(ph); });
          d.querySelectorAll("img.real").forEach((x) => { x.src = "${OTHER}/v/p" + (i + 1) + ".png"; });
          document.getElementById("v").append(d); shown.set(i, d);
        } else if (!near && shown.has(i)) { shown.get(i).remove(); shown.delete(i); }
      }
    }
    addEventListener("scroll", draw);</script></body></html>`,
  "/formats": furniture("Formats Ch 2", `<main class="chapter"><h2>Chapter 2: Colours</h2>
    <img src="/d/cover.png" alt="Cover">
    <img src="/fmt/f1.jpg" alt="Page 1"><img src="/fmt/f2.webp" alt="Page 2"><p>Between pages.</p>
    <div style="position:relative;width:480px;height:680px"><img src="/fmt/f3.gif" style="position:absolute;top:0;left:0" alt="Page 3">
      <img src="/fmt/f3.gif" style="position:absolute;top:0;left:0" alt="Page 3 (overlay)"></div>
    <img src="/fmt/f4.avif" alt="Page 4">
    <img src="/d/same-a.png" alt="Page 5"><img src="/d/same-b.png" alt="Page 6">
    <a href="/shop"><img src="/d/ad.png" width="300" height="250" alt="Shop"></a>
    <img src="/d/logo.png" alt="Site logo" class="site-logo">
    <p>Recap:</p><img src="/d/cover.png" alt="Cover again">
    <div style="height:900px"></div>
    <button id="more">Load more pages</button></main>`),
  "/probe": `<!doctype html><body>
    <img id="i1" src="/a/p1.png"><img id="i2" src="/a/refuse.png"><img id="i3" src="${OTHER}/plain.png">
    <img id="i4" src="${OTHER}/cors403.png"><img id="i5" src="/a/hang.png"><img id="i6" src="${OTHER}/corshang.png"><img id="i7" src="/a/pic.svg" width="400" height="500"></body>`,
  "/chapter": furniture("Compat Ch 7", `<main class="chapter"><h2>Chapter 7: The Locked Door</h2>
    <p>The door would not open.</p><img src="/a/p1.png" alt="Page 1">
    <p>She looked up at the tall wall.</p><img src="${OTHER}/tall.png" alt="Page 2">
    <img src="${OTHER}/cors403.png" alt="Page 3">
    <div class="viewer"><img id="gate" data-src="/a/click.png" alt="Page 4" width="500" height="700"><button id="gatebtn" onclick="var i=document.getElementById('gate');i.src=i.dataset.src">Click to load image</button></div>
    <img src="/a/gone.png" alt="Page 5">
    <div style="height:2600px"></div>
    <img class="lz" data-src="/a/lazy.png" alt="Page 6" width="500" height="700">
    <p>The end of chapter seven.</p></main>
    <script>const io=new IntersectionObserver((es)=>es.forEach((e)=>{if(e.isIntersecting){e.target.src=e.target.dataset.src;io.unobserve(e.target);}}));
    document.querySelectorAll("img.lz").forEach((x)=>io.observe(x));</script>`),
};
const hits = [];
const site = createServer((req, res) => {
  const path = req.url.split("?")[0];
  const dest = req.headers["sec-fetch-dest"] || "";
  hits.push({ path, dest });
  if (path === "/__tall.png") { res.writeHead(200, { "Content-Type": "image/png" }); return res.end(oimg["/tall.png"]); } // reference copy for the comparison
  if (path === "/__inpage.js") { res.writeHead(200, { "Content-Type": "text/javascript" }); return res.end(readFileSync(`${EXTENSION}/inpage.js`)); }
  // The site serves these pictures for display, but refuses a script's request (HTTP 403).
  if (path === "/a/refuse.png" && dest !== "image") { res.writeHead(403); return res.end(); }
  if (path === "/a/hang.png" && dest !== "image") return; // never answers a script's request
  if (path === "/a/reset.png" && dest !== "image") { req.socket.destroy(); return; }
  if (path === "/v/ph.jpg") { res.writeHead(200, { "Content-Type": "image/jpeg" }); return res.end(PH); }
  if (path.startsWith("/__v/") && vimg["/v/" + path.slice(5)]) { res.writeHead(200, { "Content-Type": "image/png" }); return res.end(vimg["/v/" + path.slice(5)]); }
  if (path.startsWith("/fmt/") && fmt[path.slice(5)]) {
    const t = { jpg: "image/jpeg", webp: "image/webp", gif: "image/gif", avif: "image/avif" }[path.split(".").pop()];
    res.writeHead(200, { "Content-Type": t, "Cache-Control": "max-age=600" }); return res.end(fmt[path.slice(5)]);
  }
  if (path === "/a/pic.svg") { res.writeHead(200, { "Content-Type": "image/svg+xml" }); return res.end(SVG); }
  if (img[path]) { res.writeHead(200, { "Content-Type": "image/png", "Cache-Control": "no-store" }); return res.end(img[path]); }
  if (path === "/virtual-inner-2") { res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }); return res.end(pages["/virtual-inner"]); }
  if (pages[path]) { res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }); return res.end(pages[path]); }
  res.writeHead(404); res.end();
});
await new Promise((r) => site.listen(SITE_PORT, "127.0.0.1", r));
const otherSite = createServer((req, res) => {
  const path = req.url.split("?")[0];
  const dest = req.headers["sec-fetch-dest"] || "";
  // cors*: this image site allows scripts (CORS), but refuses (403) or never answers them.
  if (path === "/cors403.png" && dest !== "image") { res.writeHead(403, { "Access-Control-Allow-Origin": "*" }); return res.end(); }
  if (path === "/corshang.png" && dest !== "image") return;
  // Shown on the page, refused to any script or extension download: only a screen copy can get it.
  if (path === "/tall.png" && dest !== "image") { res.writeHead(403); return res.end(); }
  // The reader's image server (another site, as on real readers): odd pages may be
  // read by the page (CORS), even pages refuse any script's request (HTTP 403).
  if (vimg[path]) {
    if (Number(path.match(/\d+/)[0]) % 2 === 0) {
      if (dest !== "image") { res.writeHead(403); return res.end(); }
      res.writeHead(200, { "Content-Type": "image/png", "Cache-Control": "no-store" }); return res.end(vimg[path]);
    }
    res.writeHead(200, { "Content-Type": "image/png", "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*" }); return res.end(vimg[path]);
  }
  if (oimg[path]) { res.writeHead(200, { "Content-Type": "image/png", "Cache-Control": "no-store" }); return res.end(oimg[path]); }
  res.writeHead(404); res.end();
});
await new Promise((r) => otherSite.listen(OTHER_PORT, "127.0.0.1", r));

// ---- A temporary copy of the extension (see the note at the top).
const extDir = mkdtempSync(join(tmpdir(), "mv-ext-copy-"));
cpSync(process.env.MV_EXTENSION_DIR || EXTENSION, extDir, { recursive: true });
const real = JSON.parse(readFileSync(`${EXTENSION}/manifest.json`, "utf8"));
const man = JSON.parse(readFileSync(join(extDir, "manifest.json"), "utf8"));
man.host_permissions = [...man.host_permissions, "<all_urls>"];
man.version = "1.1.9";
writeFileSync(join(extDir, "manifest.json"), JSON.stringify(man, null, 2));

const proc = spawn(process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe", ["--headless=new",
  `--remote-debugging-port=${CHROME_PORT}`, `--user-data-dir=${mkdtempSync(join(tmpdir(), "mv-extc-"))}`, "--no-first-run",
  "--window-size=1100,900", "--force-device-scale-factor=1", "--host-resolver-rules=MAP localhost 127.0.0.1", "--enable-unsafe-extension-debugging", "about:blank"], { stdio: "ignore" });
let v; for (let i = 0; i < 60 && !v; i++) { try { v = await (await fetch(`http://127.0.0.1:${CHROME_PORT}/json/version`)).json(); } catch { await sleep(200); } }
function connect(url) {
  const ws = new WebSocket(url); let id = 0; const pend = new Map();
  ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); } });
  const send = (method, params = {}) => new Promise((r) => { const i = ++id; pend.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
  const ev = async (expr) => (await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true, userGesture: true })).result?.result?.value;
  return { ws, send, ev, open: new Promise((r) => ws.addEventListener("open", r)) };
}
const targets = async () => (await fetch(`http://127.0.0.1:${CHROME_PORT}/json`)).json();
const attach = async (targetId) => { const t = (await targets()).find((x) => x.id === targetId); const c = connect(t.webSocketDebuggerUrl); await c.open; await c.send("Runtime.enable"); return c; };
const browser = connect(v.webSocketDebuggerUrl); await browser.open;
const extId = (await browser.send("Extensions.loadUnpacked", { path: extDir })).result?.id;
ok("Chrome loads the extension copy", !!extId);

try {
  // ================= A. failure reasons in a real page =================
  const probeId = (await browser.send("Target.createTarget", { url: `${SITE}/probe` })).result.targetId;
  const probe = await attach(probeId);
  await sleep(2500);
  const r = await probe.ev(`(async () => {
    const m = await import("/__inpage.js");
    const el = (id) => document.getElementById(id);
    globalThis.__mv = { els: [el("i1"), el("i2"), el("i3"), el("i4"), el("i5"), el("i6"), el("i7"), null, null, null] };
    const items = [
      { key: "ok", el: 0, url: "${SITE}/a/p1.png" }, { key: "refused-shown", el: 1, url: "${SITE}/a/refuse.png" },
      { key: "cross", el: 2, url: "${OTHER}/plain.png" }, { key: "cors403", el: 3, url: "${OTHER}/cors403.png" },
      { key: "hang-same", el: 4, url: "${SITE}/a/hang.png" }, { key: "hang-cors", el: 5, url: "${OTHER}/corshang.png" },
      { key: "svg", el: 6, url: "${SITE}/a/pic.svg" }, { key: "gone", el: 7, url: "${SITE}/a/gone.png" },
      { key: "reset", el: 8, url: "${SITE}/a/reset.png" }, { key: "cross-hidden", el: 9, url: "${OTHER}/nothing-here.png" }];
    const out = await m.readPictures(items, 30 * 1024 * 1024, 1e9, 1500);
    return Object.fromEntries(out.map((x) => [x.key, { code: x.error_code || null, method: x.method || null, re: !!x.reencoded, shown: !!x.displayed,
      detail: x.detail || "", png: x.b64 ? atob(x.b64).startsWith("\\x89PNG") : null }]));
  })()`);
  const want = {
    ok: { code: null, method: "original" }, "refused-shown": { code: null, method: "page_copy" }, cross: { code: "blocked_cross_site", shown: true },
    cors403: { code: "http_error", shown: true }, "hang-same": { code: null, method: "page_copy" }, "hang-cors": { code: "timeout", shown: true },
    gone: { code: "broken" }, reset: { code: "network" }, "cross-hidden": { code: "unknown" },
  };
  for (const [k, w] of Object.entries(want)) {
    const g = r?.[k] || {};
    ok(`reader: ${k} → ${w.code || w.method}`, Object.entries(w).every(([kk, vv]) => g[kk] === vv), JSON.stringify(g));
  }
  ok("reader: 403 is reported with its HTTP status", /HTTP 403/.test(r?.cors403?.detail || ""), r?.cors403?.detail);
  ok("reader: an SVG picture is converted to a stored PNG copy", r?.svg?.png === true && r?.svg?.re === true && ["converted", "page_copy"].includes(r?.svg?.method), JSON.stringify(r?.svg));
  ok("reader: the unknown case does not guess a security reason", r?.["cross-hidden"]?.shown === false);
  await browser.send("Target.closeTarget", { targetId: probeId });

  // ================= B. full capture with screen copy =================
  const siteId = (await browser.send("Target.createTarget", { url: `${SITE}/chapter` })).result.targetId;
  const siteTab = await attach(siteId);
  await sleep(2000);
  let popupId; let P;
  const openPopup = async () => {
    popupId = (await browser.send("Target.createTarget", { url: `chrome-extension://${extId}/popup.html`, newWindow: true })).result.targetId;
    await sleep(1500);
    P = await attach(popupId);
    await P.ev(`(async () => { const [t] = await chrome.tabs.query({ url: "${SITE}/*" }); const id = t.id; chrome.tabs.query = async () => [await chrome.tabs.get(id)]; return id; })()`);
  };
  await openPopup();
  await browser.send("Target.activateTarget", { targetId: siteId });
  const text = (id) => P.ev(`document.getElementById(${JSON.stringify(id)})?.textContent ?? ""`);
  const visible = (id) => P.ev(`!document.getElementById(${JSON.stringify(id)}).classList.contains("hidden")`);
  const waitText = async (id, re, ms = 60000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { const t = await text(id); if (re.test(t || "")) return t; await sleep(300); } return text(id); };
  const token = (await (await fetch(`${api}/api/capture/pairing`, { method: "POST" })).json()).token;
  await P.ev(`document.getElementById("app").value = ${JSON.stringify(api)}; document.getElementById("token").value = ${JSON.stringify(token)}; document.getElementById("connectBtn").click()`);
  ok("connects", /Connected/.test(await waitText("connectMsg", /Connected|Could not/)));

  // C (part 1). Update status: this copy is older than the project folder's.
  const ver = await waitText("version", /Version/);
  ok("update available is shown, pairing kept is promised", ver.includes(`Version 1.1.9`) && ver.includes(`update available: ${real.version}`) && /pairing and settings are kept/.test(ver), ver);
  ok("Update now button shown", await visible("updateBtn"));

  await P.ev(`document.getElementById("scrollMode").value = "never"`);
  await P.ev(`document.getElementById("chapterBtn").click()`);
  const msg = await waitText("chapterMsg", /^Sent|Could not|No chapter/, 120000);
  ok("chapter sent", /^Sent:/.test(msg), msg);
  const compat = await text("compat");
  ok("popup: website and chapter status", /Website access: No restrictions seen · Pages: Pages missing/.test(compat), compat.slice(0, 200));
  ok("popup: missing pictures with their places", /6 found · 3 captured \(2 copied from the screen\) · 3 missing \(picture 4, 5, 6\)/.test(compat), compat);
  ok("popup: each problem with a plain reason and what to do",
    /The website needs a click first[\s\S]*What to do: Click or tap the pictures/.test(compat) &&
    /Images had not finished loading[\s\S]*What to do: Scroll through the chapter/.test(compat) &&
    /Images are broken on the website[\s\S]*What to do: Reload the chapter page/.test(compat), compat);
  ok("popup: says these statuses are not a security audit", /not a security audit/.test(compat));
  ok("popup: Retry missing images offered", await visible("retryBtn"));

  const sid = (await P.ev(`chrome.storage.session.get("job").then((s) => s.job.session)`)) || "";
  const full = async () => (await fetch(`${api}/api/magic/sessions/${sid}`)).json();
  let s = await full();
  const byId = (x) => Object.fromEntries(x.blocks.map((b) => [b.id, b]));
  const pics = (x) => { const by = byId(x); return x.reconstruction.order.map((i) => by[i]).filter((b) => b.kind === "image" || b.kind === "image_ref"); };
  const p0 = pics(s);
  ok("six picture places in page order", p0.length === 6, String(p0.length));
  ok("how each was captured / why not", JSON.stringify(p0.map((b) => b.kind === "image" ? (b.capture_method || "original") : b.missing_reason)) ===
    JSON.stringify(["original", "screen", "screen", "needs_interaction", "broken", "not_loaded"]), JSON.stringify(p0.map((b) => [b.kind, b.capture_method, b.missing_reason])));
  ok("screen copy of a picture taller than the window: full size", p0[1]?.image?.w === 500 && p0[1]?.image?.h === 1500, JSON.stringify(p0[1]?.image));
  // Compare the copy with the original, pixel by pixel (in the extension page, which may read both).
  const cmp = await P.ev(`(async () => {
    const px = async (u) => { const b = await createImageBitmap(await (await fetch(u)).blob()); const c = new OffscreenCanvas(b.width, b.height);
      const x = c.getContext("2d"); x.drawImage(b, 0, 0); return x.getImageData(0, 0, b.width, b.height).data; };
    const a = await px("${SITE}/__tall.png"); const b = await px("${api}/api/magic/sessions/${sid}/images/${p0[1]?.image?.sha}");
    let diff = 0, red = 0; for (let i = 0; i < a.length; i += 4) { diff += Math.abs(a[i] - b[i]) + Math.abs(a[i + 1] - b[i + 1]) + Math.abs(a[i + 2] - b[i + 2]);
      if (b[i] > 240 && b[i + 1] < 30 && b[i + 2] < 30) red++; }
    return { mean: diff / (a.length / 4) / 3, red, same: a.length === b.length };
  })()`);
  ok("screen copy matches the picture (the fixed red bar was hidden, slices joined)", cmp?.same && cmp.mean < 3 && cmp.red === 0, JSON.stringify(cmp));
  const restored = await siteTab.ev(`({ bar: getComputedStyle(document.querySelector(".bar")).visibility, y: scrollY })`);
  ok("the page is put back afterwards (bar visible, scroll position restored)", restored?.bar === "visible" && restored?.y === 0, JSON.stringify(restored));

  // Magic page: report, positions, retry help, narration warning.
  const appId = (await browser.send("Target.createTarget", { url: `${web}/magic-paste/${sid}` })).result.targetId;
  const app = await attach(appId);
  const appWait = async (expr, ms = 30000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { const x = await app.ev(expr); if (x) return x; await sleep(300); } return app.ev(expr); };
  const mc = await appWait(`(() => { const e = document.querySelector("[data-testid=magic-compat]"); return e ? { site: e.dataset.site, chapter: e.dataset.chapter, t: e.innerText } : null; })()`);
  ok("Magic page: compatibility and completeness shown", mc?.site === "compatible" && mc?.chapter === "incomplete", JSON.stringify(mc && { site: mc.site, chapter: mc.chapter }));
  ok("Magic page: missing positions and how to retry", /3 of 6 pictures are missing — picture 4, 5, 6/.test(mc?.t || "") && /Retry missing images/.test(mc?.t || ""), mc?.t);
  ok("Magic page: screen copies counted", /Copied from the screen \(as displayed\): 2/.test(await app.ev(`document.querySelector("[data-testid=magic-capture-report]").innerText`)));
  await app.ev(`document.querySelector("[data-testid=magic-play]").click()`);
  const warn = await appWait(`document.querySelector("[data-testid=magic-incomplete-warning]")?.innerText`);
  ok("Play warns before narrating an incomplete chapter", /This chapter is incomplete: 3 of 6 pictures are missing \(picture 4, 5, 6\)/.test(warn || "") && /nothing is invented/.test(warn || ""), warn);
  await app.ev(`document.querySelector("[data-testid=magic-cancel-incomplete]").click()`);
  ok("Cancel: nothing is read", !(await app.ev(`document.querySelector("[data-testid=magic-incomplete-warning]")`)) && !(await app.ev(`document.querySelector("[data-testid=magic-pause]")`)));
  await app.ev(`speechSynthesis.speak = (u) => setTimeout(() => u.onend && u.onend(new Event("end")), 30)`);
  await app.ev(`document.querySelector("[data-testid=magic-play]").click()`);
  await appWait(`document.querySelector("[data-testid=magic-continue-incomplete]")`);
  await app.ev(`document.querySelector("[data-testid=magic-continue-incomplete]").click()`);
  const gone = await appWait(`!document.querySelector("[data-testid=magic-incomplete-warning]")`);
  ok("Continue with the incomplete chapter: the warning closes and reading starts", gone === true);
  const ns = await appWait(`(() => { const t = document.querySelector("[data-testid=magic-not-spoken]")?.innerText || ""; return /picture is missing/.test(t) ? t : ""; })()`, 40000)
    || await app.ev(`document.querySelector("[data-testid=magic-not-spoken]")?.innerText`);
  ok("a missing picture is said to be missing, not skipped silently", /a picture is missing here/.test(ns || ""), ns);
  await browser.send("Target.closeTarget", { targetId: appId });

  // Retry missing images: the reader clicks "Click to load" on the site; the lazy picture loads with scrolling.
  await siteTab.ev(`document.getElementById("gatebtn").click()`);
  await sleep(800);
  await browser.send("Target.activateTarget", { targetId: siteId });
  await P.ev(`document.getElementById("scrollMode").value = "auto"`);
  const before = hits.length;
  await P.ev(`document.getElementById("retryBtn").click()`);
  const rmsg = await waitText("chapterMsg", /^Recovered|Could not|Open the chapter/, 120000);
  ok("retry recovers the pictures that can now be read", /^Recovered 2 of 3 missing picture\(s\); 1 still missing\./.test(rmsg), rmsg);
  ok("retry reads only the missing pictures (not the captured ones again)", !hits.slice(before).some((h) => h.path === "/a/p1.png" && h.dest !== "image"),
    JSON.stringify(hits.slice(before).map((h) => h.path)));
  s = await full();
  const p1 = pics(s);
  ok("each recovered picture fills its own place; nothing moved or duplicated",
    JSON.stringify(p1.map((b) => b.id)) === JSON.stringify(p0.map((b) => b.id)) &&
    JSON.stringify(p1.map((b) => b.kind)) === JSON.stringify(["image", "image", "image", "image", "image_ref", "image"]), JSON.stringify(p1.map((b) => [b.id, b.kind])));
  ok("already captured pictures kept unchanged", p1.slice(0, 3).every((b, i) => b.image.sha === p0[i].image.sha));
  ok("recovered pictures are the real files", p1[3]?.recovered_from === "needs_interaction" && p1[5]?.recovered_from === "not_loaded" &&
    (p1[3]?.capture_method || "original") === "original", JSON.stringify([p1[3]?.recovered_from, p1[5]?.recovered_from, p1[3]?.capture_method]));
  const c2 = await text("compat");
  ok("report after retry: one missing, still incomplete", /6 found · 5 captured[\s\S]*1 missing \(picture 5\)/.test(c2) && /Pages: Pages missing/.test(c2), c2.slice(0, 300));
  ok("Magic counts after retry", s.counts.images_recovered === 2 && s.compatibility.images_missing === 1 && JSON.stringify(s.compatibility.missing_positions) === "[5]",
    JSON.stringify([s.counts.images_recovered, s.compatibility.images_missing, s.compatibility.missing_positions]));

  // ================= D. formats, repeats, duplicates, site graphics, Load more, page state =================
  await siteTab.send("Page.navigate", { url: `${SITE}/formats` });
  await sleep(2500);
  await siteTab.ev(`scrollTo(0, 250)`);
  await browser.send("Target.activateTarget", { targetId: siteId });
  await P.ev(`document.getElementById("scrollMode").value = "always"; document.getElementById("chapterMsg").textContent = ""`);
  await P.ev(`document.getElementById("chapterBtn").click()`);
  const fm = await waitText("chapterMsg", /^Sent|Could not|No chapter/, 120000);
  ok("formats chapter sent", /^Sent:/.test(fm), fm);
  ok("the page is back where the reader left it after scrolling through it", (await siteTab.ev("scrollY")) === 250, String(await siteTab.ev("scrollY")));
  const fsid = await P.ev(`chrome.storage.session.get("job").then((s) => s.job.session)`);
  const fs = await (await fetch(`${api}/api/magic/sessions/${fsid}`)).json();
  const fp = pics(fs);
  ok("pictures in page order; logo and ad left out; the stacked overlay copy is one record",
    JSON.stringify(fp.map((b) => b.image?.name)) === JSON.stringify(["cover.png", "f1.jpg", "f2.webp", "f3.gif", "f4.png", "same-a.png", "same-b.png", "cover.png"]),
    JSON.stringify(fp.map((b) => [b.kind, b.image?.name, b.missing_reason])));
  const fbytes = async (b) => Buffer.from(await (await fetch(`${api}/api/magic/sessions/${fsid}/images/${b.image.sha}`)).arrayBuffer());
  ok("JPEG, WebP and GIF stored byte for byte (original data)",
    (await fbytes(fp[1])).equals(fmt["f1.jpg"]) && (await fbytes(fp[2])).equals(fmt["f2.webp"]) && (await fbytes(fp[3])).equals(fmt["f3.gif"]));
  ok("AVIF (a format the app does not store) converted to a valid PNG copy, marked as such",
    fp[4]?.image?.ext === "png" && fp[4]?.capture_method === "converted" && fp[4]?.reencoded === true && fp[4]?.image?.w === 480 && fp[4]?.image?.complete === true,
    JSON.stringify([fp[4]?.image, fp[4]?.capture_method]));
  ok("the cover shown again at the end is kept in its place, stored once", fp[0]?.image?.sha === fp[7]?.image?.sha);
  ok("the same bytes under two addresses: both places kept, stored once", fp[5]?.image?.sha === fp[6]?.image?.sha);
  const fr = fs.compatibility;
  ok("report: different pictures, repeats kept, accidental record removed",
    fr.images_detected === 8 && fr.images_unique === 6 && fr.repeats_kept === 2 && fr.accidental_removed === 1,
    JSON.stringify([fr.images_detected, fr.images_unique, fr.repeats_kept, fr.accidental_removed]));
  ok("Load more button: chapter possibly incomplete, with what to do", fr.chapter === "possibly_incomplete" &&
    fr.problems.some((p) => p.code === "load_more" && /Load more pages/.test(p.title) && /Add to the chapter I captured last/.test(p.suggestion)), JSON.stringify(fr.problems));
  const fc = await text("compat");
  ok("popup shows it too", /Pages: Some pages may be missing/.test(fc) && /Load more pages/.test(fc) && /accidental duplicate records removed: 1/.test(fc), fc.slice(0, 400));
  const dupFlags = fs.reconstruction.flags.filter((f) => f.type === "duplicate_exact");
  ok("repeats are flagged for review (not removed)", dupFlags.length === 2, JSON.stringify(dupFlags.map((f) => f.blocks)));

  // ================= E. the reported real-site pattern, reproduced =================
  // Virtualised reader + stacked placeholders + alternating refused downloads.
  await siteTab.send("Page.navigate", { url: `${SITE}/virtual` });
  await sleep(2000);
  await siteTab.ev(`scrollTo(0, 300)`);
  await sleep(500);
  const inDom = await siteTab.ev(`document.querySelectorAll("img.real").length`);
  await browser.send("Target.activateTarget", { targetId: siteId });
  await P.ev(`document.getElementById("scrollMode").value = "always"; document.getElementById("chapterMsg").textContent = ""; document.getElementById("continueLast").checked = false`);
  await P.ev(`document.getElementById("chapterBtn").click()`);
  const vm = await waitText("chapterMsg", /^Sent|Could not|No chapter/, 240000);
  ok("virtualised chapter sent", /^Sent:/.test(vm), vm);
  ok("(only some pages were in the page at any time)", inDom > 0 && inDom < 6, String(inDom));
  const vsid = await P.ev(`chrome.storage.session.get("job").then((s) => s.job.session)`);
  const vs = await (await fetch(`${api}/api/magic/sessions/${vsid}`)).json();
  const vp = pics(vs);
  ok("one place per page: 10 places, not 30 (placeholders and duplicated elements are not pages)", vp.length === 10,
    JSON.stringify(vp.map((b) => [b.kind, b.image?.name, b.missing_reason, b.blank])));
  ok("in reading order (pages the reader had removed keep their place)",
    JSON.stringify(vp.map((b) => b.image?.name)) === JSON.stringify([1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => `p${n}.png`)), JSON.stringify(vp.map((b) => b.image?.name)));
  ok("downloads allowed: original file; refused (HTTP 403): copied from the screen; nothing missing, nothing empty",
    JSON.stringify(vp.map((b) => b.capture_method || "original")) === JSON.stringify(["original", "screen", "original", "screen", "original", "screen", "original", "screen", "original", "screen"]) &&
    vp.every((b) => b.kind === "image" && !b.blank), JSON.stringify(vp.map((b) => [b.capture_method, b.missing_reason, b.note])));
  // Each stored picture is the right page: compared with the page's own file, pixel by pixel.
  const vcmp = await P.ev(`(async () => {
    const px = async (u) => { const b = await createImageBitmap(await (await fetch(u)).blob()); const c = new OffscreenCanvas(b.width, b.height);
      const x = c.getContext("2d"); x.drawImage(b, 0, 0); return { w: b.width, h: b.height, d: x.getImageData(0, 0, b.width, b.height).data }; };
    const shas = ${JSON.stringify(vp.map((b) => b.image?.sha || ""))};
    const out = [];
    for (let n = 1; n <= 10; n++) {
      const a = await px("${SITE}/__v/p" + n + ".png"); const b = await px("${api}/api/magic/sessions/${vsid}/images/" + shas[n - 1]);
      let diff = 0; for (let i = 0; i < a.d.length; i += 4) diff += Math.abs(a.d[i] - b.d[i]) + Math.abs(a.d[i + 1] - b.d[i + 1]) + Math.abs(a.d[i + 2] - b.d[i + 2]);
      out.push(a.w === b.w && a.h === b.h ? Math.round(diff / (a.d.length / 4) / 3 * 10) / 10 : -1);
    }
    return out;
  })()`);
  ok("every place holds its own page (screen copies included: no repeated viewport, no shifted copy)", Array.isArray(vcmp) && vcmp.every((d) => d >= 0 && d < 3), JSON.stringify(vcmp));
  ok("different pages of the same size are different pictures", new Set(vp.map((b) => b.image?.sha)).size === 9);
  ok("the page that really repeats (9 = 3) is kept in its place and flagged as a repeat",
    vp[8]?.image?.sha === vp[2]?.image?.sha && vs.reconstruction.flags.some((f) => f.type === "duplicate_exact" && f.blocks.includes(vp[8].id)));
  const vr = vs.compatibility;
  ok("report: 10 found, 10 captured (5 from the screen), 9 different, 1 repeat, nothing missing or empty, complete",
    vr.images_detected === 10 && vr.images_captured === 10 && vr.images_screen === 5 && vr.images_unique === 9 && vr.repeats_kept === 1 &&
    vr.images_missing === 0 && !vr.images_blank && vr.chapter === "complete", JSON.stringify(vr));
  const vop = vs.ops.find((o) => o.capture);
  ok("placeholders set aside (never stored as pages); pages the reader removed were found; extension version recorded",
    vop.capture.placeholders >= 20 && vop.capture.vanished > 0 && vop.extension_version === "1.1.9", JSON.stringify([vop.capture, vop.extension_version]));
  ok("page 5, whose picture is in the page twice (a duplicated element), has one place", vp.filter((b) => b.image?.name === "p5.png").length === 1);
  const diag = vp.map((b) => b.capture_diag || {});
  ok("diagnostics recorded per picture: position in the page, layers merged, screen-copy geometry",
    diag.every((d, i) => Array.isArray(d.doc) && d.doc[1] - diag[0].doc[1] === i * 1150 && d.layers >= 2) && diag.filter((d) => d.shot).length === 5 && diag.some((d) => d.vanished),
    JSON.stringify(diag.slice(0, 3)));
  ok("the reader is back where it was", (await siteTab.ev("scrollY")) === 300, String(await siteTab.ev("scrollY")));
  ok("popup: no outdated-server warning with a current MangaVerse", !(await visible("serverOld")));
  // An outdated MangaVerse (no capture version in its answer): said plainly.
  await P.ev(`(() => { const f = window.fetch; window.__f = f; window.fetch = async (u, o) => { const r = await f(u, o);
    if (!String(u).endsWith("/api/capture/hello")) return r; const j = await r.json(); delete j.capture_api; return new Response(JSON.stringify(j), { status: 200, headers: { "Content-Type": "application/json" } }); };
    document.getElementById("connectBtn").click(); })()`);
  const old = await waitText("serverOld", /older version/, 10000);
  ok("popup: an outdated MangaVerse is reported, with how to fix it", /older version[\s\S]*start it again/.test(old) && (await visible("serverOld")), old);
  await P.ev(`window.fetch = window.__f; document.getElementById("connectBtn").click()`);
  await sleep(800);

  // ---- E2. The reported case: automatic mode, inner scroll box, nothing "still loading".
  await siteTab.send("Page.navigate", { url: `${SITE}/virtual-inner` });
  await sleep(3000); // the first pages have finished loading: no picture is "still loading"
  const pend = await siteTab.ev(`[...document.images].filter((i) => !(i.complete && i.naturalWidth)).length`);
  await browser.send("Target.activateTarget", { targetId: siteId });
  await P.ev(`document.getElementById("scrollMode").value = "auto"; document.getElementById("chapterMsg").textContent = ""; document.getElementById("continueLast").checked = false`);
  await P.ev(`document.getElementById("chapterBtn").click()`);
  const im = await waitText("chapterMsg", /^Sent|Could not|No chapter/, 240000);
  ok("(inner-box reader: nothing was still loading when the capture started)", pend === 0, String(pend));
  const isid = await P.ev(`chrome.storage.session.get("job").then((s) => s.job.session)`);
  const is = await (await fetch(`${api}/api/magic/sessions/${isid}`)).json();
  const ip = pics(is);
  const icap = is.ops.find((o) => o.capture)?.capture || {};
  ok("automatic mode scrolls a reader with empty stretches (its far pages did not exist yet)", /^Sent:/.test(im) && icap.scrolled === true && icap.scroller === "inner" && icap.unfilled === true, JSON.stringify(icap));
  ok("all 10 pages, in order; downloads refused (403) copied from the screen",
    JSON.stringify(ip.map((b) => [b.image?.name, b.capture_method || "original"])) ===
    JSON.stringify([1, 2, 3, 4, 5, 6, 7, 8, 9, 10].map((n) => [`p${n}.png`, n % 2 ? "original" : "screen"])), JSON.stringify(ip.map((b) => [b.image?.name, b.capture_method, b.missing_reason])));
  ok("recommended-series thumbnails after the chapter are not counted as pages", icap.site_extras === 6 && !ip.some((b) => /^r\d/.test(b.image?.name || "")), JSON.stringify(icap));
  ok("report: 10 found, 10 captured, no gaps, nothing missing", is.compatibility.images_detected === 10 && is.compatibility.images_captured === 10 &&
    is.compatibility.chapter === "complete" && !is.compatibility.problems.length, JSON.stringify(is.compatibility.problems));
  // The same page captured again (added to that chapter, as MangaVerse does for a
  // recapture within a few hours): screen copies are never byte-identical twice,
  // but nothing is added twice.
  await siteTab.send("Page.navigate", { url: `${SITE}/virtual-inner` });
  await sleep(3000);
  await browser.send("Target.activateTarget", { targetId: siteId });
  await P.ev(`document.getElementById("chapterMsg").textContent = ""`);
  await P.ev(`document.getElementById("chapterBtn").click()`);
  await waitText("chapterMsg", /^Sent|Could not|No chapter/, 240000);
  const rs = await (await fetch(`${api}/api/magic/sessions/${isid}`)).json();
  ok("recapturing the same page adds no second copy of any page (screen copies included)",
    rs.ops.length === 2 && pics(rs).length === 10 && !rs.blocks.some((b) => b.op === 2 && (b.kind === "image" || b.kind === "image_ref")),
    JSON.stringify([rs.ops.map((o) => o.counts), pics(rs).length]));
  // The same reader captured WITHOUT scrolling: the report must not say all is well.
  await siteTab.send("Page.navigate", { url: `${SITE}/virtual-inner-2` });
  await sleep(3000);
  await browser.send("Target.activateTarget", { targetId: siteId });
  await P.ev(`document.getElementById("scrollMode").value = "never"; document.getElementById("chapterMsg").textContent = ""`);
  await P.ev(`document.getElementById("chapterBtn").click()`);
  await waitText("chapterMsg", /^Sent|Could not|No chapter/, 120000);
  const nsid = await P.ev(`chrome.storage.session.get("job").then((s) => s.job.session)`);
  const nos = await (await fetch(`${api}/api/magic/sessions/${nsid}`)).json();
  ok("not scrolled: only the pages that existed were captured, and the report says pages may be missing",
    pics(nos).length < 10 && nos.compatibility.chapter === "possibly_incomplete" && nos.compatibility.problems.some((p) => p.code === "unfilled"),
    JSON.stringify([pics(nos).length, nos.compatibility.chapter, nos.compatibility.problems.map((p) => p.code)]));
  const nc = await text("compat");
  ok("popup: 'Capture finished', and pages may be missing (not 'Complete')", /Capture finished · Website access: [\s\S]* · Pages: Some pages may be missing/.test(nc) && !/Complete/.test(nc), nc.slice(0, 300));
  await P.ev(`document.getElementById("scrollMode").value = "auto"`);

  // C (part 2). "Update now" asks Chrome to restart the extension from its
  // folder (chrome.runtime.reload). Automated Chrome (extension loaded over
  // the debugging protocol) unloads it but does not load it back, so the real
  // restart cannot be checked here: only that the button makes that one call.
  await P.ev(`chrome.runtime.reload = () => { window.__reloadCalled = (window.__reloadCalled || 0) + 1; }`);
  await P.ev(`document.getElementById("updateBtn").click()`);
  ok("Update now asks Chrome to restart the extension from its folder", (await P.ev("window.__reloadCalled")) === 1);
} finally {
  try { proc.kill(); } catch { /* */ }
  site.close(); otherSite.close();
}
console.log(fails ? `${fails} FAILED` : "all extension_compat checks passed");
process.exit(fails ? 1 : 0);
