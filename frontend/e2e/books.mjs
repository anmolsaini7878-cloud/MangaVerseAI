// Real-browser check: Books Reader (EPUB). Import through the real file picker,
// read, chapter navigation, read-aloud start/stop, resume after reload.
// Runs against the isolated e2e backend (temp data folder).
import { launch, sleep } from "./cdp.mjs";
const [web, epubPath] = process.argv.slice(2);
const b = await launch({ port: 9346 });
const txt = () => b.evaluate("document.body.innerText");
const click = (label) => b.evaluate(`(() => { const el = [...document.querySelectorAll("button")].find((x) => x.innerText.trim().startsWith(${JSON.stringify(label)})); if (!el || el.disabled) return false; el.click(); return true; })()`);
const waitFor = async (fn, ms = 15000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { if (await fn()) return true; await sleep(250); } return false; };
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };

await fetch(`${web}/api/settings/tts_engine`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: "tts_engine", value: "browser" }) });
await b.send("Page.navigate", { url: `${web}/books` }); await sleep(2500);
ok("Books page opens, separate from the Library", (await txt()).includes("Books") && (await txt()).includes("Import book"));
ok("sidebar has Books", await b.evaluate(`[...document.querySelectorAll("a,button")].some((x) => x.innerText.trim().endsWith("Books"))`));

// Import through the real <input type=file>.
const root = (await b.send("DOM.getDocument", {})).result.root;
const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-testid=book-file]" })).result;
await b.send("DOM.setFileInputFiles", { nodeId, files: [epubPath] });
const opened = await waitFor(async () => (await b.evaluate("location.pathname")).startsWith("/books/") && (await txt()).includes("Before it all."));
ok("EPUB imports and opens at its first section", opened, await b.evaluate("location.pathname"));
const options = await b.evaluate(`[...document.querySelectorAll("[data-testid=book-chapter] option")].map((o) => o.textContent)`);
ok("sections in reading order", JSON.stringify(options) === JSON.stringify(["1. Prologue", "2. Chapter 1: Start"]), JSON.stringify(options));

// Read aloud starts and stops (browser voice).
ok("Read aloud starts", await click("▶ Read aloud"));
ok("Stop is offered while reading", await waitFor(async () => (await txt()).includes("■ Stop"), 5000));
await click("■ Stop"); await sleep(500);
ok("Stop returns to Read aloud", (await txt()).includes("▶ Read aloud"));

// Next section, then reload: resumes there.
await click("Next ›");
ok("Next shows the next section", await waitFor(async () => (await txt()).includes("Second & last.")));
await sleep(800);
await b.send("Page.reload", {}); await sleep(3000);
ok("reload resumes at the saved section", await waitFor(async () => (await txt()).includes("Second & last.")),
   await b.evaluate(`document.querySelector("[data-testid=book-chapter]")?.value`));
await click("← Books"); await sleep(1500);
const t = await txt();
ok("book listed with its progress", t.includes("E2E Book") && t.includes("Continue at section 2"));

// ---- Reader parity (14 Dec 2026): continue, keyboard, voice choice, pronunciation ----
const setSelect = (sel, value) => b.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el) return false;
  Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
const setInput = (sel, value) => b.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el) return false;
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event("input", { bubbles: true })); return true; })()`);
const settings = async () => (await fetch(`${web}/api/settings`)).json();

ok("Books list offers Continue for the last book, at its saved place", await waitFor(async () => (await txt()).includes("Continue E2E Book · section 2")), "");
await b.evaluate(`document.querySelector("[data-testid=book-continue-open]")?.click()`);
ok("Continue opens the book at the saved section", await waitFor(async () => (await txt()).includes("Second & last.")));
ok("position shown: section 2 of 2", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=book-position]")?.innerText ?? ""`)).startsWith("Section 2 of 2")));
await b.send("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowLeft", code: "ArrowLeft", windowsVirtualKeyCode: 37 });
await b.send("Input.dispatchKeyEvent", { type: "keyUp", key: "ArrowLeft", code: "ArrowLeft", windowsVirtualKeyCode: 37 });
ok("Left arrow: previous section", await waitFor(async () => (await txt()).includes("Before it all.") && (await b.evaluate(`document.querySelector("[data-testid=book-position]")?.innerText ?? ""`)).startsWith("Section 1 of 2")));

