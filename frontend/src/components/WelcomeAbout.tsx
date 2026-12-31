// The welcome and transparency window: once by itself on a first launch, and at
// any time from "About & Limitations" in the menu. It only shows text: it
// changes no setting, starts no Gemini request and never touches the narration.
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { BrandMark } from "./ui/Brand";
import { Icon } from "./ui/Icon";
import { useNarration } from "../contexts/NarrationContext";
import { getGeminiQuotaStatus, type GeminiQuotaStatus } from "../services/apiClient";
import {
  ABOUT_EVENT, ALTERNATIVE, ALTERNATIVE_NOTE, FEATURES, INTRO, LIMITS, OCR_NOTE, RECOMMENDED, TEST_BASIS, WHY_RECOMMENDED,
  aboutSeen, rememberAboutSeen, troubleNow, welcomeMayOpen,
} from "../lib/aboutApp";

const inHindi = /^hi\b/i.test(navigator.language ?? "");
const EDGE = { google: "border-l-sky-500", app: "border-l-shu-500", device: "border-l-kin-400" } as const;

/** `children` (the first-run wizard) wait until this window is closed. */
export function WelcomeAbout({ reading, children }: { reading: boolean; children?: ReactNode }) {
  const { state: voice } = useNarration();
  const [open, setOpen] = useState<"no" | "first" | "asked">("no");
  const [seen, setSeen] = useState(aboutSeen);

  useEffect(() => {
    const show = () => setOpen((o) => (o === "no" ? "asked" : o));
    window.addEventListener(ABOUT_EVENT, show);
    return () => window.removeEventListener(ABOUT_EVENT, show);
  }, []);
  const first = open === "first" || (open === "no" && welcomeMayOpen({ seen, reading, voice }));
  useEffect(() => { if (first) setOpen("first"); }, [first]);

  if (open === "no" && !first) return <>{children}</>;
  return <AboutWindow first={first} onClose={(remember) => {
    if (remember) rememberAboutSeen();
    if (first) setSeen(true); // not again before the next start either way
    setOpen("no");
  }} />;
}

