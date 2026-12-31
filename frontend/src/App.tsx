// MangaVerseAI — main app shell.
// Router is mounted once at the entry point (main.tsx) and wraps App.
// App provides navigate + path via RouterContext and matches its own routes
// (route handlers capture App scope, so routes are built here).
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate, useRouterPath, matchRoute } from "./router";
import { ToastProvider } from "./components/ui/Toast";
import { BACKEND_STATUS_EVENT, CaptureWatcher } from "./components/CaptureWatcher";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { EmptyState } from "./components/ui/EmptyState";
import { NarrationProvider } from "./contexts/NarrationContext";
import { Header } from "./components/layout/Header";
import { Sidebar } from "./components/layout/Sidebar";
import { BottomNav } from "./components/layout/BottomNav";
import { Dashboard } from "./pages/Dashboard";
import { LibraryPage } from "./pages/Library";
import { ReaderPage } from "./pages/Reader";
import { OCRCorrectionPage } from "./pages/OCRCorrection";
import { TranslationStudioPage } from "./pages/TranslationStudio";
import { AIStoryPanelPage } from "./pages/AIStoryPanel";
import { ReadingAssistantPage } from "./pages/ReadingAssistant";
import { SettingsPage } from "./pages/Settings";
import { StoryModePage } from "./pages/StoryModePage";
import { ChooseMangaPage } from "./pages/ChooseManga";
import { TutorialPage } from "./pages/TutorialPage";
import { StatsPage } from "./pages/StatsPage";
import { BooksPage } from "./pages/BooksReader";
import { MagicCopyPastePage } from "./pages/MagicCopyPaste";
import { OnboardingWizard } from "./components/OnboardingWizard";
import { WelcomeAbout } from "./components/WelcomeAbout";
import { StoryProvider } from "./contexts/StoryContext";
import { LanguageProvider } from "./contexts/LanguageContext";
import { ImportDialog } from "./components/ImportDialog";
import { MagicPaste } from "./components/MagicPaste";
import { ReaderSwitchBanner } from "./components/ReaderSwitchBanner";
import { getHealth } from "./api";
import { LIBRARY_CHANGED_EVENT, listLibrary } from "./services/apiClient";

