"""A tiny bench corpus, generated on disk: for tests and `testerd bench --stub`.

Frames are 480×270 with a white square at the labelled target, so a model that answers correctly has
something to look at and a human can verify a hit by eye.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .corpus import Corpus

WIDTH = 480
HEIGHT = 270


def make_corpus(
    root: str | Path,
    targets: list[tuple[float, float]] | None = None,
    *,
    hit_radius_px: float = 24.0,
) -> Corpus:
    root = Path(root)
    frames = root / "frames"
    frames.mkdir(parents=True, exist_ok=True)
    targets = targets or [(0.5, 0.5)] * 4

    items = []
    for index, (tx, ty) in enumerate(targets):
        image = np.full((HEIGHT, WIDTH, 3), 30, dtype=np.uint8)
        px = min(WIDTH - 1, max(0, int(round(tx * WIDTH))))
        py = min(HEIGHT - 1, max(0, int(round(ty * HEIGHT))))
        image[max(0, py - 8) : py + 8, max(0, px - 8) : px + 8] = 255
        name = f"frames/item_{index}.npy"
        np.save(root / name, image)
        items.append(
            {
                "id": f"item_{index}",
                "frame": name,
                "intent": f"tap target {index}",
                "target": [tx, ty],
                "action": "tap",
            }
        )

    (root / "corpus.json").write_text(
        json.dumps({"hit_radius_px": hit_radius_px, "items": items}, indent=2), encoding="utf-8"
    )
    return Corpus.from_dir(root)
