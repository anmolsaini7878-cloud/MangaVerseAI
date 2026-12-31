import { test } from "node:test";
import assert from "node:assert/strict";
import { expectVoice, forgetVoice, itemFor, setTimelineSender, silence, stageText, timeline, voiceStarted } from "./narrationTimeline.ts";

test("each stage has its own words; only the Gemini stage says Gemini is waited for", () => {
  assert.equal(stageText({ stage: "gemini", seconds: 43.6, attempt: 3 }), "Waiting for Gemini: 43 s · attempt 3");
  assert.equal(stageText({ stage: "gemini", seconds: 43.6, attempt: 3 }, 2), "Waiting for Gemini: 45 s · attempt 3");
  assert.match(stageText({ stage: "local", seconds: 1, attempt: 0 })!, /^Preparing on this computer: 1 s/);
  assert.match(stageText({ stage: "queued", seconds: 10, attempt: 1 })!, /turn to be sent: 10 s · attempt 2/);
  for (const stage of ["local", "queued"] as const) assert.doesNotMatch(stageText({ stage, seconds: 5, attempt: 1 })!, /Waiting for Gemini/);
  assert.match(stageText({ stage: "pause", seconds: 2, attempt: 1 })!, /attempt 1\. Short pause before attempt 2/);
  assert.equal(stageText({ stage: "none", seconds: 0, attempt: 2 }), null);
  assert.equal(stageText(null), null);
});

test("the first sound is logged once, for the item it belongs to", () => {
  const got: [string, string, number | undefined][] = [];
  setTimelineSender((e, i, m) => got.push([e, i, m.seconds]));
  const a = itemFor("magic", "s", "b1-32");
  expectVoice(a, 1000); voiceStarted(3500); voiceStarted(4000);
  assert.deepEqual(got, [["voice_requested", a, undefined], ["voice_start", a, 2.5]]);
  expectVoice(a, 1000); forgetVoice(); voiceStarted(2000);
  assert.equal(got.length, 3);
  setTimelineSender(() => { throw new Error("offline"); });
  timeline("play_click", a); // never throws
  setTimelineSender(null);
});

test("silence in the middle of a page is written down with its reason (27 Dec)", () => {
  const said: [string, string, number | undefined, string | undefined][] = [];
  setTimelineSender((e, i, m) => { said.push([e, i, m.seconds, m.code]); });
  const item = itemFor("story", "abc", 37);
  silence(9000, 0, "voice_not_ready"); // nothing was heard yet
  expectVoice(item, 0); voiceStarted(400);
  silence(700, 370, "audio_start"); // a normal breath
  silence(7000, 370, "voice_not_ready");
  timeline("play_click", item);
  silence(60_000, 0, "next_page"); // the listener's own pause before the click
  setTimelineSender(null);
  assert.deepEqual(said.filter((x) => x[0] === "silence"), [["silence", item, 6.6, "voice_not_ready"]]);
});
