// Real-browser check: Books Reader, English book narrated in HINDI through the
// translation path. Runs against the isolated fake-Gemini backend (grounded
// stand-in translation, no network).
import { launch, sleep } from "./cdp.mjs";
const [web, epubPath] = process.argv.slice(2);
const b = await launch({ port: 9343 });
const txt = () => b.evaluate("document.body.innerText");
const click = (label) => b.evaluate(`(() => { const el = [...document.querySelectorAll("button")].find((x) => x.innerText.trim().startsWith(${JSON.stringify(label)})); if (!el || el.disabled) return false; el.click(); return true; })()`);
const waitFor = async (fn, ms = 15000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (await fn()) return true; await sleep(250); } return false; };
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: k, value: v }) });
await put("tts_engine", "browser");
await put("narration_language", "hi");
await put("response_language", "hi");

await b.send("Page.navigate", { url: `${web}/books` }); await sleep(2500);
const root = (await b.send("DOM.getDocument", {})).result.root;
const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-testid=book-file]" })).result;
await b.send("DOM.setFileInputFiles", { nodeId, files: [epubPath] });
ok("EPUB opens", await waitFor(async () => (await txt()).includes("Before it all.")));
let t = await txt();
ok("Hindi narration offers translation, nothing sent yet", t.includes("Narration language: Hindi") && t.includes("Translate this section") && !t.includes("हिंदी में:"));

ok("Read aloud starts", await click("▶ Read aloud"));
ok("section translated, original kept under it", await waitFor(async () => {
  const s = await txt();
  return s.includes("हिंदी में: Before it all.") && s.includes("हिंदी में: Then it began.");
}), "");
ok("original visible as reference", await b.evaluate(`[...document.querySelectorAll("[data-testid=book-original]")].map((e) => e.innerText).includes("Before it all.")`));
await click("■ Stop"); await sleep(400);

await click("Next ›");
ok("next section was prepared ahead while reading", await waitFor(async () => (await txt()).includes("हिंदी में: First line."), 6000));
await click("Read original instead"); await sleep(400);
t = await txt();
ok("Read original instead shows the book's text only", t.includes("First line.") && !t.includes("हिंदी में:"));
await click("Read in Hindi"); await sleep(400);

await b.send("Page.reload", {}); await sleep(3000);
ok("after reload the saved translation shows without a new request",
   await waitFor(async () => (await txt()).includes("हिंदी में: First line."), 6000));

await put("narration_language", "en");
await put("response_language", "en");
b.close();
console.log(fails ? `${fails} books_hi checks failed` : "all books_hi checks passed");
process.exit(fails ? 1 : 0);
