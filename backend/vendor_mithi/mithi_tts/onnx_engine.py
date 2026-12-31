"""ONNX Runtime inference for Mithi v2 Flash (numpy only).

This module runs the official Mithi v2 Flash weights through the published ONNX
graphs instead of PyTorch. The pipeline is identical to the release's
``Mithi.synth_sentence``:

    text -> Maya text normaliser -> espeak-ng G2P (Kokoro phonemes)
         -> indic-bert word vectors -> prosody writer (durations, pitch, energy, breaths)
         -> Kokoro text encoder + iSTFTNet decoder -> 24 kHz audio

The prosody writer is autoregressive; the graph `writer_step` returns the
decoder hidden state and the 13 prosody heads are applied here in numpy from the
released `writer.safetensors` (the same weights the export used).

ONNX Runtime is used because Windows Application Control (Smart App Control) can
refuse to load PyTorch's unsigned DLLs on this machine; the graphs are a format
conversion of the same Apache-2.0 weights, not a different model.
"""
from __future__ import annotations

import json
import math
import os

import numpy as np
import onnxruntime as ort

from . import frontend as fe
from .safetensors_np import load_file
from .writer_cache import CachedDecoder, agrees

SR = 24000

# --- prosody code tables (identical to mithi_tts.prosody) ---------------------
DUR_MAX, UV_MAX = 63, 31
ST_LO, ST_STEP, N_ST = -10.0, 0.5, 81
PITCH_NONE = N_ST
E_LO, E_STEP, N_E = -6.0, 0.25, 65
K_PITCH, J_ENERGY = 5, 3
P5_COLS = 3 + K_PITCH + J_ENERGY

NAMES = [
    "dur", "voiced", "uv0", "uv1", "d1", "d2", "d3", "d4", "d5",
    "f1", "f2", "f3", "breath",
]
WRITER_LANGS = ["hi", "en", "bn", "gu", "kn", "ml", "mr", "or", "pa", "ta", "te", "as"]
D_P, D_E = 80, 64
REF_P = int(round((0 - ST_LO) / ST_STEP))
REF_E = int(round((0 - E_LO) / E_STEP))
VOICED, BREATH_NEXT = 1, 12

CLS, SEP = 2, 3


