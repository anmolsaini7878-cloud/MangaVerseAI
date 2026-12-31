// Real-browser check: Magic Copy-Paste with AI narration in HINDI, against the
// isolated FAKE-Gemini backend (grounded stand-ins, no network, no quota).
// English paragraphs are translated (batched, then cached); the picture is
// narrated by the shared Story Mode page narrator with that captured image.
import { launch, sleep } from "./cdp.mjs";
const [web, api] = process.argv.slice(2);
const b = await launch({ port: 9363 });
// A desktop window: on phones the day's request count is under "Options".
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const txt = () => b.evaluate("document.body.innerText");
const click = (sel) => b.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el || el.disabled) return false; el.click(); return true; })()`);
const waitFor = async (fn, ms = 60000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* */ } await sleep(250); } return false; };
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: k, value: v }) });
await put("tts_engine", "browser");
await put("narration_language", "hi");
await put("response_language", "hi");
await fetch(`${api}/__e2e/config`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delay: 0.2, fail_once: [] }) });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__spoken = []; window.__spokenAt = []; window.__speakMs = 80;
  speechSynthesis.speak = (u) => { window.__spoken.push(u.text); window.__spokenAt.push([Date.now(), u.text]);
    setTimeout(() => { u.onstart && u.onstart(); u.onend && u.onend(new Event("end")); }, window.__speakMs); };
` });

await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(2500);
await b.evaluate(`(async () => {
  const c = document.createElement("canvas"); c.width = 700; c.height = 1000;
  const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000";
  g.font = "bold 64px sans-serif"; g.fillText("THE GATE OPENS", 40, 220);
  const blob = await new Promise((r) => c.toBlob(r, "image/png"));
  const dt = new DataTransfer();
  dt.items.add(new File([blob], "gate.png", { type: "image/png" }));
  dt.setData("text/html", '<h2>Chapter 3</h2><p>The guards waited by the gate.</p><img src="https://example.invalid/gate.png"><p>“Open it,” said the captain.</p>');
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
})()`);
ok("chapter pasted", await waitFor(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname"))));
// Wait for the real AI status (not just "not disabled", which is also true while it is loading).
ok("AI available (fake Gemini)", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus ?? ""`)) === "available"));
ok("Hindi selected", (await b.evaluate(`document.querySelector("[data-testid=magic-lang]").value`)) === "hi");
// Round 34: an English chapter heard in Hindi has AI narration on by itself (translation is needed).
await sleep(300);
ok("AI narration ticked", await waitFor(async () => b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`), 5000));
// Real browser voices only (never faked): headless Chrome lists them
// asynchronously, sometimes late; Play before that honestly says "no Hindi
// voice". Wait until one is listed, or report that this check cannot run.
const hiVoice = () => b.evaluate(`speechSynthesis.getVoices().some((v) => /^hi/i.test(v.lang))`);
let voiceOk = await waitFor(hiVoice, 20000);
if (!voiceOk) {
  // Seen on this PC: a fresh headless profile publishes its voices only to a
  // later page load. The chapter is saved, so reload it once and wait again.
  console.log("  (no voice listed yet: reloading the chapter page once)");
  await b.send("Page.reload", {}); await sleep(2500);
  await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus ?? ""`)) === "available");
  if (!(await b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`))) await click("[data-testid=magic-ai]");
  await sleep(300);
  voiceOk = await waitFor(hiVoice, 40000);
}
ok("a real Hindi voice is listed by this headless browser (needed for the checks below)", voiceOk);
const calls0 = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).length;
await click("[data-testid=magic-play]");
const finished = await waitFor(async () => (await b.evaluate("window.__spoken.join(' ')")).includes("said the captain"), 90000);
ok("narration finishes", finished, finished ? "" : JSON.stringify(await b.evaluate(`({ spoken: window.__spoken, page: document.querySelector("[data-testid=magic-reader]")?.innerText.slice(0, 600),
  ai: document.querySelector("[data-testid=magic-ai]")?.checked, lang: document.querySelector("[data-testid=magic-lang]")?.value })`)));
