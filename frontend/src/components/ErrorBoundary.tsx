// A screen that fails to draw shows what happened and a way back. Without this
// one error in any screen left the whole window blank.
import { Component, type ErrorInfo, type ReactNode } from "react";
import { BlankPanels } from "./ui/EmptyState";

export class ErrorBoundary extends Component<{ children: ReactNode; resetKey?: string }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error, info: ErrorInfo) { console.error("Screen error:", error, info.componentStack); }
  componentDidUpdate(prev: { resetKey?: string }) {
    if (this.state.error && prev.resetKey !== this.props.resetKey) this.setState({ error: null });
  }
  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div role="alert" data-testid="screen-error" className="mx-auto flex max-w-lg flex-col items-center gap-3 p-10 text-center text-ink-400">
        <BlankPanels />
        <h1 className="mv-display text-2xl text-white">This screen could not be shown</h1>
        <p className="text-sm">Your library, reading place and settings are saved on this computer and were not touched.</p>
        <p className="mv-inset max-w-full break-words p-3 text-left font-mono text-xs text-red-300">{error.message || String(error)}</p>
        <div className="flex flex-wrap justify-center gap-2">
          <button className="mv-btn mv-btn-primary" onClick={() => this.setState({ error: null })}>Try again</button>
          <a className="mv-btn mv-btn-ghost" href="/">Go to Home</a>
        </div>
      </div>
    );
  }
}
