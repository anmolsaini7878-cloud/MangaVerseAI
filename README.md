# MangaVerse AI

A **local-first** manga reading and understanding platform. Import manga (PDF, CBZ, ZIP, images), read them in a multi-mode reader, read the dialogue with OCR on your own computer, correct and translate it, ask questions about chapters, listen to a narration, and keep your place. Novels and books have their own reader. No cloud storage, no paid APIs, no Ollama, no local LLMs.

> **AI is optional and off by default.** Everything works with local PDF/archive processing + browser SpeechSynthesis + local Tesseract OCR. You may *optionally* connect **Google Gemini** (free tier) for AI vision/story understanding. Gemini is the primary and only active AI provider; xAI Grok is disabled by default and never used as an automatic fallback. When no key is configured, AI features clearly report "unavailable" and the rest of the app keeps working. AI never invents story events, dialogue, or speaker identities — it is grounded in the actual page image plus OCR text, with page references retained.

### Optional Gemini AI (opt-in)

- **Where the key lives:** entered in **Settings → AI Provider**, stored with **Windows DPAPI** encryption in `secrets.json` of your data folder (never in `settings.json`, the frontend, logs, URLs, or build vars). The API only ever returns a masked form.
- **Consent is required first:** no manga page image leaves the device until you choose *session* or *persistent* consent in **Settings → Privacy**. Revoking consent takes effect immediately.
- **Honest status:** the app only shows **Connected** after a genuine backend call to Google, and **AI Vision Ready** only after a genuine page-image analysis. Otherwise it shows **Not Configured**.
- **Free tier only:** no paid model fallback is implemented.

### Your own app, your own library

Every installation starts **empty**: no books, no reading history, no settings, no API key, and nothing from the
developer or from anybody else. You import your own files and, if you want AI narration, enter your own free Gemini key.
There is no account and no shared server, so there is no place where libraries could mix.

Your library is **not** in the program folder. It is in your own data folder
(Windows: `%LOCALAPPDATA%\MangaVerseAI\library`), so an update of the program does not touch it. How to update:
[`docs/UPDATING.md`](docs/UPDATING.md).

**Please import only material you are allowed to use**: your own files, books you bought without copy protection, free or
public-domain works. The app does not remove DRM and does not bypass logins or paywalls.

---

## Features

- **Manga library** — import PDF, CBZ, ZIP, JPG, PNG, WebP (drag-and-drop + file picker); drag-and-drop upload with progress; file validation + size limits; safe local storage (UUID names, no path traversal); cover generation; chapter organization; delete with confirmation.
- **Reader** — single-page, double-page, and vertical scrolling modes; next/prev + page jump; zoom + fit-to-screen; fullscreen; keyboard navigation; reading-direction (LTR/RTL); reading-progress autosave and resume-from-last-page; sharp page rendering; lazy page loading (not everything in memory).
- **Story Mode** — the book is told page by page, by itself (Auto: the page turns when its narration has really ended) or by hand; pause, resume, stop, speed, sleep timer, fullscreen in which the spoken part stays in view, exact resume. With your own Gemini key it tells the pictures; without one it reads the recognised text.
- **Magic Copy-Paste** — paste pictures or text, or capture a chapter from a page you have open with the browser extension (`extension/`, Chrome or Edge, loaded by hand); the app puts the parts in order, reads them on this computer and plays them. Chapters of one series are kept together.
- **Order and direction** — the reading direction (right to left, left to right, long strips) and the order of panels and bubbles are found from the page itself; your own choice always wins.
- **Phones and tablets** — the same library on your own Wi-Fi after pairing with a PIN (off by default).
- **OCR engine** — OCR on this computer (English, Hindi, Japanese, Korean, Chinese, Spanish; the first start fetches the data for all of them); OCR confidence scores; word-level bounding boxes; OCR progress; text selection; OCR correction interface; per-page reprocessing; cached extracted text. Honest errors when a language pack is missing.
- **Translation Studio** — side-by-side original/translated dialogue; source/target language selectors; editable translation; copy; per-page translation; translation history. Translation uses Google Gemini with your own key; without one it says "unavailable" and never makes a translation up.
- **AI story understanding** — Manga Intelligence workspace: chapter summaries, character notes, story timeline, important events, conversation-based Q&A with source page references. Optional **Google Gemini** vision provider (free tier, opt-in, consent-gated); when none is configured it clearly shows "unavailable"; never fabricates story details, dialogue, or speaker identities; chapter context preserved per manga.
- **Audio/narration** — read extracted or translated dialogue aloud; play/pause/stop; next/previous; speed control; voice selection; automatic progression; browser SpeechSynthesis where supported. Hindi/English voices detected from actual browser availability; clear message when narration unavailable.
- **Reading assistant** — contextual panel inside the reader: select a page and ask questions (explain page, translate dialogue, explain reaction, summarize scene). Chat history + page references; context restricted to the selected manga/pages.
- **Reading progress** — autosave on page change; resume from last page on reopen; progress percent; completion tracking.
- **Books** — EPUB, PDF, DOCX, DOC, ODT, RTF, TXT, HTML, Markdown, FB2, MOBI and AZW3 without copy protection, in their own layout (a PDF with its real pages), with contents, search, page or scroll view and typography. Files with DRM and Kindle KFX are not supported.
- **Notes and meanings** — select words in Books, Story or Magic Copy-Paste (or an area of a page in the Reader) to highlight them, write a note, or ask what they mean there (one Gemini request on your click, saved afterwards; it says when it is not certain).
- **Complete backup** — the whole library in one ZIP for a new computer or Windows installation, checked before a restore, with undo. Never contains API keys. See `docs/PRIVACY_AND_NETWORK.md`.
- **Updates** — Settings → Updates shows what a newer version changes, fetches it after your click, checks it, and puts it in place at the next start; a version that does not start is taken back by itself. Your library is not touched.
- **Settings & privacy** — sections for reading, OCR, narration, voices, AI provider, privacy, devices, API usage, extension, backup, storage and diagnostics. Local-first; nothing uploaded externally without explicit consent; API keys never appear in the frontend or logs.