const spoken = await b.evaluate("window.__spoken.join(' | ')");
// Quoted dialogue is spoken as its own part (shared paragraphScript), so compare the joined speech.
const joined = spoken.replaceAll(" | ", " ");
ok("English paragraphs spoken as their Hindi translation", joined.includes("हिंदी में: The guards waited by the gate.") && joined.includes("हिंदी में: “Open it,” said the captain."), spoken.slice(0, 400));
ok("English original not spoken untranslated", !/(^| \| )The guards waited/.test(spoken));
const pos = (s) => spoken.indexOf(s);
ok("picture narrated at its place, by the page narrator", pos("Page ") > pos("The guards waited") && pos("Page ") < pos("Open it") && /GATE/i.test(spoken), "");
const calls = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).slice(calls0);
ok("one page-narrator request for the picture", calls.length === 1, JSON.stringify(calls));
// Play again: everything comes from the cache.
await b.evaluate("window.__spoken = []");
await b.evaluate(`document.querySelector("[data-testid=magic-blocks]") && null`);
await b.evaluate(`(() => { const u = document.querySelector("[data-unit]"); u.parentElement.dispatchEvent(new MouseEvent("dblclick", { bubbles: true })); })()`);
await sleep(500);
await click("[data-testid=magic-play]");
await waitFor(async () => (await b.evaluate("window.__spoken.join(' ')")).includes("Open it"), 60000);
const calls2 = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).slice(calls0);
ok("second reading: no new AI request (cached)", calls2.length === 1, `${calls2.length}`);
ok("shown text unchanged (original English on screen)", (await txt()).includes("The guards waited by the gate."));

// ---- Gemini overloaded (HTTP 503): nothing is skipped, the place is kept, Retry continues.
// A new chapter (nothing cached). Translation fails on all 3 attempts (the app's own
// retry with pauses), then the picture fails once; each time narration stops at
// that exact place with a clear message, and goes on by itself from there.
await fetch(`${api}/__e2e/config`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delay: 0.2, translate_fail: 3, fail_once: [1] }) });
await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(2500);
await b.evaluate(`(async () => {
  const c = document.createElement("canvas"); c.width = 700; c.height = 1000;
  const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000";
  g.font = "bold 64px sans-serif"; g.fillText("THE STORM", 40, 220);
  const blob = await new Promise((r) => c.toBlob(r, "image/png"));
  const dt = new DataTransfer();
  dt.items.add(new File([blob], "storm.png", { type: "image/png" }));
  dt.setData("text/html", '<h2>Chapter 4</h2><p>The wind rose over the hills.</p><img src="https://example.invalid/storm.png"><p>“Run,” she said.</p>');
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
})()`);
ok("second chapter pasted", await waitFor(async () => (await b.evaluate("document.body.innerText")).includes("The wind rose over the hills.")));
await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus ?? ""`)) === "available");
if (!(await b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`))) await click("[data-testid=magic-ai]");
await sleep(300);
await b.evaluate("window.__spoken = []");
const c0 = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).length;
await click("[data-testid=magic-play]");
const failStage = () => b.evaluate(`document.querySelector("[data-testid=magic-narration-failure]")?.dataset.stage ?? ""`);
const recovery = () => b.evaluate(`document.querySelector("[data-testid=gemini-recovery]")?.innerText ?? ""`);
ok("translation fails: the notice says what happens next", await waitFor(async () => (await recovery()).length > 0, 60000), await recovery());
ok("the notice keeps the place and counts the bounded tries", /place is kept/.test(await recovery()) && /try \d of 3/.test(await recovery()), await recovery());
// Scrolled down to a picture, the sticky controls covered this notice (29 Dec): only silence was left.
const seen = await b.evaluate(`(async () => { const y = scrollY; scrollTo(0, document.documentElement.scrollHeight); await new Promise((r) => setTimeout(r, 400));
  const e = document.querySelector("[data-testid=gemini-recovery]"), r = e?.getBoundingClientRect(); const top = r && document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
  const out = { moved: scrollY > 0, seen: !!(e && top && e.contains(top)), y: r && Math.round(r.y) }; scrollTo(0, y); return out; })()`);
