// "My notes" of a book or Magic chapter, and marked words inside the text.
import { useState } from "react";
import type { Marks } from "../hooks/useMarks";
import { pieces } from "../lib/marks";
import type { Mark } from "../services/textApi";

export function Marked({ text, marks }: { text: string; marks: Mark[] }) {
  if (!marks.some((m) => m.quote)) return <>{text}</>;
  const by = new Map(marks.map((m) => [m.id, m]));
  return <>{pieces(text, marks).map((p, i) => {
    if (!p.marks.length) return p.text;
    const ms = p.marks.map((id) => by.get(id)!), note = ms.find((m) => m.type === "note");
    return <mark key={i} title={note?.text} className={`rounded-sm text-inherit ${ms.some((m) => m.type === "highlight") ? "bg-kin-500/35" : "bg-transparent"} ${note ? "underline decoration-dotted decoration-kin-300 underline-offset-4" : ""}`}>{p.text}</mark>;
  })}</>;
}

export function MarksPanel({ marks, where, onBookmark, onJump, onClose }: {
  marks: Marks; where: (m: Mark) => string; onBookmark: () => Promise<void>; onJump: (m: Mark) => void; onClose: () => void;
}) {
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = (p: Promise<void>, then?: () => void) => { setError(null); p.then(then, (e) => setError(e instanceof Error ? e.message : String(e))); };
  const list = [...marks.marks].sort((a, b) => a.section - b.section || a.created_at.localeCompare(b.created_at));
  const names = { bookmark: "Bookmark", highlight: "Highlight", note: "Note" };
  return (
    <section className="mv-panel mx-3 mt-2 p-3 text-sm" data-testid="marks-panel" aria-label="My notes">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h3 className="flex-1 font-semibold text-kin-300">My notes</h3>
        <button className="mv-btn mv-btn-primary mv-btn-sm" onClick={() => run(onBookmark())} data-testid="marks-bookmark">+ Bookmark this place</button>
        <button onClick={onClose} aria-label="Close notes" className="min-h-9 min-w-9 rounded text-ink-300 hover:bg-ink-800">✕</button>
      </div>
      {(error || marks.error) && <p role="alert" className="mb-2 text-xs text-red-300">{error || `Your notes could not be read: ${marks.error}`}</p>}
      {!list.length && !marks.error && <p className="text-xs text-ink-400">Nothing yet. Select words in the text to highlight them or write a note. Everything stays on this computer.</p>}
      <ul className="max-h-60 space-y-1 overflow-y-auto">
        {list.map((m) => (
          <li key={m.id} className="rounded bg-ink-800/60 px-2 py-1.5" data-testid="mark" data-type={m.type}>
            <div className="flex items-start gap-2">
              <button className="min-h-9 flex-1 text-left text-xs hover:text-kin-300" onClick={() => onJump(m)}>
                <span className="mr-1 text-kin-400">{names[m.type]} · {where(m)}</span>
                {m.quote && <span className="text-ink-300">“{m.quote.slice(0, 160)}{m.quote.length > 160 ? "…" : ""}” </span>}{m.text}
              </button>
              {m.type === "note" && <button className="min-h-9 text-xs underline" onClick={() => setEditing({ id: m.id, text: m.text })}>Edit</button>}
              <button className="min-h-9 min-w-9 text-xs text-red-300" aria-label="Delete" onClick={() => run(marks.remove(m.id))}>✕</button>
            </div>
            {editing?.id === m.id && (
              <form className="mt-1 flex flex-wrap gap-1" onSubmit={(e) => { e.preventDefault(); if (editing.text.trim()) run(marks.edit(m.id, editing.text.trim()), () => setEditing(null)); }}>
                <textarea autoFocus rows={2} maxLength={10000} value={editing.text} aria-label="Edit note" onChange={(e) => setEditing({ id: m.id, text: e.target.value })}
                  className="w-full rounded border border-ink-600 bg-ink-800 p-2 text-xs" />
                <button className="mv-btn mv-btn-primary mv-btn-sm">Save</button>
                <button type="button" className="mv-btn mv-btn-ghost mv-btn-sm" onClick={() => setEditing(null)}>Cancel</button>
              </form>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
