import { test } from "node:test";
import assert from "node:assert/strict";
import {
  CONTROLS_HIDE_MS, LOCK_PREF_KEY, isTap, loadLockPreference, lockedKeyResult, narrationForPage,
  nextNarrationPage, saveLockPreference, shouldAutoHide,
} from "./readerControls.ts";

function memStore() {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), m };
}

test("lock preference is remembered and defaults to off", () => {
  const s = memStore();
  assert.equal(loadLockPreference(s), false);
  saveLockPreference(s, true);
  assert.equal(s.m.get(LOCK_PREF_KEY), "1");
  assert.equal(loadLockPreference(s), true);
  saveLockPreference(s, false);
  assert.equal(loadLockPreference(s), false);
  assert.equal(loadLockPreference(null), false);
  const broken = { getItem: () => { throw new Error("denied"); }, setItem: () => { throw new Error("denied"); } };
  assert.equal(loadLockPreference(broken), false);
  assert.doesNotThrow(() => saveLockPreference(broken, true));
});

test("locked: page keys do nothing, L unlocks, Escape is never blocked", () => {
  for (const k of ["ArrowRight", "ArrowLeft", " ", "1", "2", "3", "f", "0", "b", "PageDown"]) assert.equal(lockedKeyResult(k), "ignore", k);
  assert.equal(lockedKeyResult("l"), "unlock");
  assert.equal(lockedKeyResult("L"), "unlock");
  assert.equal(lockedKeyResult("Escape"), "browser");
});

test("tap vs swipe", () => {
  assert.equal(isTap(3, 4), true);
  assert.equal(isTap(60, 2), false);
  assert.equal(isTap(0, 30), false);
});

test("controls auto-hide only after inactivity and never while in use", () => {
  assert.equal(shouldAutoHide(1000 + CONTROLS_HIDE_MS - 1, 1000, false, false), false);
  assert.equal(shouldAutoHide(1000 + CONTROLS_HIDE_MS, 1000, false, false), true);
  assert.equal(shouldAutoHide(99999, 0, true, false), false);
  assert.equal(shouldAutoHide(99999, 0, false, true), false);
});

test("page narration: saved AI first, then the page's own text, else nothing", () => {
  const ai = [{ page_number: 2, narration: " Rain falls. ", script: [{ speaker: null, text: "Rain falls." }] }];
  const plain = [{ page_number: 2, text: "x", order: 0 }, { page_number: 3, text: "Second", order: 1 },
    { page_number: 3, text: "First", order: 0 }, { page_number: 4, text: "   " }];
  assert.deepEqual(narrationForPage(2, ai, plain), { text: "Rain falls.", script: [{ speaker: null, text: "Rain falls." }], source: "ai" });
  assert.deepEqual(narrationForPage(3, ai, plain), { text: "First\n\nSecond", script: null, source: "ocr" });
  assert.equal(narrationForPage(4, ai, plain), null);
  assert.equal(narrationForPage(9, ai, plain), null);
  const checked = [{ page_number: 7, narration: "Hi", warnings: ["Line 2 may be misread"], order_check: ["A sentence is repeated in the narration.", "Line 2 may be misread"] }];
  assert.deepEqual(narrationForPage(7, checked, [])?.warnings, ["Line 2 may be misread", "A sentence is repeated in the narration."]);
  assert.deepEqual(narrationForPage(5, [{ page_number: 5, narration: "Hi", script: [] }], []), { text: "Hi", script: null, source: "ai" });
});

test("continuous narration moves by the layout step and stops at the end", () => {
  assert.equal(nextNarrationPage(1, 10, 1), 2);
  assert.equal(nextNarrationPage(3, 10, 2), 5);
  assert.equal(nextNarrationPage(10, 10, 1), null);
  assert.equal(nextNarrationPage(9, 10, 2), null);
  assert.equal(nextNarrationPage(4, 10, 0), 5);
});
