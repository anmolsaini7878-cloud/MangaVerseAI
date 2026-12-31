import { test } from "node:test";
import assert from "node:assert/strict";
import { formatCountdown, quotaView } from "./geminiQuota.ts";

const rpd = {
  state: "exhausted" as const, quota_type: "RPD" as const, model: "gemini-3.6-flash",
  detected_at: "2026-12-07T20:00:00+00:00", reset_at: "2026-12-08T08:00:00+00:00",
  reset_basis: "estimate_pacific_midnight" as const, retry_after_seconds: null,
};

test("RPD: estimate in local time with a live countdown, labelled as an estimate", () => {
  const v = quotaView(rpd, Date.parse("2026-12-08T06:30:00Z"), "en-US", "Asia/Kolkata");
  assert.ok(v && v.kind === "exhausted");
  assert.equal(v.typeLabel, "Requests per day (RPD)");
  assert.match(v.resetLine!, /Dec 8, 2026, 1:30\s?PM/); // 08:00 UTC = 13:30 IST
  assert.match(v.resetLine!, /estimate/i);
  assert.equal(v.countdown, "Estimated time left: 1h 30m 00s");
});

test("DST: the same reset instant shows the right local wall clock", () => {
  // Midnight PDT (07:00 UTC) in New York during summer time = 03:00 EDT.
  const v = quotaView({ ...rpd, reset_at: "2026-07-02T07:00:00+00:00" }, Date.parse("2026-07-01T12:00:00Z"), "en-US", "America/New_York");
  assert.ok(v && v.kind === "exhausted");
  assert.match(v.resetLine!, /Jul 2, 2026, 3:00\s?AM/);
});

test("a limit whose time is over is no longer a warning, and no recovery is claimed", () => {
  assert.equal(quotaView(rpd, Date.parse("2026-12-08T09:00:00Z"), "en-US", "UTC"), null);
});

test("busy, no answer, no connection and a refused key each say what is wrong", () => {
  const at = { model: "gemini-3.6-flash", detected_at: "2026-12-08T08:05:00+00:00" };
  const title = (s: Parameters<typeof quotaView>[0]) => { const v = quotaView(s, Date.now(), "en-US", "UTC"); return v && "title" in v ? v.title : null; };
  assert.match(title({ state: "overloaded", ...at })!, /temporarily unavailable/); // a file of the previous version
  assert.match(title({ state: "overloaded", reason: "busy", ...at })!, /temporarily unavailable/);
  assert.match(title({ state: "overloaded", reason: "timeout", ...at })!, /not answering/);
  assert.match(title({ state: "overloaded", reason: "network", ...at })!, /cannot be reached/);
  assert.match(title({ state: "blocked", reason: "invalid_key", ...at })!, /refused the Gemini key/);
  assert.match(title({ state: "blocked", reason: "model_unavailable", ...at })!, /not available/);
});

test("RPM/TPM use Google's retry time, not the daily reset", () => {
  const v = quotaView({ ...rpd, quota_type: "TPM", reset_basis: "retry_info", retry_after_seconds: 12,
    reset_at: "2026-12-07T20:00:12+00:00" }, Date.parse("2026-12-07T20:00:02Z"), "en-US", "UTC");
  assert.ok(v && v.kind === "exhausted");
  assert.equal(v.typeLabel, "Tokens per minute (TPM)");
  assert.match(v.resetLine!, /retry after 12 s/);
  assert.doesNotMatch(v.resetLine!, /midnight/);
  assert.equal(v.countdown, "Retry in: 0m 10s");
});

test("missing information: no reset time is shown", () => {
  const v = quotaView({ state: "exhausted", quota_type: null, model: null, reset_at: null }, Date.now());
  assert.ok(v && v.kind === "exhausted");
  assert.equal(v.resetLine, null);
  assert.equal(v.countdown, null);
  assert.match(v.typeLabel, /Unknown/);
});

test("nothing wrong: nothing is shown", () => {
  assert.equal(quotaView({ state: "ok" }, Date.now()), null);
  assert.equal(formatCountdown(3725000), "1h 02m 05s");
});
