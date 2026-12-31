// Reading the saved place of a book. When it cannot be read, the book must not
// open at page 1: the next page turn would be saved over the real place.
export const PLACE_UNREADABLE = "Your saved place could not be read just now";

/** Asks up to three times (local, takes under two seconds), then says so. */
export async function readPlace<T>(read: () => Promise<T>, pausesMs: readonly number[] = [400, 1200]): Promise<T> {
  for (let i = 0; ; i++) {
    try {
      return await read();
    } catch {
      if (i >= pausesMs.length) throw new Error(PLACE_UNREADABLE);
      await new Promise((r) => setTimeout(r, pausesMs[i]));
    }
  }
}
