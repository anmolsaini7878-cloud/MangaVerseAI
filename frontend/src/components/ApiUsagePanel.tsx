// Settings → API usage: what MangaVerse actually sent to Gemini, per feature.
// Counts come from the app; tokens only as Google reported them (never guessed).
import { useCallback, useEffect, useState } from "react";
import { absoluteApiUrl } from "../services/apiClient";

interface UsageRow {
  feature: string;
  label: string;
  requests: number;
  failed: number;
  rate_limited: number;
  images: number;
  cache_hits: number;
  with_usage: number;
  input_tokens: number;
  output_tokens: number;
  cache_hit_rate: number | null;
  avg_ms: number | null;
  retries?: number;
  pages_done?: number;
  requests_per_page?: number | null;
  ms_per_page?: number | null;
  busy?: number; timeouts?: number; unknown_outcome?: number; unreached?: number; unusable?: number; thinking_tokens?: number;
  shared_failed?: number; held_busy?: number; held_quota?: number; held_blocked?: number; cancelled?: number; local_invalid?: number; abandoned?: number;
}
interface PendingItem { manga_id: string; lang: string; style: string; pages: number[]; reason: string; reset_at: string | null; at: string }
interface UsageSummary {
  pending?: PendingItem[];
  pending_pages?: number;
  pending_estimate_requests?: number | null;
  pacing?: { spacing_seconds: number; min_seconds: number; rate_limit_answers_since_start: number; note: string };
  today: UsageRow[];
  last_days: UsageRow[];
  days: number;
  by_day: { day: string; requests: number }[];
  notes: string[];
}

const n = (v: number) => v.toLocaleString();

/** One line per feature: why requests failed, and what was never sent. */
function Details({ rows, testid }: { rows: UsageRow[]; testid: string }) {
  const line = (r: UsageRow) => {
    const part = (list: [number | undefined, string][]) => list.filter(([v]) => v).map(([v, t]) => `${n(v!)} ${t}`).join(", ");
    const known = (r.busy ?? 0) + (r.timeouts ?? 0) + r.rate_limited + (r.unreached ?? 0);
    const failed = part([[r.busy, "Gemini busy"], [r.timeouts, "no answer in time"], [r.rate_limited, "quota / rate limit"],
      [r.unreached, "never reached Google"], [known ? Math.max(0, r.failed - known) : 0, "other or not recorded"]]);
    const notSent = part([[r.held_quota, "quota used up"], [r.held_busy, "Gemini busy"], [r.held_blocked, "key or model refused"],
      [r.cancelled, "page left"], [r.local_invalid, "damaged picture"]]);
    return [failed && `Failed: ${failed}.`, r.unknown_outcome ? `${n(r.unknown_outcome)} without an answer (Google may have counted them).` : "",
      r.unusable ? `Answered but not usable: ${n(r.unusable)}.` : "", r.abandoned ? `Reader had left before the end: ${n(r.abandoned)} (good answers are saved).` : "", notSent && `Held back, not sent: ${notSent}.`,
      r.thinking_tokens ? `Thinking tokens: ${n(r.thinking_tokens)}.` : ""].filter(Boolean).join(" ");
  };
  const lines = rows.map((r) => [r.label, line(r)] as const).filter(([, t]) => t);
  if (!lines.length) return null;
  return (
    <ul className="mt-1 space-y-0.5 text-xs text-ink-400" data-testid={testid}>
      {lines.map(([label, t]) => <li key={label}><span className="text-ink-300">{label}:</span> {t}</li>)}
    </ul>
  );
}

