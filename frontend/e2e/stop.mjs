// Story Mode: Stop ends the playback session (23 Dec: pressed while a page was
// spoken, it only silenced the voice; the next pages were still asked for).
// node e2e/stop.mjs <web> <api> <debug port> <book>x11   (stand-in Gemini, real request queue)
import { launch, sleep } from "./cdp.mjs";
const [web, api, port, ...books] = process.argv.slice(2);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name} — ${typeof info === "string" ? info : JSON.stringify(info)}`); };
const J = (u, m = "GET", body) => fetch((u.startsWith("/__e2e") ? api : web) + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
const gemini = async (book) => (await J("/__e2e/gemini-calls")).filter((c) => c.book === book);
const pages = (calls) => calls.map((c) => c.page);
const answered = (calls) => pages(calls.filter((c) => !c.failed));
const plan = (o) => J("/__e2e/config", "POST", { delay: 0.5, fail_once: [], real_gate: true, one_slot: false, group: 1, ...o });
await J("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });

// A silent voice: speaks for `ms`, and every start and end is written down.
const VOICE = (ms) => `localStorage.setItem("mangaverse.onboarding.done","1");localStorage.setItem("mv-story-intro-hidden","1");
(() => { const v = [{ name: "Test English", lang: "en-US", voiceURI: "t", localService: true, default: true }]; let cur = null, tm = null, left = 0, t0 = 0; window.__said = []; window.__heard = [];
const end = () => { const u = cur; cur = null; s.speaking = false; window.__ended?.(); u?.onend?.({ type: "end", utterance: u }); };
const s = { speaking: false, pending: false, paused: false, onvoiceschanged: null, getVoices: () => v, addEventListener() {}, removeEventListener() {},
  speak(u) { cur = u; s.speaking = true; s.paused = false; __said.push(+((u.text || "").match(/Page (\\d+)/) || [])[1] || 0); left = ${ms}; t0 = Date.now(); setTimeout(() => cur === u && !s.paused && __heard.push(__said.at(-1)), window.__lag ?? 10); setTimeout(() => u.onstart?.({ type: "start", utterance: u }), window.__lag ?? 10); tm = setTimeout(end, left); },
  cancel() { clearTimeout(tm); const u = cur; cur = null; s.speaking = false; s.paused = false; u?.onerror?.({ type: "error", error: "canceled", utterance: u }); },
  pause() { if (cur && !s.paused) { s.paused = true; clearTimeout(tm); left -= Date.now() - t0; } },
  resume() { if (s.paused) { s.paused = false; t0 = Date.now(); tm = setTimeout(end, left); } } };
Object.defineProperty(window, "speechSynthesis", { value: s, configurable: true });
window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; this.rate = this.pitch = this.volume = 1; this.lang = ""; this.voice = null; } addEventListener(n, f) { this["on" + n] = f; } removeEventListener() {} }; })();`;

async function windowOn(p) {
  const b = await launch({ port: p }); let voice = null;
  const w = { b, ev: b.evaluate,
    async open(book, ms) { if (voice) await b.send("Page.removeScriptToEvaluateOnNewDocument", { identifier: voice });
      voice = (await b.send("Page.addScriptToEvaluateOnNewDocument", { source: VOICE(ms) })).result.identifier;
      await b.send("Page.navigate", { url: `${web}/story/${book}` }); await sleep(400);
      await b.waitFor(`[...document.querySelectorAll("button")].some((x) => /AI narrate story|▶ (Play|Continue)/.test(x.innerText))`, "story page"); await sleep(700); },
    press: (t) => b.evaluate(`(() => { const x = [...document.querySelectorAll("button")].find((e) => !e.disabled && e.offsetParent && e.innerText.trim().includes(${JSON.stringify(t)})); if (!x) return null; x.click(); return x.innerText.trim(); })()`),
    said: () => b.evaluate("window.__said.slice()"), sound: () => b.evaluate("speechSynthesis.speaking && !speechSynthesis.paused"),
    text: () => b.evaluate("document.body.innerText"),
    until: (x, what, ms = 25000) => b.waitFor(x, what, ms),
    speaks: (n) => b.waitFor(`window.__said.includes(${n}) && speechSynthesis.speaking`, `page ${n} spoken`, 25000) };
  return w;
}
const saved = async (book) => (await J(`/api/story/progress/${book}`))?.current_page;
const prepared = async (book) => { const n = await J(`/api/story/ai/narration/${book}?lang=en`); return n.segments.map((s) => s.page_number); };
const twice = (l) => l.filter((x, i) => l.indexOf(x) !== i);
const w = await windowOn(+port), b = w.b;

try {
  if (!process.env.MV_STOP_TURN_ONLY) {
  // 1. Stop while a page is spoken; the next page's request is on its way.
  let book = books[0]; await plan({ delay: 1.5 }); await w.open(book, 20000);
  await w.press("AI narrate story"); await w.speaks(1);
  for (let i = 0; i < 40 && !(await J("/__e2e/started")).some((x) => x.book === book && x.page === 2); i++) await sleep(100);
  const before = await J("/__e2e/started");
  await w.press("⏹ Stop"); await sleep(150);
  ok("speech: silent at once", !(await w.sound()));
  await sleep(6000);
  let calls = await gemini(book);
  ok("speech: no request after Stop", (await J("/__e2e/started")).filter((x) => x.book === book).length === before.filter((x) => x.book === book).length && !pages(calls).includes(3), pages(calls));
  ok("speech: the answer on its way is kept", (await prepared(book)).join() === "1,2", await prepared(book));
  ok("speech: nothing starts to speak, place kept", (await w.said()).join() === "1" && !(await w.sound()) && (await w.text()).includes("Page 1 / 6"), await w.said());
  ok("speech: nothing says that a page is being prepared", !/Preparing page|asked again/.test(await w.text()));
  ok("speech: the button is Play again", !!(await w.press("▶ Play")));
  await w.until("window.__said.length > 1 && speechSynthesis.speaking", "speaks again");
  await sleep(6000);
  calls = await gemini(book);
  ok("play again: same page, preparation goes on", (await w.said()).join() === "1,1" && pages(calls).includes(3), { said: await w.said(), asked: pages(calls) });
  ok("play again: no page asked twice", !twice(pages(calls)).length, pages(calls));

  // 1b. The same with several pages in one request: what is on its way is kept, nothing new is sent.
  if (books[8]) {
    book = books[8]; await plan({ delay: 1.5, group: 0 }); await w.open(book, 20000);
    // The app reads the pages when the story is opened; a page not read yet goes with the next request (31 Dec).
    for (const p of [1, 2, 3, 4]) for (let i = 0; i < 60 && (await fetch(`${web}/api/library/${book}/pages/${p}/ocr`)).status !== 200; i++) await sleep(200);
    await w.press("AI narrate story"); await w.speaks(1); await sleep(400);
    await w.press("⏹ Stop"); await sleep(200);
    const sent = (await J("/__e2e/started")).filter((x) => x.book === book);
    await sleep(6000);
    const later = (await J("/__e2e/started")).filter((x) => x.book === book);
    ok("group: several pages came with the first request", sent.length > 1 && sent[0].with > 1, sent.map((x) => `${x.page}/${x.with}`));
    ok("group: no request after Stop", later.length === sent.length, later.map((x) => x.page));
    ok("group: every page of it is kept", (await prepared(book)).join() === sent.map((x) => x.page).join(), await prepared(book));
    ok("group: silent, place kept", (await w.said()).join() === "1" && !(await w.sound()), await w.said());
  }

  // 2. Stop while narration waits for Gemini, then Continue to the end.
  book = books[1]; await plan({ delay: 3 }); await w.open(book, 700);
  await w.press("AI narrate story"); await w.speaks(1);
  await w.until(`document.body.innerText.includes("Narration continues with page 2")`, "waits for page 2");
  for (let i = 0; i < 60 && !(await J("/__e2e/started")).some((x) => x.book === book && x.page === 2); i++) await sleep(50); // on its way
  await w.press("⏹ Stop"); await sleep(7000);
  calls = await gemini(book);
  ok("waiting: only the page on its way was asked", pages(calls).join() === "1,2", pages(calls));
  ok("waiting: it does not start to speak", (await w.said()).join() === "1");
  await plan({ delay: 0.4 }); await w.press("▶ Continue");
  await w.until(`document.body.innerText.includes("End of story")`, "end of the story", 40000);
  calls = await gemini(book);
  ok("continue: every page once, in order", (await w.said()).join() === "1,2,3,4,5,6", await w.said());
  ok("continue: every page asked once", pages(calls).join() === "1,2,3,4,5,6", pages(calls));

  // 3. Gemini fails after Stop: not asked again, and no notice says it would be.
  book = books[2]; await plan({ delay: 1.5, fail_once: [2] }); await w.open(book, 20000);
  await w.press("AI narrate story"); await w.speaks(1);
  for (let i = 0; i < 40 && !(await J("/__e2e/started")).some((x) => x.book === book && x.page === 2); i++) await sleep(100);
  await w.press("⏹ Stop"); await sleep(8000);
  calls = await gemini(book);
  ok("failure after Stop: not repeated", pages(calls).filter((p) => p === 2).length === 1 && !pages(calls).includes(3), pages(calls));
  ok("failure after Stop: no 'asked again by itself'", !(await w.text()).includes("asked again"));
  await w.press("Next"); await w.speaks(2);
  ok("Next after Stop: the page is asked for and read", (await saved(book)) === 2, { place: await saved(book) });

  // 3b. Stop on a page still being prepared, which Gemini then refuses: the
  //     page must not start to speak by itself, and Continue goes on.
  book = books[7]; await plan({ delay: 3, fail_once: [2], fail_code: "content_blocked" }); await w.open(book, 20000);
  await w.press("AI narrate story"); await w.speaks(1); await w.press("Next");
  for (let i = 0; i < 60 && !(await J("/__e2e/started")).some((x) => x.book === book && x.page === 2); i++) await sleep(100); // on its way
  await w.press("⏹ Stop"); await sleep(6000);
  calls = await gemini(book);
  ok("refused after Stop: nothing spoken, nothing more asked", (await w.said()).join() === "1" && pages(calls).join() === "1,2" && !(await w.sound()), { said: await w.said(), asked: pages(calls) });
  await plan({ delay: 0.4 }); await w.press("▶ Continue"); await w.speaks(3);
  ok("...Continue goes on", !twice(answered(await gemini(book))).length, await w.said());

  // 4. Pause and Continue are unchanged: preparation goes on during a paused
  //    page (as before); a pause while waiting keeps the page silent.
  book = books[3]; await plan({ delay: 0.8 }); await w.open(book, 4000);
  await w.press("AI narrate story"); await w.speaks(1); 
  let pressed = null; // the button is drawn a moment after the first sound
  for (let i = 0; i < 15 && !pressed; i++) { pressed = await w.press("⏸ Pause"); if (!pressed) await sleep(100); }
  await sleep(4500);
  for (let i = 0; i < 50 && !(await prepared(book)).includes(3); i++) await sleep(200); // a loaded computer needs longer; the page stays paused
  ok("pause: silent, page 1 kept, next pages prepared", !(await w.sound()) && (await w.said()).join() === "1" && (await prepared(book)).includes(3), { pressed, sound: await w.sound(), said: await w.said(), prepared: await prepared(book), buttons: await w.ev(`[...document.querySelectorAll("button")].map((x) => x.innerText.trim()).filter((x) => /Pause|Resume|Stop|Play|Continue/.test(x)).join("|")`) });
  await w.press("▶ Resume"); await w.speaks(2);
  ok("resume: goes on, nothing said twice", (await w.said()).join() === "1,2", await w.said());
  ok("resume: place saved", (await saved(book)) === 2);
  await w.press("⏹ Stop");

  // 5. A queued request (not sent yet) is dropped; another window reading the
  //    same book, and one with another book, are not disturbed.
  const v = await windowOn(+port + 1);
  try {
    const [mine, other] = [books[4], books[5]];
    await plan({ delay: 0.3 }); await w.open(mine, 25000); await w.press("AI narrate story"); await w.speaks(1);
    await w.press("⏹ Stop"); await sleep(1500);
    const had = pages(await gemini(mine)); // page 1, perhaps 2
    await plan({ delay: 5, one_slot: true }); await v.open(other, 700);
    await v.press("AI narrate story"); // its request holds the only slot (its pages are read locally first)
    for (let i = 0; i < 100 && !(await J("/__e2e/gate")).sending.some((x) => x?.includes(other)); i++) await sleep(100);
    await w.press("▶ Play"); await sleep(1200);           // asks for its next page: queued
    const queued = (await J("/__e2e/gate")).queued.length;
    await w.press("⏹ Stop"); await plan({ delay: 0.4, one_slot: true });
    await v.until(`window.__said.includes(4)`, "the other window goes on", 40000);
    ok("queued: really was in the queue", queued >= 1, `${queued} queued`);
    ok("queued: never sent", pages(await gemini(mine)).join() === had.join(), { before: had, after: pages(await gemini(mine)) });
    ok("other window: goes on, no page twice", !twice(await v.said()).length && !twice(answered(await gemini(other))).length, await v.said());
    await v.press("⏹ Stop");

    const both = books[6]; await plan({ delay: 1.5 });
    await w.open(both, 1500); await v.open(both, 1500);
    await w.press("AI narrate story"); await v.press("AI narrate story");
    await w.speaks(1); await w.press("⏹ Stop"); const mineSaid = (await w.said()).length;
    await v.until(`document.body.innerText.includes("End of story")`, "the same book in the other window", 45000);
    ok("same book in two windows: the other one reads to the end", (await v.said()).join() === "1,2,3,4,5,6", await v.said());
    ok("same book: the stopped one stays silent", (await w.said()).length === mineSaid && !(await w.sound()));
    ok("same book: no page asked twice", !twice(answered(await gemini(both))).length, pages(await gemini(both)));
    ok("no page errors in the other window", !v.b.errors.length, v.b.errors.slice(0, 2));
  } finally { v.b.close(); }
  }

  const heard = () => w.ev("window.__heard.slice()"); // what sounded: a voice held back before its first sound is not in it
  // 6. The button pressed just as a page has ended (29 Dec: it said "Play" or
  // "Preparing…" for a moment, and a Pause pressed then was lost or became Stop).
  if (books[9]) {
    await plan({ delay: 0.1 }); await w.open(books[9], 60000); // all pages prepared while page 1 is spoken
    const BUTTON = `[...document.querySelectorAll("main button")].find((x) => /^(▶ (Play|Resume|Continue)|⏸ Pause|Preparing…)$/.test(x.innerText.trim()))`;
    await w.press("AI narrate story"); await w.speaks(1);
    for (let i = 0; i < 600 && (await prepared(books[9])).length < 3; i++) await sleep(100); // (the first OCR of a run takes long)
    await w.press("⏹ Stop"); await w.open(books[9], 900); await w.press("▶ Play"); await w.speaks(1);
    for (const [page, after, lag] of [[2, 0, 200], [3, 0, 10], [4, 60, 200], [5, 150, 400]]) {
      await w.ev(`window.__lag = ${lag}; window.__hit = null; window.__ended = () => { window.__ended = null; setTimeout(() => { const x = ${BUTTON}; window.__hit = x?.innerText.trim() ?? "none"; x?.click(); }, ${after}); }`);
      await w.until("window.__hit !== null", "the press"); await sleep(1800);
      const n = (await heard()).length;
      ok(`page turn +${after} ms: it was Pause, and nothing is heard`, (await w.ev("window.__hit")) === "⏸ Pause" && !(await w.sound()), { button: await w.ev("window.__hit"), now: await w.ev(`${BUTTON}?.innerText`) });
      ok(`page turn +${after} ms: the page beyond is not begun`, new RegExp(`Page (${page - 1}|${page}) / 6`).test(await w.text()) && n <= page, await heard());
      const t0 = Date.now(); const go = (await w.press("▶ Resume")) ?? (await w.press("▶ Continue"));
      for (let i = 0; i < 200 && !((await heard()).at(-1) === page && await w.sound()); i++) await sleep(25);
      ok(`page turn +${after} ms: goes on with the next page, once`, !!go && (await w.sound()) && (await heard()).join() === [1, 2, 3, 4, 5, 6].slice(0, page).join(), { go, ms: Date.now() - t0, heard: await heard() });
    }
    await w.ev("window.__lag = 10");
    await w.until(`document.body.innerText.includes("End of story")`, "the end", 30000);
    ok("page turn: every page read once, in order", (await heard()).join() === "1,2,3,4,5,6", await heard());
  }
  // 7. The same where the story had to wait for the page first.
  if (books[10]) {
    await plan({ delay: 2.5 }); await w.open(books[10], 900); await w.ev("window.__lag = 300");
    await w.ev(`(() => { window.__labels = []; const look = () => { const x = [...document.querySelectorAll("main button")].find((e) => /^(▶ (Play|Resume|Continue)|⏸ Pause|Preparing…)$/.test(e.innerText.trim())); const t = x?.innerText.trim(); if (window.__heard.length && t && __labels.at(-1) !== t) __labels.push(t); }; new MutationObserver(look).observe(document.body, { subtree: true, childList: true, characterData: true }); })()`);
    await w.press("AI narrate story");
    await w.until(`document.body.innerText.includes("End of story")`, "the end after waits", 90000);
    ok("waited pages: every page read once, in order", (await heard()).join() === "1,2,3,4,5,6", await heard());
    const seen = await w.ev("window.__labels.slice()");
    ok("waited pages: the button stays Pause from the first word to the end", seen.join() === "⏸ Pause" || (seen[0] === "⏸ Pause" && seen.length === 2 && seen[1] === "▶ Play"), seen);
  }
  ok("no page errors", !b.errors.length, b.errors.slice(0, 2));
} catch (e) { ok("the suite ran to its end", false, `${e.message}\n${(await w.text().catch(() => "")).slice(0, 600)}`); }
b.close();
console.log(fails ? `${fails} FAILED` : "all stop checks passed");
process.exit(fails ? 1 : 0);
