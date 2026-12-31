// Pronunciation input for the ACTUAL voice (Part 8, R2). The text on screen is
// never changed; only what is handed to the TTS engine.
//
// - Entries are per voice: automatic Devanagari names go only to the Hindi
//   voice, automatic English-letter respellings only to the English voice.
// - An owner entry may name its voice ("hi"/"en"); without one it applies to
//   every voice that can say it — a Devanagari spelling only to Hindi, so an
//   English voice is never handed Devanagari.
// - Owner entries are applied after (and so win over) automatic ones; an
//   entry whose spelling equals the term keeps the original as written.
// - In Hindi speech, Latin abbreviations ("HP", "S-rank" is left alone) are
//   given Hindi letter names, but only inside Devanagari text, where a Hindi
//   voice would otherwise guess at them. Words and drawn sounds in capitals
//   ("TWIST") are said as words. Ordinary English words are untouched.
// - A noun that stands there in both scripts is said once.
import { applyPronunciations, type PronEntry } from "./pronounce.ts";
import { withoutUnsayable } from "./voiceFit.ts";

export type Voice = "hi" | "en" | string;

export interface VoiceEntry extends PronEntry {
  voice?: "hi" | "en" | null;
}

const DEVANAGARI = /[ऀ-ॿ]/;

export function entryAppliesTo(e: VoiceEntry, voice: Voice): boolean {
  if (e.voice === "hi" || e.voice === "en") return e.voice === voice;
  return voice === "hi" || !DEVANAGARI.test(e.say_as || "");
}

/** Automatic entries for this voice first, the owner's (filtered) last: later wins. */
export function entriesForVoice(
  voice: Voice,
  auto: { hi: PronEntry[]; en: PronEntry[] },
  user: VoiceEntry[],
): PronEntry[] {
  const a = voice === "hi" ? auto.hi : voice === "en" ? auto.en : [];
  return [...a, ...user.filter((e) => entryAppliesTo(e, voice))];
}

const HI_LETTER: Record<string, string> = {
  A: "ए", B: "बी", C: "सी", D: "डी", E: "ई", F: "एफ़", G: "जी", H: "एच", I: "आई", J: "जे", K: "के", L: "एल",
  M: "एम", N: "एन", O: "ओ", P: "पी", Q: "क्यू", R: "आर", S: "एस", T: "टी", U: "यू", V: "वी", W: "डब्ल्यू",
  X: "एक्स", Y: "वाई", Z: "ज़ेड",
};

/** Mostly-Devanagari text? (letters only; numbers and punctuation ignored) */
export function isDevanagariText(text: string): boolean {
  let dev = 0;
  let lat = 0;
  for (const ch of text) {
    if (DEVANAGARI.test(ch)) dev++;
    else if (/[A-Za-z]/.test(ch)) lat++;
  }
  return dev > 0 && dev >= lat;
}

// Words in capitals (25 Dec, real answer): every 2-5 capitals were taken for an
// abbreviation, so the drawn sounds TWIST, WHIFF, GRAB and THUD were read letter
// by letter. The Mithi engine itself says such words correctly (its phonemes were
// compared); only real abbreviations need letter names. A word in capitals is
// handed over in small letters: some voices spell capitals ("POW").
const ABBREVIATIONS = new Set(("HP MP XP SP AP EP LP KP BP CP TP PP EXP ATK DEF AGI INT STR DEX VIT LUK DPS DOT AOE CD UI NPC PC PVP PVE " +
  "RPG MMO MMORPG VR AR AI ID IQ EQ OK KO TKO MC MVP VIP CEO CFO CTO COO HR PR IT TV DVD CD USB GPS CCTV ATM OTP SMS URL FAQ PDF DIY DJ " +
  "USA US UK EU UN UAE FBI CIA NSA KGB BC AD AM PM DNA RNA HIV ICU ER OR IV MRI CPR ECG UFO SOS RIP ETA ETD AKA ASAP VS GPA MBA PHD " +
  "BMW SUV KM KG CM MM MS DR JR SR SS SSS SSR UR AA AAA BB BBB II III IV VI VII VIII IX XI XII GG AFK BRB LOL OMG WTF").split(" "));
