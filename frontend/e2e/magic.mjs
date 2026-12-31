// Real-browser check: ✨ Magic Copy-Paste page (its own route, own sessions).
// Pastes are real ClipboardEvents carrying real PNGs (drawn on a canvas) and
// HTML, exactly as a browser delivers them. Narration is captured from the
// browser's speechSynthesis. No AI in this suite (local mode).
import { launch, sleep } from "./cdp.mjs";
const [web] = process.argv.slice(2);
const b = await launch({ port: 9362 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const txt = () => b.evaluate("document.body.innerText");
const has = (sel) => b.evaluate(`!!document.querySelector(${JSON.stringify(sel)})`);
const click = (sel) => b.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el || el.disabled) return false; el.click(); return true; })()`);
const waitFor = async (fn, ms = 30000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* */ } await sleep(250); } return false; };
const path = () => b.evaluate("location.pathname");
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: k, value: v }) });
await put("tts_engine", "browser");
await put("narration_language", "en");
await fetch(`${web}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });

await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__spoken = [];
  speechSynthesis.speak = (u) => { window.__spoken.push(u.text); setTimeout(() => { u.onstart && u.onstart(); u.onend && u.onend(new Event("end")); }, 120); };
` });
// A paste of {html, text, files:[{label, name}]} on the given target.
const paste = (p, target = "document.body") => b.evaluate(`(async () => {
  const page = async (label) => { const c = document.createElement("canvas"); c.width = 700; c.height = 1000;
    const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000";
    g.font = "bold 64px sans-serif"; g.fillText(label, 40, 220); g.fillRect(40, 400 + label.length * 9, 300, 40);
    return await new Promise((r) => c.toBlob(r, "image/png")); };
  const p = ${JSON.stringify(p)};
  const dt = new DataTransfer();
  for (const f of p.files || []) dt.items.add(new File([await page(f.label)], f.name, { type: "image/png" }));
  let html = p.html || "";
  for (const [k, label] of Object.entries(p.dataImages || {})) {
    const blob = await page(label);
    const b64 = await new Promise((r) => { const fr = new FileReader(); fr.onload = () => r(fr.result); fr.readAsDataURL(blob); });
    html = html.replace(k, b64);
  }
  if (html) dt.setData("text/html", html);
  if (p.text) dt.setData("text/plain", p.text);
  ${target}.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
})()`);

// 1. A page of its own, in the navigation.
await b.send("Page.navigate", { url: `${web}/library` }); await sleep(2500);
ok("navigation has Magic Copy-Paste", await b.evaluate(`[...document.querySelectorAll("nav[aria-label='Main navigation'] button, nav[aria-label='Main navigation'] a")].some((x) => x.innerText.includes("Magic Copy-Paste"))`));
await b.evaluate(`[...document.querySelectorAll("nav[aria-label='Main navigation'] button, nav[aria-label='Main navigation'] a")].find((x) => x.innerText.includes("Magic Copy-Paste")).click()`);
ok("own route and page", await waitFor(async () => (await path()) === "/magic-paste" && (await txt()).includes("Paste Entire Chapter")));

// 2. Paste button with clipboard permission denied: honest fallback.
await b.evaluate(`navigator.clipboard.read = () => Promise.reject(new DOMException("denied", "NotAllowedError"))`);
await click("[data-testid=magic-paste-button]");
ok("permission denied -> Ctrl+V instruction", await waitFor(async () => (await txt()).includes("Click inside the paste area and press Ctrl+V.")));

// 3. Empty clipboard: no false success, nothing created.
const nBefore = (await (await fetch(`${web}/api/magic/sessions`)).json()).sessions.length;
await paste({ text: "   " });
ok("empty paste reported", await waitFor(async () => (await txt()).includes("clipboard is empty")));
ok("no session created for an empty paste", (await (await fetch(`${web}/api/magic/sessions`)).json()).sessions.length === nBefore);

// 4. Mixed chapter: heading, embedded image, dialogue, image link, malicious HTML.
await b.evaluate("window.__pwned = 0");
await paste({
  html: `<h1>Star Road Chapter 7</h1><img src="DATA1"><p>“Hold the line!” Mira shouted.</p>
         <p>The wind howled over the wall.</p><img src="https://cdn.example/ch7/p2.jpg" alt="panel two">
         <img src="x" onerror="window.__pwned=1"><script>window.__pwned=2</script><p>&lt;b&gt;not bold&lt;/b&gt;</p>
         <p>(This cannot be happening)</p><img src="DATA3"><p>तूफ़ान आ गया।</p>`,
  text: "Star Road Chapter 7", dataImages: { DATA1: "THE WALL STANDS", DATA3: "MIRA RUNS ON" },
}, `document.querySelector("[data-testid=magic-zone]")`);
ok("session opened at its own address", await waitFor(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await path())), await path());
const sid = (await path()).split("/")[2];
ok("chapter info from the content", await waitFor(async () => {
  const t = await txt(); return t.includes("Star Road") && /Chapter number\s*7/.test(t);
}));
const order = await b.evaluate(`[...document.querySelectorAll("[data-testid=magic-blocks] li")].map((l) => l.dataset.kind)`);
ok("text and images in source order", JSON.stringify(order) === JSON.stringify(["heading", "image", "text", "text", "image_ref", "image_ref", "text", "text", "image", "text"]), JSON.stringify(order));
const flags = await b.evaluate(`[...document.querySelectorAll("[data-testid=magic-flags] li")].map((l) => l.dataset.flag)`);
ok("link-only image flagged, chapter incomplete", flags.includes("link_only") && (await txt()).includes("Incomplete"), JSON.stringify(flags));
ok("pasted scripts never ran", (await b.evaluate("window.__pwned")) === 0);
ok("markup shown as plain text", await b.evaluate(`[...document.querySelectorAll("[data-unit]")].some((e) => e.textContent === "<b>not bold</b>")`));
ok("dialogue role from the quotes", (await txt()).includes("dialogue · quoted speech"));
ok("quick-paste dialog not used on this page", !(await has("[data-testid=magic-paste]")));
ok("role confidence shown", /dialogue · quoted speech \(confidence \d+%\)/.test(await txt()));
ok("reading-order confidence and evidence shown", /Reading order: confidence \d+%/.test(await b.evaluate(`document.querySelector("[data-testid=magic-order-evidence]")?.innerText ?? ""`)));
ok("text linked to the picture it follows", (await b.evaluate(`document.querySelectorAll("[data-testid=magic-assoc]").length`)) >= 2);
// Analyse every picture locally (OCR + order inside each picture), with progress.
await b.evaluate(`(() => { const s = document.querySelector("[data-testid=magic-analyse-lang]"); const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set; set.call(s, "eng"); s.dispatchEvent(new Event("change", { bubbles: true })); })()`);
await click("[data-testid=magic-analyse]");
ok("picture analysis finishes and is remembered", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-analyse-box]")?.innerText ?? ""`)).includes("analysed (eng)"), 120000));
ok("session records the analysis language", (await (await fetch(`${web}/api/magic/sessions/${sid}`)).json()).analysis?.ocr_lang === "eng");
await click("[data-testid=magic-inside-btn]");
ok("inside view lists the picture's text with numbered order and confidence", await waitFor(async () => {
  const t = await b.evaluate(`document.querySelector("[data-testid=magic-inside]")?.innerText ?? ""`);
  return /WALL/i.test(t) && /order confidence \d+%/.test(t) && /local analysis/.test(t);
}, 60000));

