// Gemini models added on 26 Dec: offered, never chosen by the app. What is known
// about each is said separately, and only from a real test.
import type { ModelStatus } from "../services/apiClient";
import { PASSING, type ModelTone } from "./modelStatus.ts";

export const NEW_GEMINI_MODELS = [
  { id: "gemini-3-flash-preview", label: "gemini-3-flash-preview (preview, optional)" },
  { id: "gemini-3.1-flash-lite", label: "gemini-3.1-flash-lite (optional)" },
] as const;

/** Only those that the running backend knows too (after an update it may still be the old one). */
export const offeredNewModels = (supported: readonly string[] | undefined) =>
  NEW_GEMINI_MODELS.filter((m) => supported?.includes(m.id));

export const isNewGeminiModel = (id: string) => NEW_GEMINI_MODELS.some((m) => m.id === id);

export interface Badge { label: string; tone: ModelTone }

/** Text, vision and free tier each on its own, then what went wrong last. */
export function newModelBadges(st: ModelStatus | undefined, busyNow = false, answeredAt?: string): Badge[] {
  const s = st?.status ?? "";
  const text = Boolean(st?.text_verified), vision = Boolean(st?.vision_verified);
  const out: Badge[] = [
    text ? { label: "Text verified", tone: "good" } : { label: "Text not verified", tone: "none" },
    vision ? { label: "Vision verified", tone: "good" } : { label: "Vision not verified", tone: "none" },
    s === "not_free" ? { label: "Not free with this key", tone: "bad" }
      : text ? { label: "Free-tier available", tone: "good" }
      : { label: "Free on Google's price list, not tried with your key", tone: "none" },
  ];
  // A real answer after the failed test ends "temporarily unavailable".
  const over = Date.parse(answeredAt ?? "") > Date.parse(st?.last_tested ?? "");
  if (busyNow || (PASSING.has(s) && !over)) out.push({ label: "Temporarily unavailable", tone: "warn" });
  else if (st?.last_tested && !PASSING.has(s) && s !== "not_free" && !(text && vision) && s !== "connected") out.push({ label: "Failed", tone: "bad" });
  return out;
}

export const inTrouble = (badges: Badge[]) => badges.length > 3 || badges.some((b) => b.tone === "bad");
