// Opens every page once before the checks: a development server translates a page's source when it is
// first asked for, which takes seconds on a slow computer and is not what the checks measure.
import { launch, sleep } from "./cdp.mjs";
const [web] = process.argv.slice(2);
const b = await launch({ port: 1000 + Number(new URL(web).port) });
const t0 = Date.now();
for (const p of ["/", "/library", "/reader", "/books", "/magic-paste", "/story", "/ocr", "/translation", "/ai", "/assistant", "/stats", "/tutorial", "/settings", "/books/none", "/magic-paste/none"]) {
  await b.send("Page.navigate", { url: web + p });
  for (let i = 0, same = 0, last = -1; i < 300 && same < 4; i++) { // until nothing more is fetched
    await sleep(100);
    const n = await b.evaluate(`document.querySelector("main") ? performance.getEntriesByType("resource").length : -1`).catch(() => -1);
    same = n > 0 && n === last ? same + 1 : 0; last = n;
  }
}
console.log(`every page opened once (${Math.round((Date.now() - t0) / 1000)} s)`);
b.close?.(); process.exit(0);
