// Reader response-language context.
//
// This is the language the *reader* wants AI answers, explanations, scene
// summaries, translations and story narration in. It is deliberately separate
// from the manga's original language (which may be Japanese) and separate from
// the UI chrome language.
//
// Persisted in two places so it survives a restart even if the backend is down:
//   * localStorage (instant, offline)
//   * backend setting `response_language` (shared with the AI/narration code)
import { keepFocus } from "../lib/keepFocus";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { getSettings, setSetting } from "../services/apiClient";
import { isAppLanguage, LANGUAGE_INFO, type AppLanguage } from "../lib/languages";

export type ResponseLanguage = AppLanguage;

const STORAGE_KEY = "mangaverse.response_language";

function readStored(): ResponseLanguage {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    if (isAppLanguage(v)) return v;
  } catch {
    /* localStorage unavailable (private mode) - fall back to default */
  }
  return "en";
}

export function languageLabel(lang: ResponseLanguage): string {
  return LANGUAGE_INFO[lang]?.label ?? "English";
}

interface LanguageContextValue {
  language: ResponseLanguage;
  setLanguage: (lang: ResponseLanguage) => void;
  saving: boolean;
}

const LanguageContext = createContext<LanguageContextValue | null>(null);

export function LanguageProvider({ children }: { children: ReactNode }) {
  const [language, setLanguageState] = useState<ResponseLanguage>(() => readStored());
  const [saving, setSaving] = useState(false);

  // Adopt the backend's saved preference when it is available (it may have been
  // changed from another browser or the Settings page).
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const s = await getSettings();
        const remote = isAppLanguage(s.response_language) ? s.response_language : null;
        if (!cancelled && remote) {
          setLanguageState(remote);
          try {
            localStorage.setItem(STORAGE_KEY, remote);
          } catch {
            /* ignore */
          }
        }
      } catch {
        /* backend offline: keep the locally stored choice */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const setLanguage = useCallback((lang: ResponseLanguage) => {
    setLanguageState(lang);
    try {
      localStorage.setItem(STORAGE_KEY, lang);
    } catch {
      /* ignore */
    }
    const back = keepFocus();
    setSaving(true);
    // Best-effort persistence; the UI keeps working if the backend is offline.
    setSetting("response_language", lang)
      .catch(() => undefined)
      .finally(() => { setSaving(false); back(); });
  }, []);

  return (
    <LanguageContext.Provider value={{ language, setLanguage, saving }}>
      {children}
    </LanguageContext.Provider>
  );
}

export function useLanguage(): LanguageContextValue {
  const ctx = useContext(LanguageContext);
  if (!ctx) throw new Error("useLanguage must be used within LanguageProvider");
  return ctx;
}
