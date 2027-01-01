# MangaVerseAI — Changelog

## [Unreleased] — master build (started 2026-12-06)

### 2027-01-01, updates from inside the app (2.2.0)

- **Settings → Updates**: look for a newer version, read what changed, fetch it; it is put in place at the next start. Only after a press of the button
  (or a daily look, if you switch that on). The package is checked by SHA-256, file by file. Your library, settings, key and models are not touched.
- The program files from before are kept. A new version that does not start is taken back by the launcher; "Go back" does the same when you ask. An update that was interrupted is undone at the next start.
- Without internet: `.venv\Scripts\python -m backend.updater --from-file <ZIP>`. `docs/UPDATING.md` has all ways, and how a new version is published.
- **Books with Windows' "Animation effects" switched off**: after other letter sizes the page could show other words than before, or not the chosen paragraph. Places were measured while
  the letters still had their old size. Found on GitHub's computers, where the effects are off.
- On a slow start the app could announce a chapter captured earlier as if it had just arrived.
- The first start from a PowerShell 7 window stopped with "Get-FileHash is not recognized"; it works now.
- A command window opened before Node.js was installed no longer says that Node.js is missing. The app says its real version (it said 1.0.0).

### 2027-01-01, the same app checked on other computers (2.1.1)

- OCR, page with Japanese or Chinese and a bubble in Latin letters: two lines of that bubble were joined without a space ("WAIT FORME"). Press "Re-run OCR" on a book for its old pages.
- GitHub now checks the installation on a Windows without Python, Node.js and Tesseract, an update from 2.0.0 with own data, what the offline voice
  says (a speech recogniser writes it down), and the browser suites with the real OCR and voice. Also new there: upright Chinese and a manga page whose panels are read in order.
- README: Story Mode, Magic Copy-Paste, phones, Edge's voices were missing in the list of features. The terms of the Manga109-s data are described exactly.

### 2027-01-01, a complete installation from the first start (2.1.0)

- **The first start sets everything up** (`START_MANGAVERSE.cmd` or `RUN_MANGAVERSE.ps1`): after a yes it installs what is missing of Python, Node.js,
  Tesseract and the Visual C++ Redistributable, makes `.venv`, and installs the packages. After an update it installs what changed by itself.
- **OCR in all languages without searching for files**: English, Hindi, Japanese (also vertical), Korean, Chinese (both, also vertical) and Spanish data, the comic
  line reader and the offline voice are fetched from their publishers (`backend/parts.py`), in fixed versions, checked by SHA-256. A broken download goes on where it stopped.
  The same in Settings → OCR Configuration, with progress and Stop; used at once, without a restart. Until now a new installation read only English and Hindi.
- The Mithi voice's files had no fixed version and seven of them no checksum; now all have both. Its button also installs its Python packages.
- A `TESSDATA_PREFIX` of the computer whose folder lacks languages no longer hides the installed ones.
- List of all models: `docs/MODELS.md`. New check on GitHub: a fresh Windows installs the app and reads every language for real.

### 2026-12-31, first public version (2.0.0)

- **Your library is outside the program folder now**: `%LOCALAPPDATA%\MangaVerseAI\library` (`backend/data_location.py`). An update cannot touch it, each Windows
  account has its own, and two copies of the program never share one by accident. A program folder that already holds a library goes on using it. The launcher prints the place; logs are beside it.
- How to update safely, and how a fix is published: `docs/UPDATING.md`. There is no automatic update.
- Tests that need Japanese OCR data or the Mithi voice model are skipped with the reason when it is missing; five of them ended in an error.
- **Magic Copy-Paste without the text recognition data for Japanese, Korean or Chinese** (a new installation): such a chapter was read with the
  English model and its wrong letters were spoken aloud. Now nothing is spoken; Play stops there, names the missing data and offers AI narration.
  Pictures are looked at again once the data is added. Spanish pictures are no longer taken for English.
- Examples and tests use made-up names and lines.

### 2026-12-31, found by using the app like a new reader

- **Reader:** page 2, two pages side by side, and back to one page showed page 1, and saved it as the reader's place. It is page 2 again.
- **Reader:** a picture more than twice as high as wide (one long strip) with vertical Japanese lettering opened as one page, too small to
  read. It opens in vertical scroll; its reading direction and the order of its text are found as before.
- **Story Mode:** when the story ended while the Story tools were open, they disappeared with the answer somebody was waiting for. They stay.
- Library: "1 page" instead of "1 pages". `.claude/` is ignored by git.

### 2026-12-31, who says a line

- **Speakers** (Story Mode and Magic Copy-Paste): a line could be given to the wrong person of a scene, because Gemini went by turns and was
  never shown where a speech bubble's tail ends. The app now finds each bubble's tail itself (`backend/speaker_sheet.py`, plain image work, no
  new package) and sends numbered cut-outs - the bubble with what its tail leads to - as one more image of the SAME request. Gemini first
  says who is drawn there, then tells the page.
- The answer is compared with that: a line given to somebody else than its tail leads to, to nobody drawn, or to the very person it calls, is
  kept in its place without a named speaker, and one note says why. Until now "speaker not confirmed" stood on nearly every line, right or
  wrong, and was saved but never shown; a speaker the picture confirms has no note any more.
- **Names**: "Haruka, the tide is coming!" was sometimes said by "Haruka". A line that calls the very person who says it is impossible, so the
  app takes the name off that person and uses the description of their look from the same answer; without a description
  their lines are told as "someone" with one note. What each person looks like goes with their name to the next pages' notes; before, the next page got "Haruka" without a hint who that is.
- **Tails that cross, or lead under another bubble**: Gemini gave each line to whoever stands below the bubble, even with the right cut-out in front of it. The place
  such a tail leads to is now shown a second time without words, under a number of its own; Gemini only says who is drawn there, and the app joins the line,
  its tail and that person itself - in the dialogue, the voices and the storyteller's words. Where a place is not seen clearly, nobody is named and one note says so.
- **Magic Copy-Paste, order of the lines**: Gemini was never told how a pasted manga page is read (Story Mode always told it), and on some pages
  the reply came before the question. It now gets the same reading order; an answer in another order has a warning, which Magic did not keep before.
  Narrations that are saved already stay valid.
