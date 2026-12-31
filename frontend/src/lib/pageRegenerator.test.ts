import { test } from "node:test";
import assert from "node:assert/strict";
import { createPageRegenerator } from "./pageRegenerator.ts";

test("only the selected page is requested, once, with force", async () => {
  const calls: [number, boolean][] = [];
  const replaced: string[] = [];
  const r = createPageRegenerator<string>();
  const res = await r.run(6, async (p, f) => { calls.push([p, f]); return { seg: "new 6", message: null }; },
    (s) => replaced.push(s));
  assert.deepEqual(calls, [[6, true]]);
  assert.deepEqual(replaced, ["new 6"]);
  assert.equal(res.ok, true);
});

test("duplicate clicks while running make no second request", async () => {
  let calls = 0;
  let release: () => void = () => undefined;
  const gate = new Promise<void>((r) => { release = r; });
  const r = createPageRegenerator<string>();
  const req = async () => { calls++; await gate; return { seg: "new", message: null }; };
  const first = r.run(3, req, () => undefined);
  const second = await r.run(3, req, () => undefined);
  const third = await r.run(4, req, () => undefined);
  assert.equal(r.busy, true);
  release();
  await first;
  assert.equal(calls, 1);
  assert.deepEqual([second.ok, third.ok], [false, false]);
  assert.equal(r.busy, false);
  await r.run(3, req, () => undefined); // usable again afterwards
  assert.equal(calls, 2);
});

test("a failure keeps the previous narration (nothing replaced)", async () => {
  const replaced: string[] = [];
  const r = createPageRegenerator<string>();
  const failed = await r.run(2, async () => ({ seg: null, message: "quota" }), (s) => replaced.push(s));
  const thrown = await r.run(2, async () => { throw new Error("network"); }, (s) => replaced.push(s));
  assert.deepEqual(replaced, []);
  assert.deepEqual(failed, { ok: false, reason: "failed", message: "quota" });
  assert.equal(thrown.ok, false);
  assert.equal(r.busy, false);
});
