// Mithi character voices ("casting"): which of Mithi's 10 built-in voices
// speaks each part of a performed page. Pure and unit-tested.
//
// Rules:
// - Narration (and sfx) always uses the narrator voice the user chose.
// - A character uses the user's explicit choice for that character if valid.
// - Otherwise a stable automatic voice is picked from the name (same name ->
//   same voice on every page). Two characters on one page never share a voice,
//   and a character never gets the narrator's voice (while voices remain).
// - Gender is NOT guessed from names: the automatic pick is name-hash based.
//   Users who want a specific (e.g. male/female) voice set it per character.
import type { ScriptPart } from "./delivery.ts";

export const MITHI_VOICE_IDS = [
  "satvik", "anirban", "nakul", "vasant", "siddhant",
  "charvi", "ahana", "vaidehi", "malini", "jahnavi",
] as const;

export interface CastLine {
  text: string;
  speaker: string | null;
  voice: string;
}

function hash(s: string): number {
  let h = 0x811c9dc5;
  for (const ch of s) {
    h ^= ch.codePointAt(0)!;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h;
}

export const normSpeaker = (s: string | null | undefined) => (s ?? "").trim().toLowerCase();

export function castParts(
  parts: ScriptPart[],
  narratorVoice: string,
  mapping: Record<string, string> = {},
): CastLine[] {
  const valid = new Set<string>(MITHI_VOICE_IDS);
  const narrator = valid.has(narratorVoice) ? narratorVoice : "charvi";
  const userMap = new Map<string, string>();
  for (const [k, v] of Object.entries(mapping)) if (valid.has(v)) userMap.set(normSpeaker(k), v);

  const assigned = new Map<string, string>();
  const used = new Set<string>([narrator, ...userMap.values()]);
  const voiceFor = (speaker: string): string => {
    const key = normSpeaker(speaker);
    if (userMap.has(key)) return userMap.get(key)!;
    if (assigned.has(key)) return assigned.get(key)!;
    let i = hash(key) % MITHI_VOICE_IDS.length;
    for (let n = 0; n < MITHI_VOICE_IDS.length && used.has(MITHI_VOICE_IDS[i]); n++) i = (i + 1) % MITHI_VOICE_IDS.length;
    const v = MITHI_VOICE_IDS[i];
    assigned.set(key, v);
    used.add(v);
    return v;
  };

  const out: CastLine[] = [];
  for (const p of parts) {
    const text = (p.text ?? "").trim();
    if (!text) continue;
    const kind = p.kind ?? (p.speaker ? "dialogue" : "narration");
    const isCharacter = (kind === "dialogue" || kind === "thought") && !!normSpeaker(p.speaker);
    out.push({ text, speaker: isCharacter ? p.speaker!.trim() : null, voice: isCharacter ? voiceFor(p.speaker!) : narrator });
  }
  return out;
}

/** Distinct character names in a script, in order of first appearance. */
export function speakersIn(parts: ScriptPart[]): string[] {
  const seen = new Map<string, string>();
  for (const p of parts) {
    const kind = p.kind ?? (p.speaker ? "dialogue" : "narration");
    const k = normSpeaker(p.speaker);
    if (k && (kind === "dialogue" || kind === "thought") && !seen.has(k)) seen.set(k, p.speaker!.trim());
  }
  return [...seen.values()];
}
