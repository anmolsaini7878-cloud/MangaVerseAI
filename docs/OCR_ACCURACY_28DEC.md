# OCR accuracy, 28 December 2026

> Korean, Hindi and drawn sounds were improved after this: `OCR_KOREAN_HINDI_28DEC.md`. The numbers below are the state before that.

The app reads pages with a second reader beside Tesseract: `backend/line_ocr.py` (finds the lines, then reads each line).
Everything runs on this computer, on the CPU, with the packages already installed. Nothing is sent anywhere.

## Which reader reads what
| Page | Reader |
|---|---|
| Japanese, Chinese (both scripts), English | PP-OCRv6 manga; Tesseract looks again at English lines it is unsure of |
| Korean | Korean PP-OCRv5, each line also read by Tesseract; the surer reading is taken |
| Hindi | Devanagari PP-OCRv5, each line also read by Tesseract |
| Spanish | PP-OCRv6 manga for the lines, Tesseract for the accents |
| Pages of plain prose, sideways pages, unknown scripts, missing or damaged models | Tesseract, as before |

A spot the reader is not sure of is left out and counted in the page's notes; nothing is guessed.
Pages already read, your corrections and saved narration are not touched. A page is read again only when you ask.

**Switch it off**: set the environment variable `MANGAVERSE_LINE_OCR=0` before starting the app. Tesseract then reads everything.

## Held-out pages (real comic pages, run once with settings fixed beforehand)
31 pages of *Pepper&Carrot* in six languages; the text of each bubble comes from the comic's own files. "Exact" = every letter
of the bubble is right (spaces and signs apart). CER = share of wrong letters. Through the app's own import, automatic language.
Sound effects are counted apart.

| Language | Exact bubbles before | now | CER before | now | Bubbles missing before | now | Seconds a page before | now |
|---|---|---|---|---|---|---|---|---|
| Japanese | 26/47 | **44/47** | 12.8 % | 5.2 % | 8 | 3 | 2.78 | 0.59 |
| Simplified Chinese | 21/47 | **43/47** | 21.4 % | 6.4 % | 11 | 2 | 3.77 | 0.70 |
| English | 30/47 | **43/47** | 20.0 % | 3.9 % | 9 | 2 | 3.38 | 0.68 |
| Spanish | 28/47 | **41/47** | 16.7 % | 0.9 % | 5 | 1 | 3.80 | 1.59 |
| Korean | 15/43 | **24/43** | 27.5 % | 7.1 % | 11 | 1 | 4.65 | 1.53 |
| Hindi | 1/38 | **12/38** | 73.4 % | 35.4 % | 36 | 18 | 4.32 | 1.48 |
| All | 121/269 (45 %) | **207/269 (77 %)** | | | 80 | 27 | | |

Word error rate where words are separated by spaces, before and now: English 27 and 4 %, Spanish 26 and 3 %, Korean 68 and 43 %,
Hindi 73 and 47 %. Japanese and Chinese have no spaces, so a word error rate says nothing there.
Letters read from artwork (not in any bubble), before and now: 1,326 and 416, of these 291 on the Hindi pages.
Sound effects drawn as art are still mostly not read: 10 of 91.

After this run one fault it showed was repaired (two bubbles standing close side by side were read as one sentence).
The table was **not** measured again, so it shows the state before that repair.

## Pages used while building (not proof, only a check against going backwards)
| Pages | Whole lines before | now |
|---|---|---|
| Real Japanese, large scans | 78 % | 113 of 113 |
| Real Japanese, web pages | 57 % | 213 of 217 |
| Drawn with fonts: ja, zh-Hans, zh-Hant, en, hi, es, ko (made up, no real pages) | | 251 of 252 |

Reading order was tuned on the two real Japanese groups. There are no real Korean or Chinese pages with a written truth
apart from the comic above, and no real Traditional Chinese ones at all.

## Language of the page (112 pages, sorted by eye)
95 right, 11 partly (for instance Japanese with an extra English), 4 only sound effects, 2 not recognised, 0 wrong.
Before: 88, 11, 4, 9, 0.

## Models compared (whole lines; same pages, same way of ordering)
| Finder + reader | Japanese scans (113) | Japanese web (217) | Spanish drawn (36) | Seconds a page |
|---|---|---|---|---|
| **manga + manga (chosen)** | **113** | **213** | 24 (accents: Tesseract added) | 0.31-0.45 |
| manga + v6 small | 111 | 203 | 36 | similar |
| manga + v6 medium | 109 | 208 | 36 | 1-1.4 |
| v6 small + manga | 112 | 196 | 24 | similar |
| v5 + v5 (14 Dec) | 96 | 51 | 30 | |

v6 small and medium were not taken: no gain for Japanese, neither knows Korean or Hindi, medium is slower.

## What is still wrong
- **Hindi**: lettering drawn as art (labels on bottles, sound effects) is misread or missed; vowel signs (matras) are lost in display fonts.
- **Korean**: single syllables in handwriting fonts are confused; ends of lines are sometimes lost.
- **Spanish**: an accent is sometimes missing.
- **Japanese, Chinese**: very small or rare handwritten kanji, e.g. 無ぇ.
- **Sound effects** in all languages. 100 % is not reached; the correction page stays the way to put a line right.

## Speed and memory
15 real pages of all kinds, three rounds, finding the language and reading, Ryzen 7 7445HS, no graphics card used:

| | Tesseract only | Now |
|---|---|---|
| Median a page | 4.14 s | **0.51 s** |
| Slowest page | 10.6 s | 1.9 s |
| First page after the start | 5.1 s | 0.7 s |
| Memory of the app's process, now / highest | 70 / 188 MB (and the Tesseract processes beside it) | 150 / 401 MB |
| After three rounds | no growth | no growth |

Opening the four models takes about 0.3 s, once, at the first page that needs them. The reader uses about 5 of 12 processor threads
while it works. Mostly prose pages and pages in unknown scripts still take as long as Tesseract takes.

## Files and rights
`models/line_ocr/`, 44 MB, checked against `SHA256SUMS` before use; origin, revision and licence of each file in `SOURCE.json`.
All models are Apache-2.0. The manga models were tuned on Manga109-s: check its terms before commercial use or redistribution.
