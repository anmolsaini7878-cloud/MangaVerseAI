// Real-browser check of the multi-signal classifier (R5) through the normal
// Import dialog, with rendered sample files:
//  - Korean webtoon (cut-up strip) → Manga Reader, "Korean manhwa", opens in
//    vertical scroll mode automatically;
//  - Japanese manga CBZ → Manga Reader, right-to-left;
//  - scanned text book PDF → shown as a RECOMMENDATION (uncertain), with the
//    evidence behind "Why?", and the Books option offered.
import { launch, sleep } from "./cdp.mjs";
const [web, webtoonCbz, mangaCbz, scannedPdf] = process.argv.slice(2);
const b = await launch({ port: 9349 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const path = () => b.evaluate("location.pathname");
const banner = () => b.evaluate(`document.querySelector("[data-testid=reader-switch]")?.innerText ?? ""`);
const waitFor = async (fn, ms = 40000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* navigating */ } await sleep(250); } return false; };
await fetch(`${web}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });

async function importViaDialog(file) {
  await b.send("Page.navigate", { url: `${web}/library` });
  await waitFor(async () => (await b.evaluate(`!![...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "Import")`)));
  await b.evaluate(`[...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "Import").click()`);
  await waitFor(async () => await b.evaluate(`!!document.querySelector("[role=dialog] input[type=file]")`));
  const root = (await b.send("DOM.getDocument", {})).result.root;
  const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[role=dialog] input[type=file]" })).result;
  await b.send("DOM.setFileInputFiles", { nodeId, files: [file] });
  await waitFor(async () => await b.evaluate(`document.getElementById("import-confirm")?.disabled === false`)); // off until the app has reached its server
  await b.evaluate(`document.getElementById("import-confirm").click()`);
}

await importViaDialog(webtoonCbz);
ok("webtoon opens in the Manga Reader", await waitFor(async () => (await path()).startsWith("/reader/")), await path());
ok("recognised as Korean manhwa in vertical scroll", await waitFor(async () => /Korean manhwa/.test(await banner()) && /vertical scroll/.test(await banner())), JSON.stringify(await banner()));
ok("reader switched to vertical scroll mode by itself",
  await waitFor(async () => (await b.evaluate(`document.getElementById("mode-vertical")?.getAttribute("aria-pressed")`)) === "true"));
await b.evaluate(`document.querySelector("[data-testid=reader-switch-why]")?.click()`);
ok("'Why?' lists the evidence (layout, not colour)", await waitFor(async () => {
  const t = await b.evaluate(`document.querySelector("[data-testid=reader-switch-evidence]")?.innerText ?? ""`);
  return /continue each other|tall strips|one column/.test(t) && !/colou?r/i.test(t);
}));

await importViaDialog(mangaCbz);
ok("manga opens in the Manga Reader", await waitFor(async () => (await path()).startsWith("/reader/")));
ok("recognised as Japanese manga", await waitFor(async () => /Japanese manga/.test(await banner())), JSON.stringify(await banner()));
// Since 22 Dec the direction is checked in the background after the import, so
// it is the book itself that must end up right-to-left, not the banner's text.
const mangaId = (await path()).split("/")[2];
ok("the book ends up right-to-left", await waitFor(async () => (await (await fetch(`${web}/api/library/${mangaId}`)).json()).reading_direction === "rtl", 60000));
const mid = (await path()).split("/")[2];
const m = await (await fetch(`${web}/api/library/${mid}`)).json();
ok("reading direction saved as RTL", m.reading_direction === "rtl" && m.content_kind === "manga", JSON.stringify({ d: m.reading_direction, k: m.content_kind }));

await importViaDialog(scannedPdf);
ok("scanned text book opens as pages", await waitFor(async () => (await path()).startsWith("/reader/")));
ok("shown as a recommendation, not a certainty", await waitFor(async () => /Recommended:/.test(await banner())
  && (await b.evaluate(`document.querySelector("[data-testid=reader-switch]")?.dataset.level`)) !== "high"), JSON.stringify(await banner()));
ok("explains why (scanned text book → pages + OCR)", /scanned text book/.test(await banner()));
ok("does not offer the Books Reader (no text layer to show)", !/Open in the Books Reader/.test(await banner()));

b.close();
console.log(fails ? `${fails} classification checks failed` : "all classification checks passed");
process.exit(fails ? 1 : 0);
