// Text that is still being translated, read from its first finished part on
// (26 Dec). Before, Books and Magic Copy-Paste waited for the last paragraph of
// a section before the first word was heard, although the answer arrives
// paragraph by paragraph. Shared by both; nothing here sends a Gemini request.

const pause = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

/** True when `ready` became true, false when reading ended first. */
export async function untilReady(ready: () => boolean, alive: () => boolean, everyMs = 100): Promise<boolean> {
  while (alive()) {
    if (ready()) return true;
    await pause(everyMs);
  }
  return false;
}

/** Look again and again for finished parts until the whole text is there. A
 *  look that fails is only tried again: the whole answer arrives anyway. */
export async function followArriving<T>(o: {
  alive: () => boolean; done: () => boolean; look: () => Promise<T>; use: (part: T) => void; everyMs?: number;
}): Promise<void> {
  while (o.alive() && !o.done()) {
    await pause(o.everyMs ?? 700);
    if (!o.alive() || o.done()) return;
    const part = await o.look().catch(() => null);
    if (part !== null && o.alive() && !o.done()) o.use(part);
  }
}

/** The parts from `from` on that are there without a gap: only what will really
 *  be said next may be given to the voice. */
export function readyFrom(list: readonly (string | null | undefined)[], from: number): string[] {
  const out: string[] = [];
  for (let i = from; i < list.length && list[i]; i++) out.push(list[i] as string);
  return out;
}
