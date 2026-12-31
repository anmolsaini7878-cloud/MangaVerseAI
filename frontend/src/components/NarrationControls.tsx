import type { NarrationProgress, NarrationState, VoiceInfo, NarrationLang } from "../narration/SpeechSynthesisNarrator";

interface NarrationControlsProps {
  supported: boolean;
  state: NarrationState;
  progress: NarrationProgress | null;
  voices: VoiceInfo[];
  voicesForLang: VoiceInfo[];
  selectedVoiceName: string | null;
  onVoiceChange: (name: string | null) => void;
  lang: NarrationLang;
  onLangChange: (lang: NarrationLang) => void;
  rate: number;
  onRateChange: (rate: number) => void;
  mode: "manual" | "auto";
  onModeChange: (mode: "manual" | "auto") => void;
  onPlayPage: () => void;   // manual: narrate current page
  onStartAuto: () => void;  // auto story mode
  onPause: () => void;
  onResume: () => void;
  onReplay: () => void;
  onStop: () => void;
  hasTextOnPage: boolean;
  hindiVoiceAvailable: boolean;
  ocrStatus: string | null;
  onRunOcrPage: () => void;
}

export function NarrationControls(p: NarrationControlsProps) {
  const playing = p.state === "playing";
  const paused = p.state === "paused";

  if (!p.supported) {
    return (
      <section className="narration" aria-label="Narration">
        <h2>Narration</h2>
        <p className="warn">SpeechSynthesis is not available in this browser. Narration cannot run. Nothing is faked.</p>
      </section>
    );
  }

  return (
    <section className="narration" aria-label="Narration controls">
      <h2>Narration</h2>

      <div className="row">
        <label>Mode:</label>
        <div className="segmented" role="radiogroup" aria-label="Story mode">
          <button
            role="radio"
            aria-checked={p.mode === "manual"}
            className={p.mode === "manual" ? "active" : ""}
            onClick={() => p.onModeChange("manual")}
          >
            Manual Page Mode
          </button>
          <button
            role="radio"
            aria-checked={p.mode === "auto"}
            className={p.mode === "auto" ? "active" : ""}
            onClick={() => p.onModeChange("auto")}
          >
            Auto Story Mode
          </button>
        </div>
      </div>

      <div className="row">
        <label htmlFor="n-lang">Narration language:</label>
        <select id="n-lang" value={p.lang} onChange={(e) => p.onLangChange(e.target.value as NarrationLang)}>
          <option value="en">English (en)</option>
          <option value="hi">हिन्दी (hi)</option>
        </select>
        {p.lang === "hi" && !p.hindiVoiceAvailable && (
          <span className="warn">No Hindi (hi*) browser voice detected; using default voice. Not faked.</span>
        )}
      </div>

      <div className="row">
        <label htmlFor="voice">Voice (only available system voices):</label>
        <select
          id="voice"
          value={p.selectedVoiceName ?? ""}
          onChange={(e) => p.onVoiceChange(e.target.value === "" ? null : e.target.value)}
        >
          <option value="">(browser default)</option>
          {p.voices.map((v) => (
            <option key={v.voiceURI + v.name} value={v.name}>
              {v.name} — {v.lang}{v.localService ? "" : " (network)"}{v.default ? " (default)" : ""}
            </option>
          ))}
        </select>
        <span className="muted">
          {p.voices.length} voice(s) available
          {p.lang === "hi" ? `, ${p.voicesForLang.length} Hindi` : ""}
          {p.lang === "en" ? `, ${p.voicesForLang.length} English` : ""}
        </span>
      </div>

      <div className="row">
        <label htmlFor="rate">Speed: {p.rate.toFixed(2)}×</label>
        <input
          id="rate"
          type="range"
          min={0.25}
          max={3}
          step={0.05}
          value={p.rate}
          onChange={(e) => p.onRateChange(Number(e.target.value))}
        />
        <button onClick={() => p.onRateChange(1)} title="Reset speed">1×</button>
      </div>

      <div className="row controls">
        {p.mode === "manual" ? (
          <button className="primary" onClick={p.onPlayPage} disabled={!p.hasTextOnPage}>
            ▶ Narrate this page
          </button>
        ) : (
          <button className="primary" onClick={p.onStartAuto} disabled={playing}>
            ▶ Start Auto Story
          </button>
        )}
        <button onClick={p.onPause} disabled={!playing}>⏸ Pause</button>
        <button onClick={p.onResume} disabled={!paused}>⏵ Resume</button>
        <button onClick={p.onReplay} disabled={p.state === "idle" && !p.progress}>↺ Replay</button>
        <button onClick={p.onStop} disabled={p.state === "idle" || p.state === "stopped"}>⏹ Stop</button>
        <button onClick={p.onRunOcrPage} title="Run Tesseract OCR on the rendered page (local)">Run OCR on page</button>
      </div>

      {p.ocrStatus && <p className="muted">OCR: {p.ocrStatus}</p>}

      {p.progress && p.progress.chunkCount > 0 && (
        <div className="progress" aria-label="Narration progress">
          <div className="progress-bar" style={{ width: `${p.progress.percent}%` }} />
          <span className="muted">
            {p.progress.percent}% · chunk {p.progress.chunkIndex + 1}/{p.progress.chunkCount}
            {p.progress.totalWords ? ` · ~${p.progress.wordsSpoken}/${p.progress.totalWords} words` : ""}
          </span>
        </div>
      )}
      <p className="muted small">
        Narration reads extracted text exactly. No AI story comprehension; nothing invented. Text shown = text spoken.
      </p>
    </section>
  );
}
