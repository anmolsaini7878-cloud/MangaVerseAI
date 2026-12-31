// Real-browser check: ONE Import dialog for every reading file; the content
// decides the reader. Files come from tests/fixtures_reading.py (real PDF/EPUB
// bytes): a text-PDF novel → Books, a comic EPUB → Manga Reader, a picture PDF →
// Manga Reader, a .txt web novel → Books; "Open in the other reader" works.
import { launch, sleep } from "./cdp.mjs";
const [web, novelPdf, comicEpub, picturePdf, webTxt] = process.argv.slice(2);
const b = await launch({ port: 9348 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const txt = () => b.evaluate("document.body.innerText");
const path = () => b.evaluate("location.pathname");
const waitFor = async (fn, ms = 30000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* navigating */ } await sleep(250); } return false; };

await fetch(`${web}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });

async function importViaDialog(file) {
  await b.send("Page.navigate", { url: `${web}/library` });
  await waitFor(async () => (await b.evaluate(`!![...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "Import")`)));
  await b.evaluate(`[...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "Import").click()`);
  await sleep(500);
  const root = (await b.send("DOM.getDocument", {})).result.root;
  const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[role=dialog] input[type=file]" })).result;
  await b.send("DOM.setFileInputFiles", { nodeId, files: [file] });
  // The button stays off until the file is taken AND the page has heard from the backend
  // (first health answer). A click before that does nothing - for a person and for a test.
  // Under load this lasted longer than the fixed 400 ms: the one failure of 31 Dec.
  if (!(await waitFor(async () => await b.evaluate(`document.getElementById("import-confirm")?.disabled === false`)))) throw new Error("the Import button never became usable");
  await b.evaluate(`document.getElementById("import-confirm").click()`);
}


await importViaDialog(novelPdf);
ok("text-PDF novel opens in the Books Reader", await waitFor(async () => (await path()).startsWith("/books/")), await path());
ok("its chapters were found", await waitFor(async () => (await txt()).includes("Chapter 2: The Bridge") || (await b.evaluate(`[...document.querySelectorAll("[data-testid=book-chapter] option")].map(o => o.textContent).join("|")`)).includes("Chapter 2")));
ok("the reason and the switch are shown", await waitFor(async () => (await txt()).includes("Novel") && (await txt()).includes("selectable text on most pages") &&(await txt()).includes("Open in the Manga Reader (pages) instead")));
await b.evaluate(`document.querySelector("[data-testid=reader-switch-btn]").click()`);
const switched = await waitFor(async () => (await path()).startsWith("/reader/"));
ok("'Open in the other reader' opens the same PDF as pages", switched, switched ? "" : await b.evaluate(`JSON.stringify(document.querySelector("[data-testid=reader-switch]")?.innerText ?? "(no banner)")`));

await importViaDialog(comicEpub);
ok("comic EPUB opens in the Manga Reader (not refused, not forced into Books)", await waitFor(async () => (await path()).startsWith("/reader/")), await path());
const mid = (await path()).split("/")[2];
const lib = await (await fetch(`${web}/api/library`)).json();
const m = (lib.items ?? lib).find((x) => x.manga_id === mid);
ok("its 3 pictures are the pages, in order", m?.total_pages === 3, JSON.stringify({ pages: m?.total_pages, title: m?.title }));

await importViaDialog(picturePdf);
ok("picture PDF still opens in the Manga Reader (existing behaviour)", await waitFor(async () => (await path()).startsWith("/reader/")));

await importViaDialog(webTxt);
ok(".txt web novel opens in the Books Reader", await waitFor(async () => (await path()).startsWith("/books/")));
await b.send("Page.navigate", { url: `${web}/library` });
await waitFor(async () => (await b.evaluate(`!![...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "Import")`)));
await b.evaluate(`[...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "Import").click()`);
await sleep(500);
const accept = await b.evaluate(`document.querySelector("[role=dialog] input[type=file]")?.accept ?? ""`);
ok("dialog accepts .epub and .txt", accept.includes(".epub") && accept.includes(".txt"), accept);

b.close();
console.log(fails ? `${fails} universal import checks failed` : "all universal import checks passed");
process.exit(fails ? 1 : 0);
