import { test } from "node:test";
import assert from "node:assert/strict";
import { mithiFirstPart, mithiParts, MITHI_MAX_PART_CHARS, startWaitMs } from "./mithiParts.ts";

const HI =
  "रात गहरी थी। काएल ने पुराने पुल पर धीरे से कदम रखा। उसके हाथ में एक छोटी लालटेन थी, जिसकी रोशनी हवा में काँप रही थी। " +
  "अचानक दूर से किसी के कदमों की आवाज़ आई। उसने साँस रोक ली और अँधेरे में ध्यान से देखने लगा। " +
  "फिर एक धीमी आवाज़ आई, रुको, मैं तुम्हारा दुश्मन नहीं हूँ। काएल ने लालटेन ऊपर उठाई और देखा कि सामने मीरा खड़ी थी।";

const norm = (s: string) => s.replace(/\s+/g, " ").trim();

test("nothing is lost, repeated or reordered", () => {
  for (const rtf of [0.1, 0.35, 1, 2]) {
    assert.equal(norm(mithiParts(HI, { rtf }).join(" ")), norm(HI));
  }
});

test("parts are whole sentences (end at sentence punctuation)", () => {
  for (const p of mithiParts(HI)) assert.match(p, /[।.!?]$/u, p);
});

test("first part is the first sentence, whatever the speed estimate", () => {
  assert.equal(mithiParts(HI, { rtf: 0.1 })[0], "रात गहरी थी।");
  assert.equal(mithiParts(HI, { rtf: 2 })[0], "रात गहरी थी।");
  assert.equal(mithiFirstPart(HI), "रात गहरी थी।");
});

test("parts grow while generation keeps ahead, capped at one utterance", () => {
  const fast = mithiParts(HI, { rtf: 0.1 });
  const slow = mithiParts(HI, { rtf: 1 });
  assert.ok(fast.length < slow.length, `${fast.length} < ${slow.length}`);
  assert.ok(fast.every((p) => p.length <= MITHI_MAX_PART_CHARS));
  // fast PC: after the short opener, parts grow (≤ 1.6× each) → few joins
  assert.ok(fast.length <= 5, String(fast.length));
  for (let i = 2; i < fast.length - 1; i++) assert.ok(fast[i].length <= fast[i - 1].length * 1.6 + 80);
});

test("a sentence longer than one utterance is split at a comma", () => {
  const long = `${"काएल ने धीरे से कदम रखा, ".repeat(16)}और रुक गया।`;
  const parts = mithiParts(long);
  assert.ok(parts.length >= 2);
  assert.ok(parts.every((p) => p.length <= MITHI_MAX_PART_CHARS));
  assert.match(parts[0], /,$/);
  assert.equal(norm(parts.join(" ")), norm(long));
});

test("emoji-only text yields no parts", () => {
  assert.deepEqual(mithiParts("🎓 → ✨"), []);
});

// Measured on the owner's PC: "Kael froze." = 0.84 s of audio, but the next
// 184-character sentence took 5.4 s to generate → ~4.5 s of silence.
const OPENING_THEN_LONG =
  "Kael froze. He could hear footsteps echoing down the long stone corridor behind him, slow and deliberate, " +
  "as if whoever followed knew there was nowhere left to run and wanted him to understand it.";

test("a long sentence after a short opening starts with a clause that is ready in time", () => {
  const parts = mithiParts(OPENING_THEN_LONG, { rtf: 0.5 });
  assert.equal(parts[0], "Kael froze.");
  // Its first clause only (≤ 80 chars), not the whole 184-character sentence.
  assert.ok(parts[1].length <= 80, parts[1]);
  assert.match(parts[1], /,$/, "ends at a clause boundary (natural pause), never mid-phrase");
  assert.equal(parts.join(" ").replace(/\s+/g, " "), OPENING_THEN_LONG, "every word kept, in order");
});

test("Hindi: a long sentence after a short one is split only at a clause break", () => {
  const t = "काएल रुक गया। तभी अचानक, उसे अपने पीछे लंबे पत्थर के गलियारे में धीमे और सधे हुए कदमों की आवाज़ सुनाई दी, जैसे कोई पीछा कर रहा हो।";
  const parts = mithiParts(t, { rtf: 0.5 });
  assert.equal(parts.join(" ").replace(/\s+/g, " "), t);
  assert.equal(parts[1], "तभी अचानक,");
  // First clause break beyond 80 characters: a fast PC keeps the sentence whole; a slower one
  // starts with that clause (27 Dec: whole, it was 3 s of silence after the opening).
  const late = "काएल रुक गया। उसे अपने पीछे लंबे पत्थर के गलियारे में धीमे और सधे हुए कदमों की आवाज़ सुनाई दे रही थी, जैसे पीछा करने वाला जानता हो कि अब भागने की कोई जगह नहीं बची।";
  assert.equal(mithiParts(late, { rtf: 0.1 })[1], late.slice("काएल रुक गया। ".length));
  assert.match(mithiParts(late, { rtf: 0.5 })[1], /,$/);
  assert.equal(norm(mithiParts(late, { rtf: 0.5 }).join(" ")), norm(late));
});

// 21 Dec: a long FIRST sentence (126 characters, 4.9 s to
// generate) starts with its first clause; nothing is cut or lost.
const LONG_FIRST = "बारिश की हल्की टपटपाहट के बीच, वो खिड़की के पास अपने phone को दोनों हाथों से थामे सोचता है, कि आज का दिन भी बाकी दिनों जैसा ही बीतेगा। फिर स्टेशन आया।";

