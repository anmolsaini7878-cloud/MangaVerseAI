import assert from "node:assert/strict";
import { test } from "node:test";
import { afterLetters, goOnAt, HeardText, lettersOf, restOf, textCheck } from "./heard.ts";
import { paragraphScript } from "./bookScript.ts";
import { prepareSpeech } from "./speechHints.ts";
import { splitIntoChunks, speakableText } from "./textChunking.ts";

const plain = (t: string) => prepareSpeech(t, "en", []);

/** Speaks chunk by chunk and gives the position after each. */
function run(text: string, script: ReturnType<typeof paragraphScript> | null, say: (t: string) => string, max = 60) {
  const h = new HeardText(text, script, say);
  const out: number[] = [];
  (script ? script.map((p) => p.text) : [text]).forEach((part, k) => {
    let n = 0;
    for (const c of splitIntoChunks(speakableText(say(part)), max)) { n += lettersOf(c).length; out.push(h.at(k, n) ?? -1); }
  });
  return out;
}

test("every heard place is a sentence start, nothing is lost or doubled", () => {
  const text = "The gate opened. Mira ran, and she did not look back! “Wait,” said the guard. “You forgot your coat.” Nobody answered. It was 3.5 miles to Mr. Kim's house.";
  for (const script of [null, paragraphScript(text)]) {
    const at = run(text, script, plain).filter((n) => n > 0);
    assert.ok(at.length > 2);
    assert.equal(at[at.length - 1], text.length);
    for (const n of at) {
      const rest = restOf(text, script, n);
      assert.equal(lettersOf(text.slice(0, n) + rest.text), lettersOf(text));
      if (rest.script) assert.equal(lettersOf(rest.script.map((p) => p.text).join("")), lettersOf(rest.text));
      if (n < text.length) assert.match(rest.text, script ? /^(?:[“A-Z]|said the guard)/ : /^[“A-Z]/); // after a quoted line, too
    }
  }
});

test("a sentence that was only half spoken is said again", () => {
  const text = "One short line. " + "A very long sentence that goes on and on, with a clause, and another clause, and one more clause until it finally ends here.";
  const h = new HeardText(text, null, plain);
  assert.equal(h.at(0, lettersOf("One short line").length + 20), text.indexOf("A very"));
  assert.equal(h.at(0, lettersOf(text).length - 1), null);
  assert.equal(h.at(0, lettersOf(text).length), text.length);
});

test("Hindi, Japanese, Chinese", () => {
  for (const text of ["दरवाज़ा खुला। मीरा भागी! वह रुकी नहीं।", "門が開いた。「待って！」と彼は言った。誰も答えなかった。", "门开了。他说：“等一下！”没有人回答。"]) {
    const h = new HeardText(text, null, (t) => t);
    const first = afterLetters(text, lettersOf(text.split(/[।。]/)[0]).length);
    assert.equal(h.at(0, lettersOf(text.slice(0, first)).length), first);
    assert.ok(!/^[।。！”」]/.test(text.slice(first)), text.slice(first));
  }
  assert.equal("門が開いた。「待って！」と".slice(afterLetters("門が開いた。「待って！」と", 5)), "「待って！」と");
});

test("names said another way do not move the place", () => {
  const text = "Zeref smiled. Zeref left the room. Then it was quiet.";
  const say = (t: string) => prepareSpeech(t, "en", [{ term: "Zeref", say_as: "Zeh reff the great" }]);
  const h = new HeardText(text, null, say);
  assert.equal(h.at(0, lettersOf(say("Zeref smiled.")).length), text.indexOf("Zeref left"));
  assert.equal(h.at(0, lettersOf(say("Zeref smiled. Zeref left the room.")).length), text.indexOf("Then"));
});

test("a script with other words than the text gives no place", () => {
  const h = new HeardText("One. Two.", [{ speaker: null, text: "Something else." }], plain);
  assert.equal(h.at(0, 99), null);
  assert.equal(restOf("One. Two.", [{ speaker: null, text: "Something else." }], 5).script, null);
});

test("a saved place counts only for the same text", () => {
  const text = "One line. Two lines. Three lines.";
  const at = text.indexOf("Two");
  assert.equal(goOnAt(text, { offset: at, check: textCheck(text) }), at);
  assert.equal(goOnAt(text.replace(/ /g, "\n"), { offset: at, check: textCheck(text) }), at);
  assert.equal(goOnAt("One line. Two lines! Four lines.", { offset: at, check: textCheck(text) }), 0);
  assert.equal(goOnAt(text, { offset: 9999, check: textCheck(text) }), text.length);
  assert.equal(goOnAt(text, { offset: -4, check: textCheck(text) }), 0);
  assert.equal(goOnAt(text, { offset: at }), 0);
  assert.equal(goOnAt(text, null), 0);
  assert.equal(goOnAt(text, { offset: Number.NaN, check: textCheck(text) }), 0);
});
