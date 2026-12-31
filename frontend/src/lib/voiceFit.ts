// Can the chosen voice say this text at all? One check for every reader and both
// engines, right before speech (contexts/NarrationContext.tsx).
//
// A voice that is handed a script it does not know does not fail: it stays silent,
// spells the letters or says something else, and the reader moves on as if the page
// had been read. So a text that is mostly in another script is refused with the
// reason. English words inside any language are fine (every voice reads Latin
// letters), and a single foreign name or sign never stops a page.
import { LANGUAGE_INFO, isAppLanguage } from "./languages.ts";

const SCRIPTS = {
  latin: /\p{Script=Latin}/u, devanagari: /\p{Script=Devanagari}/u, kana: /[\p{Script=Hiragana}\p{Script=Katakana}]/u,
  han: /\p{Script=Han}/u, hangul: /\p{Script=Hangul}/u,
} as const;
type Script = keyof typeof SCRIPTS;

const CAN_SAY: Record<string, Script[]> = {
  hi: ["latin", "devanagari"], en: ["latin"], es: ["latin"], ja: ["latin", "kana", "han"], zh: ["latin", "han"], ko: ["latin", "hangul"],
};
/** More than this share of the letters in scripts the voice cannot say: refused. */
export const MAX_FOREIGN_SHARE = 0.3;

const WRITTEN_IN: Record<Script, string> = { latin: "English letters", devanagari: "Hindi", kana: "Japanese", han: "Chinese characters", hangul: "Korean" };

/** Words a Hindi, English or Spanish voice cannot say at all ("斉藤" was spoken as
 *  "chinese character chinese character"): taken out of what the voice is given. The
 *  text on screen keeps them, and the reader is told which ones were not spoken. */
export function withoutUnsayable(text: string, voice: string): { text: string; left: string[] } {
  if (voice !== "hi" && voice !== "en" && voice !== "es") return { text, left: [] };
  const left: string[] = [];
  const out = text.replace(/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}ー々]+/gu, (m) => { left.push(m); return " "; });
  return left.length ? { text: out.replace(/\s+/g, " ").replace(/ ([,.!?।])/g, "$1").trim(), left } : { text, left };
}

/** Why this voice language cannot speak the text, or null when it can. */
export function voiceMisfit(text: string, voice: string): string | null {
  const can = CAN_SAY[voice];
  if (!can) return null;
  const count = new Map<Script, number>();
  let letters = 0;
  for (const ch of text ?? "") {
    if (!/\p{L}/u.test(ch)) continue;
    letters += 1;
    const s = (Object.keys(SCRIPTS) as Script[]).find((k) => SCRIPTS[k].test(ch));
    if (s && !can.includes(s)) count.set(s, (count.get(s) ?? 0) + 1);
  }
  const foreign = [...count.values()].reduce((a, b) => a + b, 0);
  if (!letters || foreign / letters <= MAX_FOREIGN_SHARE) return null;
  const main = count.has("kana") ? "kana" : [...count].sort((a, b) => b[1] - a[1])[0][0];
  const name = isAppLanguage(voice) ? LANGUAGE_INFO[voice].english : voice;
  return `This text is written in ${WRITTEN_IN[main]}, which the ${name} voice cannot speak. ` +
    `Choose a matching narration language and voice, or turn on AI narration so it is told in ${name}.`;
}