ok("the notice stays in sight with the page scrolled down", seen.moved && seen.seen, JSON.stringify(seen));
ok("nothing was read aloud: the untranslated English was not skipped or spoken", (await b.evaluate("window.__spoken.length")) === 0, await b.evaluate("window.__spoken.join(' | ')"));
// Since round 23 (22 Dec) narration goes on by itself: no Retry click here.
ok("goes on by itself to the end", await waitFor(async () => (await b.evaluate("window.__spoken.join(' ')")).includes("said."), 240000), `${await b.evaluate("window.__spoken.join(' | ')")} // ${await recovery()}`);
const sp2 = await b.evaluate("window.__spoken.join(' ')");
const order = ["हिंदी में: The wind rose over the hills.", "THE STORM", "हिंदी में: “Run,” she said."].map((t) => sp2.toUpperCase().indexOf(t.toUpperCase()));
ok("text, picture and last line in order, nothing skipped", order.every((x, i) => x >= 0 && (!i || x > order[i - 1])), `${order} ${sp2}`);
ok("nothing read twice", sp2.split("The wind rose").length === 2 && sp2.split("she said.").length === 2, sp2);
const allCalls = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).slice(c0);
ok("exactly the 3 simulated translation failures, then no more", allCalls.filter((x) => x.translation_failed).length === 3, JSON.stringify(allCalls));
ok("picture requests: one failed + one successful, no duplicates", allCalls.filter((x) => x.page !== undefined).length === 2, JSON.stringify(allCalls));
ok("no failure message left after success", !(await b.evaluate(`!!document.querySelector("[data-testid=magic-narration-failure]")`)));

// ---- Pages: Previous / Next, Auto mode, and pictures read ahead in the background.
// Each fake Gemini answer takes 1 s and each spoken part 1.5 s, so a picture
// that is only requested when narration reaches it would leave a gap of 1 s+.
await fetch(`${api}/__e2e/config`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delay: 1.0, fail_once: [] }) });
await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(2500);
await b.evaluate(`(async () => {
  const dt = new DataTransfer();
  for (const [i, w] of [[1, "ONE"], [2, "TWO"], [3, "THREE"], [4, "FOUR"]]) {
    const c = document.createElement("canvas"); c.width = 700; c.height = 1000;
    const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000";
    g.font = "bold 72px sans-serif"; g.fillText("PANEL " + w, 60, 260);
    dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], "p" + i + ".png", { type: "image/png" }));
  }
  dt.setData("text/html", '<h2>Chapter 9</h2><p>The rain began to fall.</p><img src="https://example.invalid/p1.png"><img src="https://example.invalid/p2.png"><p>“Wait for me,” he said.</p><img src="https://example.invalid/p3.png"><img src="https://example.invalid/p4.png">');
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
})()`);
ok("four-picture chapter pasted", await waitFor(async () => (await txt()).includes("The rain began to fall.")));
await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus ?? ""`)) === "available");
if (!(await b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`))) await click("[data-testid=magic-ai]");
await sleep(300);
const label = () => b.evaluate(`document.querySelector("[data-testid=magic-page-label]")?.innerText ?? ""`);
const dis = (id) => b.evaluate(`!!document.querySelector("[data-testid=${id}]")?.disabled`);
ok("page controls: Page 1 of 4, Previous disabled on the first page, Next enabled", (await label()) === "Page 1 of 4" && (await dis("magic-page-prev")) && !(await dis("magic-page-next")), await label());
const st = await b.evaluate(`document.querySelector("[data-testid=ai-status]")?.innerText ?? ""`);
ok("AI status shown in the reader (today's requests; remaining quota honestly 'not reported')", /Gemini today: \d+ request/.test(st) && /remaining quota: not reported by Google/.test(st), st);
await b.evaluate("window.__spoken = []; window.__spokenAt = []; window.__speakMs = 1500");
const c3 = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).length;
await click("[data-testid=magic-play]");
const all4 = await waitFor(async () => (await b.evaluate("window.__spoken.join(' ')")).includes("Page 4."), 120000);
ok("auto mode reads all four pages in order", all4, await b.evaluate("window.__spoken.join(' | ')"));
const at = await b.evaluate("window.__spokenAt");
const pc = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).slice(c3).filter((x) => x.page !== undefined);
ok("each picture requested exactly once (background + playback share requests)", JSON.stringify(pc.map((x) => x.page).sort()) === "[1,2,3,4]", JSON.stringify(pc.map((x) => x.page)));
const startOf = (k) => at.find(([, t]) => t.startsWith(`Page ${k}.`))?.[0];
const p1 = startOf(1);
const req2 = pc.find((x) => x.page === 2)?.started * 1000;
ok("picture 2 was requested while picture 1 was still being read aloud (read ahead)", p1 && req2 && req2 < p1 + 1500, JSON.stringify({ p1, req2 }));
const gaps = [2, 3, 4].map((k) => { const i = at.findIndex(([, t]) => t.startsWith(`Page ${k}.`)); return i > 0 ? at[i][0] - (at[i - 1][0] + 1500) : null; });
ok("no waiting for Gemini between pages 2, 3 and 4 (each gap well under the 1 s request time)", gaps.every((g) => g !== null && g < 700), JSON.stringify(gaps) + " ms");
ok("order kept: text, picture 1, picture 2, the line, pictures 3 and 4",
  ["The rain", "Page 1.", "Page 2.", "Wait for me", "Page 3.", "Page 4."].map((x) => (at.findIndex(([, t]) => t.includes(x)))).every((v, i, a) => v >= 0 && (i === 0 || v > a[i - 1])), JSON.stringify(at.map(([, t]) => t.slice(0, 25))));
