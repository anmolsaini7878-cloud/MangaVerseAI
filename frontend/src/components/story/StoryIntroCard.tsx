// First-time Story Mode explanation. A card, not a blocking overlay: the user
// can press Play straight away. "Don't show again" remembers the choice; the ⓘ
// button next to the title reopens it.
import { useCallback, useState } from "react";

const KEY = "mv-story-intro-hidden";

export function useStoryIntro() {
  const [open, setOpen] = useState(() => {
    try { return localStorage.getItem(KEY) !== "1"; } catch { return true; }
  });
  const close = useCallback((forever: boolean) => {
    if (forever) { try { localStorage.setItem(KEY, "1"); } catch { /* ignore */ } }
    setOpen(false);
  }, []);
  const show = useCallback(() => setOpen(true), []);
  return { open, close, show };
}

export function StoryIntroCard({ onClose }: { onClose: (forever: boolean) => void }) {
  return (
    <section role="dialog" aria-label="How Story Mode works" data-testid="story-intro"
      className="mx-3 mt-2 rounded-lg border border-[var(--mv-line-strong)] bg-ink-800 p-4 text-sm text-ink-200">
      <h2 className="font-semibold text-white mb-1">How Story Mode works</h2>
      <ul className="list-disc pl-5 space-y-0.5 text-xs text-ink-300">
        <li>Press Play — the storyteller starts as soon as the first lines are ready, usually in about a second.</li>
        <li>Upcoming lines and pages are prepared in the background, and pages turn by themselves. You can still turn pages any time.</li>
        <li>An AI story takes a few seconds for its first page. It needs the internet and your Gemini key; local voices and saved pages work offline.</li>
        <li>Your place is saved automatically. Use “Continue where you left off” on the home screen to come back.</li>
        <li>If something was interrupted, unfinished audio or AI pages are simply prepared again — finished ones are kept.</li>
        <li>Voice quality differs between languages and voices. Each few sentences are voiced separately, so the tone can shift slightly now and then.</li>
      </ul>
      <div className="mt-2 flex flex-wrap gap-2">
        <button onClick={() => onClose(false)} className="min-h-9 px-4 rounded bg-shu-600 text-white text-xs font-semibold hover:bg-shu-500">Start reading</button>
        <button onClick={() => onClose(true)} className="min-h-9 px-3 rounded border border-ink-600 text-xs hover:bg-ink-800">Don't show again</button>
      </div>
    </section>
  );
}
