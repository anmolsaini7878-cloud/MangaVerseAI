import { test } from "node:test";
import assert from "node:assert/strict";
import { formatDuration, groupByDay, percent, relativeTime } from "./statsFormat.ts";

test("durations read naturally", () => {
  assert.equal(formatDuration(0), "0 min");
  assert.equal(formatDuration(30), "< 1 min");
  assert.equal(formatDuration(90), "2 min");
  assert.equal(formatDuration(3600), "1 h");
  assert.equal(formatDuration(5430), "1 h 31 min");
});

test("relative time", () => {
  const now = Date.parse("2026-12-07T12:00:00Z");
  assert.equal(relativeTime(null, now), "never");
  assert.equal(relativeTime("2026-12-07T11:59:30Z", now), "just now");
  assert.equal(relativeTime("2026-12-07T11:00:00Z", now), "1 h ago");
  assert.equal(relativeTime("2026-12-06T11:00:00Z", now), "yesterday");
  assert.equal(relativeTime("2026-12-01T12:00:00Z", now), "6 days ago");
  assert.equal(relativeTime("nonsense", now), "unknown");
});

test("history grouped by day keeps order", () => {
  const g = groupByDay([
    { at: "2026-12-07T10:00:00" }, { at: "2026-12-07T09:00:00" }, { at: "2026-12-05T09:00:00" }, {},
  ]);
  assert.equal(g.length, 3);
  assert.equal(g[0].items.length, 2);
  assert.equal(g[2].day, "Unknown date");
});

test("percent is clamped and safe", () => {
  assert.equal(percent(3, 0), 0);
  assert.equal(percent(5, 4), 100);
  assert.equal(percent(1, 3), 33);
});
