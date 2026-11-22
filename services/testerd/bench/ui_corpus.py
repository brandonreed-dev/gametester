"""A labelled UI corpus that looks like a game, not like a calibration slide (ADR-038).

The nine frames the grounding bench has used so far are a black canvas with one white square. A model
that scores 78 % on those has demonstrated it can find a rectangle; nothing about text, small targets,
distractors or occlusion. This module renders screens with real UI structure — panels, labelled
buttons, icons, health bars, a minimap ring, dialog boxes, thumb occlusion — and emits labels in the
same schemas the benches already load:

* `corpus.json` — grounding (`target`/`box` normalised, `intent`, `action`, `hit_radius_px`);
* `ocr/corpus.json` — OCR (`{id, image, lines}`), with crops cut around the text that was drawn;
* `manifest.json` — everything else (state, difficulty, widgets, visible text), for auditing and for the
  per-difficulty report.

`--from-dir` imports real screenshots through the same labels file, so real frames are a drop-in.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .corpus import CORPUS_FILE, Corpus, CorpusError, _box, _point
from .ocr import OcrCorpus

WIDTH, HEIGHT = 1080, 1920
HIT_RADIUS_PX = 24.0
FONT_CANDIDATES = (
    r"C:\Windows\Fonts\arial.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
)

STATES = ("menu", "hud", "shop", "pause", "dialog")
DIFFICULTIES = ("easy", "medium", "hard")


@dataclass
class Widget:
    id: str
    kind: str
    box: tuple[int, int, int, int]
    text: str = ""
    targetable: bool = False
    note: str = ""

    @property
    def center(self) -> tuple[float, float]:
        x0, y0, x1, y1 = self.box
        return (x0 + x1) / 2.0, (y0 + y1) / 2.0

    @property
    def size(self) -> tuple[int, int]:
        x0, y0, x1, y1 = self.box
        return x1 - x0, y1 - y0


@dataclass
class Screen:
    id: str
    state: str
    difficulty: str
    intent: str
    action: str
    width: int
    height: int
    target_id: str
    widgets: list[Widget] = field(default_factory=list)
    text_blocks: list[tuple[tuple[int, int, int, int], list[str]]] = field(default_factory=list)
    occluders: list[tuple[int, int, int, int]] = field(default_factory=list)
    occluded: bool = False

    def target(self) -> Widget:
        for widget in self.widgets:
            if widget.id == self.target_id:
                return widget
        raise CorpusError(f"{self.id}: target widget {self.target_id!r} is not on the screen")


def _font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES:
        path = Path(candidate)
        if path.exists():
            try:
                return ImageFont.truetype(str(path), size=size, index=0)
            except OSError:
                continue
    return ImageFont.load_default(size=size)


def _background(rng: np.random.Generator, tint: tuple[int, int, int]) -> Image.Image:
    ramp = np.linspace(0.75, 1.15, HEIGHT)[:, None, None]
    base = np.array(tint, dtype=np.float32)[None, None, :] * ramp
    base = np.repeat(base, WIDTH, axis=1)
    base += rng.normal(0.0, 2.0, base.shape)
    return Image.fromarray(np.clip(base, 0, 255).astype(np.uint8))


def _rounded(draw: ImageDraw.ImageDraw, box, radius: int, fill, outline=None, width: int = 3) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def _button(draw, box, text: str, size: int, style: dict) -> None:
    _rounded(draw, box, style.get("radius", 18), style["fill"], style["outline"], 3)
    x0, y0, x1, y1 = box
    draw.text(
        ((x0 + x1) / 2, (y0 + y1) / 2), text, font=_font(size), fill=style["text"], anchor="mm"
    )


def _label(draw, position, text: str, size: int, colour=(236, 236, 236)) -> None:
    draw.text(position, text, font=_font(size), fill=colour)


def _ring(draw, center, radius: int, colour, width: int = 4) -> None:
    x, y = center
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline=colour, width=width)


def _bar(draw, box, fraction: float, colour) -> None:
    _rounded(draw, box, 8, (28, 30, 36), (90, 96, 108), 2)
    x0, y0, x1, y1 = box
    inner = (x0 + 4, y0 + 4, x0 + 4 + (x1 - x0 - 8) * max(0.0, min(1.0, fraction)), y1 - 4)
    if inner[2] > inner[0]:
        _rounded(draw, inner, 6, colour)


def _thumb(image: Image.Image, box, colour=(52, 46, 44)) -> None:
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    x0, y0, x1, y1 = box
    draw.ellipse(box, fill=(*colour, 235))
    draw.ellipse((x0 + 22, y0 + 12, x1 - 22, y0 + 46), fill=(70, 62, 58, 200))
    composited = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")
    image.paste(composited)


PALETTE = {
    "text": (240, 242, 246),
    "muted": (168, 174, 186),
    "primary": (58, 120, 220),
    "primary_edge": (128, 176, 244),
    "secondary": (54, 58, 70),
    "secondary_edge": (104, 110, 126),
    "disabled": (38, 40, 46),
    "disabled_text": (112, 116, 124),
    "panel": (34, 37, 46),
    "panel_edge": (82, 88, 102),
    "accent": (242, 172, 62),
}

PRIMARY = {"fill": PALETTE["primary"], "outline": PALETTE["primary_edge"], "text": PALETTE["text"]}
SECONDARY = {"fill": PALETTE["secondary"], "outline": PALETTE["secondary_edge"], "text": PALETTE["text"]}
DISABLED = {"fill": PALETTE["disabled"], "outline": (60, 64, 72), "text": PALETTE["disabled_text"]}


def _off(box, dx: int, dy: int):
    x0, y0, x1, y1 = box
    return (x0 + dx, y0 + dy, x1 + dx, y1 + dy)



def _menu(difficulty: str, dx: int, dy: int, seed: int) -> tuple[Image.Image, Screen]:
    rng = np.random.default_rng(seed)
    image = _background(rng, (20, 24, 34))
    draw = ImageDraw.Draw(image)
    title_y = 300 + dy
    draw.text((WIDTH / 2 + dx, title_y), "GAME TESTER", font=_font(78), fill=PALETTE["text"], anchor="mm")
    _label(draw, (WIDTH / 2 + dx - 24, title_y + 66), "v1.0", 26, PALETTE["muted"])
    ring_center = (930 + dx, 240 + dy)
    _ring(draw, ring_center, 92, PALETTE["accent"], 5)
    _ring(draw, ring_center, 48, (92, 98, 110), 3)

    play = _off((140, 820, 940, 980), dx, dy)
    settings = _off((140, 1020, 940, 1140), dx, dy)
    quit_box = _off((300, 1180, 780, 1256), dx, dy)
    _button(draw, play, "PLAY", 48, PRIMARY)
    _button(draw, settings, "SETTINGS", 40, SECONDARY)
    _button(draw, quit_box, "QUIT", 32, SECONDARY)
    occluded = difficulty == "hard"
    occluder = (300 + dx, 1250 + dy, 700 + dx, 1470 + dy) if occluded else None
    if occluder is not None:
        _thumb(image, occluder)

    widgets = [
        Widget("title", "label", (180, title_y - 60, 900, title_y + 80), "GAME TESTER"),
        Widget(
            "minimap_ring",
            "ring",
            (ring_center[0] - 92, ring_center[1] - 92, ring_center[0] + 92, ring_center[1] + 92),
            note="decorative ring; not a control",
        ),
        Widget("play", "button", play, "PLAY", targetable=True),
        Widget("settings", "button", settings, "SETTINGS", targetable=True),
        Widget("quit", "button", quit_box, "QUIT", targetable=True),
    ]
    target = {"easy": "play", "medium": "settings", "hard": "quit"}[difficulty]
    intent = {"easy": "tap PLAY", "medium": "tap SETTINGS", "hard": "tap QUIT"}[difficulty]
    screen = Screen(
        id=f"menu-{difficulty}", state="menu", difficulty=difficulty, intent=intent, action="tap",
        width=WIDTH, height=HEIGHT, target_id=target, widgets=widgets,
        occluders=[occluder] if occluder is not None else [], occluded=occluded,
        text_blocks=[
            ((180, title_y - 60, 900, title_y + 60), ["GAME TESTER"]),
            ((300, 800, 980, 1280), ["PLAY", "SETTINGS", "QUIT"]),
        ],
    )
    return image, screen


def _hud(difficulty: str, dx: int, dy: int, seed: int) -> tuple[Image.Image, Screen]:
    rng = np.random.default_rng(seed)
    image = _background(rng, (18, 28, 22))
    draw = ImageDraw.Draw(image)
    counters = ["HEALTH 87", "AMMO 24", "SCORE 1250"]
    for index, line in enumerate(counters):
        _label(draw, (60 + dx, 70 + dy + index * 54), line, 34)
    _bar(draw, (60 + dx, 250 + dy, 460 + dx, 292 + dy), 0.87, (86, 200, 120))
    ring_center = (930 + dx, 200 + dy)
    _ring(draw, ring_center, 112, (120, 128, 142), 4)
    _ring(draw, ring_center, 58, (86, 92, 104), 3)

    ability = _off((700, 1560, 1010, 1720), dx, dy)
    pause = _off((850, 70, 914, 134), dx, dy)
    _button(draw, ability, "ABILITY", 44, PRIMARY)
    _button(draw, pause, "II", 28, SECONDARY)
    continue_y = 1420 + dy
    draw.text((WIDTH / 2 + dx, continue_y), "TAP TO CONTINUE", font=_font(30), fill=PALETTE["text"], anchor="mm")
    continue_box = (330 + dx, continue_y - 40, 750 + dx, continue_y + 40)
    occluded = difficulty == "hard"
    occluder = (740 + dx, 1540 + dy, 1060 + dx, 1780 + dy) if occluded else None
    if occluder is not None:
        _thumb(image, occluder)

    widgets = [
        Widget("counters", "label", (60 + dx, 60 + dy, 460 + dx, 240 + dy), "\n".join(counters)),
        Widget("health_bar", "bar", (60 + dx, 250 + dy, 460 + dx, 292 + dy)),
        Widget(
            "minimap_ring", "ring",
            (ring_center[0] - 112, ring_center[1] - 112, ring_center[0] + 112, ring_center[1] + 112),
            note="minimap; not a control",
        ),
        Widget("ability", "button", ability, "ABILITY", targetable=True),
        Widget("pause", "icon_button", pause, "II", targetable=True),
        Widget("continue", "label", continue_box, "TAP TO CONTINUE", targetable=True),
    ]
    target = {"easy": "ability", "medium": "pause", "hard": "continue"}[difficulty]
    intent = {
        "easy": "tap ABILITY",
        "medium": "tap the pause button",
        "hard": "tap TAP TO CONTINUE",
    }[difficulty]
    screen = Screen(
        id=f"hud-{difficulty}", state="hud", difficulty=difficulty, intent=intent, action="tap",
        width=WIDTH, height=HEIGHT, target_id=target, widgets=widgets, occluded=occluded,
        occluders=[occluder] if occluder is not None else [],
        text_blocks=[
            ((60 + dx, 60 + dy, 460 + dx, 240 + dy), counters),
            (continue_box, ["TAP TO CONTINUE"]),
        ],
    )
    return image, screen



SHOP_ITEMS = (
    ("Health Potion", 50),
    ("Iron Shield", 120),
    ("Short Sword", 200),
    ("Map Fragment", 80),
    ("Travel Boots", 150),
    ("Lantern", 60),
)


def _shop(difficulty: str, dx: int, dy: int, seed: int) -> tuple[Image.Image, Screen]:
    rng = np.random.default_rng(seed)
    image = _background(rng, (28, 24, 18))
    draw = ImageDraw.Draw(image)
    _label(draw, (60 + dx, 90 + dy), "ITEM SHOP", 56)
    _label(draw, (700 + dx, 104 + dy), "GOLD 1250", 36, PALETTE["accent"])

    widgets = [
        Widget("header", "label", (60 + dx, 60 + dy, 500 + dx, 170 + dy), "ITEM SHOP"),
        Widget("gold", "label", (700 + dx, 80 + dy, 1020 + dx, 160 + dy), "GOLD 1250"),
    ]
    for index, (name, price) in enumerate(SHOP_ITEMS):
        column, row = index % 3, index // 3
        x = (60 + column * 340) + dx
        y = (420 + row * 480) + dy
        card = (x, y, x + 280, y + 420)
        _rounded(draw, card, 22, PALETTE["panel"], PALETTE["panel_edge"], 3)
        _rounded(draw, (x + 70, y + 40, x + 210, y + 180), 16, (46, 50, 60), (96, 102, 116), 2)
        _label(draw, (x + 24, y + 200), name, 30)
        _label(draw, (x + 24, y + 250), f"{price} GOLD", 26, PALETTE["accent"])
        buy = (x + 30, y + 330, x + 250, y + 386)
        style = DISABLED if index == 4 else (SECONDARY if index == 5 else PRIMARY)
        _button(draw, buy, "BUY", 26, style)
        widgets.append(Widget(f"card{index}", "card", card, name, note=f"{price} gold"))
        widgets.append(
            Widget(
                f"buy{index}", "button", buy, "BUY",
                targetable=index != 4,
                note="disabled" if index == 4 else "",
            )
        )

    target = {"easy": "buy0", "medium": "buy2", "hard": "buy5"}[difficulty]
    intent = {
        "easy": "buy the health potion",
        "medium": "buy the short sword",
        "hard": "buy the lantern",
    }[difficulty]
    occluded = difficulty == "hard"
    occluder = (720 + dx, 1300 + dy, 1010 + dx, 1520 + dy) if occluded else None
    if occluded:
        _rounded(draw, (700 + dx, 850 + dy, 1040 + dx, 940 + dy), 14, PALETTE["accent"], (255, 208, 128), 2)
        draw.text((870 + dx, 895 + dy), "50% OFF", font=_font(34), fill=(28, 22, 12), anchor="mm")
    if occluder is not None:
        _thumb(image, occluder)
    first_x, first_y = 60 + dx, 420 + dy
    screen = Screen(
        id=f"shop-{difficulty}", state="shop", difficulty=difficulty, intent=intent, action="tap",
        width=WIDTH, height=HEIGHT, target_id=target, widgets=widgets, occluded=occluded,
        occluders=[occluder] if occluder is not None else [],
        text_blocks=[
            ((60 + dx, 60 + dy, 500 + dx, 170 + dy), ["ITEM SHOP"]),
            (
                (first_x + 20, first_y + 190, first_x + 270, first_y + 290),
                ["Health Potion", "50 GOLD"],
            ),
        ],
    )
    return image, screen



def _pause(difficulty: str, dx: int, dy: int, seed: int) -> tuple[Image.Image, Screen]:
    rng = np.random.default_rng(seed)
    image = _background(rng, (18, 24, 30)).convert("RGB")
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(("HEALTH 62", "AMMO 08")):
        _label(draw, (60 + dx, 70 + dy + index * 54), line, 34, (120, 128, 140))
    _ring(draw, (930 + dx, 200 + dy), 112, (90, 96, 108), 4)

    overlay = Image.new("RGBA", image.size, (10, 12, 16, 190))
    image.paste(Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB"))
    draw = ImageDraw.Draw(image)

    panel = _off((140, 620, 940, 1500), dx, dy)
    _rounded(draw, panel, 26, PALETTE["panel"], PALETTE["panel_edge"], 4)
    title_y = 720 + dy
    draw.text((WIDTH / 2 + dx, title_y), "PAUSED", font=_font(64), fill=PALETTE["text"], anchor="mm")
    resume = _off((240, 880, 840, 1020), dx, dy)
    restart = _off((240, 1060, 840, 1160), dx, dy)
    quit_box = _off((340, 1200, 740, 1276), dx, dy)
    _button(draw, resume, "RESUME", 48, PRIMARY)
    _button(draw, restart, "RESTART", 40, SECONDARY)
    _button(draw, quit_box, "QUIT", 32, SECONDARY)
    occluded = difficulty == "hard"
    occluder = (520 + dx, 900 + dy, 880 + dx, 1160 + dy) if occluded else None
    if occluder is not None:
        _thumb(image, occluder)

    widgets = [
        Widget("panel", "panel", panel),
        Widget("title", "label", (300 + dx, title_y - 60, 780 + dx, title_y + 60), "PAUSED"),
        Widget("resume", "button", resume, "RESUME", targetable=True),
        Widget("restart", "button", restart, "RESTART", targetable=True),
        Widget("quit", "button", quit_box, "QUIT", targetable=True),
    ]
    target = {"easy": "resume", "medium": "restart", "hard": "quit"}[difficulty]
    intent = {
        "easy": "resume the game",
        "medium": "restart the level",
        "hard": "quit to the menu",
    }[difficulty]
    screen = Screen(
        id=f"pause-{difficulty}", state="pause", difficulty=difficulty, intent=intent, action="tap",
        width=WIDTH, height=HEIGHT, target_id=target, widgets=widgets, occluded=occluded,
        occluders=[occluder] if occluder is not None else [],
        text_blocks=[
            ((300 + dx, title_y - 60, 780 + dx, title_y + 60), ["PAUSED"]),
            ((240 + dx, 860 + dy, 880 + dx, 1300 + dy), ["RESUME", "RESTART", "QUIT"]),
        ],
    )
    return image, screen



def _dialog(difficulty: str, dx: int, dy: int, seed: int) -> tuple[Image.Image, Screen]:
    rng = np.random.default_rng(seed)
    image = _background(rng, (20, 20, 30))
    draw = ImageDraw.Draw(image)
    panel = _off((60, 1180, 1020, 1780), dx, dy)
    _rounded(draw, panel, 24, PALETTE["panel"], PALETTE["panel_edge"], 3)
    portrait = (200 + dx, 1320 + dy)
    draw.ellipse(
        (portrait[0] - 90, portrait[1] - 90, portrait[0] + 90, portrait[1] + 90),
        fill=(58, 62, 74), outline=(120, 128, 144), width=3,
    )
    _label(draw, (330 + dx, 1230 + dy), "ELDER", 34, PALETTE["accent"])
    lines = ["The bridge is out. We can", "cross at the ford."]
    for index, line in enumerate(lines):
        _label(draw, (330 + dx, 1300 + dy + index * 52), line, 30)
    reply_a = _off((330, 1560, 660, 1660), dx, dy)
    reply_b = _off((690, 1560, 1020, 1660), dx, dy)
    _button(draw, reply_a, "CROSS THE FORD", 26, PRIMARY)
    _button(draw, reply_b, "GO BACK", 26, SECONDARY)
    skip_box = _off((870, 1195, 990, 1255), dx, dy)
    draw.text((930 + dx, 1225 + dy), "SKIP", font=_font(26), fill=PALETTE["muted"], anchor="mm")

    widgets = [
        Widget("panel", "panel", panel),
        Widget("speaker", "label", (330 + dx, 1200 + dy, 600 + dx, 1270 + dy), "ELDER"),
        Widget("dialog", "label", (330 + dx, 1290 + dy, 1000 + dx, 1420 + dy), " ".join(lines)),
        Widget("reply_a", "button", reply_a, "CROSS THE FORD", targetable=True),
        Widget("reply_b", "button", reply_b, "GO BACK", targetable=True),
        Widget("skip", "label", skip_box, "SKIP", targetable=True),
    ]
    target = {"easy": "reply_a", "medium": "reply_b", "hard": "skip"}[difficulty]
    intent = {
        "easy": "choose the first reply",
        "medium": "choose the second reply",
        "hard": "tap SKIP",
    }[difficulty]
    occluded = difficulty == "hard"
    occluder = (70 + dx, 1480 + dy, 380 + dx, 1740 + dy) if occluded else None
    if occluder is not None:
        _thumb(image, occluder)
    screen = Screen(
        id=f"dialog-{difficulty}", state="dialog", difficulty=difficulty, intent=intent, action="tap",
        width=WIDTH, height=HEIGHT, target_id=target, widgets=widgets, occluded=occluded,
        occluders=[occluder] if occluder is not None else [],
        text_blocks=[
            ((320 + dx, 1215 + dy, 1010 + dx, 1420 + dy), ["SKIP", "ELDER", *lines]),
            ((320 + dx, 1540 + dy, 1020 + dx, 1680 + dy), ["CROSS THE FORD", "GO BACK"]),
        ],
    )
    return image, screen


BUILDERS = {
    "menu": _menu,
    "hud": _hud,
    "shop": _shop,
    "pause": _pause,
    "dialog": _dialog,
}


def build_screen(state: str, difficulty: str, variant: int = 0, seed: int = 7):
    if state not in BUILDERS:
        raise CorpusError(f"unknown state {state!r}; expected one of {list(BUILDERS)}")
    if difficulty not in DIFFICULTIES:
        raise CorpusError(f"unknown difficulty {difficulty!r}; expected one of {list(DIFFICULTIES)}")
    dx = (variant % 3) * 12
    dy = (variant % 4) * 10
    return BUILDERS[state](difficulty, dx, dy, seed + variant)



def plan_screens(count: int) -> list[tuple[str, str, int]]:
    """Balanced plan: every state gets easy/medium/hard before any variant repeats."""
    if count < 1:
        raise CorpusError("screens must be at least 1")
    base = [(state, difficulty) for state in STATES for difficulty in DIFFICULTIES]
    plan = []
    while len(plan) < count:
        state, difficulty = base[len(plan) % len(base)]
        plan.append((state, difficulty, len(plan) // len(base)))
    return plan


def _normalised(box, width: int, height: int) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = box
    return (x0 / width, y0 / height, x1 / width, y1 / height)


def _check_target(screen: Screen) -> None:
    widget = screen.target()
    if not widget.targetable:
        raise CorpusError(f"{screen.id}: target {widget.id!r} is not marked targetable")
    x0, y0, x1, y1 = widget.box
    if not (0 <= x0 < x1 <= screen.width and 0 <= y0 < y1 <= screen.height):
        raise CorpusError(f"{screen.id}: target box {widget.box} leaves the frame")
    cx, cy = widget.center
    if not (x0 < cx < x1 and y0 < cy < y1):
        raise CorpusError(f"{screen.id}: target centre is outside its own box")
    for occluder in screen.occluders:
        ox0, oy0, ox1, oy1 = occluder
        if ox0 <= cx <= ox1 and oy0 <= cy <= oy1:
            raise CorpusError(f"{screen.id}: target centre is hidden under an occluder {occluder}")


def generate(root: str | Path, *, seed: int = 7, screens: int = 15) -> dict:
    """Write a labelled UI corpus under `root`; returns a summary."""
    folder = Path(root)
    (folder / "frames").mkdir(parents=True, exist_ok=True)
    (folder / "frames_png").mkdir(parents=True, exist_ok=True)
    (folder / "ocr" / "frames").mkdir(parents=True, exist_ok=True)

    items, ocr_items, manifest = [], [], []
    for index, (state, difficulty, variant) in enumerate(plan_screens(screens)):
        image, screen = build_screen(state, difficulty, variant, seed)
        _check_target(screen)
        screen_id = screen.id if variant == 0 else f"{screen.id}-v{variant}"

        array = np.asarray(image, dtype=np.uint8)
        np.save(folder / "frames" / f"{screen_id}.npy", array)
        image.save(folder / "frames_png" / f"{screen_id}.png")

        widget = screen.target()
        cx, cy = widget.center
        items.append(
            {
                "id": screen_id,
                "frame": f"frames/{screen_id}.npy",
                "intent": screen.intent,
                "target": [round(cx / screen.width, 6), round(cy / screen.height, 6)],
                "action": screen.action,
                "box": [round(value, 6) for value in _normalised(widget.box, screen.width, screen.height)],
                "hit_radius_px": HIT_RADIUS_PX,
            }
        )

        for crop_index, (box, lines) in enumerate(screen.text_blocks):
            x0, y0, x1, y1 = box
            if not (0 <= x0 < x1 <= screen.width and 0 <= y0 < y1 <= screen.height):
                raise CorpusError(f"{screen_id}: text block {crop_index} leaves the frame")
            relative = f"frames/{screen_id}-{crop_index}.png"
            image.crop(box).save(folder / "ocr" / relative)
            ocr_items.append({"id": f"{screen_id}-{crop_index}", "image": relative, "lines": list(lines)})

        manifest.append(
            {
                "id": screen_id,
                "state": state,
                "difficulty": difficulty,
                "variant": variant,
                "intent": screen.intent,
                "action": screen.action,
                "occluded": screen.occluded,
                "target": {
                    "widget": widget.id,
                    "box": list(widget.box),
                    "text": widget.text,
                    "size": list(widget.size),
                },
                "widgets": [
                    {
                        "id": w.id, "kind": w.kind, "box": list(w.box), "text": w.text,
                        "targetable": w.targetable, "note": w.note,
                    }
                    for w in screen.widgets
                ],
                "text_blocks": [{"box": list(box), "lines": list(lines)} for box, lines in screen.text_blocks],
            }
        )

    (folder / CORPUS_FILE).write_text(
        json.dumps({"version": 2, "hit_radius_px": HIT_RADIUS_PX, "items": items}, indent=2),
        encoding="utf-8",
    )
    (folder / "ocr" / "corpus.json").write_text(
        json.dumps({"version": 1, "items": ocr_items}, indent=2), encoding="utf-8"
    )
    (folder / "manifest.json").write_text(
        json.dumps({"version": 1, "seed": seed, "screens": manifest}, indent=2), encoding="utf-8"
    )

    corpus = Corpus.from_dir(folder)
    ocr = OcrCorpus.from_dir(folder / "ocr")
    return {
        "root": str(folder),
        "screens": len(corpus),
        "ocr_crops": len(ocr.items),
        "states": sorted({entry["state"] for entry in manifest}),
        "difficulties": sorted({entry["difficulty"] for entry in manifest}),
    }



def import_screens(source: str | Path, labels: str | Path, root: str | Path) -> dict:
    """Turn real screenshots + a labels file into both corpora, with the same validation."""
    shots = Path(source)
    manifest_path = Path(labels)
    if not shots.is_dir():
        raise CorpusError(f"not a directory: {shots}")
    if not manifest_path.is_file():
        raise CorpusError(f"labels file not found: {manifest_path}")
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CorpusError(f"{manifest_path}: invalid JSON: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("items"), list) or not data["items"]:
        raise CorpusError(f"{manifest_path}: expected a mapping with a non-empty 'items' list")
    default_radius = float(data.get("hit_radius_px", HIT_RADIUS_PX))

    folder = Path(root)
    (folder / "frames").mkdir(parents=True, exist_ok=True)
    (folder / "frames_png").mkdir(parents=True, exist_ok=True)
    (folder / "ocr" / "frames").mkdir(parents=True, exist_ok=True)

    items, ocr_items, manifest = [], [], []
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
        image_name = entry.get("image")
        if not isinstance(image_name, str) or not image_name.strip():
            raise CorpusError(f"{where}.image: required path")
        intent = entry.get("intent")
        if not isinstance(intent, str) or not intent.strip():
            raise CorpusError(f"{where}.intent: required non-empty string")
        target = _point(entry.get("target"), f"{where}.target")
        box = _box(entry["box"], f"{where}.box") if "box" in entry else None

        image_path = shots / image_name
        if not image_path.is_file():
            raise CorpusError(f"{where}.image: not found: {image_path}")
        try:
            image = Image.open(image_path).convert("RGB")
        except OSError as exc:
            raise CorpusError(f"{where}.image: cannot read {image_path}: {exc}") from exc
        width, height = image.size
        if box is not None and not (box[0] <= target[0] <= box[2] and box[1] <= target[1] <= box[3]):
            raise CorpusError(f"{where}: target {list(target)} is outside box {list(box)}")

        np.save(folder / "frames" / f"{item_id}.npy", np.asarray(image, dtype=np.uint8))
        image.save(folder / "frames_png" / f"{item_id}.png")
        item = {
            "id": item_id,
            "frame": f"frames/{item_id}.npy",
            "intent": intent,
            "target": [target[0], target[1]],
            "action": entry.get("action", "tap"),
            "hit_radius_px": float(entry.get("hit_radius_px", default_radius)),
        }
        if box is not None:
            item["box"] = list(box)
        items.append(item)

        crops = entry.get("crops") or []
        if not isinstance(crops, list):
            raise CorpusError(f"{where}.crops: expected a list")
        for crop_index, crop in enumerate(crops):
            if not isinstance(crop, dict):
                raise CorpusError(f"{where}.crops[{crop_index}]: expected a mapping")
            normalised = _box(crop.get("box"), f"{where}.crops[{crop_index}].box")
            lines = crop.get("lines")
            if not isinstance(lines, list) or not lines or not all(isinstance(line, str) and line for line in lines):
                raise CorpusError(f"{where}.crops[{crop_index}].lines: expected non-empty strings")
            x0, y0, x1, y1 = (
                round(normalised[0] * width), round(normalised[1] * height),
                round(normalised[2] * width), round(normalised[3] * height),
            )
            if x1 - x0 < 2 or y1 - y0 < 2:
                raise CorpusError(f"{where}.crops[{crop_index}]: crop is empty after scaling")
            relative = f"frames/{item_id}-{crop_index}.png"
            image.crop((x0, y0, x1, y1)).save(folder / "ocr" / relative)
            ocr_items.append(
                {"id": f"{item_id}-{crop_index}", "image": relative, "lines": list(lines)}
            )

        manifest.append({"id": item_id, "image": image_name, "intent": intent, "target": list(target),
                         "box": list(box) if box is not None else None, "crops": len(crops)})

    (folder / CORPUS_FILE).write_text(
        json.dumps({"version": 2, "hit_radius_px": default_radius, "items": items}, indent=2),
        encoding="utf-8",
    )
    (folder / "ocr" / "corpus.json").write_text(
        json.dumps({"version": 1, "items": ocr_items}, indent=2), encoding="utf-8"
    )
    (folder / "manifest.json").write_text(
        json.dumps({"version": 1, "imported": True, "screens": manifest}, indent=2), encoding="utf-8"
    )
    corpus = Corpus.from_dir(folder)
    ocr = OcrCorpus.from_dir(folder / "ocr") if ocr_items else None
    return {
        "root": str(folder),
        "screens": len(corpus),
        "ocr_crops": 0 if ocr is None else len(ocr.items),
        "states": ["imported"],
        "difficulties": ["imported"],
    }