---

## Architecture

```
MangaVerseAI
├── backend/                 FastAPI + pypdf + Pillow + pytesseract (local)
│   ├── main.py              HTTP API (legacy /api/pdfs + manga platform routes)
│   ├── data_location.py     where each person's library is (never in this folder)
│   ├── config.py            paths, limits, Tesseract discovery, filesystem safety
│   ├── storage.py           safe local storage (uuid names, no traversal, project-only)
│   ├── pdf_engine.py        pypdf text/metadata/page-count + embedded-image extraction
│   ├── ocr.py               Tesseract wrapper (sanitized lang, honest availability)
│   ├── story_engine.py      extensible FUTURE Story Engine interface (no LLM)
│   ├── models.py            pydantic response models (legacy + manga platform)
│   ├── library.py           manga library service (CRUD, import, cover, progress)
│   ├── archive.py           CBZ/ZIP/image extraction + thumbnails
│   ├── ocr_service.py       per-page OCR with cache, boxes, confidence, correction
│   ├── progress.py          reading progress autosave/resume
│   ├── translation.py       provider-based translation + history
│   ├── ai.py                modular LLM provider + story Q&A + chapter context
│   ├── story_service.py     page-synced narration + optional Gemini vision (consent-gated)
│   ├── secure_store.py      Windows DPAPI encryption for API keys (secrets.json)
│   ├── settings.py          user settings + masked secrets + storage info
│   └── requirements.txt
├── frontend/                React 19 + TypeScript + Vite
│   └── src/
│       ├── App.tsx          router + Toast + Narration providers + layout
│       ├── api.ts           legacy backend client (health, pdfs, ocr)
│       ├── services/apiClient.ts   manga platform API client
│       ├── router.ts        lightweight client-side router
│       ├── contexts/NarrationContext.tsx  browser SpeechSynthesis narrator
│       ├── pdfjs.ts         PDF.js load/render/text + PNG-for-OCR
│       ├── narration/       SpeechSynthesisNarrator + StoryEngine interface
│       ├── lib/textChunking.ts
│       ├── components/      ui (Toast, Skeleton, EmptyState), layout (Sidebar, Header), ImportDialog
│       └── pages/           Dashboard, Library, Reader, OCRCorrection, TranslationStudio, AIStoryPanel, ReadingAssistant, Settings
├── samples/                 generated real test PDFs
├── tests/                   real unittest suite (no cloud)
├── RUN_MANGAVERSE.ps1       launcher (start backend+frontend, open browser, clean shutdown)
└── docs/
```

