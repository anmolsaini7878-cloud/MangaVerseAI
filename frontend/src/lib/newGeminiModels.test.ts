import { test } from "node:test";
import assert from "node:assert/strict";
import { inTrouble, isNewGeminiModel, newModelBadges, offeredNewModels } from "./newGeminiModels.ts";

const labels = (...a: Parameters<typeof newModelBadges>) => newModelBadges(...a).map((b) => b.label);
const at = "2026-12-26T10:00:00Z";

test("an untried model claims nothing", () => {
  assert.deepEqual(labels(undefined), ["Text not verified", "Vision not verified", "Free on Google's price list, not tried with your key"]);
});
test("text, vision and free tier are said separately; text alone is never vision", () => {
  assert.deepEqual(labels({ text_verified: true, vision_verified: false, status: "vision_failed", last_tested: at }),
    ["Text verified", "Vision not verified", "Free-tier available", "Failed"]);
  assert.deepEqual(labels({ text_verified: true, status: "connected", last_tested: at }), ["Text verified", "Vision not verified", "Free-tier available"]);
  assert.deepEqual(labels({ text_verified: true, vision_verified: true, status: "vision_verified", last_tested: at }),
    ["Text verified", "Vision verified", "Free-tier available"]);
});
test("busy is temporary and ends with a later answer; a refusal is a failure; not free is said", () => {
  const busy = { status: "service_unavailable", last_tested: at };
  assert.equal(labels(busy).at(-1), "Temporarily unavailable");
  assert.equal(labels({ ...busy, text_verified: true }, false, "2026-12-26T11:00:00Z").length, 3);
  assert.equal(labels({ text_verified: false, vision_verified: false, status: "model_unavailable", last_tested: at }).at(-1), "Failed");
  const paid = newModelBadges({ text_verified: false, status: "not_free", last_tested: at });
  assert.equal(paid.at(-1)?.label, "Not free with this key");
  assert.ok(inTrouble(paid) && !inTrouble(newModelBadges(undefined)));
});
test("offered only when the backend knows them; the older models are untouched", () => {
  assert.deepEqual(offeredNewModels(["gemini-3.6-flash", "gemini-3.8-flash"]), []);
  assert.deepEqual(offeredNewModels(undefined), []);
  assert.equal(offeredNewModels(["gemini-3-flash-preview", "gemini-3.1-flash-lite"]).length, 2);
  for (const id of ["gemini-3.6-flash", "gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-4-hydrogen"]) assert.ok(!isNewGeminiModel(id));
});
