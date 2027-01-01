// Tells the open app when the browser extension ("MangaVerse Capture") has
// sent something in: a toast naming what arrived, and the library refreshes.
// Reads only the local app's own /api/capture/events (app origin only); it
// renders nothing and stays quiet when the backend is offline.
import { useEffect, useRef } from "react";
import { absoluteApiUrl, LIBRARY_CHANGED_EVENT } from "../services/apiClient";
import { useToast } from "./ui/Toast";

interface CaptureEvent { seq: number; kind: "manga" | "book" | "magic"; id: string; title: string; count: number; created: boolean; text_blocks?: number }

/** A chapter arrived for Magic Copy-Paste (detail: { id }): that page refreshes. */
export const MAGIC_CAPTURED_EVENT = "mv-magic-captured";

const POLL_MS = 4000;

/** The local app stopped or started answering (detail: { online }). Told from
 *  this check, which runs anyway: no extra requests. */
export const BACKEND_STATUS_EVENT = "mv-backend-status";

export function CaptureWatcher() {
  const { toast } = useToast();
  const seen = useRef<number | null>(null);
  const missed = useRef(0);
  const online = useRef<boolean | null>(null);

  useEffect(() => {
    let stop = false;
    const report = (ok: boolean) => {
      missed.current = ok ? 0 : missed.current + 1;
      // One missed answer can be a busy moment; two in a row are not.
      const now = ok ? true : missed.current >= 2 ? false : online.current;
      if (now === null || now === online.current) return;
      online.current = now;
      window.dispatchEvent(new CustomEvent(BACKEND_STATUS_EVENT, { detail: { online: now } }));
    };
    const tick = async () => {
      let answered = false;
      const known = seen.current;
      try {
        const r = await fetch(absoluteApiUrl(`/api/capture/events?after=${known ?? 0}`));
        answered = r.status < 500; // the dev server answers 500/502 for a stopped backend
        if (!r.ok) return;
        const data = (await r.json()) as { seq: number; events: CaptureEvent[] };
        // Asked twice before the first answer came (a slow start): the later one tells the same again, or even
        // what was captured long ago. The next look brings whatever is missing.
        if (seen.current !== known) return;
        // First answer: remember where we are; only newer captures are announced.
        if (seen.current === null) { seen.current = data.seq; return; }
        seen.current = data.seq;
        for (const e of data.events) {
          if (e.kind === "magic") {
            toast({
              type: "success",
              title: "Chapter captured from the browser",
              message: `"${e.title || "Untitled chapter"}": ${e.count} image${e.count === 1 ? "" : "s"}, ${e.text_blocks ?? 0} text block${e.text_blocks === 1 ? "" : "s"} — open ✨ Magic Copy-Paste.`,
            });
            window.dispatchEvent(new CustomEvent(MAGIC_CAPTURED_EVENT, { detail: { id: e.id } }));
            continue;
          }
          const what = e.kind === "book" ? `${e.count} chapter${e.count === 1 ? "" : "s"} — in Books` : `${e.count} page${e.count === 1 ? "" : "s"} — in the Library`;
          toast({
            type: "success",
            title: e.created ? "Captured from the browser" : "Already in your library",
            message: `"${e.title}": ${what}.`,
          });
        }
        if (data.events.some((e) => e.kind !== "magic")) window.dispatchEvent(new Event(LIBRARY_CHANGED_EVENT));
      } catch {
        /* backend offline: try again later */
      } finally {
        if (!stop) report(answered);
      }
    };
    void tick();
    const id = window.setInterval(() => { if (!stop && document.visibilityState === "visible") void tick(); }, POLL_MS);
    return () => { stop = true; window.clearInterval(id); };
  }, [toast]);

  return null;
}
