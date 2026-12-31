import test from "node:test";
import assert from "node:assert/strict";
import { voiceMisfit, withoutUnsayable } from "./voiceFit.ts";
import { prepareSpeech } from "./speechHints.ts";

test("a voice is handed only text it can say", () => {
  for (const [text, voice] of [
    ["वो confident मुस्कान के साथ mission पर गया", "hi"], ["The whole page is in English.", "hi"], ["The hero runs.", "en"],
    ["El héroe corre.", "es"], ["彼は走る。", "ja"], ["他跑了。", "zh"], ["그는 달린다.", "ko"], ["HP 50!", "ko"], ["...!?", "en"], ["", "hi"],
    ["He is called 斉藤 by everyone in this town.", "en"], ["x", "mithi-unknown"],
  ] as const) assert.equal(voiceMisfit(text, voice), null, `${voice}: ${text}`);
  for (const [text, voice, says] of [
    ["彼は走る。", "hi", /Japanese.*Hindi voice/], ["그는 달린다.", "hi", /Korean/], ["他跑了很远。", "en", /Chinese.*English voice/],
    ["वो भागता है।", "en", /Hindi.*English voice/], ["वो भागता है।", "ja", /Hindi/], ["그는 달린다.", "zh", /Korean/],
  ] as const) assert.match(voiceMisfit(text, voice) ?? "", says, `${voice}: ${text}`);
});

test("a foreign name left in the text is not spoken as 'chinese character'", () => {
  assert.deepEqual(withoutUnsayable("मुख्य किरदार ने 斉藤 की ओर देखा।", "hi"), { text: "मुख्य किरदार ने की ओर देखा।", left: ["斉藤"] });
  assert.deepEqual(withoutUnsayable("斉藤は走る。", "ja"), { text: "斉藤は走る。", left: [] });
  assert.equal(prepareSpeech("उसने 斉藤 को देखा", "hi", [{ term: "斉藤", say_as: "सैतो" } as never]), "उसने सैतो को देखा");
});
