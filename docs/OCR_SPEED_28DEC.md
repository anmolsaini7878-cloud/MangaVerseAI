# OCR speed and accuracy, 28 December 2026

Measured on the owner's computer (Ryzen 7 7445HS, 16 GB) through the app's own API with an isolated data folder: 59 page
readings in ten groups, each version with the same files. "Whole" = a dialogue line written down by hand is in the page's
text without a wrong or missing character. "Drawn" pages are made with fonts, all others are real pages.

| Pages | Before language detection (27 Dec) median / P95 | With it, before this change | Now | Dialogue lines whole: before / now |
|---|---|---|---|---|
| ja large scan 2828px | 4.10 / 5.73 s (text: 0 %) | 9.77 / 17.80 s | **3.90 / 5.48 s** | 36 % / 78 % |
| ja web page 760px | 5.07 / 6.21 s (text: 0 %) | 4.74 / 6.18 s | **2.84 / 3.41 s** | 35 % / 57 % |
| ko webtoon | 1.07 / 1.88 s (text: no written text) | 4.23 / 5.77 s | **3.01 / 4.42 s** | no written text / no written text |
| zh-Hans manhua | 0.76 / 1.00 s (text: no written text) | 3.59 / 3.88 s | **1.97 / 2.25 s** | no written text / no written text |
| zh-Hant drawn | 1.89 / 2.01 s (text: 0 %) | 5.79 / 9.31 s | **4.32 / 6.78 s** | 71 % / 71 % |
| zh-Hant 1930s | 3.96 / 5.43 s (text: no written text) | 10.14 / 11.00 s | **7.13 / 7.84 s** | no written text / no written text |
| en comic | 0.79 / 1.43 s (text: no written text) | 2.34 / 3.85 s | **1.81 / 2.47 s** | no written text / no written text |
| en scanned book | 1.30 / 2.30 s (text: no written text) | 5.61 / 8.69 s | **4.88 / 6.82 s** | no written text / no written text |
| hi drawn | 0.61 / 1.55 s (text: 100 %) | 1.67 / 2.28 s | **0.92 / 1.57 s** | 100 % / 100 % |
| mixed | 0.89 / 3.05 s (text: 32 %) | 3.49 / 9.37 s | **3.38 / 5.29 s** | 53 % / 79 % |
| ALL | 1.43 / 5.48 s (text: 8 %) | 3.88 / 11.00 s | **2.71 / 6.94 s** | 43 % / 68 % |

The numbers before language detection are not a target for Japanese, Korean and Chinese: those pages were read with the
English and Hindi models then, and the text was meaningless.

| Pages | first page | later pages (median) | language check | Tesseract runs per page | CPU seconds | extra memory (max) |
|---|---|---|---|---|---|---|
| ja large scan 2828px | 17.80 → 4.91 s | 9.68 → 3.78 s | 3.61 → 3.57 s | 6.6 → 5.3 | 16.7 → 8.3 | 538 → 517 MB |
| ja web page 760px | 4.42 → 2.64 s | 4.81 → 2.87 s | 2.53 → 2.68 s | 6.0 → 5.0 | 7.9 → 6.7 | 293 → 347 MB |
| ko webtoon | 1.17 → 1.09 s | 4.43 → 3.03 s | 2.44 → 1.73 s | 11.1 → 10.9 | 5.3 → 6.6 | 307 → 305 MB |
| zh-Hans manhua | 3.21 → 1.90 s | 3.75 → 2.05 s | 2.34 → 1.80 s | 7.2 → 6.2 | 5.4 → 5.4 | 329 → 365 MB |
| zh-Hant drawn | 9.31 → 6.78 s | 4.64 → 3.68 s | 3.33 → 3.59 s | 13.8 → 14.8 | 8.4 → 12.0 | 297 → 804 MB |
| zh-Hant 1930s | 9.94 → 6.94 s | 10.57 → 7.48 s | 5.45 → 3.94 s | 30.3 → 30.3 | 14.7 → 18.4 | 267 → 285 MB |
| en comic | 2.04 → 2.09 s | 2.65 → 1.74 s | 1.20 → 1.52 s | 8.0 → 7.1 | 3.8 → 5.2 | 275 → 330 MB |
| en scanned book | 5.61 → 4.88 s | 5.42 → 5.03 s | 3.67 → 3.40 s | 8.8 → 8.4 | 8.8 → 14.9 | 337 → 484 MB |
| hi drawn | 1.58 → 1.57 s | 1.71 → 0.69 s | 1.17 → 0.00 s | 7.5 → 5.2 | 3.6 → 2.2 | 247 → 240 MB |
| mixed | 9.37 → 5.29 s | 3.27 → 3.26 s | 2.59 → 2.27 s | 8.0 → 10.7 | 7.1 → 12.6 | 446 → 855 MB |
| ALL | 17.80 → 4.91 s | 3.87 → 2.71 s | 2.44 → 2.12 s | 9.4 → 9.0 | 7.8 → 8.4 | 538 → 855 MB |

