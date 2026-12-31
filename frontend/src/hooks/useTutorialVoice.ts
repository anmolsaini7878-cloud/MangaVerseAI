// Voice for the listenable tutorial. Uses its own narrator instances so the
// tutorial language never changes the user's story-narration settings.
// Availability is reported honestly: a language is only playable when a voice
// for it really exists here (browser voice for that language, or the optional
// local Mithi voice for Hindi/English when it is installed).
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { SpeechSynthesisNarrator, type NarrationState, type VoiceInfo } from "../narration/SpeechSynthesisNarrator";
import { MithiNarrator } from "../narration/MithiNarrator";
import { useNarration } from "../contexts/NarrationContext";
import { voiceMatches } from "../lib/languages";
import { rankVoices, voiceTier } from "../lib/voiceQuality";
import type { TutorialLang } from "../lib/tutorialContent";

export type TutorialEngine = "browser" | "mithi";

export function useTutorialVoice(lang: TutorialLang) {
  const { mithiStatus, mithiVoice } = useNarration();
  const [state, setState] = useState<NarrationState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [voices, setVoices] = useState<VoiceInfo[]>([]);
  const browserRef = useRef<SpeechSynthesisNarrator | null>(null);
  const mithiRef = useRef<MithiNarrator | null>(null);
  const engineRef = useRef<TutorialEngine>("browser");
  const [engine, setEngineState] = useState<TutorialEngine>("browser");
  // Set once the user picks an engine. The automatic choice below must never
  // override it: it re-runs whenever the browser republishes its voice list
  // (voiceschanged fires several times), which used to switch a chosen Mithi
  // voice back to browser speech mid-tutorial.
  const userChoseRef = useRef(false);

  useEffect(() => {
    const cb = (who: TutorialEngine) => ({
      onStateChange: (s: NarrationState) => { if (engineRef.current === who) setState(s); },
      onError: (m: string) => { if (engineRef.current === who) setError(m); },
      onNotice: (m: string) => { if (engineRef.current === who) setError(m); },
    });
    const b = new SpeechSynthesisNarrator(cb("browser"));
    const m = new MithiNarrator(cb("mithi"));
    browserRef.current = b;
    mithiRef.current = m;
    const refresh = () => setVoices(b.getVoices());
    refresh();
    const synth = typeof window !== "undefined" ? window.speechSynthesis : undefined;
    synth?.addEventListener("voiceschanged", refresh);
    const t = setTimeout(refresh, 300);
    return () => {
      clearTimeout(t);
      synth?.removeEventListener("voiceschanged", refresh);
      b.dispose();
      m.stop();
    };
  }, []);

  const browserVoices = useMemo(() => rankVoices(voices.filter((v) => voiceMatches(lang, v.lang)), lang), [voices, lang]);
  const mithiReady = Boolean(mithiStatus?.available);
  const browserOk = browserRefSupported() && browserVoices.length > 0;
  const browserOffline = browserVoices.some((v) => v.localService);

  // Pick the best engine: offline first (Mithi for Hindi when installed).
  useEffect(() => {
    if (userChoseRef.current) return;
    if (browserRef.current?.getState() === "playing" || mithiRef.current?.state === "playing") return;
    let pick: TutorialEngine = "browser";
    // Hindi: a natural (neural) browser voice sounds most human; otherwise
    // prefer the offline Mithi voice over robotic or online-basic voices.
    const hasNatural = browserVoices.some((v) => voiceTier(v) === "natural");
    if (lang === "hi" && mithiReady && !hasNatural) pick = "mithi";
    if (!browserOk && mithiReady) pick = "mithi";
    engineRef.current = pick;
    setEngineState(pick);
  }, [lang, mithiReady, browserOk, browserVoices]);

  useEffect(() => {
    browserRef.current?.setLang(lang);
    mithiRef.current?.setLang(lang);
    if (mithiVoice) mithiRef.current?.setVoice(mithiVoice);
    // Most natural voice first (Edge "Natural" voices beat offline desktop ones).
    browserRef.current?.setVoiceByName(browserVoices[0]?.name ?? null);
  }, [lang, mithiVoice, browserVoices]);

  const available = engine === "mithi" ? mithiReady : browserOk;
  const voiceLabel = engine === "mithi"
    ? "Mithi local voice · offline"
    : browserVoices.length
      ? `${browserVoices[0].name} · ${browserVoices[0].localService ? "offline" : "online"}`
      : "none";

  const stop = useCallback(() => {
    browserRef.current?.stop();
    mithiRef.current?.stop();
  }, []);

  const setEngine = useCallback((e: TutorialEngine) => {
    stop();
    userChoseRef.current = true;
    engineRef.current = e;
    setEngineState(e);
  }, [stop]);

  const speak = useCallback(async (text: string): Promise<boolean> => {
    setError(null);
    const n = engineRef.current === "mithi" ? mithiRef.current : browserRef.current;
    if (!n) return false;
    try {
      await n.speak(text);
    } catch {
      return false; // the narrator already reported a clear message via onError
    }
    // "idle" only on natural completion (narrator contract).
    const st = n instanceof MithiNarrator ? n.state : n.getState();
    return st === "idle";
  }, []);

  const pause = useCallback(() => {
    (engineRef.current === "mithi" ? mithiRef.current : browserRef.current)?.pause();
  }, []);
  const resume = useCallback(() => {
    (engineRef.current === "mithi" ? mithiRef.current : browserRef.current)?.resume();
  }, []);

  return {
    state, error, engine, setEngine, available, voiceLabel, mithiReady, browserOk, browserOffline,
    speak, pause, resume, stop,
  };
}

function browserRefSupported(): boolean {
  return typeof window !== "undefined" && "speechSynthesis" in window;
}
