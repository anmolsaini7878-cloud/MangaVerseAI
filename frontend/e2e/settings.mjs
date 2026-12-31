// Every switch in Settings does what it says (23 Dec): the Reader's keyboard,
// autosave and page fitting, Auto/Manual, the default direction; and the
// connection test says who ended it. The test's answers are stand-ins here
// (no key, nothing is sent); the backend side is tests/test_settings_honest.py.
// Args: web, reader book (6 pages).
import { launch, sleep } from "./cdp.mjs";
const [web, book] = process.argv.slice(2);
const b = await launch({ port: 9365 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const ev = (x) => b.evaluate(x);
const J = async (m, u, d) => (await fetch(web + u, { method: m, headers: { "Content-Type": "application/json" }, body: d && JSON.stringify(d) })).json();
const set = (key, value) => J("PUT", `/api/settings/${key}`, { key, value });
const waitFor = async (expr, ms = 12000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch { /* navigating */ } await sleep(120); } return false; };
const go = async (p, ready) => { await b.send("Page.navigate", { url: web + p }); await waitFor(`!!(${ready})`); await sleep(500); };
const settings = () => go("/settings", `document.getElementById("set-reading-preferences")`);
const reader = async () => { await go(`/reader/${book}`, `document.querySelector("main img")?.naturalWidth`); await sleep(500); };
const at = async () => Number(await ev(`document.getElementById("reader-page-input")?.value`));
const next = async () => { await ev(`document.getElementById("reader-next").click()`); await sleep(300); };
const box = (label) => `[...document.querySelectorAll("label")].find((l) => l.innerText.includes(${JSON.stringify(label)}))?.querySelector("input")`;
const choose = (sel, v) => ev(`(() => { const s = ${sel}; s.value = ${JSON.stringify(v)}; s.dispatchEvent(new Event("change", { bubbles: true })); })()`);
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
await J("PUT", "/api/onboarding", { skipped: true });
await J("PUT", `/api/userdata/${book}/position`, { page: 1, reader_mode: "single", direction: "ltr", zoom: 1, client_ts: Date.now() });

// 1. The Reader's switches, used from the Settings page itself.
const height = () => ev(`document.querySelector("main img").getBoundingClientRect().height`);
await reader(); const h0 = await height();
await b.key("ArrowRight"); await sleep(1300);
ok("shortcuts on: the arrow key turns the page", (await at()) === 2, `page ${await at()}`);
await settings();
await ev(`${box("Keyboard shortcuts in the Reader")}.click()`); await sleep(400);
await ev(`${box("Fit the page to the window height")}.click()`); await sleep(400);
await reader(); const h1 = await height();
await b.key("ArrowRight"); await sleep(400);
ok("shortcuts off: the arrow key does nothing", (await at()) === 2, `page ${await at()}`);
await next();
ok("...and the Next button still works", (await at()) === 3, `page ${await at()}`);
ok("fit off: a page may be taller than the window", h1 >= h0 && (h1 > 768 * 0.81 || h0 < 768 * 0.79), `${Math.round(h0)} -> ${Math.round(h1)}`);
await sleep(1200);
await settings(); await ev(`${box("Autosave progress in the Reader")}.click()`); await sleep(400);
ok("autosave off is explained", await ev(`document.body.innerText.includes("does not remember the page you stop at")`));
await reader(); await next(); await next(); await sleep(1300); await reader();
ok("autosave off: the place is not moved", (await at()) === 3, `page ${await at()}`);
for (const k of ["keyboard_nav", "fit_to_screen", "autosave_progress"]) await set(k, true);
await reader(); await next(); await sleep(1500); await reader();
ok("autosave on: the place is kept", (await at()) === 4, `page ${await at()}`);

// 2. Auto / Manual is one choice with Story Mode and Books; default direction.
await settings();
const auto = box("read on by themselves");
ok("Auto is on to begin with", await ev(`${auto}.checked`));
await ev(`${auto}.click()`);
ok("Manual reaches Story Mode and Books", await ev(`localStorage.getItem("mv-story-mode") + localStorage.getItem("mv.books.progression")`) === "manualmanual");
await settings(); ok("...and is still so after a refresh", !(await ev(`${auto}.checked`))); await ev(`${auto}.click()`);
const dir = `[...document.querySelectorAll("select")].find((s) => [...s.options].some((o) => o.value === "rtl"))`;
ok("the default direction starts as Automatic", (await ev(`${dir}.value`)) === "auto");
await choose(dir, "ltr"); await sleep(700); await settings();
ok("a chosen direction survives a refresh", (await ev(`${dir}.value`)) === "ltr");
await choose(dir, "auto"); await sleep(500);
// 30 Dec: the language chosen under Narration was saved and used by nobody.
for (const [from, to, v] of [["settings-narration-language", "settings-language", "ja"], ["settings-language", "settings-narration-language", "en"]]) {
  await choose(`document.querySelector("[data-testid=${from}]")`, v); await sleep(700);
  const now = [await ev(`document.querySelector("[data-testid=${to}]").value`), await ev(`localStorage.getItem("mangaverse.response_language")`), (await J("GET", "/api/settings")).response_language];
  ok(`the language chosen in ${from} is the one all pages use`, now.every((x) => x === v), now.join());
}
ok("what is not available cannot be switched", await ev(`[...document.querySelectorAll("label")].filter((l) => l.innerText.includes("not available yet")).every((l) => l.control?.disabled)`));

// 3. The connection test, with stand-in answers.
const fake = `(() => { const f = window.fetch; window.__asked = 0; const json = (d) => new Response(JSON.stringify(d), { headers: { "Content-Type": "application/json" } });
  window.fetch = async (...a) => { const u = String(a[0]?.url || a[0]);
    if (u.endsWith("/api/ai/gemini/test")) { window.__asked++; await new Promise((r) => setTimeout(r, 1500)); return json(window.__answer); }
    if (u.endsWith("/api/settings") && (a[1]?.method || "GET") === "GET") return json({ ...(await (await f(...a)).json()), gemini_api_key_set: true });
    if (u.endsWith("/api/ai/status")) { const s = await (await f(...a)).json(); return json({ ...s, api_key_set: true, last_answers: { [s.model]: { at: "2026-12-22T19:58:14+00:00", ms: 65594 } } }); }
    return f(...a); }; })()`;
const id = (await b.send("Page.addScriptToEvaluateOnNewDocument", { source: fake })).result.identifier;
await settings();
const model = (await J("GET", "/api/settings")).gemini_model;
const press = async (answer) => {
  await ev(`window.__asked = 0; window.__answer = ${JSON.stringify({ model, ...answer })}`);
  const button = `[...document.querySelectorAll("button")].find((x) => /^Test(ing|\\s)/.test(x.innerText) && !/vision/i.test(x.innerText))`;
  await ev(`${button}.click()`); await sleep(300); await ev(`${button}.click()`); // the second click must do nothing
  await waitFor(`document.querySelector("[data-testid=gemini-test-result]")`); await sleep(1700);
  return { asked: await ev("window.__asked"), text: await ev(`document.querySelector("[data-testid=gemini-test-result]").innerText`) };
};
let r = await press({ ok: false, status: "timeout", title: "Gemini did not answer in time", origin: "google", http: 504, temporary: true, ms: 119780, error: "504 DEADLINE_EXCEEDED" });
ok("a second click sends nothing", r.asked === 1, `asked ${r.asked}`);
ok("a 504 is said to be Google's, with its time", /came from Google \(HTTP 504\)/.test(r.text) && r.text.includes("ended after 120 s"));
ok("...not held against the key, and the last real answer is shown", /nothing against your key/.test(r.text) && /took 66 s/.test(r.text));
r = await press({ ok: false, status: "invalid_key", title: "Gemini key not accepted", origin: "google", http: 401, temporary: false, ms: 300, error: "401" });
ok("a refused key is not called temporary", /key not accepted/.test(r.text) && !/nothing against your key/.test(r.text));
r = await press({ ok: true, status: "connected", ms: 65594, text_verified: true });
ok("a slow success says it was slow", /Gemini answered/.test(r.text) && /answered after 66 s/.test(r.text) && /slow/.test(r.text));
ok("the model list names the last real answer", await ev(`document.body.innerText.includes("Last real answer:")`));
await b.send("Page.removeScriptToEvaluateOnNewDocument", { identifier: id });

// 4. The two models added on 26 Dec: offered, never chosen, each fact said separately.
const NEW = ["gemini-3-flash-preview", "gemini-3.1-flash-lite"], OLD = ["gemini-3.6-flash", "gemini-3.5-flash-lite", "gemini-4-hydrogen", "gemini-3.8-flash"];
const sel = `[...document.querySelectorAll("select")].find((s) => [...s.options].some((o) => o.value === "gemini-3.6-flash"))`;
const row = (m) => `[...document.querySelectorAll("span.font-mono")].find((s) => s.innerText === "${m}" && s.parentElement.querySelector("[data-testid^=model-]")).closest(".rounded-lg")`;
await settings();
ok("the new models come after the old ones", (await ev(`[...${sel}.options].map((o) => o.value).join()`)) === [...OLD, ...NEW].join());
ok("...and none was chosen by the app", (await ev(`${sel}.value`)) === model && !NEW.includes(model), model);
ok("an untried new model claims nothing", await ev(`/Text not verified[\\s\\S]*Vision not verified[\\s\\S]*not tried with your key/.test(${row(NEW[0])}.innerText)`));
const stand = `(() => { const f = window.fetch; window.__verified = []; let st = {}; const json = (d) => new Response(JSON.stringify(d), { headers: { "Content-Type": "application/json" } });
  window.fetch = async (...a) => { const u = String(a[0]?.url || a[0]);
    if (u.endsWith("/verify-model")) { const m = JSON.parse(a[1].body).model; window.__verified.push(m); const good = m === "${NEW[0]}"; const at = new Date().toISOString();
      st[m] = good ? { text_verified: true, vision_verified: false, status: "vision_failed", error: "did not read the number", last_tested: at } : { status: "service_unavailable", error: "503", last_tested: at };
      return json({ model: m, text_verified: good, vision_verified: false, status: st[m].status, vision_detail: "Text only is verified.", temporary: !good, error: st[m].error }); }
    if (u.endsWith("/api/settings") && (a[1]?.method || "GET") === "GET") return json({ ...(await (await f(...a)).json()), gemini_api_key_set: true });
    if (u.endsWith("/api/ai/status")) return json({ ...(await (await f(...a)).json()), api_key_set: true, model_status: st });
    return f(...a); }; })()`;
const id4 = (await b.send("Page.addScriptToEvaluateOnNewDocument", { source: stand })).result.identifier;
await settings(); await sleep(1500);
ok("opening Settings tests nothing", (await ev("window.__verified.length")) === 0);
for (const m of NEW) { await ev(`${row(m)}.querySelector("button").click()`); await waitFor(`/Failed|Temporarily/.test(${row(m)}.innerText)`); }
const [t1, t2] = [await ev(`${row(NEW[0])}.innerText`), await ev(`${row(NEW[1])}.innerText`)];
ok("text without vision is said so", /Text verified/.test(t1) && /Vision not verified/.test(t1) && /Free-tier available/.test(t1) && /Failed/.test(t1), t1.replace(/\n/g, " | "));
ok("a busy new model is temporarily unavailable", /Temporarily unavailable/.test(t2) && !/Failed/.test(t2), t2.replace(/\n/g, " | "));
ok("one click, one test, and only of that model", (await ev("window.__verified.join()")) === NEW.join());
ok("the old models' rows and the choice stay as they were", (await ev(`${sel}.value`)) === model && await ev(`${JSON.stringify(OLD)}.every((m) => [...document.querySelectorAll("span.font-mono")].some((s) => s.innerText === m && s.parentElement.querySelector("[data-testid=model-state]")))`));
await b.send("Page.removeScriptToEvaluateOnNewDocument", { identifier: id4 });

// Devices: the help is always there; the address and the port are the app's own (30 Dec).
await settings();
const help = `document.querySelector('[data-testid="lan-help"]')`;
const helpText = () => ev(`${help}.textContent`);
ok("LAN off: the connection help is there", await ev(`/How to connect your phone or tablet/.test(${help}.innerText) && ${help}.querySelectorAll("ol > li").length === 9 && ${help}.querySelectorAll("details").length === 13`));
ok("...without an address that would not work yet", !/http:\/\/\d/.test(await helpText()));
const lanBox = box("Allow phones and tablets");
await ev(`${lanBox}.click()`);
const pinBox = `[...document.querySelectorAll("div.font-mono")].map((d) => d.innerText).find((t) => /^[0-9]{8}$/.test(t))`;
await waitFor(`!!${pinBox} && (!!document.querySelector('[data-testid="lan-restart"]') || /No private network address/.test(document.body.innerText))`);
const lan = await J("GET", "/api/lan/status");
const pinShown = await ev(`${pinBox} ?? ""`);
ok("switched on: the PIN is shown on this computer", pinShown.length === 8);
ok("...and never inside the help or an address", !(await helpText()).includes(pinShown) && !(await ev("location.href")).includes(pinShown));
if (lan.addresses.length) {
  ok("not restarted yet: it says so", await ev(`!!document.querySelector('[data-testid="lan-restart"]')`));
  ok("the help shows this computer's address and this app's port", (await helpText()).includes(`http://${lan.addresses[0]}:${new URL(web).port}`));
}
for (const id of ["refused", "firewall", "address"]) {
  await ev(`${help}.querySelector('[data-testid="lan-problem-${id}"] summary').click()`);
  ok(`"${id}" opens`, await ev(`(() => { const d = ${help}.querySelector('[data-testid="lan-problem-${id}"]'); return d.open && d.querySelector("li").getBoundingClientRect().height > 0; })()`));
}
await b.send("Emulation.setDeviceMetricsOverride", { width: 360, height: 740, deviceScaleFactor: 1, mobile: true }); await sleep(300);
ok("the help fits a phone", await ev(`${help}.scrollWidth <= ${help}.clientWidth + 1 && document.documentElement.scrollWidth <= innerWidth + 1`));
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
await ev(`${lanBox}.click()`); await waitFor(`!${lanBox}.checked`);
ok("switched off: the help stays", await ev(`!!${help}`) && (await J("GET", "/api/lan/status")).enabled === false);

ok("no page errors", b.errors.length === 0, JSON.stringify([...new Set(b.errors)]).slice(0, 300));
b.close(); console.log(fails ? `${fails} FAILED` : "all settings checks passed"); process.exit(fails ? 1 : 0);
