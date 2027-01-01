// Home: the book you are in the middle of, the ways to read, and what is on the
// shelf. Every number and title comes from the local library; nothing is made up.
import { useCallback, useEffect, useState } from "react";
import { useNavigate, Link } from "../router";
import { absoluteApiUrl, LIBRARY_CHANGED_EVENT, listLibrary, MangaItem } from "../services/apiClient";
import { BlankPanels } from "../components/ui/EmptyState";
import { Icon, type IconName } from "../components/ui/Icon";
import { Skeleton } from "../components/ui/Skeleton";
import { getHistory, type HistoryEntry } from "../services/v2Api";
import { loadLastPlace, loadLastSession, placePath, placeToOffer, resumeTarget, type LastPlace } from "../lib/lastSession";
import { getBook, listBooks } from "../services/booksApi";
import { listMagicSessions } from "../services/magicApi";
import { UpdateHint } from "../components/UpdatesPanel";
import { useToast } from "../components/ui/Toast";

export interface DashboardProps {
  backendOnline: boolean | null;
  onImport: () => void;
}

export function Dashboard({ backendOnline, onImport }: DashboardProps) {
  const navigate = useNavigate();
  const { toast } = useToast();
  const [manga, setManga] = useState<MangaItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [counts, setCounts] = useState<{ books?: number; magic?: number }>({});
  // The last book / Magic chapter, offered only if it still exists.
  const [place, setPlace] = useState<{ p: LastPlace; ok: boolean } | null>(null);
  useEffect(() => {
    const p = loadLastPlace();
    const magic = listMagicSessions();
    void magic.then((l) => setCounts((c) => ({ ...c, magic: l.length }))).catch(() => undefined);
    void listBooks().then((l) => setCounts((c) => ({ ...c, books: l.length }))).catch(() => undefined);
    if (!p) return;
    const check = p.kind === "book"
      ? getBook(p.id).then(() => true)
      : magic.then((l) => l.some((x) => x.id === p.id));
    void check.catch(() => false).then((ok) => setPlace({ p, ok }));
  }, []);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      const data = await listLibrary();
      setManga(data);
      setError(null);
      setHistory(await getHistory(20).catch(() => []));
    } catch (e) {
      setError("Could not load library. Backend may be offline.");
      toast({ type: "error", title: "Library load failed", message: String(e) });
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    load();
  }, [load]);
  // Refresh as soon as an import finishes (no manual reload needed).
  useEffect(() => {
    const onChanged = () => { void load(); };
    window.addEventListener(LIBRARY_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(LIBRARY_CHANGED_EVENT, onChanged);
  }, [load]);

  const totalPages = manga.reduce((sum, m) => sum + m.total_pages, 0);
  const totalChapters = manga.reduce((sum, m) => sum + m.total_chapters, 0);
  const reading = manga.filter((m) => m.status === "reading").length;

  const resume = resumeTarget(loadLastSession(), history, new Set(manga.map((m) => m.manga_id)));
  const resumeBook = resume ? manga.find((m) => m.manga_id === resume.manga_id) : undefined;
  const offered = place ? placeToOffer(place.p, loadLastSession(), place.ok) : null;

  // Really opened before, newest first. Books never opened are on the shelf below.
  const opened = manga.filter((m) => m.last_opened_at)
    .sort((a, b) => (b.last_opened_at || "").localeCompare(a.last_opened_at || "")).slice(0, 6);
  const shelf = manga.filter((m) => !opened.includes(m));

  return (
    <div className="mx-auto max-w-7xl space-y-9">
      {backendOnline === false && (
        <div className="mv-note mv-note-warn">
          Backend is offline. You can still open previously loaded manga in the reader, but import and OCR require the backend.
        </div>
      )}

      <UpdateHint />

      {offered ? (
        // A book or Magic chapter read more recently than any manga.
        <Hero testId="continue-place" kicker="Continue where you left off"
          title={offered.title || (offered.kind === "book" ? "Book" : "Magic chapter")}
          line={`${offered.kind === "book" ? "Books" : "Magic Copy-Paste"}${offered.detail ? ` · ${offered.detail}` : ""}`}
          note="Opens at your saved place. Nothing already translated is translated again."
          icon={offered.kind === "book" ? "book" : "magic"}
          action={{ label: "▶ Continue", testId: "continue-place-open", onClick: () => navigate(placePath(offered)) }} />
      ) : resume && resumeBook ? (
        <Hero testId="continue-where-left" kicker="Continue where you left off" title={resumeBook.title} cover={resumeBook.cover_url}
          line={`${resume.mode === "story" ? "Story Mode" : "Reader"} · page ${resume.page} of ${resumeBook.total_pages}${resume.exact ? "" : " · last saved reading page"}`}
          percent={(100 * resume.page) / Math.max(1, resumeBook.total_pages)}
          note={resume.mode === "story"
            ? "Opens the story at this page. Press Play when you are ready — narration is prepared again if needed."
            : "Opens the reader at your saved page."}
          icon="reader"
          action={{ label: "▶ Continue", onClick: () => navigate(`/${resume.mode === "story" ? "story" : "reader"}/${resume.manga_id}`) }} />
      ) : loading ? (
        <Skeleton className="h-72 w-full rounded-xl" />
      ) : error && !manga.length ? (
        <Hero kicker="No answer yet" title="Your shelf could not be loaded" line="MangaVerseAI's own server on this computer did not answer."
          note="This does not mean your books are gone. They appear by themselves as soon as it answers." icon="reader"
          action={{ label: "Try again", onClick: () => void load() }} />
      ) : (
        <Hero kicker="Manga, manhwa, manhua and novels" title={manga.length ? "Pick up a story" : "Your shelf is waiting"}
          line="Read them here, or lean back and have them told to you."
          note={manga.length ? "Everything stays on this computer." : "Import a PDF, CBZ, ZIP, EPUB or page images. Everything stays on this computer."}
          icon="reader"
          action={manga.length ? { label: "Open the library", onClick: () => navigate("/library") } : { label: "Import Manga", onClick: onImport }} />
      )}

      <section aria-label="Ways to read" className="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <Door to="/reader" icon="reader" jp="漫画" title="Manga Reader" text="Single, double or vertical pages, in either direction."
          count={loading || (error && !manga.length) ? null : manga.length} unit="manga" />
        <Door to="/books" icon="book" jp="小説" title="Books" text="Novels and light novels, read or listened to." count={counts.books ?? null} unit="book" />
        <Door to="/magic-paste" icon="magic" jp="転写" title="Magic Copy-Paste" text="Paste or capture a chapter from the web." count={counts.magic ?? null} unit="chapter" />
        <Door to="/story" icon="headphones" jp="語り" title="Story Mode" text="A storyteller reads the pages to you." />
      </section>

      {loading ? (
        <CoverRow>{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="aspect-[2/3] rounded" />)}</CoverRow>
      ) : (
        <>
          {opened.length > 0 && (
            <section>
              <SectionTitle title="Recently opened" />
              <CoverRow>{opened.map((m) => <MangaCard key={m.manga_id} manga={m} onClick={() => navigate(`/reader/${m.manga_id}`)} />)}</CoverRow>
            </section>
          )}
          {shelf.length > 0 && (
            <section>
              <SectionTitle title={opened.length ? "Also on your shelf" : "On your shelf"} />
              <CoverRow>{shelf.slice(0, 6).map((m) => <MangaCard key={m.manga_id} manga={m} onClick={() => navigate(`/reader/${m.manga_id}`)} />)}</CoverRow>
              {shelf.length > 6 && <p className="mt-4 text-sm text-ink-400">{shelf.length - 6} more — <Link to="/library" className="text-shu-300 hover:underline">view all</Link></p>}
            </section>
          )}
          {manga.length > 0 && (
            <section aria-label="Library overview" className="flex flex-wrap items-center justify-between gap-x-8 gap-y-3 border-t border-[var(--mv-line)] pt-5 text-sm text-ink-400">
              <p>
                <Num n={manga.length} /> manga ({reading} reading), <Num n={totalChapters} /> chapter{totalChapters === 1 ? "" : "s"} and <Num n={totalPages} /> pages:
                roughly {readingTime(totalPages)} of reading at 30 seconds a page.
              </p>
              <button onClick={onImport} className="mv-btn mv-btn-ghost mv-btn-sm"><Icon name="import" className="h-4 w-4" /> Import Manga</button>
            </section>
          )}
        </>
      )}

      {error && <div role="alert" className="mv-note mv-note-error">{error}</div>}
    </div>
  );
}