export default function App() {
  const [backendOnline, setBackendOnline] = useState<boolean | null>(null);
  const [tesseractInfo, setTesseractInfo] = useState<string | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const [mangaCount, setMangaCount] = useState<number | null>(null);
  const [libraryVersion, setLibraryVersion] = useState(0);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const backendOnlineRef = useRef<boolean | null>(null);
  backendOnlineRef.current = backendOnline;

  const navigate = useNavigate();
  const path = useRouterPath();

  // Backend health check
  // At the start, and again when the local app comes back (it used to be asked
  // once: started a moment later, or restarted, it stayed "offline" and import
  // stayed switched off until the page was reloaded).
  const [healthRun, setHealthRun] = useState(0);
  useEffect(() => {
    const onStatus = (e: Event) => {
      const { online } = (e as CustomEvent<{ online: boolean }>).detail;
      if (!online) setBackendOnline(false);
      else if (backendOnlineRef.current === false) setHealthRun((n) => n + 1);
    };
    window.addEventListener(BACKEND_STATUS_EVENT, onStatus);
    return () => window.removeEventListener(BACKEND_STATUS_EVENT, onStatus);
  }, []);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const h = await getHealth();
        if (cancelled) return;
        setBackendOnline(true);
        // Back again: open screens read their lists once more.
        if (healthRun > 0) window.dispatchEvent(new Event(LIBRARY_CHANGED_EVENT));
        setTesseractInfo(
          h.tesseract_available
            ? `${h.tesseract_version ?? "Tesseract"}; langs: ${h.tesseract_languages.join(", ")}`
            : "Tesseract not available",
        );
      } catch {
        if (!cancelled) setBackendOnline(false);
      }
    })();
    return () => { cancelled = true; };
  }, [healthRun]);

  const onImport = useCallback(() => setImportOpen(true), []);

  // Keep the sidebar count in sync with the real local library (refreshed on
  // navigation so imports and deletions show up immediately).
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const items = await listLibrary();
        if (!cancelled) setMangaCount(items.length);
      } catch {
        if (!cancelled) setMangaCount(null);
      }
    })();
    return () => { cancelled = true; };
  }, [path, backendOnline, libraryVersion]);
  useEffect(() => {
    const onChanged = () => setLibraryVersion((v) => v + 1);
    window.addEventListener(LIBRARY_CHANGED_EVENT, onChanged);
    return () => window.removeEventListener(LIBRARY_CHANGED_EVENT, onChanged);
  }, []);

  // Import event handler (from library cards)
  useEffect(() => {
    const onImportEvent = () => setImportOpen(true);
    window.addEventListener("import-manga", onImportEvent);
    return () => window.removeEventListener("import-manga", onImportEvent);
  }, []);

  // OCR event from reader
  useEffect(() => {
    const onRunOcr = (e: CustomEvent) => {
      const { mangaId, pageNumber } = e.detail as { mangaId: string; pageNumber: number };
      navigate(`/ocr/${mangaId}/${pageNumber}`);
    };
    window.addEventListener("run-ocr", onRunOcr as EventListener);
    return () => window.removeEventListener("run-ocr", onRunOcr as EventListener);
  }, [navigate]);

  // Route definitions (handlers capture App scope: backendOnline, onImport, navigate).
  const routes = useMemo(
    () => [
      {
        path: "/",
        handler: () => (
          <Dashboard backendOnline={backendOnline} onImport={onImport} />
        ),
      },
      {
        path: "/library",
        handler: () => <LibraryPage backendOnline={backendOnline} />,
      },
      {
        path: "/reader",
        handler: () => <ChooseMangaPage mode="reader" />,
      },
      {
        path: "/reader/:mangaId",
        handler: (p: Record<string, string>) => (
          <ReaderPage mangaId={p.mangaId} chapterId={undefined} onImport={onImport} />
        ),
      },
      {
        path: "/reader/:mangaId/:chapterId",
        handler: (p: Record<string, string>) => (
          <ReaderPage mangaId={p.mangaId} chapterId={p.chapterId} onImport={onImport} />
        ),
      },
      {
        path: "/reader/:mangaId/:chapterId/:page",
        handler: (p: Record<string, string>) => (
          <ReaderPage
            mangaId={p.mangaId}
            chapterId={p.chapterId}
            page={Number(p.page) || undefined}
            onImport={onImport}
          />
        ),
      },
      {
        path: "/ocr",
        handler: () => <ChooseMangaPage mode="ocr" />,
      },
      {
        path: "/ocr/:mangaId/:pageNumber",
        handler: (p: Record<string, string>) => (
          <OCRCorrectionPage
            mangaId={p.mangaId}
            pageNumber={Number(p.pageNumber) || 1}
            onBack={() => navigate("/library")}
          />
        ),
      },
      {
        path: "/translation",
        handler: () => <TranslationStudioPage />,
      },
      {
        path: "/books",
        handler: () => <BooksPage />,
      },
      {
        path: "/magic-paste",
        handler: () => <MagicCopyPastePage />,
      },
      {
        path: "/magic-paste/:sessionId",
        handler: (p: Record<string, string>) => <MagicCopyPastePage key={p.sessionId} sessionId={p.sessionId} />,
      },
      {
        path: "/books/:bookId",
        handler: (p: Record<string, string>) => <BooksPage bookId={p.bookId} />,
      },
      {
        path: "/ai",
        handler: () => <AIStoryPanelPage mangaId={undefined} chapterId={undefined} pageNumber={undefined} />,
      },
      {
        path: "/assistant",
        handler: () => <ReadingAssistantPage mangaId={undefined} pageNumber={undefined} />,
      },
      {
        path: "/assistant/:mangaId",
        handler: (p: Record<string, string>) => (
          <ReadingAssistantPage mangaId={p.mangaId} pageNumber={p.pageNumber ? Number(p.pageNumber) : undefined} />
        ),
      },
      {
        path: "/assistant/:mangaId/:pageNumber",
        handler: (p: Record<string, string>) => (
          <ReadingAssistantPage mangaId={p.mangaId} pageNumber={Number(p.pageNumber)} />
        ),
      },
      {
        path: "/settings",
        handler: () => <SettingsPage />,
      },
      {
        path: "/tutorial",
        handler: () => <TutorialPage />,
      },
      {
        path: "/stats",
        handler: () => <StatsPage />,
      },
      {
        path: "/story/:mangaId",
        handler: (p: Record<string, string>) => (
          <StoryProvider mangaId={p.mangaId}>
            <StoryModePage mangaId={p.mangaId} chapterId={undefined} />
          </StoryProvider>
        ),
      },
      {
        path: "/story",
        handler: () => <ChooseMangaPage mode="story" />,
      },
      {
        path: "/story/:mangaId/:chapterId",
        handler: (p: Record<string, string>) => (
          <StoryProvider mangaId={p.mangaId} chapterId={p.chapterId}>
            <StoryModePage mangaId={p.mangaId} chapterId={p.chapterId} />
          </StoryProvider>
        ),
      },
    ],
    [backendOnline, onImport, navigate],
  );

  const matched = useMemo(() => matchRoute(path, routes), [path, routes]);
  // Screens with their own sticky toolbar: the top bar scrolls away there.
  const area = path.split("/")[1] ?? "";
  const reading = /^\/(reader|books|story|magic-paste)\/./.test(path);

  return (
    <ToastProvider>
      <LanguageProvider>
        <NarrationProvider>
        <div
          className={`flex min-h-screen flex-col pb-16 text-ink-100 selection:bg-shu-500/40 transition-[margin] duration-200 md:pb-0 ${
            sidebarCollapsed ? "md:ml-16" : "md:ml-64"
          }`}
        >
          <Header
            backendOnline={backendOnline}
            tesseractInfo={tesseractInfo}
            onSearch={(q) => { navigate(`/library?q=${encodeURIComponent(q)}`); }}
            onImport={onImport}
            reading={reading}
          />

          <Sidebar
            active={path}
            onNav={(p) => navigate(p)}
            userMangaCount={mangaCount ?? undefined}
            collapsed={sidebarCollapsed}
            onToggle={() => setSidebarCollapsed((c) => !c)}
            mobileOpen={mobileNavOpen}
            onCloseMobile={() => setMobileNavOpen(false)}
          />
          <BottomNav active={path} onNav={(p) => navigate(p)} onMenu={() => setMobileNavOpen(true)} />
          <WelcomeAbout reading={reading}><OnboardingWizard /></WelcomeAbout>

          <main className={`min-w-0 flex-1 ${reading ? "p-2 sm:p-3" : "px-3 py-5 sm:px-6 lg:px-8 lg:py-7"}`}>
            <MagicPaste />
            <CaptureWatcher />
            <ReaderSwitchBanner path={path} />
            <ImportDialog
              open={importOpen}
              onClose={() => setImportOpen(false)}
              onImported={(id) => {
                setImportOpen(false);
                if (id) navigate(id);
              }}
              backendOnline={backendOnline}
            />

            <ErrorBoundary resetKey={path}>
              {/* Keyed by the first part of the address only: pages of one book stay one screen. */}
              <div key={area} className="mv-page">
                {matched ? matched.handler(matched.params) : (
                  <EmptyState className="py-20" title="This page is not in the book" description="The address does not belong to any screen of MangaVerse (404 Not Found)."
                    action={{ label: "Go to Home", onClick: () => navigate("/") }} />
                )}
              </div>
            </ErrorBoundary>
          </main>

          <footer className="border-t border-[var(--mv-line)] px-4 py-3 text-xs text-ink-500 sm:px-8">
            MangaVerseAI · local-first storage · Tesseract OCR · browser SpeechSynthesis · optional Gemini AI with consent
          </footer>
        </div>
      </NarrationProvider>
      </LanguageProvider>
    </ToastProvider>
  );
}
