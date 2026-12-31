# Notice — vendored Mithi v2 Flash inference code

Files under `backend/vendor_mithi/mithi_tts/` are **not** covered by the
project's MIT licence. They are licensed under the **Apache License 2.0**
(see `LICENSE` in this folder).

The release (https://huggingface.co/Oomni/mithi-v2-flash, revision
`1fc0dd68496a2483508ec764d310146c41ff90be`) is one file, `run.py`, that carries its
modules inside. Every file here was compared with it on 31 December 2026
(line endings aside).

**Identical to the release** (the Maya text normaliser, Apache-2.0)
- `text_norm/__init__.py`, `text_norm/lexicon.py`, `text_norm/rules.py`
- `text_norm/tn/__init__.py`, `assamese_numbers.py`, `identifier_rules.py`,
  `indic_languages.py`, `script_guard.py`, `text_pipeline.py`, `tts_chunker.py`

**From the release, changed for MangaVerseAI** (each file says so at its top)
- `frontend.py` - text front end: works without PyTorch; English words and
  letters with marks are pronounced by `english.py`; espeak-ng data is found in deep folders.
- `text_norm/tn/normalize.py` - a number next to a word such as "phone" or
  "card" is read digit by digit only when it belongs to that word, and more
  words mark an ordinary count.

**New files, written for MangaVerseAI** (not in the release; under the same
Apache-2.0 licence, because they are made for this code)
- `onnx_engine.py` - does what the release's `tts.py` and `prosody.py` do, with the
  published ONNX graphs, ONNX Runtime and numpy instead of PyTorch.
- `safetensors_np.py` - reads the released weight files with numpy only.
- `english.py` - pronunciation of English words. It reads the dictionary that is
  installed with `misaki` (Apache-2.0); no dictionary is included here.
- `writer_cache.py` - the prosody writer's decoder with its earlier work kept; it
  computes the same formula as the published graph with the released weights.

`text_norm/tn/assamese_numbers.py` contains number words from AI4Bharat/indic-numtowords
(https://github.com/AI4Bharat/indic-numtowords), **MIT licence**. The release names a licence file for them
that it does not contain; the text from the source is in `text_norm/tn/assamese_numbers.LICENSE`.

Two of the original files name `docs/NORMALIZATION_REVIEW.md`. That document is
not part of the original release either; the sentences were left as they are.

Upstream acknowledgements: Mithi v2 Flash (Oomni, Apache-2.0); Kokoro-82M
(hexgrad, Apache-2.0); Maya text normaliser (Apache-2.0); indic-bert
(AI4Bharat, MIT). Model weights are not part of this repository.

At run time this code uses `phonemizer-fork` (GPL-3.0) and `espeakng-loader`,
which ships espeak-ng (GPL-3.0). Those are optional, separately installed
packages and are not distributed with MangaVerseAI.