- **Two people who look alike**: tails that end far apart in one panel are named as two people in the request. An answer that still sees one person
  there names nobody for those lines, with one note. "Haruka" calling "ハルカ" is recognised as the same name in two scripts.
- A line without a certain speaker is told as "someone" by the storyteller too; before, only the list of lines left the name out.
- People are described in the language of the narration; "द पर्सन विद ए हैट" or
  "the man in the suit" inside a Hindi story is translated.
- The narration instruction names the language ("in Hindi") where it asks how people look; "the narration's language" let a small model describe
  them in English, and such a page cost a second small request. A sentence right behind a closing quotation mark is set apart from it.
- A tail that runs into the edge of its panel is a voice from outside: decided from the pixels, never given to somebody drawn in another panel.
- **Story memory:** an answer of Gemini without any memory in it (`{}`, another shape, all lists empty) was saved as the new memory and
  emptied what was known. It is an error now, and nothing changes. A summary without text says why, instead of showing nothing.
- HTTP 408 from Google is told as "no answer in time", no longer as an unknown error.
- Limits: two people drawn almost alike can still be mixed up, without a note when their bubbles stand in different panels; a tail that is covered, very short or part of a see-through bubble may not be found; then Gemini judges from the surroundings alone.
- `e2e/universal.mjs` waits until the Import button can be used, instead of 400 ms (its one failure on 31 Dec under load).

### 2026-12-31, what real answers of Gemini still got wrong

- **Story Mode, order and speakers:** no page goes to Gemini before it is read locally. Before, only the asked page was; the pages prepared
  with it went without their text, and a Japanese comic came back in the wrong order with lines given to the wrong people. The asked page is
  waited for up to 8 s (only the first page after a start needs more than one; the request goes as soon as it is read), the next ones 0.6 s; one that is not ready goes with the next request.
  The next pages are read in the background from the moment a story is opened, and give way to a request that is being prepared.
- A single Gurmukhi (or other neighbouring Indian) letter inside a Hindi word of an answer becomes the same Hindi letter; the voice used to leave it out.
- The note "the local OCR was too poor" no longer appears for a page that was not read at all.
- **Hindi that was English in Hindi letters** ("द मैप इज़ वेट") is recognised and translated, in narration, Books and the Studio.
- **Recap and summary** are checked for their language like narration; a Hindi recap no longer stays in English letters. A recap adds no
  feelings or importance that the pages do not tell.
- A line that tells about somebody by name and was given to that very person is marked as "not confirmed".

### 2026-12-30, full screen follows the reading

- **Magic Copy-Paste:** going into or out of full screen while a chapter is read, and Play in full screen, show the picture or text that is
  being read; before, the view began somewhere else until the next part. The controls no longer cover its top. A scroll by hand is left alone.
- Manga Reader and Books did this already and were not changed. `e2e/follow.mjs` checks all three in real full screen.

### 2026-12-30, third part (completion)
- **Story memory** showed a relationship as raw data (`{"a":"Mira","b":"Kael",...}`); found with the first real Gemini memory. It is told in words.
- **Grok** (off by default): an answer that is cut off or is not an object was "Internal Server Error" and stayed counted as running; it is said and
  counted as failed now. A wrong key, which xAI refuses with 400, is called a wrong key. `tests/test_grok_wire.py` goes through a real connection
  to a stand-in server; no real xAI request has ever been made.
- **Phones:** the 180 days of a pairing were kept by the phone's browser only; the server counts them now, too. The LAN check also proves that a
  removed device, an old PIN and a switched-off LAN are refused at once.
- **Narration rules** (Story and Magic): bubbles of different people are never told as one quote said together, "me" does not become "us", and a
  name written in kana or hangul keeps its sounds. These are instructions to Gemini, not a guarantee:
  the page has a note when "me" became "us" all the same (it did in one of 12 pictures).
- **No voice for Japanese, Korean, Chinese or Spanish:** the message advised the Mithi voice, and Mithi then sent the reader back to the browser voice.
  It says now how to get a voice for that language, and to reload the page when Chrome was only just started (it can miss its online voices then); Mithi is offered only for Hindi and English.
- **Launcher:** when a part stops by itself, it says which one, with its code and log file, and ends with an error code.
- **README:** what to install first and where, data and privacy, updating; two outdated limitations corrected. Attribution: Anmol.
- Tests: `integration_matrix.py` says for all 203 addresses what they are for, and demands a successful backend answer for those no page calls.
  `magic_timeouts` part A gave the real voice only 2.5 s (the app gives 90 s) and failed on a busy computer; it uses the app's limit now.
- The browser suites left a Chrome profile (50-150 MB) behind at every start and in time filled a whole drive; `e2e_run_all.py` removes them now.

### 2026-12-30, second part (what happens between Google and the page)
- **An answer that Gemini cut off or stopped half way** is no longer taken for a whole one. Translation Studio, "What does it mean", the
  Assistant and the AI Story Panel showed it as finished; a cut translation was also saved and came back every time. Now it is said, nothing
  is saved, and it can be asked again. Books says that Google's content rules stopped the answer and does not ask a second time by itself.
- **A network that wants a sign-in first** (hotel, hotspot): its page came back instead of Gemini's answer and was shown as
  "Expecting value: line 1 column 1"; in a story the page even counted as impossible to narrate. It is treated as "no connection" now.
- **Settings → Narration → Narration language** did nothing: it was saved, but every page used the language under General. Both are one choice
  now, with all the languages, and it counts at once (before, only after a reload).
- **A reading queue with a wrong page number** is refused in words; it was "Internal Server Error".
- **Settings → Grok → Remove key** said "Key removed; Grok switched off." also when the server had refused and the key was still there.
  **Settings → Browser extension**: a pairing that could not be removed (or made) was passed over in silence; the extension could still send
  pages. Both say now what happened.
- **Who says a line that calls a name** (seen with real Gemini): "Haruka, the bell won't ring!" was given to Haruka. The
  shared instructions of Story and Magic say now that the called name is the listener; if an answer still does it, the page has a note.
- **Story Mode** said "Reading stopped here" on a page in another language while Gemini was already preparing it. Now only when it has stopped.
- **Settings → API usage** listed pages still to be narrated for books that had been deleted.
- Tests: every button is followed from the page to the server and back. `every_action.mjs` presses the buttons no other suite pressed, and
  `integration_matrix.py` compares what really left the browser with every address of the server.
