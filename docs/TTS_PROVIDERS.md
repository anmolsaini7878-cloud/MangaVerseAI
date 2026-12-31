# Free TTS providers — research and integration decisions

Researched on 2026-12-07. Licences change, so re-check the linked sources
before you ship or redistribute anything. **This document is not legal advice.**
The project owner must approve the final licensing position.

## Summary

| Engine | Status in MangaVerseAI | Cost label | Licence (code / voices) | Hindi | Windows here | Phones |
|---|---|---|---|---|---|---|
| Browser SpeechSynthesis | **Built in, default** | Free · device voices | OS / browser | If the device has a Hindi voice | Yes | Yes (phone's own voices) |
| Mithi v2 Flash | **Built in (already installed), now working** | Free · offline | Apache-2.0 (weights + code); espeak-ng data GPL-3.0 | Yes (+ en and 9 Indic languages) | Yes, via ONNX Runtime | Yes: audio is generated on the PC and streamed in LAN mode |
| Piper | Optional adapter, detection only | Free · offline | Engine **GPL-3.0** (piper1-gpl; the MIT rhasspy/piper is archived); **each voice has its own licence** | Some voices are **non-commercial** | Not verified | Through the PC (LAN) |
| Kokoro-82M (standalone) | Optional adapter, detection only | Free · offline | Weights Apache-2.0; kokoro-onnx MIT; espeak-ng GPL-3.0 | Partial (Hindi via espeak-ng; mostly English-trained) | Not verified | Through the PC (LAN) |
| Coqui TTS / XTTS-v2 | **Not integrated** | — | Fork code MPL-2.0 (idiap); **XTTS-v2 weights under CPML (non-commercial)** | XTTS has Hindi | PyTorch is blocked on this machine (see below) | — |
| Gemini TTS | **Not present in the code** | Free tier, limited | Google terms | — | — | — |

No paid provider is registered. The app never switches to one, and it never switches engine silently. If a chosen engine is unavailable, Story Mode falls back to the free device voice and says so.

## Findings per engine

### Mithi v2 Flash (already installed)
- Licence: Apache-2.0, per `models/mithi-v2-flash/LICENSE` and the model card. It credits Kokoro-82M (Apache-2.0), the Maya normaliser (Apache-2.0) and indic-bert (MIT). Phonemisation uses espeak-ng data, which is GPL-3.0.
- **Problem found and fixed:** on this PC, Windows Smart App Control blocks an unsigned DLL that the PyTorch path loads through `transformers` → `kernels`. The error was `DLL load failed ... An Application Control policy has blocked this file`. Mithi narration therefore could not produce audio.
  - The repo already contained an ONNX Runtime engine (`backend/vendor_mithi`), but it was not wired in. Its vendored files also had two packages flattened into single `.py` files, so it could not import. The files were byte-identical to the release sources and were only moved into place.
  - `mithi_service` now falls back to ONNX Runtime (Microsoft-signed DLLs) and reports `engine_device: "cpu-onnx"` plus a note. You can also force this path with `MANGAVERSE_MITHI_BACKEND=onnx`.
- **Measured on this PC (CPU, ONNX):**
  - A 1.9 s English sentence took about 0.8–1.0 s to generate.
  - The first Hindi sentence took about 9 s, which includes one-time warm-up.
  - The output was real 24 kHz WAV, and the result was cached for reuse.
- Controls:
  - Speed is the browser's pitch-preserving playback rate (0.5–2×); the model itself has no speed input.
  - Volume is supported.
  - Pitch is **not supported** and is not faked.
  - The 10 voices carry gender presentation as labelled by the model authors, all with an Indian accent.

### Piper
- The maintained repository is `OHF-Voice/piper1-gpl`, licensed GPL-3.0. The original MIT `rhasspy/piper` was archived in Oct 2025.
- Every voice inherits its **training dataset's** licence:
  - `en_US-lessac-*` comes from the Blizzard 2013 corpus and is **non-commercial**.
  - `hi_IN-pratham` and `hi_IN-priyamvada` have model cards that cite CC BY-NC-SA 4.0, which is **non-commercial**, even though the repository metadata says MIT. That conflict was still open on Hugging Face.
  - `hi_IN-rohan` uses the IIT Madras Indic TTS licence, whose conditions apply.
  - Some voices (for example LJSpeech-based ones) are reported as public domain. Verify each voice's MODEL_CARD.
- Decision: there is a **detection-only adapter**, and nothing is downloaded automatically. A voice dropped into `models/piper/` is unusable until its licence is confirmed: the owner must add `"mangaverse_license_confirmed": "<licence>"` to the voice's `.onnx.json`.
- The adapter stays disabled until it is verified on this PC. The `piper-tts` wheel ships native code, which may also be blocked by Smart App Control.

### Kokoro-82M
- The weights are Apache-2.0, kokoro-onnx is MIT, and it depends on espeak-ng (GPL-3.0).
- It covers English (US/UK) well. Other languages are partial and need espeak-ng.
- Mithi already uses Kokoro's decoder for Hindi and English, so a standalone Kokoro mainly adds US/UK English voices.
- It is a detection-only adapter. The model files are about 80–330 MB and are not downloaded without the owner's consent.

### Coqui TTS
- The original `coqui-ai/TTS` is unmaintained. Its fork `idiap/coqui-ai-TTS` (PyPI `coqui-tts`) is maintained, and its code is reported as MPL-2.0.
- XTTS-v2, the main multilingual and Hindi-capable model, is under the **Coqui Public Model License, which is non-commercial**.
- Coqui needs PyTorch, which Smart App Control blocks here.
- **Rejected:** a non-commercial licence clashes with open-source distribution, it would add heavy dependencies, and it would not run reliably on this machine.

### Phones (Android / iPhone)
- The PWA uses the phone's own browser voices.
- In LAN mode the phone can also play Mithi audio generated on the PC. The audio is a WAV over the same origin, so no model runs on the phone.
- Native on-device engines (for example sherpa-onnx, Apache-2.0, which runs Piper/Kokoro models on Android and iOS) would need a native app. They are out of scope for this web app.

## Architecture

### Backend registry: `backend/tts_providers.py`
- Each provider reports the following fields:
  - `cost`: free-offline / free-browser / limited-free / paid
  - `runs_on`: client / server
  - `license`
  - `languages`
  - `voices`, with gender presentation and accent where the engine exposes them
  - real `controls`: speed / pitch / volume
  - `available`, plus `reasons` when it is not available
- `resolve_choice()` falls back **only** to the free browser voice and reports that it did.

### API
- `GET /api/tts/providers`
- `GET /api/tts/providers/{id}`
- `POST /api/tts/resolve`
- The existing `/api/tts/mithi/*` endpoints are unchanged.

### Frontend
- `NarrationContext` is the single facade, so Story Mode does not depend on any specific engine.
- `VoiceControls` shows only the controls that are real for the active engine.

### Continuous Story Mode
- It advances only on a natural `playing → idle` transition.
- An engine error reports `stopped`, so a page that was never heard is never skipped. The rule lives in `lib/narrationFlow.ts` and is unit-tested.

## Adding a provider
1. Add a builder in `tts_providers.py` that returns the fields above, with honest `reasons`.
2. Add a server synthesis endpoint (or a client narrator) and a narrator class with the same `speak / pause / resume / stop` contract. Report errors as `stopped`.
3. Keep `available: false` until real audio generation, playback, interruption and Story Mode advance have been tested on the target machine.

## Sources
- Piper GPL relicensing and archive: https://github.com/OHF-Voice/piper1-gpl , https://github.com/rhasspy/piper/discussions/271
- Piper Hindi voice cards and licensing discussion: https://huggingface.co/rhasspy/piper-voices/blob/main/hi/hi_IN/pratham/medium/MODEL_CARD , https://huggingface.co/rhasspy/piper-voices/blob/main/hi/hi_IN/rohan/medium/MODEL_CARD , https://huggingface.co/rhasspy/piper-voices/discussions/115
- Lessac (Blizzard 2013) licence: https://www.cstr.ed.ac.uk/projects/blizzard/2013/lessac_blizzard2013_software/license.html
- Kokoro-82M: https://huggingface.co/hexgrad/Kokoro-82M , https://github.com/hexgrad/kokoro , https://github.com/thewh1teagle/kokoro-onnx
- Coqui: https://github.com/idiap/coqui-ai-TTS , https://pypi.org/project/coqui-tts/ , https://github.com/coqui-ai/TTS/discussions/4145
- sherpa-onnx: https://github.com/k2-fsa/sherpa-onnx
- Mithi: https://huggingface.co/Oomni/mithi-v2-flash
