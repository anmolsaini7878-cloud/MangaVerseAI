// AI Story Understanding panel — contextual Q&A, honest unavailable state,
// no fabricated story details.
import { useCallback, useState, useEffect, useRef } from "react";
import { Link } from "../router";
import { aiChat, listAIProviders, listLibrary, MangaItem, ProviderInfo, ChatResponse } from "../services/apiClient";
import { useToast } from "../components/ui/Toast";
import { Skeleton } from "../components/ui/Skeleton";
import { NO_ANSWER } from "../lib/translationResult";
import { useWhenBack } from "../hooks/useWhenBack";
import { PageHeader } from "../components/ui/PageHeader";

export interface AIStoryPanelProps {
  mangaId?: string | null;
  chapterId?: string | null;
  pageNumber?: number | null;
}

export function AIStoryPanelPage({ mangaId: givenManga, chapterId, pageNumber: givenPage }: AIStoryPanelProps) {
  const { toast } = useToast();
  // The menu opens this screen without a book: it is picked here (22 Dec: there
  // was nothing to pick with, so Ask stayed switched off for good).
  const [books, setBooks] = useState<MangaItem[]>([]);
  const [picked, setPicked] = useState("");
  const [pickedPage, setPickedPage] = useState(1);
  useEffect(() => { if (!givenManga) void listLibrary().then(setBooks).catch(() => undefined); }, [givenManga]);
  const mangaId = givenManga || picked || null;
  const pageNumber = givenManga ? givenPage : pickedPage;
  const book = books.find((b) => b.manga_id === picked);
  const [question, setQuestion] = useState("");
  const [asking, setAsking] = useState(false);
  const inFlightRef = useRef(false); // two quick clicks are one question, also before the button is drawn as busy
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [history, setHistory] = useState<ChatResponse[]>([]);
  const [context, setContext] = useState("");
  const [loadingProviders, setLoadingProviders] = useState(true);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  const [noAnswer, setNoAnswer] = useState(false); // the app itself could not be asked
  const loadProviders = useCallback(async () => {
    try {
      const ps = await listAIProviders();
      setProviders(ps);
      setNoAnswer(false);
    } catch {
      setProviders([]);
      setNoAnswer(true);
    } finally {
      setLoadingProviders(false);
    }
  }, []);

  useEffect(() => { loadProviders(); }, [loadProviders]);
  useWhenBack(noAnswer, loadProviders);

  const active = providers.find((p) => p.available);
  const unavailable = providers.length === 0 || providers.every((p) => !p.available);

  const scrollBottom = () => {
    messagesEndRef.current?.scrollIntoView({ behavior: "smooth" });
  };

  const handleAsk = useCallback(async (suggestion?: string) => {
    const message = (suggestion ?? question).trim();
    if (!message || !mangaId || inFlightRef.current) return;
    if (unavailable) {
      toast({ type: "warn", title: "AI unavailable", message: noAnswer ? NO_ANSWER : "No LLM provider configured. Add one in Settings → AI Story. Nothing is invented." });
      return;
    }
    inFlightRef.current = true;
    setAsking(true);
    try {
      const r = await aiChat({
        manga_id: mangaId,
        chapter_id: chapterId || undefined,
        page_number: pageNumber || undefined,
        message,
        note: context,
      });
      setHistory((prev) => [r, ...prev].slice(0, 50));
      if (!r.error) setQuestion("");  // no answer: the question stays, ready to be asked again
      requestAnimationFrame(scrollBottom);
    } catch (e) {
      toast({ type: "error", title: "AI request failed", message: String(e) });
    } finally {
      inFlightRef.current = false;
      setAsking(false);
    }
  }, [question, mangaId, chapterId, pageNumber, context, unavailable, noAnswer, toast]);

  const suggested = [
    "What happened in this chapter?",
    "Who are the characters?",
    "Explain this conversation.",
    "Summarize this chapter.",
    "Explain this page in simple Hindi.",
    "What should I remember before the next chapter?",
  ];

  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <PageHeader title="AI Story Panel" jp="物語">Ask about one of your manga. The answer uses only that book; nothing is invented.</PageHeader>

      {/* Provider status */}
      <div className="mv-panel flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
        <span className={`h-2 w-2 rounded-full ${unavailable ? "bg-red-500" : "bg-emerald-400"}`} aria-hidden="true" />
        {unavailable ? (
          <><span className="font-semibold text-red-300">AI story understanding unavailable</span><span className="text-xs text-ink-500">{noAnswer ? NO_ANSWER : "No LLM provider configured"}</span></>
        ) : (
          <><span className="font-semibold text-ink-100">{active?.name}</span><span className="text-xs text-ink-500">Each question is one request, sent when you press Ask</span></>
        )}
      </div>

      {!givenManga && (
        <div className="mv-panel flex flex-wrap items-end gap-4 p-4" data-testid="ai-pick">
          <label className="min-w-0 flex-1 basis-64 text-sm font-medium text-ink-300">
            Manga
            <select className="mv-input mt-1.5 w-full" value={picked} onChange={(e) => {
              setPicked(e.target.value);
              setPickedPage(Math.max(1, books.find((x) => x.manga_id === e.target.value)?.current_page || 1));
            }}>
              <option value="">Select a manga…</option>
              {books.map((x) => <option key={x.manga_id} value={x.manga_id}>{x.title}</option>)}
            </select>
          </label>
          <label className="text-sm font-medium text-ink-300">
            Page{book ? ` (of ${book.total_pages})` : ""}
            <input type="number" min={1} max={book?.total_pages} value={pickedPage} disabled={!book} className="mv-input mt-1.5 block w-28"
              onChange={(e) => setPickedPage(Math.max(1, Math.min(book?.total_pages ?? 1, Number(e.target.value) || 1)))} />
          </label>
        </div>
      )}

      {loadingProviders && <div className="text-center py-4"><Skeleton className="w-48 h-4 mx-auto" /></div>}

      {/* Context */}
      <div className="flex flex-col gap-2">
        <label htmlFor="ai-context" className="text-sm font-medium text-ink-300">Additional context (optional)</label>
        <textarea
          id="ai-context"
          value={context}
          onChange={(e) => setContext(e.target.value)}
          className="mv-input w-full resize-y"
          placeholder="e.g. This is chapter 3, volume 2…"
          rows={2}
        />
      </div>

      {/* Chat history: oldest first, each answer under its question */}
      <div className="mv-panel max-h-[60vh] min-h-52 space-y-5 overflow-y-auto p-4 sm:p-6">
        {history.length === 0 ? (
          <p className="py-14 text-center text-sm text-ink-500">{mangaId ? "No conversation yet. Ask a question to get started." : "Select a manga above, then ask about it."}</p>
        ) : (
          <>
            {[...history].reverse().map((msg, i) => (
              <div key={i} className="space-y-2">
                <div className="ml-auto w-fit max-w-[90%] rounded-lg rounded-br-none bg-shu-600/25 px-4 py-2.5 text-sm text-ink-100"><span className="sr-only">You: </span>{msg.question}</div>
                <div className="w-fit max-w-[90%] whitespace-pre-line rounded-lg rounded-bl-none bg-ink-800 px-4 py-2.5 text-sm text-ink-200">
                  <span className="sr-only">Assistant: </span>{msg.provider_id === "none" ? "Assistant unavailable. " : ""}{msg.answer || "(no answer)"}
                </div>
                {msg.error && <p className="text-xs text-red-300">{msg.error}</p>}
              </div>
            ))}
            <div ref={messagesEndRef} />
          </>
        )}
      </div>

      {/* Input */}
      <div>
        <div className="flex gap-2">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void handleAsk(); } }}
            aria-label="Your question"
            className="mv-input min-w-0 flex-1 resize-none"
            placeholder={noAnswer ? "The app is not answering…" : unavailable ? "No AI provider configured…" : "Ask about this page or chapter…"}
            rows={2}
            disabled={unavailable || asking}
          />
          <button
            onClick={() => void handleAsk()}
            disabled={!question.trim() || unavailable || asking || !mangaId}
            className="mv-btn mv-btn-primary h-auto px-6"
          >
            {asking ? "Asking…" : "Ask"}
          </button>
        </div>
        <div className="flex flex-wrap gap-2 mt-2">
          {suggested.map((q) => (
            <button key={q} onClick={() => { setQuestion(q); void handleAsk(q); }} className="mv-btn mv-btn-ghost mv-btn-sm whitespace-normal text-left" disabled={unavailable || asking || !mangaId}>
              {q}
            </button>
          ))}
        </div>
      </div>

      {unavailable && !noAnswer && mangaId && (
        <div className="mv-note mv-note-warn">
          <h3 className="text-sm font-semibold text-kin-300 mb-1">No AI provider configured</h3>
          <p className="text-xs text-kin-200 mb-3">Story understanding requires an LLM provider. Without one, the panel stays honest: no plot, dialogue, or character details are invented.</p>
          <Link to="/settings" className="text-xs text-shu-400 underline">Configure AI provider in Settings</Link>
        </div>
      )}
    </div>
  );
}
