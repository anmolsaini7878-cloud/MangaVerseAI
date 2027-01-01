# Models: where they come from

None of these files is in the repository. The launcher (after a yes) or Settings → OCR Configuration fetches them from their publishers into `models/`.
Each comes from one fixed version and is kept only when its SHA-256 is the one below. `tests/test_parts.py` checks that this list and the program agree.

## OCR languages (`models/tessdata/`, 123 MB)

Official data of the Tesseract project, Apache-2.0. `best` = github.com/tesseract-ocr/tessdata_best, `fast` = github.com/tesseract-ocr/tessdata_fast, both tag 4.1.0
(commits `e2aad9b983032bb1beff9133104a67cdbb87ca4d` and `65727574dfcd264acbb0c3e07860e4e9e9b22185`).

| File | Language | From | Bytes | SHA-256 |
|---|---|---|---|---|
| `jpn.traineddata` | Japanese | best | 14,330,109 | `36bdf9ac823f5911e624c30d0553e890b8abc7c31a65b3ef14da943658c40b79` |
| `jpn_vert.traineddata` | Japanese, vertical | best | 14,330,809 | `1258be6eb2a9851f18043234ad18cca13ed32690bfff62b335c898bbea371548` |
| `kor.traineddata` | Korean | best | 12,528,128 | `f888d4038348a0c3d25151e7f452bda0d74ca275b18cab146798bcbb94084fff` |
| `chi_sim.traineddata` | Chinese, Simplified | best | 13,077,423 | `4fef2d1306c8e87616d4d3e4c6c67faf5d44be3342290cf8f2f0f6e3aa7e735b` |
| `chi_sim_vert.traineddata` | Chinese, Simplified, vertical | best | 13,077,507 | `ea672a78157199c333aa12ec4e74550077689b545df5fc770903716850c8b2e5` |
| `chi_tra.traineddata` | Chinese, Traditional | best | 12,985,735 | `1aa60488574cafa69486d919284f079ca9b68fcc7f6ad8dc1ff1b318dfd97028` |
| `chi_tra_vert.traineddata` | Chinese, Traditional, vertical | best | 12,985,521 | `bbe518f94b9e3852109113507357bfe7e257834d88d2d1ead44178046bcd2181` |
| `spa.traineddata` | Spanish | best | 13,570,187 | `e2c1ffdad8b30f26c45d4017a9183d3a7f9aa69e59918be4f88b126fac99ab2c` |
| `osd.traineddata` | (turned pages) | best | 10,562,727 | `9cf5d576fcc47564f11265841e5ca839001e7e6f38ff7f7aacf46d15a96b00ff` |
| `hin.traineddata` | Hindi | fast | 1,122,751 | `4c73ffc59d497c186b19d1e90f5d721d678ea6b2e277b719bee4e2af12271825` |
| `eng.traineddata` | English | fast | 4,113,088 | `7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2` |

## Comic line reader (`models/line_ocr/`, 72 MB)

| File here | From huggingface.co | Version | Licence | SHA-256 of what is kept |
|---|---|---|---|---|
| `find.onnx` | Kellenok/PP-OCRv6_manga, `det/manga_det.onnx` | `d65838996a00` | Apache-2.0 | `97c434ae8deaad83513fb132b605d5085a3af8ffac2cb15e2aa096815c206172` |
| `cjk.onnx` | Kellenok/PP-OCRv6_manga, `rec/manga_rec.onnx` | `d65838996a00` | Apache-2.0 | `5288bd221a9a047c6b7d1ff56bb98de8c875fb613df98ebe8754946448bda540` |
| `cjk.txt` | Kellenok/PP-OCRv6_manga, `ppocrv6_dict.txt` | `d65838996a00` | Apache-2.0 | `4f84bbb91133748e9423aa4f4429605a7f5205d57f12a663de3a4393bf06d853` |
| `korean6.onnx` | Beeam9/korean-ppocrv6-small-rec, `model.onnx` | `d47e7e9279e7` | Apache-2.0 | `22727987388a77f450b1cef20bea435f427d3aca63ed5b52c9fe2687b077e941` |
| `korean6.txt` | Beeam9/korean-ppocrv6-small-rec, `inference.yml` | `d47e7e9279e7` | Apache-2.0 | `a7872c929cd25cf615cdfea08579cf800db1943900fe683468df4dcff6f848bb` |
| `devanagari.onnx` | PaddlePaddle/devanagari_PP-OCRv5_mobile_rec_onnx, `inference.onnx` | `251aec19e367` | Apache-2.0 | `cb789212ce96c69d3e74728ae4309d179281d68cb3945d0616b67cafab41c986` |
| `devanagari.txt` | PaddlePaddle/devanagari_PP-OCRv5_mobile_rec_onnx, `inference.yml` | `251aec19e367` | Apache-2.0 | `c66d17ef6ced6fbfb4413810e75f0f788cfde37d4192bd17af7923fa190066c8` |
| `devanagari_print.onnx` | loay/pg-ocr-devanagari-v1, `model_int8.onnx` | `a279f8dfb37f` | Apache-2.0 | `69eade7ba2ba6125d2a1bee146fc66a6d290a7f7325442d3f892e5cb8366724e` |
| `devanagari_print.txt` | loay/pg-ocr-devanagari-v1, `vocab.json` | `a279f8dfb37f` | Apache-2.0 | `b0ed824adca4d34b6a0dcd3f9454b4b5281fcf15e7d9d167b7e90c3cd2805bbb` |

