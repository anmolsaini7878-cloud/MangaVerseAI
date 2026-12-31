// Automatic, bounded recovery from temporary Gemini trouble, shared by Story
// Mode, Magic Copy-Paste and Books (22 Dec).
//
// Before: the first "busy" answer that outlived the backend's quick retries
// (about 5 s of pauses) ended narration, and the listener had to press Retry.
// Now the reader keeps its place, says what it is waiting for, and asks again
// after the pause the backend gives (growing, with a random part, one pause
// for the whole app: backend/gemini_health.py). It always ends, and soon: a
// failed request very likely costs daily quota (22 Dec: the free 20 requests
// were gone after 5 answers), so the number of tries stays small.
// The backend's pause grows with every failure in the whole app (up to 13 min).
// READ-AHEAD rests once it is longer than MAX_AUTO_WAIT_S. The page the
// listener is WAITING for keeps waiting through it (MAX_WAITED_PAUSE_S), with
// the same number of tries: 22 Dec, 15:37, one 503 after a few failures ended
// the reading, and every click on Play got one request and stopped again.
// Failures that cost nothing (no connection, the app's own server) are tried
// more often.

/** "user" = the first request after a click on Play / Retry: it is sent even
 *  while the shared pause is running. "ahead" = read-ahead. */
export type AskPriority = "now" | "ahead" | "user";

export type RecoveryKind =
  | "outage" // Gemini busy, no answer, or no connection: passes by itself
  | "rate"   // a per-minute limit: wait as long as Google says
  | "once"   // an unusable reply for this page: worth one more request
  | "page"   // this page cannot be narrated; other pages can
  | "fatal"; // key, consent, daily quota: asking again cannot help

/** Repeats after the first request: 4 requests in all for one part (owner's rule,
 *  24 Dec). The backend counts the requests really sent, read-ahead's and its own
 *  quick repeat too, and then answers "tries_used": only a click asks again. */
export const MAX_OUTAGE_TRIES = 3;       // may cost quota: busy, no answer
export const MAX_FREE_TRIES = 12;        // never reached Google
export const MAX_AUTO_WAIT_S = 150;      // read-ahead: a longer pause is not waited for
export const MAX_WAITED_PAUSE_S = 800;   // the page waited for: longer than the backend's longest pause (600 s + 30 %)
export const MAX_RATE_LIMIT_RETRIES = 3;
export const MAX_HELD_ROUNDS = 12;       // held back unsent: costs nothing and is no try, but it still ends
const FALLBACK_S = [15, 45, 90, 120];
const FREE_FALLBACK_S = [3, 8, 12, 16, 20];
const FREE = new Set(["network_unavailable", "request_failed", "store_busy", "cancelled"]);

const KINDS: Record<string, RecoveryKind> = {
  service_unavailable: "outage", timeout: "outage", network_unavailable: "outage", request_failed: "outage", store_busy: "outage",
  cancelled: "outage",
  rate_limited: "rate", quota_or_rate_limit: "rate",
  empty_response: "once", json_parse_failed: "once", bad_shape: "once", group_reply_mismatch: "once", group_part_missing: "once",
  reply_cut_short: "once",
  untranslated_dialogue: "once", // the backend has already had the lines translated once more: a new answer may be better
  quota_exhausted: "fatal", invalid_key: "fatal", model_unavailable: "fatal", no_api_key: "fatal", no_consent: "fatal",
  tries_used: "fatal", sdk_missing: "fatal", unavailable: "fatal", manga_not_found: "fatal", no_pages: "fatal", not_found: "fatal",
  accessibility_only: "fatal", unsupported_target: "fatal",
};

export function recoveryKind(code: string | null | undefined): RecoveryKind {
  return KINDS[code ?? ""] ?? "page";
}

/** Seconds until the next request, or null when no more are allowed.
 *  `tries` = automatic repeats already made for this page. */
