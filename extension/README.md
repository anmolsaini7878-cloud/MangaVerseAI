# MangaVerse Capture (Chrome extension) — version 1.1.0

Captures the chapter you are reading in Chrome and sends it to **your own**
MangaVerse AI app on this computer. A whole chapter goes to **✨ Magic
Copy-Paste**: text and the pictures themselves, in reading order. Manga, manhwa,
manhua, webtoons, comics, novels and light novels all work this way.

## Install (once)
1. Start MangaVerse (`RUN_MANGAVERSE.ps1`), so the app runs at http://127.0.0.1:8000 (API) and http://127.0.0.1:5173 (pages).
2. Chrome → address bar → `chrome://extensions`.
3. Turn on **Developer mode** (top right).
4. Click **Load unpacked** and choose the folder **`extension`** inside your MangaVerseAI folder.
5. Pin it: puzzle-piece icon → pin **MangaVerse Capture**.
6. In MangaVerse go to **Settings → Browser extension → Create pairing code**, and copy the code.
7. Click the extension icon. Keep the app address `http://127.0.0.1:8000`, paste the code, and click **Connect**.

After you change files in this folder, click **↻ Reload** on the extension card in `chrome://extensions`.

## Use
1. Open a chapter.
2. Click the extension icon, then **Capture Entire Chapter**.
3. Watch the progress bar. You can close the extension window: the capture continues in the background. **Stop** ends it safely.
4. When it says **Sent**, click **Open in MangaVerse**. The chapter opens in Magic Copy-Paste with a **Capture report**: pictures found, pictures captured as real image data, and pictures not captured, each with its reason. There you check the order, correct it if needed, choose Hindi or English, and press Play.

Options:
- **Lazy-loaded pictures**:
  - *automatic* (default) scrolls through the page only when some pictures have not loaded yet;
  - *always* scrolls the whole page first;
  - *never* takes only what has loaded.
- **Add to the chapter I captured last**: for chapters split over several pages of a site. Open page 2, tick this, and capture.
- **Resume**: after Stop, a failure, or an interruption, this adds the rest to the same chapter. Pictures already sent are recognised and not added twice.
- **Allow the image site(s) & add the missing pictures**: appears when pictures come from another site that the page itself is not allowed to read. Chrome asks you first. The pictures are then fetched **without cookies** and put in their own places.
- **Retry missing images**: appears when pictures are missing. Open the same chapter page, click the toolbar icon, and press it. Only the missing pictures are read again; each recovered picture fills its own place, and pictures already captured are not sent again. A picture that still fails gets its newest reason.

## Compatibility report and warnings
After every capture the extension and the Magic Copy-Paste page show:
- **Website:** *Compatible* (nothing refused or blocked), *Partially compatible* (some pictures refused or blocked), or *Restricted* (every picture refused or blocked).
- **Chapter:** *Complete* or *Incomplete*, with the missing picture positions (for example "picture 4, 5, 6").
- Pictures found, captured, copied from the screen, and missing.
- Text blocks, repeated pictures, and reading-order confidence.
- Each problem in plain words, with **what to do**. Examples: "The website refused these images (HTTP 403)", "Browser security blocked direct access", "Images had not finished loading", "The website needs a click first", "Network timeout". When the cause cannot be told, it says "The exact reason could not be determined."

Pictures are also counted as:
- different pictures stored;
- pictures shown again in the chapter (kept: covers and recaps can be on purpose; each repeat has **Skip the repeat / Keep the repeat** on the Magic page);
- accidental duplicate records removed (the same picture stacked twice on the same spot, or the same element reached twice);
- pictures that need a click on the website;
- pictures blocked by the website or browser.

**Placeholders and layers:**
- Pictures stacked on one spot (a loading placeholder under the page, a transparent guard) are one place in the chapter.
- Empty pictures (one flat colour, or a light grey placeholder pattern) are never counted as captured.
- Readers that remove pages while you scroll are handled: each page keeps its place by its position on the page.

**If the popup says MangaVerse is running an older version:** close MangaVerse and start it again (RUN_MANGAVERSE). Otherwise screen copies and retry information can be lost.

