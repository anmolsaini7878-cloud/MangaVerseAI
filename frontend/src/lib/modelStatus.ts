// What is known about a Gemini model, in plain words, from real answers only.
import type { GeminiQuotaStatus, ModelStatus } from "../services/apiClient";

/** When Gemini last really answered with this model (from the request journal). */
export interface LastAnswer { at: string; ms: number; feature?: string }

export const PASSING = new Set(["timeout", "service_unavailable", "network_unavailable", "rate_limited", "quota_exhausted",
  "quota_or_rate_limit", "cancelled"]);

export function seconds(ms: number | null | undefined): string {
  if (typeof ms !== "number" || !Number.isFinite(ms) || ms < 0) return "";
  return ms < 9950 ? `${(ms / 1000).toFixed(1)} s` : `${Math.round(ms / 1000)} s`;
}

/** Who ended the request: said for every failed test, so a problem at Google
 *  is never taken for a fault of the app, the key or the internet. */
export function originText(origin: string | null | undefined, http?: number | null): string {
  switch (origin) {
    case "google": return `This error came from Google${http ? ` (HTTP ${http})` : ""}, not from MangaVerse or your internet.`;
    case "no_answer": return "Google was reached but sent no answer, so MangaVerse stopped waiting at its own time limit.";
    case "network": return "Google was not reached: this is a connection problem on this computer or network.";
    case "app": return "MangaVerse did not send this request to Google.";
    default: return "";
  }
}

export type ModelTone = "good" | "warn" | "bad" | "none";
export interface ModelState { label: string; tone: ModelTone; problem: boolean }

/** `problem` = Google's problem with this model that is active now. A failure
 *  that is over is history: it does not make a model "unavailable". */
export function modelState(st: ModelStatus | undefined, problem: Pick<GeminiQuotaStatus, "state" | "reason"> | undefined, answeredBefore = false): ModelState {
  const verified = st?.vision_verified ? "Vision verified" : st?.text_verified ? "Text verified — vision unconfirmed" : "";
  const known = verified || (answeredBefore ? "Worked before" : "");
  if (problem && problem.state !== "ok") {
    const now = problem.state === "exhausted" ? "limit reached for now"
      : problem.state === "blocked" ? (problem.reason === "model_unavailable" ? "not available for this key" : "key refused by Google")
      : problem.reason === "network" ? "cannot be reached now" : "temporarily unavailable";
    return problem.state === "blocked"
      ? { label: now[0].toUpperCase() + now.slice(1), tone: "bad", problem: true }
      : { label: `${known || "Not verified yet"} · ${now}`, tone: "warn", problem: true };
  }
  if (verified) return { label: verified, tone: st?.vision_verified ? "good" : "warn", problem: false };
  if (st?.status && PASSING.has(st.status)) return { label: `${known || "Not verified"} — the last test got no result`, tone: "none", problem: false };
  return { label: "Not verified", tone: "none", problem: false };
}

export function lastAnswerText(a: LastAnswer | undefined, locale?: string, timeZone?: string): string {
  if (!a?.at || Number.isNaN(Date.parse(a.at))) return "";
  const t = seconds(a.ms);
  return `Last real answer: ${new Date(a.at).toLocaleString(locale, { dateStyle: "medium", timeStyle: "short", timeZone })}${t ? ` (took ${t})` : ""}`;
}
