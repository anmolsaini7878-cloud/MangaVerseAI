import { test } from "node:test";
import assert from "node:assert/strict";
import { placeToResume } from "./storyPlace.ts";

const pages = [1, 2, 3, 4, 7, 8];
test("a story continues at the saved page", () => {
  assert.equal(placeToResume({ current_segment: 0, current_page: 7 }, pages), 4);
  assert.equal(placeToResume({ current_segment: 5, current_page: 1 }, pages), 0);
});
test("a page without narration continues at the narrated page before it, never at page 1", () => {
  assert.equal(placeToResume({ current_segment: 9, current_page: 6 }, pages), 3);
  assert.equal(placeToResume({ current_segment: 40, current_page: 33 }, pages), 5);
});
test("places saved before the page number existed still work", () => {
  assert.equal(placeToResume({ current_segment: 2 }, pages), 2);
  assert.equal(placeToResume({ current_segment: 33, current_page: null }, pages), 5);
  assert.equal(placeToResume({ current_segment: -1 }, pages), 0);
  assert.equal(placeToResume({ current_segment: 3, current_page: 9 }, []), 0);
});
