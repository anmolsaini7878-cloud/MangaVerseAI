import { useCallback, useMemo, useRef, useState } from "react";

/**
 * Pause while there is nothing to pause yet (22 Dec): narration waits for a
 * page, and the listener presses Pause. While held, that page is not asked for
 * again and nothing starts to speak; a request already sent may finish and is
 * kept. (Magic read-ahead goes on, as it does while the voice is paused.)
 */
export function useHold() {
  const ref = useRef(false);
  const [held, setHeld] = useState(false);
  const set = useCallback((v: boolean) => { ref.current = v; setHeld(v); }, []);
  const isHeld = useCallback(() => ref.current, []);
  /** Resolves when not held; false when nobody waits any more. */
  const passed = useCallback(async (alive: () => boolean): Promise<boolean> => {
    while (ref.current && alive()) await new Promise((r) => setTimeout(r, 150));
    return alive();
  }, []);
  return useMemo(() => ({ held, set, isHeld, passed }), [held, set, isHeld, passed]);
}