def _erf(x: np.ndarray) -> np.ndarray:
    """Vectorised error function (Abramowitz & Stegun 7.1.26, |error| < 1.5e-7)."""
    sign = np.sign(x)
    ax = np.abs(x)
    t = 1.0 / (1.0 + 0.3275911 * ax)
    y = 1.0 - (
        ((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t
        + 0.254829592
    ) * t * np.exp(-ax * ax)
    return sign * y


def _gelu(x: np.ndarray) -> np.ndarray:
    return 0.5 * x * (1.0 + _erf(x / math.sqrt(2.0)))


def _interp(points, n):
    k = len(points)
    if n == 0:
        return np.zeros(0)
    pos = (np.arange(k) + 0.5) / k * n - 0.5
    return np.interp(np.arange(n), pos, points)


def decode(codes: np.ndarray):
    """P5 codes [T, 11] -> dur [T] units, f0 [2*sum(dur)] Hz, energy [2*sum(dur)]."""
    k = K_PITCH
    dur = codes[:, 0].astype(np.int64)
    n = 2 * int(dur.sum())
    f0, en, s = np.zeros(n, np.float32), np.zeros(n, np.float32), 0
    for t, d in enumerate(dur):
        if d == 0:
            continue
        a, b = 2 * s, 2 * (s + d)
        s += d
        en[a:b] = _interp(E_LO + E_STEP * codes[t, 3 + k:].astype(np.float64), b - a)
        p = codes[t, 3:3 + k]
        if (p == PITCH_NONE).any():
            continue
        v0 = a + min(int(codes[t, 1]), b - a)
        v1 = b - min(int(codes[t, 2]), b - a)
        if v1 > v0:
            st = _interp(ST_LO + ST_STEP * p.astype(np.float64), v1 - v0)
            f0[v0:v1] = 100 * 2 ** (st / 12)
    return dur, f0, en


def _sample(logits: np.ndarray, temp: float, top_p: float, rng: np.random.Generator) -> int:
    if temp <= 0:
        return int(np.argmax(logits))
    z = logits.astype(np.float64) / temp
    z -= z.max()
    p = np.exp(z)
    total = p.sum()
    p = p / total if total > 0 else np.full_like(p, 1.0 / p.size)
    if top_p < 1.0:
        order = np.argsort(-p)
        sp = p[order]
        keep = np.cumsum(sp) - sp < top_p
        sp = sp * keep
        s = sp.sum()
        p = np.zeros_like(p)
        if s > 0:
            p[order] = sp / s
        else:
            p[order[0]] = 1.0
    return int(rng.choice(p.size, p=p))


def _abs_from_rel(k: int, c: int, row, prev_p5: int, prev_e3: int) -> int:
    if k == 4:
        return int(np.clip(prev_p5 + c - D_P, 0, N_ST - 1))
    if 5 <= k <= 8:
        return int(np.clip(row[k - 1] + c - D_P, 0, N_ST - 1))
    if k == 9:
        return int(np.clip(prev_e3 + c - D_E, 0, N_E - 1))
    if 10 <= k <= 11:
        return int(np.clip(row[k - 1] + c - D_E, 0, N_E - 1))
    return c


def _preprocess(text: str) -> str:
    import unicodedata

    text = unicodedata.normalize("NFKD", " ".join(text.split()))
    return "".join(c for c in text if not unicodedata.combining(c)).lower()


class MithiOnnx:
    """Mithi v2 Flash on onnxruntime, one sentence at a time."""

    LANGS = fe.LANGS

    def __init__(self, model_dir: str, onnx_dir: str | None = None, threads: int = 0):
        self.dir = model_dir
        if onnx_dir is None:
            candidate = os.path.join(model_dir, "onnx")
            if not os.path.isdir(candidate):
                candidate = os.path.join(
                    os.path.dirname(os.path.normpath(model_dir)),
                    os.path.basename(os.path.normpath(model_dir)) + "-onnx",
                    "onnx",
                )
            onnx_dir = candidate
        self.onnx_dir = onnx_dir
        self.cfg = json.load(open(os.path.join(model_dir, "config.json"), encoding="utf-8"))
        self.settings = dict(self.cfg["inference"])
        fe.configure(model_dir)
        self.vocab = dict(fe.VOCAB)

        voices, vmeta = load_file(os.path.join(model_dir, "voices.safetensors"))
        writer, wmeta = load_file(os.path.join(model_dir, "writer.safetensors"))
        self.voices = json.loads(wmeta.get("voices") or vmeta.get("voices"))
        self.style = {k: v.astype(np.float32) for k, v in voices.items()}
        self.code_emb = [writer[f"code_emb.{k}.weight"].astype(np.float32) for k in range(len(NAMES))]
        self.depth = [
            (
                writer[f"depth.{k}.0.weight"].astype(np.float32),
                writer[f"depth.{k}.0.bias"].astype(np.float32),
                writer[f"depth.{k}.2.weight"].astype(np.float32),
                writer[f"depth.{k}.2.bias"].astype(np.float32),
            )
            for k in range(len(NAMES))
        ]

        import sentencepiece as spm

        enc_dir = os.path.join(model_dir, "indic_encoder")
        self.sp = spm.SentencePieceProcessor(model_file=os.path.join(enc_dir, "spiece.model"))
        self.old2new = np.load(os.path.join(enc_dir, "old2new.npy")).astype(np.int64)

        opts = ort.SessionOptions()
        opts.log_severity_level = 3
        if threads:
            opts.intra_op_num_threads = int(threads)
        providers = ["CPUExecutionProvider"]
        self.sessions = {
            name: ort.InferenceSession(
                os.path.join(onnx_dir, name + ".onnx"), opts, providers=providers
            )
            for name in ("indic_encoder", "writer_read", "writer_step", "kokoro_text", "kokoro_decode")
        }
        # The writer with its earlier work kept (writer_cache.py); None: the graph, slower but always right.
        self.writer: CachedDecoder | None = None
        try:
            fast = CachedDecoder(writer)
            if agrees(fast, lambda feed: self._run("writer_step", feed), self.code_emb):
                self.writer = fast
        except Exception:  # noqa: BLE001 - other weights than expected: the graph does it
            self.writer = None

    # -- helpers ------------------------------------------------------------
    def _run(self, name: str, feed: dict) -> list:
        return self.sessions[name].run(None, feed)

    def _word_vectors(self, words: list[str]) -> np.ndarray:
        ids, owner = [CLS], [-1]
        for w, word in enumerate(words):
            pieces = self.sp.encode(_preprocess(word))
            ids += list(pieces)
            owner += [w] * len(pieces)
        ids.append(SEP)
        owner.append(-1)
        mapped = self.old2new[np.asarray(ids, dtype=np.int64)][None]
        hidden = self._run("indic_encoder", {"input_ids": mapped})[0][0]
        dim = hidden.shape[-1]
        out = np.zeros((len(words), dim), np.float32)
        cnt = np.zeros((len(words), 1), np.float32)
        own = np.asarray(owner)
        sel = own >= 0
        np.add.at(out, own[sel], hidden[sel])
        np.add.at(cnt, own[sel], 1.0)
        return out / np.clip(cnt, 1.0, None)

    def _write_codes(self, H: np.ndarray, ids: list[int], rng: np.random.Generator):
        s = self.settings
        temp = float(s["writer_temp"])
        top_p = float(s["writer_top_p"])
        head_temp = {k: float(s["voicing_temp"]) for k in ("voiced", "uv0", "uv1")}
        enc_pad = np.zeros((1, H.shape[1]), dtype=np.bool_)
        queue = [(int(t), i) for i, t in enumerate(ids)]
        dec_ids: list[int] = []
        dec_map: list[int] = []
        rows: list[list[int]] = []
        n_breath = 0
        prev_p5, prev_e3 = REF_P, REF_E
        sentence = self.writer.start(H) if self.writer is not None else None
        before = None
        while queue:
            tok, i = queue.pop(0)
            dec_ids.append(tok)
            dec_map.append(i)
            if sentence is not None:
                h = sentence.step(tok, i, before)
            else:
                ctx = np.asarray(rows + [[0] * len(NAMES)], dtype=np.int64)[None]
                ids_arr = np.asarray(dec_ids, dtype=np.int64)[None]
                h = self._run(
                    "writer_step",
                    {
                        "H": H,
                        "enc_pad": enc_pad,
                        "dec_ids": ids_arr,
                        "dec_map": np.asarray(dec_map, dtype=np.int64)[None],
                        "ctx": ctx,
                        "dec_pad": np.zeros_like(ids_arr, dtype=np.bool_),
                    },
                )[0][0, -1]
            row: list[int] = []
            acc = h
            for k, (w0, b0, w2, b2) in enumerate(self.depth):
                t = head_temp.get(NAMES[k], temp)
                if 2 <= k <= 8 and row[VOICED] == 0:
                    a = PITCH_NONE if k >= 4 else 0
                else:
                    logits = _gelu(w0 @ acc + b0) @ w2.T + b2
                    c = _sample(logits, t, 1.0 if k == BREATH_NEXT else top_p, rng)
                    a = _abs_from_rel(k, c, row + [0], prev_p5, prev_e3) if 4 <= k <= 11 else c
                if k == BREATH_NEXT and (
                    tok not in fe.PAUSE_IDS or tok == fe.BREATH_ID or not queue
                ):
                    a = 0
                row.append(int(a))
                acc = acc + self.code_emb[k][a]
            rows.append(row)
            before = sum(self.code_emb[k][a] for k, a in enumerate(row))  # the next token reads them
            if row[VOICED] == 1:
                prev_p5 = row[8]
            prev_e3 = row[11]
            if row[BREATH_NEXT] == 1:
                queue.insert(0, (fe.BREATH_ID, i))
                n_breath += 1
        return dec_ids, np.asarray(rows, dtype=np.int64)

    # -- inference ----------------------------------------------------------
    def synth_sentence(self, text: str, lang: str, voice: str, seed: int | None = None) -> np.ndarray:
        s = self.settings
        rng = np.random.default_rng(int(s["seed"] if seed is None else seed))
        norm, ps = fe.phonemes(text, lang)
        ids = [0] + [self.vocab[c] for c in ps if c in self.vocab] + [0]
        if len(ids) <= 2:
            raise ValueError("nothing speakable in this text")
        words = fe.words_of(text, norm)
        tok_word, n_groups = fe.token_words(ids)
        if words and n_groups == len(words):
            wv = self._word_vectors(words)
            tw = np.asarray(tok_word, dtype=np.int64)
            word_vec = wv[np.clip(tw, 0, None)][None].astype(np.float32)
            has = (tw >= 0)[None]
        else:
            word_vec = np.zeros((1, len(ids), 768), np.float32)
            has = np.zeros((1, len(ids)), dtype=np.bool_)

        enc_ids = np.asarray(ids, dtype=np.int64)[None]
        H = self._run(
            "writer_read",
            {
                "enc_ids": enc_ids,
                "word_vec": word_vec,
                "has_word": has,
                "spk": np.asarray([self.voices.index(voice)], dtype=np.int64),
                "lang": np.asarray([WRITER_LANGS.index(lang)], dtype=np.int64),
                "enc_pad": np.zeros_like(enc_ids, dtype=np.bool_),
            },
        )[0]

        dec_ids, abs_codes = self._write_codes(H, ids, rng)
        edge = int(s["edge_max"])
        abs_codes[0, 0] = min(int(abs_codes[0, 0]), edge)
        abs_codes[-1, 0] = min(int(abs_codes[-1, 0]), edge)

        p5 = np.concatenate([abs_codes[:, :1], abs_codes[:, 2:12]], axis=1)
        dur, f0, en = decode(p5)
        f0 = f0 * np.float32(2 ** (float(s["pitch_shift"]) / 12))

        y = np.asarray(dec_ids, dtype=np.int64)[None]
        asr = self._run(
            "kokoro_text",
            {
                "ids": y,
                "lengths": np.asarray([y.shape[1]], dtype=np.int64),
                "mask": np.zeros_like(y, dtype=np.bool_),
            },
        )[0]
        total = int(dur.sum())
        if total <= 0:
            raise ValueError("the model produced no audio frames")
        aligned = np.repeat(asr[0], dur, axis=1)[None].astype(np.float32)
        ref = self.style[voice][min(len(ps), len(self.style[voice])) - 1]
        audio = self._run(
            "kokoro_decode",
            {
                "asr": aligned,
                "f0": f0[None].astype(np.float32),
                "en": en[None].astype(np.float32),
                "style": ref[:, :128].astype(np.float32),
            },
        )[0]
        return np.asarray(audio, dtype=np.float32).reshape(-1)

    def split(self, text: str, lang: str):
        return fe.split_text(text, lang, self.settings["max_phonemes_per_piece"])

    def synthesize(self, text: str, lang: str = "hi", voice: str = "charvi", seed: int | None = None,
                   gap: float = 0.15) -> np.ndarray:
        if lang not in fe.LANGS:
            raise ValueError(f"unknown language {lang} (one of {', '.join(fe.LANGS)})")
        if voice not in self.voices:
            raise ValueError(f"unknown voice {voice} (one of {', '.join(self.voices)})")
        if not text or not text.strip():
            raise ValueError("empty text")
        silence = np.zeros(int(gap * SR), np.float32)
        segs: list[np.ndarray] = []
        for piece in self.split(text, lang):
            segs += ([silence] if segs else []) + [self.synth_sentence(piece, lang, voice, seed)]
        if not segs:
            raise ValueError("nothing speakable in this text")
        return np.clip(np.concatenate(segs), -1.0, 1.0)
