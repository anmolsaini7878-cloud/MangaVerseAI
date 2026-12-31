// Settings → Backup & Restore. Backups never contain API keys. Restore always
// shows a dry-run preview first and the server snapshots current data before
// merging (newer local data is kept).
import { useRef, useState } from "react";
import { backupExportUrl, backupImport, type BackupReport } from "../services/v2Api";

export default function BackupPanel() {
  const fileRef = useRef<HTMLInputElement>(null);
  const [pending, setPending] = useState<string | null>(null);
  const [preview, setPreview] = useState<BackupReport | null>(null);
  const [done, setDone] = useState<BackupReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const summarize = (r: BackupReport) => {
    const books = Object.values(r.books);
    return `${books.length} book(s) to merge${r.skipped_books?.length ? `, ${r.skipped_books.length} skipped (not in this library)` : ""}`;
  };

  return (
    <div className="space-y-3 text-sm">
      <a
        href={backupExportUrl()}
        download
        className="inline-flex min-h-11 items-center rounded bg-shu-600 px-4 py-2 text-white hover:bg-shu-500"
      >
        Download backup
      </a>
      <p className="text-[11px] text-ink-400">
        Includes progress, bookmarks, highlights, notes, queues, pronunciations, story memory, cleaning choices
        and your OCR corrections. Never includes API keys or the manga files themselves.
      </p>

      <div>
        <input
          ref={fileRef}
          type="file"
          accept="application/json,.json"
          aria-label="Backup file to restore"
          className="block text-xs text-ink-300"
          onChange={async (e) => {
            const f = e.target.files?.[0];
            setPreview(null);
            setDone(null);
            setError(null);
            if (!f) return;
            setBusy(true);
            try {
              const text = await f.text();
              setPending(text);
              setPreview(await backupImport(text, true));
            } catch (err) {
              setPending(null);
              setError(err instanceof Error ? err.message : String(err));
            } finally {
              setBusy(false);
            }
          }}
        />
      </div>

      {preview && pending && (
        <div className="rounded-lg border border-kin-500/30 bg-kin-900/10 p-3 text-xs">
          <div className="font-semibold text-kin-200">Preview (nothing changed yet)</div>
          <div className="mt-1 text-ink-300">{summarize(preview)}</div>
          <div className="mt-1 text-ink-400">
            A snapshot of your current data is saved first. Where your current data is newer, it is kept.
          </div>
          <div className="mt-2 flex gap-2">
            <button
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  setDone(await backupImport(pending, false));
                  setPreview(null);
                  setPending(null);
                  if (fileRef.current) fileRef.current.value = "";
                } catch (err) {
                  setError(err instanceof Error ? err.message : String(err));
                } finally {
                  setBusy(false);
                }
              }}
              className="min-h-11 rounded bg-shu-600 px-3 py-1.5 text-white hover:bg-shu-500 disabled:opacity-50"
            >
              Restore
            </button>
            <button
              onClick={() => {
                setPreview(null);
                setPending(null);
                if (fileRef.current) fileRef.current.value = "";
              }}
              className="min-h-11 rounded border border-ink-600 px-3 py-1.5 text-ink-300"
            >
              Cancel
            </button>
          </div>
        </div>
      )}
      {done && (
        <p className="text-xs text-green-300">
          Restored: {summarize(done)}. Safety snapshot: {done.snapshot ?? "none"}.
        </p>
      )}
      {error && <p className="text-xs text-red-300">Backup error: {error}</p>}
    </div>
  );
}