function AboutWindow({ first, onClose }: { first: boolean; onClose: (remember: boolean) => void }) {
  const [remember, setRemember] = useState(true);
  const [problems, setProblems] = useState<GeminiQuotaStatus["problems"]>();
  const box = useRef<HTMLDivElement>(null);
  const close = () => onClose(!first || remember);

  useEffect(() => {
    const before = document.activeElement as HTMLElement | null;
    box.current?.focus();
    // What the app already knows about the models; no Gemini request.
    let alive = true;
    getGeminiQuotaStatus().then((s) => { if (alive) setProblems(s.problems); }).catch(() => undefined);
    return () => { alive = false; before?.focus?.(); };
  }, []);

  const onKey = (e: KeyboardEvent) => {
    e.stopPropagation(); // the reader underneath must not turn pages
    if (e.key === "Escape") return close();
    if (e.key !== "Tab" || !box.current) return;
    const all = [...box.current.querySelectorAll<HTMLElement>("button, input, [tabindex='0']")];
    const at = document.activeElement;
    if (e.shiftKey ? at === all[0] || at === box.current : at === all[all.length - 1]) {
      e.preventDefault();
      all[e.shiftKey ? all.length - 1 : 0]?.focus();
    }
  };
  const trouble = (id: string) => {
    const t = troubleNow(problems?.[id] ?? problems?.["*"]);
    return t && <span className="ml-2 text-xs text-kin-300" data-testid="about-model-now">{t}</span>;
  };

  return (
    <div className="mv-overlay" role="dialog" aria-modal="true" aria-labelledby="about-title" data-testid="about-window" onKeyDown={onKey}>
      <div ref={box} tabIndex={-1} className="mv-dialog flex max-w-3xl flex-col overflow-hidden p-0 outline-none">
        <header className="flex items-start gap-3 border-b border-[var(--mv-line)] px-4 py-3 sm:px-6 sm:py-4">
          <BrandMark className="mt-0.5 h-10 w-10 shrink-0" />
          <div className="min-w-0 flex-1">
            <h2 id="about-title" className="mv-display text-2xl text-white sm:text-3xl">Welcome to MangaVerseAI</h2>
            <p className="mt-0.5 text-sm text-kin-300">Created by Anmol</p>
          </div>
          <button type="button" onClick={close} className="mv-icon-btn min-h-11 min-w-11 shrink-0" aria-label="Close"><Icon name="close" /></button>
        </header>

        <div tabIndex={0} role="region" aria-label="About MangaVerseAI" className="min-h-0 flex-1 space-y-6 overflow-y-auto px-4 py-4 sm:px-6">
          <section>
            <p className="max-w-[65ch] text-[0.95rem] leading-relaxed text-ink-200">{INTRO}</p>
            <ul className="mt-4 grid gap-x-6 gap-y-3 sm:grid-cols-2">
              {FEATURES.map((f) => (
                <li key={f.title} className="flex gap-3 text-sm">
                  <Icon name={f.icon} className="mt-0.5 h-5 w-5 text-shu-400" />
                  <span className="min-w-0"><strong className="font-semibold text-white">{f.title}.</strong> <span className="text-ink-300">{f.text}</span></span>
                </li>
              ))}
            </ul>
          </section>

          <section aria-labelledby="about-limits">
            <h3 id="about-limits" className="mv-display text-xl text-white">Important: Things You Should Know</h3>
            <p className="mt-1 text-sm text-ink-300">Sorted by where each limit comes from.</p>
            <div className="mt-3 space-y-3">
              {LIMITS.map((g) => (
                <div key={g.id} data-limits={g.id} className={`rounded-lg border border-l-[3px] border-[var(--mv-line)] bg-black/25 px-4 py-3 ${EDGE[g.id]}`}>
                  <h4 className="font-semibold text-white">{g.title} <span className="ml-1 text-xs font-normal text-ink-400">{g.lead}</span></h4>
                  <ul className="mt-2 space-y-1.5 text-sm text-ink-300">
                    {g.items.map((i) => <li key={i.title}><strong className="font-semibold text-ink-100">{i.title}.</strong> {i.text}</li>)}
                  </ul>
                </div>
              ))}
            </div>
          </section>

          <section aria-labelledby="about-ocr" data-testid="about-ocr">
            <h3 id="about-ocr" className="mv-display text-xl text-white">{OCR_NOTE.en.title}</h3>
            <div className="mt-2 max-w-[65ch] space-y-2 text-sm leading-relaxed text-ink-200">{OCR_NOTE.en.text.map((t) => <p key={t}>{t}</p>)}</div>
            <details className="mt-2" open={inHindi} lang="hi">
              <summary className="flex min-h-11 cursor-pointer items-center text-sm text-kin-300 underline underline-offset-4">हिन्दी में पढ़ें</summary>
              <h4 className="font-semibold text-white">{OCR_NOTE.hi.title}</h4>
              <div className="mt-2 max-w-[65ch] space-y-2 text-sm leading-relaxed text-ink-200">{OCR_NOTE.hi.text.map((t) => <p key={t}>{t}</p>)}</div>
            </details>
          </section>

          <section aria-labelledby="about-model">
            <h3 id="about-model" className="mv-display text-xl text-white">Recommended Model: {RECOMMENDED.name}</h3>
            <p className="mt-2 max-w-[65ch] text-sm leading-relaxed text-ink-200">{WHY_RECOMMENDED}</p>
            <p className="mt-1 max-w-[65ch] text-xs text-ink-400">{TEST_BASIS}</p>
            <dl className="mt-3 space-y-2 text-sm">
              <div><dt className="font-semibold text-white">Recommended: {RECOMMENDED.name}{trouble(RECOMMENDED.id)}</dt>
                <dd className="text-ink-300">The app's default. Your own choice in Settings is never changed.</dd></div>
              <div><dt className="font-semibold text-white">Alternative: {ALTERNATIVE.name}{trouble(ALTERNATIVE.id)}</dt>
                <dd className="text-ink-300">{ALTERNATIVE_NOTE}</dd></div>
            </dl>
          </section>
        </div>

        <footer className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 border-t border-[var(--mv-line)] px-4 py-3 sm:px-6">
          {first
            ? <label className="flex min-h-11 items-center gap-2 text-sm text-ink-300"><input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} /> Don't show this again</label>
            : <span className="text-xs text-ink-400">MangaVerseAI</span>}
          <button type="button" onClick={close} className="mv-btn mv-btn-primary">Got it</button>
        </footer>
      </div>
    </div>
  );
}
