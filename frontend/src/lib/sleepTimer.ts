// Sleep timer logic (pure): a wall-clock deadline (robust to background-tab
// timer throttling) or "stop after the current page".
export type SleepMode = "off" | "minutes" | "end_of_page";
export interface SleepState { mode: SleepMode; deadline: number | null; minutes: number | null }

export const SLEEP_OFF: SleepState = { mode: "off", deadline: null, minutes: null };
export const SLEEP_CHOICES = [5, 10, 15, 30, 45, 60] as const;

export function startMinutes(minutes: number, now: number): SleepState {
  const m = Math.max(1, Math.min(240, Math.round(minutes)));
  return { mode: "minutes", deadline: now + m * 60_000, minutes: m };
}

export function startEndOfPage(): SleepState {
  return { mode: "end_of_page", deadline: null, minutes: null };
}

/** Should the timer fire now? `pageEnded` is true right after a page finished. */
export function shouldFire(s: SleepState, now: number, pageEnded = false): boolean {
  if (s.mode === "minutes") return s.deadline !== null && now >= s.deadline;
  if (s.mode === "end_of_page") return pageEnded;
  return false;
}

export function remainingLabel(s: SleepState, now: number, unit = "page"): string {
  if (s.mode === "end_of_page") return `after this ${unit}`;
  if (s.mode !== "minutes" || s.deadline === null) return "off";
  const sec = Math.max(0, Math.ceil((s.deadline - now) / 1000));
  const m = Math.floor(sec / 60);
  return `${m}:${String(sec % 60).padStart(2, "0")}`;
}
