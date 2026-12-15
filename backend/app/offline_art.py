"""Deterministic vector-style illustration renderer used by the offline provider.

This exists so the *pipeline* (prompt building, inspection, scoring,
regeneration, animation, rendering, QA) can be exercised without external AI
services or API keys. It draws genuinely original flat-vector artwork with
Pillow and records what it drew in a PNG text chunk so the offline inspector can
evaluate it honestly.

It is never presented as Gemini output: every asset it produces is tagged with
``provider=offline`` and the dashboard shows a DRY RUN banner.
"""

from __future__ import annotations

import hashlib
import io
import math
import random
from dataclasses import dataclass

from PIL import Image, ImageDraw, ImageFilter, PngImagePlugin

PALETTE = {
    "navy": (31, 52, 70),
    "yellow": (225, 169, 75),
    "cream": (246, 243, 233),
    "teal": (111, 169, 184),
    "charcoal": (43, 43, 43),
    "white": (255, 255, 255),
}

MOTIFS = ("pitch", "dugout", "stadium", "trophy", "tactics_board", "press")


@dataclass
class ArtSpec:
    motif: str
    seed: str
    defect: str | None = None
    caption: str | None = None


def motif_from_text(text: str) -> str:
    lowered = text.lower()
    keywords = {
        "pitch": ("pitch", "formation", "pressing", "build-up", "tactic", "space", "diagram"),
        "tactics_board": ("board", "arrows", "movement", "rotation", "system"),
        "dugout": ("manager", "coach", "dugout", "sideline", "guardiola", "bench"),
        "stadium": ("stadium", "crowd", "fans", "atmosphere", "supporters", "stands"),
        "trophy": ("trophy", "title", "final", "winner", "celebration", "cup"),
        "press": ("press", "conference", "interview", "media", "microphone"),
    }
    for motif, words in keywords.items():
        if any(word in lowered for word in words):
            return motif
    return "stadium"


def _scaled(w: int, h: int, scale: int) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = Image.new("RGB", (w * scale, h * scale), PALETTE["cream"])
    return image, ImageDraw.Draw(image)


def _grain(draw: ImageDraw.ImageDraw, w: int, h: int, rng: random.Random, density: int = 900) -> None:
    for _ in range(density):
        x, y = rng.randrange(w), rng.randrange(h)
        shade = rng.choice([(0, 0, 0, 8), (255, 255, 255, 12)])
        draw.point((x, y), fill=shade)


