import { test } from "node:test";
import assert from "node:assert/strict";
import { askWithRecovery, heldWaitIn, JOINED_AHEAD_PAUSE_S, joinedAheadHint, MAX_HELD_ROUNDS, maxTries, MAX_AUTO_WAIT_S, MAX_FREE_TRIES, MAX_OUTAGE_TRIES, MAX_WAITED_PAUSE_S, nextTryIn, recoveryKind, waitText, waitWhile, type RecoveryWait } from "./geminiRecovery.ts";
import { usageText } from "./geminiQuota.ts";

type R = { ok: boolean; code?: string; after?: number };
const read = (r: R) => ({ ok: r.ok, code: r.code, retryAfterS: r.after });
const fastTimers = async <T>(fn: () => Promise<T>): Promise<T> => { // real logic, no real waiting
  const realNow = Date.now; const realSet = globalThis.setTimeout; let t = realNow();
  Date.now = () => t;
  globalThis.setTimeout = ((f: () => void, ms = 0) => { t += ms; setImmediate(f); return 0; }) as unknown as typeof setTimeout;
  try { return await fn(); } finally { Date.now = realNow; globalThis.setTimeout = realSet; }
};

test("a busy Gemini is asked again until it answers, at the pause the backend gave", async () => {
  const waits: RecoveryWait[] = []; let n = 0; const t0 = Date.now();
  await fastTimers(async () => {
    const r = await askWithRecovery("Page 7", async (): Promise<R> => (++n < 4 ? { ok: false, code: "service_unavailable", after: 20 } : { ok: true }),
      read, { alive: () => true, onWait: (w) => { if (w) waits.push(w); } });
    assert.equal(r?.ok, true);
    assert.ok(Date.now() - t0 >= 60_000);
  });
  assert.equal(n, 4);
  assert.deepEqual(waits.map((w) => w.attempt), [1, 2, 3]);
});

test("it is bounded: the last reply is returned, never an endless loop", async () => {
  let n = 0;
  const r = await fastTimers(() => askWithRecovery("x", async (): Promise<R> => { n++; return { ok: false, code: "timeout" }; }, read, { alive: () => true, onWait: () => undefined }));
  assert.equal(r?.code, "timeout"); assert.equal(n, 4, "4 requests in all");
});

test("the page waited for goes through a long pause; read-ahead does not; the number of tries is the same", async () => {
  let n = 0; const hints = [45, 528, 780];
  const r = await fastTimers(() => askWithRecovery("x", async (): Promise<R> => (n < 3 ? { ok: false, code: "service_unavailable", after: hints[n++] } : { ok: true }), read,
    { alive: () => true, onWait: () => undefined }));
  assert.equal(r?.ok, true); // 22 Dec, 15:37: a pause of 528 s ended the reading after one request
  assert.equal(nextTryIn("service_unavailable", 0, MAX_AUTO_WAIT_S + 1), null); // read-ahead rests
  assert.ok(MAX_WAITED_PAUSE_S > 600 * 1.3); // the backend's longest pause
  assert.equal(nextTryIn("service_unavailable", MAX_OUTAGE_TRIES, 20, undefined, MAX_WAITED_PAUSE_S), null);
  assert.equal(recoveryKind("tries_used"), "fatal", "only a click asks again");
});

test("paused by the listener: nothing is asked until they continue; stopping ends it", async () => {
  let held = true; let alive = true; let n = 0;
  const run = () => askWithRecovery("x", async (): Promise<R> => (++n === 1 ? { ok: false, code: "service_unavailable", after: 1 } : { ok: true }), read,
    { alive: () => alive, held: () => held, onWait: () => undefined });
  const p = run();
  await new Promise((r) => setTimeout(r, 1500));
  assert.equal(n, 1);
  held = false;
  assert.equal((await p)?.ok, true); assert.equal(n, 2);
  n = 0; held = true;
  const q = run();
  setTimeout(() => { alive = false; }, 1300);
  assert.equal(await q, null); assert.equal(n, 1);
});

