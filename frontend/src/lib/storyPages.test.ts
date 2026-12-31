import test from "node:test";
import assert from "node:assert/strict";
import { previousStoryPage } from "./storyPages.ts";

test("Story Prev: always the page before, also one without narration", () => {
  assert.equal(previousStoryPage({ page_number: 4 }), 3);
  assert.equal(previousStoryPage({ page_number: 20 }), 19);
});
test("Story Prev: there is nothing before page 1, nor on the end screen", () => {
  assert.equal(previousStoryPage({ page_number: 1 }), null);
  assert.equal(previousStoryPage(null), null);
});
