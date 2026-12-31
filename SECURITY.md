# Security Policy

## Reporting a vulnerability
Please **do not open a public issue** for security problems. Report privately
through the repository host's private vulnerability reporting (for example
GitHub → Security → "Report a vulnerability"), or contact the maintainer
privately. Include steps to reproduce and the affected version or commit. We
aim to acknowledge reports within 7 days.

Never include real API keys, personal manga files or other personal data in a report.

## Security model (summary)
- **Local-first.** Data is stored in your own data folder (`%LOCALAPPDATA%\MangaVerseAI`), apart from the program. Nothing is uploaded without your explicit consent.
- **Backend binds `127.0.0.1` only.** Other devices can reach the app only when you enable LAN mode. Every non-local request must come from a device paired with an 8-digit PIN; pairings are rate-limited and stored as hashes. Key, consent, model and backup-import settings can only be changed on the host computer.
- **API keys** are entered by you in Settings and stored encrypted:
  - Windows DPAPI, or the OS keyring on other systems.
  - As a last resort, the `MANGAVERSE_GEMINI_API_KEY` environment variable.
  - They are never sent to the frontend, written to logs or included in backups.
- **Cloud AI (Gemini)** is optional. Page images are sent only after your explicit consent (per session or persistent), and only to the provider you configured.
- **Imports** are validated:
  - Type checks and path-traversal protection.
  - Archive limits on member count, total uncompressed size and compression ratio.
- **Other websites** open in the same browser cannot use the app: requests with a foreign origin or host name are refused, and the page may connect to the app only (Content-Security-Policy).
- **Backups** never contain API keys and are not encrypted. A complete backup is checked file by file (names, sizes, SHA-256) before it can be restored; the present library is moved aside, not deleted, and an interrupted restore is undone at the next start.
- All connections the app can make: `docs/PRIVACY_AND_NETWORK.md`.

## Supported versions
Only the latest commit on the default branch receives security fixes.
