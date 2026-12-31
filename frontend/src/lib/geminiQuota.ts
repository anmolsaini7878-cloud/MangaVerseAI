import type { GeminiQuotaStatus } from "../services/apiClient";

export const QUOTA_TYPE_LABEL: Record<string, string> = {
  RPD: "Requests per day (RPD)",
  RPM: "Requests per minute (RPM)",
  TPM: "Tokens per minute (TPM)",
};

export function formatCountdown(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  const pad = (n: number) => String(n).padStart(2, "0");
  return h > 0 ? `${h}h ${pad(m)}m ${pad(sec)}s` : `${m}m ${pad(sec)}s`;
}

/** Today's counts in words. Every request sent is either answered or failed;
 *  results reused from saved work were never requests, so they are a separate
 *  number (22 Dec: "12 requests · 7 failed · 8 answered from saved results"
 *  read as if the three belonged together). */
export function usageText(t: { requests: number; failed?: number; rate_limited?: number; cache_hits?: number; retries?: number;
  timeouts?: number; running?: number }): string {
  const failed = t.failed ?? 0;
  const running = t.running ?? 0; // sent, not answered yet: not in `requests` (23 Dec)
  const sent = t.requests + running;
  const parts = [`${sent} request${sent === 1 ? "" : "s"} sent`];
  if (!failed && running) parts[0] += ` (${t.requests} answered, ${running} still running)`;
  if (failed) {
    const why = [t.timeouts ? `${t.timeouts} without an answer in time` : "", t.rate_limited ? `${t.rate_limited} rate-limited` : "", t.retries ? `${t.retries} of all requests were automatic repeats` : ""].filter(Boolean);
    parts[0] += ` (${Math.max(0, t.requests - failed)} answered, ${failed} failed${running ? `, ${running} still running` : ""}${why.length ? `; ${why.join("; ")}` : ""})`;
  }
  if (t.cache_hits) parts.push(`plus ${t.cache_hits} saved result${t.cache_hits === 1 ? "" : "s"} reused without a request`);
  return parts.join(" · ");
}

export type QuotaView =
  | { kind: "overloaded" | "blocked"; title: string; model: string; since: string; text: string }
  | { kind: "exhausted"; model: string; typeLabel: string; resetLine: string | null; countdown: string | null; note: string | null;
      /** What was reached, in plain words (daily quota vs per-minute limit vs unknown). */
      title: string; daily: boolean; perMinute: boolean; canRetryNow: boolean };

/** What to show for a quota state at time `now` (ms). Pure, for testing. */
export function quotaView(s: GeminiQuotaStatus, now: number, locale?: string, timeZone?: string): QuotaView | null {
  const fmt = (iso: string) =>
    new Date(iso).toLocaleString(locale, { dateStyle: "medium", timeStyle: "short", timeZone });
  const where = { model: s.model || "unknown model", since: s.detected_at ? fmt(s.detected_at) : "recently" };
  if (s.state === "blocked") {
    return s.reason === "model_unavailable"
      ? { kind: "blocked", ...where, title: "This Gemini model is not available", text: "Google does not offer this model for your key. Choose another model in Settings → AI Provider." }
      : { kind: "blocked", ...where, title: "Google refused the Gemini key", text: "Check or replace the key in Settings → AI Provider. This message goes away when a request works or a new key is saved." };
  }
  if (s.state === "overloaded") {
    return {
      kind: "overloaded", ...where,
      title: s.reason === "network" ? "Gemini cannot be reached" : s.reason === "timeout" ? "Gemini is not answering in time" : "Gemini temporarily unavailable",
      text: (s.reason === "network" ? "MangaVerse could not connect to Google. Check the internet connection. "
        : s.reason === "timeout" ? "A request got no answer within MangaVerse's time limit (not your quota). It may have been for another page or reader; what is already prepared keeps playing. "
        : "Gemini is overloaded or unavailable (a problem on Google's side, not your quota). ") +
        "While you are reading, MangaVerse asks a few more times with growing pauses, then waits for you to press Retry. Your place is kept.",
    };
  }
  if (s.state !== "exhausted") return null;
  const model = s.model || "unknown model";
  const typeLabel = s.quota_type ? QUOTA_TYPE_LABEL[s.quota_type] : "Unknown (the error did not say which quota)";
  const dailyLimit = s.quota_type === "RPD";
  const perMinute = s.quota_type === "RPM" || s.quota_type === "TPM";
  const title = dailyLimit ? "Gemini daily quota used up" : perMinute ? "Gemini per-minute rate limit reached" : "Gemini quota exhausted";
  const base = { title, daily: dailyLimit, perMinute };
  if (!s.reset_at) return { kind: "exhausted", model, typeLabel, resetLine: null, countdown: null, note: null, ...base, canRetryNow: !dailyLimit };
  const left = Date.parse(s.reset_at) - now;
  const daily = s.reset_basis === "estimate_pacific_midnight";
  const resetLine = daily
    ? `Estimated reset: ${fmt(s.reset_at)} (your local time; Google resets daily quotas at midnight Pacific time). This is an estimate, not a guarantee.`
    : `Google asked to retry after ${Math.round(s.retry_after_seconds ?? 0)} s: around ${fmt(s.reset_at)} (your local time).`;
  if (left <= 0) return null; // the limit's time is over: no longer an active problem (and no claim of recovery)
  return { kind: "exhausted", model, typeLabel, resetLine, countdown: `${daily ? "Estimated time left" : "Retry in"}: ${formatCountdown(left)}`, note: null, ...base, canRetryNow: false };
}