- Tests: `tests/gemini_wire.py` stands in for Google itself, not for parts of the app; every AI feature goes through every way an answer can
  end (`test_gemini_wire.py`, in the browser `e2e_run_all.py --only wire`). `test_every_address.py` sends wrong input to every address of the
  server. `release_gate.py` names the code its result belongs to.

### 2026-12-30 (phones, names, a small Gemini model)
- **Settings → Devices** has "How to connect your phone or tablet": nine steps and thirteen problems that open with a click (connection refused
  or timed out, Windows Firewall, Public network, hotspot, missing or wrong PIN, changed address ...). It is always there, also while the
  switch is off. Address and port are the app's own. No advice switches a protection off. The panel says when the restart is still missing;
  before, the phone just got "connection refused". The computer's main address stands first. PIN, pairing and the local backend are unchanged.
- **English narration says Japanese and Korean names by their own vowels**: "Makoto" was "mack-OH-ro", "Takeshi" "TAKE-shee", "Minami"
  "min-AM-ee". A general rule for romanised words that are in no English dictionary; also for names in capitals inside Hindi.
- **Hindi narration from a small Gemini model** (gemini-3.1-flash-lite, seen in a real fourteen page story): short lines that stayed in English
  ("Follow the fox.") are translated; Hindi in English letters is asked for once more, never a third time; "X says" is not said again inside
  the quote; "Tomoe Tomoe says" is "Tomoe says".
- **A name left in the letters of the page** ("誠 जवाब देता है", seen with gemini-3.5-flash-lite) is written the way it is said, in every
  narration language that has other letters. One small request, only when it happens; the page is never refused for it.
- **A page whose picture is cut off in its file** says so when its text is read. It was "Internal Server Error".
- **A damaged archive, a damaged PDF and a PDF with a password** are explained in plain words at the import.

### 2026-12-29 (ready for new users: checked in a new, separate installation)
- **Books**: a book can be deleted. It is asked first, moves to "Recently deleted" at the bottom of the page with its place, notes and
  translations, and can be restored. If the same file was imported again meanwhile, the two copies change places; neither is lost.
- **Text recognition without the optional models**: a page with a few words in one big balloon was saved as "no text" (3 of 8 clean pages).
  Such a balloon is read on its own now; only confident words count, drawings stay without text.
- **A language whose recognition data is not installed** (Japanese, Korean, Chinese, Hindi) is said to be missing. It was read as English,
  which gave wrong letters.
- **Story Mode**: a chapter in which nothing could be read says so and why; it said "End of story". Without a key the main button starts
  reading the pages' own text (it was "Rebuild from OCR", which did nothing there). "Narration" shows the language that is heard, also with
  the Mithi voice. Settings no longer calls the Mithi voice installed before it
  is downloaded. A book's language is shown by its name ("English"), not as a code. "Read the pages' own text" also reads text that is in another language
  than the narration; it stopped at page 1 and asked the same again. A finished story no longer causes an error in the log when it is opened.
- **Settings and language lists** keep the keyboard focus after a choice was saved. "Test vision" offers the library's manga instead of asking for an ID.
- **Magic Copy-Paste**: what narration waits for ("asked again in 24 s", "Ask now") or why it stopped stays in sight under the controls.
  With the page scrolled down to a picture the controls covered it. In Books these messages come first. Books says
  "Showing the Hindi translation" only once some of it is there.
- **Books**: a translation asked for with the button was asked again from Gemini also after "Read original instead", Stop or leaving the
  book (seen during a real 503). Now it ends there.
- **Reading place** (Reader, Books, Magic Copy-Paste, Story Mode): a page closed or reloaded while its place was still being saved (slow
  computer) could open at an older place. The place on its way is sent again when the page is left.
- **AI Story Panel**: what is written under "Additional context" was sent to Gemini as doubtful page text and ignored. It goes as the
  reader's own note now, apart from the text of the page. Two quick clicks on Ask are one request.
- **Reading Assistant**: when Gemini gives no answer, the reason and the question stay on the page; a notice alone was gone after 4 seconds.
  Notices about a problem stay 10 seconds.
- **Without Tesseract** the app says what to install.
- **Start script**: a missing Python folder, a missing package and a port in use are told with the command to run.
- **Mithi voice on a new computer**: after the documented installation it said "missing: transformers, safetensors" and could not be
  downloaded. The download now brings the ONNX files the app speaks with (checked by SHA-256, no program code), PyTorch is not needed, and a
  DLL of an unused package that Windows blocks no longer silences it.
- **Magic Copy-Paste**: when a picture's language data is missing, Gemini can still narrate the picture; nothing wrong is saved.
- Packages for running the tests are listed in `backend/requirements-dev.txt`.
- New checks in `tests/test_user_ready.py`, `frontend/e2e/books.mjs`, `frontend/e2e/story.mjs`, `keepFocus.test.ts` and `nothingRead.test.ts`.

### 2026-12-29 (release check, last fixes)
- **Story Mode**: between two pages the button said "Play" or "Preparing…" for a moment, and a Pause pressed then stopped the story or was
  lost. It stays "Pause" there; pressed, the next page does not begin until Continue.
- **Reading Assistant and Translation Studio**: a failed Gemini request is told in plain words with its code, not as Google's raw JSON.
- **Magic Copy-Paste**: a chapter removed while its pictures are still being read leaves no empty folder behind.
- New checks in `tests/test_release_check.py` and `frontend/e2e/stop.mjs`.

### 2026-12-29 (paste with the pictures inside the copied page)
- **Magic Copy-Paste**: a paste whose copied HTML holds the pictures themselves was refused above 1 MB ("malformed upload"), a limit of the
  form reader. The intended limit of 32 MB applies now, and a larger page is told so. The browser extension's upload is unchanged.
- New checks in `tests/test_magic_paste.py`.

### 2026-12-29 (release check in the real browser)
- **Translation Studio and Reading Assistant**: a translation that failed is said to have failed, with the reason and Retry. The Studio said
  "Translated via gemini." over an empty box, the Assistant added an empty answer. The Studio's button names the language that is chosen
  (it said English for Korean, Chinese and Spanish).
- **When the app's own server does not answer**: Library and Home no longer say that the library is empty, and the AI pages no longer say
  that no provider is configured. They say what happened and fill themselves when the server answers again.
