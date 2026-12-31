// Launch headless Chrome, open the narration harness, report results.
// Usage: node e2e/run-narration-e2e.mjs http://127.0.0.1:5181/e2e/narration.html
import { spawn } from "node:child_process";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

const url = process.argv[2];
const chrome = process.env.CHROME_PATH || "C:/Program Files/Google/Chrome/Application/chrome.exe";
const port = 9333;
const profile = mkdtempSync(join(tmpdir(), "mv-e2e-chrome-"));
const proc = spawn(chrome, [
  "--headless=new", `--remote-debugging-port=${port}`, `--user-data-dir=${profile}`,
  "--autoplay-policy=no-user-gesture-required", "--no-first-run", "--mute-audio", "about:blank",
], { stdio: "ignore" });

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let target;
for (let i = 0; i < 50 && !target; i++) {
  try {
    const list = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
    target = list.find((t) => t.type === "page");
  } catch { await sleep(200); }
}
if (!target) { console.error("Chrome did not start"); proc.kill(); process.exit(2); }

const ws = new WebSocket(target.webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let id = 0;
const pending = new Map();
ws.addEventListener("message", (ev) => {
  const msg = JSON.parse(ev.data);
  if (msg.id && pending.has(msg.id)) { pending.get(msg.id)(msg); pending.delete(msg.id); }
  if (msg.method === "Runtime.consoleAPICalled" && msg.params.type === "error") {
    console.log("[console.error]", msg.params.args.map((a) => a.value ?? a.description).join(" "));
  }
});
const send = (method, params = {}) => new Promise((r) => { const i = ++id; pending.set(i, r); ws.send(JSON.stringify({ id: i, method, params })); });

await send("Runtime.enable");
await send("Page.navigate", { url });
let out = null;
for (let i = 0; i < 1200 && !out; i++) { // up to 10 minutes
  await sleep(500);
  const r = await send("Runtime.evaluate", { expression: "JSON.stringify(window.__e2e ?? null)", returnByValue: true });
  const v = r.result?.result?.value;
  if (v && v !== "null") out = JSON.parse(v);
}
let partial = "";
if (!out) {
  const r = await send("Runtime.evaluate", { expression: "document.getElementById('log')?.textContent ?? ''", returnByValue: true });
  partial = r.result?.result?.value ?? "";
}
ws.close();
proc.kill();
if (!out) { console.error("Harness timed out. Progress so far:\n" + partial); process.exit(2); }
let failed = 0;
for (const r of out.results) { console.log(`${r.ok ? "PASS" : "FAIL"}  ${r.name} — ${r.detail}`); if (!r.ok) failed++; }
console.log(`\n${out.results.length - failed}/${out.results.length} passed`);
process.exit(failed ? 1 : 0);
