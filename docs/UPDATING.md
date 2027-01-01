# Updating without losing anything

**MangaVerse AI changes itself only when you say so.** It looks for a newer version when you press the button (or once a day, if you
switch that on), shows what changed, and fetches it after a second press. It is put in place at the next start.

Your library, reading places, notes, settings and API key are in your own data folder, not in the program folder:

| | |
|---|---|
| Program | the folder you cloned or unpacked |
| Your data | `%LOCALAPPDATA%\MangaVerseAI\library` (the launcher prints it at every start) |
| Updates: the fetched version, the program files from before | `updates`, beside `data` in the same place |

No step below changes your data.

## From inside the app (version 2.2.0 or newer, unpacked from a ZIP)

1. Settings → Updates → **Look for updates**. Read what changed. If it says "Make a complete backup first": Settings → Storage and Data.
2. **Get version …**. You can go on reading meanwhile.
3. When it says that the version is ready: close the app's window (Ctrl+C) and start `START_MANGAVERSE.cmd` again.

What happens: the package must have the SHA-256 that the release names, and every file in it the one in its own list; otherwise nothing is used. At the
next start the launcher copies the present program files, then puts the new ones in place and installs changed packages (internet needed). `models`, your
own files and your library are not written to. Places, notes, settings and recognised text (no pages, no keys) are also copied into `updates\data-before-….zip`.
The checksums prove that the file arrived as it was published. That the maintainer published it rests on HTTPS and on their GitHub account; there is no separate signature.

- **It does not start?** The launcher takes the version before back by itself and says so.
- **The power went off in the middle?** The next start restores the version before.
- **It runs, but you do not like it?** Settings → Updates → **Go back to version …**, then restart. If the app does not open: close it and run
  `.venv\Scripts\python -m backend.updater --undo` in the program folder.
- **No internet?** The app goes on working as it is. Bring `MangaVerseAI-<version>.zip` from the Releases page on a USB stick, close the app, and run
  `.venv\Scripts\python -m backend.updater --from-file <that ZIP>` in the program folder, then start the app. (If the lists of Python or npm packages changed, the next start needs internet.)

## If you used `git clone`

```powershell
cd MangaVerseAI
git pull --ff-only
.\START_MANGAVERSE.cmd
```

The launcher sees that the lists of packages changed and installs what is new. Models that are there are not fetched again. Back: `git checkout v<the version before>`.

## By hand, from a ZIP (versions before 2.2.0)

1. In the app: Settings → Backup and Restore → Complete backup. Keep the ZIP somewhere else. It holds everything except keys and phone pairings. Close the app.
2. Rename the old program folder, for example to `MangaVerseAI-old`.
3. Unpack the new version to **the same place and name** as before. The library belongs to that place, so it is found again.
4. Move `models` from the old folder to the new one; otherwise the OCR data and the voice are fetched again.
5. Double-click `START_MANGAVERSE.cmd`. When everything works, delete `MangaVerseAI-old`.

Unpacked somewhere else while the old folder still exists, the new copy starts with an empty library of its own, so that two copies never write
to the same one. Close it, rename or delete the old program folder and `library-2`, and start again: it then continues with your library.

Did an older copy keep `data` and `uploads` inside the program folder? Such a folder goes on being used where it is. With an update by hand, move both folders to the new
program folder as well.

## If the library looks damaged

Settings → Backup and Restore → Restore a complete backup. It is checked before anything is replaced, the present library is moved aside, and the restore can be undone.
Then please open an issue (without your books, your key or your library).

A new version may write new fields into your data. Older versions normally ignore them, but that is not tested for every version: this is what the backup is for.

## For the maintainer: publishing a fix

Everybody gets the same version, when they choose to take it. Nobody is updated without their consent.

1. **Fix** it in a clone of the public repository. Never copy a working folder with a library, `models`, logs or keys over it. Add a test that fails without the fix.
2. **Saved data changed?** Read the old form too, and test it with an old library. Never delete what cannot be read. Write `**Backup advised**` into the changelog entry: the app then asks for a backup first.
3. **Version**: raise `APP_VERSION` in `backend/config.py` (third number: fixes; second: new features; first: old data or installations need attention) and add an entry
   `### <date>, <title> (<version>)` on top of `MANGAVERSEAI_CHANGELOG.md`. That text is what people read in the app.
4. **Test**: README, "Testing". Look at `git status` and `git diff --cached --stat`; stage files by name.
5. **Push** to `main` and wait until "checks" is green on GitHub ("clean install" too, when it runs; start it by hand when the launcher, the parts or the updater changed).
6. **Release**: two lines. GitHub then makes the package, its checksums and the release by itself (`.github/workflows/release.yml`); it refuses when the checks are not green or the number is wrong.

   ```powershell
   git tag v2.2.1
   git push origin v2.2.1
   ```
7. **Look**: open the release, then Settings → Updates in an installed copy.

**A release turns out to be bad?** On GitHub: Releases → that release → Edit → "Set as a pre-release" (the app then offers the one before as the newest; it never offers a lower number than the installed one).
Then publish the repaired version with a **higher** number. Do not delete or replace the files of a release and do not move a tag: people who have it could no longer check it.
People who already took the bad one: Settings → Updates → Go back, or `--undo`.

`FROM` in `tools/make_release.py` is the oldest version that can take the step by itself. Raise it only when an update from older ones cannot work, and say here what those people do.
