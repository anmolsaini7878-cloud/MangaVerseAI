import { quotaView, type QuotaView } from "../lib/geminiQuota";
import { useGeminiStatus, useNow } from "../lib/useGeminiStatus";

/** The Gemini problem active now, if any, with an estimated reset time and a
 *  live countdown. Reads the backend's state only; never calls Gemini. */
export function GeminiQuotaWarning({ refreshKey, onCleared, className = "" }: { refreshKey?: unknown; onCleared?: () => void; className?: string }) {
  const status = useGeminiStatus(refreshKey, onCleared);
  const now = useNow(status?.state === "exhausted");
  const v = status ? quotaView(status, now) : null;
  return v ? <div className={className}><QuotaNotice v={v} /></div> : null;
}

/** The warning itself (shared by the Manage page, Story Mode and the readers' AI status bar). */
export function QuotaNotice({ v }: { v: QuotaView | null }) {
  if (!v) return null;
  if (v.kind !== "exhausted") {
    return (
      <div role="alert" data-testid={v.kind === "blocked" ? "gemini-blocked" : "gemini-overloaded"} className="mt-2 rounded border border-kin-500/40 bg-kin-900/20 px-3 py-2 text-xs text-kin-200">
        <p className="font-semibold">{v.title}</p>
        <p>Model: {v.model} · since {v.since}</p>
        <p>{v.text}</p>
      </div>
    );
  }
  return (
    <div role="alert" data-testid="gemini-quota-warning" className="mt-2 rounded border border-kin-500/40 bg-kin-900/20 px-3 py-2 text-xs text-kin-200">
      <p className="font-semibold">{v.title}</p>
      <p>Model: {v.model}</p>
      <p>Quota: {v.typeLabel}</p>
      {v.resetLine ? (
        <>
          <p>{v.resetLine}</p>
          <p data-testid="gemini-quota-countdown" className="font-mono">{v.countdown}</p>
        </>
      ) : (
        <p>Reset time unavailable</p>
      )}
      {v.note && <p className="mt-1 text-kin-300/80">{v.note}</p>}
    </div>
  );
}
