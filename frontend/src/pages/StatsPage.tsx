// Reading statistics and history. All numbers come from data recorded on this
// computer (data/userdata); nothing is estimated or invented.
import { PageHeader } from "../components/ui/PageHeader";
import { Icon, type IconName } from "../components/ui/Icon";
import { useEffect, useState } from "react";
import { useNavigate } from "../router";
import { getHistory, getStats, type HistoryEntry, type StatsResponse } from "../services/v2Api";
import { formatDuration, groupByDay, percent, relativeTime } from "../lib/statsFormat";

export function StatsPage() {
  const navigate = useNavigate();
  const [stats, setStats] = useState<StatsResponse | null>(null);
  const [history, setHistory] = useState<HistoryEntry[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"stats" | "history">("stats");

  useEffect(() => {
    let alive = true;
    Promise.all([getStats(), getHistory(200)])
      .then(([s, h]) => { if (alive) { setStats(s); setHistory(h); } })
      .catch((e) => { if (alive) setError(`Could not load your reading data: ${String(e)}`); });
    return () => { alive = false; };
  }, []);

  if (error) return <div className="rounded border border-red-500/30 bg-red-900/20 p-4 text-red-300">{error}</div>;
  if (!stats || !history) return <p className="text-ink-400">Loading your reading data…</p>;

  const t = stats.totals;
  const books = stats.books
    .filter((b) => b.pages_viewed || b.seconds_read || b.narration_seconds || b.furthest_page)
    .sort((a, b) => (Date.parse(b.last_opened_at || "") || 0) - (Date.parse(a.last_opened_at || "") || 0));
  const cards: [IconName, string, string][] = [
    ["reader", formatDuration(t.seconds_read), "time reading"],
    ["headphones", formatDuration(t.narration_seconds), "time listening"],
    ["pages", String(t.pages_viewed), "pages seen"],
    ["check", `${t.books_completed} / ${t.books_started}`, "books finished / started"],
    ["bookmark", String(t.bookmarks), "bookmarks"],
    ["note", String(t.notes + t.highlights), "notes & highlights"],
  ];

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      <PageHeader title="Stats & history" jp="記録">{stats.note} Listening time counts only while narration is actually playing.</PageHeader>

      <div role="tablist" className="flex gap-2">
        {(["stats", "history"] as const).map((k) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className="mv-chip">
            {k === "stats" ? "Statistics" : `History (${history.length})`}
          </button>
        ))}
      </div>

      {tab === "stats" ? (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3" data-testid="stats-totals">
            {cards.map(([icon, value, label]) => (
              <div key={label} className="mv-panel flex items-center gap-4 p-4 sm:p-5">
                <Icon name={icon} className="h-7 w-7 text-shu-400 max-sm:hidden" />
                <div className="min-w-0">
                  <div className="mv-display text-2xl text-white sm:text-3xl">{value}</div>
                  <div className="text-xs text-ink-400">{label}</div>
                </div>
              </div>
            ))}
          </div>

          <h2 className="mv-display pt-3 text-2xl text-white">By book</h2>
          {books.length === 0 ? (
            <p className="text-sm text-ink-400">No reading recorded yet. Open a book and your progress will appear here.</p>
          ) : (
            <ul className="space-y-2" data-testid="stats-books">
              {books.map((b) => {
                const pct = percent(b.pages_viewed, b.pages);
                return (
                  <li key={b.manga_id} className="mv-panel p-4">
                    <div className="flex flex-wrap items-baseline gap-2">
                      <button onClick={() => navigate(`/reader/${b.manga_id}`)} className="min-w-0 flex-1 truncate text-left font-semibold text-ink-100 hover:text-shu-300">
                        {b.title}
                      </button>
                      {b.completed && <span className="rounded bg-green-800/60 px-2 text-xs text-green-200">finished</span>}
                      <span className="text-xs text-ink-500">{relativeTime(b.last_opened_at)}</span>
                    </div>
                    <div className="mv-bar my-2.5" title={`${pct}% of pages seen`}>
                      <div style={{ width: `${pct}%` }} />
                    </div>
                    <p className="text-xs text-ink-400">
                      {b.pages_viewed}/{b.pages} pages seen · furthest page {b.furthest_page || "–"} ·
                      reading {formatDuration(b.seconds_read)} · listening {formatDuration(b.narration_seconds)} ·
                      {" "}{b.sessions} session{b.sessions === 1 ? "" : "s"}
                    </p>
                  </li>
                );
              })}
            </ul>
          )}
        </>
      ) : history.length === 0 ? (
        <p className="text-sm text-ink-400">No history yet. Pages you read are listed here (stored only on this computer).</p>
      ) : (
        <div className="space-y-4" data-testid="history-list">
          {groupByDay(history).map((g) => (
            <section key={g.day}>
              <h2 className="mb-1 text-sm font-semibold text-ink-300">{g.day}</h2>
              <ul className="mv-panel divide-y divide-[var(--mv-line)]">
                {g.items.map((h, i) => (
                  <li key={`${h.manga_id}-${i}`} className="flex items-center gap-2 px-3 py-2">
                    <span className="min-w-0 flex-1 truncate text-ink-200">{h.title}</span>
                    <span className="text-xs text-ink-500">page {h.page} · {h.at ? new Date(h.at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : ""}</span>
                    <button onClick={() => navigate(`/reader/${h.manga_id}`)} className="mv-btn mv-btn-ghost mv-btn-sm">Continue</button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
      )}
    </div>
  );
}
