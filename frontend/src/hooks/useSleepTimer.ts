import { useCallback, useEffect, useRef, useState } from "react";
import { shouldFire, SLEEP_OFF, startEndOfPage, startMinutes, type SleepState } from "../lib/sleepTimer";

/**
 * Sleep timer. `onExpire` is called exactly once when the timer fires.
 * Callers report page ends with `pageEnded()`; it returns true when the timer
 * fired there (so the caller must not continue to the next page).
 * `onExpire` returns false when nothing was being read: no "stopped" notice.
 */
export function useSleepTimer(onExpire: () => boolean | void) {
  const [state, setState] = useState<SleepState>(SLEEP_OFF);
  const [now, setNow] = useState(() => Date.now());
  const [fired, setFired] = useState(false);
  const stateRef = useRef(state);
  stateRef.current = state;
  const expireRef = useRef(onExpire);
  expireRef.current = onExpire;

  const fire = useCallback(() => {
    setState(SLEEP_OFF);
    stateRef.current = SLEEP_OFF;
    setFired(expireRef.current() !== false);
  }, []);

  useEffect(() => {
    if (state.mode !== "minutes") return;
    const check = () => {
      const t = Date.now();
      setNow(t);
      if (shouldFire(stateRef.current, t)) fire();
    };
    const iv = window.setInterval(check, 1000);
    document.addEventListener("visibilitychange", check);
    return () => {
      window.clearInterval(iv);
      document.removeEventListener("visibilitychange", check);
    };
  }, [state.mode, fire]);

  const pageEnded = useCallback(() => {
    if (shouldFire(stateRef.current, Date.now(), true)) {
      fire();
      return true;
    }
    return false;
  }, [fire]);

  const clearFired = useCallback(() => setFired(false), []);

  return {
    state,
    now,
    fired,
    clearFired,
    setMinutes: (m: number) => { setFired(false); setNow(Date.now()); setState(startMinutes(m, Date.now())); },
    setEndOfPage: () => { setFired(false); setState(startEndOfPage()); },
    cancel: () => setState(SLEEP_OFF),
    pageEnded,
  };
}
