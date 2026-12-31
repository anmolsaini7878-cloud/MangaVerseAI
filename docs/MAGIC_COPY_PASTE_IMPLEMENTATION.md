# Magic Copy-Paste — implementation (2026-12-13)

Status words used below:
- **DONE+TESTED**: implemented and covered by automated tests (unit and/or real browser).
- **FIXTURES ONLY**: works on controlled fixtures; not checked against real websites.
- **PARTIAL**: implemented with known gaps.
- **NOT DONE**: not implemented.
- **BROWSER/SITE LIMIT**: blocked by what browsers or websites allow.

## 1. What existed before (inspected)
| Piece | State | Now |
|---|---|---|
| `components/MagicPaste.tsx` + `lib/pasteDetect.ts` | Quick-paste dialog over any page. Images go to the Manga Reader, text to Books. | Unchanged as the quick import. It stands aside on `/magic-paste`, which handles its own pastes. Its signature sniffing is reused. |
| `lib/pasteCheck.ts` | Cut-off images, page numbers, gaps, odd sizes (dialog only). | The same kinds of checks now also run on the server for the new page, shared by the clipboard and extension paths. |
| `books.parse_html` | Pasted HTML to chapters, text only (images dropped). | Not used here: a new ordered parser keeps images in place. |
| `backend/capture.py` + extension | Pairing, extension-origin check, rate limit, images to manga, article text to book, app notices. | Security core reused for the new `/api/capture/chapter`. |
| `content_classifier` | Multi-signal type, direction and webtoon detection for archives. | Reused on captured image sequences. |
| `ocr_service` + `page_layout` | OCR and in-page reading order. | Reused per captured image (cached by image hash). |
| `story_service._gemini_narrate_page(image_override=…)` | Story Mode's page narrator. | Reused for pictures (same consent, quota, language checks and usage counting). |
| `book_translation` | Batched, cached, quota-aware paragraph translation for Books. | Core loop lifted into `translate_paragraphs()`. Books calls it with identical behaviour (its tests pass unchanged). |
| `NarrationContext.speak`, `paragraphScript`, pronunciation hints | Shared narrator. | Reused; no second engine. |

**Missing before:**
- a separate page;
- mixed text+image chapters kept in order;
- sessions that survive a refresh;
- adding to a chapter across several pastes;
- near-duplicate detection;
- placeholders for images the browser gave only as links;
- structured whole-chapter capture from the extension;
- narration over a mixed chapter.

## 2. Where it lives
- **Route:** `/magic-paste` (saved chapters plus the paste area) and `/magic-paste/<session id>` (one chapter).
- **Navigation:** sidebar entry "✨ Magic Copy-Paste". On this page, the header 📋 button runs the page's own paste.
- **Code:**
  - `frontend/src/pages/MagicCopyPaste.tsx`
  - `frontend/src/lib/magicCapture.ts`
  - `frontend/src/services/magicApi.ts`
  - `backend/magic_reconstruct.py` (pure engine)
  - `backend/magic_paste.py` (sessions, API, narration)
  - `extension/popup.*` and `extension/lib.js`
- **Storage:** `data/magic_paste/<id>/`. It holds:
  - `session.json`, written atomically;
  - `images/<sha256>.<ext>`, byte-for-byte as received;
  - `cache/` (OCR and narration);
  - `translations/`.
- **Removing a chapter** moves it to `data/magic_paste/_removed/`; it is never erased.

