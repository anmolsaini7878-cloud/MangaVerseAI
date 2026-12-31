import { test } from "node:test";
import assert from "node:assert/strict";
import { followArriving, readyFrom, untilReady } from "./arriving.ts";

test("only parts without a gap are given to the voice", () => {
  assert.deepEqual(readyFrom(["a", "b", null, "d"], 0), ["a", "b"]);
  assert.deepEqual(readyFrom(["a", "b", null, "d"], 2), []);
  assert.deepEqual(readyFrom(["a", "b", null, "d"], 3), ["d"]);
  assert.deepEqual(readyFrom([], 0), []);
});
test("parts are used until the whole text is there; a failed look changes nothing", async () => {
  let n = 0, done = false; const got: number[] = [];
  await followArriving({ alive: () => true, done: () => done, everyMs: 1, use: (x: number) => { got.push(x); if (x === 3) done = true; },
    look: async () => { n++; if (n === 2) throw new Error("no connection"); return n; } });
  assert.deepEqual(got, [1, 3]);
});
test("nothing is used after Stop", async () => {
  let alive = true; const got: number[] = [];
  await followArriving({ alive: () => alive, done: () => false, everyMs: 1, use: (x: number) => { got.push(x); }, look: async () => { alive = false; return 1; } });
  assert.deepEqual(got, []);
  assert.equal(await untilReady(() => false, () => false), false);
  assert.equal(await untilReady(() => true, () => true), true);
});
