# Voice quality: why narration can sound robotic, and what MangaVerse does

The words the AI writes and the voice that speaks them are separate problems.
MangaVerse can make the **text** read like a human storyteller (prompts,
styles, dialogue split into parts), but how human it **sounds** is mostly
decided by the speech engine.

## Engines measured on the owner's PC (2026-12-07)

| Engine | Where | Cost | Offline | Sound | Languages (of the 5) |
|---|---|---|---|---|---|
| Windows desktop voices (David, Zira, Mark, Ravi, Heera) | Chrome & Edge | free | yes | **robotic** (older voice type) | English only |
| Google network voices | Chrome | free | no (text goes to Google) | fair | hi, en, ja, zh (Mandarin), es |
| **Microsoft Natural voices** (321 available) | **Edge only** | free, no key | no (text goes to Microsoft) | **neural, human-like** | hi (स्वरा, मधुर), en (Ava/Andrew/Emma/Brian **Multilingual**, Jenny, Aria, Neerja, Prabhat…), ja (七海, 圭太), zh (晓晓, 云希…), es (Elvira, Álvaro, Dalia…) |
| Mithi v2 Flash (local, optional) | backend, ONNX | free | **yes** | neural | hi, en |
| Kokoro-82M | not installed (deferred by owner) | free | yes | neural | en strong, hi limited |

Voice lists were read from the real browsers on this PC via the DevTools
protocol (Chrome: 24 voices; Edge: 326 voices, 321 "Natural").

## What the app does

* **Automatic natural voice.** Unless the user picks a voice, the browser
  engine uses the most natural voice for the narration language
  (Natural/Neural > Google network > desktop). Multilingual neural voices are
  preferred for English and Hinglish. A wrong-language voice is never used.
* **Offline safety.** When the computer is offline, offline voices are
  ranked first (online voices cannot speak offline).
* **Honest tip.** If only robotic voices exist, Story Mode says so and
  suggests Microsoft Edge (natural voices, online) or Mithi (offline, Hindi/English).
* **Performed pages.** AI narration is split into narrator / dialogue parts
  with a grounded tone. With a browser voice, each part gets tone-based pace,
  a small per-speaker pitch difference and natural pauses. With natural voices
  the pitch changes are halved, because neural voices already carry expression.
* **Mithi** plays each page as one piece (unchanged), so there are no
  synthesis gaps between parts.

## Not used, and why

* **`edge-tts` and similar libraries** call an undocumented Microsoft endpoint
  outside the browser. That is grey-area access, so it is not used. The
  supported route is Edge's own built-in Web Speech voices.
* **Paid neural TTS APIs** are not used, by owner policy.

## Limitations (honest)

* Browser speech has no real emotion control. Tone is approximated with rate,
  pitch, volume and pauses only.
* Edge Natural voices are online: the spoken **text** (not page images) is
  sent to Microsoft's speech service by the browser.
* Hindi pronunciation: see the final report. Use the pronunciation dictionary
  for names.

## Verification status (2026-12-07)
- **Mechanics verified automatically** in a real headless Chrome (`tests/e2e_run_all.py`):
  - performed playback: narrator plus distinct character pitch, pauses of about 0.6–1 s,
    one page advance after the last part
  - Mithi plays to the end; pause, resume, interrupt and error never skip a page
  - pronunciation is applied to both the browser voices and Mithi
- **Sound quality is NOT verified.** Whether a voice sounds natural can only be judged by
  listening (Hindi and English first).

## 2026-12-07 — after removing torch
Mithi was re-checked after torch was uninstalled. It synthesized Hindi and English audio on
`cpu-onnx` with no missing dependencies, the same as before. The narration E2E plays real
Mithi audio again. Sound quality is still **NOT VERIFIED by ear**.
