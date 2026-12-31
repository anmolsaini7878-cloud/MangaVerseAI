// Real-browser check: a picture or a text that cannot be loaded is said, can be
// tried again, and is never shown as "still loading" or as "nothing there"; a
// story opens at the page it was left on (29 Dec 2026). Story Mode, OCR page,
// Magic Copy-Paste, Books. Stand-in Gemini, no network.
import { deflateSync } from "node:zlib";
import { launch, sleep } from "./cdp.mjs";
const [web, book, api, port = "9397"] = process.argv.slice(2);
const b = await launch({ port: Number(port) });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + (cond ? "" : info)); };
const until = async (js, ms = 20000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (await b.evaluate(js).catch(() => false)) return true; await sleep(100); } return false; };
const J = { "Content-Type": "application/json" };
const block = (...urls) => b.send("Network.setBlockedURLs", { urls });
const open = async (path) => { await b.send("Page.navigate", { url: "about:blank" }); await b.send("Page.navigate", { url: web + path }); };
const main = () => b.evaluate(`document.querySelector("main")?.innerText ?? ""`);
await b.send("Network.enable"); await b.send("Network.setCacheDisabled", { cacheDisabled: true });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1")` });
await fetch(`${web}/api/onboarding`, { method: "PUT", headers: J, body: JSON.stringify({ skipped: true }) }).then((r) => r.text());
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: J, body: JSON.stringify({ key: k, value: v }) }).then((r) => r.text());
await put("tts_engine", "browser"); await put("narration_language", "en"); await put("response_language", "en");
const PIC = "main img[alt^='Page ']";
const drawn = (sel) => `(()=>{const i=document.querySelector(${JSON.stringify(sel)});return !!i&&i.complete&&i.naturalWidth>0&&i.getBoundingClientRect().height>20})()`;

// ---- Story Mode
await block("*/pages/*/image*");
await open(`/story/${book}`);
ok("story: a picture that cannot be loaded is said", await until(`!!document.querySelector("[data-testid=story-picture-failed]")`), await main());
await block();
await b.evaluate(`document.querySelector("[data-testid=story-picture-failed] button")?.click()`);
ok("story: Try again brings the picture", await until(drawn(PIC)));
ok("story: nothing stays over the loaded picture", await until(`document.querySelector("${PIC}").parentElement.children.length===1`, 3000));

// A picture that is in the browser's cache already: its load event comes before
// anything that is put back "after the page turn" (28 Dec: the loader then
// stayed over a page that was there, for as long as the page was shown).
await b.send("Network.setCacheDisabled", { cacheDisabled: false });
await b.evaluate(`(async()=>{window.__keep=[];for(let p=1;p<=6;p++){const i=new Image();i.src="/api/library/${book}/pages/"+p+"/image";window.__keep.push(i);await i.decode().catch(()=>0)}
  window.__cover={};setInterval(()=>{const i=document.querySelector("${PIC}");if(!i||!i.complete||!i.naturalWidth)return;const c=(window.__cover[i.alt]??=[0,0]);c[0]++;if(i.parentElement.children.length>1)c[1]++},50)})()`);
// Turned by narration: with a click the page is drawn differently and nothing is seen.
await b.evaluate(`speechSynthesis.speak=(u)=>{setTimeout(()=>u.onstart&&u.onstart(),0);setTimeout(()=>u.onend&&u.onend(new Event("end")),900)}`);
await b.evaluate(`[...document.querySelectorAll("main button")].find((x)=>x.innerText.trim()==="▶ Play")?.click()`);
await until(`Object.keys(window.__cover).length>=6&&window.__cover["Page 6"][0]>8`, 40000);
const cover = await b.evaluate("window.__cover");
ok("story: no loader stays over a picture that is there", Object.keys(cover).length >= 5 && Object.values(cover).every(([n, over]) => over <= 3 && n > 5), JSON.stringify(cover));
await b.send("Network.setCacheDisabled", { cacheDisabled: true });

