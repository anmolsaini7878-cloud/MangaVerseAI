"""The prosody writer's decoder, one token at a time, with its earlier work kept.

The published ``writer_step`` graph has no memory: for every new token it works
out all earlier tokens again, so a clip twice as long took more than twice the
time (27 Dec 2026, owner's PC: 14-16 s of speech needed 15-17 s to make, longer
than it plays, and the voice went silent in the middle of a page).

The decoder is causal: what it worked out for a token never changes when later
tokens come. So keys and values are kept and only the new token is computed.
Same released weights (``writer.safetensors``), same formula, same result;
``agrees`` compares it with the graph before it is ever used.
"""
from __future__ import annotations

import math

import numpy as np

HEADS, EPS = 6, 1e-5


def _norm(x: np.ndarray, w: np.ndarray, b: np.ndarray) -> np.ndarray:
    y = x - x.mean(-1, keepdims=True)
    return y / np.sqrt((y * y).mean(-1, keepdims=True) + EPS) * w + b


def _softmax(z: np.ndarray) -> np.ndarray:
    p = np.exp(z - z.max(-1, keepdims=True))
    return p / p.sum(-1, keepdims=True)


class CachedDecoder:
    """The released decoder weights; ``start`` begins one sentence."""

    def __init__(self, w: dict) -> None:
        g = {k: v.astype(np.float32) for k, v in w.items() if k.startswith(("dec.", "dec_norm.", "tok.", "start"))}
        self.tok, self.begin = g["tok.weight"], g["start"]
        self.d = self.begin.shape[0]
        self.dh = self.d // HEADS
        self.last = (g["dec_norm.weight"], g["dec_norm.bias"])
        self.layers = []
        n = 0
        while f"dec.layers.{n}.linear1.weight" in g:
            p = f"dec.layers.{n}."
            layer = {f"n{i}": (g[f"{p}norm{i}.weight"], g[f"{p}norm{i}.bias"]) for i in (1, 2, 3)}
            for name, key in (("self", "self_attn"), ("cross", "multihead_attn")):
                q = np.split(g[f"{p}{key}.in_proj_weight"], 3)
                b = np.split(g[f"{p}{key}.in_proj_bias"], 3)
                layer[name] = [*zip(q, b), (g[f"{p}{key}.out_proj.weight"], g[f"{p}{key}.out_proj.bias"])]
            layer["ff"] = [(g[f"{p}linear{i}.weight"], g[f"{p}linear{i}.bias"]) for i in (1, 2)]
            self.layers.append(layer)
            n += 1
        if not self.layers:
            raise ValueError("no decoder layers in the writer weights")

    def start(self, H: np.ndarray) -> "Sentence":
        return Sentence(self, H[0].astype(np.float32))


class Sentence:
    def __init__(self, dec: CachedDecoder, H: np.ndarray) -> None:
        self.m, self.H, self.n, self.room = dec, H, 0, 2 * H.shape[0] + 16
        self.cross, self.kv = [], []
        for layer in dec.layers:
            _q, (kw, kb), (vw, vb), _o = layer["cross"]
            # keys as [heads, dh, T], values as [heads, T, dh]
            k = (H @ kw.T + kb).reshape(-1, HEADS, dec.dh).transpose(1, 2, 0)
            v = (H @ vw.T + vb).reshape(-1, HEADS, dec.dh).transpose(1, 0, 2)
            self.cross.append((np.ascontiguousarray(k), np.ascontiguousarray(v)))
            self.kv.append([np.zeros((HEADS, self.room, dec.dh), np.float32) for _ in range(2)])

    def _attend(self, x: np.ndarray, weights: list, k: np.ndarray, v: np.ndarray) -> np.ndarray:
        (qw, qb), _k, _v, (ow, ob) = weights
        q = (qw @ x + qb).reshape(HEADS, 1, self.m.dh)
        a = _softmax(q @ k / math.sqrt(self.m.dh))
        return ow @ (a @ v).reshape(-1) + ob

    def step(self, token: int, source: int, before: np.ndarray | None) -> np.ndarray:
        """Hidden state of the next token. ``source``: its place in the text;
        ``before``: sum of the code vectors written for the token before it."""
        m, t = self.m, self.n
        if t == self.room:
            self.room *= 2
            for pair in self.kv:
                for i, a in enumerate(pair):
                    pair[i] = np.concatenate([a, np.zeros_like(a)], axis=1)
        x = self.H[source] + m.tok[token] + (m.begin if before is None else before)
        for layer, (ck, cv), pair in zip(m.layers, self.cross, self.kv):
            y = _norm(x, *layer["n1"])
            _q, (kw, kb), (vw, vb), _o = layer["self"]
            pair[0][:, t] = (kw @ y + kb).reshape(HEADS, m.dh)
            pair[1][:, t] = (vw @ y + vb).reshape(HEADS, m.dh)
            x = x + self._attend(y, layer["self"], pair[0][:, :t + 1].transpose(0, 2, 1), pair[1][:, :t + 1])
            x = x + self._attend(_norm(x, *layer["n2"]), layer["cross"], ck, cv)
            (w1, b1), (w2, b2) = layer["ff"]
            x = x + w2 @ np.maximum(w1 @ _norm(x, *layer["n3"]) + b1, 0.0) + b2
        self.n += 1
        return _norm(x, *m.last)


def agrees(dec: CachedDecoder, graph, code_emb: list, tolerance: float = 2e-3) -> bool:
    """Both ways on one made-up sentence (no text needed): the same numbers?"""
    rng = np.random.default_rng(7)
    size, n = 9, 12
    H = rng.normal(0, 1, (1, size, dec.d)).astype(np.float32)
    ids = rng.integers(1, dec.tok.shape[0], n)
    where = np.minimum(np.arange(n), size - 1)
    codes = np.stack([rng.integers(0, e.shape[0], n) for e in code_emb], axis=1).astype(np.int64)
    want = graph({"H": H, "enc_pad": np.zeros((1, size), np.bool_), "dec_ids": ids[None].astype(np.int64),
                  "dec_map": where[None].astype(np.int64), "ctx": codes[None], "dec_pad": np.zeros((1, n), np.bool_)})[0][0]
    s, before, worst = dec.start(H), None, 0.0
    for t in range(n):
        worst = max(worst, float(np.abs(s.step(int(ids[t]), int(where[t]), before) - want[t]).max()))
        before = sum(e[codes[t, k]] for k, e in enumerate(code_emb))
    return worst < tolerance