export function nextTryIn(code: string | null | undefined, tries: number, retryAfterS?: number | null,
  maxOutage?: number, maxPauseS = MAX_AUTO_WAIT_S): number | null {
  const hint = typeof retryAfterS === "number" && Number.isFinite(retryAfterS) && retryAfterS > 0 ? retryAfterS : null;
  switch (recoveryKind(code)) {
    case "outage": {
      const free = FREE.has(code ?? "");
      const steps = free ? FREE_FALLBACK_S : FALLBACK_S;
      if (tries >= (maxOutage ?? maxTries(code)) || (hint ?? 0) > maxPauseS) return null;
      return Math.max(1, hint ?? steps[Math.min(tries, steps.length - 1)]);
    }
    case "rate":
      return tries < MAX_RATE_LIMIT_RETRIES ? Math.min(120, Math.max(5, hint ?? 15 * 2 ** tries)) : null;
    case "once":
      return tries < 1 ? 2 : null;
    default:
      return null;
  }
}

/** Seconds until a request that MangaVerse held back is offered again; null:
 *  not any more. It never reached Gemini, so it uses up none of the tries (23
 *  Dec: page 34 was shown as "automatic try 1 of 4" before its first request).
 *  `rounds` = times this part was held back in a row. */
export function heldWaitIn(code: string | null | undefined, rounds: number, retryAfterS?: number | null, maxPauseS = MAX_AUTO_WAIT_S): number | null {
  const kind = recoveryKind(code);
  if ((kind !== "outage" && kind !== "rate") || rounds >= MAX_HELD_ROUNDS) return null;
  const hint = typeof retryAfterS === "number" && Number.isFinite(retryAfterS) && retryAfterS > 0 ? retryAfterS : 3;
  return hint > maxPauseS ? null : Math.max(1, hint);
}

/** What the reader shows while it waits. `held`: it has not been sent;
 *  `attempt` is then the number of tries really used so far. */
export interface RecoveryWait { what: string; code: string; until: number; attempt: number; of: number; held?: boolean }

export function maxTries(code: string | null | undefined): number {
  const k = recoveryKind(code);
  return k === "outage" ? (FREE.has(code ?? "") ? MAX_FREE_TRIES : MAX_OUTAGE_TRIES) : k === "rate" ? MAX_RATE_LIMIT_RETRIES : 1;
}

const WHY: Record<string, string> = {
  service_unavailable: "Gemini is busy on Google's side",
  timeout: "Gemini did not answer in time",
  network_unavailable: "Gemini cannot be reached (internet connection)",
  request_failed: "MangaVerse's own server did not answer",
  store_busy: "a saved file is in use",
  rate_limited: "Gemini's per-minute limit was reached",
  quota_or_rate_limit: "a Gemini limit was reached",
};

// Why MangaVerse waits before it sends: an EARLIER request, never this one.
const HELD_WHY: Record<string, string> = {
  service_unavailable: "Gemini is too busy to finish earlier requests",
  timeout: "an earlier request got no answer in time",
  network_unavailable: "Gemini could not be reached a moment ago",
  rate_limited: "Gemini's per-minute limit was reached",
  quota_or_rate_limit: "a Gemini limit was reached",
  cancelled: "it was taken out of the queue",
};