ok("last page: Next disabled, Previous enabled", (await label()) === "Page 4 of 4" && (await dis("magic-page-next")) && !(await dis("magic-page-prev")), await label());

// Previous via the keyboard (not reading: only moves). Page 4 was only just
// STARTED above; while Auto is still reading, a page move reads on from the
// new page by design, so wait until the reading has really finished.
ok("auto reading finishes after the last page", await waitFor(async () => !(await b.evaluate(`document.querySelector("[data-testid=magic-progress]")?.innerText ?? ""`)).includes("reading"), 15000),
  await b.evaluate(`document.querySelector("[data-testid=magic-progress]")?.innerText ?? ""`));
await b.evaluate("window.__spoken = []");
await b.send("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowLeft", code: "ArrowLeft", windowsVirtualKeyCode: 37 });
await b.send("Input.dispatchKeyEvent", { type: "keyUp", key: "ArrowLeft", code: "ArrowLeft", windowsVirtualKeyCode: 37 });
ok("Left arrow: back one page, nothing read aloud", await waitFor(async () => (await label()) === "Page 3 of 4", 5000) && (await b.evaluate("window.__spoken.length")) === 0, `${await label()}; spoken after the key: ${await b.evaluate("JSON.stringify(window.__spoken)")}`);
for (let k = 0; k < 3; k++) { await click("[data-testid=magic-page-prev]"); await sleep(150); }
ok("Previous page back to the first page", (await label()) === "Page 1 of 4" && (await dis("magic-page-prev")), await label());

// Next page DURING automatic narration: the old page stops, nothing from it plays again, reading goes on from the new page.
const c4 = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).length;
await b.evaluate("window.__spoken = []; window.__spokenAt = []");
await click("[data-testid=magic-play]");
await waitFor(async () => (await b.evaluate("window.__spoken.join(' ')")).includes("Page 1."), 30000);
// The click time is taken in the page, on the same clock as __spokenAt (a
// Node-side time needed a skew allowance that sometimes swallowed page 1's
// own start, just before the click).
const tClick = await b.evaluate(`(document.querySelector("[data-testid=magic-page-next]").click(), Date.now())`);
ok("Next page while reading: the page changes at once", (await label()) === "Page 2 of 4", await label());
await waitFor(async () => (await b.evaluate("window.__spoken.join(' ')")).includes("Page 4."), 60000);
const at2 = await b.evaluate("window.__spokenAt");
const after = at2.filter(([t]) => t > tClick).map(([, x]) => x);
ok("…narration continues from page 2 (auto mode), in order", after[0]?.startsWith("Page 2.") && after.some((x) => x.startsWith("Page 4.")), JSON.stringify(after.map((x) => x.slice(0, 20))));
ok("…and nothing from page 1 is played after the click; no part is played twice", !after.some((x) => /^Page 1\.|The rain/.test(x)) &&
  new Set(at2.map(([, x]) => x)).size === at2.length, JSON.stringify(at2.map(([, x]) => x.slice(0, 20))));
const c5 = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).length;
ok("re-reading and page jumps make no new Gemini request (saved answers)", c5 === c4, `${c5 - c4}`);

