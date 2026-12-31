import { test } from "node:test";
import assert from "node:assert/strict";
import { entriesForVoice, entryAppliesTo, hindiAbbreviations, hindiSpeechRules, isDevanagariText, oneNounOnce, prepareSpeech } from "./speechHints.ts";

const auto = {
  hi: [{ term: "Fang Yue", say_as: "फ़ांग युए" }, { term: "Xiao Lan", say_as: "श्याओ लान" }],
  en: [{ term: "Fang Yue", say_as: "Fahng Yoo-eh" }, { term: "Xiao Lan", say_as: "Shyow Lahn" }],
};

test("each voice gets its own automatic names; English never receives Devanagari", () => {
  const text = "Fang Yue looked at Xiao Lan.";
  assert.equal(prepareSpeech(text, "hi", entriesForVoice("hi", auto, [])), "फ़ांग युए looked at श्याओ लान.");
  assert.equal(prepareSpeech(text, "en", entriesForVoice("en", auto, [])), "Fahng Yoo-eh looked at Shyow Lahn.");
});

test("owner entries win; a Devanagari owner entry goes only to the Hindi voice", () => {
  const user = [{ term: "Fang Yue", say_as: "फंग युवे" }];
  assert.equal(prepareSpeech("Fang Yue", "hi", entriesForVoice("hi", auto, user)), "फंग युवे");
  assert.equal(prepareSpeech("Fang Yue", "en", entriesForVoice("en", auto, user)), "Fahng Yoo-eh");
});

test("owner entries can target one voice; keep-as-written beats both automatic lists", () => {
  const user = [
    { term: "Fang Yue", say_as: "Fong Yoo-ay", voice: "en" as const },
    { term: "Xiao Lan", say_as: "Xiao Lan" },
  ];
  assert.equal(prepareSpeech("Fang Yue and Xiao Lan", "en", entriesForVoice("en", auto, user)), "Fong Yoo-ay and Xiao Lan");
  assert.equal(prepareSpeech("Fang Yue and Xiao Lan", "hi", entriesForVoice("hi", auto, user)), "फ़ांग युए and Xiao Lan");
  assert.equal(entryAppliesTo({ term: "a", say_as: "b", voice: "hi" }, "en"), false);
});

test("other voices get only owner entries that are not Devanagari", () => {
  const user = [{ term: "Kael", say_as: "Kay-ell" }, { term: "Fang", say_as: "फंग" }];
  assert.deepEqual(entriesForVoice("ja", auto, user), [{ term: "Kael", say_as: "Kay-ell" }]);
});

test("Hindi voice: Latin abbreviations get Hindi letter names, only inside Devanagari text", () => {
  assert.equal(hindiAbbreviations("उसका HP अब 50 है और MP खत्म हो गया।"), "उसका एच पी अब 50 है और एम पी खत्म हो गया।");
  assert.equal(hindiAbbreviations("His HP is 50."), "His HP is 50.", "English text is left to the voice");
  assert.equal(hindiAbbreviations("वह S-rank वाला शिकारी अब ठीक है, OK?"), "वह S-rank वाला शिकारी अब ठीक है, ओ के?", "hyphenated terms and words are not abbreviations");
  assert.equal(hindiAbbreviations("वह Hunter है"), "वह Hunter है", "a capitalised word is not an abbreviation");
});

test("English voice: abbreviations and ordinary words untouched", () => {
  assert.equal(prepareSpeech("The HP bar fell; Spring came.", "en", entriesForVoice("en", auto, [])), "The HP bar fell; Spring came.");
});

test("script detection", () => {
  assert.equal(isDevanagariText("यह एक लंबा वाक्य है जिसमें two English शब्द हैं"), true);
  assert.equal(isDevanagariText("Mostly English text with नाम"), false);
});

// ---- universal Hindi speech rules (found with the engine's own phonemes) ----

test("hindi rules: honorifics joined to a name are said as in Japanese/Korean", () => {
  assert.equal(hindiSpeechRules("Tanaka-san ने कहा"), "Tanaka-सान ने कहा");
  assert.equal(hindiSpeechRules("माकोतो-kun! चलो"), "माकोतो-कुन! चलो");
  assert.equal(hindiSpeechRules("Hyung-nim, रुको"), "Hyung-निम, रुको");
  // not joined to a name / part of a longer word: untouched
  assert.equal(hindiSpeechRules("san फ्रांसिस्को और Sanjay-sankalp"), "san फ्रांसिस्को और Sanjay-sankalp");
});

