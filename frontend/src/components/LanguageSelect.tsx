// Compact Hindi/English response-language selector.
import { useLanguage, type ResponseLanguage } from "../contexts/LanguageContext";
import { APP_LANGUAGES, LANGUAGE_INFO } from "../lib/languages";

export function LanguageSelect({
  id,
  label = "Answer language",
  className,
  value,
  onPick,
  noVoice,
}: {
  id?: string;
  label?: string;
  className?: string;
  /** The language in use, where it is not the app's own (the Mithi voice has one of its own). */
  value?: ResponseLanguage;
  onPick?: (l: ResponseLanguage) => void;
  noVoice?: (l: ResponseLanguage) => boolean;
}) {
  const { language, setLanguage, saving } = useLanguage();
  return (
    <label className={`inline-flex items-center gap-2 text-xs text-ink-300 ${className ?? ""}`}>
      <span>{label}</span>
      <select
        id={id}
        value={value ?? language}
        onChange={(e) => { const l = e.target.value as ResponseLanguage; if (onPick) onPick(l); else setLanguage(l); }}
        disabled={saving}
        className="rounded border border-ink-600 bg-ink-900 px-2 py-1 text-xs text-ink-100 focus:border-kin-500 focus:outline-none disabled:opacity-60"
        title="Language used for AI answers, explanations, translations and narration"
      >
        {APP_LANGUAGES.map((l) => (
          <option key={l} value={l} disabled={noVoice?.(l)}>{LANGUAGE_INFO[l].label}{noVoice?.(l) ? " (needs the browser voice)" : ""}</option>
        ))}
      </select>
    </label>
  );
}
