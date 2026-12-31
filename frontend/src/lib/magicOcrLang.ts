// Which OCR language reads a Magic chapter's pictures (pure; tested in magicOcrLang.test.ts).

/** Both Chinese models together. */
export const CHINESE_AUTO = "chi_sim+chi_tra";

/** Every picture is read in the language found in it (backend page_language). */
export const AUTO_OCR = "auto";

/** The "image text" choices (manual override; the chapter's own language is found automatically). */
export const OCR_LANG_OPTIONS: { value: string; label: string }[] = [
  { value: "eng", label: "English" }, { value: "jpn", label: "Japanese" }, { value: "kor", label: "Korean" },
  { value: "chi_sim", label: "Chinese (Simplified)" }, { value: "chi_tra", label: "Chinese (Traditional)" },
  { value: CHINESE_AUTO, label: "Chinese (both scripts)" }, { value: "spa", label: "Spanish" }, { value: "hin", label: "Hindi" },
];

/** The chapter's saved choice, otherwise what was found out about it. A "chi_sim"
 *  saved before the script was looked at was the app's assumption, not a choice. */
export function chapterOcrLang(s: { language?: string | null; chinese_script?: ChineseScript | null; mixed_languages?: string[] | null;
  analysis?: { ocr_lang?: string; script?: string | null } | null }): string {
  const saved = s.analysis?.ocr_lang === AUTO_OCR ? undefined : s.analysis?.ocr_lang;
  const assumed = saved === "chi_sim" && s.analysis?.script === undefined && s.chinese_script?.variant !== "simplified" && !!s.language?.toLowerCase().startsWith("zh");
  return saved && !assumed ? saved : ocrLangFor(s.language, s.chinese_script, s.mixed_languages);
}

/** What the server is asked to read the pictures with: automatic (each picture
 *  on its own), unless the reader chose a language for this chapter that is not
 *  simply what the app had found. */
export function pictureOcrLang(s: Parameters<typeof chapterOcrLang>[0]): string {
  const chapter = chapterOcrLang(s);
  return chapter === ocrLangFor(s.language, s.chinese_script, s.mixed_languages) ? AUTO_OCR : chapter;
}

const SOURCE: Record<string, string> = { eng: "en", spa: "es", jpn: "ja", kor: "ko", chi: "zh", hin: "hi" };
/** The languages the picture text is in, as narration languages. */
export function sourceLanguages(ocrLang: string): string[] {
  return [...new Set(ocrLang.split("+").map((t) => SOURCE[t.slice(0, 3)]).filter(Boolean))];
}

/** Can this chapter be read aloud in ``target`` only after translation, that is,
 *  only with AI? (Same language: its own text can be spoken, free and local.) */
export function needsAi(target: string, ocrLang: string, textLang: string | null | undefined, pictures: boolean): boolean {
  if (pictures && sourceLanguages(ocrLang).some((l) => l !== target)) return true;
  const own = (textLang || "").slice(0, 2).toLowerCase();
  return own !== "" && own !== target;
}

/** OCR language for the images, from the chapter's detected language. */
export function ocrLangFor(lang: string | null | undefined, script?: ChineseScript | null, mixed?: string[] | null): string {
  // Pages in different languages: their models read together.
  if (mixed && mixed.length > 1) return [...new Set(mixed.map((m) => ocrLangFor(m, script)))].join("+");
  const l = (lang || "").toLowerCase();
  if (l.startsWith("zh")) {
    // Traditional only on evidence: the chapter's script check, or a zh-Hant / TW / HK / MO tag.
    if (script?.variant === "traditional" || /^zh[-_](hant|tw|hk|mo)\b/.test(l)) return "chi_tra";
    if (script?.variant === "simplified" || /^zh[-_](hans|cn|sg|my)\b/.test(l)) return "chi_sim";
    return CHINESE_AUTO; // not known: neither script is assumed (25 Dec)
  }
  return { ja: "jpn", ko: "kor", hi: "hin", en: "eng", es: "spa" }[l.slice(0, 2)] ?? "eng";
}

/** Simplified vs Traditional Chinese, from evidence only (null = no evidence). */
export interface ChineseScript { variant: "simplified" | "traditional"; source: string; detail: string }
