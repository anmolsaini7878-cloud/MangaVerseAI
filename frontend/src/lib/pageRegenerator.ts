// Regenerate the AI narration of ONE page (pure, unit-tested).
//
// One request at a time: a second click while a page is being regenerated
// does nothing, so it can never send a second Gemini request. The new page is
// handed over only on success; on failure the previous narration stays.

export type RegenResult<S> =
  | { ok: true; seg: S }
  | { ok: false; reason: "busy" | "failed"; message: string | null };

export interface PageRequest<S> {
  (page: number, force: boolean): Promise<{ seg: S | null; message: string | null }>;
}

export function createPageRegenerator<S>() {
  let busy = false;
  return {
    get busy() {
      return busy;
    },
    async run(page: number, request: PageRequest<S>, onSuccess: (seg: S) => void): Promise<RegenResult<S>> {
      if (busy) return { ok: false, reason: "busy", message: null };
      busy = true;
      try {
        const { seg, message } = await request(page, true);
        if (!seg) return { ok: false, reason: "failed", message };
        onSuccess(seg);
        return { ok: true, seg };
      } catch (e) {
        return { ok: false, reason: "failed", message: e instanceof Error ? e.message : String(e) };
      } finally {
        busy = false;
      }
    },
  };
}
