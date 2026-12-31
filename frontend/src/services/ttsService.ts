import { LANGUAGE_INFO, voiceMatches, type AppLanguage } from "../lib/languages";
// Text-to-Speech service — page-synchronized narration audio.
//
// Browser SpeechSynthesis is the only fully implemented engine and is the
// default. It runs entirely in the browser, needs no API key, and works
// offline with locally installed voices.
//
// External engines (Microsoft Edge TTS, pyttsx3) are NOT bundled with this
// app. They are also not reachable from browser JavaScript (pyttsx3 is a
// Python package and requires Node/Python integration). Rather than shipping
// placeholder providers that claim to be available, this module only exposes
// the real browser path. The richer narrator implementation lives in
// `src/narration/SpeechSynthesisNarrator.ts` and is wrapped by
// `NarrationContext`.

// TTS engine types — only engines that are actually implemented.
export type TtsEngine = "browser" | "custom";

// TTS voice information
export interface TtsVoice {
  voiceURI: string;
  name: string;
  lang: string;
  localService: boolean;
}

// TTS synthesis result
export interface TtsResult {
  success: boolean;
  url?: string; // Audio URL if generated as downloadable
  error?: string;
  duration?: number;
}

// TTS provider configuration
export interface TtsProviderConfig {
  engine: TtsEngine;
  apiKey?: string;
  voice?: string;
  rate?: number;   // 0.25 to 4
  pitch?: number;  // Typical range: 0 to 2
  volume?: number; // 0 to 1
}

// Default TTS provider configuration
export const DEFAULT_TTS_CONFIG: TtsProviderConfig = {
  engine: "browser",
  rate: 1,
  pitch: 1,
  volume: 1,
};

// TTS provider interface
export interface TtsProvider {
  name: string;
  engine: TtsEngine;
  available: boolean;

  // Check if provider is available (voices loaded, API key valid, etc.)
  checkAvailability(): Promise<boolean>;

  // Synthesize text to speech.
  // Resolves only once the audio has actually finished (or failed), so callers
  // can reliably chain narration segments / auto-advance pages.
  synthesize(text: string, lang: AppLanguage, rate?: number, pitch?: number, volume?: number): Promise<TtsResult>;

  // Get available voices for a language
  getVoices(lang: AppLanguage): TtsVoice[];
}

// Normalised language prefix used for matching browser voice locales.


// Browser TTS implementation using the Web Speech API.
export class BrowserTtsProvider implements TtsProvider {
  name = "browser";
  engine = "browser" as TtsEngine;

  get available(): boolean {
    // Check if SpeechSynthesis is supported
    if (typeof window === "undefined") return false;
    return !!(window.speechSynthesis && window.speechSynthesis.getVoices);
  }

  async checkAvailability(): Promise<boolean> {
    if (typeof window === "undefined") return false;
    const voices = window.speechSynthesis.getVoices();
    return voices.length > 0;
  }

  async synthesize(text: string, lang: AppLanguage, rate?: number, pitch?: number, volume?: number): Promise<TtsResult> {
    if (!this.available) {
      return { success: false, error: "Browser SpeechSynthesis not available" };
    }

    if (!text.trim()) {
      return { success: false, error: "No text to narrate" };
    }

    // Truncate text if too long for a single utterance.
    const maxChars = 500;
    const truncatedText = text.length > maxChars ? text.substring(0, maxChars) + "..." : text;

    return new Promise<TtsResult>((resolve) => {
      const utterance = new SpeechSynthesisUtterance(truncatedText);

      // Set rate (0.1 to 10, default 1)
      utterance.rate = rate !== undefined ? Math.max(0.1, Math.min(10, rate)) : 1;

      // Set pitch (0 to 2, default 1)
      utterance.pitch = pitch !== undefined ? Math.max(0, Math.min(2, pitch)) : 1;

      // Set volume (0 to 1, default 1)
      utterance.volume = volume !== undefined ? Math.max(0, Math.min(1, volume)) : 1;

      // Select voice based on language preference
      const voices = window.speechSynthesis.getVoices();
      const preferredVoice =
        voices.find((v) => voiceMatches(lang, v.lang)) ??
        // Only English may fall back to any voice; other languages must never
        // be read by a voice of the wrong language.
        (lang === "en" ? voices[0] : undefined);
      utterance.lang = LANGUAGE_INFO[lang]?.bcp47 ?? "en-US";

      if (preferredVoice) {
        utterance.voice = preferredVoice;
      }

      let settled = false;
      const settle = (result: TtsResult) => {
        if (settled) return;
        settled = true;
        resolve(result);
      };

      // Only resolve once speech has actually ended.
      utterance.onend = () => {
        settle({ success: true });
      };

      utterance.onerror = (event) => {
        settle({
          success: false,
          error: `Speech synthesis error: ${event.error || "unknown"}`,
        });
      };

      try {
        window.speechSynthesis.speak(utterance);
      } catch (e) {
        settle({ success: false, error: String(e) });
      }
    });
  }

  getVoices(lang: AppLanguage): TtsVoice[] {
    if (typeof window === "undefined") return [];
    const voices = window.speechSynthesis.getVoices();
    return voices
      .filter((v) =>
        voiceMatches(lang, v.lang),
      )
      .map((v) => ({
        voiceURI: v.voiceURI,
        name: v.name,
        lang: v.lang,
        localService: v.localService,
      }));
  }
}

// TTS service manages provider selection and synthesis
export class TtsService {
  private provider: TtsProvider = new BrowserTtsProvider();
  private config: TtsProviderConfig = { ...DEFAULT_TTS_CONFIG };
  private voiceCache: Map<string, TtsVoice[]> = new Map();

  setProvider(provider: TtsProvider, config: TtsProviderConfig) {
    this.provider = provider;
    this.config = config;
    this.voiceCache.clear(); // Clear cache when provider changes
  }

  async isAvailable(): Promise<boolean> {
    return this.provider.available;
  }

  async speak(text: string, lang: AppLanguage, opts?: { rate?: number; pitch?: number; volume?: number }): Promise<TtsResult> {
    const rate = opts?.rate ?? this.config.rate;
    const pitch = opts?.pitch ?? this.config.pitch;
    const volume = opts?.volume ?? this.config.volume;

    return this.provider.synthesize(text, lang, rate, pitch, volume);
  }

  async getVoices(lang: AppLanguage): Promise<TtsVoice[]> {
    // Check cache first
    if (this.voiceCache.has(lang)) {
      return this.voiceCache.get(lang)!;
    }

    const voices = this.provider.getVoices(lang);
    this.voiceCache.set(lang, voices);
    return voices;
  }

  async stopCurrent(): Promise<void> {
    if (this.provider instanceof BrowserTtsProvider && typeof window !== "undefined") {
      window.speechSynthesis.cancel();
    }
  }

  // Factory to create a provider from config.
  //
  // Only the browser engine is implemented. Any other configured engine falls
  // back to the real browser provider instead of advertising availability it
  // does not have.
  static createProvider(config: TtsProviderConfig): TtsProvider {
    if (config.engine !== "browser") {
      console.warn(
        `TTS engine "${config.engine}" is not bundled with MangaVerse AI. ` +
          "Falling back to browser SpeechSynthesis.",
      );
    }
    return new BrowserTtsProvider();
  }
}

export const ttsService = new TtsService();
