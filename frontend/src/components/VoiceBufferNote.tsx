// How much speech is ready to be heard, said the same way in every reader.
// Only generated audio is counted (lib/voiceStore); a browser voice's length is
// an estimate and is called one.
import { useEffect, useState } from "react";
import { useNarration } from "../contexts/NarrationContext";
import type { VoiceBuffer } from "../lib/voiceStore";

const said = (s: number) => (s < 60 ? `${Math.round(s)} s` : `${Math.floor(s / 60)} min ${Math.round(s % 60)} s`);

export function VoiceBufferNote({ on, className = "" }: { on: boolean; className?: string }) {
  const { voiceBuffer } = useNarration();
  const [b, setB] = useState<VoiceBuffer | null>(null);
  useEffect(() => {
    if (!on) { setB(null); return; }
    const look = () => setB(voiceBuffer());
    look();
    const t = window.setInterval(look, 1000);
    return () => window.clearInterval(t);
  }, [on, voiceBuffer]);
  if (!on || !b) return null;
  return (
    <span className={`text-xs text-ink-400 ${className}`} data-testid="voice-buffer" data-seconds={b.playable} data-ready={b.ready}
      data-making={b.making} data-waiting={b.waiting} data-estimated={b.estimated}
      title={b.waiting + b.making ? `The voice for ${b.waiting + b.making} more part(s) is being prepared (about ${b.toMake} s of work on this PC).` : undefined}>
      {b.estimated ? "about " : ""}{said(b.playable)} ready to hear
    </span>
  );
}
