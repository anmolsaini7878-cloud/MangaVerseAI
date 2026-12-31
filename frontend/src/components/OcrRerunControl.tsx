import { Icon } from "./ui/Icon";
import { useCallback, useEffect, useState } from "react";
import { cancelOcrRerun, getOcrRerun, startOcrRerun, type OcrRerunJob } from "../services/apiClient";

/** "Re-run OCR" for one book: confirmation, live progress, cancel, resume. */
export function OcrRerunControl({ mangaId, title }: { mangaId: string; title: string }) {
  const [job, setJob] = useState<OcrRerunJob>({ state: "none" });
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    getOcrRerun(mangaId).then(setJob).catch(() => undefined);
  }, [mangaId]);

  useEffect(() => { refresh(); }, [refresh]);
  useEffect(() => {
    if (job.state !== "running") return;
    const t = setInterval(refresh, 1500);
    return () => clearInterval(t);
  }, [job.state, refresh]);

  const start = async (resume: boolean) => {
    if (!resume) {
      const plan = job.plan;
      let langNote = !plan ? "" : plan.automatic ? "The language of every page is found automatically."
        : `OCR languages: ${plan.lang} (chosen for this book or in Settings).`;
      if (plan?.automatic && plan.japanese_likely && !plan.jpn_installed) {
        langNote += "\n\n⚠ This book looks Japanese / right-to-left, but the Japanese OCR model (jpn) is not installed, " +
          "so Japanese text cannot be read. Nothing is downloaded automatically. Continue anyway?";
      } else if (plan?.japanese_likely && !plan.jpn_configured && !plan.automatic) {
        langNote += plan.jpn_installed
          ? "\n\n⚠ This book looks Japanese / right-to-left, but Japanese OCR (jpn) is not in your OCR languages, " +
            "so Japanese text will not be read correctly. Cancel and set Settings → OCR language to Automatic, or continue anyway."
          : "\n\n⚠ This book looks Japanese / right-to-left, but the Japanese OCR language pack (jpn) is not installed " +
            "or selected, so Japanese text will not be read. Nothing is downloaded automatically. Continue anyway?";
      }
      if (!window.confirm(
        `Re-run OCR for every page of “${title}”?\n\n${langNote}\n\nPages are refreshed one by one in the background. ` +
        "A page that fails keeps its old OCR, and pages you corrected by hand are skipped. " +
        "Reading progress, stories and audio are not changed.")) return;
    }
    setError(null);
    try {
      setJob(await startOcrRerun(mangaId, resume));
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
      refresh();
    }
  };

  const total = job.total ?? 0;
  const processed = (job.done_pages?.length ?? 0) + (job.skipped_corrected?.length ?? 0) + (job.kept_old?.length ?? 0)
    + Object.keys(job.failed ?? {}).length;
  const failed = Object.keys(job.failed ?? {}).length;
  const label: Record<string, string> = {
    running: "Re-running OCR", interrupted: "OCR re-run interrupted", completed: "OCR re-run completed",
    completed_with_errors: "OCR re-run finished with failed pages", cancelled: "OCR re-run cancelled", error: "OCR re-run stopped",
  };

  return (
    <div className="min-w-0 text-xs text-ink-300" data-testid="ocr-rerun">
      {job.state === "running" ? (
        <div className="flex items-center gap-2">
          <span className="flex-1" role="status">
            {label.running}: {processed} / {total}{job.current_page ? ` · page ${job.current_page}` : ""}
          </span>
          <button onClick={() => void cancelOcrRerun(mangaId).then(refresh)} className="min-h-8 rounded border border-ink-600 px-2 hover:bg-ink-800">Cancel</button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-2">
          <button onClick={() => void start(false)} className="-ml-2 inline-flex min-h-9 items-center gap-1.5 rounded-lg px-2 text-ink-400 hover:bg-white/5 hover:text-white" title="Refresh this book's OCR with the latest reading-order logic"><Icon name="ocr" className="h-4 w-4" /> Re-run OCR</button>
          {(job.state === "interrupted" || job.state === "cancelled" || job.state === "completed_with_errors" || job.state === "error") && (
            <button onClick={() => void start(true)} className="min-h-8 rounded border border-kin-500/50 px-2 text-kin-200 hover:bg-kin-900/30"
              title="Continue with the pages not refreshed yet (failed pages are retried)">↻ Resume</button>
          )}
        </div>
      )}
      {job.state !== "none" && job.state !== "running" && (
        <p className="mt-1 text-ink-400" role="status">
          {label[job.state]} — {job.done_pages?.length ?? 0} refreshed
          {job.skipped_corrected?.length ? `, ${job.skipped_corrected.length} hand-corrected kept` : ""}
          {job.kept_old?.length ? `, ${job.kept_old.length} without readable text (old OCR kept)` : ""}
          {failed ? `, ${failed} failed (old OCR kept)` : ""} of {total}.
        </p>
      )}
      {job.state !== "none" && job.state !== "running" && (job.done_pages?.length ?? 0) > 0 && (
        <p className="mt-1 text-ink-400" data-testid="ocr-rerun-narration-note">
          Narration and audio already made for this book were kept unchanged and may still follow the old OCR
          and reading order. Pages narrated from now on use the refreshed OCR.
        </p>
      )}
      {job.state !== "running" && job.plan?.japanese_likely && !job.plan.jpn_configured && !(job.plan.automatic && job.plan.jpn_installed) && (
        <p className="mt-1 text-kin-300" role="note" data-testid="ocr-rerun-lang-warning">
          {job.plan.jpn_installed
            ? `OCR is set to always use ${job.plan.lang}, so Japanese text is not read. Settings → OCR language → Automatic reads every page in its own language.`
            : "The Japanese OCR model (jpn) is not installed, so Japanese text cannot be read."}
        </p>
      )}
      {error && <p className="mt-1 text-red-300" role="alert">{error}</p>}
    </div>
  );
}
