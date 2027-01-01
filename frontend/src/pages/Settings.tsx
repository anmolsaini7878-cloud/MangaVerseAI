// Settings page — general, reading, OCR, narration, AI provider, privacy,
// storage and diagnostics. Loads settings independently from storage info so a
// storage failure never blanks the page.
import { keepFocus } from "../lib/keepFocus";
import { cloneElement, isValidElement, useId } from "react";
import { PageHeader } from "../components/ui/PageHeader";
import { PanelLoader } from "../components/ui/Brand";
import { ZOOM_CHOSEN_KEY } from "../lib/readerDefaults";
import { QuotaNotice } from "../components/GeminiQuotaWarning";
import { quotaView } from "../lib/geminiQuota";
import { useGeminiStatus, useNow } from "../lib/useGeminiStatus";
import { lastAnswerText, modelState, originText, seconds, type ModelTone } from "../lib/modelStatus";
import { inTrouble, isNewGeminiModel, newModelBadges, offeredNewModels } from "../lib/newGeminiModels";
import { readAutoAdvance, writeAutoAdvance } from "../lib/autoAdvance";
import { GeminiTestCard } from "../components/GeminiTestCard";
import { ONBOARDING_EVENT } from "../components/OnboardingWizard";
import { APP_LANGUAGES, isAppLanguage, LANGUAGE_INFO } from "../lib/languages";
import { useLanguage } from "../contexts/LanguageContext";
import { PartsPanel } from "../components/PartsPanel";
import { UpdatesPanel } from "../components/UpdatesPanel";
import { installedLine, settingsOcrOptions, settingsOcrValue } from "../lib/ocrLanguages";
import DevicesPanel from "../components/DevicesPanel";
import BackupPanel from "../components/BackupPanel";
import FullBackupPanel from "../components/FullBackupPanel";
import PronunciationDictionary from "../components/PronunciationDictionary";
import ExtensionPairingPanel from "../components/ExtensionPairingPanel";
import ApiUsagePanel from "../components/ApiUsagePanel";
import GrokPanel from "../components/GrokPanel";
import TtsProvidersPanel from "../components/TtsProvidersPanel";
import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "../router";
import {
  getSettings,
  setSetting,
  getStorageInfo,
  getAiStatus,
  getMithiStatus,
  getOcrLanguages,
  getOcrModels,
  installMithiModel,
  listLibrary,
  saveGeminiKey,
  removeGeminiKey,
  testGeminiConnection,
  testGeminiVision,
  verifyGeminiModel,
  type GeminiTestResult,
  Settings,
  StorageInfo,
  AiStatus,
  MithiStatus,
  getSystemCapacity,
  type SystemCapacity,
} from "../services/apiClient";
import { MITHI_VOICES } from "../contexts/NarrationContext";
import { useToast } from "../components/ui/Toast";