A **Load more / Next page** button after the last picture is reported. The chapter is then marked *possibly incomplete*, and you are asked to click the button yourself (the extension never clicks a website's buttons).

These statuses describe what the capture observed. They are not a security audit of the website.

When a chapter is incomplete, Magic Copy-Paste asks before narrating it. It shows how many pictures are missing and why, offers the retry steps, and reads on only if you choose **Continue with the incomplete chapter**. Missing pictures are never narrated or invented.

## Updating
- The popup shows the installed version. When that `extension` folder holds a newer one, it says **update available** and offers **Update now**.
- **Update now** asks Chrome to reload the extension from that same folder (Chrome's `runtime.reload` for an unpacked extension). Nothing is downloaded and no code is fetched from anywhere.
- Your pairing and settings live in the extension's own storage, which a reload keeps. You do not need to pair again after an ordinary update.
- If the button does nothing, use **↻ Reload** on the extension's card in `chrome://extensions`. It does the same thing.
- Chrome cannot update an unpacked (developer) extension by itself. That is a Chrome rule for extensions not installed from the Web Store.

## What it captures
| Source | How |
|---|---|
| `<img>` pictures (including `srcset` and `<picture>`) | The picture the page displays, read through the page's own request rules |
| Lazy pictures (`data-src`, `data-srcset`, `loading=lazy`, IntersectionObserver) | Automatic scrolling, waiting for pictures, then one more pass over pictures still missing |
| Infinite loading and pages that scroll inside a box | The scroll box is found and scrolled; new pictures are picked up |
| CSS background pictures (≥ 200 px) | Their image address, read like `<img>` |
| `<canvas>` pages | Copied as PNG when the browser allows it; a protected canvas is reported, never faked |
| `blob:` pictures (even revoked) | Read, or copied from the displayed picture (marked "copied from the displayed picture") |
| Same-site frames and open shadow DOM | Walked like the page |
| Frames from another site | Reported as "inside a frame from another site" (cannot be read) |
| Pictures from another image site | Through the page if allowed; otherwise, with your permission, by the extension without cookies |
| Pictures visible on screen that cannot be read (another site, HTTP 403, protected canvas, slow download) | **Copied from the screen as displayed**: the extension takes a picture of the visible tab and cuts the picture out. Tall pictures are copied in slices and joined, and fixed menu bars are hidden for the moment. The copy is marked "copied from the screen" and is at the size shown on screen. Chrome allows this only on the tab where you clicked the toolbar icon, with that tab in front. |
| Formats MangaVerse cannot store (AVIF, SVG…) | Converted to PNG by the browser (marked as a copy) |
| Text, headings, dialogue, italics, captions | In order, with the page's own structure hints for dialogue, thought, sfx and caption |

Left out: menus, headers, footers, sidebars, ads, related or recommended chapters, comments, hidden elements, icons, and small linked thumbnails.

Every picture that is not captured keeps its place, with the reason that was actually seen:
- had not loaded;
- needs a click on the website;
- missing or broken on the site (HTTP 404);
- refused (HTTP 403 and similar);
- blocked by browser security (another site);
- protected canvas;
- frame from another site;
- download too slow (timeout);
- network problem;
- over 30 MB;
- not an image;
- stopped;
- reason unknown (said plainly, never guessed).

An address alone is never counted as a captured picture.

## Testing it on real websites (manual)
Automated tests use only local test pages. To try a real site:
1. Start MangaVerse, and click **↻ Reload** on the extension's card in `chrome://extensions`.
2. Open a chapter you can read normally (no login tricks, no paywalled content).
3. Click the MangaVerse icon **in the toolbar** while that tab is in front, then click **Capture Entire Chapter**. Keep the tab in front until the pictures are read.
4. Read the report:
   - Do *found* and *captured* match the number of pages you see?
   - Are any pictures marked "copied from the screen"?
5. Click **Open in MangaVerse** and check the order and the pictures.
6. If pictures are missing, follow the "What to do" line, then click **Retry missing images**.
7. Note the site's name, the report numbers and any message, so they can be checked.

## What it does not do
- It does not bypass logins, paywalls, DRM, CAPTCHAs or site restrictions. It reads only what the open tab may read.
- It does not read passwords, cookies, form fields, site storage or history. Only the main content of the tab you capture is read, and only after your click (`activeTab`).
- It talks only to MangaVerse on this computer or your home network, using the pairing code. The app accepts captures only from the paired extension (exact `chrome-extension://` origin plus code); websites cannot use the endpoint.
- It never sends anything to Gemini or any other service. The Gemini key stays in the app and is never given to the extension. AI features run in the app only when you turn them on.
- Permissions: `activeTab`, `scripting`, `storage`, and the loopback app address. Other image sites are optional, and only when you click Allow.
- Limits: 30 MB per picture, 1 GB per chapter, sent in parts of about 48 MB.

## Known limits
- Sites that draw pages on a protected canvas, or that refuse to let the page re-read its own pictures, cannot be captured. The report says so.
- Pictures that load only after a click (for example "load next page" or "click to load" buttons) are not clicked for you. A "click to load" control next to a picture is recognised and reported. Click it on the site, then press **Retry missing images**.
- A copy from the screen is only as sharp as the picture is displayed. Zooming the page down, or a picture shown smaller than its real size, gives a smaller copy.
- Pages inside a frame from another site are reported, not read.
- It has only been tested on controlled local test pages, not on real websites yet.

## Tests
- `node --test extension/` — unit tests, including the background worker with a fake browser (screen-copy slicing, Retry missing images).
- `frontend/e2e/extension_compat.mjs` — real Chrome, local test pages:
  - failure reasons;
  - screen copy;
  - the compatibility report;
  - the narration warning;
  - Retry missing images;
  - update status.
- `tests/e2e_run_all.py --only extension,extension_magic` — loads this extension into real Chrome and drives it on local test sites.
