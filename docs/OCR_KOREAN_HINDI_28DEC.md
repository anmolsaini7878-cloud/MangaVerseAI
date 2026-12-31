# Korean, Hindi and drawn sounds: second round, 28 December 2026

Follows `OCR_ACCURACY_28DEC.md`. Everything still runs on this computer; no request to Gemini was added. Pages already read,
corrections and saved narration are not touched: a page is read again only when you ask (Re-run OCR).
The switch back to Tesseract is the same: `MANGAVERSE_LINE_OCR=0`.

## What was wrong
1. **Slanted lettering** (Hindi labels, signs) was cut out as an upright box, with other artwork in the corners.
2. **One reader decided a whole line.** Korean readers make *different* mistakes in single syllables; the better letters of the other were lost.
3. **The signs above Hindi letters** (े ं र्) were cut off, and small labels were not found at the size the page was looked at.
4. **Whole pages were thrown away**: when much artwork looked like text, the few lines read correctly were dropped with it.
5. **Drawn sounds**: a crowd of small words was taken as one region; a sound that was read clearly was no longer known as a sound.

## What changed
- A slanted line is set straight before it is read.
- Korean: a newer reader (PP-OCRv6 small), three cuts of each line, and Tesseract where they disagree; **letter by letter** the
  one with the most certainty behind it. A letter that no reader saw can never appear; a reader that saw something else altogether is not heard.
- Hindi: a second reader (print), room above the line, a second and larger look at the page.
- A large region nobody could read is looked at from near. It counts only when two cuts say the same, in the page's own script.
- Drawn sounds are marked as sounds. **Settings → Narration → "Speak drawn sound effects"** (on, as before). Sounds that were not
  read clearly are shown in the page text but not said aloud.

## Held-out measurement
Pages never looked at before: 63 of *Pepper&Carrot* (other episodes than before) and 120 photos of Hindi signs. Same pictures, installed version
against new version, through the app's own import and automatic language.

| Comic pages | Pages | Exact bubbles before | now | Wrong letters before | now | Missed before | now |
|---|---|---|---|---|---|---|---|
| **Korean** | 34 | 117/244 (48 %) | **160/244 (66 %)** | 17.0 % | 11.8 % | 46 | 29 |
| Japanese | 10 | 72/89 | 73/89 | 9.3 % | 8.8 % | 15 | 14 |
| English | 10 | 69/79 | 72/79 | 7.7 % | 7.2 % | 4 | 2 |
| Spanish | 9 | 78/95 | 81/95 | 1.0 % | 0.9 % | 2 | 3 |

Korean words wrong: 37 % before, 15 % now. Korean drawn sounds: 12/93 before, 29/93 now. No dialogue was read twice. Every page's language was
found (before: 2 Korean pages not).

| Photos of Hindi signs (not comics) | before | now |
|---|---|---|
| Words exactly right | 286/729 (39 %) | **416/729 (57 %)** |
| Wrong letters | 29.9 % | 17.4 % |
| Words missed | 177 | 95 |

**Read this with care**
- The Korean set was run three times. The first run showed two faults of the new code (Japanese letters on Korean pages with drawn claps).
  They were repaired by rule, not by example; exact bubbles went 159, 160, 160. Letters read from artwork: 63 before, 258, 271 and
  at last **170**: worse than before. Most are drawn claps read as similar syllables.
- For signs the words are compared one by one, because the data set lists them in no order. (A first comparison of whole signs was meaningless.)
- 10 Chinese and 6 Korean pages have no written text in their files, one Spanish page was not to be had: **no new measurement for Chinese**.
- There are no more Hindi comic pages of this comic. Sign photos do not stand for Hindi comic lettering.

## Pages looked at while building (not proof)
| Exact bubbles | before | now |
|---|---|---|
| Hindi comic (labels, sounds) | 12/38, 35.4 % wrong letters | 22/38, 16.2 % |
| Korean | 24/43 | 38/43 |
| Japanese / Chinese / English / Spanish | 44, 43, 43, 41 of 47 | 46, 45, 45, 41 of 47 |
| Drawn sounds, Japanese | 2/15 | 10/15 |
| Drawn sounds, Hindi (other languages unchanged: 1-3 of 15-18) | 0/13 | 4/13 |

Real Japanese scans 113 of 113 and web pages 213 of 217, as before. Language of 112 pages: 95 right, 11 partly, 0 wrong, as before.

## Readers compared (same cut-out lines, nothing else changed)
| Korean, held-out, 599 lines | Exact | Wrong letters | ms a line |
|---|---|---|---|
| **PP-OCRv6 small Korean (taken)** | **432** | **13.2 %** | 12 |
| PP-OCRv5 Korean (used until now) | 359 | 17.3 % | 19 |
| Tesseract kor | 368 | 19.2 % | 74 |
| Tesseract Hangul (best) | 346 | 19.3 % | 122 |
| PP-OCRv3 Korean | 18 | 66.6 % | 8 |

| Hindi | Sign photos, 729 words | Comic, 66 lines | Drawn, 36 lines | ms a line |
|---|---|---|---|---|
| PP-OCRv5 Devanagari (kept) | **441**, 17.1 % | 35 | 28 | 15 |
| **pg-ocr Devanagari (added)** | 358, 30.9 % | 39 | **36** | 27 |
| Tesseract hin, installed | 241, 45.5 % | 14 | 36 | 43 |
| Tesseract hin (best) | 232, 45.4 % | 21 | 34 | 55 |
| Tesseract Devanagari (best) | 249, 45.6 % | 15 | 36 | 100 |
| PP-OCRv3 Devanagari | 193, 39.1 % | 11 | 10 | 6 |

Not taken: both PP-OCRv3 readers and the three large Tesseract models. No gain. On sign photos the two Hindi readers together are no better
than PP-OCRv5 alone; they are used together because of comics and print.

## Speed and memory
Median 0.63 s a page (0.51 before), slowest 2.1 s (1.9), highest memory 402 MB (401), no growth over three rounds. Hindi pages 0.7-1.6 s, Korean 0.5-1.6 s.

## Still wrong
- Similar Korean syllables in display lettering; drawn claps. - Hindi: very small, light-coloured or strongly drawn lettering.
- Sounds drawn diagonally or overlapping, in most languages. - 100 % is not reached in any language; the correction page stays the way to put a line right.

## The voice
72 single names (Japanese, Korean, Chinese, Spanish; one woman's and one man's voice; Hindi and English) were made as real audio and given to
the speech recogniser of Windows, offline: 50 recognised, 22 not recognised, none taken for another name. This recogniser is weak (it also mishears
Windows' own voice) and knows no Hindi, so this is **no accuracy figure**: whether Hindi narration sounds right needs a listener.
