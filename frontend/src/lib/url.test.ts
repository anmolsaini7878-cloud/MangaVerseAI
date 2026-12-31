import { test } from "node:test";
import assert from "node:assert/strict";
import { joinApiUrl } from "./url.ts";

const BASE = "http://127.0.0.1:8000";

test("joins a backend-relative path exactly once", () => {
  assert.equal(
    joinApiUrl(BASE, "/api/story/session/abc/segments"),
    "http://127.0.0.1:8000/api/story/session/abc/segments",
  );
});

test("adds the missing leading slash", () => {
  assert.equal(joinApiUrl(BASE, "api/health"), "http://127.0.0.1:8000/api/health");
});

test("leaves absolute URLs untouched", () => {
  const absolute = "http://127.0.0.1:8000/api/story/session/abc/segments";
  assert.equal(joinApiUrl(BASE, absolute), absolute);
});

test("never produces the double-prefix URL from the reported bug", () => {
  const absolute = "http://127.0.0.1:8000/api/story/session/91701f1a/segments";
  const result = joinApiUrl(BASE, absolute);
  assert.equal(result, absolute);
  assert.ok(!result.includes("8000http"));
});

test("tolerates a trailing slash on the base", () => {
  assert.equal(joinApiUrl(`${BASE}/`, "/api/health"), `${BASE}/api/health`);
});

test("keeps empty input empty", () => {
  assert.equal(joinApiUrl(BASE, ""), "");
});