def _pitch(draw: ImageDraw.ImageDraw, w: int, h: int, rng: random.Random) -> None:
    draw.rectangle([0, 0, w, h], fill=PALETTE["cream"])
    margin = int(w * 0.06)
    pitch_box = [margin, int(h * 0.14), w - margin, int(h * 0.88)]
    draw.rounded_rectangle(pitch_box, radius=int(w * 0.012), fill=(74, 122, 96))
    line = PALETTE["cream"]
    lw = max(3, int(w * 0.0022))
    draw.rectangle(pitch_box, outline=line, width=lw)
    draw.line([(w // 2, pitch_box[1]), (w // 2, pitch_box[3])], fill=line, width=lw)
    cx, cy = w // 2, (pitch_box[1] + pitch_box[3]) // 2
    r = int(h * 0.11)
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], outline=line, width=lw)
    draw.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=line)
    box_w, box_h = int(w * 0.09), int(h * 0.30)
    draw.rectangle([pitch_box[0], cy - box_h // 2, pitch_box[0] + box_w, cy + box_h // 2], outline=line, width=lw)
    draw.rectangle([pitch_box[2] - box_w, cy - box_h // 2, pitch_box[2], cy + box_h // 2], outline=line, width=lw)

    formation = [
        (0.12, 0.30), (0.12, 0.50), (0.12, 0.70),
        (0.30, 0.22), (0.30, 0.50), (0.30, 0.78),
        (0.44, 0.36), (0.44, 0.64), (0.47, 0.50),
    ]
    left, top, right, bottom = pitch_box
    size = int(h * 0.030)
    for index, (fx, fy) in enumerate(formation):
        for team_index, (shirt, shorts) in enumerate(
            [(PALETTE["yellow"], PALETTE["navy"]), (PALETTE["teal"], PALETTE["charcoal"])]
        ):
            x = left + int((right - left) * (fx if team_index == 0 else 1 - fx))
            y = top + int((bottom - top) * (fy if team_index == 0 else 1 - fy))
            jitter = rng.randint(-6, 6)
            _player(draw, x + jitter, y + jitter, size, shirt, shorts)


def _player(draw: ImageDraw.ImageDraw, x: int, y: int, size: int, shirt, shorts) -> None:
    head = size * 0.62
    draw.ellipse([x - head, y - size * 1.9, x + head, y - size * 0.7], fill=(226, 189, 156))
    draw.rounded_rectangle(
        [x - size * 0.72, y - size * 0.75, x + size * 0.72, y + size * 0.55],
        radius=max(4, size // 3),
        fill=shirt,
    )
    draw.rectangle([x - size * 0.62, y + size * 0.55, x + size * 0.62, y + size * 1.05], fill=shorts)
    leg = max(2, size // 7)
    draw.line([(x - size * 0.32, y + size * 1.05), (x - size * 0.42, y + size * 1.75)], fill=PALETTE["charcoal"], width=leg)
    draw.line([(x + size * 0.32, y + size * 1.05), (x + size * 0.42, y + size * 1.75)], fill=PALETTE["charcoal"], width=leg)


def _arrow(draw: ImageDraw.ImageDraw, start: tuple[int, int], end: tuple[int, int], color, width: int) -> None:
    draw.line([start, end], fill=color, width=width)
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    head = max(14, width * 3)
    left = (end[0] - head * math.cos(angle - 0.4), end[1] - head * math.sin(angle - 0.4))
    right = (end[0] - head * math.cos(angle + 0.4), end[1] - head * math.sin(angle + 0.4))
    draw.polygon([end, left, right], fill=color)


def _tactics_board(draw: ImageDraw.ImageDraw, w: int, h: int, rng: random.Random) -> None:
    draw.rectangle([0, 0, w, h], fill=PALETTE["navy"])
    board = [int(w * 0.08), int(h * 0.10), int(w * 0.92), int(h * 0.90)]
    draw.rounded_rectangle(board, radius=int(w * 0.01), fill=(38, 64, 84), outline=PALETTE["teal"], width=4)
    for i in range(1, 4):
        y = board[1] + (board[3] - board[1]) * i // 4
        draw.line([(board[0], y), (board[2], y)], fill=(58, 92, 116), width=2)
    nodes = []
    for i in range(6):
        x = board[0] + int((board[2] - board[0]) * (0.12 + 0.15 * i))
        y = board[1] + int((board[3] - board[1]) * (0.35 + 0.25 * math.sin(i)))
        nodes.append((x, y))
        draw.ellipse([x - 22, y - 22, x + 22, y + 22], fill=PALETTE["yellow"])
        draw.ellipse([x - 10, y - 10, x + 10, y + 10], fill=PALETTE["navy"])
    for i in range(len(nodes) - 1):
        _arrow(draw, nodes[i], nodes[i + 1], PALETTE["cream"], 6)
    draw.rounded_rectangle(
        [board[0] + 30, board[3] - 120, board[0] + 30 + 340, board[3] - 40],
        radius=12,
        fill=PALETTE["cream"],
    )
    draw.rectangle([board[0] + 52, board[3] - 100, board[0] + 70, board[3] - 60], fill=PALETTE["yellow"])


def _dugout(draw: ImageDraw.ImageDraw, w: int, h: int, rng: random.Random) -> None:
    draw.rectangle([0, 0, w, h], fill=PALETTE["cream"])
    draw.rectangle([0, int(h * 0.66), w, h], fill=(74, 122, 96))
    draw.rectangle([0, 0, w, int(h * 0.16)], fill=PALETTE["navy"])
    for i in range(22):
        cx = int(w * (0.02 + 0.045 * i))
        r = int(h * 0.018)
        draw.ellipse([cx - r, int(h * 0.05) - r, cx + r, int(h * 0.05) + r], fill=PALETTE["teal"])
    shelter = [int(w * 0.10), int(h * 0.18), int(w * 0.66), int(h * 0.66)]
    draw.rounded_rectangle(shelter, radius=int(h * 0.02), fill=(233, 228, 214))
    draw.rectangle([shelter[0], shelter[1], shelter[2], shelter[1] + int(h * 0.025)], fill=PALETTE["yellow"])
    bench = [int(w * 0.70), int(h * 0.52), int(w * 0.95), int(h * 0.58)]
    draw.rounded_rectangle(bench, radius=10, fill=PALETTE["charcoal"])
    draw.line([(int(w * 0.72), int(h * 0.58)), (int(w * 0.72), int(h * 0.66))], fill=PALETTE["charcoal"], width=10)
    draw.line([(int(w * 0.93), int(h * 0.58)), (int(w * 0.93), int(h * 0.66))], fill=PALETTE["charcoal"], width=10)

    _standing_figure(draw, int(w * 0.34), int(h * 0.70), int(h * 0.30), PALETTE["navy"], (226, 189, 156))
    _standing_figure(draw, int(w * 0.52), int(h * 0.70), int(h * 0.24), PALETTE["teal"], (198, 154, 120))
    board = [int(w * 0.74), int(h * 0.24), int(w * 0.93), int(h * 0.44)]
    draw.rounded_rectangle(board, radius=10, fill=PALETTE["navy"], outline=PALETTE["teal"], width=4)
    _arrow(draw, (board[0] + 40, board[3] - 40), (board[2] - 40, board[1] + 40), PALETTE["yellow"], 7)
    draw.ellipse([board[0] + 30, board[1] + 30, board[0] + 66, board[1] + 66], fill=PALETTE["cream"])
    draw.ellipse([board[2] - 66, board[3] - 66, board[2] - 30, board[3] - 30], fill=PALETTE["yellow"])


def _standing_figure(draw: ImageDraw.ImageDraw, x: int, ground: int, height: int, coat, skin) -> None:
    head_r = height * 0.10
    head_cy = ground - height + head_r
    draw.ellipse([x - head_r, head_cy - head_r, x + head_r, head_cy + head_r], fill=skin)
    shoulder = ground - height * 0.74
    hip = ground - height * 0.30
    draw.rounded_rectangle(
        [x - height * 0.16, shoulder, x + height * 0.16, hip],
        radius=height * 0.06,
        fill=coat,
    )
    arm = max(6, int(height * 0.045))
    draw.line([(x - height * 0.14, shoulder + height * 0.05), (x - height * 0.26, hip - height * 0.02)], fill=coat, width=arm)
    draw.line([(x + height * 0.14, shoulder + height * 0.05), (x + height * 0.26, hip - height * 0.02)], fill=coat, width=arm)
    leg = max(7, int(height * 0.05))
    draw.line([(x - height * 0.07, hip), (x - height * 0.10, ground)], fill=PALETTE["charcoal"], width=leg)
    draw.line([(x + height * 0.07, hip), (x + height * 0.10, ground)], fill=PALETTE["charcoal"], width=leg)


def _stadium(draw: ImageDraw.ImageDraw, w: int, h: int, rng: random.Random) -> None:
    draw.rectangle([0, 0, w, h], fill=PALETTE["navy"])
    draw.rectangle([0, int(h * 0.55), w, h], fill=(74, 122, 96))
    tiers = [(0.10, PALETTE["charcoal"]), (0.26, (58, 58, 58))]
    for top, colour in tiers:
        draw.rounded_rectangle(
            [int(w * 0.02), int(h * top), int(w * 0.98), int(h * 0.55)], radius=24, fill=colour
        )
    for i in range(260):
        x = rng.randrange(int(w * 0.04), int(w * 0.96))
        y = rng.randrange(int(h * 0.12), int(h * 0.54))
        colour = rng.choice([PALETTE["yellow"], PALETTE["teal"], PALETTE["cream"], (200, 120, 90)])
        draw.ellipse([x, y, x + 9, y + 9], fill=colour)
    draw.rectangle([int(w * 0.08), int(h * 0.55), int(w * 0.92), int(h * 0.70)], fill=PALETTE["cream"])
    for i in range(4):
        x = int(w * 0.18) + i * int(w * 0.2)
        draw.rectangle([x, int(h * 0.70), x + 8, h], fill=PALETTE["cream"])
    draw.ellipse([int(w * 0.42), int(h * 0.80), int(w * 0.58), int(h * 0.92)], outline=PALETTE["cream"], width=5)


def _trophy(draw: ImageDraw.ImageDraw, w: int, h: int, rng: random.Random) -> None:
    draw.rectangle([0, 0, w, h], fill=PALETTE["cream"])
    draw.ellipse([int(w * 0.12), int(h * 0.06), int(w * 0.88), int(h * 0.62)], fill=(238, 230, 210))
    cx, top = w // 2, int(h * 0.18)
    draw.rounded_rectangle([cx - 150, top, cx + 150, top + 250], radius=40, fill=PALETTE["yellow"])
    draw.polygon([(cx - 150, top + 250), (cx + 150, top + 250), (cx + 60, top + 360), (cx - 60, top + 360)], fill=PALETTE["yellow"])
    draw.rounded_rectangle([cx - 40, top + 360, cx + 40, top + 470], radius=12, fill=(198, 145, 62))
    draw.rounded_rectangle([cx - 130, top + 470, cx + 130, top + 520], radius=14, fill=PALETTE["navy"])
    for side in (-1, 1):
        draw.arc(
            [cx + side * 150 - 90, top + 30, cx + side * 150 + 90, top + 220],
            start=90 if side == 1 else 270,
            end=270 if side == 1 else 90,
            fill=(198, 145, 62),
            width=18,
        )
    for i in range(18):
        x = rng.randrange(int(w * 0.1), int(w * 0.9))
        y = rng.randrange(int(h * 0.05), int(h * 0.5))
        draw.ellipse([x, y, x + 10, y + 10], fill=PALETTE["teal"])


def _press(draw: ImageDraw.ImageDraw, w: int, h: int, rng: random.Random) -> None:
    draw.rectangle([0, 0, w, h], fill=(236, 231, 219))
    draw.rectangle([0, 0, w, int(h * 0.42)], fill=PALETTE["navy"])
    table = [int(w * 0.06), int(h * 0.62), int(w * 0.94), int(h * 0.78)]
    draw.rounded_rectangle(table, radius=18, fill=PALETTE["charcoal"])
    cx = w // 2
    draw.ellipse([cx - 46, int(h * 0.30), cx + 46, int(h * 0.42)], fill=(226, 189, 156))
    draw.rounded_rectangle([cx - 96, int(h * 0.42), cx + 96, int(h * 0.64)], radius=30, fill=PALETTE["teal"])
    for i, offset in enumerate((-260, -130, 130, 260)):
        mx = cx + offset
        draw.line([(mx, int(h * 0.52)), (mx, int(h * 0.66))], fill=PALETTE["charcoal"], width=8)
        draw.ellipse([mx - 18, int(h * 0.46), mx + 18, int(h * 0.53)], fill=PALETTE["charcoal"])
    for i in range(30):
        x = rng.randrange(int(w * 0.04), int(w * 0.96))
        y = rng.randrange(int(h * 0.05), int(h * 0.38))
        r = 9
        draw.ellipse([x, y, x + r * 2, y + r * 2], fill=(52, 78, 100))


RENDERERS = {
    "pitch": _pitch,
    "tactics_board": _tactics_board,
    "dugout": _dugout,
    "stadium": _stadium,
    "trophy": _trophy,
    "press": _press,
}


def render(spec: ArtSpec, width: int = 1920, height: int = 1080) -> bytes:
    scale = 2
    image, draw = _scaled(width, height, scale)
    rng = random.Random(hashlib.sha256(f"{spec.seed}:{spec.motif}".encode()).hexdigest())
    w, h = width * scale, height * scale
    motif = spec.motif if spec.motif in RENDERERS else "stadium"

    if spec.defect == "wrong_subject":
        # Deliberate defect used to demonstrate the rejection path: the drawn
        # subject does not match the requested motif.
        motif = "trophy" if motif != "trophy" else "press"

    RENDERERS[motif](draw, w, h, rng)
    _grain(draw, w, h, rng)

    image = image.resize((width, height), Image.LANCZOS)

    if spec.defect == "watermark":
        overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        text = "SAMPLE — NOT FOR BROADCAST"
        odraw.text((width * 0.30, height * 0.46), text, fill=(255, 255, 255, 110))
        overlay = overlay.rotate(18, resample=Image.BICUBIC, expand=False)
        image = Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")

    if spec.defect == "soft_focus":
        image = image.filter(ImageFilter.GaussianBlur(radius=9))

    info = PngImagePlugin.PngInfo()
    info.add_text("fss_motif", motif)
    info.add_text("fss_requested_motif", spec.motif)
    info.add_text("fss_defect", spec.defect or "none")
    info.add_text("fss_caption", spec.caption or "")
    info.add_text("fss_generator", "offline-flat-vector-v1")

    buffer = io.BytesIO()
    image.save(buffer, format="PNG", pnginfo=info, optimize=True)
    return buffer.getvalue()