// Voice: the same male/female Mithi voices as the Manga Reader, saved once for every reader.
await b.evaluate(`document.querySelector("[data-testid=reader-voice-panel]").open = true`);
ok("voice panel in Books", await b.evaluate(`!!document.querySelector("[data-testid=voice-engine]")`));
await setSelect("[data-testid=voice-engine]", "mithi");
ok("Mithi voice picker shown", await waitFor(async () => b.evaluate(`!!document.querySelector("[data-testid=voice-select]")`)));
await setSelect("[data-testid=voice-gender]", "male");
await sleep(300);
const males = await b.evaluate(`[...document.querySelectorAll("[data-testid=voice-select] option")].map((o) => o.textContent)`);
ok("Male filter lists male voices with their gender", males.length >= 2 && males.filter((x) => !x.includes("(male)")).length <= 1, JSON.stringify(males));
await setSelect("[data-testid=voice-select]", "nakul");
ok("chosen voice is saved (the one setting every reader uses)", await waitFor(async () => (await settings()).mithi_voice === "nakul", 5000), String((await settings()).mithi_voice));
await setSelect("[data-testid=voice-gender]", "female");
await sleep(300);
const females = await b.evaluate(`[...document.querySelectorAll("[data-testid=voice-select] option")].map((o) => o.textContent)`);
ok("Female filter lists female voices", females.some((x) => x.includes("(female)")), JSON.stringify(females));
await setSelect("[data-testid=voice-select]", "vaidehi");
ok("female voice saved", await waitFor(async () => (await settings()).mithi_voice === "vaidehi", 5000));
await b.send("Page.reload", {}); await sleep(3000);
await b.evaluate(`document.querySelector("[data-testid=reader-voice-panel]") && (document.querySelector("[data-testid=reader-voice-panel]").open = true)`);
ok("after reload the chosen voice is still selected", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=voice-select]")?.value ?? ""`)) === "vaidehi"));
ok("no 'voice not available' warning for a real voice", !(await b.evaluate(`!!document.querySelector("[data-testid=voice-missing]")`)));

// One correction, saved for every reader.
await b.evaluate(`document.querySelector("[data-testid=pron-fix]").open = true`);
await setInput("[data-testid=pron-term]", "Kwon");
await setInput("[data-testid=pron-say]", "ग्वॉन");
await setInput("[data-testid=pron-context]", "Taejin");
await b.evaluate(`document.querySelector("[data-testid=pron-save]").click()`);
ok("pronunciation fix saved", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=pron-msg]")?.innerText ?? ""`)).startsWith("Saved")));
const dict = await (await fetch(`${web}/api/pronunciations`)).json();
ok("saved in the shared dictionary with its context", dict.some((e) => e.term === "Kwon" && e.say_as === "ग्वॉन" && e.context === "Taejin"), JSON.stringify(dict));
await setSelect("[data-testid=voice-engine]", "browser");
await sleep(500);

// Dashboard: the last place is offered.
await b.send("Page.navigate", { url: `${web}/` }); await sleep(2500);
ok("Dashboard offers Continue for the book", await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=continue-place]")?.innerText ?? ""`)).includes("E2E Book")));
await b.evaluate(`document.querySelector("[data-testid=continue-place-open]")?.click()`);
ok("Dashboard Continue opens the book", await waitFor(async () => (await b.evaluate("location.pathname")).startsWith("/books/") && (await txt()).includes("Before it all.")));