function Table({ rows, testid }: { rows: UsageRow[]; testid: string }) {
  if (!rows.length) return <p className="text-ink-400" data-testid={testid}>No requests and no saved answers used.</p>;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[640px] text-left text-xs" data-testid={testid}>
        <thead className="text-ink-400">
          <tr>
            <th className="py-1 pr-2 font-medium">Feature</th>
            <th className="px-2 font-medium" title="Requests sent to Gemini, retries included">Requests</th>
            <th className="px-2 font-medium">Failed</th>
            <th className="px-2 font-medium" title="Google answered 429 (quota / rate limit)">Rate-limited</th>
            <th className="px-2 font-medium" title="Page images sent, failed requests included. One request can carry up to 3">Images sent</th>
            <th className="px-2 font-medium" title="Answered from a saved result: no request sent">Saved answers used</th>
            <th className="px-2 font-medium" title="Input / output tokens as reported by Google (usage_metadata)">Tokens in / out (Google-reported)</th>
            <th className="px-2 font-medium" title="Per request, from sending to the answer. Time in MangaVerse's own queue is left out (recorded since 22 Dec 2026)">Avg time</th>
            <th className="px-2 font-medium" title="Repeat attempts after a failure (already counted in Requests)">Retries</th>
            <th className="px-2 font-medium" title="Pages produced by requests; requests and time per produced page">Pages done (req · time / page)</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.feature} className="border-t border-ink-800">
              <td className="py-1 pr-2 text-ink-200">{r.label}</td>
              <td className="px-2">{n(r.requests)}</td>
              <td className="px-2">{n(r.failed)}</td>
              <td className="px-2">{n(r.rate_limited)}</td>
              <td className="px-2">{n(r.images)}</td>
              <td className="px-2">{n(r.cache_hits)}{r.cache_hit_rate !== null && r.cache_hits > 0 ? ` (${Math.round(r.cache_hit_rate * 100)}%)` : ""}</td>
              <td className="px-2">
                {r.with_usage ? `${n(r.input_tokens)} / ${n(r.output_tokens)}` : "—"}
                {r.requests - r.failed > r.with_usage && (
                  <span className="text-ink-500"> ({n(r.with_usage)} of {n(r.requests - r.failed)} answers reported tokens)</span>
                )}
              </td>
              <td className="px-2">{r.avg_ms !== null ? `${(r.avg_ms / 1000).toFixed(1)} s` : "—"}</td>
              <td className="px-2">{n(r.retries ?? 0)}</td>
              <td className="px-2">
                {r.pages_done ? `${n(r.pages_done)} (${r.requests_per_page} · ${((r.ms_per_page ?? 0) / 1000).toFixed(1)} s)` : "—"}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function ApiUsagePanel() {
  const [data, setData] = useState<UsageSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    try {
      const r = await fetch(absoluteApiUrl("/api/usage?days=7"));
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setData(await r.json());
      setError(null);
    } catch (e) {
      setError(`Could not load API usage: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, []);
  useEffect(() => void load(), [load]);

  if (error) return <p role="alert" className="text-sm text-red-300">{error}</p>;
  if (!data) return <p className="text-sm text-ink-400">Loading…</p>;
  const max = Math.max(1, ...data.by_day.map((d) => d.requests));
  return (
    <div className="space-y-4 text-sm text-ink-300" data-testid="api-usage">
      <div>
        <h3 className="mb-1 font-medium text-kin-200">Today (UTC)</h3>
        <Table rows={data.today} testid="usage-today" />
        <Details rows={data.today} testid="usage-today-details" />
      </div>
      <div>
        <h3 className="mb-1 font-medium text-kin-200">Last {data.days} days</h3>
        <Table rows={data.last_days} testid="usage-week" />
        <Details rows={data.last_days} testid="usage-week-details" />
        <div className="mt-2 flex h-12 items-end gap-1" aria-label="Requests per day">
          {data.by_day.map((d) => (
            <div key={d.day} className="flex flex-1 flex-col items-center" title={`${d.day}: ${d.requests} requests`}>
              <div className="w-full rounded-t bg-shu-500/70" style={{ height: `${Math.round((d.requests / max) * 36)}px` }} />
              <span className="text-[10px] text-ink-500">{d.day.slice(5)}</span>
            </div>
          ))}
        </div>
      </div>
      <div data-testid="usage-pending">
        <h3 className="mb-1 font-medium text-kin-200">Waiting to be resumed</h3>
        {(data.pending?.length ?? 0) === 0 ? (
          <p className="text-ink-400">Nothing pending.</p>
        ) : (
          <>
            <p className="text-xs text-ink-400">
              {n(data.pending_pages ?? 0)} page(s) were left when a run stopped; finished pages are kept and only these are
              requested when you continue.
              {data.pending_estimate_requests != null && ` About ${n(data.pending_estimate_requests)} request(s), from this app's measured requests per page.`}
            </p>
            <ul className="mt-1 space-y-0.5 text-xs">
              {data.pending!.map((p) => (
                <li key={`${p.manga_id}-${p.lang}-${p.style}`}>
                  Book {p.manga_id.slice(0, 8)} · {p.lang} · pages {p.pages.length > 8 ? `${p.pages.slice(0, 8).join(", ")}…` : p.pages.join(", ")} — {p.reset_at && Date.parse(p.reset_at) <= Date.now() ? "ready to continue" : p.reason.replace(/_/g, " ")}
                  {p.reset_at && Date.parse(p.reset_at) > Date.now() && <span className="text-ink-400"> (quota resets about {new Date(p.reset_at).toLocaleString()})</span>}
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
      {data.pacing && (
        <p className="text-xs text-ink-400" data-testid="usage-pacing">
          Request spacing now {data.pacing.spacing_seconds} s (normal {data.pacing.min_seconds} s;
          {" "}{data.pacing.rate_limit_answers_since_start} rate-limit answer(s) since the app started). {data.pacing.note}
        </p>
      )}
      <ul className="list-disc space-y-0.5 pl-5 text-xs text-ink-400">
        {data.notes.map((t) => <li key={t}>{t}</li>)}
      </ul>
      <button onClick={() => void load()} className="min-h-9 rounded border border-ink-600 px-3">Refresh</button>
    </div>
  );
}
