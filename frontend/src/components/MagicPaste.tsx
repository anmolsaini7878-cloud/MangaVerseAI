// Magic Copy-Paste: press Ctrl+V anywhere in MangaVerse (outside a text field),
// or use the "📋 Paste" button, and the app shows what the clipboard really
// holds: page images (imported as one chapter through the normal, validated
// archive import), long text (opened as a book), and image links it cannot
// download. Nothing is imported until the user confirms. Works without the
// browser extension.
import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "../router";
import { analyzePaste, pageNames, type PasteAnalysis, type PastedFile } from "../lib/pasteDetect";
import { checkPages, type PasteCheck } from "../lib/pasteCheck";
import { buildZip } from "../lib/zipStore";
import { DuplicateImportError, importManga, LIBRARY_CHANGED_EVENT } from "../services/apiClient";
import { importBookText } from "../services/booksApi";

export const OPEN_PASTE_EVENT = "mv-open-paste";

function isEditable(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
}

async function fromDataTransfer(dt: DataTransfer): Promise<{ files: PastedFile[]; html: string; text: string }> {
  const files: PastedFile[] = [];
  for (const f of Array.from(dt.files)) files.push({ name: f.name, type: f.type, bytes: new Uint8Array(await f.arrayBuffer()) });
  return { files, html: dt.getData("text/html") || "", text: dt.getData("text/plain") || "" };
}

/** Async Clipboard API (button): needs a user gesture; the browser may ask. */
async function fromClipboardApi(): Promise<{ files: PastedFile[]; html: string; text: string }> {
  const files: PastedFile[] = [];
  let html = "";
  let text = "";
  const items = await navigator.clipboard.read();
  for (const [i, item] of items.entries()) {
    for (const type of item.types) {
      const blob = await item.getType(type);
      if (type.startsWith("image/")) files.push({ name: `clipboard image ${i + 1}`, type, bytes: new Uint8Array(await blob.arrayBuffer()) });
      else if (type === "text/html") html += await blob.text();
      else if (type === "text/plain") text += await blob.text();
    }
  }
  return { files, html, text };
}

function defaultTitle(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `Pasted chapter ${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}.${pad(d.getMinutes())}`;
}