**PDF engine:** pypdf (pure Python). PyMuPDF is not used: its
licence is AGPL, and Windows Smart App Control can block its native part. No Windows
security feature has to be switched off. Frontend PDF
rendering is PDF.js; scanned-page OCR runs on this computer.

**Rendering/OCR note (honest limitation):** pypdf cannot rasterize PDF pages to
images. Server-side OCR uses embedded page images (typical for scanned PDFs);
for fully vector/scanned-without-embedded-image pages, the PDF.js frontend
renders the page and sends a PNG to `/api/ocr`. See "Limitations".

---

## Dependencies

### Backend (Python 3.11, `.venv`)
- FastAPI, Uvicorn (`uvicorn[standard]`), python-multipart
- **pypdf** (PDF; pure Python — replaces PyMuPDF)
- Pillow
- pytesseract (wrapper) + **local Tesseract 5.x binary** (not pip-installed)
- onnxruntime (computes the comic line reader)
- OCR language data, line reader models and the offline voice are not in the repository; the launcher or Settings fetches them (`backend/parts.py`, list in [`docs/MODELS.md`](docs/MODELS.md))
- pypdfium2 (real PDF page rasterization via local PDFium DLL, no network)
- numpy, tzdata, markdown-it-py, misaki (only its English word list)
- **Optional:** `google-genai` for Gemini vision (app runs without it)
- **No PyMuPDF.** API keys are opt-in, stored with Windows DPAPI, never committed.

