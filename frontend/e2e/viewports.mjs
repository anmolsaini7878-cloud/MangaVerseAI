// Responsive check: load pages at phone/tablet/laptop/desktop sizes, assert no
// horizontal overflow and the correct navigation, save screenshots.
// Usage: node e2e/viewports.mjs http://127.0.0.1:5181 <outDir>
import { spawn } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { WELCOME_SEEN } from "./cdp.mjs";

const base = process.argv[2];
const outDir = process.argv[3];
const chrome = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const port = 9334;
const proc = spawn(chrome, ["--headless=new", `--remote-debugging-port=${port}`,
  `--user-data-dir=${mkdtempSync(join(tmpdir(), "mv-vp-"))}`, "--no-first-run", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let target;
for (let i = 0; i < 50 && !target; i++) {
  try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === "page"); } catch { await sleep(200); }
}
const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0; const pending = new Map();
ws.addEventListener("message", (ev) => { const m = JSON.parse(ev.data); if (m.id && pending.has(m.id)) { pending.get(m.id)(m); pending.delete(m.id); } });
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });
await send("Page.enable"); await send("Page.addScriptToEvaluateOnNewDocument", { source: WELCOME_SEEN });
const evalJs = async (expr) => (await send("Runtime.evaluate", { expression: expr, returnByValue: true })).result?.result?.value;

const sizes = [
  { name: "phone", width: 390, height: 844, mobile: true },
  { name: "tablet", width: 820, height: 1180, mobile: true },
  { name: "laptop", width: 1366, height: 768, mobile: false },
  { name: "desktop", width: 1920, height: 1080, mobile: false },
];
const pages = ["/", "/library", "/settings"];
// Every other screen too (28 Dec: only these three were ever looked at; Story
// Mode's bar covered its own buttons on a phone held sideways).
const more = ["/reader", "/ocr", "/translation", "/books", "/magic-paste", "/ai", "/assistant", "/tutorial", "/stats", "/story"];
const first = async (path, pick) => { try { return pick(await (await fetch(base + path)).json()); } catch { return undefined; } };
const manga = await first("/api/library", (d) => d[0]?.manga_id), book = await first("/api/books", (d) => d.books[0]?.book_id);
if (manga) more.push(`/reader/${manga}`, `/ocr/${manga}/1`, `/assistant/${manga}/1`, `/story/${manga}`);
if (book) more.push(`/books/${book}`);
console.log(manga ? "INFO  a comic is open in the reader screens" : "INFO  NO comic in the library: its screens were not checked", book ? "" : "(no book)");
const LOOK = `(() => { const name = (e) => (e.getAttribute("aria-label") || e.innerText || e.title || e.id || e.tagName).trim().slice(0, 40);
  const wide = (e) => { for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) if (/auto|scroll/.test(getComputedStyle(p).overflowX) && p.scrollWidth > p.clientWidth + 1) return true; return false; };
  const out = [];
  for (const e of document.querySelectorAll("button, a[href], input, select, textarea")) {
    if (e.disabled || !e.checkVisibility({ contentVisibilityAuto: true, visibilityProperty: true }) || /sr-only|skip/.test(e.className)) continue;
    let r = e.getBoundingClientRect(); if (!r.width || !r.height) continue;
    if ((r.right > innerWidth + 2 || r.left < -2) && !wide(e)) out.push("outside: " + name(e));
    if (!name(e) || (/INPUT|SELECT|TEXTAREA/.test(e.tagName) && !e.labels?.length && !e.getAttribute("aria-label") && !e.title && !e.placeholder)) out.push("no name: " + e.outerHTML.slice(0, 80));
    e.scrollIntoView({ block: "center", inline: "center", behavior: "instant" }); r = e.getBoundingClientRect();
    const t = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
    if (!t) out.push("cannot be reached: " + name(e)); else if (t !== e && !e.contains(t) && !t.contains(e) && ![...(e.labels || [])].some((l) => l.contains(t))) out.push("covered: " + name(e)); }
  return JSON.stringify([document.documentElement.scrollWidth - innerWidth, document.body.innerText.length, [...new Set(out)]]); })()`;
