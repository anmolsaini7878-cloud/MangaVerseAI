// Real-browser acceptance for the reading experience: continuous Story Mode
// narration (Mithi and browser voice) and the incremental AI Story.
// Runs against an ISOLATED backend whose Gemini is a local fake (it can not
// reach the network; see tests/e2e_fake_gemini_backend.py). Measures real
// timings in the page: Play -> first audible speech, gaps between pages.
// Usage: node e2e/aistory.mjs <web> <bookId> <fakeBackendApi>
import { launch, reporter, sleep } from "./cdp.mjs";

const [web, book, ctlBase] = process.argv.slice(2);
const b = await launch({ port: 9337 });
const r = reporter();
const TOTAL = 6;
let harnessFailed = false;

const RECORDER = `
  window.__spoken = [];
  window.__mithi = [];
  window.__audio = { playing: new Set(), max: 0, starts: [] };
  const pageNow = () => { const m = (document.body?.innerText || "").match(/Page (\\d+) \\/ (\\d+)/); return m ? Number(m[1]) : null; };
  const origSpeak = speechSynthesis.speak.bind(speechSynthesis);
  speechSynthesis.speak = (u) => {
    const rec = { text: u.text, page: pageNow(), queued: performance.now(), start: null, end: null, error: null };
    window.__spoken.push(rec);
    u.addEventListener("start", () => { rec.start = performance.now(); });
    u.addEventListener("end", () => { rec.end = performance.now(); });
    u.addEventListener("error", (e) => { rec.error = e.error; });
    return origSpeak(u);
  };
  const origFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input.url;
    if (url.includes("/api/tts/mithi/synthesize") && init?.body) {
      try { window.__mithi.push({ ...JSON.parse(init.body), at: performance.now() }); } catch {}
    }
    return origFetch(input, init);
  };
  const origPlay = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    const el = this, A = window.__audio;
    if (!el.__tracked) {
      el.__tracked = true;
      el.addEventListener("playing", () => { A.playing.add(el); A.max = Math.max(A.max, A.playing.size); A.starts.push({ at: performance.now(), page: pageNow() }); });
      for (const ev of ["pause", "ended", "emptied", "error"]) el.addEventListener(ev, () => A.playing.delete(el));
    }
    return origPlay.call(this);
  };
`;
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: RECORDER });

const call = (base, path, method = "GET", body) =>
  fetch(`${base}${path}`, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined })
    .then(async (x) => ({ status: x.status, json: await x.json().catch(() => null) }));
const api = (path, method, body) => call(web, path, method, body);
const ctl = (path, method, body) => call(ctlBase, path, method, body);
const setting = (key, value) => api(`/api/settings/${key}`, "PUT", { key, value });
const go = async (path) => {
  await b.send("Page.navigate", { url: `${web}${path}` });
  await b.waitFor(`document.readyState === "complete"`, "load");
  await sleep(800);
};
const btnBy = (pred) => `[...document.querySelectorAll("button")].find(x => ${pred})`;
const byText = (t) => btnBy(`(x.textContent || "").includes(${JSON.stringify(t)})`);
const byTitle = (t) => btnBy(`x.title === ${JSON.stringify(t)}`);
const page = () => b.evaluate(`Number((document.body.innerText.match(/Page (\\d+) \\/ \\d+/) || [])[1] || 0)`);
const metrics = () => b.evaluate(`JSON.stringify(window.__mvNarrationMetrics ? window.__mvNarrationMetrics() : [])`).then(JSON.parse);
const spoken = () => b.evaluate(`JSON.stringify(window.__spoken)`).then(JSON.parse);
const mithiReqs = () => b.evaluate(`JSON.stringify(window.__mithi)`).then(JSON.parse);
const clear = () => b.evaluate(`(window.__spoken.length = 0, window.__mithi.length = 0, window.__audio.max = 0, window.__audio.starts.length = 0, true)`);
const narrationError = () => b.evaluate(`document.querySelector('[data-testid="narration-error"]')?.textContent || ""`);
const setSelect = (sel, value) => b.evaluate(`(() => {
  const el = document.querySelector(${JSON.stringify(sel)});
  const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
  setter.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event("change", { bubbles: true }));
  return true; })()`);
