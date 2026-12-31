import { test } from "node:test";
import assert from "node:assert/strict";
import { clearProblem, isSharedProblem, loadProblem, saveProblem, VOICE_ACTIVE_MS } from "./activeProblem.ts";

function mem() {
  const m = new Map<string, string>();
  return { m, getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) };
}
const T = 1_000_000_000;

test("active: the same warning is there after every refresh", () => {
  const s = mem();
  saveProblem("magic:a", { kind: "page", at: "b1-5", message: "unusable reply" }, T, s);
  for (let i = 0; i < 3; i++) assert.equal(loadProblem("magic:a", T + i * 86_400_000, s)?.at, "b1-5");
  assert.equal(loadProblem("magic:b", T, s), null, "another chapter has no warning");
});

test("solved: a refresh does not bring it back", () => {
  const s = mem();
  saveProblem("story:a", { kind: "page", at: "3", message: "x" }, T, s);
  clearProblem("story:a", s);
  for (let i = 0; i < 3; i++) assert.equal(loadProblem("story:a", T, s), null);
  assert.equal(s.m.size, 0);
});

test("nothing wrong: a refresh shows and writes nothing", () => {
  const s = mem();
  assert.equal(loadProblem("book:a", T, s), null);
  assert.equal(s.m.size, 0);
});

test("an old voice problem is history; damaged data is no warning", () => {
  const s = mem();
  saveProblem("book:a", { kind: "voice", at: "1:4", message: "x" }, T, s);
  assert.ok(loadProblem("book:a", T + VOICE_ACTIVE_MS - 1, s));
  assert.equal(loadProblem("book:a", T + VOICE_ACTIVE_MS, s), null);
  assert.equal(loadProblem("book:a", T, s), null, "gone for good");
  for (const bad of ["{", "null", "{\"kind\":\"page\"}", "[]"]) {
    s.setItem("mv.problem.x", bad);
    assert.equal(loadProblem("x", T, s), null);
    assert.equal(s.m.size, 0);
  }
});

test("Gemini-wide problems are left to the backend's live state", () => {
  for (const c of ["service_unavailable", "timeout", "network_unavailable", "quota_exhausted", "rate_limited", "invalid_key", "no_consent"]) assert.ok(isSharedProblem(c), c);
  for (const c of ["json_parse_failed", "bad_shape", "blocked_by_safety", null]) assert.ok(!isSharedProblem(c), String(c));
});