function formatBytes(n: number): string {
  if (!n) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  let i = 0;
  let v = n;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(1)} ${units[i]}`;
}

function Section({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  return (
    <section id={sectionId(title)} className="mv-panel mb-6 scroll-mt-24 p-5 sm:p-6">
      <h2 className="mv-display text-2xl text-white">{title}</h2>
      {description && <p className="mt-1 text-xs text-ink-400">{description}</p>}
      <div className="mt-4 space-y-4">{children}</div>
    </section>
  );
}

function Field({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  // The label belongs to its control (screen readers, and a click on the text).
  const id = useId();
  const control = isValidElement<{ id?: string; "aria-describedby"?: string }>(children) && (children.type === "select" || children.type === "input");
  return (
    <div>
      <label htmlFor={control ? id : undefined} className="mb-1.5 block text-sm font-medium text-ink-200">{label}</label>
      {control ? cloneElement(children, { id, "aria-describedby": hint ? `${id}-hint` : undefined }) : children}
      {hint && <p id={`${id}-hint`} className="mt-1.5 text-xs text-ink-500">{hint}</p>}
    </div>
  );
}

const inputCls =
  "mv-input w-full";
const selectCls = inputCls;

const TONE: Record<ModelTone, string> = { good: "text-green-300", warn: "text-kin-300", bad: "text-red-300", none: "text-ink-500" };

/** Whole seconds since `on` became true. */
function useElapsed(on: boolean): number {
  const [s, setS] = useState(0);
  useEffect(() => {
    if (!on) return;
    setS(0);
    const t0 = Date.now();
    const t = window.setInterval(() => setS(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => window.clearInterval(t);
  }, [on]);
  return s;
}

/** A slider is saved when it is let go: mouse, touch, or the arrow keys (which
 *  were not saved at all before 22 Dec). */
function saveOnRelease(save: (value: number) => void) {
  const on = (e: { currentTarget: HTMLInputElement }) => save(Number(e.currentTarget.value));
  return {
    onMouseUp: on,
    onTouchEnd: on,
    onKeyUp: (e: React.KeyboardEvent<HTMLInputElement>) => { if (/^(Arrow|Page|Home|End)/.test(e.key)) on(e); },
  };
}

const sectionId = (title: string) => `set-${title.toLowerCase().replace(/[^a-z]+/g, "-")}`;
const INDEX: [string, string][] = [
  ["General", "General"],
  ["Reading Preferences", "Reading"],
  ["OCR Configuration", "Text recognition"],
  ["Narration and Voice", "Narration"],
  ["Voice Engines", "Voices"],
  ["Local Neural Voice (Mithi v2 Flash)", "Mithi voice"],
  ["AI Provider Configuration", "AI provider"],
  ["Privacy and External Image Consent", "Privacy"],
  ["Devices (phones and tablets)", "Devices"],
  ["API usage", "API usage"],
  ["Browser extension (capture chapters)", "Extension"],
  ["Backup and Restore", "Backup"],
  ["Getting started", "Getting started"],
  ["Storage and Data", "Storage"],
  ["About and Diagnostics", "About"],
];

function SettingsIndex() {
  return (
    <nav aria-label="Settings sections" className="max-lg:hidden">
      <ul className="sticky top-24 space-y-0.5 border-l border-[var(--mv-line-strong)]">
        {INDEX.map(([title, short]) => (
          <li key={title}>
            <button onClick={() => document.getElementById(sectionId(title))?.scrollIntoView({ block: "start" })}
              className="-ml-px block min-h-9 w-full border-l-2 border-transparent px-4 text-left text-sm text-ink-400 hover:border-shu-500 hover:text-white">{short}</button>
          </li>
        ))}
      </ul>
    </nav>
  );
}

export function SettingsPage() {
  const { toast } = useToast();
  const [settings, setSettings] = useState<Settings | null>(null);
  const [storage, setStorage] = useState<StorageInfo | null>(null);
  const [storageError, setStorageError] = useState<string | null>(null);
  const [aiStatus, setAiStatus] = useState<AiStatus | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [savingKey, setSavingKey] = useState<string | null>(null);

  // API key form state (never pre-filled from the backend)
  const [geminiKeyInput, setGeminiKeyInput] = useState("");
  const [showKey, setShowKey] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<GeminiTestResult | null>(null);
  const testingFor = useElapsed(testing);
  const [testOk, setTestOk] = useState<boolean | null>(null);
  const [visionTesting, setVisionTesting] = useState(false);
  const [visionResult, setVisionResult] = useState<string | null>(null);
  const [visionOk, setVisionOk] = useState<boolean | null>(null);
  // Read again after every test, key or model change (aiStatus is renewed then).
  const gemini = useGeminiStatus(useMemo(() => ({ aiStatus, testOk, visionOk }), [aiStatus, testOk, visionOk]), () => {
    // Over: a failed test's red text goes too.
    if (testOk === false) { setTestResult(null); setTestOk(null); }
    if (visionOk === false) { setVisionResult(null); setVisionOk(null); }
  });
  const geminiNow = useNow(gemini?.state === "exhausted");
  const [mangaIdForTest, setMangaIdForTest] = useState("");
  const [mangaForTest, setMangaForTest] = useState<{ manga_id: string; title: string }[]>([]);
  useEffect(() => { listLibrary().then(setMangaForTest, () => undefined); }, []);
  const [pageForTest, setPageForTest] = useState(1);
  const [verifyingModel, setVerifyingModel] = useState<string | null>(null);
  const [mithi, setMithi] = useState<MithiStatus | null>(null);
  const [mithiBusy, setMithiBusy] = useState(false);

  const GEMINI_MODELS = [
    { id: "gemini-3.6-flash", label: "gemini-3.6-flash (recommended)" },
    { id: "gemini-3.5-flash-lite", label: "gemini-3.5-flash-lite (lighter / faster)" },
    { id: "gemini-4-hydrogen", label: "gemini-4-hydrogen (optional)" },
    { id: "gemini-3.8-flash", label: "Gemini 3.8 Flash — gemini-3.8-flash (optional)" },
    ...offeredNewModels(settings?.supported_gemini_models),
  ];

  const refreshAiStatus = useCallback(async () => {
    try {
      setAiStatus(await getAiStatus());
    } catch {
      setAiStatus(null);
    }
  }, []);

  const loadMithi = useCallback(async () => {
    try {
      setMithi(await getMithiStatus());
    } catch {
      setMithi(null);
    }
  }, []);

  const startMithiInstall = useCallback(async () => {
    setMithiBusy(true);
    try {
      setMithi(await installMithiModel(false));
      toast({
        type: "success",
        title: "Download started",
        message: "Mithi model files are downloading into models/mithi-v2-flash.",
      });
    } catch (e) {
      toast({ type: "error", title: "Download failed", message: String(e) });
    } finally {
      setMithiBusy(false);
    }
  }, [toast]);

  useEffect(() => {
    void loadMithi();
  }, [loadMithi]);

  // OCR languages actually installed (Tesseract), so only those are offered.
  const [ocrInstalled, setOcrInstalled] = useState<string[]>([]);
  const [ocrUnusable, setOcrUnusable] = useState<string[]>([]);
  const [partsSeen, setPartsSeen] = useState(0);
  const partsChanged = useCallback(() => { setPartsSeen((n) => n + 1); void loadMithi(); }, [loadMithi]);
  useEffect(() => {
    let cancelled = false;
    getOcrLanguages()
      .then((r) => { if (!cancelled) setOcrInstalled(r.available || []); })
      .then(() => getOcrModels())
      .then((r) => { if (!cancelled) setOcrUnusable(r.unusable || []); })
      .catch(() => undefined);
    return () => { cancelled = true; };
  }, [partsSeen]);

  useEffect(() => {
    if (mithi?.install?.state !== "downloading") return;
    const t = setInterval(() => void loadMithi(), 2000);
    return () => clearInterval(t);
  }, [mithi?.install?.state, loadMithi]);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      // Settings first — essential.
      const s = await getSettings();
      setSettings(s);
    } catch (e) {
      setLoadError(String(e));
      toast({ type: "error", title: "Settings load failed", message: String(e) });
    } finally {
      setLoading(false);
    }
    // Optional: storage info.
    try {
      setStorage(await getStorageInfo());
      setStorageError(null);
    } catch (e) {
      setStorageError(String(e));
    }
    // Optional: AI status.
    await refreshAiStatus();
  }, [toast, refreshAiStatus]);

  useEffect(() => {
    load();
  }, [load]);

  const save = useCallback(
    async (key: keyof Settings, value: unknown) => {
      const back = keepFocus();
      setSavingKey(key);
      try {
        await setSetting(key, value);
        setSettings((prev) => (prev ? { ...prev, [key]: value } : prev));
        if (key === "consent_mode" || key === "gemini_model") await refreshAiStatus();
        toast({ type: "success", title: "Saved", message: `${String(key).replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase())} updated.` });
      } catch (e) {
        toast({ type: "error", title: "Save failed", message: String(e) });
      } finally {
        setSavingKey(null);
        back();
      }
    },
    [toast, refreshAiStatus],
  );

  // One language for answers and narration (30 Dec: the choice under Narration was
  // saved and used by nobody; the one under General only after a reload).
  const { language, setLanguage } = useLanguage();
  const chooseLanguage = (v: string) => { if (isAppLanguage(v)) { setLanguage(v); void save("response_language", v); } };

  const saveDirection = useCallback(async (v: string) => {
    await save("reading_direction", v);
    setSettings(await getSettings().catch(() => null) ?? settings);
  }, [save, settings]);

  // Auto / Manual is remembered by Story Mode and Books themselves; this is
  // the same choice (the old switch was saved in the settings and used by nobody).
  const [autoAdvance, setAutoAdvance] = useState(readAutoAdvance);

  const handleSaveKey = useCallback(async () => {
    const key = geminiKeyInput.trim();
    if (!key) {
      toast({ type: "warn", title: "No key entered", message: "Paste your Gemini API key first." });
      return;
    }
    setSavingKey("gemini_api_key");
    try {
      await saveGeminiKey(key);
      setGeminiKeyInput("");
      setShowKey(false);
      setTestResult(null);
      setTestOk(null);
      setVisionResult(null);
      setVisionOk(null);
      const s = await getSettings();
      setSettings(s);
      await refreshAiStatus();
      toast({ type: "success", title: "Key saved", message: "Stored with Windows DPAPI encryption." });
    } catch (e) {
      toast({ type: "error", title: "Could not save key", message: String(e) });
    } finally {
      setSavingKey(null);
    }
  }, [geminiKeyInput, toast, refreshAiStatus]);

  const handleRemoveKey = useCallback(async () => {
    if (!window.confirm("Remove the saved Gemini API key and clear cached AI analysis?")) return;
    setSavingKey("remove_key");
    try {
      await removeGeminiKey();
      const s = await getSettings();
      setSettings(s);
      await refreshAiStatus();
      setTestResult(null);
      setTestOk(null);
      setVisionResult(null);
      setVisionOk(null);
      toast({ type: "success", title: "Key removed", message: "Cached AI analysis cleared." });
    } catch (e) {
      toast({ type: "error", title: "Remove failed", message: String(e) });
    } finally {
      setSavingKey(null);
    }
  }, [toast, refreshAiStatus]);

  const handleTestConnection = useCallback(async () => {
    setTesting(true);
    setTestResult(null);
    setTestOk(null);
    try {
      const res = await testGeminiConnection();
      setTestOk(res.ok);
      setTestResult(res);
      toast({
        type: res.ok ? "success" : "error",
        title: res.ok ? "Connection verified" : res.title || "Connection failed",
        message: res.ok ? "Gemini answered with this key and model." : originText(res.origin, res.http) || res.error || res.status,
      });
      await refreshAiStatus();
    } catch (e) {
      setTestOk(false);
      setTestResult({ ok: false, status: "backend", title: "MangaVerse could not run the test", error: String(e) });
      toast({ type: "error", title: "Test failed", message: String(e) });
    } finally {
      setTesting(false);
    }
  }, [toast, refreshAiStatus]);

  const handleTestVision = useCallback(async () => {
    const mid = mangaIdForTest.trim();
    if (!mid) {
      toast({ type: "warn", title: "Choose a manga first", message: "One of its pages is sent to Gemini for the test." });
      return;
    }
    setVisionTesting(true);
    setVisionResult(null);
    setVisionOk(null);
    try {
      const res = await testGeminiVision(mid, pageForTest);
      setVisionOk(res.vision_verified);
      setVisionResult(
        res.vision_verified
          ? `Vision verified on page ${res.page_number} using ${res.model}.`
          : [res.title, originText(res.origin, res.http), res.error || "No vision result."].filter(Boolean).join(" — "),
      );
      toast({
        type: res.vision_verified ? "success" : "error",
        title: res.vision_verified ? "Vision verified" : "Vision test failed",
        message: res.vision_verified ? "Real page image analysed." : res.error || res.status,
      });
      await refreshAiStatus();
    } catch (e) {
      setVisionOk(false);
      setVisionResult(String(e));
      toast({ type: "error", title: "Vision test failed", message: String(e) });
    } finally {
      setVisionTesting(false);
    }
  }, [mangaIdForTest, pageForTest, toast, refreshAiStatus]);

  const handleVerifyModel = useCallback(
    async (model: string) => {
      if (!settings?.gemini_api_key_set) {
        toast({ type: "warn", title: "No key", message: "Save a Gemini API key first." });
        return;
      }
      setVerifyingModel(model);
      try {
        const res = await verifyGeminiModel(
          model,
          mangaIdForTest.trim() || null,
          pageForTest,
        );
        const s = await getSettings();
        setSettings(s);
        await refreshAiStatus();
        const ok = res.vision_verified || res.text_verified;
        toast({
          type: ok ? "success" : "error",
          title: res.vision_verified
            ? "Model vision-verified"
            : res.text_verified
              ? "Model text-verified"
              : res.temporary ? res.title || "Gemini gave no result now" : "Model unavailable",
          message: res.vision_verified
            ? res.vision_detail
            : res.text_verified
              ? isNewGeminiModel(model) ? res.vision_detail : "Text works, but image support is not confirmed (grant consent + provide a manga ID to test vision)."
              : res.error || res.status,
        });
      } catch (e) {
        toast({ type: "error", title: "Verification failed", message: String(e) });
      } finally {
        setVerifyingModel(null);
      }
    },
    [settings, mangaIdForTest, pageForTest, toast, refreshAiStatus],
  );

  if (loading) {
    return (
      <div className="flex min-h-[60vh] items-center justify-center">
        <div className="text-center">
          <PanelLoader label="Loading settings…" />
        </div>
      </div>
    );
  }

  if (!settings) {
    return (
      <div className="mx-auto max-w-3xl p-6">
        <div className="rounded-xl border border-red-500/30 bg-red-900/20 p-6 text-center">
          <h1 className="text-lg font-semibold text-red-300">Could not load settings</h1>
          <p className="mt-2 text-sm text-red-200/80">{loadError}</p>
          <button
            onClick={load}
            className="mt-4 rounded-lg bg-shu-600 px-4 py-2 text-sm font-medium text-white hover:bg-shu-500"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  const consentGranted = settings.consent_mode === "session" || settings.consent_mode === "persistent";

  return (
    <div className="mx-auto max-w-6xl">
      <PageHeader title="Settings" jp="設定" actions={<Link to="/library" className="mv-btn mv-btn-ghost mv-btn-sm">Back to Library</Link>}>
        Configure reading, narration, AI and privacy.
      </PageHeader>
      <div className="grid gap-8 lg:grid-cols-[13rem_minmax(0,1fr)]">
      <SettingsIndex />
      <div className="min-w-0">

      {/* 1. General */}
      <Section title="General" description="Interface language and reading direction.">
        <Field
          label="AI answer & narration language"
          hint="Language used for AI answers, scene explanations, translations and story narration. Independent of the manga's original language."
        >
          <select
            className={selectCls}
            value={language}
            onChange={(e) => chooseLanguage(e.target.value)}
            disabled={savingKey === "response_language"}
            data-testid="settings-language"
          >
            {APP_LANGUAGES.map((l) => (
              <option key={l} value={l}>{LANGUAGE_INFO[l].label}</option>
            ))}
          </select>
        </Field>
        <Field label="Interface language (not available yet)" hint="The screens are in English for now. Stories, answers and the tutorial follow the language chosen for them.">
          <select className={selectCls} value={settings.interface_language} disabled>
            <option value="en">English</option>
            <option value="hi">हिन्दी (Hindi)</option>
          </select>
        </Field>
        <Field label="Default reading direction" hint="Each book's direction is read from its own pages, and the one you choose in the Reader is always kept. This is used only for new imports whose pages do not show it.">
          <select
            className={selectCls}
            value={settings.reading_direction_chosen ? settings.reading_direction : "auto"}
            onChange={(e) => void saveDirection(e.target.value)}
            disabled={savingKey === "reading_direction"}
          >
            <option value="auto">Automatic (recommended)</option>
            <option value="ltr">Left-to-right</option>
            <option value="rtl">Right-to-left (manga)</option>
          </select>
        </Field>
      </Section>

      {/* 2. Reading preferences */}
      <Section title="Reading Preferences" description="How pages are displayed in the reader.">
        <Field label="Default view mode" hint="For a book opened for the first time. Recognised webtoons open in vertical scroll; after that each book keeps its own view.">
          <select
            className={selectCls}
            value={settings.reader_mode}
            onChange={(e) => save("reader_mode", e.target.value)}
            disabled={savingKey === "reader_mode"}
          >
            <option value="single">Single page</option>
            <option value="double">Double page</option>
            <option value="vertical">Vertical (webtoon)</option>
          </select>
        </Field>
        <Field label={`Default zoom — ${Math.round(settings.default_zoom * 100)}%`}>
          <input
            type="range"
            min={0.5}
            max={3}
            step={0.1}
            value={settings.default_zoom}
            onChange={(e) => setSettings({ ...settings, default_zoom: Number(e.target.value) })}
            {...saveOnRelease((v) => { try { localStorage.setItem(ZOOM_CHOSEN_KEY, "1"); } catch { /* storage switched off */ } void save("default_zoom", v); })}
            className="w-full accent-shu-500"
          />
        </Field>
        <div className="flex flex-wrap gap-6">
          <label className="flex items-center gap-2 text-sm text-ink-300">
            <input
              type="checkbox"
              checked={settings.fit_to_screen}
              onChange={(e) => save("fit_to_screen", e.target.checked)}
              className="h-4 w-4 accent-shu-500"
            />
            Fit the page to the window height
          </label>
          <label className="flex items-center gap-2 text-sm text-ink-300">
            <input
              type="checkbox"
              checked={settings.keyboard_nav}
              onChange={(e) => save("keyboard_nav", e.target.checked)}
              className="h-4 w-4 accent-shu-500"
            />
            Keyboard shortcuts in the Reader
          </label>
          <label className="flex items-center gap-2 text-sm text-ink-300">
            <input
              type="checkbox"
              checked={settings.autosave_progress}
              onChange={(e) => save("autosave_progress", e.target.checked)}
              className="h-4 w-4 accent-shu-500"
            />
            Autosave progress in the Reader
          </label>
        </div>
        {!settings.autosave_progress && (
          <p className="text-xs text-kin-300">Off: the Reader does not remember the page you stop at, so a book opens at the last saved place.</p>
        )}
      </Section>

      {/* 3. OCR */}
      <Section title="OCR Configuration" description="Text is read on this computer (line reader and Tesseract). Nothing is uploaded.">
        <Field label="OCR language" hint={`Automatic finds what each page is written in and picks the model itself; you never have to add a language here. ${installedLine(ocrInstalled, ocrUnusable)}`}>
          <select
            className={selectCls}
            value={settingsOcrValue(settings.ocr_language)}
            data-testid="settings-ocr-language"
            onChange={(e) => save("ocr_language", e.target.value)}
            disabled={savingKey === "ocr_language"}
          >
            {settingsOcrOptions(ocrInstalled).map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
        </Field>
        <Field label="Minimum OCR confidence (not available yet)" hint="No word is filtered out: MangaVerse keeps everything the text reader found.">
          <input
            type="range"
            min={0}
            max={100}
            step={1}
            value={settings.ocr_confidence_min}
            disabled
            readOnly
            className="w-full accent-shu-500 disabled:opacity-40"
          />
        </Field>
        <p className="text-xs text-ink-500">
          A page is read once and its text is kept, with your corrections. To read a page again, use OCR &amp; Correction.
        </p>
        <PartsPanel onChanged={partsChanged} />
      </Section>

      {/* 4. Narration */}
      <Section title="Narration and Voice" description="Browser speech is always available as a fallback.">
        <Field label="Narration language" hint="The same choice as under General and on the reading pages: change it in one place, it changes everywhere.">
          <select
            className={selectCls}
            value={language}
            onChange={(e) => chooseLanguage(e.target.value)}
            disabled={savingKey === "response_language"}
            data-testid="settings-narration-language"
          >
            {APP_LANGUAGES.map((l) => (
              <option key={l} value={l}>{LANGUAGE_INFO[l].label}</option>
            ))}
          </select>
        </Field>
        <Field label={`Narration rate — ${settings.narration_rate.toFixed(1)}×`}>
          <input
            type="range"
            min={0.5}
            max={2}
            step={0.1}
            value={settings.narration_rate}
            onChange={(e) => setSettings({ ...settings, narration_rate: Number(e.target.value) })}
            {...saveOnRelease((v) => void save("narration_rate", v))}
            className="w-full accent-shu-500"
          />
        </Field>
        <label className="flex items-center gap-2 text-sm text-ink-300">
          <input
            type="checkbox"
            checked={autoAdvance}
            onChange={(e) => { writeAutoAdvance(e.target.checked); setAutoAdvance(readAutoAdvance()); }}
            className="h-4 w-4 accent-shu-500"
          />
          Story Mode and Books read on by themselves (Auto)
        </label>
        <label className="flex items-center gap-2 text-sm text-ink-300">
          <input
            type="checkbox"
            checked={settings.narrate_sound_effects !== false}
            data-testid="settings-sound-effects"
            onChange={(e) => save("narrate_sound_effects", e.target.checked)}
            className="h-4 w-4 accent-shu-500"
          />
          Speak drawn sound effects (like BOOM) when page text is read aloud without AI
        </label>
        {settings.narrate_sound_effects === false && (
          <p className="text-xs text-ink-400">Off: lettering the app recognises as a drawn sound is not spoken. It stays in the page text. What it is not sure about is still read.</p>
        )}
        <PronunciationDictionary />
      </Section>

      {/* 4a. All voice engines (provider-independent registry) */}
      <Section
        title="Voice Engines"
        description="Every narration engine, with its cost, licence and what it really supports."
      >
        <TtsProvidersPanel />
      </Section>

      {/* 4b. Local neural TTS */}
      <Section
        title="Local Neural Voice (Mithi v2 Flash)"
        description="Offline text-to-speech on this machine. Nothing is sent to a cloud speech service."
      >
        <div className="rounded-lg border border-ink-700/60 bg-ink-950/50 p-3 text-xs text-ink-300">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="font-semibold text-ink-200">
              Oomni/mithi-v2-flash · Apache-2.0 · 10 voices · 11 languages
            </span>
            <span
              className={
                mithi?.available
                  ? "text-green-400"
                  : mithi?.install?.state === "downloading"
                    ? "text-shu-300"
                    : "text-kin-300"
              }
            >
              {mithi
                ? mithi.available
                  ? `Ready (${mithi.engine_device ?? mithi.preferred_device})`
                  : mithi.install.state === "downloading"
                    ? `Downloading ${mithi.install.percent.toFixed(0)}%`
                    : mithi.installed
                      ? "Installed"
                      : "Not downloaded"
                : "Status unavailable"}
            </span>
          </div>
          <p className="mt-1 text-ink-500">
            Model folder: <code className="break-all">{mithi?.model_dir ?? "models/mithi-v2-flash"}</code>
            {mithi?.installed ? ` · ${formatBytes(mithi.installed_bytes)} on disk` : ""}
          </p>
          {mithi?.install?.state === "downloading" && (
            <div className="mt-2">
              <div className="h-1.5 w-full overflow-hidden rounded-full bg-ink-700">
                <div
                  className="h-full bg-shu-500"
                  style={{ width: `${mithi.install.percent}%` }}
                />
              </div>
              <p className="mt-1 text-ink-500">
                {mithi.install.current_file ?? "…"} ·{" "}
                {formatBytes(mithi.install.bytes_done)} / {formatBytes(mithi.install.bytes_total)}
              </p>
            </div>
          )}
          {mithi?.install?.state === "error" && (
            <p className="mt-1 text-red-300">{mithi.install.error}</p>
          )}
          {mithi?.missing_dependencies?.length ? (
            <p className="mt-1 text-red-300">
              Missing Python packages: {mithi.missing_dependencies.join(", ")}. The button below installs them too; two are under the GPL-3.0.
            </p>
          ) : null}
          {(!mithi?.installed || Boolean(mithi.missing_dependencies?.length)) && mithi?.install?.state !== "downloading" && (
            <button
              onClick={() => void startMithiInstall()}
              disabled={mithiBusy}
              className="mt-2 rounded bg-shu-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-shu-500 disabled:opacity-50"
            >
              {mithi?.install?.state === "error" ? "Retry download" : `Download model (≈${Math.round((mithi?.download_bytes_total ?? 435e6) / 1e6)} MB)`}
            </button>
          )}
          <p className="mt-2 text-ink-500">
            Speed control is not supported by Mithi v2 Flash; narration plays at the model's
            natural rate. Preview voices in Story Mode.
          </p>
        </div>

        <Field label="Narration engine">
          <select
            className={selectCls}
            value={settings.tts_engine}
            onChange={(e) => save("tts_engine", e.target.value)}
            disabled={savingKey === "tts_engine"}
          >
            <option value="browser">Browser Speech (default, no download)</option>
            <option value="mithi">Mithi v2 Flash (Local)</option>
          </select>
        </Field>

        <div className="grid gap-4 sm:grid-cols-2">
          <Field label="Mithi language" hint="Saved separately from the UI and AI answer language.">
            <select
              className={selectCls}
              value={settings.mithi_language}
              onChange={(e) => save("mithi_language", e.target.value)}
              disabled={savingKey === "mithi_language"}
            >
              <option value="hi">हिन्दी (Hindi)</option>
              <option value="en">English</option>
            </select>
          </Field>
          <Field label="Mithi voice" hint="Every voice speaks both Hindi and English.">
            <select
              className={selectCls}
              value={settings.mithi_voice}
              onChange={(e) => save("mithi_voice", e.target.value)}
              disabled={savingKey === "mithi_voice"}
            >
              {(mithi?.voices ?? MITHI_VOICES).map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name} ({v.gender})
                </option>
              ))}
            </select>
          </Field>
        </div>
        <p className="text-xs text-ink-500">
          Credits: Mithi v2 Flash (Oomni), Maya2-native, Kokoro-82M, indic-bert, Maya text
          normaliser, misaki and espeak-ng. The upstream LICENSE is stored with the model.
        </p>
      </Section>

      <Section
        title="AI Provider Configuration"
        description="Google Gemini is the primary AI vision provider. Grok is optional, off by default, and never used automatically."
      >
        <div className="rounded-lg border border-kin-500/30 bg-ink-950/60 p-4">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h3 className="mv-display text-lg text-white">Google Gemini</h3>
              <p className="text-xs text-ink-400">Vision, panels, characters, dialogue and narration.</p>
            </div>
            <span
              className={`rounded-full px-2.5 py-1 text-[11px] font-semibold ${
                aiStatus?.vision_ready
                  ? "bg-green-900/40 text-green-300 border border-green-500/40"
                  : aiStatus?.api_key_set
                    ? "bg-kin-900/40 text-kin-300 border border-kin-500/40"
                    : "bg-ink-800 text-ink-400 border border-ink-600"
              }`}
            >
              {aiStatus?.vision_ready ? "AI Vision Ready" : aiStatus?.api_key_set ? "Key saved" : "Not Configured"}
            </span>
          </div>
          <QuotaNotice v={gemini ? quotaView(gemini, geminiNow) : null} />

          <div className="mt-4">
            <Field
              label="API key"
              hint={
                settings.secure_storage
                  ? "Stored encrypted with Windows DPAPI. Never returned by the API."
                  : "Secure storage (DPAPI) unavailable — keys cannot be saved safely."
              }
            >
              <div className="flex gap-2">
                <input
                  type={showKey ? "text" : "password"}
                  className={inputCls}
                  placeholder={settings.gemini_api_key_set ? `Saved: ${settings.gemini_api_key_masked}` : "Paste your Gemini API key"}
                  value={geminiKeyInput}
                  onChange={(e) => setGeminiKeyInput(e.target.value)}
                  autoComplete="off"
                  spellCheck={false}
                />
                <button
                  type="button"
                  onClick={() => setShowKey((v) => !v)}
                  className="shrink-0 rounded-lg border border-ink-700 px-3 text-xs text-kin-300 hover:bg-kin-900/20"
                >
                  {showKey ? "Hide" : "Show"}
                </button>
              </div>
            </Field>
            <div className="mt-3 flex flex-wrap gap-2">
              <button
                onClick={handleSaveKey}
                disabled={savingKey === "gemini_api_key" || !settings.secure_storage}
                className="rounded-lg bg-shu-600 px-4 py-2 text-sm font-medium text-white hover:bg-shu-500 disabled:opacity-50"
              >
                {savingKey === "gemini_api_key" ? "Saving…" : "Save key"}
              </button>
              <button
                onClick={handleTestConnection}
                disabled={testing || savingKey === "gemini_model" || !settings.gemini_api_key_set}
                className="rounded-lg border border-kin-500/40 px-4 py-2 text-sm text-kin-300 hover:bg-kin-900/20 disabled:opacity-50"
              >
                {testing ? `Testing… ${testingFor} s` : "Test connection"}
              </button>
              <button
                onClick={handleRemoveKey}
                disabled={savingKey === "remove_key" || !settings.gemini_api_key_set}
                className="rounded-lg border border-red-500/40 px-4 py-2 text-sm text-red-300 hover:bg-red-900/20 disabled:opacity-50"
              >
                Remove key
              </button>
            </div>
            {testing && (
              <p className="mt-2 text-xs text-ink-400" role="status">
                One small text request to {settings.gemini_model}. When Google is busy this can take up to two minutes.
              </p>
            )}
            {testResult && !testing && <GeminiTestCard r={testResult} last={aiStatus?.last_answers?.[testResult.model ?? ""]} />}
            {!settings.secure_storage && (
              <p className="mt-2 text-xs text-red-300">
                Blocked: Windows DPAPI is not available, so the key was not stored. Plaintext storage is refused.
              </p>
            )}
          </div>

          <div className="mt-4">
            <Field
              label="Model"
              hint="Model IDs are configuration choices, not proof Google exposes them. A model is only marked verified after a real API test."
            >
              <select
                className={selectCls}
                value={settings.gemini_model}
                onChange={(e) => save("gemini_model", e.target.value)}
                disabled={savingKey === "gemini_model"}
              >
                {GEMINI_MODELS.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </select>
            </Field>

            <div className="mt-3 space-y-2">
              {GEMINI_MODELS.map((m) => {
                // aiStatus is read again after every test; settings only at the start.
                const st = (aiStatus?.model_status ?? settings.gemini_model_status)?.[m.id];
                const state = modelState(st, gemini?.problems?.[m.id], Boolean(aiStatus?.last_answers?.[m.id]));
                const answered = lastAnswerText(aiStatus?.last_answers?.[m.id]);
                const badges = isNewGeminiModel(m.id)
                  ? newModelBadges(st, state.problem && state.tone === "warn", aiStatus?.last_answers?.[m.id]?.at) : null;
                return (
                  <div
                    key={m.id}
                    className="flex items-start justify-between gap-2 rounded-lg border border-ink-700 bg-ink-950/60 px-3 py-2 text-xs"
                  >
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-mono text-ink-200">{m.id}</span>
                        {badges
                          ? badges.map((x) => (
                            <span key={x.label} className={`rounded border border-ink-700 px-1.5 py-0.5 ${TONE[x.tone]}`} data-testid="model-badge">{x.label}</span>
                          ))
                          : <span className={TONE[state.tone]} data-testid="model-state">{state.label}</span>}
                        {m.id === settings.gemini_model && (
                          <span className="rounded bg-kin-900/40 px-1.5 py-0.5 text-kin-300">
                            selected
                          </span>
                        )}
                      </div>
                      {/* The last test's error only while it is still a problem
                          (22 Dec: errors of two weeks ago were shown here). */}
                      {answered && <p className="mt-0.5 text-ink-400">{answered}</p>}
                      {st?.error && (badges ? inTrouble(badges) : state.problem) && (
                        <p className="mt-1 break-all text-red-300/80">{st.error}</p>
                      )}
                      {st?.last_tested && (
                        <p className="mt-0.5 text-ink-500">
                          last tested {new Date(st.last_tested).toLocaleString()}{st.ms != null ? ` · ${seconds(st.ms)}` : ""}
                        </p>
                      )}
                    </div>
                    <button
                      onClick={() => void handleVerifyModel(m.id)}
                      disabled={
                        verifyingModel === m.id || !settings.gemini_api_key_set
                      }
                      className="shrink-0 rounded border border-kin-500/40 px-2 py-1 text-kin-300 hover:bg-kin-900/20 disabled:opacity-50"
                    >
                      {verifyingModel === m.id ? "Verifying…" : "Verify"}
                    </button>
                  </div>
                );
              })}
            </div>
            <p className="mt-2 text-xs text-ink-500">
              Verify sends a text prompt and, if consent is granted and a manga ID is
              set below, one real page image. Do not assume a model supports images
              until it is marked “Vision verified”. For the two new models (3 Flash preview
              and 3.1 Flash-Lite) Verify is one request with a test picture made by the app; no manga page is sent.
            </p>
          </div>

          {/* Vision test */}
          <div className="mt-4 rounded-lg border border-ink-700 bg-ink-900/60 p-3">
            <h4 className="text-sm font-medium text-kin-200">Test one manga page (real image)</h4>
            <p className="mt-1 text-xs text-ink-500">
              Sends the actual rendered page image to Gemini. Requires consent below.
            </p>
            <div className="mt-2 flex flex-wrap items-end gap-2">
              <div className="min-w-[220px] flex-1">
                <label className="mb-1 block text-xs text-ink-400" htmlFor="vision-manga">Manga</label>
                <select id="vision-manga" className={selectCls} value={mangaIdForTest} onChange={(e) => setMangaIdForTest(e.target.value)}>
                  <option value="">{mangaForTest.length ? "Choose a manga…" : "Your library is empty"}</option>
                  {mangaForTest.map((m) => <option key={m.manga_id} value={m.manga_id}>{m.title}</option>)}
                </select>
              </div>
              <div className="w-24">
                <label className="mb-1 block text-xs text-ink-400">Page</label>
                <input
                  type="number"
                  aria-label="Page for the test"
                  min={1}
                  className={inputCls}
                  value={pageForTest}
                  onChange={(e) => setPageForTest(Math.max(1, Number(e.target.value) || 1))}
                />
              </div>
              <button
                onClick={handleTestVision}
                disabled={visionTesting || !settings.gemini_api_key_set || !consentGranted}
                className="rounded-lg bg-shu-600 px-4 py-2 text-sm font-medium text-white hover:bg-shu-500 disabled:opacity-50"
              >
                {visionTesting ? "Analysing…" : "Test vision"}
              </button>
            </div>
            {!consentGranted && (
              <p className="mt-2 text-xs text-kin-300">Grant image consent below to enable the vision test.</p>
            )}
            {visionResult && (
              <p className={`mt-2 text-xs ${visionOk ? "text-green-300" : "text-red-300"}`}>{visionResult}</p>
            )}
          </div>

          {aiStatus && (
            <>
              <div className="mt-4 grid grid-cols-2 gap-2 text-xs text-ink-400 sm:grid-cols-4">
                <span>Key: {aiStatus.api_key_set ? "set" : "none"}</span>
                <span>SDK: {aiStatus.sdk_installed ? "installed" : "missing"}</span>
                <span>Consent: {aiStatus.consent_granted ? "granted" : "none"}</span>
                <span>Grok: {aiStatus.grok_enabled ? "enabled" : "disabled"}</span>
              </div>
              <div className="mt-2 grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
                <span className="text-ink-400">
                  Model: <span className="font-mono text-ink-200">{aiStatus.model}</span>
                </span>
                <span
                  className={
                    aiStatus.selected_model_vision_verified
                      ? "text-green-300"
                      : aiStatus.selected_model_verified
                        ? "text-kin-300"
                        : "text-ink-500"
                  }
                >
                  {aiStatus.selected_model_vision_verified
                    ? "Vision verified"
                    : aiStatus.selected_model_verified
                      ? "Text verified — vision unconfirmed"
                      : "Not verified"}
                </span>
              </div>
            </>
          )}
        </div>

        <div className="rounded-lg border border-ink-700 bg-ink-950/40 p-4">
          <h3 className="mv-display mb-2 text-lg text-white">xAI Grok (optional)</h3>
          <GrokPanel />
        </div>
      </Section>

      {/* 6. Privacy */}
      <Section
        title="Privacy and External Image Consent"
        description="Gemini image analysis sends the selected manga page image to Google's external service."
      >
        <div className="space-y-2">
          {[
            { value: "none", label: "Never send images externally", hint: "AI vision stays disabled. OCR-only." },
            { value: "session", label: "Allow for this session only", hint: "Resets when the backend restarts." },
            { value: "persistent", label: "Remember until revoked", hint: "Stored locally; revoke any time." },
          ].map((opt) => (
            <label
              key={opt.value}
              className={`flex cursor-pointer items-start gap-3 rounded-lg border p-3 ${
                settings.consent_mode === opt.value
                  ? "border-shu-500 bg-shu-600/15"
                  : "border-ink-700 bg-ink-950/40 hover:border-ink-600"
              }`}
            >
              <input
                type="radio"
                name="consent_mode"
                value={opt.value}
                checked={settings.consent_mode === opt.value}
                onChange={() => save("consent_mode", opt.value)}
                className="mt-0.5 h-4 w-4 accent-shu-500"
              />
              <span>
                <span className="block text-sm text-ink-100">{opt.label}</span>
                <span className="block text-xs text-ink-500">{opt.hint}</span>
              </span>
            </label>
          ))}
        </div>
        <p className="text-xs text-ink-500">
          Externally transmitted images leave this device. Gemini free-tier data handling may differ
          from paid-tier handling. Revoking persistent consent takes effect immediately.
        </p>
      </Section>

      {/* 7. Storage */}
      <Section
        title="Devices (phones and tablets)"
        description="Optional, off by default. Lets devices on your Wi-Fi use this library after pairing."
      >
        <DevicesPanel />
      </Section>

      <Section
        title="API usage"
        description="What MangaVerse sent to Gemini, per feature. Saved answers are reused instead of new requests."
      >
        <ApiUsagePanel />
      </Section>

      <Section
        title="Browser extension (capture chapters)"
        description="Optional. Pair the MangaVerse capture extension so it can send the chapter you are reading to this app."
      >
        <ExtensionPairingPanel />
      </Section>

      <Section
        title="Backup and Restore"
        description="Your library on your own disk. API keys are never included."
      >
        <FullBackupPanel />
        <details>
          <summary className="cursor-pointer text-sm text-ink-200">Small backup: notes and progress only</summary>
          <div className="mt-3"><BackupPanel /></div>
        </details>
      </Section>

      <Section title="Getting started" description="Replay the welcome guide or open the listenable tutorial.">
        <div className="flex flex-wrap gap-2">
          <button
            type="button"
            onClick={() => window.dispatchEvent(new Event(ONBOARDING_EVENT))}
            className="min-h-10 rounded border border-ink-600 px-3 text-sm text-ink-200 hover:bg-ink-800"
          >
            Show welcome guide
          </button>
          <a href="/tutorial" className="inline-flex min-h-10 items-center rounded border border-ink-600 px-3 text-sm text-ink-200 hover:bg-ink-800">
            Open tutorial
          </a>
        </div>
      </Section>

      <Section title="Storage and Data" description="Everything is stored on this computer, in your own data folder, apart from the program.">
        {storageError ? (
          <div className="rounded-lg border border-red-500/30 bg-red-900/20 p-3 text-xs text-red-300">
            Storage information unavailable: {storageError}
          </div>
        ) : storage ? (
          <div className="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
            <div className="rounded-lg bg-ink-950/60 p-3">
              <div className="text-xs text-ink-500">Manga</div>
              <div className="text-kin-300">{storage.manga_count}</div>
            </div>
            <div className="rounded-lg bg-ink-950/60 p-3">
              <div className="text-xs text-ink-500">Library size</div>
              <div className="text-kin-300">{formatBytes(storage.library_bytes)}</div>
            </div>
            <div className="rounded-lg bg-ink-950/60 p-3">
              <div className="text-xs text-ink-500">Manga data</div>
              <div className="text-kin-300">{formatBytes(storage.manga_bytes)}</div>
            </div>
            <div className="rounded-lg bg-ink-950/60 p-3">
              <div className="text-xs text-ink-500">External uploads</div>
              <div className="text-kin-300">{storage.external_uploads ? "on" : "off"}</div>
            </div>
          </div>
        ) : (
          <p className="text-xs text-ink-500">Loading storage information…</p>
        )}
        <button
          onClick={load}
          className="rounded-lg border border-ink-700 px-4 py-2 text-sm text-ink-300 hover:bg-ink-800"
        >
          Refresh
        </button>
      </Section>

      <Section title="Updates" description="The app asks GitHub for a newer version only when you press the button, or once a day if you allow it.">
        <UpdatesPanel />
      </Section>

      {/* 8. About */}
      <Section title="About and Diagnostics">
        <div className="space-y-1 text-sm text-ink-300">
          <div className="flex justify-between border-b border-ink-800 py-1.5">
            <span className="text-ink-500">Application</span>
            <span>MangaVerseAI</span>
          </div>
          <div className="flex justify-between border-b border-ink-800 py-1.5">
            <span className="text-ink-500">Secure key storage</span>
            <span>{settings.secure_storage ? "Windows DPAPI available" : "Unavailable"}</span>
          </div>
          <div className="flex justify-between border-b border-ink-800 py-1.5">
            <span className="text-ink-500">Cached analyses</span>
            <span>{settings.analysis_cache_size}</span>
          </div>
          <div className="flex justify-between border-b border-ink-800 py-1.5">
            <span className="text-ink-500">AI provider</span>
            <span>Gemini ({settings.gemini_model})</span>
          </div>
          <CapacityRows />
        </div>
      </Section>
      </div>
      </div>
    </div>
  );
}


const GB = (n: number) => `${(n / 2 ** 30).toFixed(1)} GB`;

/** Measured on the computer running MangaVerse; nothing is sent anywhere. */
function CapacityRows() {
  const [cap, setCap] = useState<SystemCapacity | null | undefined>(undefined);
  useEffect(() => { void getSystemCapacity().then(setCap); }, []);
  if (cap === undefined) return null;
  if (cap === null) return <div className="py-1.5 text-xs text-ink-500">Computer capacity: unavailable (backend offline).</div>;
  const m = cap.measured;
  const row = (label: string, value: string) => (
    <div className="flex justify-between border-b border-ink-800 py-1.5" key={label}>
      <span className="text-ink-500">{label}</span><span>{value}</span>
    </div>
  );
  return (
    <div data-testid="capacity">
      {row("Free disk space (library drive)", `${GB(m.disk_free_bytes)} of ${GB(m.disk_total_bytes)}`)}
      {row("Memory available", m.ram_available_bytes != null && m.ram_total_bytes != null ? `${GB(m.ram_available_bytes)} of ${GB(m.ram_total_bytes)}` : "unknown")}
      {row("CPU cores", m.cpu_cores != null ? String(m.cpu_cores) : "unknown")}
      {row("Processing mode", `${cap.mode} · AI story keeps 3 to 6 minutes of speech ready (at most ${cap.ai_pages_ahead * 8} pages ahead)`)}
      {row("Largest archive you can import now", GB(cap.largest_archive_import_bytes))}
      <p className="pt-1 text-xs text-ink-500">Measured on the computer running MangaVerse, re-checked each time. Nothing is sent anywhere.</p>
    </div>
  );
}
