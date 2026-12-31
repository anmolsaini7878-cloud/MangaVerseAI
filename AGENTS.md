# MangaVerse AI

A local-first PDF storytelling application with optional real AI storyteller capabilities.

## Project rules
- Work only inside this repository; never change other projects or global tool configuration.
- Never read, print or commit a user's library, settings or keys. Tests use an isolated data folder.
- **Configure runtime AI providers with explicit user consent.** Free-tier external AI providers are allowed. Paid APIs and paid services are prohibited.
- **Do not install Ollama or large local models.**
- **No paid APIs or services.**
- Frontend: React, TypeScript, Vite, PDF.js.
- Backend: Python, FastAPI, PyMuPDF, Pillow, Tesseract OCR.
- Narration: Browser SpeechSynthesis as fallback; optional external TTS providers with user consent.
- Support Hindi and English where available.
- **Be honest about limitations. Do not invent story details or dialogue.**
- Build a working prototype, not just a plan.

### AI Provider Policy
- **Free-tier external AI providers are allowed with explicit user consent.**
- **Paid APIs and paid services are prohibited.**
- API keys are stored securely in backend settings only; never in frontend code or logs.
- **Explicit user consent required before any external manga page images are transmitted.**
- **User must actively configure API keys** in Settings → AI Provider before any AI functionality is enabled.
- **Browser SpeechSynthesis is the default and fallback narration engine.**
- When no AI provider is configured, all AI features honestly report `available: false` with no fabricated content.
- When an AI provider is configured and functional, AI-generated story segments are clearly marked with `source: "ai"`.
- All story events, dialogue, and speaker identities from AI remain `invented_content: false` — grounded in actual OCR and visual context.

### Local-First Guarantees
- All manga storage remains local, in the user's own data folder (`backend/data_location.py`).
- No automatic external uploads of manga pages without explicit user consent.
- Path traversal prevention enforced; file validation preserved.
- API keys stored only in backend settings, never exposed in frontend.
- All existing security protections (path traversal, file validation, etc.) remain fully enforced.

### Honesty Requirements
- When no AI provider is configured: `available: false`, `invented_content: false`.
- When an AI provider is configured: AI segments retain page references; no fabricated events.
- OCR-extracted text is always preferred; AI augments but never replaces OCR as the ground truth source.
- Hindi narration supported only if a matching browser voice is detected OR if an AI provider with Hindi capability is configured.
- English narration via browser SpeechSynthesis is always available as fallback.