const SMALL_WORDS = new Set("AH AT AS AN BE BY DO EH GO HA HE HI HO IF IN IS IT ME MY NO OF OH ON OW SO TO UH UM UP WE YO".split(" "));
// Drawn sounds without a vowel: every voice would spell them. ("TP" is a drawn
// footstep only when it stands doubled; alone it is an abbreviation.)
const SOUNDS: [RegExp, string, string][] = [ // [as drawn, Hindi voice, English voice]
  [/^S+H{2,}$|^SHH*$/i, "शश", "shush"], [/^H+M{2,}$|^M{3,}$/i, "हम्म", "hmm"], [/^P+S{2,}T+$/i, "प्स्ट", "psst"], [/^T+S+K+$/i, "च्च", "tsk"],
  [/^G+R{2,}$/i, "गर्र", "gurr"], [/^B+R{2,}$/i, "ब्रर्र", "burr"], [/^V+R{2,}M*$/i, "व्रूम", "vroom"], [/^B+Z{2,}T*$/i, "बज़्ज़", "buzz"],
  [/^Z{2,}T*$/i, "ज़ूं", "zizz"], [/^P+F{2,}T*$/i, "फुस्स", "poof"], [/^K+R{2,}K*$/i, "कर्र", "cur"], [/^T+H+W+[KP]+$/i, "थप", "thwack"],
];
const spelled = (m: string) => [...m.toUpperCase()].map((c) => HI_LETTER[c] ?? c).join(" ");
const drawnSound = (m: string, hindi: boolean) => { const s = SOUNDS.find(([re]) => re.test(m)); return s ? s[hindi ? 1 : 2] : null; };
// Abbreviations that are also ordinary words: words inside a shout ("LET US GO!").
const ALSO_WORDS = new Set("IT US AM OR DOT RIP".split(" "));
// Shouted words inside normal text: "She shouts, SOMEONE TOOK IT!"
const SHOUTED = /(?<![\p{L}\p{M}\p{N}-])[A-Z][A-Z'’]*(?:[\s,…!?.]+[A-Z][A-Z'’]*){2,}(?![\p{L}\p{M}\p{N}-])/gu;
const LATIN_WORD = /(?<![\p{L}\p{M}\p{N}-])[A-Za-z]{2,}(?![\p{L}\p{M}\p{N}-])/gu;
const CAPITALS = /(?<![\p{L}\p{M}\p{N}-])[A-Z]{2,}(?![\p{L}\p{M}\p{N}-])/gu;

/** "HP 50 बची है" -> "एच पी 50 बची है", "TWIST की आवाज़" -> "twist की आवाज़". In
 *  Devanagari text only; hyphenated terms ("S-rank") are left alone. */
export function hindiAbbreviations(text: string): string {
  if (!isDevanagariText(text)) return text;
  return text.replace(/(?<![\p{L}\p{N}-])TP(?:[\s,!.…]+TP)+(?![\p{L}\p{N}-])/gu, (m) => m.replace(/TP/g, "टप"))
    .replace(CAPITALS, (m) => {
      if (ABBREVIATIONS.has(m)) return m.length <= 5 ? spelled(m) : m;
      const sound = drawnSound(m, true);
      if (sound) return sound;
      if (m.length === 2) return SMALL_WORDS.has(m) ? m.toLowerCase() : spelled(m);
      return /[AEIOUY]/.test(m) ? m.toLowerCase() : m.length <= 5 ? spelled(m) : m;
    });
}

/** Every voice: a word or a drawn sound in capitals is said, not spelled.
 *  Abbreviations stay as they are. (The Mithi engine spells "POW", "US" and every
 *  sound without a vowel, also in small letters: its phonemes were read.) */
