// Listenable, interactive tutorial (English + Hindi/Hinglish). Each topic can
// be heard on its own or all in order; finished topics are remembered.
import { PageHeader } from "../components/ui/PageHeader";
import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "../router";
import { TUTORIAL_TOPICS, type TutorialLang } from "../lib/tutorialContent";
import { useTutorialVoice } from "../hooks/useTutorialVoice";
import { getOnboarding, putOnboarding } from "../services/v2Api";

export function TutorialPage() {
  const navigate = useNavigate();
  const [lang, setLang] = useState<TutorialLang>("en");
  const [done, setDone] = useState<Set<string>>(new Set());
  const [current, setCurrent] = useState<string | null>(null);
  const [playingAll, setPlayingAll] = useState(false);
  const runRef = useRef(0);
  const voice = useTutorialVoice(lang);

  useEffect(() => {
    getOnboarding()
      .then((o) => {
        if (o.tutorial_lang === "hi" || o.tutorial_lang === "en") setLang(o.tutorial_lang);
        const topicIds = new Set(TUTORIAL_TOPICS.map((t) => t.id));
        setDone(new Set((o.tutorial_steps_done ?? []).filter((id) => topicIds.has(id))));
      })
      .catch(() => undefined);
  }, []);

  const markDone = useCallback((id: string) => {
    setDone((d) => new Set(d).add(id));
    void putOnboarding({ step_done: id }).catch(() => undefined);
  }, []);

  const stopAll = useCallback(() => {
    runRef.current += 1;
    voice.stop();
    setPlayingAll(false);
    setCurrent(null);
  }, [voice]);

  const playTopic = async (id: string, run: number): Promise<boolean> => {
    const t = TUTORIAL_TOPICS.find((x) => x.id === id);
    if (!t) return false;
    setCurrent(id);
    const finished = await voice.speak(`${t.title[lang]}. ${t.body[lang]}`);
    if (runRef.current !== run) return false;
    if (finished) markDone(id);
    return finished;
  };

  const listen = async (id: string) => {
    const run = ++runRef.current;
    voice.stop();
    setPlayingAll(false);
    await playTopic(id, run);
    if (runRef.current === run) setCurrent(null);
  };

  const listenAll = async () => {
    const run = ++runRef.current;
    voice.stop();
    setPlayingAll(true);
    const start = TUTORIAL_TOPICS.findIndex((t) => !done.has(t.id));
    for (const t of TUTORIAL_TOPICS.slice(start < 0 ? 0 : start)) {
      const ok = await playTopic(t.id, run);
      if (!ok || runRef.current !== run) break; // never skip ahead after an error
    }
    if (runRef.current === run) {
      setPlayingAll(false);
      setCurrent(null);
    }
  };

  const changeLang = (l: TutorialLang) => {
    stopAll();
    setLang(l);
    void putOnboarding({ tutorial_lang: l }).catch(() => undefined);
  };

  useEffect(() => () => { runRef.current += 1; }, []);

  const busy = voice.state === "playing" || voice.state === "loading" || voice.state === "paused";

  return (
    <div className="mx-auto max-w-4xl space-y-4 text-ink-100">
      <div className="space-y-3">
        <PageHeader title={lang === "hi" ? "सुनने वाला tutorial" : "Listenable tutorial"} jp="入門" />
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <div role="group" aria-label="Tutorial language" className="inline-flex overflow-hidden rounded border border-ink-600">
            {(["en", "hi"] as const).map((l) => (
              <button key={l} aria-pressed={lang === l} onClick={() => changeLang(l)}
                className={`min-h-10 px-3 ${lang === l ? "bg-shu-600 text-white" : "text-ink-300"}`}>
                {l === "en" ? "English" : "हिन्दी"}
              </button>
            ))}
          </div>
          {voice.mithiReady && (
            <select aria-label="Tutorial voice" value={voice.engine} onChange={(e) => voice.setEngine(e.target.value as "browser" | "mithi")}
              className="min-h-10 rounded border border-ink-600 bg-ink-800 px-2">
              <option value="browser">Browser voice</option>
              <option value="mithi">Mithi (local)</option>
            </select>
          )}
          <span className="text-xs text-ink-400" data-testid="tutorial-voice">Voice: {voice.voiceLabel}</span>
        </div>
        {!voice.available && (
          <p role="alert" className="rounded border border-kin-500/40 bg-kin-900/20 p-2 text-xs text-kin-200">
            {lang === "hi"
              ? "इस browser में Hindi voice नहीं मिली। Settings → Voice Engines से Mithi local voice install करें, या text पढ़ें।"
              : "No English voice was found in this browser. You can still read the text below."}
          </p>
        )}
        {voice.error && <p className="text-xs text-red-300">{voice.error}</p>}
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={() => void listenAll()} disabled={!voice.available || playingAll}
            className="mv-btn mv-btn-primary">
            ▶ {lang === "hi" ? "सब सुनें" : "Listen to all"}
          </button>
          {voice.state === "paused" ? (
            <button onClick={voice.resume} className="mv-btn mv-btn-ghost">▶ {lang === "hi" ? "Resume" : "Resume"}</button>
          ) : (
            <button onClick={voice.pause} disabled={voice.state !== "playing"} className="mv-btn mv-btn-ghost">⏸ Pause</button>
          )}
          <button onClick={stopAll} disabled={!busy && !playingAll} className="mv-btn mv-btn-ghost">⏹ Stop</button>
          <span className="text-xs text-ink-400" data-testid="tutorial-progress">{done.size}/{TUTORIAL_TOPICS.length} {lang === "hi" ? "सुने गए" : "heard"}</span>
        </div>
      </div>

      <ol className="mv-panel divide-y divide-[var(--mv-line)] overflow-hidden">
        {TUTORIAL_TOPICS.map((t) => (
          <li key={t.id} data-topic={t.id}
            className={`p-4 sm:px-5 ${current === t.id ? "bg-shu-600/15" : ""}`}>
            <div className="flex items-start justify-between gap-2">
              <h2 className="mv-display text-xl text-white">
                {t.title[lang]}
                {done.has(t.id) && <span className="ml-2 text-xs text-green-400" aria-label="heard">✓</span>}
              </h2>
              <div className="flex shrink-0 gap-1">
                <button onClick={() => void listen(t.id)} disabled={!voice.available}
                  aria-label={`Listen: ${t.title[lang]}`} className="mv-btn mv-btn-ghost mv-btn-sm">▶ {lang === "hi" ? "सुनें" : "Listen"}</button>
                {t.tryAt && (
                  <button onClick={() => { stopAll(); navigate(t.tryAt!); }} className="mv-btn mv-btn-ghost mv-btn-sm">
                    {lang === "hi" ? "Try करें" : "Try it"}
                  </button>
                )}
              </div>
            </div>
            <p className="mt-1 text-sm leading-relaxed text-ink-300">{t.body[lang]}</p>
          </li>
        ))}
      </ol>
    </div>
  );
}
