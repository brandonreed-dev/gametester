"""The bench corpus (FR-9.5): recorded episodes, no emulator.

A corpus is a directory with `corpus.json` and the frames it names:

    {"hit_radius_px": 24,
     "items": [
       {"id": "menu_play", "frame": "frames/menu_play.npy", "intent": "tap play",
        "target": [0.5, 0.82], "box": [0.35, 0.75, 0.65, 0.9], "action": "tap"}
     ]}

Frames are `.npy` (what `testerd capture` writes) or images PIL can read. Labels are normalised
`[0,1]` coordinates, so a corpus is independent of the capture resolution.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from ..device.frames import Frame

CORPUS_FILE = "corpus.json"
ACTIONS = ("tap", "hold", "swipe", "none")
SUFFIXES = (".npy", ".png", ".jpg", ".jpeg", ".bmp")


class CorpusError(ValueError):
    """The corpus is invalid; the message names the item and the field."""


@dataclass(frozen=True)
class BenchItem:
    id: str
    frame_path: Path
    intent: str
    target: tuple[float, float]
    action: str = "tap"
    box: tuple[float, float, float, float] | None = None
    hit_radius_px: float = 24.0


def _point(value, where: str) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise CorpusError(f"{where}: expected [x, y]")
    x, y = float(value[0]), float(value[1])
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        raise CorpusError(f"{where}: coordinates must be normalised to [0, 1]")
    return x, y


def _box(value, where: str) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise CorpusError(f"{where}: expected [x0, y0, x1, y1]")
    x0, y0, x1, y1 = (float(component) for component in value)
    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
        raise CorpusError(f"{where}: box must satisfy 0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1")
    return x0, y0, x1, y1


def load_frame(path: Path) -> Frame:
    if not path.exists():
        raise CorpusError(f"frame not found: {path}")

    if path.suffix.lower() == ".npy":
        pixels = np.load(path)
    elif path.suffix.lower() in SUFFIXES:
        pixels = np.asarray(Image.open(path).convert("RGB"))
    else:
        raise CorpusError(f"unsupported frame type: {path.suffix}")

    pixels = np.asarray(pixels)
    if pixels.ndim == 2:
        pixels = np.stack([pixels] * 3, axis=-1)
    if pixels.ndim != 3 or pixels.shape[2] not in (1, 3, 4):
        raise CorpusError(f"{path}: expected an HxWxC image, got shape {pixels.shape}")
    if pixels.shape[2] == 1:
        pixels = np.repeat(pixels, 3, axis=2)

    height, width = pixels.shape[:2]
    return Frame(
        index=0,
        seq=0,
        timestamp_us=0,
        width=width,
        height=height,
        channels=pixels.shape[2],
        pixels=pixels.astype(np.uint8),
        received_monotonic=0.0,
    )


class Corpus:
    def __init__(self, root: Path, items: list[BenchItem], hit_radius_px: float = 24.0) -> None:
        self.root = root
        self.items = items
        self.hit_radius_px = float(hit_radius_px)

    def __len__(self) -> int:
        return len(self.items)

    @classmethod
    def from_dir(cls, path: str | Path) -> "Corpus":
        root = Path(path)
        manifest = root / CORPUS_FILE
        if not manifest.exists():
            raise CorpusError(f"{manifest} not found")
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise CorpusError(f"{manifest}: invalid JSON: {exc}") from exc

        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise CorpusError(f"{manifest}: expected a mapping with an 'items' list")

        default_radius = float(data.get("hit_radius_px", 24.0))
        items: list[BenchItem] = []
        seen: set[str] = set()
        for index, entry in enumerate(data["items"]):
            where = f"items[{index}]"
            if not isinstance(entry, dict):
                raise CorpusError(f"{where}: expected a mapping")
            item_id = entry.get("id")
            if not isinstance(item_id, str) or not item_id.strip():
                raise CorpusError(f"{where}.id: required non-empty string")
            if item_id in seen:
                raise CorpusError(f"{where}.id: duplicate id {item_id!r}")
            seen.add(item_id)

            frame_name = entry.get("frame")
            if not isinstance(frame_name, str) or not frame_name.strip():
                raise CorpusError(f"{where}.frame: required path")
            intent = entry.get("intent")
            if not isinstance(intent, str) or not intent.strip():
                raise CorpusError(f"{where}.intent: required non-empty string")
            if "target" not in entry:
                raise CorpusError(f"{where}.target: required [x, y]")

            action = entry.get("action", "tap")
            if action not in ACTIONS:
                raise CorpusError(f"{where}.action: expected one of {list(ACTIONS)}")

            items.append(
                BenchItem(
                    id=item_id,
                    frame_path=root / frame_name,
                    intent=intent,
                    target=_point(entry["target"], f"{where}.target"),
                    action=action,
                    box=_box(entry["box"], f"{where}.box") if "box" in entry else None,
                    hit_radius_px=float(entry.get("hit_radius_px", default_radius)),
                )
            )

        if not items:
            raise CorpusError(f"{manifest}: no items")
        return cls(root, items, default_radius)
