// "Gemini is busy … asked again by itself in 12 s": shown wherever narration
// waits for a temporary problem, so it never looks as if it had just stopped.
import { useEffect, useState } from "react";
import { waitText, type RecoveryWait } from "../lib/geminiRecovery";

/** `onNow`: ask at once instead of waiting for the pause (one request). */
export function RecoveryNotice({ wait, onNow, className = "" }: { wait: RecoveryWait | null; onNow?: () => void; className?: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!wait) return;
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [wait]);
  if (!wait) return null;
  return (
    <div role="status" aria-live="off" data-testid="gemini-recovery" data-code={wait.code} data-held={wait.held ? "true" : undefined}
      className={`flex items-center gap-2 rounded border border-kin-500/40 bg-kin-900/20 px-3 py-2 text-xs text-kin-100 ${className}`}>
      <span className="inline-block h-3 w-3 shrink-0 animate-spin rounded-full border-2 border-kin-400 border-t-transparent" aria-hidden />
      <span className="flex-1">{waitText(wait, now)}</span>
      {/* Only while nothing is on its way: never a second request beside one. */}
      {onNow && wait.until - now > 1500 && (
        <button onClick={() => { if (wait.until - Date.now() > 1000) onNow(); }} data-testid="gemini-ask-now"
          title="One request now instead of at the end of the pause" className="shrink-0 rounded border border-kin-500/40 px-2 py-1">Ask now</button>
      )}
    </div>
  );
}
