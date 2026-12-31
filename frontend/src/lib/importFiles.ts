// Pure helpers for the import dialog (kept separate so they can be unit-tested).

// Matches the backend's supported import formats.
export const ACCEPT_ATTRIBUTE =
  ".pdf,.epub,.txt,.cbz,.zip,.jpg,.jpeg,.png,.webp,.bmp,.gif,.tiff,.docx,.doc,.odt,.rtf,.html,.htm,.xhtml,.md,.markdown,.fb2,.mobi,.azw,.azw3,.prc";

/** For the texts of the import dialogs. */
export const BOOK_FORMATS = "EPUB, PDF, DOCX, DOC, ODT, RTF, TXT, HTML, Markdown, FB2, MOBI, AZW3";
export const PICTURE_FORMATS = "CBZ, ZIP, JPG, PNG, WebP, BMP, GIF, TIFF";

export const SUPPORTED_IMPORT_EXTENSIONS: ReadonlySet<string> = new Set([
  "pdf", "epub", "txt", "cbz", "zip", "jpg", "jpeg", "png", "webp", "bmp", "gif", "tiff",
  "docx", "doc", "odt", "rtf", "html", "htm", "xhtml", "md", "markdown", "fb2", "mobi", "azw", "azw3", "prc",
]);

export function extensionOf(name: string): string {
  const i = name.lastIndexOf(".");
  return i >= 0 ? name.slice(i + 1).toLowerCase() : "";
}

export function isSupportedFile(name: string): boolean {
  return SUPPORTED_IMPORT_EXTENSIONS.has(extensionOf(name));
}

export function formatBytes(n: number): string {
  if (!Number.isFinite(n) || n <= 0) return "0 B";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(2)} MB`;
}

/** Split picked files into supported/rejected lists, preserving order. */
export function partitionSupported<T extends { name: string }>(
  files: readonly T[],
): { supported: T[]; rejected: T[] } {
  const supported: T[] = [];
  const rejected: T[] = [];
  for (const f of files) (isSupportedFile(f.name) ? supported : rejected).push(f);
  return { supported, rejected };
}
