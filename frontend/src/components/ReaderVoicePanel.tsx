// Voice choice + pronunciation fixes shared by every reader (Story Mode,
// Books, Magic Copy-Paste). Everything comes from NarrationContext: ONE voice
// list (the Mithi voices the local engine offers, or this browser's voices),
// ONE saved choice (settings), ONE pronunciation dictionary. Nothing here is
// specific to a reader, so a voice or correction chosen in one reader is the
// same in all of them.
import { useState } from "react";
import { useNarration } from "../contexts/NarrationContext";
import { addPronunciation } from "../services/v2Api";
import { rankVoices } from "../lib/voiceQuality";
import { voiceMatches } from "../lib/languages";
import VoiceControls from "./VoiceControls";

const sel = "rounded bg-ink-800 border border-ink-600 px-2 py-1 text-xs text-ink-200";

/** Male/female Mithi voice picker with preview (also used by Story Mode). */
export function MithiVoicePicker() {
  const {
    mithiVoices, mithiVoice, setMithiVoice, missingVoice, genderFilter, setGenderFilter,
    previewing, previewError, previewVoice, stopPreview, mithiStatus, lang,
  } = useNarration();
  const shown = mithiVoices.filter((v) => genderFilter === "all" || v.gender === genderFilter);
  // The chosen voice stays listed even when the filter would hide it.
  const list = shown.some((v) => v.id === mithiVoice) ? shown : [...mithiVoices.filter((v) => v.id === mithiVoice), ...shown];
  const known = mithiVoices.some((v) => v.id === mithiVoice);
  return (
    <div className="flex flex-col gap-2" data-testid="mithi-voice-picker">
      <div className="flex items-center gap-2">
        <span className="w-16 text-xs text-ink-400">Voice type:</span>
        <select id="mithi-gender" aria-label="Voice type" data-testid="voice-gender" value={genderFilter} className={`flex-1 ${sel}`}
          onChange={(e) => void setGenderFilter(e.target.value as "all" | "male" | "female")}>
          <option value="all">All voices</option>
          <option value="male">Male</option>
          <option value="female">Female</option>
        </select>
      </div>
      <div className="flex items-center gap-2">
        <span className="w-16 text-xs text-ink-400">Voice:</span>
        <select id="mithi-voice" aria-label="Voice" data-testid="voice-select" value={mithiVoice} className={`flex-1 ${sel}`}
          onChange={(e) => void setMithiVoice(e.target.value)} title="The same voice speaks both Hindi and English.">
          {list.map((v) => (
            <option key={v.id} value={v.id}>{v.name} ({v.gender === "male" ? "male" : v.gender === "female" ? "female" : v.gender})</option>
          ))}
        </select>
        <button data-testid="voice-preview" disabled={!mithiStatus?.installed}
          onClick={() => (previewing ? stopPreview() : void previewVoice(mithiVoice, lang === "en" ? "en" : "hi"))}
          className="rounded border border-kin-400/40 px-2 py-1 text-xs text-kin-200 hover:bg-kin-900/30 disabled:opacity-50"
          title="Generate a short local sample with this voice.">
          {previewing ? "Stop" : "Preview"}
        </button>
      </div>
      {(missingVoice || !known) && (
        <div role="alert" data-testid="voice-missing" className="rounded border border-kin-500/40 bg-kin-900/20 p-2 text-[11px] text-kin-200">
          The saved voice “{missingVoice ?? mithiVoice}” is not available in this Mithi model, so{" "}
          {mithiVoices.find((v) => v.id === mithiVoice)?.name ?? "the default voice"} is used. Choose a voice above to keep one you like.
        </div>
      )}
      {previewError && <div className="text-[11px] text-red-300">{previewError}</div>}
    </div>
  );
}

