// Reader E2E against an isolated instance with a generated 6-page book.
// Usage: node e2e/reader.mjs http://127.0.0.1:5181 <mangaId>
import { launch, reporter, sleep } from "./cdp.mjs";
const [base, id] = process.argv.slice(2);
const b = await launch();
const r = reporter();
const pageVal = () => b.evaluate(`document.getElementById("reader-page-input")?.value`);
const btn = (text) => `[...document.querySelectorAll("button")].find(x => (x.textContent||"").includes(${JSON.stringify(text)}) || x.getAttribute("aria-label") === ${JSON.stringify(text)} || (x.title||"").startsWith(${JSON.stringify(text)}))`;
const api = (path) => b.evaluate(`fetch(${JSON.stringify(path)}).then(r => r.json())`);

try {
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 900, deviceScaleFactor: 1, mobile: false });
  // Start from a known state: page 1, LTR, single (a newer client_ts wins).
  await fetch(`${base}/api/userdata/${id}/position`, {
    method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ page: 1, reader_mode: "single", direction: "ltr", zoom: 1, client_ts: Date.now() }),
  });
  await b.send("Page.navigate", { url: `${base}/reader/${id}` });
  await b.waitFor(`!!document.getElementById("reader-page-input")`, "reader loaded");
  await b.waitFor(`[...document.images].some(i => i.alt === "Page 1" && i.naturalWidth > 0)`, "page 1 image");

  await r.check("opens on page 1 with real image", async () => `page=${await pageVal()}`);
  await r.check("ArrowRight goes forward in LTR", async () => {
    await b.key("ArrowRight"); await sleep(200); // one key press; a slow computer may draw the page later
    for (let i = 0; i < 30 && (await pageVal()) !== "2"; i++) await sleep(100);
    const v = await pageVal(); if (v !== "2") throw new Error(`page=${v}`); return "page=2";
  });
  await r.check("ArrowRight goes BACK in RTL", async () => {
    await b.click(btn("Reading direction")); await sleep(200);
    await b.key("ArrowRight"); await sleep(200);
    for (let i = 0; i < 30 && (await pageVal()) !== "1"; i++) await sleep(100);
    const v = await pageVal(); if (v !== "1") throw new Error(`page=${v}`);
    await b.click(btn("Reading direction")); await sleep(200);
    return "page=1";
  });
  await r.check("two pages side by side and back: still the page that was read", async () => {
    const no = () => b.evaluate(`document.getElementById("reader-page-input").value`), at = async (v) => { await b.click(`document.getElementById("mode-single")`); await sleep(300); await b.evaluate(`(() => { const e = document.getElementById("reader-page-input"); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(e, "${v}"); e.dispatchEvent(new Event("input", { bubbles: true })); })()`); await sleep(400); };
    const was = await no(); await at(2); await b.click(`document.getElementById("mode-double")`); await sleep(400); const pair = await no();
    await b.click(`document.getElementById("mode-single")`); await sleep(400); const back = await no(); await at(was);
    if (pair !== "1" || back !== "2") throw new Error(`pair starts at ${pair}, back at ${back}`);
  });
  await r.check("double mode advances two pages", async () => {
    await b.click(`document.getElementById("mode-double")`); await sleep(300);
    await b.click(`document.getElementById("reader-next")`); await sleep(300);
    const v = await pageVal(); if (v !== "3") throw new Error(`page=${v}`);
    const shown = await b.evaluate(`[...document.images].filter(i => /^Page \\d/.test(i.alt)).map(i => i.alt).join(",")`);
    if (shown !== "Page 3,Page 4") throw new Error(shown);
    await b.click(`document.getElementById("mode-single")`); await sleep(300);
    return shown;
  });
  await r.check("bookmark saved to the server", async () => {
    const before = (await api(`/api/userdata/${id}`)).bookmarks.length;
    await b.click(btn("Bookmark this page")); await sleep(600);
    const d = await api(`/api/userdata/${id}`);
    const last = d.bookmarks[d.bookmarks.length - 1];
    if (d.bookmarks.length !== before + 1 || last.page !== 3) throw new Error(JSON.stringify(d.bookmarks));
    return "page 3";
  });
  await r.check("note added from tools panel", async () => {
    await b.click(btn("Bookmarks, notes and highlights")); await b.waitFor(`!!document.querySelector('aside[aria-label^="Bookmarks"]')`, "panel");
    await b.evaluate(`document.querySelector('aside[aria-label^="Bookmarks"] input').focus()`);
    await b.send("Input.insertText", { text: "Kael hides the map here" });
    await b.click(`[...document.querySelectorAll('aside[aria-label^="Bookmarks"] button')].find(x => x.textContent === "Add")`);
    await sleep(700);
    const d = await api(`/api/userdata/${id}`);
    if (d.notes[d.notes.length - 1]?.text !== "Kael hides the map here") throw new Error(JSON.stringify(d.notes));
    await b.click(`document.querySelector('aside[aria-label^="Bookmarks"] button[aria-label="Close"]')`);
    return "saved";
  });
  await r.check("select area → narrate reads ONLY that area (local OCR)", async () => {
    await b.click(btn("Select area"));
    await b.waitFor(`!!document.querySelector('[aria-label="Drag to select a region of the page"]')`, "overlay");
    const box = JSON.parse(await b.evaluate(`JSON.stringify(document.querySelector('[aria-label="Drag to select a region of the page"]').getBoundingClientRect())`));
    // Top band of the page only (contains "HELLO KAEL 3", not "WE LEAVE AT DAWN").
    await b.drag(box.left + box.width * 0.03, box.top + box.height * 0.04, box.left + box.width * 0.9, box.top + box.height * 0.14);
    try {
      await b.waitFor(`!!(${btn("Narrate area")})`, "action bar", 8000);
    } catch (e) {
      const at = await b.evaluate(`(() => { const el = document.elementFromPoint(${box.left + box.width * 0.03}, ${box.top + box.height * 0.04}); return el ? el.tagName + "." + (el.getAttribute("aria-label") || el.className).toString().slice(0, 80) : "none"; })()`);
      throw new Error(`${e.message}; box=${JSON.stringify(box)} viewport=${await b.evaluate("innerWidth + 'x' + innerHeight")} elementAtStart=${at}`);
    }
    await b.click(btn("Narrate area"));
    await b.waitFor(`document.body.innerText.toLowerCase().includes("text found in this area") || document.body.innerText.toLowerCase().includes("no readable text")`, "narration result", 60000);
    const text = await b.evaluate(`document.body.innerText`);
    if (!/HELLO\s+KAEL/i.test(text)) throw new Error("expected HELLO KAEL in result");
    if (/WE LEAVE AT DAWN/.test(text)) throw new Error("text outside the selected area leaked in");
    const hb = (await api(`/api/userdata/${id}`)).highlights.length;
    await b.click(btn("Highlight")); await sleep(600);
    const d = await api(`/api/userdata/${id}`);
    if (d.highlights.length !== hb + 1 || !d.highlights[d.highlights.length - 1].region) throw new Error("highlight not saved");
    await b.click(btn("Done"));
    return "HELLO KAEL, highlight saved with region";
  });
  await r.check("thumbnail strip opens and jumps", async () => {
    await b.click(btn("Page thumbnails"));
    await b.waitFor(`document.querySelectorAll('nav[aria-label="Page thumbnails"] button').length === 6`, "6 thumbs");
    await b.click(`document.querySelector('nav[aria-label="Page thumbnails"] button[aria-label^="Page 5"]')`); await sleep(300);
    const v = await pageVal(); if (v !== "5") throw new Error(`page=${v}`);
    const marked = await b.evaluate(`!!document.querySelector('nav[aria-label="Page thumbnails"] button[aria-label="Page 3 (bookmarked)"]')`);
    if (!marked) throw new Error("bookmark marker missing");
    return "page=5, p3 marked";
  });
  await r.check("exact position restored after reload", async () => {
    await sleep(1200); // autosave debounce
    const pos = await api(`/api/userdata/${id}/position`);
    if (pos.position?.page !== 5) throw new Error(JSON.stringify(pos.position));
    await b.send("Page.reload");
    await b.waitFor(`document.getElementById("reader-page-input")?.value === "5"`, "restored page 5");
    return `page 5, mode=${pos.position.reader_mode}`;
  });
  await r.check("phone: no horizontal overflow, swipe turns page", async () => {
    await b.send("Emulation.setDeviceMetricsOverride", { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
    await b.send("Emulation.setTouchEmulationEnabled", { enabled: true });
    await b.send("Page.reload");
    await b.waitFor(`document.getElementById("reader-page-input")?.value === "5"`, "reader on phone");
    await sleep(800);
    const ov = await b.evaluate(`document.documentElement.scrollWidth - window.innerWidth`);
    if (ov > 1) throw new Error(`overflow ${ov}px`);
    const touch = (type, x) => b.send("Input.dispatchTouchEvent", { type, touchPoints: type === "touchEnd" ? [] : [{ x, y: 400 }] });
    await touch("touchStart", 300); await touch("touchMove", 200); await touch("touchMove", 100); await touch("touchEnd");
    await sleep(300);
    const v = await pageVal(); if (v !== "6") throw new Error(`page=${v}`);
    return "page 5 → 6";
  });
  if (b.errors.length) console.log("Page errors:", b.errors);
} finally {
  b.close();
}
process.exit(r.done() ? 1 : 0);
