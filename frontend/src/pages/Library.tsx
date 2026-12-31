// Library: search, sort, filter, favorites, rename, hide, a delete dialog that
// shows exactly what is affected, and Recently deleted (restore / delete forever).
import { RecentlyDeleted, type RecentlyDeletedHandle } from "../components/RecentlyDeleted";
import { OcrRerunControl } from "../components/OcrRerunControl";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useRouterSearch } from "../router";
import { LIBRARY_CHANGED_EVENT, absoluteApiUrl, deleteManga, MangaItem } from "../services/apiClient";
import {
  getDeletionImpact, setLibraryFlags,
  type DeletionImpact,
} from "../services/v2Api";
import { filterBooks, sortBooks, SORTS, type LibraryFilter, type SortKey } from "../lib/librarySort";
import { useToast } from "../components/ui/Toast";
import { EmptyState } from "../components/ui/EmptyState";
import { Skeleton } from "../components/ui/Skeleton";
import { PageHeader } from "../components/ui/PageHeader";
import { Icon } from "../components/ui/Icon";

type Book = MangaItem & { favorite?: boolean; hidden?: boolean; original_title?: string | null; furthest_page?: number };

const SORT_KEY = "mangaverse.library.sort";
const FILTERS: { id: LibraryFilter; label: string }[] = [
  { id: "all", label: "All" },
  { id: "favorites", label: "Favorites" },
  { id: "in_progress", label: "Reading" },
  { id: "finished", label: "Finished" },
  { id: "hidden", label: "Hidden" },
];

const GRID = "grid grid-cols-2 gap-x-4 gap-y-8 pt-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5";

async function fetchLibrary(): Promise<Book[]> {
  const resp = await fetch(absoluteApiUrl("/api/library?include_hidden=true"), { credentials: "same-origin" });
  if (!resp.ok) throw new Error(`${resp.status} ${resp.statusText}`);
  return (await resp.json()) as Book[];
}

