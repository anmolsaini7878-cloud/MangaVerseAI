/**
 * OCR language choices shown to the user. An option is listed only when every
 * Tesseract language it needs is actually installed (from /api/ocr/languages),
 * so the UI never offers a language that would silently fall back.
 */
export interface OcrLanguageOption {
  value: string;
  label: string;
}

export const OCR_LANGUAGE_OPTIONS: OcrLanguageOption[] = [
  { value: "eng+hin", label: "English + Hindi" },
  { value: "eng", label: "English" },
  { value: "hin", label: "Hindi" },
  { value: "jpn", label: "Japanese (horizontal)" },
  { value: "jpn_vert", label: "Japanese (vertical columns)" },
  { value: "chi_sim", label: "Chinese (Simplified)" },
  { value: "chi_tra", label: "Chinese (Traditional)" },
  { value: "kor", label: "Korean" },
  { value: "spa", label: "Spanish" },
];

/** Options whose languages are all installed. Unknown list → English/Hindi defaults only. */
export function installedOcrOptions(installed: readonly string[]): OcrLanguageOption[] {
  if (installed.length === 0) return OCR_LANGUAGE_OPTIONS.slice(0, 3);
  return OCR_LANGUAGE_OPTIONS.filter((o) => o.value.split("+").every((code) => installed.includes(code)));
}

/** Automatic: the backend finds the language(s) of each page in its own
 * lettering (backend/page_language.py). */
export const AUTO_OCR_OPTION: OcrLanguageOption = { value: "auto", label: "Automatic (finds each page's language)" };

/** Settings: automatic first. "eng+hin" is the old default every installation
 * was saved with, so it means automatic; "hin+eng" is English + Hindi on purpose. */
export function settingsOcrOptions(installed: readonly string[]): OcrLanguageOption[] {
  return [{ value: "auto", label: "Automatic – each page (recommended)" },
    ...installedOcrOptions(installed).map((o) => ({ value: o.value === "eng+hin" ? "hin+eng" : o.value, label: `Always ${o.label}` }))];
}
export function settingsOcrValue(saved: string | null | undefined): string {
  return !saved || saved === "eng+hin" ? "auto" : saved;
}

const NAMES: Record<string, string> = {
  eng: "English", hin: "Hindi", jpn: "Japanese", kor: "Korean", chi_sim: "Chinese (Simplified)", chi_tra: "Chinese (Traditional)", spa: "Spanish",
};
/** One line for Settings: what is installed, what is missing, what cannot be opened. */
export function installedLine(installed: readonly string[], unusable: readonly string[] = []): string {
  if (installed.length === 0) return "";
  const codes = Object.keys(NAMES);
  const names = (xs: string[]) => xs.map((c) => NAMES[c]).join(", ");
  const missing = codes.filter((c) => !installed.includes(c));
  const broken = codes.filter((c) => unusable.includes(c));
  return `Installed: ${names(codes.filter((c) => installed.includes(c) && !unusable.includes(c)))}.`
    + (missing.length ? ` Not installed: ${names(missing)}.` : "")
    + (broken.length ? ` Installed but cannot be opened (damaged file?): ${names(broken)}.` : "");
}

/** Choices for one page's OCR: Automatic first when at least two languages can be compared. */
export function ocrChoices(installed: readonly string[]): OcrLanguageOption[] {
  const base = installedOcrOptions(installed);
  return installed.filter((c) => c !== "osd" && !c.endsWith("_vert")).length >= 2 ? [AUTO_OCR_OPTION, ...base] : base;
}