// ---- The reported failure: "This chapter session file could not be read." while
// preparing the text. Narration stops at the right place, nothing is spoken or
// marked, Retry continues from there; a refresh keeps the place.
await click("[data-testid=magic-stop]"); await sleep(400);
const sidNow = (await b.evaluate("location.pathname")).split("/").pop();
const saved = async () => (await (await fetch(`${web}/api/magic/sessions/${sidNow}`)).json()).progress?.block ?? null;
for (let k = 0; k < 3; k++) { await click("[data-testid=magic-page-prev]"); await sleep(150); }
await click("[data-testid=magic-page-next]"); await sleep(300);   // page 2: picture 2
const placeBefore = await saved();
await fetch(`${api}/__e2e/config`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delay: 0.2, session_fail: 1 }) });
// A new text step is needed: a fresh page load drops the page's prepared text.
await b.send("Page.navigate", { url: `${web}/magic-paste/${sidNow}` }); await sleep(2500);
await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus ?? ""`)) === "available");
if (!(await b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`))) await click("[data-testid=magic-ai]");
await sleep(300);
ok("refresh: the reading place is restored (Page 2 of 4)", (await label()) === "Page 2 of 4", await label());
await b.evaluate("window.__spoken = []; window.__spokenAt = []; window.__speakMs = 300");
const c6 = (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).length;
await click("[data-testid=magic-play]");
ok("session read failure: narration stops with the message and Retry", await waitFor(async () => (await failStage()) === "translation", 30000),
  await b.evaluate(`document.querySelector("[data-testid=magic-reader]")?.innerText.slice(0, 400)`));
const sf = await b.evaluate(`document.querySelector("[data-testid=magic-narration-failure]").innerText`);
ok("…it names the problem and keeps the place", /session file could not be read/.test(sf) && /place is kept/.test(sf), sf);
ok("…nothing was spoken", (await b.evaluate("window.__spoken.length")) === 0, await b.evaluate("window.__spoken.join(' | ')"));
ok("…the saved place did not move", (await saved()) === placeBefore, `${await saved()} vs ${placeBefore}`);
await click("[data-testid=magic-narration-retry]");
ok("Retry from here: reads on to the end", await waitFor(async () => (await b.evaluate("window.__spoken.join(' ')")).includes("Page 4."), 60000), await b.evaluate("window.__spoken.join(' | ')"));
const sp3 = await b.evaluate("window.__spokenAt.map(([, t]) => t)");
ok("…starting at the failed place (picture 2), not from the start; nothing twice", sp3[0]?.startsWith("Page 2.") && !sp3.some((x) => /^Page 1\.|The rain/.test(x)) &&
  new Set(sp3).size === sp3.length, JSON.stringify(sp3.map((x) => x.slice(0, 20))));
ok("…and no new Gemini request (all saved answers reused)", (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).length === c6);

// Manual mode: changing pages never starts narration.
await click("[data-testid=magic-stop]"); await sleep(300);
await b.evaluate(`(() => { const s = document.querySelector("[data-testid=magic-mode]"); const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set; set.call(s, "manual"); s.dispatchEvent(new Event("change", { bubbles: true })); })()`);
await sleep(300);
await b.evaluate("window.__spoken = []");
await click("[data-testid=magic-page-prev]"); await sleep(1500);
ok("manual mode: Previous page moves without reading aloud", (await label()) === "Page 3 of 4" && (await b.evaluate("window.__spoken.length")) === 0, `${await label()} ${await b.evaluate("window.__spoken.join('|')")}`);

