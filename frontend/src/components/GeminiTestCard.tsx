// The result of "Test connection": what was asked, how long it took, and who
// ended it. Only a real answer from Google is shown as working.
import { lastAnswerText, originText, seconds, type LastAnswer } from "../lib/modelStatus";
import type { GeminiTestResult } from "../services/apiClient";

export function GeminiTestCard({ r, last }: { r: GeminiTestResult; last?: LastAnswer }) {
  const took = seconds(r.ms);
  const slow = r.ok && (r.ms ?? 0) >= 20000;
  const before = r.ok ? "" : lastAnswerText(last);
  return (
    <div
      role="status"
      data-testid="gemini-test-result"
      className={`mt-3 rounded-lg border p-3 text-xs ${r.ok ? "border-green-500/40 bg-green-900/15" : "border-kin-500/40 bg-kin-900/15"}`}
    >
      <p className={`text-sm font-semibold ${r.ok ? "text-green-300" : "text-kin-300"}`}>
        {r.ok ? "Connected: Gemini answered" : r.title || "The test did not succeed"}
      </p>
      <p className="mt-1 text-ink-300">
        {r.model && <span className="font-mono">{r.model}</span>}
        {took && <span>{r.model ? " · " : ""}{r.ok ? "answered" : "ended"} after {took}</span>}
      </p>
      {slow && <p className="mt-1 text-kin-300">That is slow for one word: Google is busy, so narration will take longer too.</p>}
      {!r.ok && (
        <div className="mt-1 space-y-1 text-ink-300">
          {originText(r.origin, r.http) && <p>{originText(r.origin, r.http)}</p>}
          {r.temporary && r.origin !== "app" && <p>It says nothing against your key or this model. Your settings are unchanged.</p>}
          {before && <p>{before}</p>}
          {r.solution && <p>{r.solution}</p>}
          {r.error && (
            <details className="text-ink-500">
              <summary className="cursor-pointer">Technical details</summary>
              <p className="mt-1 break-all">{r.error}</p>
            </details>
          )}
        </div>
      )}
    </div>
  );
}
