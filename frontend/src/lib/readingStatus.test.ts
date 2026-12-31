import { test } from "node:test";
import assert from "node:assert/strict";
import { readingStatus as s, readingStatusText } from "./readingStatus.ts";

test("nothing is called playing unless sound is playing", () => {
  const on = { reading: true, audio: "idle" as const };
  assert.equal(s({ ...on, audio: "playing" }), "playing");
  assert.equal(s({ ...on, audio: "playing", recovering: true, waiting: true }), "playing"); // the current page goes on during an outage
  for (const audio of ["idle", "loading", "paused", "stopped"] as const) {
    for (const waiting of [true, false]) for (const recovering of [true, false]) assert.notEqual(s({ reading: true, audio, waiting, recovering }), "playing");
  }
});

test("each state has its own words", () => {
  const on = { reading: true, audio: "idle" as const };
  assert.equal(s({ ...on, waiting: true, first: true }), "preparing");
  assert.equal(s({ ...on, waiting: true }), "waiting");
  assert.equal(s({ ...on, waiting: true, recovering: true }), "recovering");
  assert.equal(s({ ...on, held: true, waiting: true }), "paused");
  assert.equal(s({ ...on, held: true }), "ready"); // the answer came while paused
  assert.equal(s({ ...on, audio: "paused" }), "paused");
  assert.equal(s({ ...on, audio: "loading" }), "voice");
  assert.equal(s({ reading: false, audio: "idle", problem: true }), "problem");
  assert.equal(s({ reading: false, audio: "idle" }), "stopped");
  assert.match(readingStatusText("recovering"), /no sound yet, continues by itself/);
});
