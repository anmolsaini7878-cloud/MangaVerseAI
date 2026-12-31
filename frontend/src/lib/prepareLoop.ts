// The background preparation loop of Magic Copy-Paste and Books (24 Dec). One
// loop, so both behave the same: one request at a time, in reading order, as
// far as lib/prepareAhead says; the same pauses after a failure; a long outage
// is rested out instead of ending the preparation. (Story Mode prepares the page
// it waits for and the pages ahead in one loop of its own, with the same
// lib/prepareAhead and lib/geminiRecovery rules.)
import { heldWaitIn, nextTryIn, recoveryKind, waitWhile } from "./geminiRecovery.ts";

export interface LoopAnswer { ok: boolean; code?: string | null; retryAfterS?: number | null; notSent?: boolean }

export interface PrepareLoop {
  alive: () => boolean;
  /** The next part to ask for; `leave`: parts only narration itself asks for again. */
  next: (leave: ReadonlySet<string>) => string | "wait" | "done";
  /** Narration stands at this part and asks for it itself: two would double it. */
  narrations?: (id: string) => boolean;
  ask: (id: string) => Promise<LoopAnswer>;
  /** Counts every real answer, also narration's own: Gemini works again. */
  answers: () => number;
  note?: (id: string | null) => void;
  /** Milliseconds between looks while nothing is to be done (tests). */
  tick?: number;
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export async function prepareInBackground(o: PrepareLoop): Promise<void> {
  const tick = o.tick ?? 400;
  const leave = new Set<string>();
  let tries = 0;
  let heldRounds = 0; // held back unsent, in a row: no try
  while (o.alive()) {
    const id = o.next(leave);
    if (id === "done") return;
    if (id === "wait") { o.note?.(null); await sleep(tick); continue; }
    if (o.narrations?.(id)) { await sleep(tick); continue; }
    o.note?.(id);
    let a: LoopAnswer;
    try { a = await o.ask(id); } catch { a = { ok: false, code: "timeout" }; } // narration asks for it when it gets there
    if (!o.alive()) return;
    if (a.ok) { tries = heldRounds = 0; continue; }
    o.note?.(null);
    const kind = recoveryKind(a.code);
    if (a.code === "tries_used") { leave.add(id); continue; } // this part had its 4 requests: only a click asks again
    if (kind === "fatal") return; // key, consent, daily quota: narration reports it when it gets there
    if (kind === "page" || kind === "once") { leave.add(id); continue; }
    const wait = a.notSent ? heldWaitIn(a.code, heldRounds, a.retryAfterS) : nextTryIn(a.code, tries, a.retryAfterS);
    if (a.notSent) heldRounds++; else { tries++; heldRounds = 0; }
    const seen = o.answers();
    // An answer to narration's own request ends the pause at once: the next
    // parts then go together in one request instead of one by one.
    if (wait !== null) {
      if (!(await waitWhile(wait, () => o.alive() && o.answers() === seen))) tries = heldRounds = 0;
      continue;
    }
    // Long trouble: rest until narration itself gets an answer.
    while (o.alive() && o.answers() === seen) await sleep(tick);
    tries = heldRounds = 0;
  }
}

/** After this long without an answer a request is a slow one (not a saved page). */
export const BESIDE_AFTER_MS = 1200;
/** Gemini has been silent for this long: it is slow today (its good answers of
 *  25 Dec began after 21-43 s, one after 85 s). */
export const SLOW_AFTER_MS = 45_000;
/** Less speech than this is ready: the listener would soon wait. */
export const STARVED_S = 20;

/** The second request beside a slow one (24 Dec), for Magic Copy-Paste and Story
 *  Mode: while `main` is on its way and too little speech is ready, the backend is
 *  asked for the group AFTER it (`ask`). Never two of these at once, except when
 *  `main` stays silent for SLOW_AFTER_MS and the listener is `starved`: then ONE
 *  more, the group after both (`slow`). None for a minute after one failed. It costs no request more: every picture is asked for
 *  once. Its pictures are saved; the loop above fetches them when it gets there. */
export function besideLane(o: { alive: () => boolean; after?: number; tick?: number; slowAfter?: number }) {
  let offUntil = 0;
  return async function during<T>(main: Promise<T>, short: () => boolean, ask: (slow: boolean) => Promise<{ ok: boolean; nothing?: boolean }>,
    starved: () => boolean = () => false): Promise<T> {
    let done = false;
    // Asked beside THIS request, still on its way. One asked beside the request
    // before may outlive it; then `main` now waits for that very group, and the
    // group after it must not wait too (85 s answers: 41 s lost). How many run
    // at once in all is limited by the backend (preparation.beside).
    const busy = { beside: false, more: false };
    const end = () => { done = true; };
    main.then(end, end);
    const one = async (slow: boolean) => {
      const kind = slow ? "more" : "beside";
      busy[kind] = true;
      try {
        const r = await ask(slow);
        if (r.nothing) offUntil = Date.now() + 3000; else if (!r.ok) offUntil = Date.now() + 60_000;
      } catch { offUntil = Date.now() + 60_000; } finally { busy[kind] = false; }
    };
    void (async () => {
      const tick = o.tick ?? 400;
      let waited = o.after ?? BESIDE_AFTER_MS;
      let third = false;
      await sleep(waited);
      while (!done && o.alive()) {
        if (Date.now() >= offUntil && short()) {
          if (!busy.beside) void one(false);
          else if (!busy.more && !third && waited >= (o.slowAfter ?? SLOW_AFTER_MS) && starved()) { third = true; void one(true); }
        }
        await sleep(tick);
        waited += tick;
      }
    })();
    return main;
  };
}
