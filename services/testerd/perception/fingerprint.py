"""Perceptual fingerprints for state identity and novelty.

A fingerprint is two cheap signals combined:

* a 64-bit **difference hash** (dHash), robust to small brightness changes;
* a 64-bin **RGB histogram**, robust to layout changes.

The combined distance is 0 for identical frames and approaches 1 for unrelated ones. It is stable
enough to cluster screens without a model and fast enough to run several times per second.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from PIL import Image

HASH_SIZE = 8
HIST_BINS = 4
HIST_TOTAL = HIST_BINS * HIST_BINS * HIST_BINS


def _to_gray(pixels: np.ndarray) -> np.ndarray:
    if pixels.ndim == 2:
        return pixels.astype(np.float32)
    rgb = pixels[..., :3].astype(np.float32)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def _resize(pixels: np.ndarray, width: int, height: int) -> np.ndarray:
    image = Image.fromarray(pixels.astype(np.uint8))
    return np.asarray(image.resize((width, height), Image.BILINEAR), dtype=np.float32)


def _difference_hash(gray: np.ndarray) -> int:
    # 9x8 samples give 8 horizontal comparisons per row, 8 rows => 64 bits.
    small = _resize(gray, HASH_SIZE + 1, HASH_SIZE)
    bits = small[:, 1:] > small[:, :-1]
    value = 0
    for bit in bits.flatten():
        value = (value << 1) | int(bool(bit))
    return value


def _histogram(pixels: np.ndarray) -> np.ndarray:
    rgb = pixels[..., :3] if pixels.ndim == 3 else np.dstack([pixels, pixels, pixels])
    quantised = np.minimum((rgb.astype(np.float32) * HIST_BINS / 256.0).astype(np.int32), HIST_BINS - 1)
    flat = (quantised[..., 0] * HIST_BINS + quantised[..., 1]) * HIST_BINS + quantised[..., 2]
    counts = np.bincount(flat.ravel(), minlength=HIST_TOTAL).astype(np.float32)
    total = float(counts.sum())
    return counts / total if total > 0 else counts


@dataclass(frozen=True)
class Fingerprint:
    hash64: int
    histogram: np.ndarray

    def distance(self, other: "Fingerprint") -> float:
        """0 = same screen, 1 = unrelated."""
        if other is None:
            return 1.0
        hamming = bin(self.hash64 ^ other.hash64).count("1") / 64.0
        histogram = float(np.abs(self.histogram - other.histogram).sum() / 2.0)
        return 0.6 * hamming + 0.4 * histogram

    def as_dict(self) -> dict:
        return {"hash64": format(self.hash64, "016x"), "histogram": [round(float(v), 6) for v in self.histogram]}

    @classmethod
    def from_dict(cls, data: dict) -> "Fingerprint":
        return cls(int(data["hash64"], 16), np.asarray(data["histogram"], dtype=np.float32))


def compute(pixels: np.ndarray) -> Fingerprint:
    gray = _to_gray(pixels)
    return Fingerprint(_difference_hash(gray), _histogram(pixels))