A page read before comes from the saved reading in 16-19 ms (59 of 59, no Tesseract run). OCR sends nothing to Gemini.

### The parts of a page's preparation (before this change → now)
Medians of two or three pages each, two runs of each version in turn (old, new, new, old) on a freshly started computer on mains
power. The check and the models overlap: they are not added up.

| Pages | total | language check | models running (wall time) | preprocessing, order, saving | Tesseract runs | second visit |
|---|---|---|---|---|---|---|
| Japanese scan | 8.78 → 3.66 s | 2.88 → 3.08 s | 8.22 → 2.96 s | 0.56 → 0.70 s | 6 → 5 | 18 → 24 ms |
| Japanese web | 3.80 → 2.17 s | 1.89 → 1.99 s | 3.42 → 1.90 s | 0.36 → 0.28 s | 6 → 5 | 16 → 16 ms |
| Korean | 3.16 → 2.23 s | 1.72 → 2.15 s | 2.31 → 1.91 s | 0.46 → 0.33 s | 11 → 12 | 15 → 14 ms |
| Chinese (Simplified) | 3.09 → 1.62 s | 2.04 → 1.48 s | 2.57 → 1.33 s | 0.47 → 0.26 s | 7 → 6 | 16 → 16 ms |
| Chinese (Traditional) | 3.51 → 2.54 s | 2.09 → 1.96 s | 3.15 → 2.29 s | 0.36 → 0.25 s | 10 → 10 | 16 → 14 ms |
| English | 2.08 → 1.42 s | 1.14 → 1.34 s | 1.67 → 1.22 s | 0.41 → 0.20 s | 8 → 6 | 15 → 15 ms |
| Hindi | 1.15 → 0.41 s | 0.85 → 0.00 s | 0.96 → 0.33 s | 0.19 → 0.10 s | 6 → 4 | 14 → 15 ms |

### Magic Copy-Paste, long chapter (stand-in answers, not Gemini)
Narration, not OCR speed. 40 pictures at three tenths of real time: no silence in either version, 7 requests in both, first
speech after 18.3 → 16.4 s. The tool's "median gap 2.4 s" is the spoken second part of each narration, not silence.
78 pictures at one tenth of real time, on a freshly started computer on mains power, two runs of each version: no silence in
either, first speech after 4.9-5.0 s in both, 11-12 requests. No improvement of the narration is claimed. Earlier runs of both
versions had 1 to 7 silences of 1-8 s; they came with a busy computer, little free memory or battery power (Windows then ran
the processor at about 17 %). With 503, 504 and a one-minute outage: every picture once, in order.

## What was changed, and why
- For Japanese and Simplified Chinese the language check and the reading were the same Tesseract run, made twice.
- A page in the language of the page before (English, Korean, Hindi) needs one model when that reading is sure enough
  (154 pages: no page of another language passes). Japanese and Chinese never reach that, so they are always checked.
- Otherwise the likely reading starts beside the check; it counts only when the check says the same language.
- Speech bubbles are read side by side (at most four), joined in the same order as before.
- Japanese pages wider than 1500 px are read at 1200 px: 88 instead of 58 of 113 lines whole, in a third of the time.
- Reading uses the same models in whole-number form (`backend/quick_models.py`), except Chinese, which lost letters with them. The check keeps the originals: with
  the quick ones three of 112 pages got a worse answer.
- Magic Copy-Paste reads two pictures ahead at once (one: 1.2-4.4 s per picture, two: 0.85-2.8 s).
- Order of Japanese text: see `cjk_bubble_boxes`. Of 113 lines, 57 → 86 come out whole (Tesseract gives 88); of 217 lines on
  web pages 77 → 122.

## Tried and not used
Both Japanese models as separate runs (no faster, 76 instead of 81 %); no search for light text on dark (Chinese lost
letters); the language check at full size (one page wrongly "Japanese").

## What remains
Reading is still slower than before detection for Korean, Chinese and English pages (about 1-3 s once per page): several models
must look at a page before its language is known, and Tesseract uses one processor core per run. Language found on 112
judged pages: 99 right (11 of them only partly named), 4 lone sound effects, 9 not recognised, none wrong; among the nine are all six
Chinese pages from the 1930s, whose print these models cannot read. Such a page shows no text and says so.
Not measured: real Hindi, modern Traditional Chinese and Spanish comics (no samples).
