import { test } from "node:test";
import assert from "node:assert/strict";
import { advance, move, newItem, pageDone, remainingPages, remove, resetAll } from "./queueModel.ts";
import type { QueueState } from "../services/v2Api.ts";

const q3 = (): QueueState => ({
  index: 0, repeat_queue: false,
  items: [
    newItem({ kind: "range", page_start: 1, page_end: 3, label: "A" }),
    newItem({ kind: "page", page_start: 7, page_end: 7, label: "B" }),
    newItem({ kind: "text", text: "hello", label: "C" }),
  ],
});

test("range resumes after finished pages", () => {
  let q = q3();
  q = pageDone(q);
  assert.deepEqual(remainingPages(q.items[0]), [2, 3]);
});

test("advance goes to next item, then stops at the end", () => {
  let q = q3();
  for (const expected of [1, 2]) { const r = advance(q); assert.equal(r.play, true); q = r.state; assert.equal(q.index, expected); }
  const end = advance(q);
  assert.equal(end.play, false);
  assert.ok(end.state.items.every((x) => x.status === "done"));
});

test("item repeat replays the same item from its start", () => {
  let q = q3();
  q.items[0] = { ...q.items[0], repeat: true };
  q = pageDone(pageDone(q));
  const r = advance(q);
  assert.equal(r.play, true);
  assert.equal(r.state.index, 0);
  assert.deepEqual(remainingPages(r.state.items[0]), [1, 2, 3]);
});

test("queue repeat restarts from the top", () => {
  let q = { ...q3(), repeat_queue: true, index: 2 };
  const r = advance(q);
  assert.equal(r.play, true);
  assert.equal(r.state.index, 0);
  assert.ok(r.state.items.every((x) => x.status === "pending"));
});

test("reorder keeps the current pointer on the same item", () => {
  const q = { ...q3(), index: 1 }; // current = B
  const m = move(q, 1, 0);
  assert.equal(m.items[m.index].label, "B");
  assert.deepEqual(m.items.map((x) => x.label), ["B", "A", "C"]);
  assert.equal(move(q, 0, 9), q); // out of range is a no-op
});

test("remove before current shifts the pointer; removing last leaves empty queue", () => {
  const q = { ...q3(), index: 2 };
  const r = remove(q, 0);
  assert.equal(r.items[r.index].label, "C");
  let e: QueueState = { ...q3() };
  e = remove(remove(remove(e, 0), 0), 0);
  assert.equal(e.items.length, 0);
  assert.equal(e.index, 0);
});

test("resetAll clears progress", () => {
  const q = resetAll(pageDone({ ...q3() }));
  assert.equal(q.items[0].progress, 0);
});
