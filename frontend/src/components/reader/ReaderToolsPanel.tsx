// Bookmarks, notes and highlights for the open book, with jump-to-page.
import { useState } from "react";
import type { BookUserData } from "../../services/v2Api";

export default function ReaderToolsPanel(props: {
  data: BookUserData | null;
  page: number;
  onJump: (page: number) => void;
  onAddBookmark: () => void;
  onAddNote: (text: string) => Promise<void>;
  onEditNote: (id: string, text: string) => Promise<void>;
  onDelete: (collection: "bookmarks" | "highlights" | "notes", id: string) => void;
  onSetCover?: () => Promise<void>;
  onClose: () => void;
}) {
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const d = props.data;
  const sorted = <T extends { page: number }>(xs: T[] | undefined) => [...(xs ?? [])].sort((a, b) => a.page - b.page);

  const Item = ({ page, text, onDel }: { page: number; text: string; onDel: () => void }) => (
    <li className="flex items-start justify-between gap-2 rounded bg-ink-800/60 px-2 py-1.5">
      <button onClick={() => props.onJump(page)} className="min-h-9 flex-1 text-left text-xs text-ink-200 hover:text-kin-300">
        <span className="mr-1 text-kin-400">p.{page}</span>
        {text}
      </button>
      <button onClick={onDel} aria-label="Delete" className="min-h-9 min-w-9 rounded text-xs text-red-300 hover:bg-red-900/30">✕</button>
    </li>
  );

  return (
    <aside
      aria-label="Bookmarks, notes and highlights"
      className="fixed inset-y-0 right-0 z-40 flex w-80 max-w-[90vw] flex-col border-l border-ink-700 bg-ink-950 shadow-2xl"
    >
      <div className="flex items-center justify-between border-b border-ink-700 px-3 py-2">
        <h2 className="font-semibold text-kin-300">My notes</h2>
        <button onClick={props.onClose} aria-label="Close" className="min-h-11 min-w-11 rounded text-ink-300 hover:bg-ink-800">✕</button>
      </div>
      <div className="flex-1 space-y-4 overflow-y-auto p-3 text-sm">
        {props.onSetCover && (
          <button
            onClick={() => void props.onSetCover?.()}
            className="min-h-10 w-full rounded border border-kin-500/40 px-3 text-left text-xs text-kin-200 hover:bg-kin-900/30"
          >
            Use page {props.page} as the book cover
          </button>
        )}
        <section>
          <div className="mb-1 flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase text-ink-400">Bookmarks</h3>
            <button onClick={props.onAddBookmark} className="min-h-9 rounded bg-shu-600 px-2 text-xs text-white hover:bg-shu-500">
              + Page {props.page}
            </button>
          </div>
          {!d?.bookmarks.length && <p className="text-[11px] text-ink-500">No bookmarks yet.</p>}
          <ul className="space-y-1">
            {sorted(d?.bookmarks).map((b) => (
              <Item key={b.id} page={b.page} text={b.label || (b.region ? "Selected area" : "Page")} onDel={() => props.onDelete("bookmarks", b.id)} />
            ))}
          </ul>
        </section>

        <section>
          <h3 className="mb-1 text-xs font-semibold uppercase text-ink-400">Notes</h3>
          <form
            className="mb-2 flex gap-1"
            onSubmit={async (e) => {
              e.preventDefault();
              if (!note.trim()) return;
              setSaving(true);
              try {
                await props.onAddNote(note.trim());
                setNote("");
              } finally {
                setSaving(false);
              }
            }}
          >
            <input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder={`Note for page ${props.page}`}
              maxLength={2000}
              className="min-h-9 flex-1 rounded border border-ink-600 bg-ink-800 px-2 text-xs"
            />
            <button disabled={saving || !note.trim()} className="min-h-9 rounded bg-shu-600 px-2 text-xs text-white disabled:opacity-50">Add</button>
          </form>
          {!d?.notes.length && <p className="text-[11px] text-ink-500">No notes yet.</p>}
          <ul className="space-y-1">
            {sorted(d?.notes).map((n) => editing?.id === n.id ? (
              <li key={n.id}>
                <form className="flex flex-col gap-1" onSubmit={(e) => {
                  e.preventDefault();
                  if (editing.text.trim()) void props.onEditNote(n.id, editing.text.trim()).then(() => setEditing(null), () => {});
                }}>
                  <textarea autoFocus value={editing.text} onChange={(e) => setEditing({ id: n.id, text: e.target.value })} maxLength={10000} rows={3}
                    aria-label="Edit note" className="rounded border border-ink-600 bg-ink-800 p-2 text-xs" />
                  <span className="flex gap-1">
                    <button className="min-h-9 rounded bg-shu-600 px-3 text-xs text-white">Save</button>
                    <button type="button" onClick={() => setEditing(null)} className="min-h-9 rounded px-2 text-xs text-ink-300">Cancel</button>
                  </span>
                </form>
              </li>
            ) : (
              <div key={n.id} className="flex items-start gap-1 [&>li]:flex-1">
                <Item page={n.page} text={n.anchor_text ? `“${n.anchor_text}”: ${n.text}` : n.text} onDel={() => props.onDelete("notes", n.id)} />
                <button onClick={() => setEditing({ id: n.id, text: n.text })} className="min-h-9 rounded px-1 text-xs text-ink-300 underline">Edit</button>
              </div>
            ))}
          </ul>
        </section>

        <section>
          <h3 className="mb-1 text-xs font-semibold uppercase text-ink-400">Highlights</h3>
          {!d?.highlights.length && (
            <p className="text-[11px] text-ink-500">Use “Select area” on a page, then “Highlight”.</p>
          )}
          <ul className="space-y-1">
            {sorted(d?.highlights).map((h) => (
              <Item key={h.id} page={h.page} text={h.text || `${h.color} area`} onDel={() => props.onDelete("highlights", h.id)} />
            ))}
          </ul>
        </section>
      </div>
    </aside>
  );
}