- **Voices**: "IT" and "US" in a shouted line inside normal text ("She shouts, SOMEONE TOOK IT!") are read as words, not spelled.
- New checks: `frontend/src/lib/translationResult.test.ts`; more in `frontend/e2e/studio.mjs` and `frontend/e2e/app_shell.mjs`.

### 2026-12-29 (narration stood still at one picture while Gemini was slow)
- **Cause**: the app gave up on Gemini after 90 seconds without a word (Google was told 120 s for the whole answer), although good answers
  took up to 132 s; then it sent the same four-picture request again, with the same limit. Magic Copy-Paste and Story Mode shared this.
- **Time limit** 150 s; 200 s for 20 minutes after a request got no answer. Google is no longer told to end an answer that is arriving.
- **The next try is a smaller request**: after no answer half as many pictures go together, down to one. A picture that was not
  answered three times ends the automatic tries (four, as before, when Gemini says it is busy); Retry goes on from that picture.
- **No second long pause** after a request that already took minutes.
- New checks: `tests/test_slow_gemini.py`, `frontend/e2e/slow_gemini.mjs` (`MV_E2E_ONLY_SLOW=1`).

### 2026-12-29 (acceptance check of the whole program)
- **Story Mode**: the loading sign no longer stays over a page that is there (it did when narration turned to a picture the browser
  already had). A picture that cannot be loaded can be tried again.
- **Story Mode, the place**: a story left on a page without AI narration opens at that page again, not at the last narrated one before it;
  opening it asks Gemini nothing.
- **OCR page**: a fault while loading the saved text is said as one, with Try again; it looked like a page that had never been read.
  "Run OCR" says what it is doing.
- **Magic Copy-Paste and OCR page**: a picture that cannot be loaded is said, no longer an empty place. **Books**: a book that is not there
  no longer says "Loading…".
- New browser check: `frontend/e2e/pictures.mjs` (`MV_E2E_ONLY_PICTURES=1`).

### 2026-12-28 (Magic Copy: Play shows what Preview shows)
- **A heading hid the first picture**: in "one page at a time" the player drew only the part being read, so a chapter that begins with a
  heading showed the heading alone until it had been read. The player now draws the whole page: its picture with its text, in order.
- New check for every kind of captured chapter, Preview against Play: `frontend/e2e/magic_play.mjs` (`MV_E2E_ONLY_MAGIC_PLAY=1`).

### 2026-12-28 (final stabilization, preparation for a public source)
- **New installations start**: `numpy` and `tzdata` were missing from `backend/requirements.txt`.
- **OCR models for everyone**: `python -m backend.get_ocr_models` fetches the line reader's models, only when you ask, checked file by file.
- **About & Limitations**: a note about OCR accuracy, in English and Hindi.
- README, notices and privacy page brought up to date; working reports are left out of the public source.

### 2026-12-28 (final audit)
- **English story read by Mithi set to Hindi**: numbers and signs are said in English ("eighteen", no longer "अठारह").
- **Text corrected by hand** is replaced by "Re-OCR" only after asking.
- **Older comics** are checked once for their reading direction; the other direction is offered, never applied.
- **Phones held sideways**: Story Mode's buttons are reachable; larger buttons on touch screens; every control has a name.
- **Bubble order**: two panels parted by one drawn line, without a white gap, were read as one panel; now one after the other.

### 2026-12-28 (Korean, Hindi and drawn sounds)
- **Korean**: on 34 comic pages never seen before 48 % -> 66 % of the speech bubbles without a wrong letter; several readers agree letter by letter.
- **Hindi**: slanted lettering, small labels and the signs above the letters; 39 % -> 57 % of the words on photos of signs.
- **Pages with much artwork** no longer lose the lines that were read correctly.
- **Drawn sounds** are known as such; Settings -> Narration: speak them or not. Unclear ones are shown, not said aloud.
- Tables, limits and the readers compared: `docs/OCR_KOREAN_HINDI_28DEC.md`. Saved readings and corrections are not touched.

### 2026-12-28 (much better page reading; names with long vowels)
- **OCR**: pages are read line by line with comic-lettering models beside Tesseract (`backend/line_ocr.py`), on this computer, on the
  CPU. Held-out real comic pages in six languages: 45 % -> 77 % of the speech bubbles without a wrong letter, and faster.
  Tables, what is still wrong and the off switch: `docs/OCR_ACCURACY_28DEC.md`. Saved readings and corrections are not touched.
- **Bubbles**: two bubbles standing close side by side are no longer read as one sentence.
- **Names**: Tōru, Gojō, Kyōko, Jun'ichi, Lǐ, Nüwa and Taeshik were not recognised as names, and the voice said the
  accent aloud ("T, o macron, ru"; "caf, E acute"). Both fixed for every reader and both voices.
- **Names in an English edition** of a Japanese, Korean or Chinese story (Makoto, Hikari ...) are now said by the rules of
  their own language when at least three names agree on it; before, English rules were used. Your own dictionary entries still win.

### 2026-12-28 (faster page reading, whole Japanese dialogue, chosen paragraph stays in view)
- **Books, one page at a time**: the paragraph you choose is shown and stays the reading place, also after a change of
  letters, theme, layout or window size. (A late timer took the app's own scrolling for yours; the first paragraph behind a cover
  was never shown; a click on a paragraph that is a dead link did nothing.)
- **Books, notes and links**: on a slow or busy computer a note opened right after "Back" could jump away to the top of the section.
- **Japanese dialogue**: a speech bubble of several short columns was read across instead of down, and dialogue beside a
  large piece of artwork was left out as if it were a reading aid. Whole lines on the measured pages: see below.
- **OCR speed**: the language check and the reading share one run where they are the same run; otherwise they work side by side;
  large Japanese scans are read at the size Tesseract reads best; the same models in a form computed faster
  (`python -m backend.quick_models`, made on this computer, optional).
- **Magic Copy-Paste**: two pictures are read ahead at once (one could not keep up since the language check was added).
- **Complete backup**: "Do not restore" could fail when the page asked for the state at the same moment (Windows does not
  delete a file that is being read); the restore stayed planned for the next start.
- **No made-up letters**: a page whose language nobody knows and where nothing was read surely shows no text and says why
  (it used to show Latin and Hindi letters from the artwork). Empty boxes are no longer "Japanese" or "Korean".
