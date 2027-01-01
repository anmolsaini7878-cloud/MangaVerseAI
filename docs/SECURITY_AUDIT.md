# Security audit — MangaVerse AI

Date: 2026-12-07 (updated the same day after the fixes) · Scope: `backend/`, `frontend/src/`,
`RUN_MANGAVERSE.ps1`, `tests/`.

Method:
- code reading and static checks (grep)
- a full test run, checked by hashing every file in `data/` and `uploads/` before and after
- dependency scans
- an automated LAN check against the production build (`tests/lan_preview_check.py`, 23/23)

**Not done:** a test of LAN mode from a physical second device (a phone). The automated check
sends requests through this PC's own Wi-Fi address, which the backend treats exactly like
another device, but no real phone was used.

## Summary

| # | Finding | Severity | Status |
|---|---------|----------|--------|
| 1 | The test suite could write to the real `data/` folder | High (data integrity) | **Fixed** 2026-12-07 |
| 2 | LAN mode exposed the Vite *dev* server to the Wi-Fi | Medium | **Fixed** 2026-12-07 (owner approved) |
| 3 | LAN pairing PIN stored as unsalted SHA-256 | Low | Open: accepted risk |
| 4 | Pairing rate limit is per address only, and in memory | Low | Open: accepted risk |
| 5 | Upload content-type allow-list accepts `""` / `octet-stream` | Info | No action; magic bytes are checked |
| 6 | Python dependency advisories (setuptools, filelock) | Moderate/High (build tooling) | **Fixed**: upgraded |
| 7 | torch 2.9.0 advisory (untrusted checkpoint RCE) | High upstream, low here | **Fixed 2026-12-07: torch removed from the venv** (owner decision; not upgraded, nothing downloaded) |
| 8 | Permanent delete was possible from a paired device | Medium (data loss) | **Fixed**: delete goes to Recently deleted; permanent delete and emptying the trash are host-only |

## 1. Test suite could write to real user data — FIXED

**What happened.** Test isolation (pointing the app at a temporary data folder) lived only in
`tests/__init__.py`. `python -m unittest discover -s tests` (the command README showed) never
imports that package file. A run like that on 2026-12-07 wrote test records into the real
`data/` folder:
- a `userdata/` folder (default-only records plus a test history entry)
- 6 progress files for deleted test books
- 2 automatic snapshots in `_backups/`
- 10 fake Q&A entries in `ai/character_notes.json`
- empty `ocr/original` folders

**Impact.** The run deleted or overwrote no real data. The 3 real books, the library index,
reading progress, settings values and `secrets.json` were all unchanged; this was checked
against `backups/pre-masterbuild-20261206-234611`. Everything the tests added was moved to
`backups/test-pollution-20261207/` (nothing deleted). The fake Q&A entries were removed from
`character_notes.json`; the file as it was before cleanup is kept there too.

**Fix.**
- New `tests/_testenv.py`. Every test module imports it on its first line, before any
  `backend` import, so isolation holds however the suite is started.
- `tests/test_data_isolation.py` fails if `DATA_DIR` or `UPLOAD_DIR` resolves to the real
  folders.
- README now shows `-t .`.

**Verified:** `unittest discover -s tests` (the formerly unsafe form) ran 181 tests OK, and
the hashes of `data/` and `uploads/` were identical before and after.

## 2. LAN mode exposed the Vite dev server — FIXED

**Fix (2026-12-07, owner approved).** In LAN mode the launcher now builds the frontend once,
rebuilding only when the sources are newer, and serves it with `vite preview`.
`build.sourcemap` is explicitly `false`.

**Verified by `tests/lan_preview_check.py`:**
- no `/src/*` sources are served
- no `@vite/client` or HMR endpoint
- no `.map` files
- no key-shaped strings in the bundle

Local-only mode (the default) still uses the dev server on `127.0.0.1`.

**Before the fix:** with `-Lan`, `RUN_MANGAVERSE.ps1` starts the Vite **dev** server on `0.0.0.0`. Every `/api`
request still passes the backend's LAN gate (pairing cookie, host-only actions), so data and
keys stay protected. But anyone on the Wi-Fi can read the frontend source and reach the dev
server's own endpoints (HMR, module transforms) before pairing. Dev servers have had
file-read vulnerabilities in the past.
- Vite's `fs.allow` defaults to the package root (`frontend/`), which holds no user data or keys.
- Installed version: Vite 8.4.0.