/** "Say this word like this": saved once, used by every reader and voice. */
function PronunciationFix() {
  const { refreshPronunciations, spokenText, lang } = useNarration();
  const [term, setTerm] = useState("");
  const [sayAs, setSayAs] = useState("");
  const [context, setContext] = useState("");
  const [voice, setVoice] = useState<"" | "hi" | "en">("");
  const [msg, setMsg] = useState<string | null>(null);
  const save = async () => {
    if (!term.trim() || !sayAs.trim()) return;
    try {
      await addPronunciation({ term: term.trim(), say_as: sayAs.trim(), context: context.trim() || null, voice: voice || null });
      await refreshPronunciations();
      setMsg(`Saved: “${term.trim()}” → “${sayAs.trim()}”${context.trim() ? ` (only with “${context.trim()}”)` : ""}. Used in every reader from the next sentence prepared.`);
      setTerm(""); setSayAs(""); setContext("");
    } catch (e) {
      setMsg(`Not saved: ${e instanceof Error ? e.message : String(e)}`);
    }
  };
  return (
    <details className="rounded border border-ink-700/60 p-2" data-testid="pron-fix">
      <summary className="cursor-pointer text-xs text-ink-300">Fix a pronunciation</summary>
      <div className="mt-2 grid grid-cols-1 gap-1 sm:grid-cols-2">
        <input className={sel} placeholder="Word as written (e.g. Kwon)" value={term} onChange={(e) => setTerm(e.target.value)} data-testid="pron-term" />
        <input className={sel} placeholder="Say it as (e.g. ग्वॉन)" value={sayAs} onChange={(e) => setSayAs(e.target.value)} data-testid="pron-say" />
        <input className={sel} placeholder="Only when the sentence has… (optional)" value={context} onChange={(e) => setContext(e.target.value)} data-testid="pron-context" />
        <select className={sel} value={voice} onChange={(e) => setVoice(e.target.value as "" | "hi" | "en")} data-testid="pron-voice" aria-label="For which narration language">
          <option value="">Hindi and English voice</option>
          <option value="hi">Hindi voice only</option>
          <option value="en">English voice only</option>
        </select>
      </div>
      {term.trim() && (
        <div className="mt-1 text-[11px] text-ink-400" data-testid="pron-now">
          Now said ({lang === "hi" ? "Hindi" : lang === "en" ? "English" : lang} voice) as: “{spokenText(term.trim())}”
        </div>
      )}
      <button onClick={() => void save()} disabled={!term.trim() || !sayAs.trim()} data-testid="pron-save"
        className="mt-2 rounded bg-shu-700 px-2 py-1 text-xs text-white disabled:opacity-40">Save correction</button>
      <p className="mt-1 text-[11px] text-ink-500">Only the voice changes; the text on screen stays as written. Words, names and contexts you save here apply in Manga Reader, Story Mode, Books and Magic.</p>
      {msg && <p className="mt-1 text-[11px] text-green-300" data-testid="pron-msg">{msg}</p>}
    </details>
  );
}

/** Compact panel for Books and Magic: engine, voice, speed, pronunciation. */
export default function ReaderVoicePanel() {
  const { engine, setEngine, voices, selectedVoice, setSelectedVoice, lang, mithiStatus } = useNarration();
  const browserVoices = rankVoices(voices, lang).filter((v) => voiceMatches(lang, v.lang));
  return (
    <details className="w-full rounded border border-ink-700 bg-ink-900/60 p-2" data-testid="reader-voice-panel">
      <summary className="cursor-pointer text-sm text-ink-200">Voice &amp; pronunciation</summary>
      <div className="mt-2 flex flex-col gap-2">
        <div className="flex items-center gap-2">
          <span className="w-16 text-xs text-ink-400">Engine:</span>
          <select data-testid="voice-engine" aria-label="Voice engine" value={engine} className={`flex-1 ${sel}`}
            onChange={(e) => void setEngine(e.target.value as "browser" | "mithi")}>
            <option value="browser">Browser Speech</option>
            <option value="mithi">Mithi v2 Flash (local)</option>
          </select>
        </div>
        {engine === "mithi" ? (
          <>
            {!mithiStatus?.installed && (
              <div className="text-[11px] text-kin-300">The Mithi model is not downloaded yet (Story Mode or Settings → Voice can download it).</div>
            )}
            <MithiVoicePicker />
          </>
        ) : (
          <div className="flex items-center gap-2">
            <span className="w-16 text-xs text-ink-400">Voice:</span>
            <select aria-label="Browser voice" data-testid="browser-voice-select" value={selectedVoice ?? ""} className={`flex-1 ${sel}`}
              onChange={(e) => setSelectedVoice(e.target.value || null)}>
              <option value="">Automatic — most natural</option>
              {browserVoices.map((v) => <option key={v.voiceURI + v.name} value={v.name}>{v.name} ({v.lang})</option>)}
            </select>
          </div>
        )}
        {engine === "browser" && browserVoices.length === 0 && (
          <div className="text-[11px] text-kin-300" data-testid="no-voice-warning">No {lang} voice in this browser: nothing can be spoken in this language here.</div>
        )}
        <VoiceControls />
        <PronunciationFix />
      </div>
    </details>
  );
}