function readingTime(pages: number): string {
  const min = Math.round(pages / 2);
  return min < 90 ? `${min} minutes` : `${Math.round(min / 60)} hours`;
}

const Num = ({ n }: { n: number }) => <span className="mv-display text-lg text-white">{n.toLocaleString()}</span>;

function SectionTitle({ title }: { title: string }) {
  return (
    <div className="mb-4 flex items-baseline justify-between gap-4">
      <h2 className="mv-display text-2xl text-white">{title}</h2>
      <Link to="/library" className="text-sm text-shu-300 hover:underline">View all</Link>
    </div>
  );
}

function CoverRow({ children }: { children: React.ReactNode }) {
  return <div className="grid grid-cols-2 gap-x-4 gap-y-7 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-6">{children}</div>;
}

/** The opening spread: the book's own cover as light behind the page, cut like a manga panel. */
function Hero(p: {
  kicker: string; title: string; line: string; note: string; icon: IconName; cover?: string | null; percent?: number; testId?: string;
  action: { label: string; onClick: () => void; testId?: string };
}) {
  const cover = p.cover ? absoluteApiUrl(p.cover) : null;
  return (
    <section data-testid={p.testId} className="relative isolate overflow-hidden rounded-2xl border border-[var(--mv-line-strong)] bg-ink-900">
      {cover && <img src={cover} alt="" aria-hidden="true" className="absolute inset-0 -z-20 h-full w-full scale-110 object-cover opacity-45 blur-2xl" />}
      <FocusLines />
      <div className="absolute inset-0 -z-10 bg-gradient-to-r from-ink-950 via-ink-950/80 to-ink-950/25" />
      <div className="mv-dots absolute inset-y-0 right-0 -z-10 w-2/3 text-white/[0.09] [mask-image:linear-gradient(to_left,black,transparent)]" />
      <div className="flex min-h-72 items-stretch gap-6 p-6 sm:p-9">
        <div className="flex min-w-0 flex-1 flex-col justify-center">
          <p className="mv-kicker">{p.kicker}</p>
          <h1 className="mv-display mt-2 line-clamp-3 text-balance break-words text-4xl text-white sm:text-5xl lg:text-6xl">{p.title}</h1>
          <p className="mt-3 text-base text-ink-200">{p.line}</p>
          {p.percent !== undefined && <div className="mv-bar mt-4 max-w-sm" role="img" aria-label={`${Math.round(p.percent)}% read`}><span style={{ width: `${Math.min(100, p.percent)}%` }} /></div>}
          <div className="mt-6 flex flex-wrap items-center gap-x-5 gap-y-3">
            <button onClick={p.action.onClick} data-testid={p.action.testId} className="mv-btn mv-btn-primary min-h-12 px-7 text-base">{p.action.label}</button>
            <span className="max-w-sm text-xs text-ink-400">{p.note}</span>
          </div>
        </div>
        <div className="relative hidden w-52 shrink-0 self-center sm:block lg:mr-8 lg:w-60">
          {cover ? (
            <div className="mv-cover rotate-2"><img src={cover} alt="" /></div>
          ) : p.testId ? (
            <Icon name={p.icon} className="mx-auto h-32 w-32 text-shu-500/80" />
          ) : (
            <BlankPanels className="h-44 w-full text-ink-300" />
          )}
        </div>
      </div>
    </section>
  );
}

