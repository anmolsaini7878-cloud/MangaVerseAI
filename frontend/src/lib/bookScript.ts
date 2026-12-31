// Books narration flow: split a paragraph into narration and quoted dialogue
// so the browser voice can pause and change pace between them (the same
// performer Story Mode uses). Words are never changed or reordered, and no
// speaker is invented: dialogue parts have speaker null.
import type { ScriptPart } from "./delivery";

const PAIRS: Record<string, string> = { "“": "”", '"': '"', "「": "」", "『": "』", "«": "»" };

export function paragraphScript(text: string): ScriptPart[] {
  const parts: ScriptPart[] = [];
  let buf = "";
  let i = 0;
  const push = (kind: "narration" | "dialogue", t: string) => {
    if (t.trim()) parts.push({ speaker: null, text: t.trim(), kind });
  };
  while (i < text.length) {
    const open = text[i];
    const close = PAIRS[open];
    if (close) {
      const end = text.indexOf(close, i + 1);
      if (end > i) {
        push("narration", buf);
        buf = "";
        push("dialogue", text.slice(i, end + 1));
        i = end + 1;
        continue;
      }
    }
    buf += open;
    i += 1;
  }
  push("narration", buf);
  return parts;
}
