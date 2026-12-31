import { Icon } from "./ui/Icon";
import { remainingLabel, SLEEP_CHOICES } from "../lib/sleepTimer";
import type { useSleepTimer } from "../hooks/useSleepTimer";

type Timer = ReturnType<typeof useSleepTimer>;

/** Compact sleep-timer picker shared by every reader. `unit` is what "after
 *  this …" means there (a page, or a section of a book). */
export function SleepTimerControl({ timer, id = "sleep-timer", unit = "page" }: { timer: Timer; id?: string; unit?: string }) {
  const value = timer.state.mode === "minutes" ? String(timer.state.minutes) : timer.state.mode === "end_of_page" ? "page" : "off";
  return (
    <span className="inline-flex items-center gap-1 text-xs text-ink-300">
      <label htmlFor={id} title="Stop narration automatically"><Icon name="moon" className="h-4 w-4" /></label>
      <select
        id={id}
        aria-label="Sleep timer"
        value={value}
        onChange={(e) => {
          const v = e.target.value;
          if (v === "off") timer.cancel();
          else if (v === "page") timer.setEndOfPage();
          else timer.setMinutes(Number(v));
        }}
        className="min-h-9 rounded border border-ink-600 bg-ink-800 px-1.5"
      >
        <option value="off">Sleep: off</option>
        <option value="page">After this {unit}</option>
        {SLEEP_CHOICES.map((m) => <option key={m} value={m}>{m} min</option>)}
      </select>
      {timer.state.mode !== "off" && (
        <span aria-live="polite" data-testid="sleep-remaining" className="tabular-nums text-kin-300">
          {remainingLabel(timer.state, timer.now, unit)}
        </span>
      )}
    </span>
  );
}

/** Shown after the timer stopped narration, until dismissed or resumed. */
export function SleepFiredNotice({ timer, onResume }: { timer: Timer; onResume: () => void }) {
  if (!timer.fired) return null;
  return (
    <div role="status" data-testid="sleep-banner" className="flex w-full flex-wrap items-center gap-2 rounded border border-kin-500/40 bg-kin-900/20 px-3 py-2 text-xs text-kin-200">
      The sleep timer stopped narration. Your place is saved.
      <button onClick={() => { timer.clearFired(); onResume(); }} data-testid="sleep-resume" className="min-h-9 rounded bg-shu-600 px-3 text-white">▶ Resume</button>
      <button onClick={timer.clearFired} className="min-h-9 rounded border border-kin-500/40 px-3">Dismiss</button>
    </div>
  );
}
