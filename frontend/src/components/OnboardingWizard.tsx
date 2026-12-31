// First-run onboarding wizard. Skippable at every step; never asks for an API
// key here (keys are entered only in Settings → AI Provider, stored by the
// backend). Can be shown again from Settings.
import { BrandMark } from "./ui/Brand";
import { useEffect, useState } from "react";
import { useNavigate } from "../router";
import { useLanguage } from "../contexts/LanguageContext";
import { useNarration } from "../contexts/NarrationContext";
import { APP_LANGUAGES, LANGUAGE_INFO, voiceMatches, type AppLanguage } from "../lib/languages";
import { getOnboarding, putOnboarding } from "../services/v2Api";

const SAMPLE: Record<AppLanguage, string> = {
  hi: "नमस्ते! मैं आपकी story सुनाने के लिए बिल्कुल ready हूँ।",
  en: "Hello! I'm ready to tell you the story.",
  ja: "こんにちは。物語を読み聞かせる準備ができました。",
  zh: "你好！我已经准备好为你讲故事了。",
  es: "¡Hola! Estoy listo para contarte la historia.",
  ko: "안녕하세요! 이야기를 들려드릴 준비가 됐어요.",
};

const STEPS = ["language", "voice", "ai", "book", "tutorial"] as const;
type Step = (typeof STEPS)[number];

export const ONBOARDING_EVENT = "mangaverse:show-onboarding";

export function OnboardingWizard() {
  const navigate = useNavigate();
  const { language, setLanguage } = useLanguage();
  const { voices, engine, mithiStatus, speak, stop, state } = useNarration();
  const [open, setOpen] = useState(false);
  const [i, setI] = useState(0);
  const step: Step = STEPS[i];

  useEffect(() => {
    getOnboarding()
      .then((o) => { if (!o.completed && !o.skipped) setOpen(true); })
      .catch(() => undefined); // backend offline: don't block the app
    const show = () => { setI(0); setOpen(true); };
    window.addEventListener(ONBOARDING_EVENT, show);
    return () => window.removeEventListener(ONBOARDING_EVENT, show);
  }, []);

  if (!open) return null;

  const close = (how: "completed" | "skipped", go?: string) => {
    stop();
    setOpen(false);
    void putOnboarding(how === "completed" ? { completed: true } : { skipped: true }).catch(() => undefined);
    if (go) navigate(go);
  };
  const next = () => {
    void putOnboarding({ step_done: `wizard:${step}` }).catch(() => undefined);
    setI((v) => Math.min(v + 1, STEPS.length - 1));
  };

  const langVoices = voices.filter((v) => voiceMatches(language, v.lang));
  const mithiOk = engine === "mithi" && Boolean(mithiStatus?.available) && (language === "hi" || language === "en");
  const voiceStatus = mithiOk
    ? "Mithi local voice · offline"
    : langVoices.length
      ? `${langVoices.length} browser voice(s) · ${langVoices.some((v) => v.localService) ? "offline available" : "online only"}`
      : null;

  return (
    <div className="mv-overlay" role="dialog" aria-modal="true" aria-labelledby="onb-title">
      <div className="mv-dialog max-w-lg">
        <div className="mb-3 flex items-center justify-between">
          <span className="flex items-center gap-3 text-xs text-ink-400"><BrandMark className="h-8 w-8" /> Step {i + 1} of {STEPS.length}</span>
          <button onClick={() => close("skipped")} className="min-h-10 rounded px-3 text-xs text-ink-400 hover:text-white">Skip</button>
        </div>

        {step === "language" && (
          <>
            <h2 id="onb-title" className="mv-display mb-2 text-3xl text-white">Welcome to MangaVerse</h2>
            <p className="mb-3 text-sm text-ink-300">
              A storyteller for your manga, comics and novels. Your books stay on this computer, and nothing is ever invented.
              Which language should stories be told in?
            </p>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              {APP_LANGUAGES.map((l) => (
                <button key={l} aria-pressed={language === l} onClick={() => setLanguage(l)}
                  className={`min-h-11 rounded border px-3 text-left text-sm ${language === l ? "border-shu-500 bg-shu-600/20 text-white" : "border-ink-700 text-ink-300 hover:border-ink-500"}`}>
                  {LANGUAGE_INFO[l].label}
                </button>
              ))}
            </div>
          </>
        )}

        {step === "voice" && (
          <>
            <h2 id="onb-title" className="mv-display mb-2 text-3xl text-white">Check the voice</h2>
            <p className="mb-3 text-sm text-ink-300">Press Test to hear a short sentence in {LANGUAGE_INFO[language].english}.</p>
            {voiceStatus ? (
              <p className="mb-3 text-xs text-ink-400" data-testid="onb-voice-status">Available: {voiceStatus}</p>
            ) : (
              <p role="alert" className="mb-3 rounded border border-kin-500/40 bg-kin-900/20 p-2 text-xs text-kin-200">
                No {LANGUAGE_INFO[language].english} voice is available in this browser, so it can't be spoken here.
                {language === "hi" ? " You can install the free offline Mithi voice in Settings → Voice Engines." : " You can still read the story text."}
              </p>
            )}
            <button
              onClick={() => (state === "playing" ? stop() : void speak(SAMPLE[language]))}
              disabled={!voiceStatus}
              className="mv-btn mv-btn-primary"
            >
              {state === "playing" ? "⏹ Stop" : "▶ Test voice"}
            </button>
          </>
        )}

        {step === "ai" && (
          <>
            <h2 id="onb-title" className="mv-display mb-2 text-3xl text-white">AI storyteller (optional)</h2>
            <ul className="mb-3 list-disc space-y-1 pl-5 text-sm text-ink-300">
              <li>Without AI, MangaVerse reads the page text it finds with OCR.</li>
              <li>With your own free Gemini key, it narrates each page like a human storyteller.</li>
              <li>Pages are sent to Gemini only after you give consent. No paid services are used.</li>
            </ul>
            <p className="text-xs text-ink-500">You can add a key any time in Settings → AI Provider.</p>
          </>
        )}

        {step === "book" && (
          <>
            <h2 id="onb-title" className="mv-display mb-2 text-3xl text-white">Add your first book</h2>
            <p className="mb-3 text-sm text-ink-300">Import a comic (PDF, CBZ, ZIP, page images) or a book (EPUB, PDF, Word, text and more) with the Import button at the top. The originals are never changed.</p>
            <button onClick={() => close("completed", "/library")} className="mv-btn mv-btn-primary">Go to Library</button>
          </>
        )}

        {step === "tutorial" && (
          <>
            <h2 id="onb-title" className="mv-display mb-2 text-3xl text-white">Want a quick tour?</h2>
            <p className="mb-3 text-sm text-ink-300">The tutorial explains every feature and can read itself aloud in English or Hindi.</p>
            <button onClick={() => close("completed", "/tutorial")} className="mv-btn mv-btn-primary">Open the tutorial</button>
          </>
        )}

        <div className="mt-5 flex justify-between">
          <button onClick={() => setI((v) => Math.max(0, v - 1))} disabled={i === 0} className="mv-btn mv-btn-ghost">Back</button>
          {i < STEPS.length - 1 ? (
            <button onClick={next} className="mv-btn mv-btn-primary">Next</button>
          ) : (
            <button onClick={() => close("completed")} className="mv-btn mv-btn-primary">Finish</button>
          )}
        </div>
      </div>
    </div>
  );
}