- Measurements before and after: `docs/OCR_SPEED_28DEC.md`. Pages already read, corrections and narration are not touched.

### 2026-12-27 (the language of every page is found automatically)
- **No OCR language to set**: each page or picture is read in the language found in its own lettering (English, Hindi,
  Japanese, Korean, Simplified and Traditional Chinese, Spanish), with all of them on a mixed page. Not from the title or file name.
  Manga Reader, Re-run OCR, scanned books, Magic Copy-Paste and extension captures use the same check
  (`backend/page_language.py`); it is local and sends nothing. A language chosen by you for a page or book wins.
- **Not sure** is said as such: then the book's language is used, and Chinese of unknown script is read with both models.
- **Saved** with the page: a page already read is not checked again; corrections are never replaced. An old unsure
  "English + Hindi" reading is read once more, and kept when the new one is worse.
- **Settings**: "Automatic" (the old default "English + Hindi" means it too; "Always ..." keeps a fixed choice) and
  which language models are installed, missing or damaged.
- **Limits**: a new page takes about 1-4 s longer once, a Japanese one 3-10 s, a crowded one more (a clear English page after an English one: nothing); lone sound effects and
  hundred-year-old Chinese newspaper print are not recognised.
- **Unchanged**: how many pages go into one AI request (a page not read yet counts as unknown, not as another language).

### 2026-12-27 (Continue goes on exactly where you stopped)
- **Books, Manga Reader, Story Mode, Magic Copy-Paste**: reading aloud goes on with the next sentence after the last one
  heard to its end, not with the beginning of the paragraph or page. The Mithi voice is resumed per audio part (1-3
  sentences), because it reports no word times. A place belongs to one exact text: after a new translation or
  another narration it begins at that paragraph or page instead of guessing.
- **Books**: the words on top of the page come back, also with other letters, margins, page modes or window sizes.
  **Manga Reader**: the part of a tall page (vertical), and in two-page view the page that was being read.
- **Page mode in Books**: the page turns when the voice gets there (it was only estimated by time).
- **Saving the place**: one write at a time, the newest wins, also when the window is closed; a late older write is refused.
- **Fixed**: a data file held for a moment by another program was taken for empty (keys, library list, settings,
  corrected page text and others), and the next save could have replaced it; lines kept or dropped quickly one after the other, or two keys
  saved at once, could be lost; a name corrected during an AI memory update was overwritten; five requests with wrong input or
  a rebuilt story memory ended in "Internal Server Error".

### 2026-12-27 (Books: every common format, and a complete reader)
- **Import**: EPUB, PDF, DOCX, DOC, ODT, RTF, TXT, HTML, Markdown, FB2, MOBI and AZW/AZW3, recognised by their contents.
  Protected (DRM), damaged and wrongly named files are refused with the reason. Not supported: KFX, and anything
  with copy protection. No new program is needed; see `backend/book_formats.py` and `backend/book_mobi.py`.
- **Books Reader**: the book's own layout (headings, pictures, tables, lists, notes, links) and the real pages of a PDF;
  contents, search in the whole book, scroll / one page / two pages, text size, font, line height, margins,
  alignment, dark / sepia / white, full screen, and a way back after a jump.
- **Books imported before** get all this without being imported again; their text, places and notes are unchanged.
- **Reading aloud** begins a chapter with its title, and footnotes are read after their section.
- **Safety**: nothing in a book can run or load anything from outside; only its pictures and fonts are served.

### 2026-12-27 (complete backup, notes and meanings in the text, closed to other websites)
- **Complete backup** (Settings → Backup and Restore): the whole library in one ZIP, for a new computer or a new
  Windows installation. Checked completely before a restore; put in place at the next start; the present library
  is set aside and can be put back; an interrupted restore is undone by itself. No API keys in it.
- **Select words** in Books, Story, Magic (or an area in the Reader): "Meaning" explains them from the lines around
  them, says when it is not certain, and is saved (one Gemini request, only on a click).
- **Highlights, notes and bookmarks** in Books and Magic too; notes can be edited in the Reader.
- **My pronunciations** (Settings → Narration): words for every book; entries can be edited everywhere.
- **Reader, "Select area"**: the frame now lies exactly over the page. On pages shown narrower than 400 pixels it was wider
  than the page, so another part than the chosen one was read aloud or saved.
- **Security**: other websites open in the same browser can neither read the library nor carry out actions; the page
  may connect to the app only. See `docs/SECURITY_AUDIT.md` and `docs/PRIVACY_AND_NETWORK.md`.

### 2026-12-27 (no silence in the middle of a page)
- **Mithi**: the voice went quiet several times inside a page (about 17 s in all on one page), because a long part took longer to generate
  than it plays. The prosody writer now keeps its earlier work instead of repeating it for every sound: the
  same writing, and long parts are as fast as short ones. If the weights ever differ, the old way is used.
- **Parts of a page** are planned with the listening speed and with all the voice made so far.
- A silence over 1 s is written to `data/narration_timeline.jsonl` with its reason (`silence`).

### 2026-12-27 (every line in the narration language, and every sentence told)
- **Lines Gemini left untranslated** (or Hindi spelled in English letters) are translated in one small second
  request and put back in their place; the rest of the answer is kept. Half-translated pages, which used to be
  saved as if they were fine, are found too.
- **Sentences printed on a page are no longer cut out** by the check for invented looks and guesses.
- **Prose pages** (novels, English): the page's sentences are compared with the answer; a forgotten one is
  translated and told in its place, or reported.
- One odd page no longer makes an English book "Japanese" for Gemini; a summary in the wrong language is not
  handed on to the next pages; one answer has an upper length (one had run on for 113 s).

### 2026-12-26 (reliability while reading)
- **A good group answer is never asked for again**: picture numbers of the chapter, counting from 0, another
  wrapping or a raw line break no longer throw the whole answer away (the stop at picture 6 of 32).
- **Manga Reader**: another layout while a page is read aloud neither reads it again nor separates the
  shown page from the voice.
- **Magic Copy-Paste**: "Next" goes forward in right-to-left books too (it went back).
- **Import**: a large EPUB, PDF or text is read beside the server's other work, and faster.
- New browser test `e2e/switches.mjs`: layout, language, page, pause and reopening while the voice speaks.

