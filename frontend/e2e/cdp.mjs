// Minimal Chrome DevTools Protocol helper for the e2e scripts (no deps).
import { spawn } from "node:child_process";
import { appendFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, join } from "node:path";

export const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/** Every suite but welcome.mjs is a user who closed the welcome window before. */
export const WELCOME_SEEN = `try { localStorage.setItem("mangaverse.about.seen", "1"); } catch { /* not a page of the app */ }`;

/** MV_NET_LOG=file: every request to the server that really left this browser, with the
 * server's answer, one JSON line each (30 Dec). An answer made up inside the page never
 * leaves it, so it is not here: tests/integration_matrix.py shows what no browser has reached. */
const NET_LOG = process.env.MV_NET_LOG;
const SUITE = basename(process.argv[1] ?? "", ".mjs");
const asked = new Map();
function note(m, page, net) {
  const p = m.params, id = page + p?.requestId;
  if (m.method === "Network.requestWillBeSent" && /^https?:\/\/[^/]+\/api\//.test(p.request.url)) asked.set(id, { suite: SUITE, method: p.request.method, path: new URL(p.request.url).pathname, from: new URL(p.documentURL).pathname, by: p.initiator?.type });
  const r = asked.get(id);
  if (!r) return;
  if (m.method === "Network.responseReceived") { r.status = p.response.status; r.server = p.response.headers.server ?? p.response.headers.Server ?? ""; }
  if (["Network.responseReceived", "Network.loadingFailed"].includes(m.method)) { asked.delete(id); r.failed = p.errorText; net?.push(r); if (NET_LOG) appendFileSync(NET_LOG, JSON.stringify(r) + "\n"); }
}

export async function launch({ port = 9335, extraArgs = [], firstLaunch = false, net = null } = {}) { // net: an array that gets the same rows
  // Two suites on one port would drive the same browser and both report nonsense (30 Dec).
  if (await fetch(`http://127.0.0.1:${port}/json/version`).then(() => true, () => false)) throw new Error(`port ${port} already belongs to another test browser; nothing was tested`);
  const chrome = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";
  const proc = spawn(chrome, ["--headless=new", `--remote-debugging-port=${port}`,
    `--user-data-dir=${mkdtempSync(join(tmpdir(), "mv-e2e-"))}`, "--no-first-run",
    "--autoplay-policy=no-user-gesture-required", "--mute-audio", ...extraArgs, "about:blank"], { stdio: "ignore" });
  let target;
  for (let i = 0; i < 60 && !target; i++) {
    try { target = (await (await fetch(`http://127.0.0.1:${port}/json`)).json()).find((t) => t.type === "page"); } catch { await sleep(200); }
  }
  if (!target) { proc.kill(); throw new Error("Chrome did not start"); }
  const ws = new WebSocket(target.webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener("open", r));
  let id = 0; const pending = new Map(); const errors = []; const open = new Map(); const lost = [];
  // A frozen or crashed tab never answers: fail loudly instead of waiting
  // forever (a 13 Dec 2026 hindi10 run hung 25 min on one unanswered call).
  const NO_ANSWER_MS = 300000;
  const failAll = (why) => { for (const [, p] of pending) { clearTimeout(p.timer); p.reject(new Error(why)); } pending.clear(); };
  ws.addEventListener("message", (ev) => {
    const m = JSON.parse(ev.data);
    if (m.id && pending.has(m.id)) { const p = pending.get(m.id); pending.delete(m.id); clearTimeout(p.timer); p.resolve(m); }
    if (m.method?.startsWith("Network.")) {
      if (NET_LOG || net) note(m, port, net);
      const q = m.params;
      if (m.method === "Network.requestWillBeSent") open.set(q.requestId, { url: q.request.url, t: Date.now() });
      else if (m.method === "Network.responseReceived" && open.has(q.requestId)) open.get(q.requestId).status = q.response.status;
      else if (m.method === "Network.loadingFinished" || m.method === "Network.loadingFailed") { if (q.errorText && !q.canceled) lost.push(`${q.errorText} ${open.get(q.requestId)?.url}`); open.delete(q.requestId); }
    }
    if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails?.exception?.description || m.params.exceptionDetails?.text);
    if (m.method === "Inspector.targetCrashed") failAll("the browser tab CRASHED (often: the computer ran low on memory)");
  });
  ws.addEventListener("close", () => failAll("the connection to the browser closed"));
  const ask = (method, params = {}) => new Promise((resolve, reject) => {
    const i = ++id;
    const timer = setTimeout(() => { if (pending.delete(i)) reject(new Error(`the browser did not answer ${method} within ${NO_ANSWER_MS / 1000} s (tab frozen or crashed?)`)); }, NO_ANSWER_MS);
    pending.set(i, { resolve, reject, timer });
    ws.send(JSON.stringify({ id: i, method, params }));
  });
  /** A page of the app counts as opened when the app has drawn its frame: the suites wait a fixed time after
   * this, which on a slow computer was over before (1 Jan, GitHub). A page that never comes says what it waits for. */
  const send = async (method, params = {}) => {
    const again = method === "Page.reload";
    if (again) await ask("Runtime.evaluate", { expression: "window.__before = true" }); // the page that is about to go
    const r = await ask(method, params);
    if (!again && (method !== "Page.navigate" || !/^http/.test(params.url))) return r;
    const t0 = Date.now(), look = (e) => ask("Runtime.evaluate", { expression: e, returnByValue: true }).then((x) => x.result?.result?.value).catch(() => null);
    while (Date.now() - t0 < 20000) {
      const s = await look(`window.__before || document.readyState === "loading" ? "" : !document.getElementById("root") ? "other" : !document.querySelector(".mv-splash") ? "app" : ""`);
      if (s) return r;
      await sleep(50);
    }
    console.log(`INFO  ${params.url ?? "the page loaded again"} is not drawn after 20 s: ${await look(`document.readyState + " " + location.href + " " + document.body?.innerText.slice(0, 200)`)}; waiting for ${JSON.stringify([...open.values()].slice(0, 12).map((x) => [x.url, x.status ?? "no answer", Date.now() - x.t]))} of ${open.size}; lost ${JSON.stringify(lost.slice(-6))}; errors ${JSON.stringify(errors.slice(-3))}`);
    return r;
  };
  await send("Inspector.enable");
  await send("Runtime.enable");
  await send("Page.enable");
  await send("Network.enable");
  if (!firstLaunch) await send("Page.addScriptToEvaluateOnNewDocument", { source: WELCOME_SEEN });
  const evaluate = async (expr) => {
    const r = await send("Runtime.evaluate", { expression: expr, returnByValue: true, awaitPromise: true,
      // A scripted click stands for the user's: browsers allow sound only after one.
      userGesture: expr.includes(".click()") });
    if (r.result?.exceptionDetails) throw new Error(r.result.exceptionDetails.exception?.description || "eval error");
    return r.result?.result?.value;
  };
  const waitFor = async (expr, what, ms = 20000) => {
    const t0 = Date.now();
    while (Date.now() - t0 < ms) { try { if (await evaluate(expr)) return true; } catch { /* page navigating */ } await sleep(150); }
    throw new Error(`timeout: ${what}`);
  };
  const click = (selectorExpr) => evaluate(`(() => { const el = ${selectorExpr}; if (!el) throw new Error("missing element"); el.click(); return true; })()`);
  const key = async (k) => {
    const code = { ArrowLeft: 37, ArrowRight: 39 }[k] ?? 0;
    await send("Input.dispatchKeyEvent", { type: "keyDown", key: k, code: k, windowsVirtualKeyCode: code });
    await send("Input.dispatchKeyEvent", { type: "keyUp", key: k, code: k, windowsVirtualKeyCode: code });
  };
  const drag = async (x1, y1, x2, y2) => {
    await send("Input.dispatchMouseEvent", { type: "mousePressed", x: x1, y: y1, button: "left", buttons: 1, clickCount: 1 });
    for (let i = 1; i <= 5; i++) await send("Input.dispatchMouseEvent", { type: "mouseMoved", x: x1 + ((x2 - x1) * i) / 5, y: y1 + ((y2 - y1) * i) / 5, button: "left", buttons: 1 });
    await send("Input.dispatchMouseEvent", { type: "mouseReleased", x: x2, y: y2, button: "left", buttons: 0, clickCount: 1 });
  };
  const close = () => { try { ws.close(); } catch { /* */ } proc.kill(); };
  return { send, evaluate, waitFor, click, key, drag, close, errors };
}

export function reporter() {
  const results = [];
  return {
    async check(name, fn) {
      try { const detail = await fn(); results.push({ name, ok: true, detail }); console.log(`PASS  ${name}${detail ? " — " + detail : ""}`); }
      catch (e) { results.push({ name, ok: false }); console.log(`FAIL  ${name} — ${e.message}`); }
    },
    done() { const f = results.filter((r) => !r.ok).length; console.log(`\n${results.length - f}/${results.length} passed`); return f; },
  };
}
