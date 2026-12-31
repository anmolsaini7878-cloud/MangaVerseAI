// Real-browser check: Settings → API usage panel renders the backend's numbers
// honestly (fresh isolated data: nothing sent yet; notes explain the sources).
import { launch, sleep } from "./cdp.mjs";
const [web] = process.argv.slice(2);
const b = await launch({ port: 9347 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const txt = () => b.evaluate("document.body.innerText");

await fetch(`${web}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });
const api = await (await fetch(`${web}/api/usage?days=7`)).json();
ok("usage API answers", Array.isArray(api.today) && api.by_day.length === 7);
await b.send("Page.navigate", { url: `${web}/settings` }); await sleep(3000);
const t = await txt();
ok("Settings shows the API usage section", t.includes("API usage") && !!(await b.evaluate(`!!document.querySelector("[data-testid=api-usage]")`)));
ok("pending work section shown (real list, empty when nothing waits)", await b.evaluate(`!!document.querySelector("[data-testid=usage-pending]")`));
ok("adaptive request spacing shown", /Request spacing now [0-9.]+ s/.test(await b.evaluate(`document.querySelector("[data-testid=usage-pacing]")?.textContent ?? ""`)));
const reqs = api.today.reduce((s, r) => s + r.requests, 0);
ok("today's table matches the backend", reqs === 0 ? t.includes("No requests and no saved answers used.") : t.includes("Requests"), `requests=${reqs}`);
ok("token source is stated (Google-reported, not estimated)", t.includes("usage_metadata") && t.includes("not estimated"));
ok("extension pairing section present", !!(await b.evaluate(`!!document.querySelector("[data-testid=extension-pairing]")`)));
const g = await b.evaluate(`document.querySelector("[data-testid=grok-state]")?.textContent ?? ""`);
ok("Grok shown off, no key, not tested", /Key: not set · Grok: off/.test(g) && g.includes("not tested"), g);
ok("Test Grok is disabled without a key", (await b.evaluate(`document.querySelector("[data-testid=grok-test]")?.disabled`)) === true);
ok("billing warning shown", t.includes("The xAI API may charge for usage"));
const gs = await (await fetch(`${web}/api/grok/status`)).json();
ok("backend: Gemini primary, no automatic fallback", gs.primary_provider === "gemini" && gs.automatic_fallback === false);
b.close();
console.log(fails ? `${fails} usage checks failed` : "all usage checks passed");
process.exit(fails ? 1 : 0);
