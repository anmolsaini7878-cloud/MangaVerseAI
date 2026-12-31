// Fullscreen reading for Books and Magic Copy-Paste, behaving like the Manga
// Reader's: the reading area (not the whole app) fills the screen; the button
// or F toggles it; Esc (the browser's own) leaves. Honest when unavailable.
import { useCallback, useEffect, useState, type RefObject } from "react";

export function useFullscreen(target: RefObject<HTMLElement | null>) {
  const [on, setOn] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  useEffect(() => {
    const sync = () => setOn(!!document.fullscreenElement && document.fullscreenElement === target.current);
    document.addEventListener("fullscreenchange", sync);
    return () => document.removeEventListener("fullscreenchange", sync);
  }, [target]);
  const toggle = useCallback(() => {
    setProblem(null);
    if (document.fullscreenElement) { void document.exitFullscreen().catch(() => undefined); return; }
    const el = target.current;
    if (!el?.requestFullscreen) { setProblem("Full screen is not available in this browser."); return; }
    el.requestFullscreen().catch(() => setProblem("Full screen was not allowed by the browser."));
  }, [target]);
  // F toggles (never while typing in a field).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if ((e.key === "f" || e.key === "F") && !e.ctrlKey && !e.metaKey && !e.altKey) { e.preventDefault(); toggle(); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle]);
  return { on, toggle, problem };
}