export function waitText(w: RecoveryWait, now: number): string {
  const s = Math.max(0, Math.ceil((w.until - now) / 1000));
  const left = s >= 120 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`;
  if (w.held) {
    const yet = w.attempt > 0 ? "has not been sent to Gemini again yet" : "has not been sent to Gemini yet";
    return s > 0
      ? `${w.what} ${yet}: MangaVerse is waiting because ${HELD_WHY[w.code] ?? "Gemini had a problem a moment ago"}. ` +
        `It is sent by itself in ${left}. Your place is kept and narration continues from here.`
      : `${w.what} is being asked for now. Your place is kept and narration continues from here.`;
  }
  const next = s > 0 ? `asked again by itself in ${left}` : "being asked again now";
  return `${WHY[w.code] ?? "Gemini's reply could not be used"}. ${w.what} is ${next} ` +
    `(automatic try ${w.attempt} of ${w.of}). Your place is kept and narration continues from here.`;
}

/** Wait, but give up at once when nobody needs it any more. */
export async function waitWhile(seconds: number, alive: () => boolean): Promise<boolean> {
  const end = Date.now() + seconds * 1000;
  while (alive()) {
    const left = end - Date.now();
    if (left <= 0) return true;
    await new Promise((r) => setTimeout(r, Math.min(left, 250)));
  }
  return false;
}

/** The pause told to a failed READ-AHEAD is read-ahead's own, and long. When
 *  narration meanwhile stands at that very page, it asks for it itself after
 *  this short one (the backend's first pause); its number of tries stays the
 *  same, and the backend still holds it back if its own requests failed. */
export const JOINED_AHEAD_PAUSE_S = 4;

export function joinedAheadHint(code: string | null | undefined, retryAfterS?: number | null): number | null | undefined {
  return recoveryKind(code) === "outage" ? Math.min(JOINED_AHEAD_PAUSE_S, retryAfterS || JOINED_AHEAD_PAUSE_S) : retryAfterS;
}

export interface Reply { ok: boolean; code?: string | null; retryAfterS?: number | null;
  /** MangaVerse held it back: Gemini was not asked (backend `not_sent`). */
  notSent?: boolean }

/** Errors thrown by a request that may work a moment later (our own time limit,
 *  or the local server not answering). Anything else is a real error. */
function thrownCode(e: unknown): string | null {
  if (e instanceof Error && e.name === "TimeoutError") return "timeout";
  return e instanceof TypeError ? "request_failed" : null; // fetch(): no connection
}

/** Ask until there is an answer, the allowed repeats are used up (the last
 *  reply is returned, the last error thrown), or nobody waits (null). */
export async function askWithRecovery<T>(
  what: string, ask: (tries: number) => Promise<T>, read: (r: T) => Reply,
  opts: { alive: () => boolean; onWait: (w: RecoveryWait | null) => void; maxOutage?: number;
    /** The listener paused: the next request waits until they continue. */
    held?: () => boolean },
): Promise<T | null> {
  let tries = 0;
  let heldRounds = 0;
  // Counted per kind: a busy answer before it must not use up the one repeat
  // an unusable reply is worth (22 Dec), and the other way round.
  const used = new Map<RecoveryKind, number>();
  for (;;) {
    let reply: Reply;
    let value: T | undefined;
    let thrown: unknown;
    try {
      value = await ask(tries);
      reply = read(value);
    } catch (e) {
      const code = thrownCode(e);
      if (!code) throw e;
      thrown = e;
      reply = { ok: false, code };
    }
    if (!opts.alive()) return null;
    if (!reply.ok && reply.notSent) {
      const pause = heldWaitIn(reply.code, heldRounds, reply.retryAfterS, MAX_WAITED_PAUSE_S);
      if (pause !== null) {
        heldRounds += 1;
        tries += 1; // the next request is not the click's own any more
        opts.onWait({ what, code: reply.code ?? "", until: Date.now() + pause * 1000, held: true,
          attempt: used.get(recoveryKind(reply.code)) ?? 0, of: maxTries(reply.code) });
        if (!(await waitWhile(pause, opts.alive))) return null;
        while (opts.held?.() && opts.alive()) await new Promise((r) => setTimeout(r, 150));
        if (!opts.alive()) return null;
        continue;
      }
      return value as T;
    }
    heldRounds = 0;
    const wait = reply.ok ? null : nextTryIn(reply.code, used.get(recoveryKind(reply.code)) ?? 0, reply.retryAfterS, opts.maxOutage, MAX_WAITED_PAUSE_S);
    if (wait === null) {
      if (thrown !== undefined) throw thrown;
      return value as T;
    }
    tries += 1;
    const nth = (used.get(recoveryKind(reply.code)) ?? 0) + 1;
    used.set(recoveryKind(reply.code), nth);
    opts.onWait({ what, code: reply.code ?? "", until: Date.now() + wait * 1000, attempt: nth, of: maxTries(reply.code) });
    if (!(await waitWhile(wait, opts.alive))) return null; // a newer run owns the notice
    while (opts.held?.() && opts.alive()) await new Promise((r) => setTimeout(r, 150));
    if (!opts.alive()) return null;
    // The notice stays ("being asked again now") until there is an answer.
  }
}
