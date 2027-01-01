"""Lets a speech recogniser listen to the offline voice of a running app (a check for
developers; the app itself never uses this recogniser):

    python -m pip install faster-whisper==1.2.1
    python tests/check_voice_heard.py http://127.0.0.1:5173

Whisper (OpenAI, MIT) is a listener that has not seen the text. What it writes down shows that the
words can be understood. It does NOT show that the voice sounds natural or that every name is
said the way a person would: only people can judge that."""
from __future__ import annotations

import difflib
import io
import json
import re
import sys
import unicodedata
import urllib.request
import wave

import numpy as np

LEAST = {"en": 0.90, "hi": 0.80}
LINES = {
    "en": ["He opened the old wooden door and looked into the dark room.", "Where did you hide the letter? I have searched the whole house.",
           "The rain stopped in the morning, and the village was quiet again."],
    "hi": ["वह धीरे से दरवाज़ा खोलता है और अंधेरे कमरे में देखता है।", "तुम इतनी रात को कहाँ जा रहे हो? मुझे अपने भाई को ढूँढना है।",
           "सुबह बारिश रुक गई और पूरा गाँव फिर से शांत हो गया।"],
}


def plain(s: str) -> str:
    """Letters only. In Hindi the dot of a borrowed sound and the two nasal signs are spelled either way."""
    s = unicodedata.normalize("NFD", s.lower()).replace("\u093c", "").replace("\u0901", "\u0902")
    return re.sub(r"[\s\W_]+", "", s) if s.isascii() else re.sub(r"[\s।,.?!\"'-]+", "", s)


def samples(wav: bytes) -> np.ndarray:
    """The sound as the recogniser wants it: one channel, 16,000 numbers a second."""
    with wave.open(io.BytesIO(wav)) as w:
        assert w.getsampwidth() == 2
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2").reshape(-1, w.getnchannels()).mean(axis=1) / 32768
        rate = w.getframerate()
    return np.interp(np.arange(0, len(x) / rate, 1 / 16000), np.arange(len(x)) / rate, x).astype(np.float32)


def main(web: str) -> int:
    from faster_whisper import WhisperModel

    ear = WhisperModel("large-v3-turbo", device="cpu", compute_type="int8")
    bad = 0
    for lang, lines in LINES.items():
        for voice in ("charvi", "satvik"):
            for text in lines:
                body = json.dumps({"text": text, "language": lang, "voice": voice}).encode()
                r = urllib.request.Request(web + "/api/tts/mithi/synthesize", body, {"Content-Type": "application/json", "Origin": web})
                with urllib.request.urlopen(r, timeout=300) as x:  # noqa: S310 - this computer
                    made = json.loads(x.read())
                with urllib.request.urlopen(web + made["audio_url"], timeout=60) as x:  # noqa: S310
                    sound = x.read()
                heard = " ".join(p.text.strip() for p in ear.transcribe(samples(sound), language=lang, beam_size=5)[0])
                right = difflib.SequenceMatcher(None, plain(text), plain(heard), autojunk=False).ratio()
                good = right >= LEAST[lang]
                bad += not good
                print(f"{'ok  ' if good else 'FAIL'} {lang} {voice} {right:.0%} ({made['duration_seconds']} s)\n       said:  {text}\n       heard: {heard}", flush=True)
    print(f"\n{bad} not understood" if bad else "\nEvery line was understood.")
    return 1 if bad else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    sys.exit(main(sys.argv[1].rstrip("/")))
