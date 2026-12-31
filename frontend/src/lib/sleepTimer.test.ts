import { test } from "node:test";
import assert from "node:assert/strict";
import { remainingLabel, shouldFire, SLEEP_OFF, startEndOfPage, startMinutes } from "./sleepTimer.ts";

test("minutes timer fires only at/after the deadline (wall clock)", () => {
  const s = startMinutes(10, 1_000);
  assert.equal(shouldFire(s, 1_000 + 599_999), false);
  assert.equal(shouldFire(s, 1_000 + 600_000), true);
  // A throttled background tab that checks late still fires.
  assert.equal(shouldFire(s, 1_000 + 3_600_000), true);
});

test("end-of-page fires only when a page has ended", () => {
  const s = startEndOfPage();
  assert.equal(shouldFire(s, Date.now(), false), false);
  assert.equal(shouldFire(s, Date.now(), true), true);
});

test("off never fires; labels are readable; minutes are clamped", () => {
  assert.equal(shouldFire(SLEEP_OFF, Number.MAX_SAFE_INTEGER, true), false);
  assert.equal(remainingLabel(startMinutes(5, 0), 0), "5:00");
  assert.equal(remainingLabel(startMinutes(5, 0), 61_000), "3:59");
  assert.equal(remainingLabel(startEndOfPage(), 0), "after this page");
  assert.equal(remainingLabel(startEndOfPage(), 0, "section"), "after this section");
  assert.equal(startMinutes(0, 0).minutes, 1);
  assert.equal(startMinutes(9999, 0).minutes, 240);
});