export function MagicPaste() {
  const navigate = useNavigate();
  const [analysis, setAnalysis] = useState<PasteAnalysis | null>(null);
  const [title, setTitle] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [includeCut, setIncludeCut] = useState(false);
  const check: PasteCheck | null = useMemo(() => (analysis?.images.length ? checkPages(analysis.images) : null), [analysis]);
  /** Images to import: page order (when numbered), cut-off ones left out unless asked. */
  const pages = useMemo(() => {
    if (!analysis || !check) return analysis?.images ?? [];
    const cut = new Set(check.incomplete);
    return check.order.map((i) => analysis.images[i]).filter((im) => includeCut || !cut.has(im.name));
  }, [analysis, check, includeCut]);

  const open = useCallback(async (read: () => Promise<{ files: PastedFile[]; html: string; text: string }>) => {
    setError(null);
    try {
      const input = await read();
      const a = analyzePaste(input);
      setTitle(defaultTitle());
      setAnalysis(a);
    } catch (e) {
      setTitle(defaultTitle());
      setAnalysis(analyzePaste({ files: [], html: "", text: "" }));
      setError(e instanceof DOMException && e.name === "NotAllowedError"
        ? "The browser blocked clipboard access. Press Ctrl+V on this page instead (that needs no permission)."
        : `Could not read the clipboard: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, []);

  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      if (isEditable(e.target) || !e.clipboardData || busy) return; // typing into a field stays normal
      if (window.location.pathname.startsWith("/magic-paste")) return; // that page handles its own pastes
      const dt = e.clipboardData;
      const useful = dt.files.length > 0 || dt.types.includes("text/html") || (dt.getData("text/plain") || "").trim().length > 0;
      if (!useful) return;
      e.preventDefault();
      void open(() => fromDataTransfer(dt));
    };
    const onButton = () => {
      if (window.location.pathname.startsWith("/magic-paste")) return; // the page's own Paste button is used there
      void open(fromClipboardApi);
    };
    window.addEventListener("paste", onPaste);
    window.addEventListener(OPEN_PASTE_EVENT, onButton);
    return () => {
      window.removeEventListener("paste", onPaste);
      window.removeEventListener(OPEN_PASTE_EVENT, onButton);
    };
  }, [open, busy]);

  const thumbs = useMemo(
    () => pages.slice(0, 12).map((im) => URL.createObjectURL(new Blob([im.bytes as Uint8Array<ArrayBuffer>], { type: im.type }))),
    [pages],
  );
  useEffect(() => () => thumbs.forEach((u) => URL.revokeObjectURL(u)), [thumbs]);

  if (!analysis) return null;
  const close = () => { if (!busy) { setAnalysis(null); setError(null); } };
  const a = analysis;

  const importImages = async () => {
    setBusy(true);
    setError(null);
    try {
      const names = pageNames(pages);
      // Bytes are stored as pasted (no re-encoding): full image quality kept.
      const zip = buildZip(pages.map((im, i) => ({ name: names[i], data: im.bytes })));
      const safe = (title.trim() || defaultTitle()).replace(/[^\p{L}\p{N} ._-]+/gu, " ").trim().slice(0, 120) || "Pasted chapter";
      const file = new File([zip as Uint8Array<ArrayBuffer>], `${safe}.cbz`, { type: "application/zip" });
      const res = await importManga([file]);
      window.dispatchEvent(new CustomEvent(LIBRARY_CHANGED_EVENT, { detail: { mangaId: res.manga_id } }));
      setAnalysis(null);
      navigate(`/reader/${res.manga_id}`);
    } catch (e) {
      if (e instanceof DuplicateImportError) {
        setAnalysis(null);
        navigate(`/reader/${e.duplicateOf}`);
        return;
      }
      setError(`Import failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  const importText = async () => {
    setBusy(true);
    setError(null);
    try {
      const book = await importBookText(a.text, title.startsWith("Pasted chapter") ? "" : title, a.html);
      setAnalysis(null);
      navigate(`/books/${book.book_id}`);
    } catch (e) {
      setError(`Import failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mv-overlay" role="dialog" aria-modal="true" aria-label="Paste" onKeyDown={(e) => { if (e.key === "Escape") close(); }} data-testid="magic-paste">
      <div className="mv-dialog max-w-2xl">
        <h2 className="mv-display mb-3 text-2xl text-white">Pasted content</h2>
        <ul className="mb-3 space-y-1 text-sm text-ink-300" data-testid="paste-summary">
          <li>{a.images.length} page image{a.images.length === 1 ? "" : "s"} found{a.duplicates ? ` (${a.duplicates} exact duplicate${a.duplicates === 1 ? "" : "s"} removed)` : ""}.</li>
          {a.text.length > 0 && <li>{a.text.length.toLocaleString()} characters of text{a.kind === "text" || a.kind === "mixed" ? "" : " (too short to open as a book)"}.</li>}
          {a.imageLinks.length > 0 && (
            <li className="text-kin-300">
              {a.imageLinks.length} image link{a.imageLinks.length === 1 ? "" : "s"} without image data: websites usually put only links on the
              clipboard, and MangaVerse does not download pages from websites here. Use the MangaVerse browser extension, or save the
              images and import them.
            </li>
          )}
          {a.rejected.length > 0 && (
            <li className="text-kin-300">Not imported: {a.rejected.slice(0, 5).map((r) => `${r.name} (${r.reason})`).join("; ")}{a.rejected.length > 5 ? "…" : ""}</li>
          )}
          {check?.reordered && (
            <li data-testid="paste-reordered">Put in page-number order from the file names (copied files arrive in the order they were selected).</li>
          )}
          {check && check.missingNumbers.length > 0 && (
            <li className="text-kin-300" data-testid="paste-missing">
              Possibly missing page{check.missingNumbers.length === 1 ? "" : "s"}: {check.missingNumbers.slice(0, 12).join(", ")}
              {check.missingNumbers.length > 12 ? "…" : ""} (gaps in the page numbers).
            </li>
          )}
          {check && check.incomplete.length > 0 && (
            <li className="text-kin-300" data-testid="paste-incomplete">
              {check.incomplete.length} image{check.incomplete.length === 1 ? " is" : "s are"} cut off (the file ends early — an
              interrupted download or copy): {check.incomplete.slice(0, 4).join(", ")}.{" "}
              <label className="ml-1 inline-flex items-center gap-1">
                <input type="checkbox" checked={includeCut} onChange={(e) => setIncludeCut(e.target.checked)} data-testid="paste-include-cut" />
                import them anyway
              </label>
            </li>
          )}
          {check && check.oddSize.length > 0 && (
            <li className="text-ink-400" data-testid="paste-odd">
              Different size from the other pages (an ad, credits or a cropped page?): {check.oddSize.slice(0, 4).join(", ")}. Kept.
            </li>
          )}
          {a.kind === "empty" && !error && <li>Nothing that can be imported was found on the clipboard.</li>}
        </ul>
        {thumbs.length > 0 && (
          <div className="mb-3 grid grid-cols-6 gap-1">
            {thumbs.map((u, i) => (
              <figure key={u} className="relative">
                <img src={u} alt={`page ${i + 1}`} className="h-20 w-full rounded object-cover" />
                <figcaption className="absolute bottom-0 left-0 bg-black/70 px-1 text-[10px]">{i + 1}</figcaption>
              </figure>
            ))}
          </div>
        )}
        {(a.images.length > 0 || a.kind === "text" || a.kind === "mixed") && (
          <label className="mb-3 block text-sm">
            Title
            <input value={title} onChange={(e) => setTitle(e.target.value)} data-testid="paste-title"
              className="mv-input mt-1 w-full" />
          </label>
        )}
        {error && <div role="alert" className="mb-3 rounded border border-red-500/40 bg-red-900/20 p-2 text-sm text-red-200">{error}</div>}
        <div className="flex flex-wrap justify-end gap-2">
          <button onClick={close} disabled={busy} autoFocus className="mv-btn mv-btn-ghost">Cancel</button>
          {(a.kind === "text" || a.kind === "mixed") && (
            <button onClick={() => void importText()} disabled={busy} data-testid="paste-as-book"
              className="mv-btn mv-btn-primary">Open text as a book</button>
          )}
          {pages.length > 0 && (
            <button onClick={() => void importImages()} disabled={busy} data-testid="paste-import-images"
              className="mv-btn mv-btn-primary">
              {busy ? "Importing…" : `Import ${pages.length} page${pages.length === 1 ? "" : "s"} as a chapter`}
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
