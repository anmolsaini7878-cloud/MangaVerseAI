import { test } from "node:test";
import assert from "node:assert/strict";
import { nextAiPageToPrepare } from "./aiPrefetch.ts";

const has = (...pages: number[]) => new Set(pages);

test("the page being read is prepared first", () => {
  assert.equal(nextAiPageToPrepare({ currentPage: 4, totalPages: 30, prepared: has(), ahead: 2 }), 4);
});

test("then the next pages, in order, up to `ahead`", () => {
  assert.equal(nextAiPageToPrepare({ currentPage: 4, totalPages: 30, prepared: has(4), ahead: 2 }), 5);
  assert.equal(nextAiPageToPrepare({ currentPage: 4, totalPages: 30, prepared: has(4, 5), ahead: 2 }), 6);
  assert.equal(nextAiPageToPrepare({ currentPage: 4, totalPages: 30, prepared: has(4, 5, 6), ahead: 2 }), "wait");
});

test("a cached later page never makes it skip a missing earlier one", () => {
  assert.equal(nextAiPageToPrepare({ currentPage: 1, totalPages: 30, prepared: has(1, 3), ahead: 2 }), 2);
});

test("never beyond the last page; done when every page exists", () => {
  assert.equal(nextAiPageToPrepare({ currentPage: 29, totalPages: 30, prepared: has(29), ahead: 2 }), 30);
  const all = new Set(Array.from({ length: 3 }, (_, i) => i + 1));
  assert.equal(nextAiPageToPrepare({ currentPage: 3, totalPages: 3, prepared: all, ahead: 2 }), "done");
  assert.equal(nextAiPageToPrepare({ currentPage: 3, totalPages: 3, prepared: has(2, 3), ahead: 2 }), "wait");
  assert.equal(nextAiPageToPrepare({ currentPage: 1, totalPages: 0, prepared: has(), ahead: 2 }), "done");
});
