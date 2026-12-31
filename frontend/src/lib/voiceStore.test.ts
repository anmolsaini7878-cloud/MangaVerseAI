import { test } from "node:test";
import assert from "node:assert/strict";
import { VoiceStore, type VoiceClip, type VoicePart } from "./voiceStore.ts";

const P = (k: string): VoicePart => ({ key: k, text: k.repeat(150) });
const turn = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
/** The PC's voice: every part is let go by hand. */
function voice() {
  const asked: string[] = []; const stopped: string[] = [];
  const open = new Map<string, { ok: (s: number) => void; bad: () => void }>();
  const store = new VoiceStore<VoicePart>((p, signal) => new Promise<VoiceClip>((res, rej) => {
    asked.push(p.key);
    signal.addEventListener("abort", () => { stopped.push(p.key); rej(new Error("aborted")); });
    open.set(p.key, { ok: (s) => res({ url: `/${p.key}`, seconds: s }), bad: () => rej(new Error("voice")) });
  }));
  const done = async (k: string, s = 10) => { open.get(k)!.ok(s); await turn(); };
  return { store, asked, stopped, open, done };
}

test("everything that comes next is made in order, one at a time, after the text's own parts", async () => {
  const v = voice(); let own = () => {};
  v.store.want([P("b"), P("c"), P("d")]);
  await turn(); assert.deepEqual(v.asked, [], "nothing is read yet");
  v.store.begin([P("a")], new Promise<void>((r) => { own = r; }));
  await turn(); assert.deepEqual(v.asked, [], "the text being read first");
  own(); await turn(); assert.deepEqual(v.asked, ["b"]);
  await v.done("b"); await v.done("c");
  assert.deepEqual(v.asked, ["b", "c", "d"]);
});

test("only generated audio counts, only without a hole, and at the listener's speed", async () => {
  const v = voice(); v.store.want([P("b"), P("c"), P("d")]); v.store.begin([P("a")], Promise.resolve());
  await turn();
  assert.equal(v.store.buffer(5, [], 1, 0.5).playable, 5, "b is being made: not playable");
  await v.done("b", 22);
  let b = v.store.buffer(0, [], 1.1, 0.5);
  assert.deepEqual([b.playable, b.ready, b.making, b.waiting], [20, 1, 1, 1]);
  await v.store.get(P("d"), new AbortController().signal, async () => ({ url: "/d", seconds: 30 }));
  b = v.store.buffer(0, [], 1, 0.5);
  assert.equal(b.playable, 22, "d is there, but c is missing before it");
  assert.ok(b.toMake > 0);
});

test("a part on its way is joined, never asked for twice", async () => {
  const v = voice(); v.store.want([P("b")]); v.store.begin([P("a")], Promise.resolve()); await turn();
  const joined = v.store.get(P("b"), new AbortController().signal);
  await v.done("b", 7);
  assert.equal((await joined).url, "/b");
  assert.equal((await v.store.get(P("b"), new AbortController().signal)).seconds, 7);
  assert.deepEqual(v.asked, ["b"]);
});

test("a jump stops the old work and forgets the old list; Stop keeps what is made", async () => {
  const v = voice(); v.store.want([P("b"), P("c"), P("d")]); v.store.begin([P("a")], Promise.resolve()); await turn();
  await v.done("b", 9); // c is being made
  v.store.begin([P("x")], Promise.resolve()); await turn();
  assert.deepEqual(v.stopped, ["c"]);
  assert.equal(v.store.upcoming().length, 0);
  v.store.want([P("y")]); await turn();
  v.store.stop(); await turn();
  assert.deepEqual(v.stopped, ["c", "y"]);
  assert.equal(v.store.length("b"), 9);
  v.store.begin([P("x")], Promise.resolve()); await turn();
  assert.equal(v.asked.at(-1), "y", "Play again: the list goes on");
});

test("going on to the next text keeps the work on the texts after it", async () => {
  const v = voice(); v.store.want([P("b"), P("c")]); v.store.begin([P("a")], Promise.resolve()); await turn();
  await v.done("b"); // c is being made while b starts
  v.store.begin([P("b")], Promise.resolve()); await turn();
  assert.deepEqual([v.stopped, v.asked, v.store.upcoming().map((x) => x.key)], [[], ["b", "c"], ["c"]]);
});

test("a voice that fails is not asked again and again; the next list tries once more", async () => {
  const v = voice(); v.store.want([P("b"), P("c")]); v.store.begin([P("a")], Promise.resolve()); await turn();
  v.open.get("b")!.bad(); await turn();
  assert.deepEqual(v.asked, ["b"]);
  v.store.want([P("b"), P("c")]); await turn();
  assert.deepEqual(v.asked, ["b", "b"]);
});

test("six minutes are enough: the rest waits until some of it was heard", async () => {
  const v = voice(); const l = "bcdefg".split("").map(P);
  v.store.want(l); v.store.begin([P("a")], Promise.resolve()); await turn();
  for (const k of "bcd") await v.done(k, 130);
  assert.deepEqual(v.asked, ["b", "c", "d"]);
  v.store.want(l.slice(1)); await turn();
  assert.deepEqual(v.asked, ["b", "c", "d", "e"]);
});

test("lengths are learned from this voice", async () => {
  const v = voice(); v.store.want([P("b")]); v.store.begin([P("a")], Promise.resolve()); await turn();
  await v.done("b", 30); // 150 letters in 30 s
  assert.equal(v.store.guess("x".repeat(50)), 10);
});

test("preparing the page on the screen keeps the list of the pages after it", async () => {
  const v = voice();
  v.store.want([P("c"), P("d")], false); // the pages after it: handed over once, when the page is shown
  v.store.ready([P("a"), P("b")]); await turn();
  await v.done("a"); await v.done("b");
  assert.deepEqual(v.asked, ["a", "b"], "nobody has pressed Play: only the page on the screen");
  v.store.want([P("c"), P("d")], false); await turn();
  assert.deepEqual(v.asked, ["a", "b"]);
  v.store.begin([P("a"), P("b")], Promise.resolve()); await turn();
  assert.deepEqual(v.asked, ["a", "b", "c"], "after Play the next page's voice is made at once");
});

test("a new list does not stop the opening that is being made; the same page again keeps its list", async () => {
  const v = voice();
  v.store.ready([P("a")]); await turn();
  v.store.want([P("b")], false); await turn();
  assert.deepEqual(v.stopped, []);
  await v.done("a");
  v.store.begin([P("a")], Promise.resolve()); v.store.begin([P("a")], Promise.resolve()); await turn();
  assert.deepEqual(v.store.upcoming().map((x) => x.key), ["b"]);
});