## 3. Features and their status
| Area | What happens | Status |
|---|---|---|
| Clipboard: Ctrl+V | Reads text/plain, text/html and image files from the real paste event. Non-images are refused by signature. Pastes inside text fields are left alone. | DONE+TESTED (browser) |
| Clipboard: 📋 button | `navigator.clipboard.read()`. When denied: "The browser did not allow reading the clipboard. Click inside the paste area and press Ctrl+V." | DONE+TESTED (denial simulated in the browser) |
| Empty / unsupported paste | Clear message; no session is created; never a false success. | DONE+TESTED |
| Feedback | "Text only / Images only / Text and images / Only image links" with counts, kept when the page moves to the chapter's own address. | DONE+TESTED |
| HTML safety | Parsed on the server with HTMLParser and never rendered. Scripts, styles, nav, forms, buttons, iframes, header, footer and aside are skipped. Text is shown as plain text through React. | DONE+TESTED (`onerror` and `<script>` never ran; `<b>` shows literally) |
| Order and relationships | Headings, paragraphs (`<br>` lines), images (`src`, `data-src`, `srcset`, `<picture>` fallback, figcaption as caption) in document order. | DONE+TESTED |
| Image quality | Stored and served byte-for-byte (`nosniff`). Never resized or re-encoded for display. Only an AI request uses Story Mode's existing size limit (`_shrink_for_narration`), on a copy. | DONE+TESTED |
| Link-only images | Kept as a visible "Image not captured" placeholder in place, with the reason. A later paste or extension capture of the same URL fills it in place. | DONE+TESTED |
| Clipboard files plus HTML | Files are matched to `<img>` positions only when the counts agree; otherwise appended and flagged "position unknown". | DONE+TESTED |
| Several pastes | Same session. Overlap is skipped: headings and paragraphs of 20+ characters, the same image bytes, the same image URL. Counts are shown per paste. Corrections survive. | DONE+TESTED |
| Large pastes | Sent in parts of ≤48 MB with a progress bar. An interrupted paste leaves "never arrived" placeholders and is listed as interrupted. | DONE+TESTED |
| Limits (environment-configurable) | 50 MB per image, 256 MB per request (checked before the body is read), 32 MB HTML, 3000 images and 20000 blocks per chapter. The message names the limit. | DONE+TESTED (413 with explanation) |
| Exact duplicates | Same bytes: flagged and kept. | DONE+TESTED |
| Near duplicates | Flagged and kept. Both signals must agree: a 256-bit difference hash AND no 48×48 thumbnail pixel differing by more than 16/255. Measured: re-encoded or resized copies differ by at most 14; pages differing in one digit differ by at least 20. | DONE+TESTED (positive and negative cases; the margin is narrow, see limitations) |
| Missing / incomplete | Numbered gaps, cut-off or damaged files (PIL decode), small outliers, lazy images not loaded, images the site would not give. | DONE+TESTED |
| Ordering | Source order first. An image run is reordered only when EVERY image carries a distinct page number, and the move is flagged. | DONE+TESTED |
| Text roles | Dialogue (quotes, 「」, "NAME: …"), thought (parentheses), caption (brackets, figcaption), SFX (short capitals), narration. Each has a reason and confidence. A speaker is recorded only when the text names them. | DONE+TESTED |
| Content type / layout | Text; illustrated text (text between pictures → "text with pictures" layout); otherwise the image classifier (webtoon → vertical strip; manga → pages, right to left). With no direction evidence, left to right is used and flagged. | DONE+TESTED on fixtures (cut webtoon strip, Japanese vertical manga, illustrated novel); real sites FIXTURES ONLY |
| Chapter info | Title, series, chapter number, site host and language, only when the content states them; otherwise "not stated in the capture". | DONE+TESTED |
| Manual correction | Skip / keep, move up / down, layout, page direction, undo all. Stored and re-applied after every new paste. | DONE+TESTED |
| Reading | Text with pictures, vertical strip, or one page at a time (arrows swap for right to left). Highlight and scroll follow the narration. Double-click sets the position. | DONE+TESTED |
| Narration language | Follows the app language, as in Books and Story Mode; the page's selector changes it. Another app language: shown, and English is used. | DONE+TESTED |
| Narration (local) | Text already in the narration language is spoken as written. An image's own OCR text is spoken only if it is in the narration language. Anything else is reported "not read aloud", never spoken untranslated. | DONE+TESTED (English; Hindi paragraph skipped) |
| Narration (AI, opt-in tick box) | Text in another language goes through the shared Books translation engine (batched, cached). Pictures go to the Story Mode page narrator with that image, cached by image + OCR + language + style. Quota or consent errors stop at that item; Play continues from there. | DONE+TESTED with the fake Gemini (Hindi) and mocks. No real Gemini request was made. |
| Auto / Manual | Auto reads on; Manual reads one item and moves the position. | DONE+TESTED |
| Resume | Position, language, AI and mode are saved per item and restored after a refresh; "Resume" is offered. | DONE+TESTED |
| Pronunciation | The shared `speak()` applies the existing pronunciation dictionary; displayed text is never changed. | Reused (covered by the existing pronunciation tests, not separately for this page) |
| Extension: whole chapter | Popup section "✨ Whole chapter → Magic Copy-Paste". In-page walk of the main content in DOM order. Optional user-started scroll to load lazy images. Images are read through the page (existing `fetchInPage`); unread ones keep their place with the reason. Sent in ≤48 MB parts to `/api/capture/chapter`. The source URL is stored without query or fragment. | PARTIAL: backend and pure helpers DONE+TESTED; the in-page walker is not run by an automated browser test |
| Extension security | Pairing token + `chrome-extension://` origin + first-extension binding + 20/min rate limit (shared with existing capture). App pages are checked by exact host AND port. | DONE+TESTED |
| App notice | `CaptureWatcher` shows "Chapter captured from the browser … open ✨ Magic Copy-Paste"; an open page refreshes its list or chapter. | Backend event DONE+TESTED; the toast branch is not separately browser-tested |