// ---- Auto / Manual and full screen (14 Dec 2026) ----
// A recording stand-in for the browser voice (each line "ends" after 60 ms):
// tests the reading flow, not the voice.
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__said = [];
  speechSynthesis.speak = (u) => { window.__said.push(u.text); setTimeout(() => { u.onstart && u.onstart(); u.onend && u.onend(new Event("end")); }, 60); };` });
await b.send("Page.reload", {}); await sleep(3000);
await waitFor(async () => (await txt()).includes("Before it all."));
await setSelect("[data-testid=book-progression]", "manual");
await b.evaluate(`document.querySelector("[data-testid=book-play]").click()`);
await waitFor(async () => (await txt()).includes("▶ Read aloud") && (await b.evaluate("window.__said.length")) > 0, 15000);
await sleep(800);
const said1 = await b.evaluate("window.__said.join(' | ')");
ok("Manual: reads this section, then stops (does not go on into the next)", said1.includes("Before it all") && !said1.includes("Second & last") &&
  (await b.evaluate(`document.querySelector("[data-testid=book-chapter]").value`)) === "0", said1);
await b.send("Page.reload", {}); await sleep(3000);
ok("Manual is remembered after reload", (await b.evaluate(`document.querySelector("[data-testid=book-progression]")?.value`)) === "manual");
await setSelect("[data-testid=book-progression]", "auto");
await b.evaluate("window.__said = []");
await b.evaluate(`document.querySelector("[data-testid=book-play]").click()`);
ok("Auto: reads on into the next section", await waitFor(async () => (await b.evaluate("window.__said.join(' ')")).includes("Second & last"), 15000),
  await b.evaluate("window.__said.join(' | ')"));
await waitFor(async () => (await txt()).includes("▶ Read aloud"), 10000);
// Full screen. The test browser is a small headless window, so real full
// screen is not tested here: requestFullscreen is replaced by a recorder and
// the check is only that ⛶ asks for the reading area, with its controls (the
// same wiring the Manga Reader uses), and that leaving works.
const fs = await b.evaluate(`(async () => {
  let asked = null;
  Element.prototype.requestFullscreen = function () { asked = this; return Promise.resolve(); };
  document.querySelector("[data-testid=book-fullscreen]").click();
  await new Promise((r) => setTimeout(r, 100));
  return { asked: !!asked, withControls: !!asked?.contains(document.querySelector("[data-testid=book-play]")),
    withText: !!asked?.contains(document.querySelector("[data-testid=book-position]")), isWholePage: asked === document.documentElement };
})()`);
ok("⛶ asks the browser to show the book (text + controls) full screen", fs.asked && fs.withControls && fs.withText && !fs.isWholePage, JSON.stringify(fs));

// ---- Deleting a book (29 Dec 2026): asked first, Cancel keeps it, and it can be restored with its place ----
const bookId = (await b.evaluate("location.pathname")).split("/")[2];
const there = async () => (await (await fetch(`${web}/api/books`)).json()).books.find((x) => x.book_id === bookId);
const press = (sel) => b.evaluate(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e || e.disabled) return false; e.click(); return true; })()`);
await b.send("Page.navigate", { url: `${web}/books` });
await waitFor(async () => b.evaluate(`!!document.querySelector("[aria-label='Delete E2E Book']")`));
const place = JSON.stringify((await there()).progress);
await press("[aria-label='Delete E2E Book']"); await sleep(300);
ok("Delete asks first, with Cancel in focus", (await txt()).includes("Delete “E2E Book”?") && (await b.evaluate("document.activeElement.innerText")) === "Cancel");
await click("Cancel"); await sleep(500);
ok("Cancel keeps the book", !!(await there()) && !(await b.evaluate(`!!document.getElementById("del-book")`)));
await press("[aria-label='Delete E2E Book']"); await sleep(200);
await b.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 }); await sleep(400);
ok("Escape keeps it too", !!(await there()) && !(await b.evaluate(`!!document.getElementById("del-book")`)));
await press("[aria-label='Delete E2E Book']"); await sleep(200);
await b.evaluate(`(() => { const e = document.querySelector("[data-testid=book-delete-confirm]"); e.click(); e.click(); })()`);
ok("deleted: gone from the list without a reload", await waitFor(async () => !(await b.evaluate(`!!document.querySelector("[aria-label='Delete E2E Book']")`))) && !(await there()));
ok("it is offered under Recently deleted", await waitFor(async () => b.evaluate(`!!document.querySelector("[aria-label='Restore E2E Book']")`)));
ok("no Continue for a deleted book", !(await b.evaluate(`!!document.querySelector("[data-testid=book-continue]")`)));
await b.send("Page.navigate", { url: `${web}/library` }); await sleep(2000);
ok("the manga Library does not list it among its own", !(await txt()).includes("E2E Book"));
await b.send("Page.navigate", { url: `${web}/books` });
await waitFor(async () => b.evaluate(`!!document.querySelector("[aria-label='Restore E2E Book']")`));
await press("[aria-label='Restore E2E Book']");
ok("restored with its place", await waitFor(async () => !!(await there())) && JSON.stringify((await there()).progress) === place, place);
ok("and shown again", await waitFor(async () => b.evaluate(`!!document.querySelector("[aria-label='Delete E2E Book']")`)));