// Stop until the transport shows "Play" (a page change starts its narration
// asynchronously, so one Stop click can come before that narration begins).
const stopIfPlaying = async () => {
  for (let i = 0; i < 25; i++) {
    await sleep(400);
    const st = await b.evaluate(`JSON.stringify({ play: !!${byTitle("Play narration")}, stop: !!${byTitle("Stop narration")} && !${byTitle("Stop narration")}.disabled })`).then(JSON.parse);
    if (st.play && !st.stop) return;
    if (st.stop) await b.click(byTitle("Stop narration"));
  }
};
const toFirstPage = async () => {
  if (await b.evaluate(`!!${byText("Start again from page 1")}`)) { await b.click(byText("Start again from page 1")); await sleep(800); }
  await stopIfPlaying();
  while ((await page()) > 1) { await b.click(byTitle("Previous page/scene")); await sleep(250); }
  await stopIfPlaying();
};
const ms = (x) => `${Math.round(x)}ms`;
const stats = (xs) => xs.length ? `median ${ms([...xs].sort((a, c) => a - c)[Math.floor(xs.length / 2)])}, max ${ms(Math.max(...xs))}` : "n/a";

try {
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 900, deviceScaleFactor: 1, mobile: false });
  await setting("response_language", "en");

  // ===================== 0. Tutorial: Mithi choice must stick =====================
  await setting("tts_engine", "browser");
  await go("/tutorial");
  await b.waitFor(`!!document.querySelector('select[aria-label="Tutorial voice"]')`, "tutorial voice select (Mithi ready)", 30000);
  await r.check("Tutorial + Mithi: the chosen Mithi voice survives voice-list refreshes and plays via Mithi (no browser speech)", async () => {
    await setSelect('select[aria-label="Tutorial voice"]', "mithi");
    await sleep(300);
    // Chrome/Edge publish voices several times; this used to flip the tutorial back to browser speech.
    for (let i = 0; i < 3; i++) { await b.evaluate(`speechSynthesis.dispatchEvent(new Event("voiceschanged"), true)`); await sleep(400); }
    const chosen = await b.evaluate(`document.querySelector('select[aria-label="Tutorial voice"]').value`);
    if (chosen !== "mithi") throw new Error(`engine switched to ${chosen}`);
    await clear();
    await b.click(`document.querySelector('li[data-topic="welcome"] button[aria-label^="Listen"]')`);
    await b.waitFor(`window.__audio.starts.length > 0`, "Mithi audio playing", 90000);
    await b.waitFor(`window.__audio.playing.size === 0 && /✓/.test(document.querySelector('li[data-topic="welcome"]').innerText)`, "topic marked heard (✓)", 120000);
    const browserCalls = await b.evaluate(`window.__spoken.length`);
    const mithiCalls = await b.evaluate(`window.__mithi.length`);
    const err = await b.evaluate(`[...document.querySelectorAll("p.text-red-300")].map(x => x.textContent).join(" ")`);
    if (browserCalls !== 0) throw new Error(`${browserCalls} browser speech calls while Mithi was chosen`);
    if (err) throw new Error(err);
    return `Mithi requests=${mithiCalls}, browser speech calls=0, topic marked heard`;
  });
  await r.check("Tutorial + browser voice: plays to the end without an error", async () => {
    await setSelect('select[aria-label="Tutorial voice"]', "browser");
    await clear();
    await b.click(`document.querySelector('li[data-topic="library"] button[aria-label^="Listen"], li[data-topic]:nth-child(2) button[aria-label^="Listen"]')`);
    await b.waitFor(`window.__spoken.length > 0 && window.__spoken.every(s => s.end || s.error)`, "browser topic finished", 120000);
    const sp = await spoken();
    const errs = sp.filter((s) => s.error);
    const err = await b.evaluate(`[...document.querySelectorAll("p.text-red-300")].map(x => x.textContent).join(" ")`);
    if (errs.length || err) throw new Error(errs.map((x) => x.error).join(",") + " " + err);
    if (sp.some((s) => /[\u{1F300}-\u{1FAFF}→✨]/u.test(s.text))) throw new Error("emoji/arrow sent to the speech engine");
    return `${sp.length} utterances, all ended, no errors`;
  });

  // ===================== 1. Imported manga (OCR text) with Mithi =====================
  await setting("tts_engine", "mithi");
  await setting("mithi_language", "en");
  await setting("mithi_voice", "satvik");
  await go(`/story/${book}`);
  await b.waitFor(`/Page \\d+ \\/ ${TOTAL}/.test(document.body.innerText)`, "story page", 30000);

  await r.check("Mithi: silent until Play, then page 1 (first audio measured from the speak request)", async () => {
    await sleep(1000); // since 22 Dec nothing is spoken before a click
    if (await b.evaluate(`window.__audio.starts.length`)) throw new Error("spoke before any click");
    await b.click(byTitle("Play narration"));
    await b.waitFor(`window.__audio.starts.length > 0`, "first Mithi audio", 60000);
    const first = (await metrics()).find((m) => m.kind === "first-audio" && m.engine === "mithi");
    if (!first) throw new Error("no first-audio metric");
    const err = await narrationError();
    if (err) throw new Error(err);
    return `first audible Mithi speech ${ms(first.ms)} after the request (includes model warm-up on a fresh start)`;
  });

  await r.check("Mithi: one Play → pages 1→6 narrated automatically, in order, no Play per page", async () => {
    await toFirstPage();
    await clear();
    const before = (await metrics()).length;
    await b.evaluate(`window.__clickAt = performance.now()`);
    await b.click(byTitle("Play narration"));
    await b.waitFor(`window.__mithi.some(x => x.page_number === ${TOTAL}) && window.__audio.starts.some(s => s.page === ${TOTAL}) && window.__audio.playing.size === 0`, "page 6 narrated", 180000);
    await sleep(800);
    const reqPages = [...new Set((await mithiReqs()).map((x) => x.page_number))];
    // Page 1 may be prepared before the click (24 Dec); it must be HEARD like the others.
    const heardPages = await b.evaluate(`window.__audio.starts.map(s => s.page).filter((p, i, a) => p !== a[i - 1]).join(",")`);
    if (heardPages !== "1,2,3,4,5,6") throw new Error(`pages heard: ${heardPages}`);
    // The first pages may have their voice from the check before (it is made ahead now); never a hole after that.
    if (!reqPages.length || reqPages.join(",") !== [1, 2, 3, 4, 5, 6].slice(-reqPages.length).join(",")) throw new Error(`pages requested: ${reqPages}`);
    const starts = await b.evaluate(`JSON.stringify(window.__audio.starts.map(s => s.page))`).then(JSON.parse);
    const order = starts.filter((p, i) => p !== starts[i - 1]);
    if (order.join(",") !== "1,2,3,4,5,6") throw new Error(`audible page order: ${order}`);
    const m = (await metrics()).slice(before);
    const first = m.find((x) => x.kind === "first-audio");
    const gaps = m.filter((x) => x.kind === "page-gap").map((x) => x.ms);
    const maxAudio = await b.evaluate(`window.__audio.max`);
    if (maxAudio !== 1) throw new Error(`overlapping audio: ${maxAudio}`);
    const err = await narrationError();
    if (err) throw new Error(err);
    return `Play→first audio ${first ? ms(first.ms) : "?"}; page-to-page silence ${stats(gaps)} (${gaps.length} turns); never overlapping`;
  });

  await r.check("Mithi: pause / resume keeps the page and continues the flow", async () => {
    await toFirstPage();
    await clear();
    await b.click(byTitle("Play narration"));
    await b.waitFor(`window.__audio.playing.size === 1`, "playing", 60000);
    await sleep(500);
    await b.click(byTitle("Pause narration"));
    await sleep(1500);
    const silent = await b.evaluate(`window.__audio.playing.size === 0`);
    const p1 = await page();
    await b.click(byTitle("Resume narration"));
    await b.waitFor(`window.__audio.starts.some(s => s.page === 2)`, "continued to page 2", 60000);
    if (!silent || p1 !== 1) throw new Error(`silent=${silent} page=${p1}`);
    return "silent while paused, resumed, advanced to page 2 by itself";
  });

  await r.check("Mithi: manual page change during narration switches cleanly and auto-advance continues afterwards", async () => {
    await b.waitFor(`window.__audio.playing.size === 1`, "playing", 60000);
    const from = await page();
    await b.evaluate(`window.__audio.max = 0`);
    await b.click(byTitle("Next page/scene"));
    await b.waitFor(`window.__audio.starts.some(s => s.page === ${from + 1})`, "next page audible", 60000);
    await sleep(500);
    const max = await b.evaluate(`window.__audio.max`);
    if (max !== 1) throw new Error(`overlap: ${max}`);
    // After a manual jump the story must keep going by itself.
    await b.waitFor(`window.__audio.starts.some(s => s.page === ${from + 2})`, "auto-advance continues after the jump", 60000);
    return `page ${from} → ${from + 1} (manual), then → ${from + 2} by itself; single audio stream`;
  });

  await r.check("Mithi: stop is immediate; Play restarts the same page", async () => {
    const at = await page();
    await b.click(byTitle("Stop narration"));
    await sleep(600);
    const silent = await b.evaluate(`window.__audio.playing.size === 0`);
    if (!silent) throw new Error("still playing after stop");
    if ((await page()) !== at) throw new Error("page changed on stop");
    await clear();
    await b.click(byTitle("Play narration"));
    await b.waitFor(`window.__audio.starts.some(s => s.page === ${at})`, "replayed", 60000);
    await stopIfPlaying();
    return `stopped on page ${at}, replayed page ${at}`;
  });

  // ===================== 2. AI Story (fake Gemini, 2.5 s per page) =====================
  await setting("tts_engine", "browser");
  await go(`/story/${book}`);
  await b.waitFor(`/Page \\d+ \\/ ${TOTAL}/.test(document.body.innerText)`, "story page", 30000);
  await toFirstPage();

  let aiFirst = 0;
  await r.check("AI Story: narration starts after ONE page is generated (not the whole book)", async () => {
    await clear();
    await b.evaluate(`window.__clickAt = performance.now()`);
    await b.click(byText("✨ AI narrate story"));
    await b.waitFor(`window.__spoken.some(s => s.text.startsWith("Page 1.") && s.start)`, "first AI speech", 60000);
    aiFirst = await b.evaluate(`window.__spoken.find(s => s.text.startsWith("Page 1.")).start - window.__clickAt`);
    const calls = (await ctl("/__e2e/gemini-calls")).json;
    const done = calls.filter((c) => c.ended * 1000 <= Date.now());
    if (calls[0]?.page !== 1) throw new Error(`first call page ${calls[0]?.page}`);
    // 24 Dec: a second group is prepared beside the first; still never more than two requests.
    const id = (c) => c.request ?? c.started;
    const sent = new Set(calls.map(id)).size;
    if (sent > 2 || calls.filter((c) => id(c) === id(calls[0])).some((c) => c.page > 4)) throw new Error(`generated too far ahead: ${sent} requests, ${calls.map((c) => c.page)}`);
    return `click → first audible AI narration ${ms(aiFirst)} (Gemini calls so far: pages ${calls.map((c) => c.page).join(",")})`;
  });

  await r.check("AI Story: pages 2→6 are prepared in the background and narrated automatically, in order", async () => {
    await b.waitFor(`window.__spoken.some(s => s.text.startsWith("Page ${TOTAL}.") && s.end)`, "last page narrated", 180000);
    const sp = await spoken();
    const firstOf = (n) => sp.findIndex((s) => s.text.startsWith(`Page ${n}.`));
    const order = Array.from({ length: TOTAL }, (_, i) => firstOf(i + 1));
    if (order.some((x) => x < 0) || order.some((x, i) => i > 0 && x < order[i - 1])) throw new Error(`order ${order}`);
    if (sp.some((s) => s.error)) throw new Error(`speech error: ${sp.find((s) => s.error).error}`);
    // Silence between pages: end of page n's last utterance → start of page n+1.
    const gaps = [];
    for (let n = 1; n < TOTAL; n++) {
      const lastOfN = sp.filter((s) => s.text.startsWith(`Page ${n}.`) || (s.page === n && !/^Page \d+\./.test(s.text))).pop();
      const firstOfNext = sp[firstOf(n + 1)];
      if (lastOfN?.end && firstOfNext?.start) gaps.push(firstOfNext.start - lastOfN.end);
    }
    const calls = (await ctl("/__e2e/gemini-calls")).json;
    const pages = calls.map((c) => c.page);
    if (pages.join(",") !== "1,2,3,4,5,6") throw new Error(`Gemini calls: ${JSON.stringify(calls.map((c) => [c.page, c.group, c.reread, c.style]))}`);
    // Pages of the first request have it inside that one answer; every later request must bring it.
    if (!calls.filter((c) => c.started > calls[0].started + 0.5).every((c) => c.had_story_so_far)) throw new Error("story-so-far missing for a later page");
    return `every page asked once, in order, in ${new Set(calls.map((c) => c.started)).size} requests, later ones with story-so-far; page-to-page silence ${stats(gaps)}`;
  });

  await r.check("AI Story: OLD behaviour for comparison — one whole-book request before any audio", async () => {
    const t0 = Date.now();
    const res = await ctl(`/api/story/ai/narrate/${book}`, "POST", { lang: "en", start_page: 1, end_page: TOTAL, force: true, style: "calm" });
    const whole = Date.now() - t0;
    if (!res.json?.ok) throw new Error(JSON.stringify(res.json).slice(0, 200));
    const t = res.json.timings;
    return `whole-book generation took ${ms(whole)} before the old UI could speak (now: first audio ${ms(aiFirst)}); backend timings: ocr_clean ${t.ocr_clean_ms}ms, per page ${t.pages.map((p) => p.gemini_ms).join("/")}ms`;
  });

  await r.check("AI Story: slow Gemini → waits on the finished page with a visible notice, continues by itself", async () => {
    await ctl("/__e2e/config", "POST", { delay: 7, group: 1, refuse: [4] });
    await toFirstPage(); // the finished story shows its end view; start again
    await setSelect('select[aria-label="Storytelling style"]', "dramatic"); // new style → nothing cached
    await sleep(500);
    await toFirstPage();
    await clear();
    await b.click(byText("Continue AI story from here"));
    await b.waitFor(`window.__spoken.some(s => s.text.startsWith("Page 1.") && s.end)`, "page 1 spoken", 60000);
    // Two pages are prepared side by side (24 Dec), so the wait may come at page 2 or 3.
    const at = `(() => { for (const id of ["ai-preparing", "narration-stage"]) { const m = (document.querySelector('[data-testid="' + id + '"]')?.textContent ?? "").match(/page ([23])\\b/i); if (m && !window.__spoken.some((s) => s.text.startsWith("Page " + m[1] + "."))) return +m[1]; } return 0; })()`;
    await b.waitFor(`(window.__waitedAt = ${at}) > 0`, "waiting notice", 20000);
    const n = await b.evaluate("window.__waitedAt");
    await b.waitFor(`window.__spoken.some(s => s.text.startsWith("Page ${n}.") && s.start)`, "page spoken after wait", 60000);
    const p = await page();
    if (p !== n) throw new Error(`on page ${p}, waited for ${n}`);
    return `notice for page ${n} shown, then it is spoken without pressing Play`;
  });

  await r.check("AI Story: a failed page stops reading, its raw text is not read unasked, Go on continues, Retry is offered", async () => {
    await ctl("/__e2e/config", "POST", { delay: 1, group: 1, refuse: [4] });
    await b.waitFor(`!!document.querySelector('[data-testid="ai-prepare-error"]')`, "prepare error shown", 90000);
    const msg = await b.evaluate(`document.querySelector('[data-testid="ai-prepare-error"]').textContent`);
    // Owner's rule of 24 Dec: it stops there; nothing else is read by itself.
    await b.waitFor(`!!document.querySelector('[data-testid="skip-missing"]')`, "stopped at page 4", 90000);
    const n = (await spoken()).length; await sleep(4000);
    if ((await page()) !== 4) throw new Error(`on page ${await page()}`);
    if ((await spoken()).length !== n) throw new Error("something was read unasked");
    const retry = await b.evaluate(`!![...document.querySelectorAll("button")].find((x) => x.innerText.includes("Retry"))`);
    if (!retry) throw new Error("Retry is not offered");
    await b.evaluate(`document.querySelector('[data-testid="skip-missing"]').click()`);
    await b.waitFor(`window.__spoken.some(s => s.text.startsWith("Page 5.") && s.start)`, "page 5 is read after Go on", 60000);
    return `message: “${msg.replace("↻ Retry", "").trim()}”; silent until asked, then page 5; Retry offered`;
  });

  await r.check("AI Story: reopening a partly prepared story keeps all pages and continues preparing by itself", async () => {
    await stopIfPlaying();
    await ctl("/__e2e/config", "POST", { delay: 1.5 });
    await toFirstPage();
    await setSelect('select[aria-label="Storytelling style"]', "sad");
    await sleep(500);
    await toFirstPage();
    const sadCalls = async () => (await ctl("/__e2e/gemini-calls")).json.filter((c) => c.style === "sad");
    await b.click(byText("Continue AI story from here"));
    await b.waitFor(`window.__spoken.some(s => s.start)`, "first sad page speaking", 60000);
    await go(`/story/${book}`); // reload mid-story: only page 1 (maybe 2) is saved
    const before = (await sadCalls()).map((c) => c.page);
    await b.waitFor(`/Page [0-9]+ . ${TOTAL}/.test(document.body.innerText)`, "all pages counted after reopen", 30000);
    const t0 = Date.now();
    while (Date.now() - t0 < 30000) {
      const pages = (await sadCalls()).map((c) => c.page);
      if (pages.length > before.length) {
        if (Math.max(...pages) > 4) throw new Error(`prepared too far ahead: ${pages}`);
        await stopIfPlaying();
        return `after reload: "Page x / ${TOTAL}" kept; background preparation resumed without a click (sad-style pages ${before} → ${pages})`;
      }
      await sleep(500);
    }
    throw new Error(`no preparation after reopen (pages ${before})`);
  });

  // ===================== 3. AI Story narrated by Mithi =====================
  await stopIfPlaying();
  await setting("tts_engine", "mithi");
  await ctl("/__e2e/config", "POST", { delay: 2.5 });
  await go(`/story/${book}`);
  await b.waitFor(`document.body.innerText.includes("AI narration")`, "AI source loaded", 30000);
  await r.check("AI Story + Mithi: continuous multi-page narration with the next page prepared ahead", async () => {
    await toFirstPage();
    await clear();
    const before = (await metrics()).length;
    await b.click(byTitle("Play narration"));
    await b.waitFor(`window.__audio.starts.some(s => s.page === 4)`, "reached page 4", 180000);
    await stopIfPlaying();
    const starts = await b.evaluate(`JSON.stringify(window.__audio.starts.map(s => s.page))`).then(JSON.parse);
    const order = starts.filter((p, i) => p !== starts[i - 1]);
    if (order.slice(0, 4).join(",") !== "1,2,3,4") throw new Error(`order ${order}`);
    const m = (await metrics()).slice(before);
    const gaps = m.filter((x) => x.kind === "page-gap").map((x) => x.ms);
    const first = m.find((x) => x.kind === "first-audio");
    const err = await narrationError();
    if (err) throw new Error(err);
    return `Play→first audio ${first ? ms(first.ms) : "?"}; page-to-page silence ${stats(gaps)}`;
  });

  await r.check("no uncaught page errors during the whole session", async () => {
    const errs = b.errors.filter(Boolean);
    if (errs.length) throw new Error(errs.slice(0, 3).join(" | "));
    return "none";
  });
} catch (e) {
  harnessFailed = true;
  console.log(`FAIL  harness — ${e.message}`);
} finally {
  await stopIfPlaying().catch(() => undefined);
  b.close();
}
const anyFailed = r.done();
process.exit(anyFailed || harnessFailed ? 1 : 0);
