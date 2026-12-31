import { test } from "node:test";
import assert from "node:assert/strict";
import { howItEnded, isRead } from "./narrationFlow.ts";

const done = { speakable: true, current: true, state: "idle", error: null } as const;

test("a text spoken to its end is read", () => {
  assert.deepEqual(howItEnded(done), { how: "finished" });
  assert.equal(isRead(howItEnded(done)), true);
});

test("a text without a word to speak is done too: reading never stands still at it", () => {
  assert.deepEqual(howItEnded({ ...done, speakable: false }), { how: "nothing" });
  assert.equal(isRead({ how: "nothing" }), true);
});

test("a voice that failed never counts as read, and says why", () => {
  const s = howItEnded({ ...done, state: "stopped", error: "No Hindi voice" });
  assert.deepEqual(s, { how: "failed", why: "No Hindi voice" });
  assert.equal(isRead(s), false);
});

test("Stop never counts as read", () => {
  assert.deepEqual(howItEnded({ ...done, state: "stopped" }), { how: "interrupted" });
  assert.equal(isRead({ how: "interrupted" }), false);
});

test("other speech that took its place never counts as read, whatever that speech is doing", () => {
  for (const state of ["idle", "loading", "playing", "paused", "stopped"] as const) {
    assert.deepEqual(howItEnded({ ...done, current: false, state }), { how: "interrupted" });
  }
  assert.deepEqual(howItEnded({ ...done, state: "playing" }), { how: "interrupted" });
});