export function LibraryPage({ backendOnline }: { backendOnline: boolean | null }) {
  const navigate = useNavigate();
  const { toast } = useToast();
  const [books, setBooks] = useState<Book[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // The top bar's search opens /library?q=… (22 Dec: the words were dropped
  // and every book was listed).
  const asked = new URLSearchParams(useRouterSearch()).get("q");
  const [query, setQuery] = useState(asked ?? "");
  useEffect(() => { if (asked !== null) { setQuery(asked); setFilter("all"); } }, [asked]);
  const [filter, setFilter] = useState<LibraryFilter>("all");
  const [sort, setSort] = useState<SortKey>(() => {
    const s = (typeof localStorage !== "undefined" && localStorage.getItem(SORT_KEY)) || "recent";
    return (s in SORTS ? s : "recent") as SortKey;
  });
  const [renaming, setRenaming] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<{ book: Book; impact: DeletionImpact | null } | null>(null);
  const trash = useRef<RecentlyDeletedHandle>(null);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setBooks(await fetchLibrary());
      setError(null);
    } catch (e) {
      setError("Could not load library.");
      toast({ type: "error", title: "Load failed", message: String(e) });
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => { void load(); }, [load]);
  // Refresh as soon as an import finishes (no manual reload needed).
  useEffect(() => {
    const onChanged = () => { void load(); };
    window.addEventListener(LIBRARY_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(LIBRARY_CHANGED_EVENT, onChanged);
  }, [load]);

  const changeSort = (s: SortKey) => {
    setSort(s);
    try { localStorage.setItem(SORT_KEY, s); } catch { /* ignore */ }
  };

  const shown = useMemo(() => sortBooks(filterBooks(books, filter, query), sort), [books, filter, query, sort]);
  const hiddenCount = books.filter((b) => b.hidden).length;
  const visibleCount = books.length - hiddenCount;

  const updateFlags = async (b: Book, f: Parameters<typeof setLibraryFlags>[1], okMsg?: string) => {
    try {
      const r = await setLibraryFlags(b.manga_id, f);
      setBooks((prev) => prev.map((x) => x.manga_id !== b.manga_id ? x : {
        ...x,
        favorite: r.favorite ?? x.favorite,
        hidden: r.hidden ?? x.hidden,
        title: r.custom_title || x.original_title || x.title,
        original_title: r.custom_title ? (x.original_title ?? x.title) : null,
      }));
      if (okMsg) toast({ type: "success", title: okMsg, message: b.title });
    } catch (e) {
      toast({ type: "error", title: "Could not update", message: String(e) });
    }
  };

  const openDelete = async (b: Book) => {
    setDeleting({ book: b, impact: null });
    try {
      setDeleting({ book: b, impact: await getDeletionImpact(b.manga_id) });
    } catch (e) {
      toast({ type: "error", title: "Could not check what would be deleted", message: String(e) });
      setDeleting(null);
    }
  };

  const moveToTrash = async (b: Book) => {
    try {
      await deleteManga(b.manga_id);
      setBooks((prev) => prev.filter((m) => m.manga_id !== b.manga_id));
      toast({ type: "success", title: "Moved to Recently deleted", message: `${b.title} — you can restore it below.` });
      void trash.current?.load();
    } catch (e) {
      toast({ type: "error", title: "Delete failed", message: String(e) });
    } finally {
      setDeleting(null);
    }
  };

  return (
    <div className="mx-auto max-w-7xl space-y-4">
      <PageHeader title="Library" jp="書庫" actions={
        <button onClick={() => navigate("/stats")} className="mv-btn mv-btn-ghost">
          <Icon name="stats" className="h-4.5 w-4.5" /> Stats & history
        </button>
      }>
        {error && !books.length ? "The list could not be read just now" : <>{visibleCount} book{visibleCount === 1 ? "" : "s"}{hiddenCount ? ` · ${hiddenCount} hidden` : ""} · stored on this computer</>}
      </PageHeader>

      <div className="flex flex-col gap-2 sm:flex-row">
        <input
          type="search"
          className="mv-input w-full"
          placeholder="Search by title…"
          aria-label="Search library"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <select
          aria-label="Sort library"
          value={sort}
          onChange={(e) => changeSort(e.target.value as SortKey)}
          className="mv-input sm:w-52"
        >
          {(Object.keys(SORTS) as SortKey[]).map((k) => <option key={k} value={k}>{SORTS[k]}</option>)}
        </select>
      </div>

      <div role="tablist" aria-label="Library filter" className="flex flex-wrap gap-2">
        {FILTERS.map((f) => (
          <button
            key={f.id}
            role="tab"
            aria-selected={filter === f.id}
            onClick={() => setFilter(f.id)}
            className="mv-chip"
          >
            {f.label}{f.id === "hidden" && hiddenCount ? ` (${hiddenCount})` : ""}
          </button>
        ))}
      </div>

      {backendOnline === false && (
        <div className="mv-note mv-note-warn">
          Backend is offline. Library changes need the backend.
        </div>
      )}

      {loading ? (
        <div className={GRID}>
          {Array.from({ length: 10 }).map((_, i) => <Skeleton key={i} className="aspect-[2/3] rounded" />)}
        </div>
      ) : error && !books.length ? (
        <EmptyState
          title="Your library could not be loaded"
          description="MangaVerseAI's own server on this computer did not answer. This does not mean your books are gone. The list comes back by itself as soon as it answers."
          action={{ label: "Try again", onClick: () => void load() }}
        />
      ) : shown.length === 0 ? (
        <EmptyState
          title={query ? "No matching books" : filter === "all" ? "Your library is empty" : "Nothing here yet"}
          description={query ? "Try a different search." : filter === "all" ? "Import PDF, CBZ, ZIP or image files to build your library." : "Change the filter above to see other books."}
          action={filter === "all" && !query ? { label: "Import", onClick: () => window.dispatchEvent(new CustomEvent("import-manga")) } : undefined}
        />
      ) : (
        <div className={GRID} data-testid="library-grid">
          {shown.map((b) => (
            <LibraryCard
              key={b.manga_id}
              book={b}
              disabled={backendOnline === false}
              renaming={renaming === b.manga_id}
              onOpen={() => navigate(`/reader/${b.manga_id}`)}
              onStory={() => navigate(`/story/${b.manga_id}`)}
              onFavorite={() => void updateFlags(b, { favorite: !b.favorite })}
              onStartRename={() => setRenaming(b.manga_id)}
              onCancelRename={() => setRenaming(null)}
              onRename={async (title) => {
                setRenaming(null);
                const t = title.trim();
                if (!t || t === b.title) return;
                await updateFlags(b, { title: t }, "Renamed");
              }}
              onResetTitle={() => void updateFlags(b, { clear_title: true }, "Original title restored")}
              onHide={() => void updateFlags(b, { hidden: !b.hidden }, b.hidden ? "Back in your library" : "Hidden (nothing deleted)")}
              onDelete={() => void openDelete(b)}
            />
          ))}
        </div>
      )}

      {error && <div role="alert" className="mv-note mv-note-error">{error}</div>}

      <RecentlyDeleted ref={trash} kind="manga" onRestored={() => void load()} />

      {deleting && (
        <div className="mv-overlay" role="dialog" aria-modal="true" aria-labelledby="del-title" onKeyDown={(e) => { if (e.key === "Escape") setDeleting(null); }}>
          <div className="mv-dialog max-w-md">
            <h2 id="del-title" className="mv-display mb-3 text-2xl text-white">Delete “{deleting.book.title}”?</h2>
            {!deleting.impact ? (
              <p className="text-sm text-ink-400">Checking what would be removed…</p>
            ) : (
              <>
                <p className="mb-2 text-sm text-ink-300">The book moves to <b>Recently deleted</b>, together with:</p>
                <ul className="mb-3 list-disc space-y-0.5 pl-5 text-sm text-ink-300" data-testid="deletion-impact">
                  <li>{deleting.impact.managed_file ? "The app's copy of the book file" : "The book's page data"}</li>
                  {deleting.impact.has_progress && <li>Your reading progress</li>}
                  {deleting.impact.bookmarks > 0 && <li>{deleting.impact.bookmarks} bookmark(s)</li>}
                  {deleting.impact.notes > 0 && <li>{deleting.impact.notes} note(s)</li>}
                  {deleting.impact.highlights > 0 && <li>{deleting.impact.highlights} highlight(s)</li>}
                  {deleting.impact.saved_queues > 0 && <li>{deleting.impact.saved_queues} saved queue(s)</li>}
                  {deleting.impact.ocr_pages_cached > 0 && <li>OCR text for {deleting.impact.ocr_pages_cached} page(s), including your corrections</li>}
                  {deleting.impact.story_files > 0 && <li>Story narration, memory and summaries ({deleting.impact.story_files} file(s))</li>}
                </ul>
                <p className="mb-4 text-xs text-ink-500">
                  You can restore all of this from Recently deleted at the bottom of the Library. Not kept: this book’s translation history and Reading Assistant answers.
                  Files you imported from elsewhere on your computer are not touched. “Hide instead” keeps everything in place.
                </p>
              </>
            )}
            <div className="flex flex-wrap justify-end gap-2">
              <button autoFocus onClick={() => setDeleting(null)} className="mv-btn mv-btn-ghost">Cancel</button>
              {!deleting.book.hidden && (
                <button
                  onClick={async () => { const b = deleting.book; setDeleting(null); await updateFlags(b, { hidden: true }, "Hidden (nothing deleted)"); }}
                  className="mv-btn mv-btn-ghost"
                >
                  Hide instead
                </button>
              )}
              <button
                disabled={!deleting.impact}
                onClick={() => void moveToTrash(deleting.book)}
                className="mv-btn mv-btn-danger"
              >
                Move to Recently deleted
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function LibraryCard(p: {
  book: Book;
  disabled: boolean;
  renaming: boolean;
  onOpen: () => void;
  onStory: () => void;
  onFavorite: () => void;
  onStartRename: () => void;
  onCancelRename: () => void;
  onRename: (title: string) => void;
  onResetTitle: () => void;
  onHide: () => void;
  onDelete: () => void;
}) {
  const b = p.book;
  const progress = Math.max(0, Math.min(100, b.progress_percent || 0));
  const [draft, setDraft] = useState(b.title);
  useEffect(() => { if (p.renaming) setDraft(b.title); }, [p.renaming, b.title]);
  const small = "mv-icon-btn min-h-9 min-w-9";
  return (
    <article className={`group flex min-w-0 flex-col ${b.hidden ? "opacity-65" : ""}`} data-book={b.manga_id}>
      <div className="relative">
        <button onClick={p.onOpen} className="block w-full rounded" aria-label={`Open ${b.title}`}>
          <span className="mv-cover">
            {b.cover_url ? (
              <img src={absoluteApiUrl(b.cover_url)} alt="" loading="lazy" />
            ) : (
              <span className="flex h-full w-full items-center justify-center text-ink-500"><Icon name="reader" className="h-12 w-12" /></span>
            )}
            <span className="absolute left-1.5 top-1.5 z-10 rounded-sm bg-ink-950/85 px-1.5 py-0.5 text-[11px] font-semibold text-ink-200">{b.format.toUpperCase()}</span>
            {b.hidden && <span className="absolute inset-x-0 bottom-0 z-10 bg-ink-950/85 py-1 text-center text-xs text-ink-200">Hidden</span>}
          </span>
        </button>
        <button
          onClick={p.onFavorite}
          disabled={p.disabled}
          aria-pressed={!!b.favorite}
          aria-label={b.favorite ? `Unfavorite ${b.title}` : `Favorite ${b.title}`}
          className={`absolute right-1 top-1 z-10 flex h-10 w-10 items-center justify-center rounded-full transition-transform group-hover:-translate-y-[5px] ${b.favorite ? "text-kin-400" : "text-white/85 hover:text-kin-300"}`}
        >
          <Icon name="star" filled={b.favorite} className="h-6 w-6 drop-shadow-[0_1px_3px_rgb(0_0_0/0.9)]" />
        </button>
      </div>

      <div className="mt-3 flex flex-1 flex-col">
        {p.renaming ? (
          <form className="mb-2 flex flex-wrap gap-1" onSubmit={(e) => { e.preventDefault(); p.onRename(draft); }}>
            <input
              autoFocus
              aria-label="New title"
              value={draft}
              maxLength={200}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => { if (e.key === "Escape") p.onCancelRename(); }}
              className="mv-input min-h-10 w-full min-w-0 px-2 text-sm"
            />
            <button className="mv-btn mv-btn-primary mv-btn-sm">Save</button>
            <button type="button" onClick={p.onCancelRename} className="mv-btn mv-btn-ghost mv-btn-sm" aria-label="Cancel renaming">✕</button>
          </form>
        ) : (
          <h3 className="line-clamp-2 break-words text-[0.95rem] font-semibold leading-snug text-ink-100" title={b.original_title ? `Original: ${b.original_title}` : b.title}>{b.title}</h3>
        )}
        {b.original_title && !p.renaming && (
          <p className="mt-1 truncate text-xs text-ink-500">
            Original: {b.original_title}{" "}
            <button onClick={p.onResetTitle} className="underline hover:text-ink-300">restore</button>
          </p>
        )}
        <p className="mt-1 text-xs text-ink-400">
          {b.total_pages} {b.total_pages === 1 ? "page" : "pages"} · {b.current_page ? `page ${b.current_page}` : "not started"}{progress > 0 ? ` · ${Math.round(progress)}%` : ""}
        </p>
        <div className="mv-bar mt-2" role="img" aria-label={`${Math.round(progress)}% read`}><span style={{ width: `${progress}%` }} /></div>
        <div className="mt-auto flex gap-1.5 pt-3">
          <button onClick={p.onOpen} className="mv-btn mv-btn-primary mv-btn-sm flex-1 px-2">Read</button>
          <button onClick={p.onStory} className="mv-btn mv-btn-ghost mv-btn-sm flex-1 px-2"><Icon name="headphones" className="h-4 w-4 max-sm:hidden" /> Story</button>
        </div>
        <div className="mt-1 flex flex-wrap items-center justify-between">
          <OcrRerunControl mangaId={b.manga_id} title={b.title} />
          <span className="flex">
            <button onClick={p.onStartRename} disabled={p.disabled} aria-label={`Rename ${b.title}`} title="Rename" className={small}><Icon name="edit" className="h-4 w-4" /></button>
            <button onClick={p.onHide} disabled={p.disabled} aria-label={b.hidden ? `Unhide ${b.title}` : `Hide ${b.title}`} title={b.hidden ? "Show in library" : "Hide (keeps everything)"} className={small}>
              <Icon name={b.hidden ? "eye" : "hide"} className="h-4 w-4" />
            </button>
            <button onClick={p.onDelete} disabled={p.disabled} aria-label={`Delete ${b.title}`} title="Delete…" className={`${small} hover:text-red-300`}><Icon name="trash" className="h-4 w-4" /></button>
          </span>
        </div>
      </div>
    </article>
  );
}
