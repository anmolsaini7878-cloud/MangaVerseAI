"""Pronunciation probe (measurement tool, not a unit test).

For a representative Hindi narration set, shows what the local Mithi engine
will actually say BEFORE and AFTER the shared pronunciation layer
(frontend prepareSpeech: dictionary + automatic names + Hindi speech rules),
as the engine's own phonemes. This checks TEXT normalisation only: whether
audio then sounds natural still needs listening with the real voices.

Usage:  python -m tests.pron_probe            (needs the Mithi model installed)
Reads models/mithi-v2-flash/config.json; writes nothing; no network.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "vendor_mithi"))
sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]

# (category, source language of the names or None, Hindi narration text)
SET = [
    ("difficult Hindi words", None, "उसने ज़िंदगी में पहली बार ऐसा ख़ौफ़नाक दृश्य देखा, और उसकी आँखें फटी रह गईं।"),
    ("Hindi-English mix", None, "उसकी confident मुस्कान देखकर सबको लगा कि mission आसान है।"),
    ("English names in Hindi", None, "John और Emily ने दरवाज़ा खोला।"),
    ("Japanese names", "ja", "Makoto-kun ने Tanaka-san से कहा कि वह कल आएगा।"),
    ("Chinese names", "zh", "Xiao Yan ने Mei को देखा और मुस्कुराया।"),
    ("Korean names", "ko", "Taejin Kwon ने Jinwoo-nim के सामने सिर झुकाया।"),
    ("fantasy terms", None, "S-rank hunter ने dungeon के boss को हराया और guild लौट आया।"),
    ("numbers & abbreviations", None, "Dr. Kim 3 km दूर थे, HP 50% बचा था और 60 km/h की रफ़्तार थी।"),
]


def prepared(items: list[dict]) -> list[str]:
    js = (
        "import('./src/lib/speechHints.ts').then(m => {"
        " const items = JSON.parse(process.argv[1]);"
        " console.log(JSON.stringify(items.map(x => m.prepareSpeech(x.text, 'hi', x.entries))));"
        "})"
    )
    out = subprocess.run(["node", "-e", js, json.dumps(items, ensure_ascii=False)], cwd=ROOT / "frontend",
                         capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(out.stdout)


def main() -> None:
    from mithi_tts import frontend as fe

    fe.configure(str(ROOT / "models" / "mithi-v2-flash"))
    sys.path.insert(0, str(ROOT))
    from backend import speech_names

    items = [{"text": t, "entries": speech_names.auto_entries([t], lang, "hi")} for _, lang, t in SET]
    after = prepared(items)
    for (cat, _, t), a in zip(SET, after):
        print(f"== {cat}")
        print(f"  text      : {t}")
        if a != t:
            print(f"  voice gets: {a}")
        print(f"  before    : {fe.phonemes(t, 'hi')[1]}")
        if a != t:
            print(f"  after     : {fe.phonemes(a, 'hi')[1]}")
        else:
            print("  after     : (unchanged: already said correctly or nothing reliable to change)")


if __name__ == "__main__":
    main()