// ---- A translation nobody waits for any more is not asked again (29 Dec: during a real 503 the app went on asking
// after "Read original instead" and Stop). Gemini's answers are stand-ins made in the page. ----
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  const real = window.fetch; window.__asks = 0;
  window.fetch = async (u, o) => {
    const p = new URL(typeof u === "string" ? u : u.url, location.href).pathname;
    if (/\\/translate$/.test(p) && o?.method === "POST" && !JSON.parse(o.body).cached_only) {
      window.__asks++;
      return new Response(JSON.stringify({ ok: false, error_code: "service_unavailable", error: "busy", retry_after_s: 2 }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return real(u, o);
  };` });
const form = new FormData(), crows = "Chapter 1\n\nThe old gardener opened the gate at dawn. Three crows were already waiting on the wall.\n\nThey were late, said the smallest crow, and the gardener laughed with them.\n";
form.append("files", new Blob([crows], { type: "text/plain" }), "Crow Test.txt");
const crow = (await (await fetch(`${web}/api/import`, { method: "POST", headers: { Origin: web }, body: form })).json()).id, other = "hi";
await fetch(`${web}/api/settings/response_language`, { method: "PUT", headers: { "Content-Type": "application/json", Origin: web }, body: JSON.stringify({ key: "response_language", value: other }) });
await b.evaluate(`localStorage.setItem("mangaverse.response_language", ${JSON.stringify(other)})`);
const waits = async (sel) => { await waitFor(async () => b.evaluate(`!!document.querySelector(${JSON.stringify(sel)})`)); return press(sel); };
const waiting = () => waitFor(async () => /asked again by itself/.test(await txt()));
await b.send("Page.navigate", { url: `${web}/books/${crow}` });
await waits("[data-testid=book-translate]");
ok("busy Gemini: the section waits and is asked again by itself", await waiting(), await b.evaluate("window.__asks"));
await press("[data-testid=book-mode]"); await sleep(400);
const asks = await b.evaluate("window.__asks"), left = Date.now();
ok("Read original instead: nothing waits any more", !/asked again by itself/.test(await txt()));
await sleep(20000);
ok("and Gemini is not asked again", (await b.evaluate("window.__asks")) === asks, `${asks} -> ${await b.evaluate("window.__asks")} in ${Date.now() - left} ms`);
await press("[data-testid=book-mode]"); await waits("[data-testid=book-translate]");
ok("asked for once more, it is asked", await waitFor(async () => (await b.evaluate("window.__asks")) > asks));

b.close();
console.log(fails ? `${fails} books checks failed` : "all books checks passed");
process.exit(fails ? 1 : 0);
