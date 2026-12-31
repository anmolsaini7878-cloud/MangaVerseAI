import { test } from "node:test";
import assert from "node:assert/strict";
import { pageTexts } from "./pageText.ts";

test("a page is asked for once, also when it is prepared ahead", async () => {
  let n = 0;
  const t = pageTexts<string>(async (p) => { n++; return { state: "text", segment: `page ${p}` }; });
  const [a, b] = await Promise.all([t.get(2), t.get(2)]);
  assert.equal(a.segment, "page 2");
  assert.equal(b, a);
  assert.equal(n, 1);
});

test("a page that could not be read is not taken for an empty one, and is asked for again", async () => {
  let n = 0;
  const t = pageTexts<string>(async () => { if (++n === 1) throw new Error("offline"); return { state: "no_text", segment: null }; });
  assert.equal((await t.get(1)).state, "not_read");
  assert.equal((await t.get(1)).state, "no_text");
  assert.equal(n, 2);
});
