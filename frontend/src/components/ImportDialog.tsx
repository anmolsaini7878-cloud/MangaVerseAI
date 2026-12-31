// Import dialog — drag-and-drop + native file picker for manga import.
import { useCallback, useEffect, useRef, useState } from "react";
import { DuplicateImportError, getImportProgress, importAny, LIBRARY_CHANGED_EVENT, rememberImportRoute, routeFor, type ImportProgress } from "../services/apiClient";
import { useToast } from "./ui/Toast";
import { Icon } from "./ui/Icon";
import {
  ACCEPT_ATTRIBUTE,
  formatBytes,
  partitionSupported,
  BOOK_FORMATS,
  PICTURE_FORMATS,
} from "../lib/importFiles";

export interface ImportDialogProps {
  open: boolean;
  onClose: () => void;
  /** Called with the route of the reader that fits the content. */
  onImported: (route: string) => void;
  backendOnline: boolean | null;
}

// Matches the backend's supported import formats.
const ACCEPT = ACCEPT_ATTRIBUTE;

export function ImportDialog({ open, onClose, onImported, backendOnline }: ImportDialogProps) {
  const { toast } = useToast();
  const inputRef = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState<File[]>([]);
  const [importing, setImporting] = useState(false);
  const [, setProgress] = useState<{ loaded: number; total: number } | null>(null);
  // Bytes uploaded so far; once all are sent the server is extracting pages.
  const [upload, setUpload] = useState<{ sent: number; total: number } | null>(null);
  const [duplicate, setDuplicate] = useState<{ id: string; title: string; message: string } | null>(null);
  // What the server reports while it prepares the pages (after the upload).
  const [server, setServer] = useState<ImportProgress | null>(null);
  // A failure stays visible in the dialog (a toast is easy to miss).
  const [failure, setFailure] = useState<string | null>(null);

  // Reset the picked files when the dialog closes so a second open starts clean.
  useEffect(() => {
    if (!open) {
      setSelected([]);
      setProgress(null);
      setImporting(false);
      setDuplicate(null);
      setFailure(null);
      setServer(null);
    }
  }, [open]);

  const handleFiles = useCallback((files: FileList | File[] | null) => {
    if (!files) return;
    const arr = Array.from(files);
    if (arr.length === 0) return;
    const { supported, rejected } = partitionSupported(arr);
    if (rejected.length > 0) {
      toast({
        type: "warn",
        title: "Unsupported file",
        message: `${rejected.map((f) => f.name).join(", ")} — supported: ${BOOK_FORMATS}, ${PICTURE_FORMATS}.`,
      });
    }
    if (supported.length > 0) { setSelected(supported); setDuplicate(null); setFailure(null); }
  }, [toast]);

  const startImport = useCallback(async (allowDuplicate = false) => {
    if (selected.length === 0) return;
    if (!backendOnline) {
      toast({ type: "error", title: "Backend offline", message: "Import requires the backend to be running." });
      return;
    }
    setImporting(true);
    setProgress({ loaded: 0, total: selected.length });
    setFailure(null);
    setServer(null);
    const importId = typeof crypto !== "undefined" && "randomUUID" in crypto
      ? crypto.randomUUID()
      : `imp-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
    // Poll the server's progress while it checks, extracts and saves.
    let polling = true;
    const poll = async () => {
      while (polling) {
        const p = await getImportProgress(importId);
        if (polling && p && p.stage !== "unknown") setServer(p);
        await new Promise((r) => setTimeout(r, 700));
      }
    };
    void poll();
    try {
      setDuplicate(null);
      const result = await importAny(selected, allowDuplicate, (sent, total) => setUpload({ sent, total }), importId);
      const where = result.reader === "books" ? "Books Reader" : "Manga Reader";
      const what = result.classification.kind_label ? ` as ${result.classification.kind_label}` : "";
      toast({ type: "success", title: `Imported — opening in the ${where}${what}`, message: `"${result.title}": ${result.classification.reason}.` });
      const damaged = result.damaged_pages ?? [];
      if (damaged.length) toast({ type: "warn", duration: 15000, title: damaged.length === 1 ? `Page ${damaged[0]} is damaged` : `${damaged.length} pages are damaged`,
        message: `The picture${damaged.length === 1 ? " is" : "s are"} cut off or incomplete in the file${damaged.length > 1 ? ` (pages ${damaged.slice(0, 12).join(", ")}${damaged.length > 12 ? " …" : ""})` : ""}. The rest was imported; use a complete copy of the file to repair it.` });
      setSelected([]);
      if (result.reader === "manga") window.dispatchEvent(new CustomEvent(LIBRARY_CHANGED_EVENT, { detail: { mangaId: result.id } }));
      rememberImportRoute(result);
      onImported(routeFor(result));
      onClose();
    } catch (e) {
      if (e instanceof DuplicateImportError) {
        setDuplicate({ id: e.duplicateOf, title: e.existingTitle, message: e.message });
      } else {
        const msg = e instanceof Error ? e.message : String(e);
        setFailure(msg);
        toast({ type: "error", title: "Import failed", message: msg });
      }
    } finally {
      polling = false;
      setImporting(false);
      setProgress(null);
      setUpload(null);
      setServer(null);
    }
  }, [selected, backendOnline, toast, onClose, onImported]);

  if (!open) return null;

  const totalBytes = selected.reduce((sum, f) => sum + f.size, 0);

  return (
    <div className="mv-overlay" role="dialog" aria-modal="true" aria-label="Import manga" onKeyDown={(e) => { if (e.key === "Escape" && !importing) onClose(); }}>
      {/* Backdrop. It must stay BELOW the card: a positioned element paints above
          a static sibling, so without an explicit z-index this overlay covered the
          dialog and swallowed every click (the native file picker never opened). */}
      <div className="absolute inset-0 z-0" onClick={importing ? undefined : onClose} aria-hidden="true" />
      <div
        className="mv-dialog relative z-10 max-w-lg"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between mb-4">
          <h2 className="mv-display text-2xl text-white">Import Manga</h2>
          <button onClick={onClose} disabled={importing} className="mv-icon-btn -mr-2" aria-label="Close"><Icon name="close" /></button>
        </div>
        <p className="text-sm text-ink-400 mb-4">
          Supports PDF, CBZ, ZIP, JPG, PNG, WebP, BMP, GIF, TIFF. Multiple image files form one chapter.
        </p>

        <div
          className="mb-4 rounded-lg border-2 border-dashed border-ink-600 bg-black/20 p-7 text-center transition hover:border-shu-500"
          onDrop={(e) => { e.preventDefault(); if (!importing) handleFiles(e.dataTransfer.files); }}
          onDragOver={(e) => e.preventDefault()}
          onDragLeave={(e) => e.preventDefault()}
        >
          <Icon name="import" className="mx-auto mb-3 h-9 w-9 text-shu-400" />
          <p className="text-ink-200 mb-4">Drag &amp; drop any reading file here — manga, comics, webtoons, books or novels</p>
          <button
            type="button"
            id="import-choose"
            autoFocus
            onClick={(e) => { e.stopPropagation(); inputRef.current?.click(); }}
            disabled={importing}
            className="mv-btn mv-btn-primary"
          >
            Choose File
          </button>
          <button
            type="button"
            data-testid="import-paste"
            onClick={(e) => { e.stopPropagation(); onClose(); window.dispatchEvent(new Event("mv-open-paste")); }}
            disabled={importing}
            title="Paste copied page images, a web chapter or text (Ctrl+V works too)"
            className="mv-btn mv-btn-ghost ml-2"
          >
            Paste instead
          </button>
          <p className="text-xs text-ink-500 mt-2">Comics: PDF, CBZ, ZIP, page pictures. Books: {BOOK_FORMATS} (without copy protection). Or copy pages or a chapter and paste (Ctrl+V).</p>
          {/* Visually hidden but still rendered, so click() is allowed to open the
              native picker in every browser. */}
          <input
            ref={inputRef}
            type="file"
            multiple
            accept={ACCEPT}
            className="sr-only"
            tabIndex={-1}
            disabled={importing}
            onChange={(e) => {
              handleFiles(e.target.files);
              // Allow re-selecting the same file later.
              e.target.value = "";
            }}
          />
        </div>

        {selected.length > 0 && (
          <div className="mb-4 rounded-lg border border-ink-700/60 bg-ink-950/60 p-3">
            <div className="flex items-center justify-between mb-2">
              <span className="text-xs font-semibold text-ink-300">
                {selected.length} file{selected.length > 1 ? "s" : ""} selected · {formatBytes(totalBytes)}
              </span>
              <button
                type="button"
                onClick={() => setSelected([])}
                disabled={importing}
                className="text-xs text-ink-400 hover:text-white disabled:opacity-40"
              >
                Clear
              </button>
            </div>
            <ul className="space-y-1 max-h-28 overflow-auto">
              {selected.map((f, i) => (
                <li key={`${f.name}-${i}`} className="flex items-center justify-between gap-2 text-xs">
                  <span className="text-ink-200 truncate">{f.name}</span>
                  <span className="text-ink-500 flex-shrink-0">{formatBytes(f.size)}</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {importing && (
          <div className="mb-4" data-testid="import-progress">
            {(() => {
              const uploading = !upload || upload.sent < upload.total;
              const serverBusy = !uploading && server && server.stage !== "done" && server.stage !== "failed";
              const label = uploading
                ? `Step 1 of 2 · Uploading ${upload ? `${(upload.sent / 2 ** 20).toFixed(0)} / ${(upload.total / 2 ** 20).toFixed(0)} MB` : "…"}`
                : `Step 2 of 2 · ${serverBusy && server?.message ? server.message : "Upload complete — preparing pages on this computer…"}`;
              const pct = uploading
                ? (upload ? (100 * upload.sent) / Math.max(1, upload.total) : 0)
                : serverBusy && server?.total ? (100 * (server.done ?? 0)) / Math.max(1, server.total) : 100;
              return (
                <>
                  <div className="flex justify-between text-xs text-ink-400 mb-1">
                    <span data-testid="import-stage" data-stage={uploading ? "uploading" : server?.stage ?? "processing"}>{label}</span>
                  </div>
                  <div className="w-full bg-ink-700 h-2 rounded-full overflow-hidden">
                    <div
                      className={`h-full transition-[width] ${uploading ? "bg-shu-500" : serverBusy && server?.total ? "bg-shu-500" : "bg-shu-500 animate-pulse motion-reduce:animate-none"}`}
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </>
              );
            })()}
            <p className="mt-1 text-xs text-ink-500">Large books can take a minute or two. Keep this window open.</p>
          </div>
        )}

        {failure && !importing && (
          <div role="alert" data-testid="import-error" className="mb-2 rounded-lg border border-red-500/40 bg-red-950/40 p-3 text-sm text-red-100">
            <p className="font-semibold">Import failed — nothing was added to your library.</p>
            <p className="mt-1 break-words text-red-200/90">{failure}</p>
            <button
              type="button"
              onClick={() => void startImport(false)}
              className="mt-2 rounded border border-red-400/50 px-3 py-1.5 text-red-100 hover:bg-red-900/40"
            >
              Try again
            </button>
          </div>
        )}

        {duplicate && !importing && (
          <div role="alert" data-testid="import-duplicate" className="mb-2 rounded-lg border border-kin-500/40 bg-kin-950/40 p-3 text-sm text-kin-100">
            <p className="mb-2">{duplicate.message} Nothing was imported.</p>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                onClick={() => { const id = duplicate.id; setSelected([]); setDuplicate(null); onImported(routeFor({ reader: "manga", id })); onClose(); }}
                className="rounded bg-shu-600 px-3 py-1.5 text-white hover:bg-shu-500"
              >
                Open “{duplicate.title}”
              </button>
              <button
                type="button"
                onClick={() => void startImport(true)}
                className="rounded border border-kin-500/50 px-3 py-1.5 text-kin-200 hover:bg-kin-900/40"
              >
                Import a second copy
              </button>
            </div>
          </div>
        )}

        <div className="flex justify-end gap-2 pt-4">
          <button onClick={onClose} disabled={importing} className="mv-btn mv-btn-ghost">Cancel</button>
          <button
            onClick={() => void startImport(false)}
            id="import-confirm"
            disabled={importing || selected.length === 0 || !backendOnline}
            className="mv-btn mv-btn-primary"
          >
            {importing ? "Importing…" : `Import${selected.length > 1 ? ` ${selected.length} files` : ""}`}
          </button>
        </div>
      </div>
    </div>
  );
}
