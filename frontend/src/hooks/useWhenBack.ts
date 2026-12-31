import { useEffect } from "react";
import { LIBRARY_CHANGED_EVENT } from "../services/apiClient";

/** While something on this page could not be loaded: ask once more when the
 *  app's server answers again (App.tsx sends this event then). */
export function useWhenBack(failed: boolean, again: () => void) {
  useEffect(() => {
    if (!failed) return;
    window.addEventListener(LIBRARY_CHANGED_EVENT, again);
    return () => window.removeEventListener(LIBRARY_CHANGED_EVENT, again);
  }, [failed, again]);
}
