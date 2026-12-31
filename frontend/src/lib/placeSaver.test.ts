import assert from "node:assert/strict";
import { test } from "node:test";
import { PlaceSaver } from "./placeSaver.ts";
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

test("one write at a time, the newest place last", async () => {
  const done: number[] = [];
  let open = 0, most = 0;
  const s = new PlaceSaver<number>(async (n) => { open++; most = Math.max(most, open); await wait(n === 1 ? 40 : 2); open--; done.push(n); });
  for (let n = 1; n <= 50; n++) s.save(n);
  await wait(90);
  assert.deepEqual(done, [1, 50]);
  assert.equal(most, 1);
});

test("many small steps are one write; leaving writes at once", async () => {
  const done: [number, boolean][] = [];
  const s = new PlaceSaver<number>(async (n, leaving) => { done.push([n, leaving]); }, 40);
  for (let n = 1; n <= 9; n++) s.save(n, true);
  assert.equal(done.length, 0);
  await wait(70);
  assert.deepEqual(done, [[9, false]]);
  s.save(10, true);
  s.flush();
  s.flush();
  await wait(60);
  assert.deepEqual(done, [[9, false], [10, true]]);
});

test("a failed write does not stop the next", async () => {
  let n = 0;
  const s = new PlaceSaver<number>(async () => { if (!n++) throw new Error("offline"); });
  s.save(1); await wait(5); s.save(2); await wait(5);
  assert.equal(n, 2);
});

// 29 Dec: on a slow computer the page was reloaded while the save was still on its
// way; the browser drops such a request and the book opened at an older paragraph.
test("leaving while a write is still on its way sends that place again, once", async () => {
  const sent: [number, boolean][] = [];
  const s = new PlaceSaver<number>(async (n, leaving) => { sent.push([n, leaving]); await wait(30); });
  s.save(1);
  s.flush();
  s.flush();
  assert.deepEqual(sent, [[1, false], [1, true]]);
  await wait(50);
  s.flush();                                  // written: nothing left to send
  assert.equal(sent.length, 2);
  s.save(2); s.save(3);
  s.flush();                                  // the newest only, not the one before it
  await wait(50);
  assert.deepEqual(sent.slice(2), [[2, false], [3, true]]);
});