// ---- Picture size: fits the screen under the controls like the Manga Reader's
// single page (shape kept, not a thumbnail, controls visible), and zooms.
await click("[data-testid=magic-stop]"); await sleep(200);
const measure = () => b.evaluate(`(() => {
  const bar = document.querySelector("[data-testid=magic-reader] > div.sticky");
  const im = [...document.querySelectorAll("[data-testid=magic-reader] img[data-unit]")].find((x) => x.getBoundingClientRect().height > 0 && x.complete && x.naturalWidth);
  if (!im || !bar) return null;
  im.scrollIntoView({ block: "end", behavior: "instant" });
  const r = im.getBoundingClientRect(), br = bar.getBoundingClientRect();
  return { w: r.width, h: r.height, nw: im.naturalWidth, nh: im.naturalHeight, vh: innerHeight, vw: innerWidth, bar: br.height, barTop: br.top, barBottom: br.bottom, top: r.top };
})()`);
for (const [vw, vh, name] of [[1366, 768, "laptop"], [390, 844, "phone"]]) {
  await b.send("Emulation.setDeviceMetricsOverride", { width: vw, height: vh, deviceScaleFactor: 1, mobile: vw < 500 });
  await sleep(700);
  await waitFor(async () => !!(await measure()), 10000);
  await measure(); await sleep(400);   // scrolled; let layout settle
  const m = await measure();
  const fits = m && m.h <= m.vh - m.bar - 23 + 1 && m.w <= m.vw;
  const shape = m && Math.abs(m.w / m.h - m.nw / m.nh) < 0.01;
  const notTiny = m && m.h >= Math.min(m.nh, 360) - 1;
  ok(`${name} ${vw}x${vh}: the picture fits under the controls (no scrolling to see it whole)`, fits, JSON.stringify(m));
  ok(`${name}: its shape is kept (not stretched)`, shape, JSON.stringify(m));
  ok(`${name}: not shrunk to a thumbnail (at least 360 px tall or its own size)`, notTiny, JSON.stringify(m));
  ok(`${name}: the controls stay visible at the top while the picture is shown`, m && m.barTop >= -1 && m.barBottom <= m.top + 1, JSON.stringify(m));
}
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
await sleep(500);
const m0 = await measure();
await click("[data-testid=magic-zoom-in]"); await click("[data-testid=magic-zoom-in]"); await sleep(400);
const m1 = await measure();
ok("Zoom in (+ twice = 140 %): the picture is larger, same shape", m1.w > m0.w * 1.3 && Math.abs(m1.w / m1.h - m0.w / m0.h) < 0.01, JSON.stringify({ m0, m1 }));
ok("…the zoom is shown", (await b.evaluate(`document.querySelector("[data-testid=magic-zoom-reset]").innerText`)) === "140%");
await click("[data-testid=magic-zoom-reset]"); await sleep(400);
const m2 = await measure();
ok("Fit (100 %) restores the fitted size", Math.abs(m2.w - m0.w) < 1.5, JSON.stringify({ m0, m2 }));
await b.send("Emulation.clearDeviceMetricsOverride");

// ---- Reader parity (14 Dec 2026): shared voice choice + continue where you left off ----
const setSel = (sel, value) => b.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el) return false;
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
await b.evaluate(`document.querySelector("[data-testid=reader-voice-panel]").open = true`);
ok("Magic has the shared voice panel", await b.evaluate(`!!document.querySelector("[data-testid=voice-engine]")`));
await setSel("[data-testid=voice-engine]", "mithi");
await waitFor(async () => b.evaluate(`!!document.querySelector("[data-testid=voice-select]")`), 10000);
await setSel("[data-testid=voice-select]", "anirban");
const appSettings = async () => (await fetch(`${web}/api/settings`)).json();
ok("a voice chosen in Magic is the app's one saved voice (male: Anirban)", await waitFor(async () => (await appSettings()).mithi_voice === "anirban", 5000), String((await appSettings()).mithi_voice));
await setSel("[data-testid=voice-engine]", "browser");
await sleep(500);
const placeLabel = await label();
await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(2500);
ok("Magic list offers Continue for the chapter read last", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-continue]")?.innerText ?? ""`)).includes("Continue"), 10000),
  await b.evaluate(`document.querySelector("[data-testid=magic-continue]")?.innerText ?? "none"`));
await click("[data-testid=magic-continue-open]");
ok("Continue reopens the chapter on the same page", await waitFor(async () => (await label()) === placeLabel, 15000), `${await label()} vs ${placeLabel}`);
await b.send("Page.navigate", { url: `${web}/` }); await sleep(2500);
ok("Dashboard offers Continue for the Magic chapter", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=continue-place]")?.innerText ?? ""`)).includes("Magic Copy-Paste"), 10000));

console.log(fails ? `${fails} FAILED` : "ALL PASS");
await b.close();
process.exit(fails ? 1 : 0);
