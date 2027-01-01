"""The command that fetches the line reader's models: all or nothing, only the
measured files, never over an existing folder. No network here."""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import get_ocr_models as g, line_ocr

RAW = {"det/manga_det.onnx": b"find", "rec/manga_rec.onnx": b"cjk", "ppocrv6_dict.txt": "一\n二\n".encode(),
       "model.onnx": b"ko", "inference.onnx": b"hi", "model_int8.onnx": b"print",
       "inference.yml": "PostProcess:\n  character_dict:\n  - 가\n  - ''''\n  - \"\\\\\"\n  - '#'\nother: 1\n".encode(),
       "vocab.json": json.dumps({"lang": "sa", "tokens": [" ", "अ", "।"], "short": ["x"]}).encode()}
LISTS = {"cjk.txt": "一\n二", "korean6.txt": "가\n'\n\\\n#", "devanagari.txt": "가\n'\n\\\n#", "devanagari_print.txt": " \nअ\n।"}


class GetModels(unittest.TestCase):
    def setUp(self):
        self.box = tempfile.TemporaryDirectory(); self.addCleanup(self.box.cleanup)
        self.to = Path(self.box.name) / "models" / "line_ocr"; self.asked = []
        h = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
        files = {k: (s, p, h(LISTS[k].encode() if k in LISTS else RAW[p]), t) for k, (s, p, _w, t) in g.FILES.items()}
        m = mock.patch.object(g, "FILES", files); m.start(); self.addCleanup(m.stop)

    def get(self, url):
        self.asked.append(url)
        return next(RAW[p] for p in sorted(RAW, key=len, reverse=True) if url.endswith("/" + p))

    def test_every_file_the_reader_needs_comes_and_is_accepted(self):
        g.fetch(self.to, self.get, lambda s: None)
        need = {f for fs in line_ocr.FILES.values() for f in fs}
        self.assertLessEqual(need | {"SHA256SUMS", "SOURCE.json"}, {p.name for p in self.to.iterdir()})
        for n, text in LISTS.items():
            self.assertEqual((self.to / n).read_text(encoding="utf-8"), text)
        with mock.patch.object(line_ocr, "MODEL_DIR", self.to), mock.patch.object(line_ocr, "_checked", {}):
            for n in need:
                line_ocr._check(n)
        self.assertTrue(all(u.startswith("https://huggingface.co/") and "/resolve/main/" not in u for u in self.asked))

    def test_another_file_than_the_measured_one_installs_nothing(self):
        with self.assertRaises(SystemExit):
            g.fetch(self.to, lambda u: b"x" if u.endswith("vocab.json") or u.endswith("model.onnx") else self.get(u), lambda s: None)
        self.assertEqual(list(self.to.parent.iterdir()), [])

    def test_a_folder_that_is_there_is_left_alone(self):
        self.to.mkdir(parents=True); (self.to / "mine").write_text("1")
        with self.assertRaises(SystemExit):
            g.fetch(self.to, self.get, lambda s: None)
        self.assertEqual([p.name for p in self.to.iterdir()], ["mine"]); self.assertEqual(self.asked, [])

    def test_nothing_in_the_app_starts_it(self):
        here = Path(g.__file__).parent
        users = [p.name for p in here.glob("*.py") if p.name != "get_ocr_models.py" and "get_ocr_models" in p.read_text(encoding="utf-8")]
        self.assertEqual(users, ["parts.py"])  # fetches only after a yes or a press of the button:
        calls = [f"{p.name}: {x.strip()}" for p in here.glob("*.py") for x in p.read_text(encoding="utf-8").splitlines() if "parts.start(" in x or "parts.get(" in x]
        self.assertEqual(calls, ["main.py: return parts.start(names)"])


if __name__ == "__main__":
    unittest.main()
