/** Page that "Prev" opens in Story Mode, or null when there is none: always by
 *  page number, exactly like "Next". Going back between the pages that have
 *  narration passed over the others (and their pictures). */
export function previousStoryPage(current: { page_number: number } | null): number | null {
  return current && current.page_number > 1 ? current.page_number - 1 : null;
}