test("only failures that cost no quota are tried often", () => {
  for (const c of ["network_unavailable", "request_failed", "store_busy"]) { assert.equal(maxTries(c), MAX_FREE_TRIES); assert.ok(nextTryIn(c, 10, null)); }
  for (const c of ["service_unavailable", "timeout"]) { assert.equal(maxTries(c), MAX_OUTAGE_TRIES); assert.equal(nextTryIn(c, 3, 20), null); }
  assert.ok(MAX_OUTAGE_TRIES <= 3, "raising this spends the daily quota on an outage");
});

test("a permanent refusal, a damaged picture or a blocked page is not asked again", () => {
  for (const c of ["invalid_request", "invalid_image", "content_blocked", "gemini_call_failed"]) {
    assert.equal(nextTryIn(c, 0), null, c); assert.equal(recoveryKind(c), "page", c); // other pages go on
  }
});

test("a busy answer does not use up the one repeat of an unusable reply", async () => {
  const codes = ["service_unavailable", "service_unavailable", "json_parse_failed", "json_parse_failed"]; let n = 0;
  await fastTimers(() => askWithRecovery("x", async (): Promise<R> => ({ ok: false, code: codes[Math.min(n++, 3)], after: 5 }), read,
    { alive: () => true, onWait: () => undefined }));
  assert.equal(n, 4); // busy, busy, unusable, its one repeat - then it ends
});

test("only the first request after a click is the click's", async () => {
  const seen: number[] = [];
  await fastTimers(() => askWithRecovery("x", async (tries): Promise<R> => { seen.push(tries); return { ok: seen.length === 3, code: "service_unavailable", after: 5 }; }, read,
    { alive: () => true, onWait: () => undefined }));
  assert.deepEqual(seen, [0, 1, 2]);
});

test("key, consent and daily quota problems are never asked again", async () => {
  for (const code of ["quota_exhausted", "invalid_key", "no_consent", "no_api_key", "unavailable"]) {
    let n = 0;
    await askWithRecovery("x", async (): Promise<R> => { n++; return { ok: false, code }; }, read, { alive: () => true, onWait: () => undefined });
    assert.equal(n, 1, code);
  }
});

test("an unusable reply gets one more request; an unknown page problem none", () => {
  assert.equal(nextTryIn("json_parse_failed", 0), 2); assert.equal(nextTryIn("json_parse_failed", 1), null);
  assert.equal(recoveryKind("untranslated_dialogue"), "once"); assert.equal(nextTryIn("untranslated_dialogue", 0), 2); assert.equal(nextTryIn("untranslated_dialogue", 1), null);
  assert.equal(nextTryIn("rate_limited", 0, 42), 42); assert.equal(nextTryIn("rate_limited", 3, 42), null);
  assert.equal(maxTries("rate_limited"), 3);
});

test("stopping or leaving ends the wait at once and asks nothing more", async () => {
  let alive = true; let n = 0;
  const p = askWithRecovery("x", async (): Promise<R> => { n++; return { ok: false, code: "service_unavailable", after: 60 }; }, read, { alive: () => alive, onWait: () => undefined });
  setTimeout(() => { alive = false; }, 50);
  const t = Date.now();
  assert.equal(await p, null); assert.equal(n, 1); assert.ok(Date.now() - t < 1500);
  assert.equal(await waitWhile(60, () => false), false);
});

test("an answer that arrives after the reader moved on is not used", async () => {
  let alive = true;
  const r = await askWithRecovery("x", async (): Promise<R> => { alive = false; return { ok: true }; }, read, { alive: () => alive, onWait: () => assert.fail("no wait") });
  assert.equal(r, null);
});

test("lost connection to the app's own server and time limits recover; other errors are real", async () => {
  let n = 0;
  const r = await fastTimers(() => askWithRecovery("x", async (): Promise<R> => {
    n++; if (n === 1) throw new TypeError("Failed to fetch");
    if (n === 2) { const e = new Error("late"); e.name = "TimeoutError"; throw e; }
    return { ok: true };
  }, read, { alive: () => true, onWait: () => undefined }));
  assert.equal(r?.ok, true); assert.equal(n, 3);
  await assert.rejects(askWithRecovery("x", async (): Promise<R> => { throw new Error("404 not found"); }, read, { alive: () => true, onWait: () => undefined }), /404/);
});

