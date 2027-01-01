# Privacy and network connections

Checked on 27 December 2026 by reading every place in the source that opens a
connection, and by tests that cut the network off (`tests/test_request_guard.py`,
`frontend/e2e/text_tools.mjs`).

MangaVerse AI has no server of its own, no account, no telemetry, no analytics,
no crash reports. It looks for a newer version only when you ask it to.

## Every connection the program can make

| Who connects | To | When | What is sent | Can it be left out? |
|---|---|---|---|---|
| Web page → backend | `127.0.0.1` (your computer) | always | everything you do in the app | no, this is the app |
| Backend → Google Gemini | `generativelanguage.googleapis.com` | only with your own key, for AI narration, translation, questions, "Meaning" | text; page pictures only after you allowed it in Settings → Privacy | yes: no key, or Gemini off |
| Backend → xAI (Grok) | `api.x.ai` | only if you add a Grok key and switch it on (off by default) | what you ask it | yes, off by default |
| App → GitHub | `raw.githubusercontent.com` | only after your yes in the launcher or the button in Settings: OCR language data | the download request, nothing of yours | yes |
| App → GitHub | `api.github.com`, `github.com` | only when you press "Look for updates" or "Get version …", or once a day if you switched that on (off by default) | the request; no name, no version, no library | yes |
| App → Hugging Face | `huggingface.co` | the same way: comic line reader, Mithi voice | the download request, nothing of yours | yes |
| Installation → Python, npm | `pypi.org`, `registry.npmjs.org` | first start, after an update, and for the Mithi voice | the download request | no (voice: yes) |
| Launcher → winget | Microsoft's package source and the publisher of the program | only after your yes: Python, Node.js, Tesseract, Visual C++ Redistributable | the download request (Microsoft's own terms) | yes, install them by hand |
| Browser voices | the browser maker (for example Microsoft) | only if you choose a voice marked "online" | the text being read aloud | yes: a voice marked "offline", or Mithi |
| Extension → backend | `127.0.0.1` | only when you press Capture | the chapter you are reading | yes, optional |
| Extension → the comic site you are on | that site | only when you press Capture | requests for that page's pictures | yes, optional |
| Phone → web page | your computer's Wi-Fi address | only in LAN mode, after pairing with the PIN | what the phone shows and does, over plain HTTP | yes, off by default |

On Google's free tier, Google may use what is sent to improve its products and people may
review it (see Google's Gemini API terms). Do not send anything through it that you would not
want read.

Starting the app, opening a book, turning pages, OCR, notes, search, the Mithi voice and backups
contact nobody. "Local" does not mean "without internet": AI narration and translation need Gemini.

## What keeps it that way

- The backend listens on `127.0.0.1` only. In LAN mode only the finished web page is offered to
  the Wi-Fi, and every request from another device needs a paired device.
- The page is served with a Content-Security-Policy: the browser itself refuses a connection from
  the page to any address but the app.
- Requests that another website sends through your browser are refused (`backend/request_guard.py`).
- API keys are encrypted for your Windows account (DPAPI) in `secrets.json` of your data folder. The page gets
  only "a key is saved" and a masked form. They are in no log and no backup.

## Where your data is

Everything is in two folders, `data/` and `uploads/`, inside your own data folder: `%LOCALAPPDATA%\MangaVerseAI\library` on
Windows. It is not in the program folder. Windows lets only your account and administrators read it. Another person who installs MangaVerse AI
has their own; nothing is shared between installations, and two copies on one computer use separate libraries.

One limit: while the app runs, it answers on `127.0.0.1` to every program on this computer, without a password. Somebody
else who is signed in to the same computer at that moment could open it. Close the app before you hand over a shared computer.

The launcher's logs are in `logs/` beside them. They stay on this computer and can contain addresses with a book's internal number and error texts with folder names;
look through them before you attach one to a bug report.

| Folder or file | Contents | In the complete backup |
|---|---|---|
| `uploads/`, `data/manga`, `data/books`, `data/magic_paste` | imported files, pages, OCR text and corrections, book notes | yes |
| `data/library`, `progress`, `userdata`, `story`, `translation`, `ai`, `settings.json` | library, reading places, notes, pronunciations, narration texts, translations, preferences | yes |
| `data/_trash` | recently deleted | yes |
| `data/secrets.json`, `lan.json`, `capture_pairing.json` | API keys, paired phones, extension pairing | **no** |
| `data/audio` | voice files, made again when needed | no |
| `data/*.jsonl`, usage and quota files | logs and counters without page text or keys | no |

The backup is an ordinary ZIP and **not encrypted**. Anyone who has the file can read your notes
and books.

After a new Windows installation the old `secrets.json` cannot be opened by anyone, not even you:
enter the API key again.
