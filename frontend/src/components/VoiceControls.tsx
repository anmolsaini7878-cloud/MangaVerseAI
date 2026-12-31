// Speed / pitch / volume controls shared by every narration engine.
// A control is only shown as adjustable when the active engine really
// supports it; otherwise the honest reason is shown instead.
import { useNarration } from "../contexts/NarrationContext";

function Slider(props: {
  label: string;
  min: number;
  max: number;
  step: number;
  value: number;
  onChange: (v: number) => void;
  format: (v: number) => string;
}) {
  const id = `vc-${props.label.toLowerCase()}`;
  return (
    <div className="flex items-center gap-2">
      <label htmlFor={id} className="w-14 text-xs text-ink-400">
        {props.label}
      </label>
      <input
        id={id}
        type="range"
        min={props.min}
        max={props.max}
        step={props.step}
        value={props.value}
        onChange={(e) => props.onChange(Number(e.target.value))}
        className="h-1 flex-1 cursor-pointer appearance-none rounded-lg bg-ink-700 accent-shu-500"
      />
      <span className="w-12 text-center text-xs text-ink-300">{props.format(props.value)}</span>
    </div>
  );
}

export default function VoiceControls() {
  const { engine, rate, setRate, pitch, setPitch, pitchSupported, volume, setVolume, speedNote } =
    useNarration();
  const browser = engine === "browser";
  return (
    <div className="flex flex-col gap-2" aria-label="Voice controls">
      <Slider
        label="Speed"
        min={browser ? 0.25 : 0.5}
        max={browser ? 4 : 2}
        step={0.05}
        value={browser ? rate : Math.max(0.5, Math.min(2, rate))}
        onChange={setRate}
        format={(v) => `${v.toFixed(2)}×`}
      />
      {pitchSupported ? (
        <Slider label="Pitch" min={0.5} max={2} step={0.05} value={pitch} onChange={setPitch} format={(v) => v.toFixed(2)} />
      ) : (
        <div className="text-[11px] text-ink-500">Pitch: not supported by this voice engine (not faked).</div>
      )}
      <Slider
        label="Volume"
        min={0}
        max={1}
        step={0.05}
        value={volume}
        onChange={setVolume}
        format={(v) => `${Math.round(v * 100)}%`}
      />
      {!browser && <div className="text-[11px] italic text-ink-500">{speedNote}</div>}
    </div>
  );
}
