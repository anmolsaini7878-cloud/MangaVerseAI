"""Optional PP-OCRv5 (PaddleOCR, ONNX) engine — NOT enabled in the app.

Since 28 Dec 2026 the app reads pages with ``line_ocr`` (newer models, measured
in docs/OCR_ACCURACY_28DEC.md); this module stays for the older comparisons.

Status (2026-12-14): the owner approved a staged, optional integration for
Japanese and Simplified Chinese only. Tesseract stays the default engine and
the only engine for Korean, English, Hindi and Traditional Chinese. Nothing in
the app calls this module unless ``ENABLED`` is True; enabling it waits for
the owner's review of the validation results.

Models: ``models/ppocr/{det,rec}/inference.onnx`` (official PaddlePaddle
repos, apache-2.0), verified against ``models/ppocr/SHA256SUMS`` before first
use. Runs on the installed onnxruntime (CPU); no new package.

Pipeline (settings from the models' own inference.yml): DB text detection ->
threshold -> connected components -> axis-aligned unclip; recognition of each
line/column (tall crops turned 90 degrees, as PaddleOCR does), CTC greedy
decode. Each result is one LINE or COLUMN box, so callers must order it with
``page_layout(..., line_boxes=True)``.
"""
from __future__ import annotations

import hashlib
import math
import threading
from collections import deque
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .config import PROJECT_ROOT

ENGINE = "ppocr"
ENABLED = False  # the owner's go-ahead is required (see module docstring)
MODEL_DIR: Path = PROJECT_ROOT / "models" / "ppocr"
# Tesseract language -> recogniser folder. Only measured languages: Korean was
# worse than Tesseract, Traditional Chinese unsolved, Hindi not covered.
SUPPORTED: dict[str, str] = {"jpn": "rec", "chi_sim": "rec"}
# Long side of the page for text detection. The model's training config says
# 960, but on 2828x4000 manga pages that merged neighbouring dialogue columns
# (measured 2026-12-14, a Japanese test book p20: 1/7 phrases at 960, 5/7 at 1600, 6/7 at
# 2400; p8 6/10 -> 8/10). 1600 costs about 0.8 s and ~660 MB per page; 2400
# doubled time and reached ~1.4 GB, too heavy for ordinary PCs.
DET_LONG_SIDE = 1600
_lock = threading.Lock()
_engines: dict[str, "PPOCR"] = {}


class PpocrUnavailable(RuntimeError):
    pass


def supports(lang: str | None) -> bool:
    """Exactly one supported language, never a mix (``jpn+eng`` -> False)."""
    return (lang or "") in SUPPORTED


def _sums() -> dict[str, str]:
    out = {}
    p = MODEL_DIR / "SHA256SUMS"
    for line in p.read_text(encoding="utf-8").splitlines():
        h, _, name = line.partition(" *")
        if h and name:
            out[name.strip()] = h.strip()
    return out


def _verify(rel: str, sums: dict[str, str]) -> str:
    want = sums.get(rel)
    p = MODEL_DIR / rel
    if not want or not p.is_file():
        raise PpocrUnavailable(f"PP-OCR model file missing: {rel}")
    got = hashlib.sha256(p.read_bytes()).hexdigest()
    if got != want:
        raise PpocrUnavailable(f"PP-OCR model file changed or damaged: {rel}")
    return got


def available() -> bool:
    try:
        sums = _sums()
        return all((MODEL_DIR / r).is_file() and r in sums
                   for r in ("det/inference.onnx", "rec/inference.onnx"))
    except OSError:
        return False


def _session(p: Path):
    import onnxruntime as ort

    so = ort.SessionOptions()
    so.log_severity_level = 3
    return ort.InferenceSession(str(p), so, providers=["CPUExecutionProvider"])


