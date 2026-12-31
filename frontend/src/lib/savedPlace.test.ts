import { test } from "node:test";
import assert from "node:assert/strict";
import { PLACE_UNREADABLE, readPlace } from "./savedPlace.ts";

test("one failed read is asked again; no saved place is an answer", async () => {
  let n = 0;
  assert.equal(await readPlace(async () => { if (++n < 3) throw new Error("503"); return null; }, [1, 1]), null);
  assert.equal(n, 3);
});

test("a place that stays unreadable is an error, never page 1", async () => {
  let n = 0;
  await assert.rejects(readPlace(async () => { n++; throw new Error("503"); }, [1, 1]), new RegExp(PLACE_UNREADABLE));
  assert.equal(n, 3);
});
