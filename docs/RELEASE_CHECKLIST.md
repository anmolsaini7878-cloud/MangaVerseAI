# Release checklist

For whoever publishes a version. Do every step on a clean clone of the public repository, never on a working
folder that holds a library, models, logs or keys.

## 1. Tests
- [ ] A new virtual environment with only `backend/requirements.txt` and `backend/requirements-dev.txt`; `pip check`.
- [ ] `python -m unittest discover -s tests -t . -p "test_*.py"`: no failure and no error. Read the reasons of the skipped tests.
- [ ] `cd frontend; npm ci; npm run type-check; npm test; npm run build`, and `npm audit`.
- [ ] `node --test extension/background.test.mjs extension/lib.test.mjs`.
- [ ] Browser suites: `python tests\e2e_run_all.py` (Chrome, Tesseract). They use a throwaway library and no real AI provider.
- [ ] Automatic checks on GitHub are green.

Tests with a stand-in for Google prove the app's own behaviour, not that Google answers. Say so when you report results.

## 2. A new person's first start
- [ ] The workflow "clean install" on GitHub is green: a fresh Windows, only the launcher, real OCR in every language (`tests/check_clean_install.py`).
- [ ] Start with `START_MANGAVERSE.cmd` under an account that never used the app: the library is empty and no key is set.
- [ ] Import a file of your own making, close, start again: it is still there.
- [ ] Nothing was written into the program folder (`git status` is clean).
- [ ] Update from the version before, as in `docs/UPDATING.md`: books, places and settings are still there. From inside the app, with a broken version and back: `python tests\check_update.py <empty folder>`.

## 3. Privacy
- [ ] `git status --ignored` and `git diff --cached --stat`: every file is known. Stage by name, never with `git add .`.
- [ ] No key, token, `.env`, library, database, log, model, personal path, e-mail address or real book page. Look at every new picture.
- [ ] New test texts and names are invented, not copied from a book.
- [ ] Without a key the AI features say `available: false`; without consent no page picture leaves the computer (tests).

## 4. Licences
- [ ] `THIRD_PARTY_NOTICES.md` names every new library; its licence allows the use.
- [ ] Changes to `backend/vendor_mithi/` are written down in its `NOTICE.md`.
- [ ] No model, voice pack, font or OCR model is attached to a release. The Manga109-s based OCR models are fetched by each user under their own terms.

## 5. Publishing
- [ ] `APP_VERSION` and `MANGAVERSEAI_CHANGELOG.md` say the same version.
- [ ] Steps in `docs/UPDATING.md`, "For the maintainer": the tag makes the release.

## Never tested so far
- A real phone on the same Wi-Fi (only simulated phone sizes and the pairing itself).
- macOS and Linux.
- The sound of the voices by ear in every language.