### 2026-12-26 (narration quality in both languages, Translation Studio, public source)
- **English narration** has rules as exact as the Hindi one: steady tense, articles, one name and one
  pronoun per person, no camera talk, idiomatic dialogue. One person called "the girl in the green dress" and
  "the young woman in the green dress" on different pages is known as one.
- **Hindi narration and translation**: an everyday Hindi word is no longer replaced by an English one.
- **Translation Studio**: a saved translation belongs to its text, languages, model, prompt version, book and
  page; a late answer is never shown under another language; all six languages are offered; a page's saved
  translation is found again when the book's language is known. Translations saved earlier stay valid.
- **Public source**: no paths of one computer in program, tests or instructions; private chapters, notes and
  databases are git-ignored, and the tests that need them are skipped with a reason.

### 2026-12-07 (narration failure repair)

**Speech errors ("synthesis-failed")**
- **Tutorial**: a voice-list refresh switched a chosen Mithi voice back to browser
  speech. The choice now sticks (`useTutorialVoice.ts`), and errors are caught and
  shown.
- **One narrator at a time** (`narration/playbackOwner.ts`): starting one engine
  stops the other cleanly, with no false "interrupted" error.
- **Browser voice** (`SpeechSynthesisNarrator.ts`):
  - waits for the asynchronous voice list
  - emoji, arrows and other symbols are no longer read aloud; text with nothing
    speakable is skipped honestly
  - a start watchdog catches utterances that never begin
  - recovery is bounded: retry the same sentence, then switch to another voice
    for the same language (with a notice), then stop with a clear message.
    Never "idle", so a page is never silently skipped.
  - an honest "No <language> voice" message replaces silent wrong-language
    speech
- **Settings race**: narration now waits up to 3 s for saved settings before
  speaking, so the saved engine is used.
- **Story page**: now shows narration errors, with Retry, "Use Mithi local voice"
  and Dismiss, plus voice-switch notices.

**Speed: Mithi**
- Speech is generated part by part. The first part is the first sentence, and
  later parts are sentence groups of up to 180 characters, split at commas when a
  sentence is too long.
- The first part plays while later parts are generated.
- The opening of the next page is prepared during the current page.
  - An idle-time prefetch waits for the next page's own generation, so it never
    delays it (bug found by the new E2E).
- `POST /api/tts/mithi/warmup` loads the model on opening Story Mode.

**Speed: AI Story**
- The page being read is generated first and starts playing at once.
- A single background worker prepares at most 2 pages ahead, in page order.
- If the next page is not ready, narration waits on it with a visible notice and
  never skips it.
- A failed page shows the error with Retry.
- The backend serializes requests per manga and only cleans the OCR of pages it
  sends. It returns `timings`.

**Import, page advancement and narration gaps (owner bug report)**

- **Import:**
  - A ZIP that holds a PDF (as many shops deliver it) is
    now imported as that PDF, streamed out of the ZIP.
  - Direct PDFs are streamed to disk (4 GB cap) instead of being loaded into
    memory with a 100 MB cap.
  - Extraction and page rendering run off the server's main loop, so the
    app stays responsive.
  - The server reports its progress at
    `/api/library/import/progress/{id}` (checking, extracting, preparing
    page N of M, saving, done/failed).
  - The dialog shows each stage, keeps a visible error with Try again, and
    refreshes Home, Library and the sidebar at once.
  - A retry while the same file is still importing is refused (409
    `import_in_progress`).
- **Automatic page advance:**
  - Story Mode now opens in Auto; a deliberate switch to Manual is
    remembered (`mv-story-mode`).
  - A page with no usable text no longer stops the story: it shows the
    honest "no text" state for 2.5 s, then continues.
  - If AI preparation fails while the reader waits, reading continues from
    OCR text, or an honest "no text" page.
  - Past the real last page, "End of story" is shown (never an earlier
    page).
- **Manual Next/Previous:**
  - Next moves immediately, even while the next AI page is still being
    prepared (a "preparing" placeholder is shown).
  - Moving to a page with no text stops the previous page's audio.
  - Quick repeated presses step from the page just selected.
- **Narration gaps:**
  - Abandoned voice requests are skipped by the backend, instead of holding
    up the audio the listener needs. Measured before: 21 s queued behind
    abandoned pages.
  - On an unprepared start, a long sentence after a short opening begins
    with its first clause.
  - The opening clip starts just late enough that the next clip is ready
    when it ends (at most 8 s).
- **Tests:**
  - `tests/test_large_import.py` (ZIP-with-PDF, progress, retry guard,
    large PDF)
  - `tests/test_narration_latency.py` (abandoned request skipped)
  - `src/lib/mithiParts.test.ts`
  - `frontend/e2e/import_real.mjs`, `frontend/e2e/autoadvance.mjs`,
    `frontend/e2e/gaps.mjs`

**English navigation, Japanese OCR, large imports, diagnostics (owner request)**

- **English "Next → End of story" (root cause).**
  - An AI story counted only the pages that already had text (AI or OCR).
  - The owner's 296-page book has no OCR and 1 English AI page, so Story
    Mode believed it was 1 page long.
  - Fixes:
    - An AI story now counts the book's real page count (`bookPageCount`).
    - A page whose AI text is missing, with no preparation running, is read
      from its OCR text, or shown as "no text" (`emptyPageSegment`), and
      never invented.
    - Next is no longer disabled on pages without text; Prev works from such
      pages.
- **Japanese OCR (owner-approved, Japanese only):**
  - `jpn`+`jpn_vert` with sparse layout (`--psm 12`).
  - Japanese manga reading order: bubbles right to left, vertical columns
    right to left, furigana dropped, low-confidence non-Japanese sound-effect
    fragments dropped.
  - English/Hindi/Chinese/Spanish OCR unchanged.
- **Large archive import:**
  - Root cause: a 100 MB per-file cap. The import also read the whole
    archive into RAM, extracted it twice and left a temp extraction folder
    behind.
  - Now the archive is read from the upload's own temp file and each page is
    streamed to disk, with a free-space check and a 4 GB configurable cap
    (`MANGAVERSE_MAX_ARCHIVE_IMPORT_BYTES`).
  - Zip-slip, ratio, member-count and corrupt-member guards are kept.
  - The import dialog shows upload MB and an "extracting" stage.
  - Synthetic 362 MB / 179-page CBZ: imported in 3.4 s, backend peak memory
    about 113 MB.