// 5. A second paste adds the rest; overlap is not added twice; the missing image is filled in place.
await paste({ html: `<p>The wind howled over the wall.</p><img src="https://cdn.example/ch7/p2.jpg"><p>Dawn came at last over the hills.</p>`, files: [{ label: "PANEL TWO", name: "p2.jpg" }] });
ok("overlap recognised", await waitFor(async () => (await txt()).includes("already captured (not added twice)")));
const s2 = await (await fetch(`${web}/api/magic/sessions/${sid}`)).json();
const imgRefs = s2.blocks.filter((x) => x.kind === "image_ref").length;
ok("link placeholder filled by the later paste, in its place", imgRefs === 1 && s2.blocks.find((x) => x.image?.url === "https://cdn.example/ch7/p2.jpg"), `refs=${imgRefs}`);
ok("new paragraph appended", s2.blocks.at(-1).text === "Dawn came at last over the hills.");

// 6. English narration in reading order; Hindi text is not read by the English voice.
await b.evaluate("window.__spoken = []");
await click("[data-testid=magic-play]");
// The chapter still has a missing picture: Play first warns (nothing is read yet).
const warning = await waitFor(async () => b.evaluate(`!!document.querySelector("[data-testid=magic-incomplete-warning]")`), 10000);
const wtext = await b.evaluate(`document.querySelector("[data-testid=magic-incomplete-warning]")?.innerText ?? ""`);
const early = await b.evaluate("window.__spoken.length");
ok("incomplete chapter: warned before narrating, nothing read yet", warning && early === 0 && /pictures? (are|is) missing/.test(wtext), JSON.stringify([warning, early, wtext.slice(0, 200)]));
await click("[data-testid=magic-continue-incomplete]");
// Round 34: the Hindi paragraph cannot be read in English without AI: reading stands there and says so.
const stands = await waitFor(async () => b.evaluate(`!!document.querySelector("[data-testid=magic-needs-ai]")`), 90000);
ok("a part that needs AI is not passed over in silence", stands && !(await b.evaluate("window.__spoken.join(' | ')")).includes("Dawn came at last"));
await click("[data-testid=magic-needs-ai-pass]"); // the listener chooses to go on
ok("narration reaches the end", await waitFor(async () => (await b.evaluate("window.__spoken.join(' | ')")).includes("Dawn came at last"), 90000));
const spoken = await b.evaluate("window.__spoken.join(' | ')");
const pos = (s) => spoken.indexOf(s);
ok("spoken in chapter order", pos("Star Road") >= 0 && pos("Hold the line") > pos("Star Road") && pos("The wind howled") > pos("Hold the line") && pos("Dawn came") > pos("The wind howled"), spoken.slice(0, 300));
ok("image text read (OCR) at the image's place", /WALL STANDS/i.test(spoken) && pos("Hold the line") > spoken.search(/WALL STANDS/i), "");
ok("Hindi paragraph not spoken by the English voice", !spoken.includes("तूफ़ान"));
ok("not-spoken item reported", (await txt()).includes("not read aloud"));

