import { test } from "node:test";
import assert from "node:assert/strict";
import { aheadNow, MAX_PICTURES_AHEAD, MAX_READY_S, MIN_READY_S, PICTURE_GROUP, REFILL_BELOW_S, readySeconds, readyTarget, speechSeconds } from "./prepareAhead.ts";

test("speech length from the text, nothing for no text", () => {
  assert.equal(Math.round(speechSeconds("x".repeat(152))), 10);
  assert.equal(speechSeconds(null), 0);
  assert.equal(speechSeconds("   "), 0);
});

test("the wanted buffer follows the slowest recent answer, within limits", () => {
  assert.equal(readyTarget([]), REFILL_BELOW_S);
  assert.equal(readyTarget([14, 33]), REFILL_BELOW_S);
  assert.equal(readyTarget([33, 120]), 300);
  assert.equal(readyTarget([500]), MAX_READY_S);
  assert.equal(readyTarget([132, 30, 30, 30, 30, 30]), REFILL_BELOW_S, "an old slow answer is forgotten");
  assert.equal(readyTarget([NaN, -1, Infinity]), REFILL_BELOW_S);
});

test("only speech without a gap counts as ready", () => {
  assert.equal(readySeconds([10, 0, 5, null, 100]), 15);
  assert.equal(readySeconds([null, 100]), 0);
});

test("asks while too little is ready, rests when enough is", () => {
  assert.equal(aheadNow(0, [], 24), 24);
  assert.equal(aheadNow(REFILL_BELOW_S - 1, [30], 24), 24);
  assert.equal(aheadNow(REFILL_BELOW_S, [30], 24), 0);
  assert.equal(aheadNow(REFILL_BELOW_S, [120], 24), 24, "slow answers: a longer buffer");
});

test("a 78-picture chapter: groups of 8 keep up with slow answers and need 10 requests", () => {
  // Simulation of the rule itself: 12 s of speech per picture, 60 s per answer.
  let ready = 0, asked = 0, requests = 0, stall = 0, first = true;
  while (asked < 78) {
    if (aheadNow(ready, [60], 24) === 0) { ready -= 1; continue; } // the voice reads on
    const spent = Math.min(ready, 60);
    if (!first) stall += 60 - spent;
    first = false;
    ready -= spent;
    const n = Math.min(8, 78 - asked);
    asked += n; ready += 12 * n; requests++;
  }
  assert.equal(requests, 10);
  assert.equal(stall, 0);
});

test("while answers take 55-90 s the ready speech stays between 3 and 6 minutes (one group's length over it at most)", () => {
  for (const [answer, perPicture] of [[55, 9], [70, 9], [90, 13]]) {
    let ready = 0, t = 0, asked = 0, low = Infinity, most = 0, full = false;
    const coming: { at: number; s: number }[] = [];
    const pictures = 200;
    for (; asked < pictures || coming.length; t++) {
      for (const c of coming.filter((x) => x.at <= t)) { ready += c.s; coming.splice(coming.indexOf(c), 1); }
      ready = Math.max(0, ready - 1);
      const ahead = ready / perPicture;
      // The loop's own request, and one beside it (preparation LANES = 2).
      while (asked < pictures && coming.length < 2 && ahead + 8 * coming.length <= MAX_PICTURES_AHEAD - PICTURE_GROUP && aheadNow(ready, [answer], 1)) {
        coming.push({ at: t + answer, s: 8 * perPicture }); asked += 8;
      }
      if (ready >= REFILL_BELOW_S) full = true; // the start is over
      if (full && asked < pictures) low = Math.min(low, ready);
      most = Math.max(most, ready);
    }
    assert.ok(low >= MIN_READY_S - 0.5 * answer, `${answer} s answers: lowest ${low}`);
    assert.ok(most <= MAX_READY_S + 16 * perPicture, `${answer} s answers: most ${most}`);
  }
});
