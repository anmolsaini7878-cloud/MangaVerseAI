# Contributing to MangaVerseAI

Thanks for helping! Please read this first.

## Ground rules
- **Honesty.** The storyteller must never invent dialogue, characters or events. AI output is grounded in OCR text and page images, and is labelled `source: "ai"`. When a feature is unavailable, it says so (`available: false`).
- **No paid services.** Only free and open-source engines, or free tiers the user opts into with their own key.
- **Never commit secrets** or personal data: no API keys, `.env`, `data/`, `uploads/`, `models/` or `backups/`. `.gitignore` covers these; double-check with `git status`.
- **Protect user data.** Your own library is outside the source folder. Tests must use an isolated data dir. `tests/__init__.py` does this automatically; never point tests at real data.

## Setup
```powershell
# Windows (PowerShell)
powershell -ExecutionPolicy Bypass -File .\RUN_MANGAVERSE.ps1
```
Manual setup:
- `py -3.11 -m venv .venv`
- `.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt`
- `cd frontend && npm install`

## Tests
```powershell
.\.venv\Scripts\python.exe tests\run_all_tests.py   # backend (isolated temp data)
cd frontend; npx tsc --noEmit -p .; npm test         # frontend type-check + unit tests
```
Real-browser narration check (needs Chrome):
1. Start an isolated backend: `MANGAVERSE_DATA_DIR=<temp> uvicorn backend.main:app --port 8011`.
2. Start Vite: `MANGAVERSE_BACKEND_PORT=8011 vite --port 5181`.
3. Run `node frontend/e2e/run-narration-e2e.mjs http://127.0.0.1:5181/e2e/narration.html`.

## Pull requests
- Keep changes focused and include tests.
- Describe what you verified, and how (unit test, browser, device).
- Do not claim audio "works" unless you heard it, or measured real playback reaching `ended`.
- Add a line to `MANGAVERSEAI_CHANGELOG.md`.

## Adding a voice engine
See `docs/TTS_PROVIDERS.md`. Check the licence of the engine **and of every voice** first.
