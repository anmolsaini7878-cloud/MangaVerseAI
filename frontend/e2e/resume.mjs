// Real-browser acceptance: "Continue where you left off" (reader + Story Mode,
// backend-history fallback), first-time Story Mode card, Hindi/Hinglish choice.
// Runs against the isolated fake-Gemini backend (no network AI).
import { launch, sleep } from "./cdp.mjs";
const web = `http://127.0.0.1:${process.env.MV_E2E_AI_FRONTEND_PORT || 5183}`;
const b = await launch({ port: 9339 });
const book = process.argv[2];
const J = (u, m = "GET", body) => fetch(u, { method: m, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined }).then((r) => r.json());
const txt = () => b.evaluate("document.body.innerText");
const click = (label) => b.evaluate(`(() => { const el = [...document.querySelectorAll("button")].find((x) => x.innerText.trim().startsWith(${JSON.stringify(label)})); if (!el) return false; el.click(); return true; })()`);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
await J(`${web}/api/settings/tts_engine`, "PUT", { key: "tts_engine", value: "browser" });
await b.send("Page.navigate", { url: `${web}/` }); await sleep(1500);
await b.evaluate(`localStorage.removeItem("mv-last-session"); localStorage.removeItem("mv-story-intro-hidden"); localStorage.removeItem("mv-hindi-variant")`);
// 1. Reader: read to page 3
await b.send("Page.navigate", { url: `${web}/reader/${book}` }); await sleep(2500);
await click("Start from page 1"); await sleep(300);
// The button says "◀ Next" or "Next ▶", by the book's own direction.
for (let i = 0; i < 2; i++) { if (!(await click("◀ Next"))) await click("Next"); await sleep(600); }
await sleep(1500);
const rec = JSON.parse(await b.evaluate(`localStorage.getItem("mv-last-session")`) || "null");
ok("reader saves last session", rec?.mode === "reader" && rec?.page >= 2, JSON.stringify(rec));
// 2. "reopen the browser": home, continue card
await b.send("Page.navigate", { url: `${web}/` }); await sleep(2500);
let t = await txt();
ok("home shows Continue where you left off (reader)", /Continue where you left off/i.test(t) && t.includes(`Reader · page ${rec?.page}`), (t.match(/Continue where you left off[^]*?▶ Continue/i) || [""])[0].replace(/\n/g, " | "));
await click("▶ Continue"); await sleep(3000);
const url1 = await b.evaluate("location.pathname");
t = await txt();
ok("Continue opens the reader at the saved page", url1 === `/reader/${book}` && t.includes(`${rec?.page} / 6`), url1 + " " + (t.match(/[0-9]+ ?\/ ?6/g) || []).slice(0, 3));
// 3. Story Mode: intro card, don't show again
await b.send("Page.navigate", { url: `${web}/story/${book}` }); await sleep(3500);
t = await txt();
ok("first-time Story Mode card shown", t.includes("How Story Mode works") && t.includes("Don't show again"));
await click("Don't show again"); await sleep(300);
// Earlier suites may have finished this story: begin from page 1.
await click("↺ Start again from page 1"); await sleep(800);
for (let i = 0; i < 8 && !(await txt()).includes("Page 1 / 6"); i++) { await click("◀ Prev"); await sleep(500); }
await click("Next"); await sleep(1200); await click("Next"); await sleep(1500);
const srec = JSON.parse(await b.evaluate(`localStorage.getItem("mv-last-session")`) || "null");
// A loaded computer writes later than 1.5 s: the reload comes once the place is written (it must be, within 10 s).
let kept = null; const t0 = Date.now();
while (Date.now() - t0 < 10000 && (kept = (await J(`${web}/api/story/progress/${book}`))?.current_page) !== srec?.page) await sleep(100);
ok("the story place is written", kept === srec?.page, `page ${kept} after ${Date.now() - t0} ms more`);
await b.send("Page.reload", {}); await sleep(3500);
t = await txt();
ok("card stays hidden after reload", !t.includes("Don't show again"));
const hdr = (t.match(/Page [0-9]+ . 6/) || [""])[0];
ok("story reload restores page", srec?.mode === "story" && hdr === `Page ${srec.page} / 6`, JSON.stringify(srec) + " hdr=" + hdr);
await b.evaluate(`[...document.querySelectorAll("button")].find((x) => x.title === "How Story Mode works")?.click()`); await sleep(300);
ok("ⓘ reopens the explanation", (await txt()).includes("How Story Mode works"));
await b.send("Page.navigate", { url: `${web}/` }); await sleep(2500);
t = await txt();
ok("home Continue points to Story Mode page", t.includes(`Story Mode · page ${srec?.page}`));
await click("▶ Continue");
// The page it OPENS at: in Auto mode a page is read (or, without text, left
// after 2.5 s) and the story goes on, so a fixed pause could see the next one.
await b.waitFor(`/Page [0-9]+ . [0-9]+/.test(document.body.innerText)`, "story page", 15000).catch(() => 0);
t = await txt();
ok("Continue opens Story Mode at that page", (await b.evaluate("location.pathname")) === `/story/${book}` && t.includes(`Page ${srec?.page} / 6`),
  `${await b.evaluate("location.pathname")} ${(t.match(/Page [0-9]+ . [0-9]+|End of story/) || ["no page shown: " + t.replace(/\s+/g, " ").slice(-300)])[0]}`);
// 4. Fallback: browser storage lost -> backend reading history
await b.evaluate(`localStorage.removeItem("mv-last-session")`);
await b.send("Page.navigate", { url: `${web}/` }); await sleep(2500);
t = await txt();
ok("fallback to backend reading history is labelled honestly", t.includes("last saved reading page"), (t.match(/(Reader|Story Mode) · page [^\n]*/) || [""])[0]);
// 5. Hindi variant reaches the AI backend
await b.evaluate(`localStorage.setItem("mv-hindi-variant", "hindi")`);
const g = await b.evaluate(`import("/src/services/storyApi.ts").then((m) => m.generateAiNarration(${JSON.stringify(book)}, { lang: "hi", startPage: 1, endPage: 1 })).then((r) => JSON.stringify({ ok: r.ok, n: r.count }))`, true);
const hindi = await J(`${process.argv[3] || `http://127.0.0.1:${process.env.MV_E2E_AI_BACKEND_PORT || 8013}`}/api/story/ai/narration/${book}?lang=hindi`);
const hing = await J(`${process.argv[3] || `http://127.0.0.1:${process.env.MV_E2E_AI_BACKEND_PORT || 8013}`}/api/story/ai/narration/${book}?lang=hi`);
ok("Hindi choice stored separately from Hinglish", (hindi.segments || []).length >= 1, `gen=${g} hindi=${(hindi.segments || []).length} hi=${(hing.segments || []).length}`);
console.log("errors", JSON.stringify(b.errors));
b.close(); console.log(fails ? `${fails} failed` : "all resume checks passed"); process.exit(fails ? 1 : 0);
