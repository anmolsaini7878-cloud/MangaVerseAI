// The app's language scope (owner decision, 2026-12-07; Korean added at the
// owner's request, 2026-12-22). Do not add languages here without the owner's
// explicit request.
//   Essential: Hindi, English.
//   Additional: Japanese, Mandarin Chinese, Spanish, Korean.
export const APP_LANGUAGES = ["hi", "en", "ja", "zh", "es", "ko"] as const;
export type AppLanguage = (typeof APP_LANGUAGES)[number];

export interface LanguageInfo {
  code: AppLanguage;
  label: string;
  english: string;
  /** Default BCP-47 tag for speech when no specific voice is chosen. */
  bcp47: string;
  essential: boolean;
}

export const LANGUAGE_INFO: Record<AppLanguage, LanguageInfo> = {
  hi: { code: "hi", label: "हिन्दी (Hindi · Hinglish)", english: "Hindi", bcp47: "hi-IN", essential: true },
  en: { code: "en", label: "English", english: "English", bcp47: "en-US", essential: true },
  ja: { code: "ja", label: "日本語 (Japanese)", english: "Japanese", bcp47: "ja-JP", essential: false },
  zh: { code: "zh", label: "中文·普通话 (Mandarin)", english: "Mandarin Chinese", bcp47: "zh-CN", essential: false },
  es: { code: "es", label: "Español (Spanish)", english: "Spanish", bcp47: "es-ES", essential: false },
  ko: { code: "ko", label: "한국어 (Korean)", english: "Korean", bcp47: "ko-KR", essential: false },
};

export function isAppLanguage(v: unknown): v is AppLanguage {
  return typeof v === "string" && (APP_LANGUAGES as readonly string[]).includes(v);
}

/**
 * Does a browser voice's locale belong to this language? Mandarin accepts
 * zh-CN / zh-TW / zh-SG / cmn but NOT Cantonese (zh-HK, yue), which would read
 * Mandarin text with the wrong language.
 */
export function voiceMatches(lang: AppLanguage, voiceLang: string): boolean {
  const v = voiceLang.toLowerCase().replace("_", "-");
  if (lang === "zh") {
    if (v.startsWith("zh-hk") || v.startsWith("yue") || v.startsWith("zh-yue")) return false;
    return v.startsWith("zh") || v.startsWith("cmn");
  }
  return v === lang || v.startsWith(`${lang}-`);
}
