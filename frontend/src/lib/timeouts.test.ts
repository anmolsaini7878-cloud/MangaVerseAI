import { test } from "node:test";
import assert from "node:assert/strict";
import { DEFAULT_TIMEOUTS, stallDetector, timeouts, TimeoutError, withTimeout, TIMEOUTS_STORAGE_KEY } from "./timeouts.ts";

const store = (v: string | null) => ({ getItem: (k: string) => (k === TIMEOUTS_STORAGE_KEY ? v : null) });

test("timeouts: generous defaults; only valid positive overrides are taken", () => {
  assert.deepEqual(timeouts(null), { ...DEFAULT_TIMEOUTS });
  assert.ok(DEFAULT_TIMEOUTS.pictureMs >= 120_000 && DEFAULT_TIMEOUTS.voiceRequestMs >= 60_000 && DEFAULT_TIMEOUTS.audioStallMs >= 10_000);
  const t = timeouts(store(JSON.stringify({ pictureMs: 2000, voiceRequestMs: -5, audioStallMs: "x", textPrepMs: Infinity, other: 1 })));
  assert.equal(t.pictureMs, 2000);
  assert.equal(t.voiceRequestMs, DEFAULT_TIMEOUTS.voiceRequestMs);
  assert.equal(t.audioStallMs, DEFAULT_TIMEOUTS.audioStallMs);
  assert.equal(t.textPrepMs, DEFAULT_TIMEOUTS.textPrepMs);
  assert.deepEqual(timeouts(store("{not json")), { ...DEFAULT_TIMEOUTS });
});

test("withTimeout: a result in time passes through and the timer is cleared", async () => {
  let aborted = false;
  assert.equal(await withTimeout(Promise.resolve(7), 50, "x", () => { aborted = true; }), 7);
  await assert.rejects(withTimeout(Promise.reject(new Error("boom")), 50, "x"), /boom/);
  await new Promise((r) => setTimeout(r, 80));
  assert.equal(aborted, false, "no abort after an in-time result");
});

test("withTimeout: a wait that never ends is stopped with a clear message and aborts the request", async () => {
  let aborted = 0;
  const never = new Promise<number>(() => undefined);
  const t0 = Date.now();
  await assert.rejects(withTimeout(never, 40, "Reading this picture", () => { aborted++; }), (e: unknown) => {
    assert.ok(e instanceof TimeoutError);
    assert.match((e as Error).message, /Reading this picture did not finish within 40 ms; it was stopped\. Press Retry/);
    return true;
  });
  assert.ok(Date.now() - t0 < 1000);
  assert.equal(aborted, 1);
});

test("withTimeout: a late result after the limit is ignored (no second settle)", async () => {
  let release: (v: number) => void = () => undefined;
  const late = new Promise<number>((r) => { release = r; });
  const p = withTimeout(late, 20, "x");
  await assert.rejects(p, TimeoutError);
  release(1); // must not throw or change anything
  await new Promise((r) => setTimeout(r, 10));
});

test("stallDetector: moving audio and paused audio are never stalled; stuck audio is", () => {
  let now = 0;
  const d = stallDetector(1000, () => now);
  for (let i = 0; i < 10; i++) { now += 500; assert.equal(d.tick(false, i * 0.5), false, "moving"); }
  for (let i = 0; i < 10; i++) { now += 500; assert.equal(d.tick(true, 4.5), false, "paused (user) is not a stall"); }
  now += 500; assert.equal(d.tick(false, 4.5), false, "just resumed: clock restarted");
  now += 500; assert.equal(d.tick(false, 4.5), true, "no movement for 1 s while playing");
});

test("stallDetector: audio that never starts (position stays 0) is detected", () => {
  let now = 0;
  const d = stallDetector(3000, () => now);
  assert.equal(d.tick(false, 0), false);
  now = 2900; assert.equal(d.tick(false, 0), false);
  now = 3000; assert.equal(d.tick(false, 0), true);
});
