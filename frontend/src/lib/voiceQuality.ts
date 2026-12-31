// Rank browser voices by how human they sound, so the most natural voice for
// a language is used by default. Microsoft Edge ships free neural "Natural"
// voices (online); Chrome ships Google network voices; Windows desktop voices
// (David, Zira, Mark, Ravi, Heera) are the older, more robotic kind.
import { voiceMatches, type AppLanguage } from "./languages.ts";

export interface VoiceLike { name: string; lang: string; localService: boolean }

export type VoiceTier = "natural" | "good" | "basic";

export function voiceTier(v: VoiceLike): VoiceTier {
  if (/\b(natural|neural)\b/i.test(v.name)) return "natural";
  if (/^google\b/i.test(v.name) || !v.localService) return "good";
  return "basic";
}

export function voiceScore(v: VoiceLike, lang: AppLanguage, online = true): number {
  // Offline desktop voices rank ABOVE Chrome's online "Google" voices: Chrome
  // cannot pause/resume those network voices, and reliable pause/resume/sleep
  // is required. Natural (neural) voices rank first.
  let s = { natural: 300, basic: 200, good: 150 }[voiceTier(v)];
  // Offline, online voices cannot speak: offline voices must come first.
  if (!online && !v.localService) s -= 1000;
  // Multilingual neural voices switch naturally between English and Hindi
  // words, which suits Hinglish and English narration.
  if (/multilingual/i.test(v.name) && (lang === "en" || lang === "hi")) s += 20;
  // Prefer the main locale for the language.
  const main: Record<AppLanguage, string> = { hi: "hi-in", en: "en-us", ja: "ja-jp", zh: "zh-cn", es: "es-es", ko: "ko-kr" };
  if (v.lang.toLowerCase().replace("_", "-") === main[lang]) s += 5;
  return s;
}

/** Voices for a language, most natural first. */
export function isOnline(): boolean {
  return typeof navigator === "undefined" || navigator.onLine !== false;
}

export function rankVoices<T extends VoiceLike>(voices: T[], lang: AppLanguage, online = isOnline()): T[] {
  return voices
    .filter((v) => voiceMatches(lang, v.lang))
    .sort((a, b) => voiceScore(b, lang, online) - voiceScore(a, lang, online) || a.name.localeCompare(b.name));
}

export function bestVoice<T extends VoiceLike>(voices: T[], lang: AppLanguage, online = isOnline()): T | null {
  return rankVoices(voices, lang, online)[0] ?? null;
}
