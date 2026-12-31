"""27 Dec 2026: the voice needed longer to make a long part than it plays, so narration went silent in the middle of a page."""
from tests import _testenv  # noqa: F401  (keeps tests out of real data)

import sys
import unittest

import numpy as np

from backend import mithi_service

VENDOR = str(mithi_service._VENDOR_DIR)  # noqa: SLF001
D = 24


def _weights(seed: int = 1) -> dict:
    r = np.random.default_rng(seed)
    n = lambda *s: r.normal(0, 0.3, s).astype(np.float32)  # noqa: E731
    w = {"tok.weight": n(30, D), "start": n(D), "dec_norm.weight": n(D), "dec_norm.bias": n(D)}
    for i in range(2):
        p = f"dec.layers.{i}."
        for a in ("self_attn", "multihead_attn"):
            w |= {f"{p}{a}.in_proj_weight": n(3 * D, D), f"{p}{a}.in_proj_bias": n(3 * D),
                  f"{p}{a}.out_proj.weight": n(D, D), f"{p}{a}.out_proj.bias": n(D)}
        for k in (1, 2, 3):
            w |= {f"{p}norm{k}.weight": n(D), f"{p}norm{k}.bias": n(D)}
        w |= {f"{p}linear1.weight": n(2 * D, D), f"{p}linear1.bias": n(2 * D), f"{p}linear2.weight": n(D, 2 * D), f"{p}linear2.bias": n(D)}
    return w


def _whole(w: dict, emb: list):
    """The published graph's way: every token worked out again, with a causal mask."""
    def norm(x, p):
        y = x - x.mean(-1, keepdims=True)
        return y / np.sqrt((y * y).mean(-1, keepdims=True) + 1e-5) * w[p + ".weight"] + w[p + ".bias"]

    def attend(x, mem, p, causal):
        q, k, v = (a @ m.T + b for a, m, b in zip((x, mem, mem), np.split(w[p + ".in_proj_weight"], 3), np.split(w[p + ".in_proj_bias"], 3)))
        cut = lambda a: a.reshape(-1, 6, D // 6).transpose(1, 0, 2)  # noqa: E731
        z = cut(q) @ cut(k).transpose(0, 2, 1) / np.sqrt(D // 6)
        if causal:
            z = np.where(np.triu(np.ones(z.shape[1:]), 1) > 0, -1e30, z)
        a = np.exp(z - z.max(-1, keepdims=True))
        a /= a.sum(-1, keepdims=True)
        return (a @ cut(v)).transpose(1, 0, 2).reshape(-1, D) @ w[p + ".out_proj.weight"].T + w[p + ".out_proj.bias"]

    def run(feed):
        H, ids, where, ctx = feed["H"][0], feed["dec_ids"][0], feed["dec_map"][0], feed["ctx"][0]
        e = sum(t[ctx[:, k]] for k, t in enumerate(emb))
        x = H[where] + w["tok.weight"][ids] + np.concatenate([w["start"][None], e[:-1]])
        for i in range(2):
            p = f"dec.layers.{i}."
            y = norm(x, p + "norm1")
            x = x + attend(y, y, p + "self_attn", True)
            x = x + attend(norm(x, p + "norm2"), H, p + "multihead_attn", False)
            x = x + np.maximum(norm(x, p + "norm3") @ w[p + "linear1.weight"].T + w[p + "linear1.bias"], 0) @ w[p + "linear2.weight"].T + w[p + "linear2.bias"]
        return [norm(x, "dec_norm")[None]]
    return run


class WriterCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        if VENDOR not in sys.path:
            sys.path.insert(0, VENDOR)
        from mithi_tts import writer_cache
        self.wc = writer_cache
        self.w = _weights()
        self.emb = [np.random.default_rng(k).normal(0, 0.3, (5 + k, D)).astype(np.float32) for k in range(3)]

    def test_kept_work_gives_the_numbers_of_the_whole_calculation(self) -> None:
        self.assertTrue(self.wc.agrees(self.wc.CachedDecoder(self.w), _whole(self.w, self.emb), self.emb))

    def test_other_weights_are_noticed_so_the_graph_is_used(self) -> None:
        self.assertFalse(self.wc.agrees(self.wc.CachedDecoder(_weights(2)), _whole(self.w, self.emb), self.emb))

    def test_a_sentence_may_grow_past_the_first_room(self) -> None:
        dec = self.wc.CachedDecoder(self.w)
        H = np.random.default_rng(3).normal(0, 1, (1, 2, D)).astype(np.float32)
        s, n = dec.start(H), 50  # room for 20 at first
        ids, codes = np.arange(n) % 30, np.zeros((n, 3), np.int64)
        want = _whole(self.w, self.emb)({"H": H, "dec_ids": ids[None], "dec_map": np.ones((1, n), np.int64), "ctx": codes[None]})[0][0]
        b = sum(e[0] for e in self.emb)
        got = [s.step(int(ids[t]), 1, None if t == 0 else b) for t in range(n)]
        self.assertLess(float(np.abs(np.array(got) - want).max()), 2e-3)

    @unittest.skipUnless(mithi_service.is_installed() and mithi_service.onnx_available(), "the Mithi model is not on this PC")
    def test_the_real_voice_uses_it_and_sounds_the_same(self) -> None:
        engine = mithi_service._load_onnx_engine()  # noqa: SLF001
        self.assertIsNotNone(engine.writer, "the released model must run the fast way")
        text, said, write = "उसने गहरी साँस ली, और सोचा कि अब लौटने का कोई रास्ता नहीं बचा।", [], engine._write_codes  # noqa: SLF001
        # The writing is compared, not the waveform: the decoder adds a new breath of noise every time.
        engine._write_codes = lambda *a: said.append(write(*a)) or said[-1]  # noqa: SLF001
        fast = engine.synthesize(text, "hi", "satvik")
        engine.writer = None
        slow = engine.synthesize(text, "hi", "satvik")
        self.assertEqual(len(fast), len(slow))
        self.assertEqual(said[0][0], said[1][0])
        np.testing.assert_array_equal(said[0][1], said[1][1])


if __name__ == "__main__":
    unittest.main()
