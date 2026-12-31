/** "en" → "English", "zh-Hant" → "Traditional Chinese": a language code as people say it. */
export function languageName(code: string | null | undefined): string {
  if (!code) return "an unknown language";
  try {
    return new Intl.DisplayNames(["en"], { type: "language" }).of(code) ?? code;
  } catch {
    return code; // not a language code: shown as it was saved
  }
}