## 4. Quota and caching
- OCR is cached per image hash + language + layout.
- Narration is cached per image hash + OCR text + language + style.
- Text translation is cached per batch of text + target + model + prompt version (the shared engine), so the same paragraph is never paid for twice.
- Usage counts go to the existing `story_narration` / `book_translation` features, cache hits included.
- A changed OCR text makes a new key; the last good narration is never overwritten.

## 5. Known limitations
- **Image links on the clipboard** (BROWSER/SITE LIMIT). Websites usually put only image links on the clipboard, and the server never downloads them. Those images need the extension or a direct image copy.
- **Images the clipboard cannot carry** (BROWSER/SITE LIMIT). Canvas-drawn pages, blob: images and images behind referrer checks cannot be captured from the clipboard. The extension can read only what the page itself may fetch.
- **Order inside an image.** Panel and bubble order inside an image comes from the existing OCR layout analysis. Japanese lettering OCR remains weak (see the earlier report). Uncertain pictures can be checked by AI (one picture per request, by the user's click).
- **Role detection.** It uses markup, italics, speaker labels, quotes, brackets and sound-effect shape. Unmarked, unquoted dialogue in plain text still counts as narration, with a confidence that says so.
- **Near-duplicate margin.** It is narrow (copies ≤14 vs different pages ≥20). A heavily re-compressed copy can be missed; it is then just not flagged, and nothing is removed either way.
- **No real website tested.** Every result here comes from fixtures and real-browser simulations.

## 6. Gap-closing work (2026-12-13, second pass)

### 6.1 Reading order — how it is decided
Each run of pictures is ordered by the first of these that is **complete and consistent**; otherwise the captured order is kept:
1. **The page's own numbering**: `data-index`, `data-page`, `data-num`, `data-order`, `data-sequence`, `id="page-5"`, `alt="Page 5"`.
2. **Page numbers in the file names or links.**
3. **Strip continuity**: each piece's bottom rows continue into exactly one other piece's top rows. Reordering happens only when this forms one complete, unique chain. Blank cuts, such as gutters and margins, are never evidence.

Further rules:
- If the page numbering and the file names disagree, the order is flagged and the source order is kept (confidence 0.4).
- A number that repeats anywhere in the chapter (for example "Page 1" twice, or "ep3" in every name) means that numbering is not used at all.
- Every decision appears as *order evidence*, with a basis, a confidence and a reason. The UI shows this in "Reading order: confidence …".
- **Direction**:
  - The image classifier decides when it found layout evidence.
  - Otherwise, weak hints are added up: text language, site address, and vertical lettering found in analysed pictures. They decide only when **two different kinds agree** and the net score is ≥ 0.6. Language alone never decides.
  - Below that, the view is left to right with an "uncertain direction" flag.
- **Roles** (dialogue / thought / caption / narration / sfx):
  - Signals: the page's markup (class/id words such as `dialogue`, `speech`, `thought`, `sfx`, `caption`, `system`, `narration`), `<figcaption>`, whole-line italics, speaker labels, 「」 and quotes, brackets, parentheses and asterisks, and sound-effect shape.
  - Conflicting signals lower the confidence and are named ("— but also: …").
  - A speaker is recorded only when the text names one as a label.
- **Text ↔ picture**:
  - In comic chapters, a short group of lines after a picture (≤ 4 lines, ≤ 400 characters) belongs to that picture.
  - In illustrated novels, only a caption directly after a picture does.
  - During narration, the linked picture stays highlighted. Its text is given to the AI narrator as context only ("do not repeat it, do not add anything").
- **Inside a picture**:
  - "Analyse pictures" runs local OCR and the existing panel/bubble layout on every picture, with progress, Stop, and a resumable cache.
  - "inside" shows the numbered blocks on the picture, with kind and confidence.
  - Magic opts out of "Japanese OCR ⇒ right to left" (`page_layout(lang_implies_rtl=False)`); vertical lettering still counts. The Manga Reader default is unchanged.
- **AI picture-order check** (Gemini, the existing provider):
  - Offered only for a picture whose local order confidence is < 0.6 or flagged uncertain, one picture per click.
  - Uses the shared key, consent and quota gates.
  - The answer must list every OCR block exactly once (no text can be added or changed). It is used only at confidence ≥ 0.6 and is cached.
  - It is tested with mocks only; no real request has been made.

### 6.2 Real extension capture (controlled local pages, real Chrome + real unpacked extension)
`frontend/e2e/extension_magic.mjs` (32 checks) covers:
- nested containers with page furniture, a cookie-setting script and hidden text;
- dialogue markup, italics and figcaption;
- a tiny icon, a 404 image and the same picture twice;
- IntersectionObserver lazy images, with and without "scroll first", in the same session (placeholders are filled in place);
- a strip with `data-index` out of DOM order;
- a ~64 MB chapter sent in 2+ parts;
- refused website origin, refused missing pairing code, and no key stored in the extension.

Bugs found and fixed by this run:
- `popup.js` did not import `buildChapterCapture` / `cleanSourceUrl`, so chapter sending could never have worked. A unit test now checks the imports.
- A picture shown twice lost its first place (the shared file was assigned once, then moved by link-filling).
- A 404 image was described as "had not loaded"; it is now "failed to load on the page itself".
- Relative lazy-image links prevented filling placeholders later.
- `<p><em>…</em></p>` lines were not marked italic.

### 6.3 Acceptance audit

| Requirement | Status | Test evidence | Known limitation | Remaining work |
|---|---|---|---|---|
| Multi-signal reading order (numbering / names / continuity, keep source order when unsure) | Implemented | `test_magic_reading` Ordering + Api; `extension_magic` strip; `magic` e2e numbered order | Continuity needs cuts through artwork | Real-site verification (needs approval) |
| Direction from several signals, never language alone | Implemented | `test_text_language_alone_never_decides_direction`; ja/zh fixtures | Weak hints are deliberately conservative | — |
| Roles from structure + punctuation, confidence, conflicts explained | Implemented | Structure tests; `extension_magic` roles; `magic` e2e role confidence | Unmarked plain dialogue = narration | — |
| Confidence + explanation shown | Implemented | `magic` e2e order-evidence check | — | — |
| Inside-picture order, kinds, uncertainty | Implemented (existing layout engine) | Fixture tests per kind; `magic` e2e inside view | Japanese OCR quality | — |
| AI for ambiguous pictures only | Implemented | `PictureOrderAI` (mocked: gates, permutation validation, cache, low confidence ignored) | **Not verified with real Gemini** | Needs your approval for a real request |
| Extension capture: order, bytes, placeholders, parts, no unrelated content, security | Implemented and **verified in real Chrome on local pages** | `extension_magic.mjs` 32/32 | Sites that block reading images, canvas pages | **Real websites need your approval** |
| Text ↔ picture association + narration sync | Implemented | Association tests; scope-note tests; `magic` e2e highlight | Heuristic (position-based) | — |
| Translation before speaking; never speak untranslated CJK | Implemented | ja/ko fixture tests (en + hi refused without AI); mocked AI translation | — | Real Gemini translation (approval) |
| ja / zh / ko / en; manga / manhwa / manhua / webtoon / illustrated novel fixtures | Implemented | `test_magic_reading.Fixtures` (real Tesseract) | Rendered fixtures, not real chapters | — |
| `book_names` intermittent failure | Root cause found (test race on asynchronous language load); test made stricter | Probe with a delayed settings request reproduced 0 spoken; full suite runs below | — | — |

**Fixture-tested vs real-world verified.** Everything above is verified with rendered fixtures, mocks, and real Chrome against local pages. Nothing has yet been verified against a real website or with a real Gemini request. Both need your explicit approval.

## 7. Universal Chapter Capture extension (v1.1.0, 2026-12-13)

**Before:**
- The whole-chapter walk ran inside the popup. Closing it killed the capture.
- Sources: `<img>` and `data-src` only.
- Filtering by tag only.
- Fixed scrolling, no progress or Stop.
- One generic "not captured" reason.

**Now:**
- `extension/background.js` (service worker) runs the capture, so the popup can close. It keeps progress in `chrome.storage.session`, retries each part 3 times, has Stop (an empty final part closes the operation honestly), and Resume (adds to the same session; repeats are recognised).
- `extension/inpage.js` covers, in reading order:
  - `<img>`, `srcset` and `<picture>` (the displayed choice);
  - `data-src` / `data-srcset` lazy images;
  - CSS backgrounds;
  - readable canvases (copied as PNG, marked re-encoded) and protected ones (reported);
  - revoked blob pictures (copied from the displayed picture);
  - same-site iframes and open shadow DOM;
  - other-site frames (reported).
- Furniture removal uses structure (roles, aria-hidden, class/id words such as ads, related, recommend, comments, sidebar, menu), but never removes the container that holds the chapter.
- Automatic scrolling happens only when pictures are pending. It waits for visible pictures, follows infinite loading, scrolls inner scroll boxes, then does a targeted pass over pictures still missing.
- Every missing picture gets a reason code; the app counts and shows them.
- Pictures from other image sites:
  - read by the extension without cookies only for sites already allowed;
  - otherwise an "Allow" button (Chrome's own prompt), then they fill their own places.
- "Add to the chapter I captured last" handles multi-page chapters.
- "Open in MangaVerse" opens `/magic-paste/<id>`. The app tells the extension its page address (`MV_WEB_URL`, default `http://127.0.0.1:5173`).

**App:**
- `/api/capture/chapter` accepts `continue_session`, `error_code`, `source`, `reencoded` and capture statistics (numbers only).
- Later parts of one capture are not rate-limited (new captures still are).
- Counts:
  - `images_detected`, `images_as_data`, `images_reencoded`, `images_reference_only`;
  - `images_missing_by_reason`, `duplicates`.
- New "little_content" warning for a text-only copy of a picture chapter.
- The Magic page shows a **Capture report**.

**Tests:**
- `extension/lib.test.mjs` and `extension/background.test.mjs` (18): the worker runs with a fake browser, including the after-permission path.
- `tests/test_magic_capture.py` (8).
- `frontend/e2e/extension_magic.mjs`: real Chrome plus the real unpacked extension on local test sites. It covers all the sources above, closing the popup mid-capture, Stop, app-unreachable followed by Resume, multi-page chapters, Open in MangaVerse, and security.

**Not verified:**
- Real websites (needs approval).
- Chrome's permission prompt itself: automated Chrome cannot answer it. The test checks that nothing is read before the user answers; the after-yes path is unit-tested.
- The `activeTab` grant: the test sites are on 127.0.0.1, which the extension may already read. On real sites, capture relies on the click granting `activeTab`.

## 8. Maximum compatibility, security warnings and recovery (extension 1.2.0)
- **Picture reader** (`extension/inpage.js` `readPictures`):
  - download time limit (20 s) and one retry for a network error or 5xx/429/408;
  - formats MangaVerse cannot store (AVIF, SVG…) converted to PNG and marked as a copy;
  - failure reasons are only the ones observed: `http_error` (with HTTP code), `broken` (404/410), `timeout`, `network` (same-site download failed), `blocked_cross_site` (the browser refused to read a picture from another site, seen as a tainted canvas), or `unknown` ("exact reason could not be determined");
  - `needs_interaction` only when a "click / tap to load" control sits right next to a picture that never loaded.
- **Screen copy** (`background.js` `screenCopy`, `inpage.js` `shotBegin/shotPos/shotEnd`, `lib.js` `slicePiece`):
  - for a picture that is visible but cannot be read, `chrome.tabs.captureVisibleTab` (allowed by `activeTab` after the toolbar click) copies it as displayed;
  - fixed/sticky bars are hidden for the moment, tall pictures are copied in slices and joined, and the page scroll and bars are restored;
  - stored with `capture_method: "screen"` and `reencoded: true`;
  - if Chrome refuses, the real reason is kept and the popup says how to allow it.
- **Compatibility report** (`magic_paste.compatibility`, in every session summary and capture response):
  - `site`: compatible / partially_compatible / restricted;
  - `chapter`: complete / incomplete / possibly_incomplete;
  - headline, counts, `missing_positions`, and problems (each with a plain reason and a suggestion from `GUIDANCE`);
  - a note that it describes what was observed, not a security audit.
- **Retry missing images:**
  - `POST /api/capture/chapter/{id}/missing` (paired extension only) lists the placeholders;
  - the extension matches them on the page by address, or by picture number on the same page (`matchMissing`), and reads only those;
  - blocks with `fills: <placeholder id>` fill their own place (`recovered_from` recorded), or update the reason if they still fail;
  - captured pictures are never replaced.
- **Narration safety:** Play on an incomplete chapter first shows the missing count, positions, reason and retry steps. Reading starts only after "Continue with the incomplete chapter" (asked again if the missing count changes). A missing picture is listed as "a picture is missing here", never narrated or invented.
- **Updates:**
  - `hello` returns `extension_version` (read from `extension/manifest.json`, `MV_EXTENSION_DIR` overrides);
  - the popup shows "update available" and **Update now** (`chrome.runtime.reload()` reloads the unpacked extension from its folder; `storage.local` pairing is kept);
  - nothing is downloaded.
- **Tests:**
  - `tests/test_magic_capture.py::CompatibilityAndRetry` (8 tests);
  - extension unit tests (27 in all, including screen-copy slicing and the retry flow with a fake browser);
  - `frontend/e2e/extension_compat.mjs` (real Chrome, local pages; uses a temporary copy of the extension with `<all_urls>` because automation cannot click the toolbar for `activeTab`).
- **Not verified automatically:**
  - the real extension restart after **Update now** (automated Chrome unloads but does not reload an extension loaded over the debugging protocol);
  - the `activeTab` grant from a real toolbar click;
  - any real website.

## 9. Cross-website capture reliability (no website-specific code)
- **Accidental duplicates** (`lib.js` `accidentalRepeat`, `overlapShare`):
  - a picture directly repeating the previous one (same address or same bytes), with no text between and stacked on the same spot (≥ 60% overlap), is one record;
  - the same DOM element reached twice is recorded once (`same_element`);
  - repeats elsewhere (covers, recaps) are kept and flagged, with **Skip the repeat / Keep the repeat** on the flag.
- **Retry records:** a result for a place that is already filled, a second result for the same place, or a malformed place id is ignored (never a new record).
- **Site graphics:** pictures named logo, avatar, emoji, badge, sprite or favicon in their own attributes, and standard ad sizes inside links, count as page furniture.
- **"Load more" / "Next page"** after the last picture: `load_more` in the capture. The chapter becomes *possibly incomplete*, with a step for the user; the button is never clicked.
- **Screen copy:** each screenshot is checked against the picture's position right after it is taken. If the page moved, that slice is taken again (at most twice).
- **File names** follow the data actually sent (a converted AVIF is `.png`).
- **Report:** `images_unique`, `repeats_kept`, `accidental_removed`, `needs_user_action`, plus the existing counts.
- **Backup of the changed files:** `backups/capture-reliability-20261213-164042/` (see `ROLLBACK.txt` there).

## 10. Layered pages, readers that remove pages, empty placeholders (extension 1.4.0)
Diagnosed from a real capture (session `7d190030…`, 13 Dec 2026). Each page showed as two identical near-white checkerboard pictures plus the real page refused with HTTP 403. Only pages 1–5 and 67–77 were present. The records also lacked fields the current server always writes: the MangaVerse server had been running since 12:45 without a restart.
- **Picture layers** (`lib.js` `groupLayers`, `resolveLayers`): pictures stacked on the same spot of the page, with no text between, are one place.
  - **One real picture among the layers:** it is used.
  - **No real picture read:** the layer with the picture's own address is used, and is copied from the screen if needed.
  - **Two different real pictures, or two different refused addresses, on one spot:** each keeps its own place (a slider, side-by-side pages).
- **Empty pictures** (`looksEmpty`, plus the same rule inside `readPictures`): one flat colour, or a light grey low-contrast pattern.
  - Never counted as captured.
  - A stack showing only placeholders becomes the missing reason `placeholder`.
  - A single empty picture is kept with `blank: true` and reported.
  - An empty screen copy never replaces anything.
- **Readers that remove or reuse page elements:** pictures are recorded while scrolling, with their position in the document.
  - A picture gone by the time the chapter is read is put back at its position.
  - Its screen copy scrolls to that position and finds the element now showing that picture.
- **Screen copy:** the position is checked before and after each screenshot. A copy identical to the previous one is taken again after a pause; a genuine repeat is kept and flagged by the app.
- **Diagnostics per picture** (`diag` → `capture_diag`, numbers only): element number, document box, layers merged, decoded size, screen-copy slices and scale. Shown under "Capture details for each picture" on the Magic page.
- **Version check:** the server reports `capture_api` (4) in hello, and the popup warns when MangaVerse runs older code. Each capture op records `extension_version`.
- **Backup:** `backups/capture-layers-20261213-172506/` (see `ROLLBACK.txt`).

## 11. Pages the capture never saw, honest status words, Magic narration failures (extension 1.4.1)
Diagnosed from the real capture `85d4dde6…` (extension 1.4.0, 13 Dec 2026):
- The record says `scrolled: false`, `scroller: inner`. Automatic mode scrolled only when it saw pictures still loading, and this reader creates no elements at all for far pages.
- Only `1–5.jpeg` and `15–19.jpeg` were captured. Their recorded positions leave empty stretches of about 9 and about 58 page-heights, which together with the 10 captured make 77.
- The other 11 "pictures" were a credit banner, a small thumbnail and 9 recommended-series covers.
- The report said "Complete": nothing compared the numbering gap or the empty space.

Changes:
- **Automatic mode also scrolls when the reader has empty stretches** between or after its pictures, inside the pictures' own container. Scrolling that stops before the end is recorded (`scroll_incomplete`).
- **Small pictures before the first or after the last chapter page are not pages:** shown at under 30% of the typical page width and height, and only pictures that loaded. They are counted as `site_extras`.
- **A picture removed by the reader, found at the same spot as a listed picture, joins that picture's stack** (a re-drawn page is never an extra place).
- **Evidence that pages may be missing**, each turning the chapter into *possibly incomplete*, with a reason and a step to take:
  - plain numbered file names with gaps (`missing_numbers`, even when a few pictures are unnumbered);
  - measured empty stretches between captured pages (`page_gaps`);
  - scrolling stopped early (`scroll_incomplete`);
  - an unscrolled reader with empty space (`unfilled`).
- **A recapture of the same page within 6 hours** (added to that chapter) never adds a second copy of a picture already captured from the same address. Screen copies are never byte-identical twice.
- **Status words:** "Capture finished · Website access: No restrictions seen / Some pictures restricted / Pictures restricted · Pages: No missing pages detected (the website's page total is not known) / Some pages may be missing / Pages missing". The API codes are unchanged.
- **Magic page:** a "Which websites work?" guide, open before the first capture.
- **Magic narration:**
  - a failed translation is never cached (Play or Retry asks again; the backend's bounded 3-attempt backoff is unchanged);
  - with AI on, narration stops at the first text that could not be translated, and never reads on past it;
  - failures name their stage (translation, reading a picture with Gemini, the voice);
  - "Retry from here" continues from that unit;
  - no other provider is used.
- **Test stand-in:** `tests/e2e_fake_gemini_backend.py` gains `translate_fail` (N translation attempts fail like an overloaded Gemini, through the real retry path).
- **Backup:** `backups/capture-narration-20261213-190334/` (see `ROLLBACK.txt`).

## 12. Faster reading, page controls and AI status (master upgrade, 13 Dec 2026)
- **Pictures read ahead:** while one part is read aloud, the next pictures are prepared in the background (`PICTURES_AHEAD = 2`): one request at a time, in reading order, so each picture still gets the story so far.
  - Playback and background preparation share requests: a picture is asked for once.
  - The server also lets only one request per picture reach Gemini at a time (`narrate_image` lock).
  - Background preparation starts after the text step has worked, and stops at the first failure (quota, overload, connection). A failed picture is not asked for again in that run; Play or Retry asks again.
- **Measured on the local fake Gemini** (1 s per answer, 1.5 s per spoken part, 6 pictures, `frontend/e2e/bench_magic.mjs`):

  | | Before | After |
  |---|---|---|
  | First reading, whole chapter | 37.6 s | 28.2 s |
  | Waiting between parts | 11.9 s | 2.5 s (the narrator's own pauses) |
  | Requests per picture | 1 | 1 |
  | Second reading | no requests | no requests |
- **Page controls:**
  - "◀ Previous page" / "Page X of Y" / "Next page ▶". A page is one picture with its text; missing pictures keep their place.
  - Previous is disabled on the first page and Next on the last.
  - ← → keys work, swapped for right-to-left page view.
  - In Auto mode, changing page during narration stops the old audio and reads on from the new page. In Manual mode it only moves.
- **AI status** (`AiStatusBar`, also in Story Mode and the Books Reader when translating):
  - today's counted Gemini requests and failures;
  - the daily quota (with the estimated reset and a countdown), the per-minute limits (Google's retry time), and Gemini overloaded (503, a new state recorded after the bounded retries, cleared by a real success);
  - remaining quota is shown as "not reported by Google".
- **Chinese / Korean:**
  - translation prompts name the source language;
  - page-narrator rules cover manhwa/manhua layouts, names and sound effects;
  - an untranslated Korean sentence (short words with spaces) is now caught before it could be spoken in Hindi or English.