export function capitalsAsWords(text: string, voice: Voice): string {
  const hindi = voice === "hi" && DEVANAGARI.test(text);
  const shout = !/\p{Ll}|\p{Lo}/u.test(text) && /[A-Z]\s+[A-Z]/.test(text);
  // A list of abbreviations ("the US, UK, EU") is not shouting: two other words.
  const loud = shout ? [] : [...text.matchAll(SHOUTED)].filter((r) => (r[0].match(/[A-Z'’]+/g) ?? []).filter((w) => !ABBREVIATIONS.has(w)).length > 1).map((r) => [r.index, r.index + r[0].length]);
  return text.replace(LATIN_WORD, (m, at: number) => {
    const capitals = m === m.toUpperCase();
    if (capitals && ABBREVIATIONS.has(m)) return ALSO_WORDS.has(m) && (shout || loud.some(([a, b]) => a <= at && at < b)) ? m.toLowerCase() : m;
    const sound = voice === "hi" || voice === "en" ? drawnSound(m, hindi) : null;
    if (sound) return sound;
    if (!capitals || (m.length === 2 && !SMALL_WORDS.has(m)) || !/[AEIOUY]/.test(m)) return m;
    return m.toLowerCase();
  });
}

const DEV_SOUND: Record<string, string> = {
  क: "k", ख: "k", ग: "g", घ: "g", ङ: "n", च: "c", छ: "c", ज: "j", झ: "j", ञ: "n", ट: "t", ठ: "t", ड: "d", ढ: "d", ण: "n", त: "t", थ: "t", द: "d", ध: "d", न: "n",
  प: "p", फ: "f", ब: "b", भ: "b", म: "m", "ं": "n", "ँ": "n", र: "r", ल: "l", व: "v", श: "s", ष: "s", स: "s",
};
/** The consonants of a word as they sound, the same for both scripts. */
function skeleton(word: string): string {
  const s = DEVANAGARI.test(word) ? [...word.normalize("NFD")].map((c) => DEV_SOUND[c] ?? "").join("")
    : word.toLowerCase().replace(/ph/g, "f").replace(/tch|ch/g, "c").replace(/sh/g, "s").replace(/ck|q/g, "k").replace(/c(?=[eiy])/g, "s").replace(/c(?=[aoulrkt])/g, "k")
      .replace(/x/g, "ks").replace(/z/g, "j").replace(/w/g, "v").replace(/[aeiouyh'’]/g, "");
  return s.replace(/(.)\1+/g, "$1");
}
/** The same noun in both scripts? ("प्रोटागनिस्ट" / "Protagonist") */
export function sameNoun(a: string, b: string): boolean {
  if (DEVANAGARI.test(a) === DEVANAGARI.test(b)) return false;
  const x = skeleton(a);
  return x.length >= 2 && x === skeleton(b);
}

const POST = "के|की|का|को|ने|से|में|पर";
const CASE_WORD = new RegExp(`^(?:${POST}|और|या|तो|भी|ही|है|हैं|था|थी|थे|वह|वे|यह|ये)$`, "u");
const DEV_WORD = "[\\u0900-\\u0963\\u0970-\\u097f]+";
const TWO_SCRIPTS = new RegExp(`(?<![\\p{L}\\p{M}])(${DEV_WORD}|[A-Za-z][A-Za-z'’]+)(\\s+(?:${POST}))?\\s+(\\()?(${DEV_WORD}|[A-Za-z][A-Za-z'’]+)(\\))?(\\s+(?:${POST}))?(?![\\p{L}\\p{M}])`, "gu");
/** "प्रोटागनिस्ट के Protagonist के मन में" -> "प्रोटागनिस्ट के मन में": a noun written
 *  in both scripts side by side is said once (25 Dec). Only when both words sound
 *  the same and nothing but the same case word stands between them; two different
 *  words, and a name repeated after a comma, stay. */
export function oneNounOnce(text: string): string {
  if (!DEVANAGARI.test(text) || !/[A-Za-z]/.test(text)) return text;
  let out = text;
  for (let k = 0; k < 4; k++) {
    let changed = false;
    let from = 0;
    TWO_SCRIPTS.lastIndex = 0;
    for (let m = TWO_SCRIPTS.exec(out); m; TWO_SCRIPTS.lastIndex = from, m = TWO_SCRIPTS.exec(out)) {
      const [all, a, p = "", open, b, close, q = ""] = m;
      // Short words sound alike by chance ("में" / "man"): a name, or three consonants.
      const sure = p !== "" || [a, b].some((x) => /^[A-Z]/.test(x)) || skeleton(a).length >= 3;
      if (sure && !CASE_WORD.test(a) && !CASE_WORD.test(b) && sameNoun(a, b) && Boolean(open) === Boolean(close) && (!p || p.trim() === q.trim())) {
        out = out.slice(0, m.index) + a + (p || q) + out.slice(m.index + all.length);
        changed = true;
        break;
      }
      from = m.index + a.length;
    }
    if (!changed) break;
  }
  return out;
}

/** Version of the automatic speech rules below. The audio cache is keyed by
 *  the exact text the voice receives, so a rule change regenerates only the
 *  clips whose spoken text it actually changes (nothing is wiped). */
export const SPEECH_RULES_VERSION = 3;

// Found by reading the Mithi engine's own phonemes (tests/pron_probe.py):
// Latin words inside Hindi text are pronounced with ENGLISH rules, so
// "Tanaka-san" became "...sæn", "Makoto-kun" "...kʌn"; "Mr." / "Dr." added a
// sentence-end pause after the title; "3 km" was spelt out as letters.
const HONORIFICS: Record<string, string> = {
  san: "सान", kun: "कुन", chan: "चान", sama: "सामा", senpai: "सेनपाई", sensei: "सेंसेई", dono: "दोनो",
  nim: "निम", ssi: "शी",
};
const TITLES: Record<string, string> = { Mr: "मिस्टर", Mrs: "मिसेज़", Ms: "मिज़", Dr: "डॉक्टर", Prof: "प्रोफ़ेसर" };
const UNITS: [RegExp, string][] = [
  [/^km\/h$|^kmph$/i, "किलोमीटर प्रति घंटा"], [/^km$/i, "किलोमीटर"], [/^kg$/i, "किलो"],
  [/^m$/, "मीटर"], [/^cm$/i, "सेंटीमीटर"], [/^mm$/i, "मिलीमीटर"],
];

/**
 * Hindi voice, Hindi text only (text with no Devanagari at all, i.e. an
 * English sentence read by the Hindi voice, is left alone):
 *  - a Japanese/Korean honorific joined to a name ("Tanaka-san", "माकोतो-kun")
 *    is written in Devanagari, as said;
 *  - "Mr." "Mrs." "Ms." "Dr." "Prof." before a name become the spoken title
 *    (no false full stop);
 *  - km, kg, cm, mm, km/h right after a number are said in full.
 * Ordinary English words are untouched: the engine already says them in English.
 */
export function hindiSpeechRules(text: string): string {
  if (!DEVANAGARI.test(text)) return text;
  const hon = Object.keys(HONORIFICS).join("|");
  return text
    .replace(new RegExp(`(?<=[\\p{L}\\p{M}])-(${hon})(?![\\p{L}\\p{M}\\p{N}])`, "giu"),
      (_m, h: string) => `-${HONORIFICS[h.toLowerCase()]}`)
    .replace(/(?<![\p{L}\p{M}])(Mrs|Mr|Ms|Dr|Prof)\.(?=\s+\S)/gu, (_m, t: string) => TITLES[t])
    .replace(/(\d)\s?(km\/h|kmph|km|kg|cm|mm|m)(?![\p{L}\p{M}\p{N}])/giu, (m, d: string, u: string) => {
      const hit = UNITS.find(([re]) => re.test(u));
      return hit ? `${d} ${hit[1]}` : m;
    });
}

const LABELS: Record<string, string> = { ep: "episode", eps: "episodes", ch: "chapter", chap: "chapter", vol: "volume", lv: "level", lvl: "level" };

/** Signs that are layout or a game screen and not arithmetic (26 Dec, found in
 *  saved narrations): the title "<तबाही की दुनिया>" was read "less than ... greater
 *  than", "(1/4)" as "a quarter", "#1" as "hash one". Every number is kept. */
export function signsAsSaid(text: string, voice: Voice): string {
  const said = text
    .replace(/<(?=[^\s\d=<>])([^<>]{1,300})>/gu, (_m, inside: string) => `"${inside}"`)
    .replace(/<(?=["“'‘(]?\p{L})|(?<=[\p{L}\p{M}.!?…"'”’)~])>/gu, "\"")
    .replace(/"{2,}/g, "\"")
    .replace(/(?<![\p{L}\p{M}\p{N}_*])[_*]+(?=[\p{L}\p{N}])|(?<=[\p{L}\p{M}\p{N}.!?…])[_*]+(?![\p{L}\p{M}\p{N}_*])/gu, "")
    .replace(/(?<=\p{L}{3})-(\d{1,2})(?![\p{L}\p{N}])/gu, " $1");
  if (voice !== "hi" && voice !== "en") return said;
  const hindi = voice === "hi" && DEVANAGARI.test(said);
  const of = (_m: string, a: string, n: string, m: string) => `${a}${hindi ? `${m} में से ${n}` : `${n} of ${m}`}`;
  return said
    .replace(/(\(\s*)(\d[\d,]*)\s?\/\s?(\d[\d,]*)(?=\s*\))/g, of)
    .replace(/((?<![\p{L}\p{M}\p{N}])(?:HP|MP|SP|XP|EXP|AP|EP)\s*:?\s*)(\d[\d,]*)\s?\/\s?(\d[\d,]*)(?![\d/])/gu, of)
    .replace(/(?<=(?:room|number|no\.?|नंबर|कमरा)\s?)#(?=\d)/giu, "")
    .replace(/(?<![\p{L}\p{M}\p{N}&])#\s?(?=\d)/gu, hindi ? "नंबर " : "number ")
    .replace(/(\d)\s?(?:→|->)\s?(?=\d)/g, hindi ? "$1 से " : "$1 to ")
    .replace(/(?<![\p{L}\p{N}.])(\d+)x(?![\p{L}\p{N}])/gu, hindi ? "$1 गुना" : "$1 times")
    .replace(/(?<![\p{L}\p{M}\p{N}])vs\.?(?=\s)/giu, "versus");
}

/** A stammer is said, not spelled: "W-what" was "double-u what", "व-वो" stays. Only
 *  when the word begins with the same sound; "S-rank", "T-shirt" and the grade
 *  "C-class" are no stammer. */
export function stammersAsSaid(text: string): string {
  return text.replace(/(?<![\p{L}\p{M}\p{N}-])(?!c-class|d-day)((th|wh|sh|ch|[b-df-hj-np-tv-z])-(?:\2-)*)(?=\2[a-z'’]+)/giu, (_m, run: string, s: string) => {
    const sound = { wh: "w", c: "k", q: "k", x: "z" }[s.toLowerCase()] ?? s.toLowerCase();
    return `${sound}uh, `.repeat(run.split("-").length - 1);
  });
}

/** "Ep 3149", "Ch. 12", "Vol. 3", "Lv.45": the word before a number is said in
 *  full (it was read as letters: "see aitch", "el vee"). Hindi and English
 *  voices; only right before a number, so no other word is touched. */
export function labelsInFull(text: string): string {
  return text.replace(/(?<![\p{L}\p{M}\p{N}])(eps?|chap|ch|vol|lvl?)\.?\s?(?=\d)/giu, (_m, w: string) => `${LABELS[w.toLowerCase()]} `);
}

/** Everything the voice receives, in one place for every reader (Manga
 *  Reader, Story Mode, Books, Magic): the dictionary (the owner's entries and
 *  automatic names for this voice), then the Hindi speech rules, then letter
 *  names for abbreviations. The text on screen is never changed. */
export function prepareSpeech(text: string, voice: Voice, entries: PronEntry[]): string {
  // Before the dictionary: it may turn one of the two spellings into the other.
  // After it: the owner may have given a foreign name its spelling.
  const said = withoutUnsayable(applyPronunciations(oneNounOnce(text), entries), voice).text;
  const signs = signsAsSaid(said, voice);
  const full = voice === "hi" || voice === "en" ? stammersAsSaid(labelsInFull(signs)) : signs;
  return voice === "hi" ? capitalsAsWords(hindiAbbreviations(hindiSpeechRules(full)), voice) : capitalsAsWords(full, voice);
}