// ---- Story Mode: the place on a page the AI story has not reached
const calls = async () => (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).length;
const made = await (await fetch(`${web}/api/story/ai/narrate/${book}`, { method: "POST", headers: J, body: JSON.stringify({ start_page: 1, end_page: 1, lang: "en" }) })).json();
const have = (await (await fetch(`${web}/api/story/ai/narration/${book}?lang=en`)).json());
const told = (Array.isArray(have) ? have : have.segments ?? have.pages ?? []).map((x) => x.page_number);
ok("place: the first page has AI narration, page 5 has none", told.includes(1) && !told.includes(5), JSON.stringify([told, made]).slice(0, 300));
await fetch(`${web}/api/story/progress/${book}`, { method: "POST", headers: J, body: JSON.stringify({ manga_id: book, chapter_id: null, current_segment: 0, current_page: 5, total_segments: 1, completed: false, last_segment_at: null, client_ts: Date.now() }) }).then((r) => r.text());
const before = await calls();
await open(`/story/${book}`); await until(drawn(PIC)); await sleep(2500);
ok("place: the story opens at the saved page, not at the last narrated one before it", (await b.evaluate(`document.querySelector("${PIC}")?.alt`)) === "Page 5", await b.evaluate(`document.querySelector("${PIC}")?.alt`));
ok("place: opening it asks Gemini nothing", (await calls()) === before, `${before} -> ${await calls()}`);
await b.evaluate(`window.__spoken=[];speechSynthesis.speak=(u)=>{window.__spoken.push(u.text);setTimeout(()=>u.onstart&&u.onstart(),0);setTimeout(()=>u.onend&&u.onend(new Event("end")),60000)}`);
await b.evaluate(`[...document.querySelectorAll("main button")].find((x)=>/^▶ (Continue|Play)$/.test(x.innerText.trim()))?.click()`);
ok("place: Continue reads that page", await until("window.__spoken.length>0", 30000) && (await b.evaluate(`document.querySelector("${PIC}")?.alt`)) === "Page 5", await main());
await b.evaluate(`document.querySelector("[data-testid=story-stop]")?.click()`);

// ---- OCR page: a fault is not "no text here"
await fetch(`${web}/api/library/${book}/pages/1/ocr`, { method: "POST" }).then((r) => r.text());
await block("*/pages/1/ocr");
await open(`/ocr/${book}/1`);
ok("ocr: a fault while loading is said as one", await until(`!!document.querySelector("[data-testid=ocr-load-error]")`), await main());
ok("ocr: and not offered as an unread page", !/Run OCR on page/.test(await main()));
await block();
await b.evaluate(`[...document.querySelectorAll("[data-testid=ocr-load-error] button")].find((x)=>/Try again/.test(x.innerText))?.click()`);
ok("ocr: Try again brings the saved text", await until(`!!document.querySelector("main textarea")?.value.trim()`), await main());
await block("*/pages/1/image*");
await open(`/ocr/${book}/1`);
ok("ocr: a picture that cannot be loaded is said", await until(`/could not be loaded. Its text is still here/.test(document.querySelector("main")?.innerText??"")`), await main());
await block();
await open(`/ocr/${book}/6`);
ok("ocr: an unread page still offers Run OCR (or shows its text)", await until(`/Run OCR on page|Re-OCR/.test(document.querySelector("main")?.innerText??"")`), await main());

// ---- Magic Copy-Paste
const crcT = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (x) => { let c = 0xffffffff; for (const v of x) c = crcT[(c ^ v) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
const chunk = (t, d) => { const n = Buffer.alloc(4), c = Buffer.alloc(4), td = Buffer.concat([Buffer.from(t), d]); n.writeUInt32BE(d.length); c.writeUInt32BE(crc(td)); return Buffer.concat([n, td, c]); };
const ih = Buffer.alloc(13); ih.writeUInt32BE(480, 0); ih.writeUInt32BE(680, 4); ih[8] = 8;
const raw = Buffer.alloc(481 * 680); for (let y = 0; y < 680; y++) for (let x = 0; x < 480; x++) raw[y * 481 + 1 + x] = 40 + ((Math.floor(x / 60) * 37 + Math.floor(y / 60) * 53) % 200);
const png = Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ih), chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]);
const sid = (await (await fetch(`${web}/api/magic/sessions`, { method: "POST", headers: J, body: JSON.stringify({ title: "Broken picture" }) })).json()).id;
const f = new FormData();
f.append("manifest", JSON.stringify({ title: "Broken picture", file_count: 1, language: "en", part: { final: true },
  blocks: [{ kind: "text", text: "The lamp went out before the letter was finished." }, { kind: "image", file: 0, name: "a.png", url: "https://pictures.invalid/a.png" }] }));
f.append("file_index", "[0]");
f.append("files", new Blob([png], { type: "image/png" }), "a.png");
const cap = await fetch(`${web}/api/magic/sessions/${sid}/capture`, { method: "POST", body: f }); const capText = await cap.text();
ok("magic: the test chapter was captured", cap.ok, capText.slice(0, 300));
await block("*/images/*");
await open(`/magic-paste/${sid}`);
ok("magic: a picture that cannot be loaded is said", await until(`!!document.querySelector("[data-testid=magic-picture-failed]")`), await main());
await block();
await b.evaluate(`document.querySelector("[data-testid=magic-picture-failed] button")?.click()`);
ok("magic: Try again brings the picture", await until(`(()=>{const i=document.querySelector("main img[data-unit]");return !!i&&i.complete&&i.naturalWidth>0})()`), await main());

// ---- Books
await open(`/books/${"0".repeat(32)}`);
ok("books: a book that is not there is not Loading…", await until(`/Book not opened/.test(document.body.innerText)`) && !/Loading…/.test(await main()), await main());
b.close();
console.log(fails ? `${fails} FAILED` : "ALL PASS"); process.exit(fails ? 1 : 0);