- **Capacity (`/api/system/capacity`):**
  - Measures disk, RAM and CPU on the backend computer.
  - Picks a low/medium/high mode, which sets how many AI pages are prepared
    ahead (1/2/3).
  - Shown in Settings → About and Diagnostics.
- **Gemini diagnostics:**
  - Daily quota, per-minute rate limit, plain 429, network, overloaded,
    invalid key, model unavailable and unknown are each identified.
  - Each comes with a title, explanation, next step and retry flag.
  - Provider messages are redacted (keys, tokens, user paths).
- **Tests:**
  - `tests/test_japanese_ocr.py`, `tests/test_large_import.py`,
    `tests/test_diagnostics.py`
  - `frontend/e2e/english_end.mjs`, `frontend/e2e/english_nav.mjs`

**Final product pass**
- **Continue where you left off** (Dashboard)
  - files: `lib/lastSession.ts`, saved by both Reader and Story Mode
  - falls back to the backend reading history when this browser has no record
- **First-time Story Mode card** (`components/story/StoryIntroCard.tsx`), with
  "Don't show again" and an ⓘ button to reopen it.
- **Separate Hindi and Hinglish for AI stories**
  - backend: `SPOKEN_HINDI_INSTRUCTION`, lang `hindi`; `hi` stays Hinglish, so
    existing caches stay valid
  - frontend: `aiLang()` and the "Hindi as" selector
- **E2E**
  - `aistory.mjs`: fixed the reopen check's broken regex (`\d` inside a
    template string). It was a test bug; the app worked.
  - new `frontend/e2e/resume.mjs`: 11 real-browser checks
- **Unit tests**: `lastSession.test.ts`; `TestHindiVariants`.

**Continuous storytelling (one storyteller)**
- `lib/mithiParts.ts`: whole-sentence parts.
  - The first part is the first sentence.
  - Later parts are buffer-aware: each is as large as can be generated while
    the previous one plays, at most 1.6× its length, up to 240 characters.
  - The planner uses a live, cautious generation-speed estimate.
- The whole next page is prepared with a fixed plan. An in-flight preparation
  is reused, not cancelled, and Stop → Play keeps it.
- Natural pauses at joins: 370 ms added after a sentence, 140 ms after a comma,
  520 ms at a page turn, matched to Mithi's measured rhythm.
- Backend:
  - clips are trimmed to fixed 40 ms edges (new cache version)
  - `generation_ms` is pure generation time; `queue_ms` is reported separately
  - the cache is re-checked under the inference lock, so the same text is never
    generated twice
- Acceptance: `frontend/e2e/hindi10.mjs` plays 10 Hindi pages with one Play,
  verified on the captured audio output. All 8 checks pass.
  - unplanned wait max 15 ms
  - joins 450/530 ms (median/max)
  - page turns 590–610 ms
  - text exact on all pages

**Fixes found by the new tests**
- Story continuity across single-page requests: earlier pages' summaries are
  stored under `generation_config.summary`, but the seeding read `summary`, so
  story-so-far was empty (`_cached_summary`).
- Auto-advance stopped after any manual page change. `suppressionEnds` now ends
  the suppression when the new page's narration starts.
- "Continue AI story from here" after a style change re-used the natural-style
  pages instead of generating the chosen style.
- The "End of story" view now has "Start again from page 1".

**Tests**
- Backend: `tests/test_narration_latency.py`.
- Frontend unit tests: `aiPrefetch`, `textChunking`, `narrationFlow`.
- Real-browser checks 8–21 in `frontend/e2e/narration.ts`.
- New `frontend/e2e/aistory.mjs`, run against `tests/e2e_fake_gemini_backend.py`.
  That backend is isolated: no network, no quota, and its Gemini is a local fake
  grounded in the page's real OCR text.

### 2026-12-07 (owner decisions)
- **torch removed** from the venv: torch 2.9.0+cu128, spacy-curated-transformers,
  curated-transformers and curated-tokenizers.
  - Not upgraded, nothing downloaded.
  - Mithi keeps running on ONNX Runtime.
  - The package list from before is in `backups/venv-before-torch-removal-20261207/`.
- **OCR languages added**: jpn, jpn_vert, chi_sim, chi_tra, spa (official tessdata_best,
  hash-verified).
  - Stored in project-local `models/tessdata/`; `backend/config.py` adds
    `LOCAL_TESSDATA_DIR`.
  - `backend/ocr.py` sets `TESSDATA_PREFIX` in-process only.
  - Language-code validation now accepts script variants (`jpn_vert`).
  - New aliases: ja→jpn, zh→chi_sim, zh-tw→chi_tra, es→spa.
  - `SUPPORTED_OCR_LANGS` now lists all seven.
- **UI**: Settings and OCR Correction offer only installed OCR languages, through the new
  `frontend/src/lib/ocrLanguages.ts` (3 tests).
- **Tests**:
  - `tests/test_ocr_languages.py`: real OCR per language plus vertical Japanese.
  - `tests/test_api.py`: the supported-language assertions follow the config.
- **Git**:
  - `_dev_scripts/` is git-ignored (historical one-off scripts and logs).
  - First local commit made; **not pushed**.

### Safety
- Backed up `data/` and `uploads/` to `backups/pre-masterbuild-20261206-234611/`.
- `backend/config.py`: `MANGAVERSE_DATA_DIR` / `MANGAVERSE_UPLOAD_DIR` overrides
  (defaults unchanged).
- `tests/__init__.py`: the suite now runs against a temporary data directory;
  it can no longer touch the real library, settings, progress or API key.
- `.gitignore` hardened: `data/`, `backups/`, `models/`, `logs/`, build output.
- `library.delete_manga` / storage info honour the configured upload dir.

## 2026-12-07
- Fixed: Mithi local voice failed on Windows with Smart App Control (blocked
  DLL in the PyTorch path). Falls back to ONNX Runtime; status shows a note.
- Fixed: vendored Mithi ONNX package layout (text_norm, text_norm.tn).
- Fixed: Continuous Story Mode skipped a page when narration errored.
- Added: provider-independent TTS registry + Voice Engines panel; volume and
  pitch controls; Mithi speed (pitch-preserving); docs/TTS_PROVIDERS.md.
- Added: same-origin `/api` Vite proxy (xfwd) and optional LAN mode in the
  launcher (`-Lan` or Settings → Devices).