test("hindi rules: titles lose the false full stop; units after numbers are said in full", () => {
  assert.equal(hindiSpeechRules("Dr. Kim और Mrs. Lee आए।"), "डॉक्टर Kim और मिसेज़ Lee आए।");
  assert.equal(hindiSpeechRules("वह 3 km दूर, 60km/h पर, 5 kg का था।"), "वह 3 किलोमीटर दूर, 60 किलोमीटर प्रति घंटा पर, 5 किलो का था।");
  assert.equal(hindiSpeechRules("skills की list में kgf नहीं"), "skills की list में kgf नहीं"); // no number: untouched
});

test("hindi rules: English text (no Devanagari) and the English voice are never changed", () => {
  const en = "Tanaka-san met Dr. Kim 3 km away.";
  assert.equal(hindiSpeechRules(en), en);
  assert.equal(prepareSpeech("Tanaka-san ने Dr. Kim को देखा", "en", []), "Tanaka-san ने Dr. Kim को देखा");
});

test("prepareSpeech: dictionary first (names), then rules, then abbreviations", () => {
  const names = [{ term: "Tanaka", say_as: "तानाका" }];
  assert.equal(prepareSpeech("Tanaka-san का HP 3 km तक", "hi", names), "तानाका-सान का एच पी 3 किलोमीटर तक");
});

// ---- 25 Dec: heard in a real answer (pictures 21-28) ----

test("drawn sounds are said as words, never letter by letter", () => {
  const hi = (x: string) => prepareSpeech(x, "hi", []);
  assert.equal(hi("TWIST की आवाज़ आती है, WHIFF, GRAB और THUD भी, फिर WHOOSH!"), "twist की आवाज़ आती है, whiff, grab और thud भी, फिर whoosh!");
  assert.equal(hi("SHHH, चुप रहो। GRRR की आवाज़ और BZZT!"), "शश, चुप रहो। गर्र की आवाज़ और बज़्ज़!");
  assert.equal(hi("TP TP कदमों की आवाज़"), "टप टप कदमों की आवाज़");
  for (const w of "TWIST WHIFF GRAB THUD WHOOSH THUMP BANG SLAM BAM POW CRASH CLICK HUH SHH GRR BZZT PSST TSK HMM ZZZ PFFT".split(" ")) {
    const said = hi(`वहाँ ${w} की आवाज़ आती है`);
    assert.ok(!/ (?:टी|डब्ल्यू|जी|एच|एस|बी|पी|ज़ेड|एफ़) (?:टी|डब्ल्यू|आई|आर|एच|एस|बी|ज़ेड|एम|के|यू|ओ|ए|एल|एफ़) /.test(said), said);
    assert.ok(!said.includes(w), said);
  }
});

test("abbreviations keep their letter names; a lone TP is one", () => {
  assert.equal(hindiAbbreviations("उस NPC का HP, TP और ATK अब बहुत कम रह गया है"), "उस एन पी सी का एच पी, टी पी और ए टी के अब बहुत कम रह गया है");
  assert.equal(hindiAbbreviations("वह आदमी अब CEO है और उसका DNA test हुआ"), "वह आदमी अब सी ई ओ है और उसका डी एन ए test हुआ");
});

test("English and other voices: a sound in capitals is a word, abbreviations and shouts stay", () => {
  assert.equal(prepareSpeech("With a loud GRAB and a POW he wins.", "en", []), "With a loud grab and a pow he wins.");
  assert.equal(prepareSpeech("SHHH, he says. His HP and the FBI.", "en", []), "shush, he says. His HP and the FBI.");
  assert.equal(prepareSpeech("LET US GO! HP IS LOW", "en", []), "let us go! HP is low");
  assert.equal(prepareSpeech("POW!", "hi", []), "pow!");
  assert.equal(prepareSpeech("the grrr and bzzt", "en", []), "the gurr and buzz");
  assert.equal(prepareSpeech("Se oye un GRAB en la sala.", "es", []), "Se oye un grab en la sala.");
  assert.equal(prepareSpeech("GRAB 소리가 난다", "ko", []), "grab 소리가 난다");
});

