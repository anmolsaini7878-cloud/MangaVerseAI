// The checks saved with a narration, readable on any screen (tap to open).
export default function NarrationWarnings({ warnings, testId = "narration-warnings" }: {
  warnings: readonly string[];
  testId?: string;
}) {
  if (!warnings.length) return null;
  return (
    <details data-testid={testId} className="text-xs text-kin-300">
      <summary className="cursor-pointer select-none">
        ⓘ {warnings.length} automatic check{warnings.length > 1 ? "s" : ""} to review on this narration (it plays
        normally; nothing was changed; tap to see)
      </summary>
      <ul className="mt-1 list-disc space-y-0.5 pl-5 text-kin-200">
        {warnings.map((w, i) => <li key={i}>{w}</li>)}
      </ul>
    </details>
  );
}