let failed = 0;
/** The page is there (a slow computer needs longer than the fixed waits); one that never comes is still found empty. */
const drawn = async () => { for (let i = 0; i < 80 && !(await evalJs(`!!document.getElementById("main-sidebar") && document.body.innerText.length > 50`)); i++) await sleep(250); };
for (const s of sizes) {
  await send("Emulation.setDeviceMetricsOverride", { width: s.width, height: s.height, deviceScaleFactor: 1, mobile: s.mobile });
  await send("Emulation.setTouchEmulationEnabled", { enabled: s.mobile });
  for (const p of pages) {
    await send("Page.navigate", { url: base + p });
    await sleep(2500);
    await drawn();
    const m = JSON.parse(await evalJs(`JSON.stringify({
      sw: document.documentElement.scrollWidth, iw: window.innerWidth,
      bottomNav: !!document.querySelector('nav[aria-label="Quick navigation"]') && getComputedStyle(document.querySelector('nav[aria-label="Quick navigation"]')).display !== 'none',
      sidebar: getComputedStyle(document.getElementById('main-sidebar')).display !== 'none',
      text: document.body.innerText.length })`));
    const expectMobile = s.width < 768;
    const ok = m.sw <= m.iw + 1 && m.bottomNav === expectMobile && m.sidebar === !expectMobile && m.text > 50;
    if (!ok) failed++;
    console.log(`${ok ? "PASS" : "FAIL"} ${s.name.padEnd(7)} ${p.padEnd(10)} scrollWidth=${m.sw} viewport=${m.iw} bottomNav=${m.bottomNav} sidebar=${m.sidebar}`);
    if (p === "/" || p === "/settings") {
      const shot = await send("Page.captureScreenshot", { format: "png" });
      writeFileSync(join(outDir, `${s.name}${p.replace(/\//g, "_") || "_home"}.png`), Buffer.from(shot.result.data, "base64"));
    }
  }
}
// The first-start guide lies over the page on purpose: closed before looking.
await fetch(`${base}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });
for (const [name, width, height, mobile] of [["small phone", 320, 568, true], ["phone", 390, 844, true], ["phone, sideways", 844, 390, true], ["tablet", 820, 1180, true], ["laptop at 200%", 683, 384, false]]) {
  await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
  await send("Emulation.setTouchEmulationEnabled", { enabled: mobile });
  const wrong = [];
  for (const p of [...pages, ...more]) {
    await send("Page.navigate", { url: base + p });
    await sleep(1200); await drawn();
    const [over, text, out] = JSON.parse(await evalJs(LOOK) ?? '[0,0,["no answer"]]');
    if (over > 1) wrong.push(`${p} is ${over} px too wide`);
    if (text < 50) wrong.push(`${p} is empty`);
    wrong.push(...out.map((x) => `${p} ${x}`));
  }
  if (wrong.length) failed++;
  console.log(`${wrong.length ? "FAIL" : "PASS"} ${name}: every button of ${pages.length + more.length} screens can be reached${wrong.length ? "\n     " + wrong.slice(0, 25).join("\n     ") : ""}`);
}
// Drawer opens on phone
await send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
await send("Page.navigate", { url: base + "/" });
await sleep(2000); await drawn();
await evalJs(`[...document.querySelectorAll('nav[aria-label="Quick navigation"] button')].find(b=>b.textContent.includes('Menu')).click()`);
await sleep(400);
const drawer = await evalJs(`getComputedStyle(document.getElementById('main-sidebar')).display !== 'none'`);
console.log(`${drawer ? "PASS" : "FAIL"} phone drawer opens from Menu`);
if (!drawer) failed++;
const shot = await send("Page.captureScreenshot", { format: "png" });
writeFileSync(join(outDir, "phone_drawer.png"), Buffer.from(shot.result.data, "base64"));
ws.close(); proc.kill();
console.log(failed ? `${failed} failed` : "all viewport checks passed");
process.exit(failed ? 1 : 0);
