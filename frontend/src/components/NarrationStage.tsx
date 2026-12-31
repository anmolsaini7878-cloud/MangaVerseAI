// "Waiting for Gemini: 43 s · attempt 3", apart from work on this computer.
// Reads the app's own record of the stage every 2 s while it is shown.
import { useEffect, useState } from "react";
import type { RecoveryWait } from "../lib/geminiRecovery";
import { stageText, type LiveStage } from "../lib/narrationTimeline";
import { getNarrationStage } from "../services/apiClient";

const POLL_MS = 2000;

/** `wait`: the pause RecoveryNotice is counting down. Until it is over nothing
 *  is being asked, so an older stage is not shown beside it. */
export function NarrationStage({ item, what, wait = null, className = "" }:
  { item: string | null; what: string; wait?: RecoveryWait | null; className?: string }) {
  const [got, setGot] = useState<{ item: string; live: LiveStage; at: number } | null>(null);
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!item) { setGot(null); return; }
    let on = true;
    let asking = false;
    const load = () => {
      if (asking || document.hidden) return;
      asking = true;
      void getNarrationStage(item)
        .then((live) => { if (on) { setGot({ item, live, at: Date.now() }); setNow(Date.now()); } })
        .catch(() => undefined) // the last known stage stays until the next look
        .finally(() => { asking = false; });
    };
    const first = setTimeout(load, 250); // an answer that is already saved needs no status
    const poll = setInterval(load, POLL_MS);
    const tick = setInterval(() => setNow(Date.now()), 1000);
    document.addEventListener("visibilitychange", load);
    return () => { on = false; clearTimeout(first); clearInterval(poll); clearInterval(tick); document.removeEventListener("visibilitychange", load); };
  }, [item]);
  const text = got && got.item === item && !(wait && got.at < wait.until) ? stageText(got.live, (now - got.at) / 1000) : null;
  if (!text) return null;
  return (
    <div role="status" aria-live="off" data-testid="narration-stage" data-stage={got!.live.stage}
      className={`flex items-center gap-2 rounded border border-ink-600 bg-ink-800 px-3 py-2 text-xs text-ink-200 ${className}`}>
      <span className="inline-block h-3 w-3 shrink-0 animate-spin rounded-full border-2 border-kin-400 border-t-transparent" aria-hidden />
      <span>{what}: {text}</span>
    </div>
  );
}