## 3. Pairing PIN hash is unsalted SHA-256 — accepted

`backend/lan.py` stores `sha256(pin)` for a random 8-digit PIN (`secrets.randbelow`). Anyone
who can read the LAN settings file could reverse it in seconds. Anyone who can read that file
already has local access to the whole library, though, and the PIN can be regenerated in
Settings → Devices.
- Device cookies are 32-byte `token_urlsafe` values, stored hashed and compared with
  `hmac.compare_digest`.
- Cookie flags: `HttpOnly`, `SameSite=Strict`. There is no `Secure` flag because LAN mode is
  plain HTTP.

## 4. Pairing rate limit — accepted

There are 8 wrong PINs allowed per client address per 10 minutes, counted in memory (reset
when the server restarts).
- The address is the **last** `X-Forwarded-For` entry, which Vite appends, so a client cannot
  spoof it or pose as the host.
- Against 10⁸ PINs, guessing is not practical within a session, even across several devices.

## 5. Upload content types — info

The PDF allow-list includes `""` and `application/octet-stream`, because browsers send these
for valid files. Acceptance depends on the `%PDF-` magic check (`storage.py`, `pdf_engine.py`)
and the size cap (`MAX_UPLOAD_BYTES`, default 100 MB), not on the header.

## 6–7. Dependency scans

- **npm audit** (`frontend/`): 0 vulnerabilities.
- **Python** (136 packages): checked against OSV.dev. Only package names and versions were
  sent.
  - **`setuptools` 65.5.0** → 84.2.1: path traversal, command injection and ReDoS in package
    tooling. Not used at runtime.
  - **`filelock` 4.2.4** → 4.3.3: lock races. Pulled in by the optional huggingface/torch
    stack.
  - Both upgrades were dry-run first; `pip check` is clean and the backend imports.
  - **`torch` 2.9.0**:
    - Advisory GHSA-63cw-57p8-fm3p: remote code execution when *untrusted* checkpoint files
      are loaded. Fixed in 2.10.
    - On this PC torch is not used: Smart App Control blocks its DLLs, and Mithi runs on ONNX
      Runtime.
    - torch is not in `backend/requirements*.txt`; it is a leftover in the local venv. Mithi
      loads only the model files the owner downloaded.
    - **Resolved 2026-12-07 (owner decision): uninstalled, not upgraded.** Checked first:
      - no app module imports torch at load time; `mithi_service` only probes for it and
        falls back to ONNX Runtime
      - the only packages that required torch were `spacy-curated-transformers`,
        `curated-transformers` and `curated-tokenizers`, which nothing requires (misaki
        loads `en_core_web_sm`, not the transformer model); removed with it
      - before and after: Mithi synthesized Hindi and English on `cpu-onnx`;
        `pip check` is clean
      - The venv's `site-packages` shrank from about 5.3 GB to about 1 GB.

## 8. Permanent delete from a paired device — FIXED

`DELETE /api/library/{id}` used to erase a book immediately, and any paired LAN device could
call it.
- Delete now moves the book to Recently deleted (`backend/trash.py`), which can be restored.
- `permanent=true`, `DELETE /api/trash/{id}` and `DELETE /api/trash` are refused (403) for
  anything but the host computer.
- Tests: `tests/test_library_safety.py` and `tests/lan_preview_check.py`.

## Controls verified (no finding)

- **Bind address.** The backend binds `127.0.0.1` in all modes (launcher), and CORS is an
  explicit localhost list (`config.CORS_ORIGINS`).
- **Path traversal.** `config.is_within()` is used in archive, library, page images,
  progress, storage and user data. Archive members with `..`, absolute paths or empty
  names are rejected.
- **Archive bombs.** Limits on member count (5000), total uncompressed size (2 GB) and
  compression ratio (200:1).
- **API keys.**
  - Storage order: DPAPI, then OS keyring, then the `MANGAVERSE_*_API_KEY` environment
    variable.
  - The frontend receives only `*_set` and a masked value; no key-shaped strings in
    `frontend/src`.
  - No logging or printing of keys in `backend/`. Backups exclude keys
    (`backup._PREF_EXCLUDE`) and imports refuse files containing them.
