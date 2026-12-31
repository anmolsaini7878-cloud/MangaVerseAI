// Recently deleted, for the manga Library and for Books: restore, or delete forever.
import { forwardRef, useCallback, useEffect, useImperativeHandle, useState } from "react";
import { deleteForever, listTrash, restoreFromTrash, type TrashItem } from "../services/v2Api";
import { useToast } from "./ui/Toast";

export interface RecentlyDeletedHandle { load: () => Promise<void> }

export const RecentlyDeleted = forwardRef<RecentlyDeletedHandle, { kind: TrashItem["kind"]; onRestored: () => void }>(function RecentlyDeleted({ kind, onRestored }, ref) {
  const { toast } = useToast();
  const [trash, setTrash] = useState<TrashItem[]>([]);
  const load = useCallback(async () => {
    try { setTrash((await listTrash()).filter((t) => t.kind === kind)); } catch { /* the list of books still works without it */ }
  }, [kind]);
  useEffect(() => { void load(); }, [load]);
  useImperativeHandle(ref, () => ({ load }), [load]);

  const restore = async (t: TrashItem) => {
    try {
      await restoreFromTrash(t.manga_id);
      toast({ type: "success", title: "Restored", message: t.title });
      onRestored();
      await load();
    } catch (e) {
      toast({ type: "error", title: "Could not restore", message: e instanceof Error ? e.message : String(e) });
    }
  };
  const eraseForever = async (t: TrashItem) => {
    if (!window.confirm(`Delete “${t.title}” forever? This cannot be undone.`)) return;
    try {
      await deleteForever(t.manga_id);
      toast({ type: "success", title: "Deleted forever", message: t.title });
      await load();
    } catch (e) {
      toast({ type: "error", title: "Could not delete", message: e instanceof Error ? e.message : String(e) });
    }
  };

  if (!trash.length) return null;
  return (
    <details className="mv-panel mt-4 p-4" data-testid="recently-deleted">
      <summary className="cursor-pointer text-sm font-semibold text-ink-300">Recently deleted ({trash.length})</summary>
      <p className="mt-2 text-xs text-ink-500">Kept until you delete them forever. Restoring brings back {kind === "book" ? "the book with its place, bookmarks, notes and translations" : "pages, OCR and your corrections, progress, bookmarks, notes and Story data"}.</p>
      <ul className="mt-2 divide-y divide-ink-800">
        {trash.map((t) => (
          <li key={t.manga_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-sm">
            <span className="min-w-0 truncate text-ink-200">
              {t.title} <span className="text-xs text-ink-500">· {t.page_count} {kind === "book" ? "section(s)" : "page(s)"} · deleted {new Date(t.deleted_at).toLocaleString()}</span>
            </span>
            <span className="flex gap-2">
              <button onClick={() => void restore(t)} className="mv-btn mv-btn-ghost mv-btn-sm" aria-label={`Restore ${t.title}`}>Restore</button>
              <button onClick={() => void eraseForever(t)} className="mv-btn mv-btn-sm border-red-500/50 text-red-300 hover:bg-red-900/30" aria-label={`Delete ${t.title} forever`}>Delete forever</button>
            </span>
          </li>
        ))}
      </ul>
    </details>
  );
});
