/** Said instead of "nothing configured" / "nothing there" when the app could not be asked. */
export const NO_ANSWER = "MangaVerseAI's own server on this computer did not answer. Your books and settings are not affected; please try again in a moment.";

/** Why there is no translation to show, or null when there is one. `available`
 *  only says that a provider is set up: a request that failed also comes back
 *  with `available: true`, an `error` and an empty text. */
export function translationProblem(r: { available: boolean; error?: string | null; translated_text?: string }): string | null {
  if (!r.available) return r.error || "Translation is not available: no provider is set up.";
  if (r.error) return r.error;
  return r.translated_text?.trim() ? null : "The answer was empty. Nothing was invented; please try again.";
}