- **Host-only actions.** Paired devices cannot change keys, consent, AI enablement or the
  model, cannot install Mithi, cannot import backups, and cannot call Gemini key or model
  tests.
- **Dangerous calls.** No `eval`, `exec`, `shell=True`, `pickle.loads` or `yaml.load` in
  `backend/`, and no `dangerouslySetInnerHTML` in `frontend/src`.
- **Licensing.** PyMuPDF (AGPL) is not imported anywhere in `backend/` (see
  THIRD_PARTY_NOTICES).
- **Git.** `.gitignore` excludes `data/`, `uploads/`, `backups/`, `models/`, `.env*` and logs.

## 2026-12-07 — owner decisions applied
- **torch removed** (finding 7, above).
- **OCR language data** for jpn, jpn_vert, chi_sim, chi_tra and spa:
  - Source: official `tessdata_best` (Apache-2.0), downloaded over HTTPS from GitHub.
  - Each file's git blob SHA was checked against the GitHub API before install.
  - Stored project-locally in `models/tessdata/` (git-ignored).
  - The backend sets `TESSDATA_PREFIX` only inside its own process (since 2.1.0 also when the computer has one
    whose folder lacks these languages). Nothing in Program Files, the registry or system environment was changed.
  - Language codes are still validated (`^[a-zA-Z]{3,}(_[a-zA-Z]+)?$`, then checked against
    `--list-langs`) before reaching Tesseract.
- **First local git commit.** Scanned first; nothing matched:
  - API keys (`AIza…`, `sk-`, `gsk_`, `ghp_`, private keys)
  - the owner's e-mail or user-folder path; the one path in an old report was redacted to
    `C:\Users\<you>`
  - large files
  - Ignored and verified with `git check-ignore`: `data/`, `uploads/*`, `backups/`,
    `models/`, `logs/`, `.env*`, `frontend/dist/`, `*.backup`, `OPEN_CLAUDE_CODE.cmd` and
    `_dev_scripts/`.
  - The LICENSE copyright line names the owner on purpose.
  - **Not pushed.**

## 2026-12-27 — second audit

Every finding was reproduced on a separate copy with an empty library first, then fixed, then tried again.

| # | Finding | Severity | Status |
|---|---------|----------|--------|
| 9 | DNS rebinding: a website that points its own name at `127.0.0.1` could read the library (`Host: evil.example` → 200) | High | **Fixed**: only this computer's names and plain IP addresses are answered (421) |
| 10 | A foreign website could carry out actions without a readable answer: a new LAN PIN, a backup import, Gemini key tests | High | **Fixed**: foreign `Origin` / cross-site requests → 403, before any route runs |
| 11 | `/docs` and `/redoc` loaded scripts from a CDN | Low | **Fixed**: switched off, with `/openapi.json` |
| 12 | No Content-Security-Policy, `nosniff` or frame protection | Low | **Fixed** for page and API |
| 13 | A malformed JSON backup could fail after the first books were already merged | Medium (data) | **Fixed**: gone through completely before the first write |
| 14 | Pillow 13.0.0, GHSA-rr9w-vmjp-9cg9 (crash in `ImageMath` division) | Low upstream | **Not affected**: `ImageMath` is not used. No fixed version exists yet; upgrade when there is one |

Also checked, nothing found: `npm audit` 0; the other 132 Python packages against OSV.dev; program,
tests, logs, page bundle and all commits for key-shaped strings (only invented ones in tests); no
answer of a parameterless GET route contains a saved key (automatic test).

### Books in their own layout (27 December, `backend/book_tree.py`, `backend/book_view.py`)

Until now a book was shown as plain text only. Its layout is now shown too, never its code: the page receives a
tree of allowed elements that the app builds itself (no `innerHTML`). Scripts, frames, forms, event handlers,
`javascript:` and `data:` addresses are left out; of style sheets only a list of harmless properties is kept, tied to the
book's own area; pictures and fonts come from the book itself and are recognised by their first bytes. Archives are
checked before they are read (paths out of the archive, programs, size and compression, XML entities).
Tests: `tests/test_book_formats.py`, `frontend/e2e/book_formats.mjs`.

Known limits: any program running under the same Windows account can use the local backend and read
`data/`; LAN mode is plain HTTP; findings 3 and 4 stay accepted. No outside expert has tested the app.