- Added: backend tests for master-build modules (39) and TTS registry.
- Fixed: a superseded Mithi narration promise never resolved (found by the
  real-browser E2E harness, frontend/e2e/).
- Added: responsive shell (phone drawer + bottom nav), PWA manifest + shell-only
  service worker, LAN pairing screen, Settings → Devices and Backup & Restore.
- Added: docs — TTS_PROVIDERS, MOBILE_GUIDE, SECURITY,
  CONTRIBUTING, CODE_OF_CONDUCT, .env.example.

### 2026-12-07 (later)
- **Storytelling voice (owner preference):** all Gemini narration prompts now ask for a human storyteller voice (no "on this page / the panel shows", natural flow between pages, no invented details). In **Hindi mode the AI narrates in natural spoken Hinglish**: Hindi words in Devanagari, everyday English words kept in English, no formal or shuddh Hindi. This applies to page narration, region narration, recaps, summaries and memory. Shared constants live in `backend/story_service.py` (`HINGLISH_INSTRUCTION`, `HUMAN_STORYTELLER_INSTRUCTION`, `language_instruction`). Covered by 3 tests.
- Reader browser E2E (`frontend/e2e/reader.mjs`, shared `e2e/cdp.mjs`): 10/10 passing.
- Story Mode gains a "📚 Story tools" drawer with Recap, Summary (8 kinds, concise or detailed), Memory (view, update, remove items, reset, restore) and a pronunciation dictionary. `lib/pronounce.ts` has whole-word, Unicode-aware replacement and 5 tests.

### 2026-12-07 (final round)
- **Language scope fixed at 5** (owner decision): Hindi, English (essential), Japanese, Mandarin, Spanish. Shared `frontend/src/lib/languages.ts` and `backend/story_service.SUPPORTED_LANGUAGES`. The settings API rejects any other `response_language`/`narration_language`. Per-language Gemini storyteller instructions; Hindi = natural Hinglish.
- **Human-like delivery:**
  - AI script parts now carry a validated `kind` (narration/dialogue/thought/sfx) and a grounded `tone` (11 tones).
  - Browser playback *performs* each page: tone-based pace, a distinct small pitch per speaker (no collisions within a page), natural pauses, and a single page-advance after the last part.
  - New styles: horror, romance, action, sad. The style is saved per book and used for both generation and the cache lookup.
- **Natural voices by default:**
  - Voice ranking is natural/neural (Edge) > offline > Chrome network voices. Chrome cannot pause network voices, so offline voices rank above them.
  - Offline-aware, and never picks a wrong-language voice. Natural voices get gentler pitch shading.
  - A tip recommends Microsoft Edge when only robotic voices exist. See `docs/VOICE_QUALITY.md`.
- **Pronunciation dictionary** is applied at the single `speak()` entry for every engine (browser, Mithi), including AI narration, recaps, region reads and the queue. Page text is never changed.
- **Narration queue:**
  - Pages, ranges, custom text and regions; reorder, repeat item, repeat all, remove, save/load.
  - Progress persisted per page. Pages without text are announced, never silently skipped.
  - New `POST /api/story/intel/{id}/speech-text` endpoint; uses no AI quota.
- **Sleep timer** (minutes or "after this page") in Story Mode and in the queue. It uses wall-clock time, keeps your place, and resumes.
- **Onboarding wizard** (5 steps, skippable, reopen from Settings) and a **listenable tutorial** (16 topics, English + Hinglish, play-all, pause/resume/stop, progress saved).
- **Fixed (found by the new E2E tests):**
  - Pre-existing: `GET /api/settings` dropped `tts_engine` and the `mithi_*` fields, so the chosen voice engine was lost on every reload.
  - The browser narrator resolved an utterance interrupted by the browser with a stale "idle" state, which could count unfinished speech as finished. It now reports "stopped".
  - Queue: a quick add could be lost to a stale state or a late load.
  - Tutorial: wizard steps were counted as heard topics.

### 2026-12-07 (morning)
- **Fixed (data safety):** running `python -m unittest discover -s tests` without `-t .` bypassed test isolation and wrote test records into the real `data/` folder. Every test module now imports `tests/_testenv.py` first, and `tests/test_data_isolation.py` guards it. The test records were moved to `backups/test-pollution-20261207/`; no real data was lost.
- Added: `docs/SECURITY_AUDIT.md` (5 findings, 1 fixed) and `docs/RELEASE_CHECKLIST.md`.
- README test command now uses `-t .`.

### 2026-12-07 (completion pass)
- **LAN mode serves the production build** (`vite preview`), never the dev server. The build is rebuilt only when sources change, and no source maps are emitted. Verified by `tests/lan_preview_check.py` (23/23).
- **Recently deleted**:
  - Deleting a book moves it to a restorable trash. Restore brings back pages, OCR and corrections, progress, bookmarks, notes, highlights and Story data.
  - "Delete forever" and permanent delete work only on the host computer.
- **Duplicate imports**: the same file again → "Already in your library", with "Open it" or "Import a second copy". Nothing is overwritten.
- **Cover from page**: Reader → 📝 → "Use page N as the book cover".
- **OCR**:
  - Sideways or upside-down pages are detected (Tesseract OSD) and read upright. A turn is accepted only when OCR confidence clearly improves, and word boxes are mapped back to the page as shown.
  - Right-to-left books get manga reading order (right bubble first).
- **Translation consistency**: Story Memory character names and the previous page (original plus earlier translation) are sent as do-not-translate context. Language codes now cover all 5 languages.
- **Fixed**: `deleteManga` in the frontend ignored server errors, so a failed delete could look successful.
- **Security**: setuptools and filelock upgraded after an OSV scan; npm audit is clean. torch is documented (owner decision).
- **Removed**: the unused `narration/storyEngine.ts` placeholder ("Future AI Story Engine — not implemented"). A copy is in `backups/removed-dead-code-20261207/`.
- **Tests**:
  - New backend tests: `test_library_safety` (9), `test_ocr_layout` (7), translation context (5).
  - New runners: `tests/e2e_run_all.py` (one-command isolated browser E2E) and `tests/lan_preview_check.py`.
- **Docs**: security audit and release checklist updated.
- **Local helper**: `OPEN_CLAUDE_CODE.cmd` opens Claude Code with the previous conversation. It is git-ignored and never pushed.
