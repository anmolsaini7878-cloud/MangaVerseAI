// Real-browser check: nobody sets OCR languages (27 Dec, backend/page_language.py).
//  - one file with a Japanese, an English and a Korean page: "Run OCR" reads each
//    in its own language, with Settings as a new installation has them;
//  - reading the pages again after a reload uses the saved readings;
//  - Settings say "Automatic" and which models are installed;
//  - Re-run OCR in the library does not ask for a language to be added;
//  - Magic Copy-Paste reads every picture automatically unless a language is chosen.
import { launch, sleep } from "./cdp.mjs";
const [web, mixedCbz] = process.argv.slice(2);
const b = await launch({ port: 9371 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const txt = () => b.evaluate("document.body.innerText");
const waitFor = async (fn, ms = 60000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* navigating */ } await sleep(250); } return false; };
const press = (label) => b.evaluate(`(() => { const x = [...document.querySelectorAll("button")].find((e) => e.innerText.trim() === ${JSON.stringify(label)} && !e.disabled); x?.click(); return !!x; })()`);
await fetch(`${web}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });

const { readFile } = await import("node:fs/promises");
const fd = new FormData();
fd.append("files", new Blob([await readFile(mixedCbz)]), "scans.cbz");
const id = (await (await fetch(`${web}/api/import?allow_duplicate=true`, { method: "POST", body: fd })).json()).id;
const saved = async (n) => (await fetch(`${web}/api/library/${id}/pages/${n}/ocr`)).json();

for (const [n, model, letters, name] of [[1, "jpn", /[ぁ-ん]/, "Japanese"], [2, "eng", /help/i, "English"], [3, "kor", /[가-힣]/, "Korean"]]) {
  await b.send("Page.navigate", { url: `${web}/ocr/${id}/${n}` });
  await waitFor(async () => (await txt()).includes("Run OCR on page"));
  await press("Run OCR on page");
  ok(`page ${n} is read as ${name}`, await waitFor(async () => (await txt()).split("\n").some((l) => l.trim().endsWith(`· ${model}`))), JSON.stringify((await saved(n)).lang));
  const s = await saved(n);
  ok(`page ${n}: the text is ${name}`, s.lang === model && letters.test(s.text), JSON.stringify(s.text.slice(0, 50)));
  await b.send("Page.navigate", { url: `${web}/ocr/${id}/${n}` });
  ok(`page ${n}: the page says what it is written in`, await waitFor(async () => (await txt()).includes(`Page language: ${name} (from the lettering on this page)`)));
}

// Text corrected by hand is never replaced without asking (28 Dec: "Re-OCR" did).
await fetch(`${web}/api/library/${id}/pages/2/ocr/correct`, { method: "POST", headers: { "Content-Type": "application/json", Origin: web }, body: JSON.stringify({ corrected_text: "My own words." }) });
const refused = await fetch(`${web}/api/library/${id}/pages/2/ocr?force=true`, { method: "POST", headers: { Origin: web } });
ok("re-reading a corrected page is refused", refused.status === 409 && (await saved(2)).text === "My own words.", String(refused.status));
await b.send("Page.navigate", { url: `${web}/ocr/${id}/2` });
await waitFor(async () => (await txt()).includes("Re-OCR"));
await press("Re-OCR");
ok("Re-OCR asks first", await waitFor(async () => /replaces the text you corrected by hand/.test(await txt()), 5000));
await press("Keep my text");
ok("kept: the corrected text is still there", !(await b.evaluate(`!!document.querySelector("[data-testid=ocr-replace]")`)) && (await saved(2)).text === "My own words.");
await press("Re-OCR");
await waitFor(async () => /replaces the text/.test(await txt()), 5000);
await press("Read again and replace it");
ok("replaced only when asked to", await waitFor(async () => /help/i.test((await saved(2)).text)));

await b.send("Page.navigate", { url: `${web}/settings` });
ok("Settings: OCR language is Automatic", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=settings-ocr-language]")?.value`)) === "auto"));
ok("Settings: the old value was not rewritten", (await (await fetch(`${web}/api/settings`)).json()).ocr_language === "eng+hin");
ok("Settings list the installed models", await waitFor(async () => /Installed: English, Hindi, Japanese, Korean/.test(await txt())));
await b.evaluate(`(() => { const s = document.querySelector("[data-testid=settings-ocr-language]"); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(s, "kor"); s.dispatchEvent(new Event("change", { bubbles: true })); })()`);
ok("a language can still be chosen", await waitFor(async () => (await (await fetch(`${web}/api/settings`)).json()).ocr_language === "kor"));
await waitFor(async () => !(await b.evaluate(`document.querySelector("[data-testid=settings-ocr-language]").disabled`)));
await b.evaluate(`(() => { const s = document.querySelector("[data-testid=settings-ocr-language]"); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(s, "auto"); s.dispatchEvent(new Event("change", { bubbles: true })); })()`);
ok("and automatic chosen again", await waitFor(async () => (await (await fetch(`${web}/api/settings`)).json()).ocr_language === "auto"));

await b.send("Page.navigate", { url: `${web}/library` });
ok("library shows Re-run OCR", await waitFor(async () => (await txt()).includes("Re-run OCR")));
await sleep(1500);
ok("no warning to add a language", !(await b.evaluate(`!!document.querySelector("[data-testid=ocr-rerun-lang-warning]")`)) && !/installed but not selected/.test(await txt()));

const sid = (await (await fetch(`${web}/api/magic/sessions`, { method: "POST", headers: { "Content-Type": "application/json", Origin: web }, body: "{}" })).json()).id;
const png = await b.evaluate(`(async () => { const c = document.createElement("canvas"); c.width = 900; c.height = 700; const g = c.getContext("2d");
  g.fillStyle = "#fff"; g.fillRect(0, 0, 900, 700); g.fillStyle = "#000"; g.font = "bold 44px 'Malgun Gothic'";
  ["여기서 뭐 하고 있어", "지금 네 도움이 필요해", "이 길은 아닌 것 같아"].forEach((t, i) => g.fillText(t, 80, 150 + i * 180)); return c.toDataURL("image/png"); })()`);
const up = new FormData();
up.append("manifest", JSON.stringify({ file_count: 1 }));
up.append("files", new Blob([Buffer.from(png.split(",")[1], "base64")], { type: "image/png" }), "p.png");
await fetch(`${web}/api/magic/sessions/${sid}/capture`, { method: "POST", headers: { Origin: web }, body: up });
await b.send("Page.navigate", { url: `${web}/magic-paste/${sid}` });
ok("Magic: pictures are read automatically", await waitFor(async () => (await b.evaluate(`document.querySelector("select[aria-label='Text language inside the images']")?.value`)) === "auto"));
const pic = (await (await fetch(`${web}/api/magic/sessions/${sid}`)).json()).blocks.find((x) => x.kind === "image").id;
const got = await (await fetch(`${web}/api/magic/sessions/${sid}/blocks/${pic}/ocr?lang=auto`, { method: "POST", headers: { Origin: web } })).json();
ok("Magic: a Korean picture is read as Korean", got.read_as === "kor" && /[가-힣]/.test(got.text), JSON.stringify([got.read_as, got.text]));

b.close();
console.log(fails ? `${fails} OCR language checks failed` : "all OCR language checks passed");
process.exit(fails ? 1 : 0);
