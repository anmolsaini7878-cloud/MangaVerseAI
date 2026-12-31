# Kokoro-82M evaluation (no model downloaded)

Date: 2026-12-07. Machine: AMD Ryzen 7 7445HS (6 cores / 12 threads), 15.2 GB RAM, RTX 3050 6 GB, Windows 11 with Smart App Control (SAC) on. Python 3.11.9.

Only small metadata was fetched (PyPI / Hugging Face / GitHub APIs). **Nothing was downloaded or installed.**

## 1. What would be downloaded (pick one model + the voice pack)

| File | Source | Size | Licence |
|---|---|---|---|
| `kokoro-v1.0.int8.onnx` (**recommended**: quantized, CPU) | github.com/thewh1teagle/kokoro-onnx release `model-files-v1.0` | **92.4 MB** | Apache-2.0 (weights, hexgrad/Kokoro-82M) |
| `kokoro-v1.0.fp16.onnx` | same release | 177.5 MB | Apache-2.0 |
| `kokoro-v1.0.onnx` (fp32, best quality) | same release | 325.5 MB | Apache-2.0 |
| `voices-v1.0.bin` (all 54 voices) | same release | **28.2 MB** | Apache-2.0 |
| Alternative: `onnx-community/Kokoro-82M-v1.0-ONNX` | Hugging Face | 86–326 MB per variant; voices 0.5 MB each | Apache-2.0 |

Recommended minimum: **~121 MB** (int8 model plus voices). It is optional and only downloaded after you click.

## 2. Code and runtime dependencies (checked individually)

| Component | Version | Licence | Status here |
|---|---|---|---|
| `kokoro-onnx` (inference wrapper) | 0.6.1 | MIT (repo) | Not installed. Pure-Python wheel (~20 KB), so SAC does not gate it |
| `onnxruntime` | 1.32.0 | MIT | **Installed, works under SAC** (Microsoft-signed) |
| `numpy` | 2.4.6 (≥2.0.2 needed) | BSD-3 | Installed |
| `espeakng-loader` (ships `espeak-ng.dll` + data) | 0.2.4 | MIT wrapper; espeak-ng **GPL-3.0** | **Installed, the DLL loads under SAC** (tested) |
| `phonemizer` | needs ≥3.4.0 | GPL-3.0 | ⚠ The venv has `phonemizer-fork` 3.3.2, which Mithi uses. Installing kokoro-onnx would pull a second phonemizer package that provides the same module and could break Mithi |

**Recommendation:** do **not** pip-install `kokoro-onnx`. Its inference logic is small (MIT), so MangaVerseAI can run the Kokoro ONNX model with the already-installed onnxruntime and phonemizer. That avoids the dependency conflict and adds **zero new native code**. The download is then only the model and voice files (data).

## 3. Smart App Control compatibility (tested, nothing bypassed)
- `espeak-ng.dll` loaded through espeakng-loader. It phonemized English (`ðˈɛn hiː slˈoʊli tˈɜːnd…`) and Hindi (`ʋˌəh dʰˈiːɾeː seː…`). ✅
- onnxruntime CPU provider loads. ✅
- The model and voices are data files, which SAC does not evaluate.
- Not testable without the download: the model loading in onnxruntime. That is the same mechanism as the Mithi graphs, which load fine.

## 4. Performance (proxy; Kokoro itself not measured)
Mithi on ONNX Runtime runs Kokoro-82M's own text encoder and iSTFTNet decoder graphs, plus extra Hindi prosody models. Measured on this PC:
- English: 3.40 s of audio generated in 1.35 s (**0.40× real time**).
- Hindi: 4.83 s of audio generated in 2.15 s (**0.45× real time**).
- Engine RAM: about **+930 MB** (process peak about 1.17 GB). Load time is 6.7 s.

Expected for plain Kokoro int8: same or faster, and less RAM than Mithi, because it has no indic-bert or prosody writer. **This is an estimate**; I will measure it after download.

## 5. Languages and voices (from the official voice list)
- **54 voices**:
  - American English 20
  - British English 8
  - Hindi **4** (`hf_alpha`, `hf_beta`, `hm_omega`, `hm_psi`)
  - Spanish, French, Italian, Japanese, Mandarin and Brazilian Portuguese
- Gender presentation is encoded in the voice id (f/m).
- The model card lists only English as its primary language. Kokoro is mostly English-trained, and non-English quality is described as partial.
- **Hindi risk found:** espeak-ng renders ड़ as `r.` (`मुड़ा` → `mˈʊr.aː`). Mithi corrects nukta and matra errors before synthesis. Plain Kokoro would not, so Hindi narration may mispronounce some words.

## 6. Conclusion
| Need | Best engine |
|---|---|
| Hindi narration | **Mithi** (already installed, trained for Hindi, working) |
| English with US/UK accents, more voices, smaller and faster | **Kokoro int8** (≈121 MB) |
| Other European languages, very fast | Piper (secondary; GPL engine, per-voice licences, native wheel needs a SAC test) |

Kokoro is worth adding as an **optional English voice pack**. It is not a replacement for Mithi's Hindi, and never a replacement for Gemini narration or the browser voices.

## 7. What happens if you approve
1. Settings → Voice Engines → Kokoro → "Download (121 MB)". The button shows the exact files, sizes and licences first.
2. Files are fetched from the official GitHub release into `models/kokoro/` and SHA-256 checked. Nothing else is installed.
3. Measure the real-time factor and RAM, and run the browser E2E (playback, pause, stop, supersede, error, Story Mode). The engine becomes available only if all of these pass.
