// Saving a reading place: never two writes at once, the newest place wins, and
// a place reported many times while the voice reads is not written every time.
// An answer that comes late can therefore never put an older place back.
export class PlaceSaver<T> {
  private next: { place: T } | null = null;
  private going: { place: T } | null = null; // the write that is on its way
  private busy = false;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private readonly write: (place: T, leaving: boolean) => Promise<unknown>;
  private readonly restMs: number;
  constructor(write: (place: T, leaving: boolean) => Promise<unknown>, restMs = 1500) {
    this.write = write;
    this.restMs = restMs;
  }

  /** `soon`: may wait a moment (more is coming); otherwise written now. */
  save(place: T, soon = false): void {
    this.next = { place };
    if (this.busy || (soon && this.timer)) return;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    if (soon) this.timer = setTimeout(() => { this.timer = null; void this.run(); }, this.restMs);
    else void this.run();
  }

  /** The window closes or the page is left: what is not written yet goes now,
   *  also beside a write that is still running (the server keeps the newer).
   *  The browser may drop that running write with the page, so without a newer
   *  place it is sent again, once, in the way that outlives the page. */
  flush(): void {
    if (this.timer) { clearTimeout(this.timer); this.timer = null; }
    const p = this.next ?? this.going;
    this.next = this.going = null;
    if (p) void this.write(p.place, true).catch(() => undefined);
  }

  private async run(): Promise<void> {
    if (this.busy) return;
    this.busy = true;
    try {
      while (this.next) {
        const p = this.next;
        this.next = null;
        this.going = p;
        await this.write(p.place, false).catch(() => undefined); // reading never stops for a save
        this.going = null;
      }
    } finally { this.busy = false; }
  }
}

/** Calls `flush` when the window is hidden or closed, and when the page is left. */
export function flushOnLeave(flush: () => void): () => void {
  const hidden = () => { if (document.visibilityState === "hidden") flush(); };
  window.addEventListener("pagehide", flush);
  document.addEventListener("visibilitychange", hidden);
  return () => {
    window.removeEventListener("pagehide", flush);
    document.removeEventListener("visibilitychange", hidden);
    flush();
  };
}
