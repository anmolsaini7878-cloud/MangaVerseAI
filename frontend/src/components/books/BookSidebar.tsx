// Contents and search of the open book.
import { useEffect, useRef, useState, type ReactNode } from "react";
import { searchBook, type SearchHit } from "../../services/booksApi";
import { tocHere, type BookLayout, type TocEntry } from "../../lib/bookView";
import { Icon } from "../ui/Icon";

export type Side = "contents" | "search" | "look";

export function BookSidebar({ side, bookId, layout, titles, chapter, paragraph, onEntry, onHit, onSide, onClose, children, restricted }: {
  side: Side; bookId: string; layout: BookLayout | null; titles: string[]; chapter: number; paragraph: number;
  onEntry: (e: TocEntry) => void; onHit: (h: SearchHit) => void; onSide: (s: Side) => void; onClose: () => void; children: ReactNode;
  /** Text that may be read here but not copied. */
  restricted?: boolean;
}) {
  return (
    <aside className={`mv-book-side ${restricted ? "select-none" : ""}`} onCopy={restricted ? (e) => { if (!(e.target instanceof HTMLInputElement)) e.preventDefault(); } : undefined} data-testid="book-side" aria-label={{ contents: "Contents", search: "Search in this book", look: "Text and layout" }[side]}
      onKeyDown={(e) => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <div className="flex items-center gap-2 border-b border-[var(--mv-line)] p-2">
        <div className="mv-seg flex-1">
          <button className="flex-1" aria-pressed={side === "contents"} onClick={() => onSide("contents")}>Contents</button>
          <button className="flex-1" aria-pressed={side === "search"} onClick={() => onSide("search")}>Search</button>
          <button className="flex-1" aria-pressed={side === "look"} onClick={() => onSide("look")}>Look</button>
        </div>
        <button className="mv-icon-btn" aria-label="Close" onClick={onClose}><Icon name="close" /></button>
      </div>
      {side === "look" ? children : side === "contents" ? <Contents layout={layout} chapter={chapter} paragraph={paragraph} onEntry={onEntry} />
        : <Search bookId={bookId} titles={titles} onHit={onHit} />}
    </aside>
  );
}

function Contents({ layout, chapter, paragraph, onEntry }: { layout: BookLayout | null; chapter: number; paragraph: number; onEntry: (e: TocEntry) => void }) {
  const here = layout ? tocHere(layout.toc, chapter, paragraph) : -1;
  const ref = useRef<HTMLButtonElement>(null);
  useEffect(() => { ref.current?.scrollIntoView({ block: "nearest" }); }, [here]);
  if (!layout) return <p className="p-4 text-sm text-ink-400">Loading…</p>;
  return (
    <nav className="min-h-0 flex-1 overflow-y-auto p-2" data-testid="book-toc" aria-label="Contents">
      {layout.toc.map((e, i) => (
        <button key={i} ref={i === here ? ref : undefined} onClick={() => onEntry(e)} aria-current={i === here ? "true" : undefined}
          className={`block min-h-9 w-full rounded px-2 py-1.5 text-left text-sm [content-visibility:auto] [contain-intrinsic-size:auto_2.25rem] ${i === here ? "bg-shu-900/50 text-white" : "text-ink-300 hover:bg-white/5"}`}
          style={{ paddingLeft: `${0.5 + e.depth}rem` }}>{e.title}{e.page !== undefined && <span className="float-right text-xs text-ink-500">{e.page + 1}</span>}</button>
      ))}
    </nav>
  );
}

function Search({ bookId, titles, onHit }: { bookId: string; titles: string[]; onHit: (h: SearchHit) => void }) {
  const [q, setQ] = useState("");
  const [r, setR] = useState<{ q: string; total: number; hits: SearchHit[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [at, setAt] = useState(-1);
  useEffect(() => {
    const word = q.trim();
    // One Chinese, Japanese or Korean sign is a word; one Latin letter is not.
    if (word.length < 2 && !/[\u0900-\u097f\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/.test(word)) { setR(null); return; }
    const stop = new AbortController();
    const t = setTimeout(() => {
      searchBook(bookId, word, stop.signal).then((x) => { setR({ q: word, ...x }); setAt(-1); setError(null); },
        (e) => { if (!stop.signal.aborted) setError(e instanceof Error ? e.message : String(e)); });
    }, 250);
    return () => { clearTimeout(t); stop.abort(); };
  }, [q, bookId]);
  const pick = (i: number) => { if (r?.hits[i]) { setAt(i); onHit(r.hits[i]); } };
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <form className="p-2" onSubmit={(e) => { e.preventDefault(); if (r?.hits.length) pick((at + 1) % r.hits.length); }}>
        <input autoFocus type="search" value={q} maxLength={200} onChange={(e) => setQ(e.target.value)} placeholder="Words in this book" aria-label="Search in this book"
          className="mv-input w-full" data-testid="book-search" />
        <p className="mt-1 text-xs text-ink-400" role="status" data-testid="book-search-count">
          {error ? `Search failed: ${error}` : !r ? "Searched on this computer only. Enter: next place." : r.total ? `${r.total} place${r.total === 1 ? "" : "s"}${r.total > r.hits.length ? `, the first ${r.hits.length} shown` : ""}` : `“${r.q}” is not in this book.`}
        </p>
      </form>
      <ul className="min-h-0 flex-1 overflow-y-auto p-2 pt-0">
        {r?.hits.map((h, i) => (
          <li key={i} className="[content-visibility:auto] [contain-intrinsic-size:auto_4.5rem]">
            {(i === 0 || r.hits[i - 1].chapter !== h.chapter) && <h4 className="px-2 pt-2 text-xs font-semibold text-kin-400">{h.chapter + 1}. {titles[h.chapter]}</h4>}
            <button data-testid="book-hit" onClick={() => pick(i)} className={`w-full rounded px-2 py-1.5 text-left text-xs leading-relaxed ${i === at ? "bg-shu-900/50 text-white" : "text-ink-300 hover:bg-white/5"}`}>
              {h.before}<b className="text-kin-300">{h.match}</b>{h.after}
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}