class PPOCR:
    def __init__(self, rec: str = "rec"):
        import yaml

        sums = _sums()
        self.info = {"engine": ENGINE, "detector": "PP-OCRv5_mobile_det",
                     "detector_sha256": _verify("det/inference.onnx", sums)[:16],
                     "recognizer": "PP-OCRv5_mobile_rec" if rec == "rec" else f"{rec}",
                     "recognizer_sha256": _verify(f"{rec}/inference.onnx", sums)[:16]}
        try:
            import onnxruntime as ort

            self.info["runtime"] = f"onnxruntime {ort.__version__}"
        except Exception:  # noqa: BLE001
            pass
        dy = yaml.safe_load((MODEL_DIR / "det" / "inference.yml").read_text(encoding="utf-8"))
        ops = {list(o)[0]: list(o.values())[0] for o in dy["PreProcess"]["transform_ops"]}
        self.limit = DET_LONG_SIDE  # model config: ops["DetResizeForTest"]["resize_long"] (960)
        norm = ops["NormalizeImage"]
        self.mean, self.std = np.array(norm["mean"], np.float32), np.array(norm["std"], np.float32)
        pp = dy["PostProcess"]
        self.thresh, self.box_thresh, self.unclip = pp["thresh"], pp["box_thresh"], pp["unclip_ratio"]
        self.det = _session(MODEL_DIR / "det" / "inference.onnx")
        ry = yaml.safe_load((MODEL_DIR / rec / "inference.yml").read_text(encoding="utf-8"))
        self.chars = ["<blank>"] + list(ry["PostProcess"]["character_dict"]) + [" "]
        self.rec = _session(MODEL_DIR / rec / "inference.onnx")
        if self.rec.get_outputs()[0].shape[-1] != len(self.chars):
            raise PpocrUnavailable("PP-OCR recogniser and its character list do not match")

    def detect(self, rgb: Image.Image) -> list[tuple[int, int, int, int, float]]:
        w, h = rgb.size
        r = self.limit / max(w, h)
        nw, nh = max(32, round(w * r / 32) * 32), max(32, round(h * r / 32) * 32)
        a = np.asarray(rgb.resize((nw, nh), Image.BILINEAR), np.float32)[:, :, ::-1] / 255.0  # BGR
        a = (a - self.mean) / self.std
        prob = self.det.run(None, {"x": a.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
        fg = prob > self.thresh
        seen = np.zeros_like(fg)
        H, W = fg.shape
        boxes = []
        for y0, x0 in zip(*np.nonzero(fg)):
            if seen[y0, x0]:
                continue
            q = deque([(y0, x0)])
            seen[y0, x0] = True
            ys, xs = [], []
            while q:
                y, x = q.popleft()
                ys.append(y)
                xs.append(x)
                for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                    if 0 <= yy < H and 0 <= xx < W and fg[yy, xx] and not seen[yy, xx]:
                        seen[yy, xx] = True
                        q.append((yy, xx))
            ya, xa = np.array(ys), np.array(xs)
            score = float(prob[ya, xa].mean())
            bx0, by0, bx1, by1 = xa.min(), ya.min(), xa.max() + 1, ya.max() + 1
            bw, bh = bx1 - bx0, by1 - by0
            if score < self.box_thresh or min(bw, bh) < 3:
                continue
            d = bw * bh * self.unclip / (2 * (bw + bh))
            sx, sy = w / nw, h / nh
            boxes.append((max(0, int((bx0 - d) * sx)), max(0, int((by0 - d) * sy)),
                          min(w, int(math.ceil((bx1 + d) * sx))), min(h, int(math.ceil((by1 + d) * sy))), score))
        return boxes

    def recognise(self, crop: Image.Image) -> tuple[str, float]:
        if crop.height >= 1.5 * crop.width:
            crop = crop.rotate(90, expand=True)  # a column: its top becomes the left
        nw = min(3200, max(8, math.ceil(48 * crop.width / crop.height)))
        a = np.asarray(crop.resize((nw, 48), Image.BILINEAR), np.float32)[:, :, ::-1] / 255.0
        a = (a - 0.5) / 0.5
        out = self.rec.run(None, {"x": a.transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
        idx, conf = out.argmax(1), out.max(1)
        text, confs, prev = [], [], -1
        for i, c in zip(idx, conf):
            if i != prev and i != 0:
                text.append(self.chars[i])
                confs.append(float(c))
            prev = i
        return "".join(text), (float(np.mean(confs)) if confs else 0.0)

    def read(self, rgb: Image.Image) -> list[dict[str, Any]]:
        out = []
        for x0, y0, x1, y1, _s in self.detect(rgb):
            if x1 - x0 < 2 or y1 - y0 < 2:
                continue
            t, c = self.recognise(rgb.crop((x0, y0, x1, y1)))
            if t.strip():
                out.append({"text": t, "confidence": round(c * 100, 1), "box": (x0, y0, x1, y1)})
        return out


def engine_for(lang: str) -> PPOCR:
    if not supports(lang):
        raise PpocrUnavailable(f"PP-OCR is not used for {lang!r}; only {', '.join(SUPPORTED)}")
    folder = SUPPORTED[lang]
    with _lock:
        if folder not in _engines:
            _engines[folder] = PPOCR(folder)
        return _engines[folder]
