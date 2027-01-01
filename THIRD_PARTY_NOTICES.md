# Third-party notices

MangaVerseAI's own code is MIT-licensed (see `LICENSE`). It depends on the
third-party software below, each under its own licence. The licences were
audited on 2026-12-07 from installed package metadata. Before a release,
re-run a scanner (e.g. `pip-licenses`, `npx license-checker`), because
versions change.

## Required — frontend (bundled into the built web app)
| Package | Licence |
|---|---|
| react, react-dom | MIT |
| pdfjs-dist (PDF.js) | Apache-2.0 — keep its LICENSE/NOTICE in distributions |
| Vite, Tailwind CSS, TypeScript (build-time only) | MIT / MIT / Apache-2.0 |

## Required — backend (`backend/requirements.txt`)
| Package | Licence |
|---|---|
| fastapi, pydantic, anyio | MIT |
| uvicorn, starlette, httpx | BSD-3-Clause |
| python-multipart | Apache-2.0 |
| pypdf | BSD-3-Clause |
| pypdfium2 (bundles PDFium) | BSD-3-Clause / Apache-2.0 + PDFium's licences |
| Pillow | MIT-CMU (HPND) |
| pytesseract | Apache-2.0 |
| numpy | BSD-3-Clause (parts MIT, Zlib, 0BSD, CC0) |
| tzdata | Apache-2.0 |
| markdown-it-py, mdurl (Markdown books) | MIT |
| google-genai (optional AI, your own key) | Apache-2.0 |
| certifi | MPL-2.0 |
| misaki (its English word list) | Apache-2.0 |
| onnxruntime | MIT |

External programs, installed by the user or by the launcher after a yes (winget): **Tesseract OCR** (Apache-2.0), Python (PSF), Node.js (MIT),
Microsoft Visual C++ Redistributable (Microsoft's terms).

## OCR language data (`models/tessdata/`, not in the repository)
Official data of the Tesseract project, `tessdata_best` and `tessdata_fast` 4.1.0, **Apache-2.0**, fetched from github.com/tesseract-ocr. List with
checksums: `docs/MODELS.md`.

## Optional — models of the line reader (`models/line_ocr/`, not in the repository)
| Model | Source (exact revision in `models/line_ocr/SOURCE.json`) | Licence |
|---|---|---|
| PP-OCRv6 manga, text finder and reader | huggingface.co/Kellenok/PP-OCRv6_manga | Apache-2.0 |
| Korean and Devanagari PP-OCRv5 mobile readers (the Korean one only for going back) | huggingface.co/PaddlePaddle | Apache-2.0 |
| Korean PP-OCRv6 small reader | huggingface.co/Beeam9/korean-ppocrv6-small-rec | Apache-2.0 (as its author states; training data not listed) |
| pg-ocr-devanagari-v1, Hindi reader | huggingface.co/loay/pg-ocr-devanagari-v1 | Apache-2.0 (as its author states; training data not listed) |

The manga models were tuned by their author on the **Manga109-s** research dataset. They are fetched on each user's own computer after a yes
(`backend/parts.py`); they are not part of the program and must not be bundled with it.
Its publisher (HAL Lab, University of Tokyo) allows machine learning with it and the use of the results, also commercially; whoever publishes a
trained model must name the dataset, and its pictures must not be passed on or sold ([terms](https://huggingface.co/datasets/hal-utokyo/Manga109-s), read on 1 January 2027).
The terms do not say expressly whether the model files may be passed on by others, so this program does not do it. Before a commercial use, read them yourself; this is no legal advice.

Test pages (not in the repository): *Pepper&Carrot* by David Revoy, CC BY 4.0, www.peppercarrot.com; used only to measure OCR.

## Optional — local voice (`backend/requirements-tts.txt`)
| Package | Licence | Note |
|---|---|---|
| onnxruntime | MIT | |
| numpy, soundfile | BSD-3-Clause | |
| sentencepiece | Apache-2.0 | |
| misaki | Apache-2.0 | |
| phonemizer-fork | **GPL-3.0** | Optional and not bundled |
| espeakng-loader / espeak-ng | **GPL-3.0** (espeak-ng) | Optional and not bundled |
| num2words | **LGPL** | Optional and not bundled |
| torch, transformers | BSD-3-Clause / Apache-2.0 | Only for the PyTorch engine. Not needed with ONNX |

If you distribute a package that **includes** the GPL components, that distribution must follow the GPL. MangaVerseAI itself does not include them.

## Vendored code
- `backend/vendor_mithi/` — Apache-2.0 (Mithi v2 Flash release). See its `LICENSE` and `NOTICE.md`.
  It includes Assamese number words from AI4Bharat/indic-numtowords (MIT, text in `assamese_numbers.LICENSE`).

## Models and voices (never in this repository)
- Mithi v2 Flash weights: Apache-2.0 (Oomni), and the same weights converted for ONNX Runtime: Apache-2.0
  (AXEUS6354/mithi-v2-flash-onnx, one fixed revision, checked by SHA-256). Downloaded by the user from Settings.
- Any Kokoro or Piper model or voice: its own licence. **Some Piper voices are non-commercial.** See `docs/TTS_PROVIDERS.md`.

## Not a dependency
`pymupdf` / `pymupdf4llm` (**AGPL-3.0**) may be present in a developer's
virtual environment, but MangaVerseAI does not import them (they are blocked
on the reference Windows machine and are replaced by pypdf/pypdfium2). They
must **not** be included in any MangaVerseAI distribution.