test("a long first sentence starts with its first clause; every word kept", () => {
  for (const rtf of [0.1, 0.5, 2]) {
    const parts = mithiParts(LONG_FIRST, { rtf });
    assert.equal(parts[0], "बारिश की हल्की टपटपाहट के बीच,");
    assert.equal(norm(parts.join(" ")), norm(LONG_FIRST));
  }
  assert.equal(mithiFirstPart(LONG_FIRST), mithiParts(LONG_FIRST)[0], "prefetch matches what is spoken");
});

test("a long first sentence without a clause break in reach stays whole", () => {
  const t = "उसे अपने पीछे लंबे पत्थर के गलियारे में धीमे और सधे हुए कदमों की आवाज़ सुनाई दे रही थी जैसे कोई पीछा कर रहा हो। बस।";
  assert.equal(mithiParts(t)[0], "उसे अपने पीछे लंबे पत्थर के गलियारे में धीमे और सधे हुए कदमों की आवाज़ सुनाई दे रही थी जैसे कोई पीछा कर रहा हो।");
  assert.equal(mithiFirstPart(t), mithiParts(t)[0]);
});

test("a long sentence without any clause break is kept whole (never cut between words)", () => {
  const t = "Go. " + "Every single word of this very long sentence keeps flowing on and on without any comma or dash anywhere at all until it ends.";
  const parts = mithiParts(t, { rtf: 0.5 });
  assert.deepEqual(parts, ["Go.", t.slice(4)]);
});

test("a label and its number stay together ('views: 1', 26 Dec)", () => {
  const parts = mithiParts("\"Chapter 1385, 1384, 1383, 1380, 1379: comments: 1, views: 1\" बाकी के chapters की list पर भी वही नज़ारा है।");
  assert.ok(parts.length > 1 && !parts.some((p) => /:$/.test(p)), parts.join(" | "));
});

test("the opening waits for every later part, not only the second (26 Dec)", () => {
  const none = () => 0;
  // 2 s opening, 20 characters; this PC makes 1 s of audio in 1.2 s.
  assert.equal(startWaitMs([20, 10], 2, 1.2, none), 0); // the second is ready in time
  assert.equal(Math.round(startWaitMs([20, 40], 2, 1.2, none)), 2800);
  assert.equal(Math.round(startWaitMs([20, 10, 100], 2, 1.2, none)), 10200); // the third is not: only this was missed
  assert.equal(Math.round(startWaitMs([20, 10, 100], 2, 1.2, none, 2)), 9000); // the second is there already
  assert.equal(startWaitMs([20, 40, 100, 200], 2, 0.3, none), 0); // a fast PC never waits
  assert.equal(Math.round(startWaitMs([20, 40], 2, 1.2, () => 500)), 2300); // the natural pause counts
  assert.equal(startWaitMs([20], 2, 5, none), 0);
  assert.equal(startWaitMs([20, 40], 0, 5, none), 0);
});

// 27 Dec: 17 s of silence inside one page. Playback is worked out here from the plan:
// parts are generated one after the other, each while the ones before it are heard.
// The start waits for what is late, at most START_WAIT_CAP_MS (3 s, about 45 letters).
const worstSilence = (parts: string[], rtf: number) => {
  let made = 0, heard = parts[0].length + 45, worst = 0;
  for (const p of parts.slice(1)) { made += rtf * p.length; worst = Math.max(worst, made - heard); heard = Math.max(heard, made) + p.length; }
  return worst / 15; // seconds (about 15 letters a second)
};
const LONG_SENTENCES = "वह रुका। " + ("उसने धीरे से भारी दरवाज़ा खोला, अंदर झाँककर देखा कि उस पुराने कमरे में कोई है या नहीं, और फिर लालटेन ऊपर उठाई, " +
  "क्योंकि पिछली रात की आवाज़ें अब भी उसके कानों में गूँज रही थीं। ").repeat(5);

test("no later part is late on a busy PC, and nothing is lost", () => {
  for (const rtf of [0.4, 0.55, 0.7]) {
    const parts = mithiParts(LONG_SENTENCES, { rtf });
    assert.equal(norm(parts.join(" ")), norm(LONG_SENTENCES));
    assert.ok(worstSilence(parts, rtf) < 0.5, `rtf ${rtf}: ${worstSilence(parts, rtf)} s`);
  }
});

test("once enough voice is ahead, sentences stay whole", () => {
  const parts = mithiParts(LONG_SENTENCES, { rtf: 0.4 });
  for (const p of parts.slice(5)) assert.match(p, /।$/u, p);
});

test("a first break far away is used when the whole sentence would be waited for", () => {
  const t = "पृष्ठ एक। उसने धीरे से भारी दरवाज़ा खोला और अंदर झाँककर देखा कि उस पुराने कमरे में कोई उसका इंतज़ार कर रहा है या नहीं, क्योंकि पिछली रात की आवाज़ें अब भी उसके कानों में गूँज रही थीं।";
  const slow = mithiParts(t, { rtf: 0.6 });
  assert.equal(norm(slow.join(" ")), t);
  assert.match(slow[1], /नहीं,$/u);
  assert.equal(mithiParts(t, { rtf: 0.1 }).length, 2, "a fast PC keeps it whole");
});

test("a page prepared ahead keeps its sentences whole: the voice before it gives the time", () => {
  const fresh = mithiParts(LONG_SENTENCES, { rtf: 0.6 }), later = mithiParts(LONG_SENTENCES, { rtf: 0.6, ahead: 900 });
  assert.ok(later.length < fresh.length, `${later.length} < ${fresh.length}`);
  for (const p of later.slice(2)) assert.match(p, /।$/u, p);
  assert.equal(later[0], fresh[0], "the first part never depends on it");
  assert.equal(norm(later.join(" ")), norm(LONG_SENTENCES));
});
