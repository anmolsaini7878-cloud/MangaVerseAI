import { test } from "node:test";
import assert from "node:assert/strict";
import { bestVoice, rankVoices, voiceTier } from "./voiceQuality.ts";

const V = (name: string, lang: string, localService = false) => ({ name, lang, localService });
const voices = [
  V("Microsoft David - English (United States)", "en-US", true),
  V("Google US English", "en-US"),
  V("Microsoft Ava Multilingual Online (Natural) - English (United States)", "en-US"),
  V("Microsoft Jenny Online (Natural) - English (United States)", "en-US"),
  V("Google हिन्दी", "hi-IN"),
  V("Microsoft स्वरा Online (Natural) - Hindi (India)", "hi-IN"),
  V("Microsoft 晓晓 Online (Natural) - Chinese (Mandarin, Simplified)", "zh-CN"),
  V("Google 粤語（香港）", "zh-HK"),
];

test("tiers", () => {
  assert.equal(voiceTier(voices[0]), "basic");
  assert.equal(voiceTier(voices[1]), "good");
  assert.equal(voiceTier(voices[3]), "natural");
});

test("natural voices win; multilingual preferred for English/Hinglish", () => {
  assert.match(bestVoice(voices, "en")!.name, /Ava Multilingual/);
  assert.match(bestVoice(voices, "hi")!.name, /स्वरा/);
  // Offline desktop voice before Chrome's network voice (pause/resume works).
  assert.deepEqual(rankVoices(voices, "en").slice(2).map((v) => v.name.split(" ")[1]), ["David", "US"]);
});

test("never picks a wrong-language voice; none when missing", () => {
  assert.match(bestVoice(voices, "zh")!.name, /晓晓/);
  assert.equal(bestVoice(voices, "ja"), null);
  assert.equal(bestVoice(voices, "es"), null);
});

test("offline: offline voices come first", () => {
  assert.match(bestVoice(voices, "en", false)!.name, /David/);
  assert.equal(bestVoice(voices, "hi", false)!.name.length > 0, true); // still a Hindi voice, never English
  assert.equal(bestVoice(voices, "hi", false)!.lang, "hi-IN");
});
