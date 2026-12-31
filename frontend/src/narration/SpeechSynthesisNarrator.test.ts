import { test } from "node:test";
import assert from "node:assert/strict";
import { registerHooks } from "node:module";

// The app's own imports leave out ".ts" (Vite resolves them); teach Node the same.
registerHooks({
  resolve(spec, ctx, next) {
    try { return next(spec, ctx); } catch (e) {
      if (spec.startsWith(".") && !/\.[cm]?[jt]sx?$/.test(spec)) return next(spec + ".ts", ctx);
      throw e;
    }
  },
});

// A minimal stand-in for the browser's global speech object: counts listeners.
class FakeSynth {
  listeners = new Set<() => void>();
  addEventListener(_t: string, fn: () => void) { this.listeners.add(fn); }
  removeEventListener(_t: string, fn: () => void) { this.listeners.delete(fn); }
  getVoices() { return []; }
  cancel() {}
  pause() {}
  resume() {}
  speak() {}
  speaking = false;
  paused = false;
  pending = false;
}

test("a disposed narrator detaches from speechSynthesis (no listener pile-up per page visit)", async () => {
  const synth = new FakeSynth();
  (globalThis as unknown as { window: unknown }).window = { speechSynthesis: synth };
  const { SpeechSynthesisNarrator } = await import("./SpeechSynthesisNarrator.ts");
  for (let i = 0; i < 5; i++) new SpeechSynthesisNarrator().dispose();
  assert.equal(synth.listeners.size, 0);
  const live = new SpeechSynthesisNarrator();
  assert.equal(synth.listeners.size, 1);
  live.dispose();
  assert.equal(synth.listeners.size, 0);
});

/** A browser that speaks at once, with a voice list that can grow later. */
class SpeakingSynth extends FakeSynth {
  list: { name: string; lang: string; default: boolean; localService: boolean; voiceURI: string }[] = [];
  said: { text: string; voice?: string }[] = [];
  add(name: string, lang: string, localService: boolean) { this.list = [...this.list, { name, lang, default: false, localService, voiceURI: name }]; }
  override getVoices() { return this.list as never[]; }
  override speak(u?: { text: string; voice?: { name: string }; onstart?: () => void; onend?: () => void }) {
    if (!u) return;
    this.said.push({ text: u.text, voice: u.voice?.name });
    setTimeout(() => { u.onstart?.(); u.onend?.(); }, 5);
  }
}

test("a voice of the language that appears a moment later is waited for (Chrome's online Hindi voice)", async () => {
  const synth = new SpeakingSynth();
  synth.add("David", "en-US", true);
  (globalThis as unknown as { window: unknown }).window = { speechSynthesis: synth };
  (globalThis as unknown as { SpeechSynthesisUtterance: unknown }).SpeechSynthesisUtterance = class { text: string; constructor(t: string) { this.text = t; } };
  const { SpeechSynthesisNarrator } = await import("./SpeechSynthesisNarrator.ts");
  const n = new SpeechSynthesisNarrator();
  n.setLang("hi");
  setTimeout(() => synth.add("Google हिन्दी", "hi-IN", false), 250);
  await n.speak("नमस्ते दोस्तों।");
  assert.equal(n.getState(), "idle");
  assert.equal(synth.said[0].voice, "Google हिन्दी");
  n.dispose();
});

test("without any voice of the language nothing is spoken, and it says so (never with a wrong voice)", async () => {
  const synth = new SpeakingSynth();
  synth.add("David", "en-US", true);
  (globalThis as unknown as { window: unknown }).window = { speechSynthesis: synth };
  const { SpeechSynthesisNarrator } = await import("./SpeechSynthesisNarrator.ts");
  const was = SpeechSynthesisNarrator.voiceWaitMs;
  SpeechSynthesisNarrator.voiceWaitMs = 300;
  const errors: string[] = [];
  const n = new SpeechSynthesisNarrator({ onError: (m) => errors.push(m) });
  n.setLang("hi");
  await assert.rejects(n.speak("नमस्ते"), /No Hindi voice/);
  assert.equal(n.getState(), "stopped");
  assert.equal(synth.said.length, 0);
  assert.equal(errors.length, 1);
  SpeechSynthesisNarrator.voiceWaitMs = was;
  n.dispose();
});

test("Stop ends the wait for a voice at once", async () => {
  const synth = new SpeakingSynth();
  synth.add("David", "en-US", true);
  (globalThis as unknown as { window: unknown }).window = { speechSynthesis: synth };
  const { SpeechSynthesisNarrator } = await import("./SpeechSynthesisNarrator.ts");
  const n = new SpeechSynthesisNarrator();
  n.setLang("hi");
  const t0 = Date.now();
  const p = n.speak("नमस्ते");
  setTimeout(() => n.stop(), 150);
  await p;
  assert.ok(Date.now() - t0 < 1500);
  assert.equal(synth.said.length, 0);
  n.dispose();
});

test("without a voice of the language, Mithi is advised only where Mithi can read it (Hindi, English)", async () => {
  const synth = new SpeakingSynth();
  synth.add("Paul", "fr-FR", true);
  (globalThis as unknown as { window: unknown }).window = { speechSynthesis: synth };
  const { SpeechSynthesisNarrator } = await import("./SpeechSynthesisNarrator.ts");
  const before = SpeechSynthesisNarrator.voiceWaitMs;
  SpeechSynthesisNarrator.voiceWaitMs = 50;
  try {
    for (const [lang, mithi] of [["hi", true], ["en", true], ["ja", false], ["ko", false], ["zh", false], ["es", false]] as const) {
      const n = new SpeechSynthesisNarrator();
      n.setLang(lang);
      await assert.rejects(n.speak("a b c"), (e: Error) => {
        assert.match(e.message, /voice is available in this browser/, lang);
        assert.match(e.message, /reload this page once/, lang);
        assert.equal(/Mithi/.test(e.message), mithi, lang);
        return true;
      });
      n.dispose();
    }
    assert.equal(synth.said.length, 0);
  } finally { SpeechSynthesisNarrator.voiceWaitMs = before; }
});