test("a noun written in both scripts side by side is said once", () => {
  assert.equal(oneNounOnce("फिर प्रोटागनिस्ट के Protagonist के मन में खयाल आता है"), "फिर प्रोटागनिस्ट के मन में खयाल आता है");
  assert.equal(oneNounOnce("Protagonist (प्रोटागनिस्ट) ने कहा"), "Protagonist ने कहा");
  assert.equal(oneNounOnce("वह skill स्किल से जीता"), "वह skill से जीता");
});

test("different words, bilingual sentences, names called twice and chance likeness stay", () => {
  for (const x of ["hero ने villain को मारा", "Kael, काएल! सुनो", "मेरे मन में man वाला खयाल है", "Rahul ने राहुल को देखा", "उसका settlement amount बहुत ज़्यादा है",
    "नायक के Protagonist के मन में", "Tanaka ने Suzuki को देखा", "वह confident मुस्कान के साथ mission पर गया"]) assert.equal(oneNounOnce(x), x);
});

test("Ep, Ch., Vol. and Lv. before a number are said in full, nothing else is touched (26 Dec)", () => {
  assert.equal(prepareSpeech("Read Ep 3148, Vol. 3 Ch. 12, Lv.45", "en", []), "Read episode 3148, volume 3 chapter 12, level 45");
  assert.equal(prepareSpeech("Ep 3149 खुला है। Lv. 45", "hi", []), "episode 3149 खुला है। level 45");
  for (const same of ["Chad 3", "step 3", "Ch is a sound", "elv 2"]) assert.equal(prepareSpeech(same, "en", []), same);
  assert.equal(prepareSpeech("Vol. 3", "es", []), "Vol. 3");
});

test("signs of a title or a game screen are not read as arithmetic (26 Dec)", () => {
  const hi = (t: string) => prepareSpeech(t, "hi", []);
  const en = (t: string) => prepareSpeech(t, "en", []);
  assert.equal(hi("'<पत्थर का शहर>'— एपिसोड 1389"), "'\"पत्थर का शहर\"'— एपिसोड 1389");
  assert.equal(hi("कहता है, \"<Oh? You had it?>\" फिर"), "कहता है, \"Oh? You had it?\" फिर");
  assert.equal(hi("Basic Skills (1/4) मिला, HP 50/100 है"), "Basic Skills (4 में से 1) मिला, एच पी 100 में से 50 है");
  assert.equal(en("Skills (1/4), HP: 50/100"), "Skills (1 of 4), HP: 50 of 100");
  assert.equal(hi("#1 player, Room #204, Lv.45→46, 10x तेज़"), "नंबर 1 player, Room 204, level 45 से 46, 10 गुना तेज़");
  assert.equal(hi("*धड़ाम* और _नाम_ 10m दूर"), "धड़ाम और नाम 10 मीटर दूर");
  assert.equal(en("COVID-19 and Kim vs. Lee"), "covid 19 and Kim versus Lee");
  for (const same of ["5 < 7 है", "2 + 3 = 5", "3/4 हिस्सा", "S-rank", "T-shirt", "<3 दिल"]) assert.equal(hi(same), same);
  assert.equal(prepareSpeech("<제목>", "ko", []), "\"제목\"");
});

test("a stammer is said, a grade and a T-shirt are not touched (26 Dec)", () => {
  const en = (t: string) => prepareSpeech(t, "en", []);
  assert.equal(en("\"W-what? Th-that... S-s-sorry, c-can I?\""), "\"wuh, what? thuh, that... suh, suh, sorry, kuh, can I?\"");
  for (const same of ["S-rank", "T-shirt", "C-class hunter", "D-day", "I-I", "well-woven", "X-ray"]) assert.equal(en(same), same);
  assert.equal(prepareSpeech("\"W-wait!\" वह चिल्लाता है, \"म-मैं नहीं!\"", "hi", []), "\"wuh, wait!\" वह चिल्लाता है, \"म-मैं नहीं!\"");
});
