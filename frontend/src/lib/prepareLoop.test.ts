import { test } from "node:test";
import assert from "node:assert/strict";
import { besideLane, prepareInBackground, type LoopAnswer } from "./prepareLoop.ts";

const parts = ["a", "b", "c"];
function run(answers: Record<string, LoopAnswer[]>, extra: Partial<Parameters<typeof prepareInBackground>[0]> = {}) {
  const asked: string[] = []; const done = new Set<string>();
  const p = prepareInBackground({ alive: () => true, answers: () => done.size, tick: 5,
    next: (leave) => parts.find((x) => !done.has(x) && !leave.has(x)) ?? "done",
    ask: async (id) => { asked.push(id); const a = answers[id]?.shift() ?? { ok: true }; if (a.ok) done.add(id); return a; }, ...extra });
  return { p, asked, done };
}

test("every part once, in order", async () => {
  const r = run({}); await r.p;
  assert.deepEqual(r.asked, parts);
});

test("a part Gemini refuses is left to narration; the parts after it go on", async () => {
  const r = run({ b: [{ ok: false, code: "content_blocked" }] }); await r.p;
  assert.deepEqual(r.asked, parts);
  assert.ok(!r.done.has("b"));
});

test("a part whose four requests are used is left alone; the others go on", async () => {
  const r = run({ b: [{ ok: false, code: "tries_used", notSent: true }] }); await r.p;
  assert.deepEqual(r.asked, parts);
});

test("a busy answer is waited out and the same part asked again", async () => {
  const r = run({ b: [{ ok: false, code: "service_unavailable", retryAfterS: 1 }] }); await r.p;
  assert.deepEqual(r.asked, ["a", "b", "b", "c"]);
});

test("a key or quota problem ends it: nothing more is asked", async () => {
  const r = run({ a: [{ ok: false, code: "quota_exhausted" }] }); await r.p;
  assert.deepEqual(r.asked, ["a"]);
});

test("long trouble: it rests, and goes on by itself after narration's own answer", async () => {
  let own = 0; const r = run({ b: [{ ok: false, code: "timeout", retryAfterS: 500 }] }, { answers: () => own });
  await new Promise((x) => setTimeout(x, 60));
  assert.deepEqual(r.asked, ["a", "b"], "no request during the outage");
  own = 1; await r.p;
  assert.deepEqual(r.asked, ["a", "b", "b", "c"]);
});

test("stopped while it waits: nothing more is asked", async () => {
  let alive = true; const r = run({ a: [{ ok: false, code: "service_unavailable", retryAfterS: 60 }] }, { alive: () => alive });
  await new Promise((x) => setTimeout(x, 20)); alive = false; await r.p;
  assert.deepEqual(r.asked, ["a"]);
});

test("the part narration stands at is not asked for twice", async () => {
  let mine = true; const r = run({}, { narrations: (id) => mine && id === "a" });
  await new Promise((x) => setTimeout(x, 30)); assert.deepEqual(r.asked, []);
  mine = false; await r.p; assert.deepEqual(r.asked, parts);
});

test("beside a slow request the next group is asked for, one at a time; never beside a quick one", async () => {
  let n = 0, open = 0, most = 0;
  const during = besideLane({ alive: () => true, after: 20, tick: 5 });
  const ask = async () => { n++; most = Math.max(most, ++open); await new Promise((r) => setTimeout(r, 30)); open--; return { ok: true }; };
  assert.equal(await during(Promise.resolve("saved"), () => true, ask), "saved");
  await new Promise((r) => setTimeout(r, 40)); assert.equal(n, 0);
  await during(new Promise((r) => setTimeout(r, 120)), () => true, ask);
  assert.ok(n >= 2 && most === 1, `${n} asked, ${most} together`);
});

test("enough is ready, or the last one failed: nothing is asked beside", async () => {
  let n = 0; const slow = () => new Promise((r) => setTimeout(r, 80));
  const during = besideLane({ alive: () => true, after: 5, tick: 5 });
  await during(slow(), () => false, async () => { n++; return { ok: true }; }); assert.equal(n, 0);
  await during(slow(), () => true, async () => { n++; return { ok: false }; }); assert.equal(n, 1, "a minute of rest after a failure");
  await assert.rejects(during(Promise.reject(new Error("x")), () => true, async () => ({ ok: true })));
});

test("Gemini is silent for long and nothing can be heard: one group more, once", async () => {
  const kinds: boolean[] = []; let open = 0, most = 0;
  const ask = async (slow: boolean) => { kinds.push(slow); most = Math.max(most, ++open); await new Promise((r) => setTimeout(r, 400)); open--; return { ok: true }; };
  const during = besideLane({ alive: () => true, after: 5, tick: 20, slowAfter: 45 });
  await during(new Promise((r) => setTimeout(r, 190)), () => true, ask, () => true);
  assert.deepEqual(kinds, [false, true]);
  assert.equal(most, 2);
});

test("... but not while enough can be heard, and not before it is slow", async () => {
  const kinds: boolean[] = [];
  const ask = async (slow: boolean) => { kinds.push(slow); await new Promise((r) => setTimeout(r, 200)); return { ok: true }; };
  await besideLane({ alive: () => true, after: 5, tick: 20, slowAfter: 45 })(new Promise((r) => setTimeout(r, 150)), () => true, ask, () => false);
  await besideLane({ alive: () => true, after: 5, tick: 5, slowAfter: 5000 })(new Promise((r) => setTimeout(r, 100)), () => true, ask, () => true);
  assert.deepEqual(kinds, [false, false]);
});

test("the one more is still on its way when the next request starts: that one gets its own group beside it", async () => {
  const log: string[] = [];
  const during = besideLane({ alive: () => true, after: 5, tick: 20, slowAfter: 45 });
  const ask = (name: string) => async (slow: boolean) => { log.push(`${name}${slow ? " more" : ""}`); await new Promise((r) => setTimeout(r, slow ? 900 : 150)); return { ok: true }; };
  await during(new Promise((r) => setTimeout(r, 170)), () => true, ask("first"), () => true);
  await new Promise((r) => setTimeout(r, 40));
  const before = log.length;
  await during(new Promise((r) => setTimeout(r, 100)), () => true, ask("next"), () => false);
  assert.ok(log.includes("first more"), String(log));
  assert.equal(log[before], "next", String(log));
});

test("the group beside outlives its request and is now the one waited for: the group after it is asked for", async () => {
  const log: string[] = [];
  const during = besideLane({ alive: () => true, after: 5, tick: 20, slowAfter: 100_000 });
  const ask = (name: string) => async () => { log.push(name); await new Promise((r) => setTimeout(r, 900)); return { ok: true }; };
  await during(new Promise((r) => setTimeout(r, 150)), () => true, ask("group 2"));
  await during(new Promise((r) => setTimeout(r, 150)), () => true, ask("group 3"));
  assert.deepEqual(log, ["group 2", "group 3"]);
});