/** Focus lines, drawn once and turned very slowly (still when motion is reduced). */
function FocusLines() {
  const rays = Array.from({ length: 34 }, (_, i) => {
    const a = (i * 360) / 34 + ((i * 47) % 9) - 4;
    const from = 190 + ((i * 83) % 120);
    const w = 0.35 + ((i * 29) % 10) / 12;
    const pt = (r: number, d: number) => `${(500 + r * Math.cos(((a + d) * Math.PI) / 180)).toFixed(1)} ${(500 + r * Math.sin(((a + d) * Math.PI) / 180)).toFixed(1)}`;
    return `M${pt(from, 0)}L${pt(760, -w)}L${pt(760, w)}Z`;
  }).join("");
  return (
    <svg viewBox="0 0 1000 1000" aria-hidden="true" className="absolute -top-[60%] right-[-14%] -z-10 aspect-square w-[95%] text-ink-100/[0.13] max-sm:w-[190%]"
      style={{ animation: "mv-drift 50s ease-in-out infinite alternate" }}>
      <path d={rays} fill="currentColor" />
    </svg>
  );
}

function Door({ to, icon, jp, title, text, count, unit }: { to: string; icon: IconName; jp: string; title: string; text: string; count?: number | null; unit?: string }) {
  return (
    <Link to={to} className="mv-panel group relative flex min-h-40 flex-col overflow-hidden p-5 hover:border-shu-500/60">
      <span className="mv-jp absolute right-3.5 top-4 text-lg tracking-[0.15em] text-ink-600 transition-colors group-hover:text-shu-400 [writing-mode:vertical-rl]" lang="ja" aria-hidden="true">{jp}</span>
      <Icon name={icon} className="h-7 w-7 text-shu-400" />
      <span className="mv-display pt-6 text-xl text-white">{title}</span>
      <span className="mt-1 pr-6 text-sm text-ink-400">{text}</span>
      {unit && <span className="mt-2 text-xs text-ink-500">{count == null ? " " : count === 0 ? "None yet" : `${count} ${unit}${count === 1 || unit === "manga" ? "" : "s"}`}</span>}
    </Link>
  );
}

function MangaCard({ manga, onClick }: { manga: MangaItem; onClick: () => void }) {
  const progress = Math.max(0, Math.min(100, manga.progress_percent || 0));
  return (
    <button onClick={onClick} className="group block w-full min-w-0 text-left" aria-label={`Open ${manga.title}`}>
      <span className="mv-cover">
        {manga.cover_url
          ? <img src={absoluteApiUrl(manga.cover_url)} alt="" loading="lazy" />
          : <span className="flex h-full items-center justify-center text-ink-500"><Icon name="reader" className="h-10 w-10" /></span>}
        <span className="absolute right-1.5 top-1.5 z-10 rounded-sm bg-ink-950/85 px-1.5 py-0.5 text-[11px] font-semibold text-ink-200">{manga.total_pages} p.</span>
      </span>
      <span className="mt-3 line-clamp-2 break-words text-sm font-semibold leading-snug text-ink-100 group-hover:text-white">{manga.title}</span>
      {progress > 0 && <span className="mv-bar mt-2 block"><span style={{ width: `${progress}%` }} /></span>}
      <span className="mt-1.5 block text-xs text-ink-500">{manga.current_page && progress > 0 ? `Page ${manga.current_page} · ${Math.round(progress)}%` : "Not started"}</span>
    </button>
  );
}