// 7. Progress survives a refresh; Manual mode reads one item.
await click("[data-testid=magic-blocks] li:nth-child(3)"); // no-op click (list), then set position by double-click
await b.evaluate(`document.querySelectorAll("[data-unit]")[3].parentElement.dispatchEvent(new MouseEvent("dblclick", { bubbles: true }))`);
await sleep(800);
await b.send("Page.reload", {}); await sleep(3000);
ok("position restored after refresh", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-progress]")?.innerText ?? ""`)).startsWith("4 of")));
ok("Resume offered", (await b.evaluate(`document.querySelector("[data-testid=magic-play]")?.innerText ?? ""`)).includes("Resume"));
ok("the picture stays highlighted while its text is the current item", await b.evaluate(`!!document.querySelector("[data-testid=magic-reader] [data-linked='1']")`));
await b.evaluate(`(() => { const s = document.querySelector("[data-testid=magic-mode]"); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(s, "manual"); s.dispatchEvent(new Event("change", { bubbles: true })); })()`);
await b.evaluate("window.__spoken = []");
await click("[data-testid=magic-play]");
await waitFor(async () => (await b.evaluate("window.__spoken.length")) > 0, 20000);
await sleep(2500);
const manual = await b.evaluate("window.__spoken");
ok("Manual mode reads one item and stops", manual.join(" ").includes("The wind howled") && !manual.join(" ").includes("cannot be happening"), JSON.stringify(manual));
ok("Manual mode moved to the next item", (await b.evaluate(`document.querySelector("[data-testid=magic-progress]").innerText`)).startsWith("5 of"));

// 8. Skip correction: kept in the list, left out of reading; survives reload.
const firstText = await b.evaluate(`[...document.querySelectorAll("[data-testid=magic-blocks] li")].findIndex((l) => l.innerText.includes("Hold the line"))`);
await b.evaluate(`document.querySelectorAll("[data-testid=magic-blocks] li")[${firstText}].querySelector("[data-testid=magic-skip]").click()`);
ok("skip applied", await waitFor(async () => (await (await fetch(`${web}/api/magic/sessions/${sid}`)).json()).reconstruction.skipped.length === 1));
ok("skipped item not in the reading view", !(await b.evaluate(`[...document.querySelectorAll("[data-testid=magic-reader] [data-unit]")].some((e) => e.textContent.includes("Hold the line"))`)));

// 9. Image-only paste, numbered files out of order, an exact duplicate: reordered and flagged, nothing removed.
await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(2000);
ok("session list offers the saved chapter", (await txt()).includes("Star Road"));
await paste({ files: [{ label: "P3", name: "page_03.png" }, { label: "P1", name: "page_01.png" }, { label: "P2", name: "page_02.png" }, { label: "P5", name: "page_05.png" }] });
ok("images-only chapter", await waitFor(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await path()) && (await txt()).includes("Images only")));
// The list is drawn a moment after the words "Images only": read only once it is there (it was read empty on a busy PC).
await waitFor(async () => (await b.evaluate(`document.querySelectorAll("[data-testid=magic-blocks] li").length`)) === 4 && (await b.evaluate(`document.querySelectorAll("[data-testid=magic-flags] li").length`)) > 0);
const fl = await b.evaluate(`[...document.querySelectorAll("[data-testid=magic-flags] li")].map((l) => l.dataset.flag)`);
ok("reordered by page numbers + gap reported", fl.includes("reordered_by_numbers") && fl.includes("missing_numbers") && (await txt()).includes("page number 4 missing"), JSON.stringify(fl));
ok("different pages not called near-duplicates", !fl.includes("duplicate_similar"), JSON.stringify(fl));
const names = await b.evaluate(`[...document.querySelectorAll("[data-testid=magic-blocks] li")].map((l) => l.innerText.match(/page_0\\d/)?.[0])`);
ok("numbered order", JSON.stringify(names) === JSON.stringify(["page_01", "page_02", "page_03", "page_05"]), JSON.stringify(names));

console.log(fails ? `${fails} FAILED` : "ALL PASS");
await b.close();
process.exit(fails ? 1 : 0);
