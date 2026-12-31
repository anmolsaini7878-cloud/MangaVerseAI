# Updating without losing anything

**MangaVerse AI does not update itself.** It never looks for updates and never downloads or runs code on its own. You decide
when, and you do it by hand. That is on purpose: a program that replaces itself can break itself.

Your library, reading places, notes, settings and API key are in your own data folder, not in the program folder:

| | |
|---|---|
| Program | the folder you cloned or unpacked |
| Your data | `%LOCALAPPDATA%\MangaVerseAI\library` (the launcher prints it at every start) |

No step below touches the second one.

## Before every update: a backup

1. In the app: Settings → Backup and Restore → Complete backup. Keep the ZIP somewhere else. It holds everything except keys and phone pairings.
2. Close the app (Ctrl+C in its window).
3. For a copy with the key too: copy the folder `%LOCALAPPDATA%\MangaVerseAI`. It is private; the key in it opens only under your Windows account.

## If you used `git clone`

```powershell
cd MangaVerseAI
git pull --ff-only
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
cd frontend; npm ci; cd ..
powershell -ExecutionPolicy Bypass -File .\RUN_MANGAVERSE.ps1
```

If you use the offline voice or the better OCR, also install `backend\requirements-tts.txt` again.

## If you unpacked a ZIP

1. Rename the old program folder, for example to `MangaVerseAI-old`.
2. Unpack the new version to **the same place and name** as before. The library belongs to that place, so it is found again.
3. Move `models` from the old folder to the new one, if you had downloaded voices or OCR models.
4. Do the installation lines of the README ("Setup"), then start.
5. When everything works, delete `MangaVerseAI-old`.

Unpacked somewhere else while the old folder still exists, the new copy starts with an empty library of its own, so that two copies never write
to the same one. Close it, rename or delete the old program folder and `library-2`, and start again: it then continues with your library.

Did an older copy keep `data` and `uploads` inside the program folder? Such a folder goes on being used where it is. With a ZIP update, move both folders to the new
program folder as well.

## If the new version does not work

1. Close it. Go back to the earlier program: `git checkout <the version before>` or rename `MangaVerseAI-old` back. Your data was not changed by the update itself.
2. If the library looks damaged: Settings → Backup and Restore → Restore a complete backup. It is checked before anything is replaced, the present library is moved aside, and the
   restore can be undone.
3. Please open an issue (without your books, your key or your library).

A new version may write new fields into your data. Older versions normally ignore them, but that is not tested for every version: this is what the backup is for.

## For the maintainer: publishing a fix

1. Change the code in a clone of the public repository. Never copy a working folder with a library, `models`, logs or keys over it.
2. Add an entry to `MANGAVERSEAI_CHANGELOG.md` and raise `APP_VERSION` in `backend/config.py`.
3. If the form of saved data changes: read the old form too, and test it with an old library. Never delete what cannot be read.
4. Run the tests (README, "Testing"), look at `git status` and `git diff --cached --stat`, and stage files by name.
5. Push, wait for the automatic checks, then on GitHub: Releases → Draft a new release → a tag such as `v2.0.1` → what changed, and whether a backup is especially advised.
   GitHub adds the source ZIP itself. Attach nothing else: no models, no library.
