// Settings → Devices: the steps and the troubleshooting list. Always there, also
// while LAN mode is off: that is when they are needed first.
import { connectSteps, lanProblems } from "../lib/lanHelp";

const Code = ({ children }: { children: string }) => (
  <code className="mt-1 block select-all overflow-x-auto whitespace-pre-wrap break-words rounded bg-ink-950/70 px-2 py-1.5 font-mono text-xs text-ink-100">{children}</code>
);

export default function LanHelp({ url, port }: { url: string | null; port: string }) {
  return (
    <section aria-labelledby="lan-help-title" className="rounded-lg border border-ink-700/60 bg-ink-900/40 p-4" data-testid="lan-help">
      <h3 id="lan-help-title" className="text-base font-semibold text-ink-100">How to connect your phone or tablet</h3>
      <ol className="mt-3 list-decimal space-y-2.5 pl-5 text-sm text-ink-300 marker:text-ink-500">
        {connectSteps(url).map((s) => (
          <li key={s.title}>
            <span className="font-medium text-ink-100">{s.title}</span> {s.text}
            {s.code && <Code>{s.code}</Code>}
          </li>
        ))}
      </ol>
      <h4 className="mt-5 text-sm font-semibold text-ink-100">If it does not work</h4>
      <div className="mt-2 divide-y divide-ink-700/60 border-y border-ink-700/60">
        {lanProblems(port).map((p) => (
          <details key={p.id} data-testid={`lan-problem-${p.id}`}>
            <summary className="cursor-pointer py-2.5 text-sm text-ink-200 hover:text-ink-100">{p.title}</summary>
            <ul className="list-disc space-y-1.5 pb-3 pl-5 text-sm text-ink-300 marker:text-ink-500">
              {p.tips.map((t) => <li key={t}>{t}</li>)}
              {p.code?.map((c) => <li key={c} className="list-none"><Code>{c}</Code></li>)}
            </ul>
          </details>
        ))}
      </div>
    </section>
  );
}
