"""Minimal read-only safetensors loader with bfloat16 support (numpy only).

The released Mithi weight files are bfloat16, which numpy cannot represent and
`safetensors.numpy` refuses to load. bfloat16 is the upper 16 bits of an IEEE
float32, so it converts exactly by shifting into the high half of a float32.
"""
from __future__ import annotations

import json
import struct

import numpy as np

_DTYPES = {
    "F64": np.float64,
    "F32": np.float32,
    "F16": np.float16,
    "I64": np.int64,
    "I32": np.int32,
    "I16": np.int16,
    "I8": np.int8,
    "U64": np.uint64,
    "U32": np.uint32,
    "U16": np.uint16,
    "U8": np.uint8,
    "BOOL": np.bool_,
}


def _decode(raw: bytes, dtype: str, shape):
    if dtype == "BF16":
        bits = np.frombuffer(raw, dtype="<u2").astype(np.uint32) << 16
        return bits.view(np.float32).reshape(shape)
    if dtype not in _DTYPES:
        raise ValueError(f"unsupported safetensors dtype: {dtype}")
    return np.frombuffer(raw, dtype=_DTYPES[dtype]).reshape(shape)


def load_file(path) -> tuple[dict[str, np.ndarray], dict[str, str]]:
    """Return (tensors, metadata) for a `.safetensors` file."""
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) < 8:
        raise ValueError(f"{path} is not a safetensors file")
    header_len = struct.unpack("<Q", data[:8])[0]
    header = json.loads(data[8 : 8 + header_len].decode("utf-8"))
    base = 8 + header_len
    tensors: dict[str, np.ndarray] = {}
    metadata: dict[str, str] = {}
    for name, info in header.items():
        if name == "__metadata__":
            metadata = dict(info or {})
            continue
        start, end = info["data_offsets"]
        tensors[name] = _decode(data[base + start : base + end], info["dtype"], info["shape"])
    return tensors, metadata