The `.txt` files are the character lists taken out of the named file. The licences are as the authors state them on their pages. **The two manga models were tuned by their author on the Manga109-s
research dataset: its terms are below.** For the Korean and the Hindi print reader the authors do not list their training data. That is why these files are not
bundled: every user gets them from the author.

Manga109-s: its publisher (HAL Lab, University of Tokyo) allows machine learning with it and the use of the results, also commercially; whoever publishes a
trained model must name the dataset, and its pictures must not be passed on or sold ([terms](https://huggingface.co/datasets/hal-utokyo/Manga109-s), read on 1 January 2027).
The terms do not say expressly whether the model files may be passed on by others, so this program does not do it. Before a commercial use, read them yourself; this is no legal advice.

## Offline voice Mithi v2 Flash (`models/mithi-v2-flash*/`, 440 MB)

Apache-2.0 (Oomni), and the same weights for ONNX Runtime, Apache-2.0 (AXEUS6354). Its Python packages are listed in `backend/requirements-tts.txt`; **phonemizer-fork and espeak-ng are under the GPL-3.0** and are
installed on your computer only, not distributed with this program.

| File | From huggingface.co | Version | Bytes | SHA-256 |
|---|---|---|---|---|
| `config.json` | Oomni/mithi-v2-flash | `1fc0dd68496a` | 3,812 | `d8fb1c38620ae5c334149fe62f82e39525ac3fbb7155d63fe6ff34a55f775f95` |
| `writer.safetensors` | Oomni/mithi-v2-flash | `1fc0dd68496a` | 37,711,456 | `b64ad7c92e8bfe66797f519ad508532a6a314edb51e2c1cc08003d84ea486562` |
| `voices.safetensors` | Oomni/mithi-v2-flash | `1fc0dd68496a` | 2,611,992 | `8d0fac38a44762260e2177c188328659fc06c549bd3ff1064ea978d050c6c37f` |
| `indic_encoder/config.json` | Oomni/mithi-v2-flash | `1fc0dd68496a` | 763 | `4b750e58ef4f52e4fe7c218243af6ba0e3ebf65bb0bb2f76c316fd113a69db3e` |
| `indic_encoder/old2new.npy` | Oomni/mithi-v2-flash | `1fc0dd68496a` | 1,600,128 | `5aafbba764e27ff63fad04dbb5a297cc00fb01cb63b29a0efcd4a532a8d3aa54` |
| `indic_encoder/spiece.model` | Oomni/mithi-v2-flash | `1fc0dd68496a` | 5,646,064 | `3a1173c2b6e144a02c001e289a05b5dbefddf247c50d4dcf42633158b2968fcb` |
| `LICENSE` | Oomni/mithi-v2-flash | `1fc0dd68496a` | 11,357 | `c71d239df91726fc519c6eb72d318ec65820627232b2f796219e87dcf35d0ab4` |
| `onnx/indic_encoder.onnx` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 1,524,532 | `1069538f46bc017984780a8442738785689b6efab7694d47196e65e38d9460de` |
| `onnx/indic_encoder.onnx.data` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 82,897,408 | `4c54d17264e0bb24e94c453ac0956d19aa1e026f3b7be0087f8c1c18aa17bb76` |
| `onnx/kokoro_decode.onnx` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 2,060,945 | `016e6ccee9766295ef04319baa8357b36290721c630692b7fd3066483514ef01` |
| `onnx/kokoro_decode.onnx.data` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 213,289,600 | `c60208ede47b6543ed5823999463db04cadc60932ba75d625c11d2e41e8c4e06` |
| `onnx/kokoro_text.onnx` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 86,872 | `0a754e0a96dafef68e02257ca326229383905bd2d454634b1efd3745e6c9684a` |
| `onnx/kokoro_text.onnx.data` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 22,427,648 | `832f6273c434d51dc1c689a934b9747c35505c25e5cca5576180a7fdbe8ddbb3` |
| `onnx/writer_read.onnx` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 345,467 | `a0bf575796a0c0fb8301857691eca1c974fa121e8c5bb83e838b9f89d7d00f63` |
| `onnx/writer_read.onnx.data` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 29,896,704 | `98125bbdcea786164cdcea30229e9c31cc748a0ae44fbed69cee0ad59c0c05c5` |
| `onnx/writer_step.onnx` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 673,400 | `6c0df79d308be3e51c9f8e66d51ecd08bd7108477bf4ac078b8de9ebda9c4f32` |
| `onnx/writer_step.onnx.data` | AXEUS6354/mithi-v2-flash-onnx | `29c78433de07` | 39,275,520 | `611ccd12f9adbb7a57d93e11950506a960b6c2258c35b44b1ea6a7ef606367ee` |

## Programs

| Program | Version | winget | Licence |
|---|---|---|---|
| Tesseract OCR | 5.4.0 (tested with it) | `UB-Mannheim.TesseractOCR` | Apache-2.0 |
| Python | 3.11 | `Python.Python.3.11` | PSF-2.0 |
| Node.js | 22 | `OpenJS.NodeJS.22` | MIT |
| Visual C++ Redistributable x64 | newest | `Microsoft.VCRedist.2015+.x64` | Microsoft |

winget compares each installer with the SHA-256 in Microsoft's package list.
