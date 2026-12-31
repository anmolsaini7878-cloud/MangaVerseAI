// The same Gemini status as Settings → API usage, wherever AI preparation or
// narration is used (Manga Reader / Story Mode, Books Reader, Magic
// Copy-Paste). Reads only MangaVerse's own record (no Gemini request is made):
// today's counted requests, and the last limit / overload Google reported,
// with the reset time only when Google's error gave one (or the documented
// daily reset, labelled as an estimate). Google does not tell apps how much
// quota is left, so no "remaining" number is ever shown.
import { useGeminiStatus, useNow } from "../lib/useGeminiStatus";
import { quotaView, usageText } from "../lib/geminiQuota";
import { QuotaNotice } from "./GeminiQuotaWarning";

export function AiStatusBar({ refreshKey, onCleared, className = "" }: { refreshKey?: unknown; onCleared?: () => void; className?: string }) {
  const status = useGeminiStatus(refreshKey, onCleared);
  const now = useNow(status?.state === "exhausted");
  if (!status) return null;
  const v = quotaView(status, now);
  const t = status.today;
  const state = v?.kind === "exhausted" ? (v.daily ? "daily_limit" : v.perMinute ? "rate_limit" : "quota") : v?.kind ?? "ok";
  return (
    <div className={`text-xs ${className}`} data-testid="ai-status" data-state={state}>
      <p className="text-ink-400" data-testid="ai-status-usage">
        Gemini today:{" "}
        {t ? (
          <>
            {usageText(t)}
          </>
        ) : "not available"}
        {" · "}remaining quota: not reported by Google (see Settings → API usage)
      </p>
      <QuotaNotice v={v} />
    </div>
  );
}
