/** A story that went by without one word (29 Dec: it ended with "End of story", as if it had been read). */
export const nothingRead = (segments: { text?: string | null }[]): boolean =>
  segments.length > 0 && !segments.some((s) => s.text?.trim());

const DATA: Record<string, string[]> = { Japanese: ["jpn"], Korean: ["kor"], Chinese: ["chi_sim", "chi_tra"], Hindi: ["hin"], Spanish: ["spa"] };

/** The languages whose lettering this computer cannot recognise. */
export const languagesWithoutData = (installed: string[]): string[] =>
  Object.entries(DATA).filter(([, codes]) => !codes.some((c) => installed.includes(c))).map(([name]) => name);

export function whyNothingRead(installed: string[] | null): string {
  if (installed && !installed.length)
    return 'No text was recognised, because Tesseract, the free program that reads the text in pictures, is not on this computer. Install Tesseract 5 (the launcher RUN_MANGAVERSE.ps1 offers it at the next start), then use "Re-run OCR" on the book in the Library.';
  const missing = installed ? languagesWithoutData(installed) : [];
  return "No text was recognised on these pages. " + (missing.length
    ? `This computer has no text recognition data for ${missing.join(", ")}: if the lettering is in one of these, get it in Settings, "OCR Configuration", and use "Re-run OCR" on the book in the Library.`
    : "If they have lettering, choose its language in OCR & Correction and read them again.");
}