### Frontend (Node.js + npm)
- React 19, TypeScript, Vite, **pdfjs-dist (PDF.js)**
- (Node's built-in test runner for unit tests; no extra test framework)

### System
- Python 3.11, Node.js 22+, npm
- Tesseract 5.4 at `C:\Program Files\Tesseract-OCR` (or on PATH / `TESSERACT_CMD`)

---

## Setup

**Windows 10 or 11 (64-bit) with Chrome or Edge.**

1. On GitHub: **Code → Download ZIP**, then unpack it to a folder of your choice. Or `git clone https://github.com/anmolsaini7878-cloud/MangaVerseAI.git`.
2. Double-click **`START_MANGAVERSE.cmd`** in that folder.

The first start sets everything up and **asks before it installs anything**:

| What | How | Size |
|---|---|---|
| Python 3.11, Node.js 22, Tesseract 5.4 and, where Windows lacks it, the Microsoft Visual C++ Redistributable | only what is missing, with `winget`, the installer that comes with Windows; Windows may ask for permission | |
| Python and web packages | in the app's own folder (`.venv`, `frontend\node_modules`) | about 1 GB on disk |
| OCR data for **English, Hindi, Japanese (also vertical), Korean, Chinese Simplified and Traditional, Spanish** | from the official Tesseract repositories | 123 MB |
| The comic line reader (reads comic lettering much better) | from its authors on Hugging Face | 72 MB |
| The offline Hindi/English voice (Mithi), asked separately | from its authors on Hugging Face; two of its Python packages are under the GPL-3.0 | 440 MB |

Every model comes in one fixed version and is kept only when its checksum is right. An interrupted download goes on where it stopped at the next
start. Sources, versions, licences and checksums: [`docs/MODELS.md`](docs/MODELS.md). If you answered "no", or something failed: **Settings → OCR
Configuration → Get the missing parts**. Later starts take seconds and ask nothing.

No account, key or server is needed: the library is empty, and your data folder is created at the first start, on your computer only.
Windows settings, the security of Windows and an existing Tesseract are not changed. If `winget` is missing, the launcher names each program
and its download page. Afterwards internet is needed only for what you switch on yourself (Gemini, online voices).

<details><summary>The same by hand</summary>

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt   # pip.exe itself can be blocked by Application Control; use python -m pip
.\.venv\Scripts\python.exe -m backend.parts      # OCR languages, line reader, voice: says what comes from where, then asks
cd frontend; npm ci; cd ..
```

</details>

**First use of Gemini (optional):** 1. make a free key at <https://aistudio.google.com/apikey>; 2. open Settings → AI Provider,
paste it and press **Save key**; 3. press **Test connection** (one small request to Google); 4. allow page pictures in Settings → Privacy if you want them narrated (without that,
no picture is sent). The key is encrypted for your Windows account and is never shown again in full. On Google's free tier Google may use what is
sent to improve its products, see `docs/PRIVACY_AND_NETWORK.md`.

**First book:** Library → Import (PDF, CBZ, ZIP, pictures), or Books → Import for novels (EPUB, DOCX, PDF, TXT and others, see "Features").

Optional parts, each only if you want it:
- **Gemini narration and translation:** your own free key from <https://aistudio.google.com/apikey>, entered in
  Settings → AI Provider. Nobody's key is included, and the app never asks for a paid one. Google's free tier
  allows only a limited number of requests per day, and Google sometimes answers "high demand" (503); the app
  then waits, says so, and goes on with what is ready.
- **Reading web pages (Magic Copy-Paste):** the Chrome extension in `extension/`, see `extension/README.md`.

---

## Launch

Double-click `START_MANGAVERSE.cmd`, or:

```powershell
powershell -ExecutionPolicy Bypass -File .\RUN_MANGAVERSE.ps1
```

The launcher checks prerequisites, starts the backend
(`uvicorn backend.main:app`, 127.0.0.1:8000) and frontend (Vite, 127.0.0.1:5173),
waits for health, **opens your browser**, and on Ctrl+C / exit **shuts down both
child processes cleanly** (`taskkill /T`). It says where your library is; logs are in `logs/` beside it.
Options: `-NoBrowser`, `-BackendPort`, `-FrontendPort`, `-StartupTimeoutSec`,
`-SkipInstall` (installs and asks nothing), `-Yes` (answers every question with yes), `-Lan`.

**Phones and tablets (optional, off by default).**
1. Turn on Settings → Devices (without it phones are refused), then restart the launcher. It prints a URL such as `http://192.168.x.x:5173`.
2. Open it on the phone (same Wi-Fi, or this computer connected to the phone's hotspot) and enter the 8-digit pairing PIN shown on this computer.

All steps, and what helps when the phone cannot connect (connection refused or timed out, Windows Firewall, Public network, hotspot, missing PIN), are in the app: Settings → Devices → "How to connect your phone or tablet". Allow the web app on Private networks only; never switch the firewall off for it.

The backend itself stays on 127.0.0.1. The phone only reaches it through the web server's `/api` proxy, and only after pairing. Key, consent and model settings can only be changed on this computer. Use `-ExecutionPolicy Bypass` for this invocation only; it does
not change machine security policy.

Manual start (two terminals):

```powershell
# backend, in the project folder
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
# frontend
cd frontend
npm run dev          # http://127.0.0.1:5173
```

Frontend production build: `npm run build` (type-check + `vite build` → `dist/`).

---

## API (all local; no keys)

| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | app, versions, Tesseract status + languages, local-only flags |
| POST | `/api/pdfs/upload` | upload PDF (multipart `file`); validate; safe storage; 201 + metadata |
| GET | `/api/pdfs/{id}` | PDF metadata + page count |
| GET | `/api/pdfs/{id}/pages` | page count + per-page geometry |
| GET | `/api/pdfs/{id}/pages/{n}/text?ocr=auto\|always\|never&lang=auto` | page-wise pypdf text; OCR fallback; honest `source` |
| POST | `/api/pdfs/{id}/pages/{n}/ocr?lang=...` | force local Tesseract OCR on a page's embedded image |
| GET | `/api/pdfs/{id}/file` | serve stored PDF for PDF.js |
| POST | `/api/ocr?lang=...` | OCR an uploaded **image** with local Tesseract |
| GET | `/api/ocr/languages` | Tesseract-installed languages + supported |
| GET | `/api/story-engine` | Future Story Engine info (`implemented:false`) |

**Upload validation:** `.pdf` + `application/pdf` + `%PDF-` magic; size cap
(`MANGAVERSE_MAX_UPLOAD_BYTES`, default 100 MB); pypdf must parse; ≥1 page;
not encrypted-without-password; **safe local storage** (server UUID names; no
path traversal; original filename kept only as inert metadata; everything stays
inside the `uploads` folder of your data folder; no outside writes; no user data deleted).
**OCR `lang`** is sanitized; only installed Tesseract languages are used.

---

## OCR

- Engines, both on this computer: **Tesseract 5.4** and a **line reader** (`backend/line_ocr.py`) that reads comic lettering much
  better. Measurements and the off switch (`MANGAVERSE_LINE_OCR=0`): `docs/OCR_ACCURACY_28DEC.md`;
  Korean, Hindi and drawn sounds: `docs/OCR_KOREAN_HINDI_28DEC.md`.
- Languages: **English, Hindi, Japanese (horizontal and vertical), Korean, Chinese (Simplified and Traditional, also vertical), Spanish.** The first start
  fetches the data for all of them, or Settings → OCR Configuration. Settings and OCR Correction list only what is really installed, and
  Settings says which installed file cannot be opened.
- **Automatic**: every page is read in the language found in its own lettering
  (`backend/page_language.py`, local); nothing has to be set. A choice for a page, a book or in Settings wins.
- **Where the data is:** `models/tessdata/` in the program folder. The app points only its own Tesseract at it; Tesseract's own folder and the
  system settings stay as they are. A `TESSDATA_PREFIX` of your computer is respected when that folder has all these languages.
  `MANGAVERSE_TESSDATA_DIR` chooses another place. The same data in a form Tesseract computes faster is made beside it (`models/tessdata_int/`).
- Verified on clean rendered samples (`tests/test_ocr_languages.py`). Accuracy on real comic pages: `docs/OCR_ACCURACY_28DEC.md`.
- Scanned pages: no pypdf text → OCR embedded image (server) and/or PDF.js
  render → `/api/ocr`. **No cloud OCR.**
- **Honesty:** a language whose data is missing is never read with another one's letters; the app says what is missing.
  OCR accuracy on real-world scans is **not** guaranteed; results are shown
  exactly and marked `source: ocr`. **No text is invented.**

---

## Narration

Voice engines (Settings → Voice Engines shows each one's cost, licence and real controls):

| Engine | Cost | Runs | Hindi |
|---|---|---|---|
| Device voices (browser SpeechSynthesis) | Free | On the listening device | If the device has a Hindi voice |
| The natural "Online" voices of Microsoft Edge (open the app in Edge) | Free | At Microsoft: the spoken text is sent there by Edge | Yes |
| Mithi v2 Flash (Apache-2.0) | Free, offline | On this computer (streamed to phones in LAN mode) | Yes |
| Piper / Kokoro | Optional, not bundled | — | See `docs/TTS_PROVIDERS.md` (some voices are non-commercial) |

- Controls: speed for every engine (Mithi uses pitch-preserving playback rate); pitch only where the engine really supports it (browser voices); volume for every engine.
- Continuous Story Mode advances **only** when a page has really finished playing. An engine error stops on that page; it never silently skips it.
- No paid voice service is used, and narration never switches to one.
- On Windows with Smart App Control, Mithi runs through ONNX Runtime, because the PyTorch DLLs are blocked there.

### Browser SpeechSynthesis details

- Uses **only voices actually available** in your browser/system
  (`speechSynthesis.getVoices()`); voice picker shows name/lang/local/network.
- **Hindi/English** where an installed voice matches (`hi*` / `en*`); if no
  Hindi voice exists we say so and use the browser default — **never faked**.
- Long text is split into safe chunks; pause/resume/replay/stop; speed; progress;
  narration **synchronized** with the displayed page; Auto Story advances pages
  and speaks only extracted text.
- Honest: browser narration reads extracted text exactly; **no invented
  dialogue/speakers**. If no text + no OCR, it says so.

### Human-like AI narration (optional, Gemini)

With a Gemini key and image consent enabled, **Story Mode** can narrate the
manga like a human storyteller, page by page:

- Each page is sent as its **real image** (OCR is supplementary), and Gemini is
  asked for natural, present-tense spoken prose — not a field dump.
- Pages are narrated **in reading order (1..N)**; a running "story so far"
  summary keeps names, pronouns, and tone consistent from page to page.
- Narration is saved per page (in your data folder, `story/{id}/ai_narration_{lang}.json`), so a
  long chapter is **resumable** and a failure stops honestly at the failing page.
- Entry points: **Reader → ✨ AI Story** or **Story Mode → ✨ AI narrate story**.
  After generation it plays through the pages automatically and shows a per-page
  **AI narration** badge plus that page's dialogue.
- Without a key/consent it reports unavailable and generates nothing.

### Gemini model selection & verification

Settings → AI Provider offers these model ids:

| Model id | Role |
|---|---|
| `gemini-3.6-flash` | default / recommended |
| `gemini-3.5-flash-lite` | lighter / faster alternative |
| `gemini-4-hydrogen` | optional |
| `gemini-3.8-flash` | optional |
| `gemini-3.1-flash-lite` | optional; fast, weaker on hard pages |
| `gemini-3-flash-preview` | optional; not available to every key |

These are **configuration choices, not a guarantee** that Google exposes them or
that they accept images. Each model shows its real test state:

- **Not verified** — never tested with your key.
- **Text verified — vision unconfirmed** — the model id + key answered a text
  prompt, but image input was not proven (consent not granted or no page given).
- **Vision verified** — the model id was accepted *and* analysed a real manga
  page image.

The **AI Vision Ready** badge only appears after a genuine vision test. Use the
per-model **Verify** button; results are recorded honestly (with the provider
error and timestamp) and survive restarts. A `model_unavailable` result means
that id does not exist for your key — pick another. Transient 429/503/timeout
responses are retried automatically (with growing pauses, at most 4 failed requests for one item after a click, 3 when Gemini gives no answer at all).

---

## Testing (real tests; no fabrication)

```powershell
# once: .\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
# backend (Python unittest; real pypdf + real Tesseract + real HTTP server)
.\.venv\Scripts\python.exe tests\run_all_tests.py
# or
.\.venv\Scripts\python.exe -m unittest discover -s tests -t . -p "test_*.py" -v
# Every test module imports tests/_testenv.py first, so tests always use a
# throwaway temp data folder, never your real library.
# generate real sample PDFs
.\.venv\Scripts\python.exe tests\make_test_pdfs.py
# frontend
cd frontend; npm test; npm run type-check; npm run build
```

Some tests read real chapters that are not part of the public source; without them they
are reported as skipped. The browser suites need Chrome: `.\.venv\Scripts\python.exe tests\e2e_run_all.py`.

**On other computers than its author's:** GitHub runs the app on new, empty Windows machines whenever the installation changes (workflow "clean install"): first start without
Python, Node.js and Tesseract; every OCR language; an update from 2.0.0 with a person's data; an update from inside the app, a broken version that is taken back; a speech recogniser that writes down what the offline voice says; and the
browser suites. Google is a stand-in there, because no key is used.

- Python imports (no PyMuPDF), pypdf extraction on a real PDF, metadata, page
  count, page-wise text, invalid-PDF rejection, embedded-image extraction,
  Tesseract `eng`+`hin`, real OCR English + Hindi, lang sanitization, safe
  storage/traversal, full FastAPI upload/metadata/OCR/serve flows on a **real
  uvicorn server**, future Story Engine not-AI.
- Frontend: TypeScript type-check, production build, unit tests.

---

## Limitations (honest)

- **AI is opt-in and off by default.** Without a configured Gemini key, there is
  no story comprehension, and no story events, dialogue, or speaker identities are
  generated. Only **extractable** text (+ local OCR) is shown and narrated.
- **When Gemini is configured**, vision analysis is grounded in the actual page
  image + OCR text, retains page references, and never fabricates events. AI
  status is only shown as Connected / Vision Ready after a real provider test.
- **PDF pages** are drawn on this computer with PDFium for OCR and covers. A page whose picture
  cannot be read gives no text; that is shown honestly, never filled in.
- **OCR is not perfect** and cannot guarantee 100 % accuracy on every page, picture, language or style of lettering. Words,
  speech bubbles, drawn sounds, names or the reading order can be missed or wrong; every page can be corrected by hand. On comic
  pages never used before, with the better models: Korean 66 % of the bubbles without a wrong letter; Hindi signs 57 % of the words
  (`docs/OCR_KOREAN_HINDI_28DEC.md`, all languages in `docs/OCR_ACCURACY_28DEC.md`). Please report pages that go wrong.
- **Narration voices** depend on your OS/browser; **Hindi browser narration
  requires an installed Hindi voice**; we never fake one. Mithi provides offline
  Hindi on this computer.
- **Licence:** MIT for MangaVerseAI's own code (`LICENSE`). Third-party libraries, the
  vendored Mithi code (Apache-2.0) and all models/voices keep their own licences —
  see `THIRD_PARTY_NOTICES.md`.
- Password-protected or encrypted PDFs, files with DRM and unknown formats are refused with the reason.
- **Google answers are outside this app.** With a free key there is a daily limit, answers can take a minute or more, and a page
  can be told wrongly (a name, a speaker, he/she). The app checks what it can and marks what it is not certain about.
- Made for one person at a time on one computer. Files and settings of other Windows accounts are separate and protected by Windows. But the
  running app answers on `127.0.0.1` without a password: if two people are signed in to the **same computer at the same time** and one leaves the app running, the other
  could open its address. Close the app (Ctrl+C) before you hand over a shared computer.
- Windows 10/11 is the tested system. The parts for macOS and Linux are not tested, and the launcher is for Windows.
- Phone access (LAN mode) is plain HTTP; use it only on a Wi-Fi you trust.

---

## Your data and privacy

- Everything you import or write is in `data\` and `uploads\` inside `%LOCALAPPDATA%\MangaVerseAI\library`, on this computer only. There is no
  account, no telemetry and no cloud storage. Each Windows account has its own. Two copies of the program side by side
  have separate libraries too (`library`, `library-2`). `MANGAVERSE_DATA_DIR` and `MANGAVERSE_UPLOAD_DIR` choose another place.
- To remove everything: delete the program folder **and** `%LOCALAPPDATA%\MangaVerseAI`. To keep your books, delete only the program folder.
- What leaves the computer, when, and how to switch it off: `docs/PRIVACY_AND_NETWORK.md`.
- To update without losing anything: `docs/UPDATING.md`. Settings → Updates looks for a new version when you press the button, and takes the old one back if the new one does not start.

---

## Backup and recovery

- **Settings → Backup and Restore → Complete backup** writes the whole library (books, pages, corrections, notes, places, narration)
  into one ZIP. It is checked file by file before a restore, and a restore can be undone.
- API keys are never in it; enter your key again on a new computer. The ZIP is not encrypted, so keep it private.
- By hand: close the app and copy the folder `%LOCALAPPDATA%\MangaVerseAI`. `secrets.json` in it opens only under the Windows account that wrote it.

---

## Troubleshooting

- **`pip.exe` blocked by Application Control** → use `.\.venv\Scripts\python.exe -m pip ...`. We never disable security.
- **PyMuPDF `_mupdf.pyd` blocked** → not needed; pypdf replaces it. Nothing imports `fitz`/`pymupdf`.
- **Tesseract not found** → start `START_MANGAVERSE.cmd` again: it offers to install it. Installed somewhere unusual: set `TESSERACT_CMD`.
- **An OCR language or the voice is missing, or a download broke off** → Settings → OCR Configuration → "Get the missing parts" (it goes on where it stopped), or start again.
- **The launcher does not ask for the missing parts any more** → you said no once; use Settings, or delete `models\not-now.txt`.
- **Frontend can't reach backend** → backend on 127.0.0.1:8000; check `/api/health`; CORS allows the Vite origin.
- **No voices** → check OS speech settings; some browsers need `voiceschanged`; nothing is faked.
- **"No module named numpy" or "No time zone found"** → run `.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt` again.
- **Gemini says "high demand" (503) or a limit is reached** → nothing is lost; the app waits, says so, and goes on. OCR and reading work without Gemini.
- **Port in use** → the app may already be running (on a shared computer perhaps for another person who is signed in); else pass `-BackendPort` / `-FrontendPort`.
- **The library is suddenly empty** → the program was probably unpacked to a second place, which has a library of its own. Start the first copy, or see `docs/UPDATING.md`. Nothing was deleted.
- **Startup error** → launcher prints which process failed + where its log is, cleans up children, exits nonzero.

---

## Contributing, security, versions

- Bugs and ideas: open an issue. Please never attach pages of books you do not own, your library, or a key.
- Code: [`CONTRIBUTING.md`](CONTRIBUTING.md). Conduct: [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md).
- Security or privacy problems: privately, see [`SECURITY.md`](SECURITY.md).
- What changed: [`MANGAVERSEAI_CHANGELOG.md`](MANGAVERSEAI_CHANGELOG.md). The version is in Settings → About and Diagnostics.

Created by Anmol. MIT licence, see [`LICENSE`](LICENSE); parts by others: [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
