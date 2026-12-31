// One source for the Gemini warning on every screen: what the backend says is
// active NOW. Read on opening, on every change of refreshKey, when the tab is
// seen again, and every 30 s (sooner when a retry time ends). No Gemini request.
import { useEffect, useRef, useState } from "react";
import { getGeminiQuotaStatus, type GeminiQuotaStatus } from "../services/apiClient";

const POLL_MS = 30000;
const RUNNING_POLL_MS = 10000; // while a request is on its way, so "still running" is not shown long after its answer

export function useGeminiStatus(refreshKey?: unknown, onCleared?: () => void): GeminiQuotaStatus | null {
  const [status, setStatus] = useState<GeminiQuotaStatus | null>(null);
  const stateRef = useRef<string>("ok");
  const clearedRef = useRef(onCleared);
  clearedRef.current = onCleared;

  useEffect(() => {
    let alive = true;
    let running = false;
    let last = 0;
    const load = () => {
      if (document.hidden) return; // no polling in a hidden tab
      last = Date.now();
      getGeminiQuotaStatus().then((s) => {
        if (!alive) return;
        const was = stateRef.current;
        stateRef.current = s.state;
        running = (s.today?.running ?? 0) > 0;
        setStatus(s);
        if (was !== "ok" && s.state === "ok") clearedRef.current?.();
      }).catch(() => undefined); // the last known state stays: no answer is neither a problem nor a recovery
    };
    load();
    const poll = setInterval(() => { if (running || Date.now() - last >= POLL_MS - 1000) load(); }, RUNNING_POLL_MS);
    document.addEventListener("visibilitychange", load);
    return () => { alive = false; clearInterval(poll); document.removeEventListener("visibilitychange", load); };
  }, [refreshKey]);

  return status;
}

/** The time, ticking only while a countdown is shown. */
export function useNow(ticking: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return;
    setNow(Date.now());
    const t = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(t);
  }, [ticking]);
  return now;
}