test("the notice says what is happening and that the place is kept", () => {
  const w: RecoveryWait = { what: "Picture 12", code: "service_unavailable", until: 10_000, attempt: 2, of: 8 };
  assert.match(waitText(w, 1_000), /busy on Google's side\. Picture 12 is asked again by itself in 9 s \(automatic try 2 of 8\)\. Your place is kept/);
  assert.match(waitText(w, 11_000), /being asked again now/);
});

test("held back unsent: no try is used up, and the notice never calls it a failure of this page", async () => {
  const waits: RecoveryWait[] = []; let n = 0; let sent = 0;
  const asked: number[] = [];
  const r = await fastTimers(() => askWithRecovery("Page 34", async (tries): Promise<R & { held?: boolean }> => {
    asked.push(tries);
    if (++n <= 2) return { ok: false, code: "timeout", after: 50, held: true };
    sent++;
    return sent <= MAX_OUTAGE_TRIES ? { ok: false, code: "timeout", after: 50 } : { ok: true };
  }, (x) => ({ ...read(x), notSent: x.held }), { alive: () => true, onWait: (w) => { if (w) waits.push(w); } }));
  assert.equal(r?.ok, true); // all four tries were still there
  assert.deepEqual(waits.map((w) => [w.held ?? false, w.attempt]), [[true, 0], [true, 0], [false, 1], [false, 2], [false, 3]]);
  assert.equal(asked[1], 1); // only the first request is the click's own
  const t = waitText({ ...waits[0], until: 50_000 }, 0);
  assert.match(t, /^Page 34 has not been sent to Gemini yet: .*an earlier request got no answer in time.* sent by itself in 50 s/);
  assert.doesNotMatch(t, /automatic try|asked again/);
  assert.match(waitText({ ...waits[0], until: 0 }, 1), /^Page 34 is being asked for now/);
  assert.match(waitText({ ...waits[0], attempt: 1, until: 50_000 }, 0), /not been sent to Gemini again yet/);
});

test("narration joined a read-ahead that failed: a short pause of its own, not read-ahead's long one", () => {
  for (const code of ["service_unavailable", "timeout", "network_unavailable"]) assert.equal(joinedAheadHint(code, 100.8), JOINED_AHEAD_PAUSE_S);
  assert.equal(joinedAheadHint("timeout", 2), 2); assert.equal(joinedAheadHint("timeout", null), JOINED_AHEAD_PAUSE_S);
  assert.equal(joinedAheadHint("rate_limited", 60), 60); // Google's own limit holds for everybody
  assert.equal(joinedAheadHint("quota_exhausted", undefined), undefined);
});

test("held back: it ends as well, and what cannot work is not waited for", async () => {
  let n = 0;
  const r = await fastTimers(() => askWithRecovery("x", async (): Promise<R> => { n++; return { ok: false, code: "service_unavailable", after: 1 }; },
    (x) => ({ ...read(x), notSent: true }), { alive: () => true, onWait: () => undefined }));
  assert.equal(r?.ok, false); assert.equal(n, 1 + MAX_HELD_ROUNDS);
  assert.equal(heldWaitIn("quota_exhausted", 0, 5), null); assert.equal(heldWaitIn("invalid_key", 0, 5), null);
  assert.equal(heldWaitIn("timeout", 0, MAX_AUTO_WAIT_S + 1), null); // read-ahead rests
  assert.equal(heldWaitIn("timeout", 0, 600, MAX_WAITED_PAUSE_S), 600);
});

test("requests on their way are counted as sent, apart from answered and failed", () => {
  assert.equal(usageText({ requests: 2, running: 1 }), "3 requests sent (2 answered, 1 still running)");
  assert.equal(usageText({ requests: 6, failed: 2, timeouts: 2, running: 1 }),
    "7 requests sent (4 answered, 2 failed, 1 still running; 2 without an answer in time)");
});

test("today's counts: 12 sent = 5 answered + 7 failed; saved results are apart", () => {
  assert.equal(usageText({ requests: 12, failed: 7, cache_hits: 8, retries: 4 }),
    "12 requests sent (5 answered, 7 failed; 4 of all requests were automatic repeats) · plus 8 saved results reused without a request");
  assert.equal(usageText({ requests: 1 }), "1 request sent");
});
