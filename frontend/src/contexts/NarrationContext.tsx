// Narration context — the single narration facade for Story Mode.
//
// Two real engines:
//   * browser  — SpeechSynthesis (zero download, works offline with OS voices)
//   * mithi    — local Mithi v2 Flash neural TTS (downloaded on request, runs on
//                this machine, never a cloud speech service)
//
// The selected engine, Mithi language and Mithi voice are persisted in backend
// settings independently of the UI language and the AI answer language. One
// Mithi voice can therefore narrate Hindi and English without being reassigned.

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  SpeechSynthesisNarrator,
  type VoiceInfo,
  type NarrationState,
  type NarrationProgress,
  type NarrationLang,
} from "../narration/SpeechSynthesisNarrator";
import { MithiNarrator, type NextText } from "../narration/MithiNarrator";
import { NO_VOICE, type VoiceBuffer } from "../lib/voiceStore";
import { speechSeconds } from "../lib/prepareAhead";
import { howItEnded, type Spoken } from "../lib/narrationFlow";
import { HeardText, restOf } from "../lib/heard";
import { hasSpeakableContent, speakableText } from "../lib/textChunking";
import { cancelPageGap, markPageEnded, markPlayRequested } from "../narration/metrics";
import { setTimelineSender } from "../lib/narrationTimeline";
import { postNarrationEvent } from "../services/apiClient";

setTimelineSender(postNarrationEvent);
import { type PronEntry } from "../lib/pronounce";
import { applyPronunciations } from "../lib/pronounce";
import { entriesForVoice, prepareSpeech, type VoiceEntry } from "../lib/speechHints";
import { voiceMisfit, withoutUnsayable } from "../lib/voiceFit";
import { planDelivery, type ScriptPart } from "../lib/delivery";
import { voiceTier } from "../lib/voiceQuality";
import { autoPronunciations, getUserData, listPronunciations, putCharacterVoices } from "../services/v2Api";
import { getBookPronunciations } from "../services/booksApi";
import { getMagicAutoNames } from "../services/magicApi";
import { castParts, speakersIn } from "../lib/mithiCast";
import {
  absoluteApiUrl,
  getMithiStatus,
  getSettings,
  installMithiModel,
  previewMithi,
  setSetting,
  type MithiStatus,
  type MithiVoice,
} from "../services/apiClient";

/** Where in a text to begin, and who wants to know how far it was heard:
 *  positions in the text given to speak() (lib/heard). */
export interface SpeakFrom { from?: number; heard?: (offset: number) => void }

export type TtsEngine = "browser" | "mithi";
export type GenderFilter = "all" | "male" | "female";

export const MITHI_VOICES: MithiVoice[] = [
  { id: "satvik", name: "Satvik", gender: "male" },
  { id: "anirban", name: "Anirban", gender: "male" },
  { id: "nakul", name: "Nakul", gender: "male" },
  { id: "vasant", name: "Vasant", gender: "male" },
  { id: "siddhant", name: "Siddhant", gender: "male" },
  { id: "charvi", name: "Charvi", gender: "female" },
  { id: "ahana", name: "Ahana", gender: "female" },
  { id: "vaidehi", name: "Vaidehi", gender: "female" },
  { id: "malini", name: "Malini", gender: "female" },
  { id: "jahnavi", name: "Jahnavi", gender: "female" },
];

/** One text that is read later (`script`: for character voices). */
export interface UpcomingText { text: string; script?: ScriptPart[] | null; mangaId?: string | null; pageNumber?: number | null }

interface NarrationContextValue {
  supported: boolean;
  state: NarrationState;
  progress: NarrationProgress | null;
  error: string | null;
  clearError: () => void;
  /** A problem playback recovered from by itself (e.g. switched voice). */
  notice: string | null;
  clearNotice: () => void;

  // Browser SpeechSynthesis
  voices: VoiceInfo[];
  selectedVoice: string | null;
  setSelectedVoice: (name: string | null) => void;
  rate: number;
  setRate: (rate: number) => void;
  /** Browser voices only; Mithi has no pitch input and it is not faked. */
  pitch: number;
  setPitch: (pitch: number) => void;
  pitchSupported: boolean;
  volume: number;
  setVolume: (volume: number) => void;

  // Shared speech language used for story segment loading + narration.
  lang: NarrationLang;
  setLang: (lang: NarrationLang) => void;

  // Engine selection
  engine: TtsEngine;
  setEngine: (engine: TtsEngine) => Promise<void>;
  mithiStatus: MithiStatus | null;
  mithiStatusError: string | null;
  refreshMithiStatus: () => Promise<MithiStatus | null>;
  installMithi: (reset?: boolean) => Promise<void>;
  installing: boolean;

  // Mithi preferences (persisted separately)
  mithiVoices: MithiVoice[];
  mithiVoice: string;
  /** The saved Mithi voice is not one this Mithi offers (said, not hidden):
   *  the id that was saved, until the user picks a voice. */
  missingVoice: string | null;
  setMithiVoice: (voice: string) => Promise<void>;
  mithiLanguage: NarrationLang;
  setMithiLanguage: (lang: NarrationLang) => Promise<void>;
  genderFilter: GenderFilter;
  setGenderFilter: (filter: GenderFilter) => Promise<void>;
  speedSupported: boolean;
  speedNote: string;

