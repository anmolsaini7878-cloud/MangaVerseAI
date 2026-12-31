// Import a real file through the real Import dialog (file picker input), watch
// every stage, then confirm the book is in Home and Library.
//   node e2e/import_real.mjs <webUrl> <absolute file path> import|verify <expectId?>
import { launch, reporter, sleep } from "./cdp.mjs";

const [web, file, mode = "import", expectId = ""] = process.argv.slice(2);
const b = await launch({ port: 9341 });
const r = reporter();
const api = (p) => b.evaluate(`fetch(${JSON.stringify(p)}).then(r => r.json())`);
let mangaId = expectId;

async function open(path) {
  await b.send("Page.navigate", { url: web + path });
  await b.waitFor(`document.readyState === "complete" && document.body.innerText.length > 50`, "page load", 30000);
}

if (mode === "import") {
  await open("/");
  const before = (await api("/api/library")).length;
  await r.check("import dialog: real file through the file picker shows each stage, then opens the book", async () => {
    await b.evaluate(`window.dispatchEvent(new Event("import-manga"))`);
    await b.waitFor(`!!document.querySelector('input[type=file]')`, "dialog");
    const { root } = await b.send("DOM.getDocument", {}).then((m) => m.result);
    const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "input[type=file]" })).result;
    await b.send("DOM.setFileInputFiles", { nodeId, files: [file] });
    await b.waitFor(`!document.querySelector('#import-confirm').disabled`, "file selected");
    await b.click(`document.querySelector('#import-confirm')`);
    const t0 = Date.now(); const stages = []; let last = "";
    while (Date.now() - t0 < 15 * 60000) {
      const s = await b.evaluate(`(() => { const e = document.querySelector('[data-testid=import-stage]');
        const err = document.querySelector('[data-testid=import-error]');
        return JSON.stringify({ stage: e?.dataset.stage ?? null, text: e?.textContent ?? null, err: err?.innerText ?? null,
          dialog: !!document.querySelector('[aria-label="Import manga"]'), path: location.pathname }); })()`).then(JSON.parse);
      if (s.err) throw new Error("import error shown: " + s.err);
      const key = `${s.stage}|${(s.text || "").replace(/[0-9]+/g, "#")}`;
      if (s.stage && key !== last) { stages.push(`${((Date.now() - t0) / 1000).toFixed(1)}s ${s.text}`); last = key; }
      if (!s.dialog && s.path.startsWith("/reader/")) { mangaId = s.path.split("/")[2]; break; }
      await sleep(250);
    }
    if (!mangaId) throw new Error("did not finish; stages: " + stages.join(" | "));
    console.log("   stages seen:\n     " + stages.filter((_, i, a) => i < 6 || i > a.length - 4 || i % 40 === 0).join("\n     "));
    return `${((Date.now() - t0) / 1000).toFixed(0)}s total, manga ${mangaId}`;
  });
  await r.check("book is saved: pages, cover and page order are real", async () => {
    const m = await api(`/api/library/${mangaId}`);
    if (!(m.total_pages > 0)) throw new Error("no pages");
    const cover = await b.evaluate(`fetch("/api/library/${mangaId}/cover").then(r => r.status + " " + r.headers.get("content-type"))`);
    const last = await b.evaluate(`fetch("/api/library/${mangaId}/pages/${m.total_pages}/image").then(async r => r.status + " " + (await r.blob()).size)`);
    if (!cover.startsWith("200") || !last.startsWith("200")) throw new Error(`cover ${cover}, last page ${last}`);
    const n = (await api("/api/library")).length;
    if (n !== before + 1) throw new Error(`library went ${before} → ${n}`);
    return `"${m.title}", ${m.total_pages} pages; cover ${cover}; last page ${last} bytes`;
  });
}

await r.check(`book is listed on Home and in Library${mode === "verify" ? " after the backend restarted" : ""}`, async () => {
  await open("/");
  const m = await api(`/api/library/${mangaId}`);
  if (!m.title) throw new Error("not in the library API: " + JSON.stringify(m).slice(0, 200));
  await b.waitFor(`document.body.innerText.includes(${JSON.stringify(m.title)})`, "title on Home", 20000);
  await open("/library");
  await b.waitFor(`document.body.innerText.includes(${JSON.stringify(m.title)})`, "title in Library", 20000);
  return `"${m.title}" (${m.total_pages} pages) on Home and in Library`;
});

if (mode === "import") {
  await r.check("importing the same file again offers the existing book instead of a copy", async () => {
    await b.evaluate(`window.dispatchEvent(new Event("import-manga"))`);
    await b.waitFor(`!!document.querySelector('input[type=file]')`, "dialog");
    const { root } = await b.send("DOM.getDocument", {}).then((m) => m.result);
    const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "input[type=file]" })).result;
    await b.send("DOM.setFileInputFiles", { nodeId, files: [file] });
    await b.waitFor(`!document.querySelector('#import-confirm').disabled`, "file selected");
    const before = (await api("/api/library")).length;
    await b.click(`document.querySelector('#import-confirm')`);
    await b.waitFor(`!!document.querySelector('[data-testid=import-duplicate]')`, "duplicate notice", 120000);
    const after = (await api("/api/library")).length;
    if (after !== before) throw new Error("a copy was created");
    return (await b.evaluate(`document.querySelector('[data-testid=import-duplicate]').innerText.split("\\n")[0]`));
  });
}

console.log(`MANGA_ID=${mangaId}`);
if (b.errors.length) console.log("page errors:", b.errors.slice(0, 3));
const failed = r.done();
b.close();
process.exit(failed ? 1 : 0);
