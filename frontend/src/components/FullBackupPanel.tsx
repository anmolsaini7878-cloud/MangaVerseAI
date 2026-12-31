// Settings → Backup and Restore: the complete library in one file. The restore
// takes place at the next start; the present library is set aside, not deleted.
import { useCallback, useEffect, useRef, useState } from "react";
import { absoluteApiUrl } from "../services/apiClient";

interface Counts { manga: number; books: number; magic: number }
interface Status {
  pending: string | null; can_undo: boolean; aside: string | null;
  last: { ok: boolean; kind?: string; at?: string; error?: string } | null; size?: { files: number; bytes: number; counts: Counts };
}
interface Checked { upload: string; created_at: string | null; files: number; bytes: number; counts: Counts; now: Counts }

const mb = (n: number) => (n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`);
const what = (c: Counts) => `${c.manga} manga, ${c.books} book${c.books === 1 ? "" : "s"}, ${c.magic} Magic chapter${c.magic === 1 ? "" : "s"}`;
async function call<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(absoluteApiUrl(`/api/backup/full/${path}`), init);
  const j = await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof j?.detail === "string" ? j.detail : `${r.status} ${r.statusText}`);
  return j as T;
}
const post = <T,>(path: string, body: unknown) => call<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });

export default function FullBackupPanel() {
  const [st, setSt] = useState<Status | null>(null);
  const [checked, setChecked] = useState<Checked | null>(null);
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const file = useRef<HTMLInputElement>(null);
  const load = useCallback(() => { call<Status>("status?size=true").then(setSt, (e) => setError(String(e.message ?? e))); }, []);
  useEffect(load, [load]);

  const run = async (label: string, fn: () => Promise<void>) => {
    setBusy(label); setError(null);
    try { await fn(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); } finally { setBusy(null); if (file.current) file.current.value = ""; }
  };
  const forget = () => { setChecked(null); setSure(false); };

  return (
    <div className="space-y-3 text-sm" data-testid="full-backup">
      <h3 className="font-semibold text-ink-100">Complete backup</h3>
      <p className="text-xs text-ink-400">
        One ZIP file with everything: your manga, books and Magic chapters, reading places, bookmarks, notes, highlights, pronunciations, OCR text and
        corrections, saved translations and narration texts, and preferences. For a new computer or a new Windows installation.
      </p>
      <p className="text-xs text-ink-400">
        Not in it: API keys, paired devices, ready voice files (made again when you listen) and logs. The file is not encrypted: keep it where only you can open it.
      </p>
      <a href={absoluteApiUrl("/api/backup/full")} download className="mv-btn mv-btn-primary inline-flex" data-testid="full-backup-download">
        Download complete backup{st?.size ? ` (about ${mb(st.size.bytes)})` : ""}
      </a>

      {st?.last && <p className={`text-xs ${st.last.ok ? "text-green-300" : "text-red-300"}`} role="status" data-testid="full-backup-last">
        {st.last.ok ? (st.last.kind === "undo" ? "The earlier library is back." : "The backup was restored.") : st.last.error}
        {st.last.ok && st.aside ? ` The library from before is kept in ${st.aside}.` : ""}</p>}

      {st?.pending ? (
        <div className="mv-note mv-note-warn" role="status" data-testid="full-backup-pending">
          <p className="font-semibold">{st.pending === "undo" ? "The earlier library is put back" : "The backup is put in place"} at the next start.</p>
          <p className="mt-1 text-xs">Close the MangaVerse window on this computer and start it again. Until then nothing changes. What you read from now on stays with the library that is set aside.</p>
          <button className="mv-btn mv-btn-ghost mv-btn-sm mt-2" disabled={busy !== null} onClick={() => void run("Cancelling…", async () => { await post("cancel", {}); load(); })}>Do not restore</button>
        </div>
      ) : (
        <div>
          <label className="block text-xs text-ink-300">Restore a complete backup (.zip)
            <input ref={file} type="file" accept=".zip,application/zip" disabled={busy !== null} data-testid="full-backup-file" className="mt-1 block text-xs"
              onChange={(e) => { const f = e.target.files?.[0]; forget(); if (f) void run("Checking every file in the backup…", async () => {
                setChecked(await call<Checked>("check", { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: f })); }); }} />
          </label>
          {checked && (
            <div className="mv-note mv-note-warn mt-2" data-testid="full-backup-preview">
              <p className="font-semibold">The backup is complete and undamaged. Nothing has changed yet.</p>
              <ul className="mt-1 list-disc pl-5 text-xs">
                <li>In the backup{checked.created_at ? ` of ${new Date(checked.created_at).toLocaleString()}` : ""}: {what(checked.counts)} ({mb(checked.bytes)}).</li>
                <li>On this computer now: {what(checked.now)}.</li>
              </ul>
              <p className="mt-1 text-xs">The backup takes the place of the present library; the two are not mixed. The present one is moved aside, not deleted, and can be put back here. API keys and your permission for sending pictures stay as they are.</p>
              <label className="mt-2 flex items-center gap-2 text-xs"><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} data-testid="full-backup-sure" />
                Yes, use the backup instead of the present library</label>
              <div className="mt-2 flex gap-2">
                <button className="mv-btn mv-btn-primary mv-btn-sm" disabled={!sure || busy !== null} data-testid="full-backup-restore"
                  onClick={() => void run("Unpacking…", async () => { await post("restore", { upload: checked.upload, confirm: true }); forget(); load(); })}>Restore</button>
                <button className="mv-btn mv-btn-ghost mv-btn-sm" disabled={busy !== null} onClick={() => { forget(); void run("Cancelling…", async () => { await post("cancel", {}); }); }}>Cancel</button>
              </div>
            </div>
          )}
          {st?.can_undo && !checked && (
            <button className="mt-2 text-xs underline" disabled={busy !== null} data-testid="full-backup-undo"
              onClick={() => void run("…", async () => { await post("undo", { confirm: true }); load(); })}>Undo the last restore (at the next start)</button>
          )}
        </div>
      )}
      {busy && <p className="text-xs text-ink-300" role="status">{busy}</p>}
      {error && <p className="text-xs text-red-300" role="alert" data-testid="full-backup-error">{error}</p>}
    </div>
  );
}