  // Voice preview
  previewing: boolean;
  previewError: string | null;
  previewVoice: (voice?: string, lang?: NarrationLang) => Promise<void>;
  stopPreview: () => void;

  // Page context for Mithi's on-disk cache
  setNarrationPage: (mangaId: string | null, pageNumber: number | null) => void;

  /** Re-load the pronunciation dictionary (after the user edits it). */
  refreshPronunciations: () => Promise<void>;
  /**
   * Books Reader: use this book's names (automatic Devanagari names for the
   * Hindi voice + the owner's per-book entries, which win). null = none.
   */
  setBookPronunciations: (bookId: string | null) => Promise<void>;
  /**
   * Magic Copy-Paste: this chapter's automatic names (found in its saved
   * narration) + the owner's global entries, which win. Same rules as every
   * other reader; call again after new narration arrives.
   */
  setMagicPronunciations: (sessionId: string | null) => Promise<void>;
  /** The text exactly as it will be spoken (dictionary applied). */
  spokenText: (text: string) => string;
  /**
   * Speak text. With a script (AI narration split into narrator/dialogue
   * parts) and a browser voice, the page is *performed*: per-tone pacing,
   * distinct speaker pitch and natural pauses. Mithi plays the whole text.
   */
  speak: (text: string, script?: ScriptPart[] | null, style?: string | null, place?: SpeakFrom) => Promise<Spoken>;
  /**
   * Mithi character voices for the current book (opt-in, off by default).
   * When on and the page has a script, each character speaks with its own
   * Mithi voice; narration keeps the chosen Mithi voice.
   */
  characterVoices: { enabled: boolean; map: Record<string, string> };
  setCharacterVoices: (enabled: boolean, map: Record<string, string>) => Promise<void>;
  /**
   * Every reader: the texts read after the current one, in order, as far as they
   * are written. Mithi generates their voice ahead (lib/voiceStore); browser
   * voices need no preparation, they are only counted.
   */
  prefetch: (next: UpcomingText[]) => void;
  /** Speech that can be heard from now on without a gap. */
  voiceBuffer: () => VoiceBuffer;
  /** Seconds a text takes at the listener's speed (measured when its voice exists). */
  voiceSeconds: (text: string | null | undefined, mangaId?: string | null, pageNumber?: number | null) => number;
  /** Nothing plays: prepare the voice for the start of the text on the screen (this PC only). */
  prepareOpening: (text: string, mangaId: string | null, pageNumber: number | null) => void;
  pause: () => void;
  resume: () => void;
  stop: () => void;
}

const NarrationContext = createContext<NarrationContextValue | null>(null);

