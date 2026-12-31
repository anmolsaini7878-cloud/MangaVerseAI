import { test } from "node:test";
import assert from "node:assert/strict";
import { normalizeForSpeech, splitSentences, splitIntoChunks, wordCount, speakableText, hasSpeakableContent } from "./textChunking.ts";

test("normalizeForSpeech collapses whitespace", () => {
  assert.equal(normalizeForSpeech("  a\n\t b   c "), "a b c");
  assert.equal(normalizeForSpeech(""), "");
});

test("splitSentences keeps punctuation incl Hindi danda", () => {
  const s = splitSentences("Hello world. How are you? नमस्ते। कैसे हो।");
  assert.ok(s.length >= 3);
  assert.ok(s.some((x) => x.includes("नमस्ते")));
});

test("splitIntoChunks groups sentences and respects maxLen", () => {
  const text = "One two three. Four five six. Seven eight nine. Ten eleven twelve.";
  const chunks = splitIntoChunks(text, 20);
  assert.ok(chunks.length > 1);
  for (const c of chunks) assert.ok(c.length <= 20, `chunk too long: ${c}`);
  // no content invented; concatenated words preserved
  const joined = chunks.join(" ").replace(/\s+/g, " ");
  for (const w of ["One", "two", "three.", "twelve."]) assert.ok(joined.includes(w), w);
});

test("splitIntoChunks hard-splits very long sentence", () => {
  const long = "word ".repeat(100).trim();
  const chunks = splitIntoChunks(long, 50);
  assert.ok(chunks.length > 1);
  for (const c of chunks) assert.ok(c.length <= 50);
});

test("wordCount", () => {
  assert.equal(wordCount("a b c"), 3);
  assert.equal(wordCount("   "), 0);
});

test("Japanese and Chinese text split at full-width sentence ends", () => {
  assert.deepEqual(splitSentences("私は行きます。今日は晴れ！本当？"), ["私は行きます。", "今日は晴れ！", "本当？"]);
  assert.deepEqual(splitSentences("我们走吧。好的！"), ["我们走吧。", "好的！"]);
});

test("speakableText drops decorative symbols but keeps every word", () => {
  assert.equal(speakableText("🎓 Tutorial → next · page ✨ now."), "Tutorial next page now.");
  assert.equal(speakableText("नमस्ते, Kael! क्या हाल है?"), "नमस्ते, Kael! क्या हाल है?");
  assert.equal(speakableText("私は 3 回行った。"), "私は 3 回行った。");
});

test("hasSpeakableContent rejects punctuation/emoji-only chunks", () => {
  assert.equal(hasSpeakableContent("…"), false);
  assert.equal(hasSpeakableContent("— !"), false);
  assert.equal(hasSpeakableContent("हाँ"), true);
  assert.equal(hasSpeakableContent("3"), true);
  assert.equal(hasSpeakableContent("。"), false);
});

test("a long sentence is split at a comma before a plain space", () => {
  const long = "The rain fell on the bridge for a long time, and the lantern in his hand kept trembling in the cold wind.";
  const chunks = splitIntoChunks(long, 60);
  assert.equal(chunks[0], "The rain fell on the bridge for a long time,");
  assert.equal(chunks.join(" "), long);
});

test("a quote that opens with dots is not cut after its opening mark", () => {
  assert.deepEqual(splitSentences('"... किसने कहा?" वो पूछता है।'), ['"... किसने कहा?"', "वो पूछता है।"]);
  assert.deepEqual(splitSentences("..."), ["..."]);
});

test("a full stop inside a number, a title or a label ends no sentence (26 Dec)", () => {
  assert.deepEqual(splitSentences("average views 1.9 हैं। Mr. Kim ने Vol. 3 Ch. 12 खोला। No. यह सच है।"),
    ["average views 1.9 हैं।", "Mr. Kim ने Vol. 3 Ch. 12 खोला।", "No.", "यह सच है।"]);
  assert.deepEqual(splitSentences("He has 3. She left... Then 1.08!"), ["He has 3.", "She left...", "Then 1.08!"]);
  const long = `${"क ".repeat(30)}3,149 chapters ${"ख ".repeat(30)}`;
  assert.ok(splitIntoChunks(long, 66).join(" ").includes("3,149 chapters"));
});
