"""Contact sheets: one image holding several timestamped frames.

A vision model reasons better over a filmstrip than over a dozen separate images, and it costs a
fraction of the tokens. Tiles are timestamp-burned so the model can answer questions about *when*
something happened, not just what.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

from ..device.frames import Frame


def _to_rgb(frame: Frame) -> Image.Image:
    pixels = frame.pixels
    if pixels.ndim == 2:
        return Image.fromarray(pixels).convert("RGB")
    if pixels.shape[2] == 4:
        return Image.fromarray(pixels[..., :3]).convert("RGB")
    return Image.fromarray(pixels).convert("RGB")


def build_contact_sheet(
    frames: list[Frame],
    columns: int = 4,
    tile_width: int = 320,
    label: bool = True,
    background: tuple[int, int, int] = (24, 24, 24),
) -> Image.Image:
    if not frames:
        raise ValueError("contact sheet needs at least one frame")
    if columns < 1:
        raise ValueError("columns must be >= 1")

    tile_height = max(1, int(round(tile_width * frames[0].height / float(frames[0].width))))
    rows = int(math.ceil(len(frames) / float(columns)))

    sheet = Image.new("RGB", (columns * tile_width, rows * tile_height), background)
    draw = ImageDraw.Draw(sheet)

    for index, frame in enumerate(frames):
        tile = _to_rgb(frame).resize((tile_width, tile_height), Image.LANCZOS)
        x = (index % columns) * tile_width
        y = (index // columns) * tile_height
        sheet.paste(tile, (x, y))

        if label:
            text = f"#{frame.index}  {frame.timestamp_us / 1000.0:.0f}ms"
            text_box = draw.textbbox((0, 0), text)
            width = text_box[2] - text_box[0] + 6
            height = text_box[3] - text_box[1] + 4
            draw.rectangle([x, y, x + width, y + height], fill=(0, 0, 0))
            draw.text((x + 3, y + 1), text, fill=(255, 230, 120))

    return sheet


def save_contact_sheet(
    frames: list[Frame],
    path: str | Path,
    columns: int = 4,
    tile_width: int = 320,
    label: bool = True,
) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    build_contact_sheet(frames, columns=columns, tile_width=tile_width, label=label).save(target)
    return target


def sample_evenly(frames: list[Frame], count: int) -> list[Frame]:
    """Pick at most `count` frames, spread across the list, always including first and last."""
    if count <= 0 or not frames:
        return []
    if len(frames) <= count:
        return list(frames)
    if count == 1:
        return [frames[len(frames) // 2]]

    step = (len(frames) - 1) / float(count - 1)
    return [frames[int(round(i * step))] for i in range(count)]