export function NarrationProvider({ children }: { children: ReactNode }) {
  const [supported, setSupported] = useState(false);
  const [state, setStateRaw] = useState<NarrationState>("idle");
  // While a multi-part performance runs, the narrator's "idle" after each
  // part is internal: only the end of the LAST part is published as idle, so
  // Story Mode's playing->idle auto-advance fires once per page.
  const perfRef = useRef({ run: 0, active: false, paused: false });
  const lastRawRef = useRef<NarrationState>("idle");
  const setState = useCallback((s: NarrationState) => {
    lastRawRef.current = s;
    if (perfRef.current.active && s === "idle") return;
    setStateRaw(s);
  }, []);
  // The message of the voice that failed last (for the text being spoken).
  const failedRef = useRef<string | null>(null);
  const [progress, setProgress] = useState<NarrationProgress | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  // Resolves once the saved engine/voice preferences are applied. speak()
  // waits for it: speaking earlier would use the default (browser) engine
  // even when the user chose Mithi.
  const prefsReadyRef = useRef<{ promise: Promise<void>; resolve: () => void } | null>(null);
  if (!prefsReadyRef.current) {
    let resolve: () => void = () => undefined;
    const promise = new Promise<void>((r) => (resolve = r));
    prefsReadyRef.current = { promise, resolve };
  }
  const [voices, setVoices] = useState<VoiceInfo[]>([]);
  const [selectedVoice, setSelectedVoice] = useState<string | null>(null);
  const [rate, setRate] = useState(1);
  const [pitch, setPitchState] = useState(1);
  const [volume, setVolumeState] = useState(1);
  const [lang, setLangState] = useState<NarrationLang>("en");

  const [engine, setEngineState] = useState<TtsEngine>("browser");
  const [mithiStatus, setMithiStatus] = useState<MithiStatus | null>(null);
  const [mithiStatusError, setMithiStatusError] = useState<string | null>(null);
  const [installing, setInstalling] = useState(false);
  const [mithiVoice, setMithiVoiceState] = useState<string>("charvi");
  const [missingVoice, setMissingVoice] = useState<string | null>(null);
  const [mithiLanguage, setMithiLanguageState] = useState<NarrationLang>("hi");
  const [genderFilter, setGenderFilterState] = useState<GenderFilter>("all");
  const [previewing, setPreviewing] = useState(false);
  const [previewError, setPreviewError] = useState<string | null>(null);

  const browserRef = useRef<SpeechSynthesisNarrator | null>(null);
  const mithiRef = useRef<MithiNarrator | null>(null);
  const engineRef = useRef<TtsEngine>("browser");
  // Pronunciation dictionary: applied to every engine at the single speak()
  // entry point, so OCR, Gemini-written narration, recaps and region reads all
  // follow it. Page text itself is never changed.
  const pronRef = useRef<VoiceEntry[]>([]);
  // Automatic character names per voice (backend name_pronunciation.py /
  // book_names.py): Devanagari for the Hindi voice, English-letter respellings
  // for the English voice. The user's own entries always override them.
  const autoPronRef = useRef<PronEntry[]>([]);
  const autoPronEnRef = useRef<PronEntry[]>([]);
  const pronBookRef = useRef<string | null | undefined>(undefined);
  // Mithi character voices (per book) + the exact request context Mithi uses,
  // so the next part can be synthesized while the current one plays.
  const [characterVoices, setCharacterVoicesState] = useState<{ enabled: boolean; map: Record<string, string> }>({ enabled: false, map: {} });
  const castRef = useRef<{ book: string | null; enabled: boolean; map: Record<string, string> }>({ book: null, enabled: false, map: {} });
  const pageCtxRef = useRef<{ mangaId: string | null; page: number | null }>({ mangaId: null, page: null });
  const mithiVoiceRef = useRef("charvi");
  const langRef = useRef<NarrationLang>("en");
  /** Entries applied to spoken text for the CURRENT voice: its automatic names
   *  first, then the user's entries that suit this voice, so the user wins. */
  const effectivePron = useCallback(
    (): PronEntry[] => entriesForVoice(langRef.current, { hi: autoPronRef.current, en: autoPronEnRef.current }, pronRef.current),
    [],
  );
  const previewAudioRef = useRef<HTMLAudioElement | null>(null);

  const clearError = useCallback(() => setError(null), []);
  const clearNotice = useCallback(() => setNotice(null), []);
  const speakSeqRef = useRef(0);
  // How far the text being spoken was heard; `part` is the script part it is in.
  const heardRef = useRef<{ text: HeardText; part: number; tell: (offset: number) => void } | null>(null);
  const onHeard = (letters: number) => {
    const h = heardRef.current;
    const offset = h?.text.at(h.part, letters);
    if (h && offset) h.tell(offset);
  };

  const refreshMithiStatus = useCallback(async (): Promise<MithiStatus | null> => {
    try {
      const status = await getMithiStatus();
      setMithiStatus(status);
      setMithiStatusError(null);
      return status;
    } catch (e) {
      setMithiStatusError(String(e));
      return null;
    }
  }, []);

  // Browser narrator
  useEffect(() => {
    const n = new SpeechSynthesisNarrator({
      onStateChange: (s) => {
        if (engineRef.current === "browser") setState(s);
      },
      onProgress: (p) => {
        if (engineRef.current === "browser") setProgress(p);
      },
      onError: (message) => {
        if (engineRef.current !== "browser") return;
        failedRef.current = message;
        setError(message);
      },
      onNotice: (message) => {
        if (engineRef.current === "browser") setNotice(message);
      },
      onHeard: (n) => { if (engineRef.current === "browser") onHeard(n); },
    });
    // A page opened directly chooses its language before this voice exists
    // (26 Dec: Hindi text was then given to the English voice, in every reader).
    n.setLang(langRef.current);
    browserRef.current = n;
    setSupported(n.isSupported());
    const refresh = () => setVoices(n.getVoices());
    refresh();
    const synth = typeof window !== "undefined" ? window.speechSynthesis : undefined;
    synth?.addEventListener("voiceschanged", refresh);
    const t = setTimeout(refresh, 300);
    return () => {
      clearTimeout(t);
      synth?.removeEventListener("voiceschanged", refresh);
      n.dispose();
    };
  }, []);

  // Mithi narrator (created once; parameters updated below)
  useEffect(() => {
    const m = new MithiNarrator({
      onStateChange: (s) => {
        if (engineRef.current === "mithi") setState(s);
      },
      onProgress: (p) => {
        if (engineRef.current === "mithi") setProgress(p);
      },
      onError: (message) => {
        if (engineRef.current !== "mithi") return;
        failedRef.current = message;
        setError(message);
      },
      onHeard: (n) => { if (engineRef.current === "mithi") onHeard(n); },
    });
    mithiRef.current = m;
    return () => m.stop();
  }, []);

  // Load persisted preferences once.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const s = await getSettings();
        if (cancelled) return;
        const storedEngine: TtsEngine = s.tts_engine === "mithi" ? "mithi" : "browser";
        const storedLang: NarrationLang = s.mithi_language === "en" ? "en" : "hi";
        const storedVoice = MITHI_VOICES.some((v) => v.id === s.mithi_voice)
          ? s.mithi_voice
          : "charvi";
        if (s.mithi_voice && storedVoice !== s.mithi_voice) setMissingVoice(String(s.mithi_voice));
        const filter: GenderFilter =
          s.mithi_gender_filter === "male" || s.mithi_gender_filter === "female"
            ? s.mithi_gender_filter
            : "all";
        setEngineState(storedEngine);
        engineRef.current = storedEngine;
        setMithiLanguageState(storedLang);
        setMithiVoiceState(storedVoice);
        setGenderFilterState(filter);
        mithiRef.current?.setVoice(storedVoice);
        mithiRef.current?.setLang(storedEngine === "mithi" ? storedLang : langRef.current);
        if (storedEngine === "mithi") { langRef.current = storedLang; setLangState(storedLang); }
        if (typeof s.narration_rate === "number") {
          setRate(s.narration_rate);
          browserRef.current?.setRate(s.narration_rate);
          mithiRef.current?.setRate(s.narration_rate);
        }
        const extra = s as unknown as { narration_pitch?: number; narration_volume?: number };
        if (typeof extra.narration_pitch === "number") {
          setPitchState(extra.narration_pitch);
          browserRef.current?.setPitch(extra.narration_pitch);
        }
        if (typeof extra.narration_volume === "number") {
          setVolumeState(extra.narration_volume);
          browserRef.current?.setVolume(extra.narration_volume);
          mithiRef.current?.setVolume(extra.narration_volume);
        }
      } catch {
        /* settings are best-effort; defaults stay honest */
      } finally {
        prefsReadyRef.current?.resolve();
      }
      void refreshMithiStatus();
    })();
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [refreshMithiStatus]);

  // Poll while a download is running so the UI shows real progress.
  useEffect(() => {
    if (mithiStatus?.install?.state !== "downloading" && !installing) return;
    const timer = setInterval(() => {
      void refreshMithiStatus().then((s) => {
        if (s && s.install.state !== "downloading") setInstalling(false);
      });
    }, 2000);
    return () => clearInterval(timer);
  }, [mithiStatus?.install?.state, installing, refreshMithiStatus]);

  const applyLang = useCallback((l: NarrationLang) => {
    langRef.current = l;
    setLangState(l);
    browserRef.current?.setLang(l);
    mithiRef.current?.setLang(l);
  }, []);

  const setVoiceByName = useCallback((name: string | null) => {
    setSelectedVoice(name);
    browserRef.current?.setVoiceByName(name);
  }, []);

  const setRateCb = useCallback((r: number) => {
    setRate(r);
    browserRef.current?.setRate(r);
    mithiRef.current?.setRate(r);
    void setSetting("narration_rate", r).catch(() => undefined);
  }, []);

  const setPitchCb = useCallback((p: number) => {
    setPitchState(p);
    browserRef.current?.setPitch(p);
    void setSetting("narration_pitch", p).catch(() => undefined);
  }, []);

  const setVolumeCb = useCallback((v: number) => {
    setVolumeState(v);
    browserRef.current?.setVolume(v);
    mithiRef.current?.setVolume(v);
    void setSetting("narration_volume", v).catch(() => undefined);
  }, []);

  const setEngine = useCallback(
    async (next: TtsEngine) => {
      if (next === engineRef.current) return;
      browserRef.current?.stop();
      mithiRef.current?.stop();
      setState("idle");
      setProgress(null);
      setError(null);
      engineRef.current = next;
      setEngineState(next);
      if (next === "mithi") {
        mithiRef.current?.setVoice(mithiVoice);
        applyLang(mithiLanguage);
        void refreshMithiStatus();
      }
      try {
        await setSetting("tts_engine", next);
      } catch (e) {
        setError(`Could not save the narration engine: ${String(e)}`);
      }
    },
    [applyLang, mithiLanguage, mithiVoice, refreshMithiStatus],
  );

  const setMithiVoice = useCallback(async (voice: string) => {
    if (!MITHI_VOICES.some((v) => v.id === voice)) return;
    setMissingVoice(null);
    setMithiVoiceState(voice);
    mithiRef.current?.setVoice(voice);
    try {
      await setSetting("mithi_voice", voice);
    } catch (e) {
      setError(`Could not save the Mithi voice: ${String(e)}`);
    }
  }, []);

  const setMithiLanguage = useCallback(
    async (l: NarrationLang) => {
      setMithiLanguageState(l);
      if (engineRef.current === "mithi") applyLang(l);
      try {
        await setSetting("mithi_language", l);
      } catch (e) {
        setError(`Could not save the Mithi language: ${String(e)}`);
      }
    },
    [applyLang],
  );

  const setGenderFilter = useCallback(async (filter: GenderFilter) => {
    setGenderFilterState(filter);
    try {
      await setSetting("mithi_gender_filter", filter);
    } catch {
      /* filter is a UI preference; not critical */
    }
  }, []);

  const installMithi = useCallback(
    async (reset = false) => {
      setInstalling(true);
      setError(null);
      try {
        const status = await installMithiModel(reset);
        setMithiStatus(status);
        if (status.install.state !== "downloading") setInstalling(false);
      } catch (e) {
        setInstalling(false);
        setError(`Mithi download could not start: ${String(e)}`);
      }
    },
    [],
  );

  const stopPreview = useCallback(() => {
    if (previewAudioRef.current) {
      try {
        previewAudioRef.current.pause();
        previewAudioRef.current.src = "";
      } catch {
        /* ignore */
      }
      previewAudioRef.current = null;
    }
    setPreviewing(false);
  }, []);

  const previewVoice = useCallback(
    async (voice?: string, previewLang?: NarrationLang) => {
      stopPreview();
      setPreviewError(null);
      const v = voice ?? mithiVoice;
      const l = previewLang ?? mithiLanguage;
      if (l !== "hi" && l !== "en") {
        setPreviewError("The Mithi local voice speaks only Hindi and English.");
        return;
      }
      setPreviewing(true);
      try {
        const audioInfo = await previewMithi({ language: l, voice: v });
        const audio = new Audio(absoluteApiUrl(audioInfo.audio_url));
        previewAudioRef.current = audio;
        audio.addEventListener("ended", () => {
          setPreviewing(false);
          previewAudioRef.current = null;
        });
        audio.addEventListener("error", () => {
          setPreviewError("The preview audio could not be played by this browser.");
          setPreviewing(false);
        });
        await audio.play();
      } catch (e) {
        setPreviewing(false);
        setPreviewError(`Voice preview failed: ${String(e)}`);
      }
    },
    [mithiLanguage, mithiVoice, stopPreview],
  );

  const loadPronunciations = useCallback(async (mangaId: string | null) => {
    pronBookRef.current = mangaId;
    try {
      const list = await listPronunciations(mangaId);
      if (pronBookRef.current === mangaId) pronRef.current = list;
    } catch {
      // Dictionary unavailable: speak the text unchanged (never block narration).
    }
    if (pronBookRef.current === mangaId) { autoPronRef.current = []; autoPronEnRef.current = []; }
    if (!mangaId) return;
    try {
      const [hi, en] = await Promise.all([autoPronunciations(mangaId, "hi"), autoPronunciations(mangaId, "en")]);
      if (pronBookRef.current === mangaId) { autoPronRef.current = hi.entries; autoPronEnRef.current = en.entries; }
    } catch {
      /* no automatic names: user entries only */
    }
  }, []);

  const setBookPronunciations = useCallback(async (bookId: string | null) => {
    const scope = bookId ? `book:${bookId}` : null;
    pronBookRef.current = scope;
    autoPronRef.current = [];
    autoPronEnRef.current = [];
    try {
      const global = await listPronunciations(null);
      if (!bookId) {
        if (pronBookRef.current === scope) pronRef.current = global;
        return;
      }
      const b = await getBookPronunciations(bookId);
      if (pronBookRef.current !== scope) return;
      // Later entries win in applyPronunciations: global < book's own.
      pronRef.current = [...global, ...b.user.map((e) => ({ term: e.term, say_as: e.say_as, voice: e.voice ?? null, context: e.context ?? null }))];
      autoPronRef.current = b.auto.map((e) => ({ term: e.term, say_as: e.say_as }));
      autoPronEnRef.current = (b.auto_en ?? []).map((e) => ({ term: e.term, say_as: e.say_as }));
    } catch {
      /* names unavailable: the text is spoken unchanged */
    }
  }, []);

  const setMagicPronunciations = useCallback(async (sessionId: string | null) => {
    if (!sessionId) return loadPronunciations(null);
    const scope = `magic:${sessionId}`;
    const fresh = pronBookRef.current !== scope;
    pronBookRef.current = scope;
    if (fresh) { autoPronRef.current = []; autoPronEnRef.current = []; }
    try {
      const [global, hi, en] = await Promise.all([
        listPronunciations(null), getMagicAutoNames(sessionId, "hi"), getMagicAutoNames(sessionId, "en"),
      ]);
      if (pronBookRef.current !== scope) return;
      pronRef.current = global;
      autoPronRef.current = hi;
      autoPronEnRef.current = en;
    } catch {
      /* names unavailable: the text is spoken unchanged (never blocks narration) */
    }
  }, [loadPronunciations]);

  const refreshPronunciations = useCallback(() => {
    const cur = pronBookRef.current;
    if (cur?.startsWith("book:")) return setBookPronunciations(cur.slice(5));
    if (cur?.startsWith("magic:")) return setMagicPronunciations(cur.slice(6));
    return loadPronunciations(cur ?? null);
  }, [loadPronunciations, setBookPronunciations, setMagicPronunciations]);

  useEffect(() => {
    // Only if no page has chosen yet: a child's effect (a book or manga opened
    // straight from its URL) runs before this one and must not be wiped.
    if (pronBookRef.current === undefined) void loadPronunciations(null);
  }, [loadPronunciations]);

  const loadCharacterVoices = useCallback(async (mangaId: string | null) => {
    castRef.current = { book: mangaId, enabled: false, map: {} };
    setCharacterVoicesState({ enabled: false, map: {} });
    if (!mangaId) return;
    try {
      const doc = await getUserData(mangaId);
      const cv = (doc as { character_voices?: { enabled?: boolean; map?: Record<string, string> } }).character_voices;
      if (castRef.current.book !== mangaId || !cv) return;
      const next = { enabled: !!cv.enabled, map: cv.map ?? {} };
      castRef.current = { book: mangaId, ...next };
      setCharacterVoicesState(next);
    } catch {
      /* off by default: Mithi keeps its single voice */
    }
  }, []);

  const setCharacterVoices = useCallback(async (enabled: boolean, map: Record<string, string>) => {
    const book = castRef.current.book;
    if (!book) return;
    castRef.current = { book, enabled, map };
    setCharacterVoicesState({ enabled, map });
    try {
      await putCharacterVoices(book, enabled, map);
    } catch (e) {
      setError(`Could not save character voices: ${String(e)}`);
    }
  }, []);

  const setNarrationPage = useCallback((mangaId: string | null, pageNumber: number | null) => {
    mithiRef.current?.setPageContext(mangaId, pageNumber);
    pageCtxRef.current = { mangaId, page: pageNumber };
    if (mangaId !== pronBookRef.current) void loadPronunciations(mangaId);
    if (mangaId !== castRef.current.book) void loadCharacterVoices(mangaId);
  }, [loadPronunciations, loadCharacterVoices]);

  const spokenText = useCallback((text: string) => prepareSpeech(text, langRef.current, effectivePron()), []);

  const baseRef = useRef({ rate: 1, pitch: 1, volume: 1 });
  baseRef.current = { rate, pitch, volume };
  mithiVoiceRef.current = mithiVoice;
  langRef.current = lang;

  const performScript = useCallback(async (parts: ScriptPart[], style: string | null | undefined) => {
    const n = browserRef.current;
    if (!n) return;
    const run = ++perfRef.current.run;
    perfRef.current.active = true;
    perfRef.current.paused = false;
    const base = { ...baseRef.current };
    const v = n.effectiveVoice();
    const steps = planDelivery(parts, {
      baseRate: base.rate, basePitch: base.pitch, baseVolume: base.volume, pitchSupported: true, style,
      subtle: v ? voiceTier(v) === "natural" : false,
    });
    const alive = () => perfRef.current.run === run;
    let completed = false;
    try {
      for (const [k, step] of steps.entries()) {
        if (!alive()) return;
        // Natural pause between parts; honours Pause and Stop.
        let waited = 0;
        while (alive() && (waited < step.pauseMs || perfRef.current.paused)) {
          await new Promise((r) => setTimeout(r, 40));
          if (!perfRef.current.paused) waited += 40;
        }
        if (!alive()) return;
        n.setRate(step.rate);
        n.setPitch(step.pitch);
        n.setVolume(step.volume);
        if (heardRef.current) heardRef.current.part = k;
        await n.speak(prepareSpeech(step.text, langRef.current, effectivePron()));
        if (!alive()) return;
        if (lastRawRef.current !== "idle") return; // error or external stop: never skip ahead
      }
      completed = true;
    } finally {
      n.setRate(base.rate);
      n.setPitch(base.pitch);
      n.setVolume(base.volume);
      if (alive()) {
        perfRef.current.active = false;
        setStateRaw(completed ? "idle" : lastRawRef.current === "idle" ? "stopped" : lastRawRef.current);
      }
    }
  }, []);

  // Mithi character voices: each part is synthesized with the cast voice and
  // played in order. The NEXT part is requested while the current one plays
  // (Mithi caches by text+voice), so speaker changes have little or no gap.
  // Pauses/stop/errors behave exactly like the browser performance.
  const upcomingRef = useRef<UpcomingText[]>([]);
  const lineRef = useRef(0);
  const linesAfterRef = useRef<(i: number) => NextText[]>(() => []);
  /** The parts a text is spoken in: one, or one per line with its character's voice. */
  const voiced = (u: UpcomingText): NextText[] => {
    const at = { mangaId: u.mangaId ?? null, pageNumber: u.pageNumber ?? null };
    const say = (t: string) => prepareSpeech(t, langRef.current, effectivePron());
    const cast = castRef.current.enabled && u.script && u.script.filter((p) => p.text?.trim()).length > 1 && speakersIn(u.script).length > 0;
    return cast ? castParts(u.script!, mithiVoiceRef.current, castRef.current.map).map((l) => ({ ...at, text: say(l.text), voice: l.voice }))
      : [{ ...at, text: say(u.text), voice: mithiVoiceRef.current }];
  };
  const performMithi = useCallback(async (parts: ScriptPart[], style: string | null | undefined) => {
    const m = mithiRef.current;
    if (!m) return;
    const run = ++perfRef.current.run;
    perfRef.current.active = true;
    perfRef.current.paused = false;
    const narrator = mithiVoiceRef.current;
    const lines = castParts(parts, narrator, castRef.current.map);
    const steps = planDelivery(parts, {
      baseRate: 1, basePitch: 1, baseVolume: 1, pitchSupported: false, style,
    });
    const ctx = { ...pageCtxRef.current };
    const alive = () => perfRef.current.run === run;
    // The next line is prepared through the narrator's own plan (the same
    // sentence parts speak() will ask for, in that line's voice). A whole-line
    // request here never matched those parts: generated, never played, and it
    // held the one voice slot while the current line waited (audit 2026-12-14).
    // All the page's lines, then the pages after it (24 Dec: one line before).
    linesAfterRef.current = (i: number) => lines.slice(i + 1).map((l) => ({
      text: prepareSpeech(l.text, langRef.current, effectivePron()), mangaId: ctx.mangaId, pageNumber: ctx.page, voice: l.voice }));
    const prefetch = (i: number) => { lineRef.current = i; m.prefetch([...linesAfterRef.current(i), ...upcomingRef.current.flatMap(voiced)]); };
    let completed = false;
    try {
      for (let i = 0; i < lines.length; i++) {
        if (!alive()) return;
        let waited = 0;
        const pauseMs = steps[i]?.pauseMs ?? 0;
        while (alive() && (waited < pauseMs || perfRef.current.paused)) {
          await new Promise((r) => setTimeout(r, 40));
          if (!perfRef.current.paused) waited += 40;
        }
        if (!alive()) return;
        m.setVoice(lines[i].voice);
        if (heardRef.current) heardRef.current.part = i;
        const playing = m.speak(prepareSpeech(lines[i].text, langRef.current, effectivePron()));
        prefetch(i);
        await playing;
        if (!alive()) return;
        if (lastRawRef.current !== "idle") return; // error or external stop: never skip ahead
      }
      completed = true;
    } finally {
      if (alive()) linesAfterRef.current = () => [];
      m.setVoice(mithiVoiceRef.current);
      if (alive()) {
        perfRef.current.active = false;
        setStateRaw(completed ? "idle" : lastRawRef.current === "idle" ? "stopped" : lastRawRef.current);
      }
    }
  }, []);

  const speakNow = useCallback(async (text: string, script: ScriptPart[] | null, style: string | null | undefined, tell?: (offset: number) => void): Promise<void> => {
    setError(null);
    setNotice(null);
    markPlayRequested(engineRef.current);
    // Any new speech cancels a running performance.
    perfRef.current.run += 1;
    perfRef.current.active = false;
    perfRef.current.paused = false;
    // Never hand a voice a script it cannot say: it would be silent or say nonsense.
    const misfit = voiceMisfit(text, langRef.current);
    if (misfit) {
      browserRef.current?.stop();
      mithiRef.current?.stop();
      failedRef.current = misfit;
      setError(misfit);
      throw new Error(misfit);
    }
    const left = withoutUnsayable(applyPronunciations(text, effectivePron()), langRef.current).left;
    if (left.length) setNotice(`Not spoken, because this voice cannot say it: ${[...new Set(left)].join(", ")}. A spelling can be added under Voice & pronunciation.`);
    const listen = (performed: boolean) => {
      heardRef.current = tell ? { text: new HeardText(text, performed ? script : null, (t) => prepareSpeech(t, langRef.current, effectivePron())), part: 0, tell } : null;
    };
    listen(true);
    if (engineRef.current === "browser" && script && script.filter((p) => p.text?.trim()).length > 1) {
      return performScript(script, style);
    }
    if (
      engineRef.current === "mithi" && castRef.current.enabled && script &&
      script.filter((p) => p.text?.trim()).length > 1 && speakersIn(script).length > 0
    ) {
      return performMithi(script, style);
    }
    listen(false);
    const said = prepareSpeech(text, langRef.current, effectivePron());
    if (engineRef.current === "mithi") {
      return mithiRef.current?.speak(said) ?? Promise.resolve();
    }
    return browserRef.current?.speak(said) ?? Promise.resolve();
  }, [performScript, performMithi]);

  /** Speaks a text and says how that ended (lib/narrationFlow). Never throws:
   *  a voice that failed is an outcome like the others, with its reason. */
  const speak = useCallback(async (whole: string, parts?: ScriptPart[] | null, style?: string | null, place?: SpeakFrom): Promise<Spoken> => {
    const seq = ++speakSeqRef.current;
    heardRef.current = null;
    const from = Math.max(0, place?.from ?? 0);
    const { text, script } = restOf(whole, parts, from);
    const tell = place?.heard;
    const current = () => seq === speakSeqRef.current;
    // Never pick an engine before the saved choice is known (max 3 s).
    await Promise.race([prefsReadyRef.current?.promise, new Promise((r) => setTimeout(r, 3000))]);
    if (!current()) return { how: "interrupted" }; // stopped or superseded meanwhile
    failedRef.current = null;
    let thrown: string | null = null;
    try {
      await speakNow(text, script, style, tell && ((n) => { if (current()) tell(from + n); }));
    } catch (e) {
      thrown = e instanceof Error ? e.message : String(e);
    }
    const said = prepareSpeech(text, langRef.current, effectivePron());
    return howItEnded({ speakable: hasSpeakableContent(speakableText(said)), current: current(), state: lastRawRef.current,
      error: thrown ?? failedRef.current });
  }, [speakNow]);

  const pause = useCallback(() => {
    if (perfRef.current.active) {
      perfRef.current.paused = true;
      setStateRaw("paused"); // also covers a pause between two parts
    }
    if (engineRef.current === "mithi") mithiRef.current?.pause();
    else browserRef.current?.pause();
  }, []);

  const resume = useCallback(() => {
    if (perfRef.current.active) {
      perfRef.current.paused = false;
      setStateRaw("playing");
    }
    if (engineRef.current === "mithi") mithiRef.current?.resume();
    else browserRef.current?.resume();
  }, []);

  const prefetch = useCallback((next: UpcomingText[]) => {
    upcomingRef.current = next.filter((x) => x.text?.trim() && !voiceMisfit(x.text, langRef.current));
    if (engineRef.current !== "mithi") return;
    const own = perfRef.current.active ? linesAfterRef.current(lineRef.current) : [];
    mithiRef.current?.prefetch([...own, ...upcomingRef.current.flatMap(voiced)]);
  }, []);

  const voiceSeconds = useCallback((text: string | null | undefined, mangaId: string | null = null, pageNumber: number | null = null): number => {
    if (!text?.trim()) return 0;
    if (engineRef.current !== "mithi" || !mithiRef.current) return speechSeconds(text) / Math.max(0.1, baseRef.current.rate);
    return mithiRef.current.secondsOf(prepareSpeech(text, langRef.current, effectivePron()), mangaId, pageNumber);
  }, []);

  const voiceBuffer = useCallback((): VoiceBuffer => {
    if (engineRef.current === "mithi") return mithiRef.current?.buffer() ?? NO_VOICE;
    // A browser voice speaks from the text at once; its length is an estimate.
    const l = upcomingRef.current;
    return { ...NO_VOICE, estimated: true, ready: l.length, playable: Math.round(l.reduce((s, x) => s + voiceSeconds(x.text), 0)) };
  }, [voiceSeconds]);

  const prepareOpening = useCallback((text: string, mangaId: string | null, pageNumber: number | null) => {
    if (engineRef.current !== "mithi" || !text?.trim() || voiceMisfit(text, langRef.current) || castRef.current.enabled || perfRef.current.active) return;
    mithiRef.current?.prepareOpening(prepareSpeech(text, langRef.current, effectivePron()), mangaId, pageNumber);
  }, []);

  // A page that finished speaking starts the "gap to next page" measurement.
  const prevStateRef = useRef<NarrationState>("idle");
  useEffect(() => {
    if (prevStateRef.current === "playing" && state === "idle") markPageEnded();
    else if (state === "stopped") cancelPageGap();
    prevStateRef.current = state;
  }, [state]);

  // Load Mithi ahead of the first Play (model + language front end), so the
  // first page does not pay the start-up cost. Once per language.
  const warmedRef = useRef<Set<string>>(new Set());
  useEffect(() => {
    if (engine !== "mithi" || !mithiStatus?.available) return;
    const l = mithiLanguage;
    if (warmedRef.current.has(l)) return;
    warmedRef.current.add(l);
    void fetch(absoluteApiUrl(`/api/tts/mithi/warmup?lang=${encodeURIComponent(l)}`), { method: "POST" })
      .catch(() => warmedRef.current.delete(l));
  }, [engine, mithiStatus?.available, mithiLanguage]);

  const stop = useCallback(() => {
    speakSeqRef.current += 1;
    heardRef.current = null;
    const wasPerforming = perfRef.current.active;
    perfRef.current.run += 1;
    perfRef.current.active = false;
    perfRef.current.paused = false;
    if (engineRef.current === "mithi") mithiRef.current?.stop();
    else browserRef.current?.stop();
    if (wasPerforming) setStateRaw("stopped");
  }, []);

  useEffect(() => () => stopPreview(), [stopPreview]);

  // Mithi speed is real browser time-stretch with pitch preserved (the model
  // itself has no speed input); browser voices use the speech rate.
  const speedSupported = true;
  const speedNote =
    engine === "browser"
      ? "Browser speech rate."
      : "Playback speed with pitch preserved (0.5×–2×). The Mithi model itself has no speed input.";
  const pitchSupported = engine === "browser";

  return (
    <NarrationContext.Provider
      value={{
        supported,
        state,
        progress,
        error,
        clearError,
        notice,
        clearNotice,
        prefetch,
        voiceBuffer,
        voiceSeconds,
        prepareOpening,
        voices,
        selectedVoice,
        setSelectedVoice: setVoiceByName,
        rate,
        setRate: setRateCb,
        pitch,
        setPitch: setPitchCb,
        pitchSupported,
        volume,
        setVolume: setVolumeCb,
        lang,
        setLang: applyLang,
        engine,
        setEngine,
        mithiStatus,
        mithiStatusError,
        refreshMithiStatus,
        installMithi,
        installing,
        mithiVoices: mithiStatus?.voices?.length ? mithiStatus.voices : MITHI_VOICES,
        mithiVoice,
        missingVoice,
        setMithiVoice,
        mithiLanguage,
        setMithiLanguage,
        genderFilter,
        setGenderFilter,
        speedSupported,
        speedNote,
        previewing,
        previewError,
        previewVoice,
        stopPreview,
        setNarrationPage,
        setBookPronunciations,
        setMagicPronunciations,
        refreshPronunciations,
        spokenText,
        speak,
        characterVoices,
        setCharacterVoices,
        pause,
        resume,
        stop,
      }}
    >
      {children}
    </NarrationContext.Provider>
  );
}

export function useNarration() {
  const ctx = useContext(NarrationContext);
  if (!ctx) throw new Error("useNarration must be used within NarrationProvider");
  return ctx;
}
