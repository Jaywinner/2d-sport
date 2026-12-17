"""The studio's own illustrator: flat vector scenes drawn with Pillow.

Why this exists
---------------
Every keyless diffusion endpoint reachable from a CPU-only box returns small, soft
frames — the anonymous pollinations tier caps at 1024x576, stamps a watermark and
exposes one small model — and upscaling that to 1920x1080 is what made the first
free episodes look like mush. Drawing the artwork instead gives the channel what its
art direction actually asks for: crisp flat shapes, a locked palette, real
composition, consistent characters, and no watermark or quota at all.

It is an illustrator, not a diffusion model. It composes from primitives: a stadium
bowl in perspective, pitches, tactical boards, terraces, trophies, press desks, and
flat figures whose traits are derived from their name, so the same person looks the
same in every scene. Frames are drawn at 2x and downsampled, so edges stay clean.
"""

from __future__ import annotations

import hashlib
import io
import math
import random
import re
from typing import Any

from PIL import Image, ImageDraw, ImageFilter

WIDTH, HEIGHT = 2048, 1152
SS = 2
W, H = WIDTH * SS, HEIGHT * SS

NAVY = (31, 52, 70)
NAVY_DEEP = (18, 32, 45)
AMBER = (225, 169, 75)
AMBER_DEEP = (186, 133, 52)
CREAM = (246, 243, 233)
TEAL = (111, 169, 184)
CHARCOAL = (43, 43, 43)
WHITE = (255, 255, 255)
GRASS = (74, 112, 96)
GRASS_LIGHT = (86, 128, 110)

SKIN_TONES = [(222, 176, 141), (193, 141, 104), (158, 108, 76), (116, 78, 56), (240, 202, 170)]
HAIR_TONES = [(36, 30, 28), (72, 50, 36), (138, 104, 64), (208, 194, 176), (24, 24, 26)]
KITS = [(NAVY, CREAM), (CREAM, NAVY), (TEAL, NAVY), (AMBER, NAVY), (WHITE, TEAL), (NAVY, AMBER)]


def _rng(*parts: Any) -> random.Random:
    seed = hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:16]
    return random.Random(int(seed, 16))


def _mix(a, b, t: float):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def character_traits(name: str) -> dict[str, Any]:
    """Stable look for a person, so the same name never changes between scenes."""
    rng = _rng("character", str(name).strip().lower())
    return {
        "skin": rng.choice(SKIN_TONES),
        "hair": rng.choice(HAIR_TONES),
        "kit": rng.choice(KITS),
        "build": rng.uniform(0.94, 1.06),
        "hair_style": rng.choice(["short", "crop", "curls", "bun", "bald"]),
        "sleeve": rng.choice(["short", "long"]),
    }


# --- primitives ---------------------------------------------------------------


def _vgradient(draw, box, top, bottom) -> None:
    x0, y0, x1, y1 = [int(v) for v in box]
    for y in range(y0, y1):
        t = (y - y0) / max(1, y1 - y0)
        draw.line([(x0, y), (x1, y)], fill=_mix(top, bottom, t))


def _soft(img: Image.Image, cx, cy, rx, ry, colour, blur=20) -> None:
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=colour)
    img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(blur)))


def _limb(draw, points, colour, width, outline=NAVY_DEEP, ow=3) -> None:
    if ow:
        draw.line(points, fill=outline, width=int(width + ow * 2 * SS), joint="curve")
    draw.line(points, fill=colour, width=int(width), joint="curve")


def _arrow(draw, points, colour=AMBER, width=9) -> None:
    if len(points) < 2:
        return
    draw.line(points, fill=colour, width=int(width), joint="curve")
    (x0, y0), (x1, y1) = points[-2], points[-1]
    angle = math.atan2(y1 - y0, x1 - x0)
    size = width * 2.8
    draw.polygon(
        [
            (x1, y1),
            (x1 - size * math.cos(angle - 0.42), y1 - size * math.sin(angle - 0.42)),
            (x1 - size * math.cos(angle + 0.42), y1 - size * math.sin(angle + 0.42)),
        ],
        fill=colour,
    )


def _curve(start, end, bow=0.22, steps=24):
    (x0, y0), (x1, y1) = start, end
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    dx, dy = x1 - x0, y1 - y0
    cx, cy = mx - dy * bow, my + dx * bow
    return [
        ((1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t**2 * x1,
         (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t**2 * y1)
        for t in (i / steps for i in range(steps + 1))
    ]


class _Canvas:
    """Small drawing surface that remembers its image for blurred layers."""

    def __init__(self) -> None:
        self.img = Image.new("RGBA", (W, H), NAVY_DEEP + (255,))
        self.d = ImageDraw.Draw(self.img)

    def soft(self, cx, cy, rx, ry, colour, blur=20) -> None:
        _soft(self.img, cx, cy, rx, ry, colour, blur)


# --- figures ------------------------------------------------------------------


def _figure(c: _Canvas, x: float, y: float, h: float, *, traits: dict, pose="stand",
            facing=1, outline=NAVY_DEEP) -> None:
    """A flat player with feet at (x, y) and total height ``h``."""
    d = c.d
    shirt, trim = traits["kit"]
    skin, hair = traits["skin"], traits["hair"]
    ow = max(1, int(2.2 * SS))
    head_r = h * 0.062
    crown = y - h
    chin = crown + head_r * 2
    shoulder = chin + h * 0.045
    hip = y - h * 0.47
    knee = y - h * 0.24

    stance = {"stand": 0.038, "run": 0.085, "point": 0.055, "walk": 0.07}[pose]
    for side in (-1, 1):
        hip_x = x + side * h * 0.045
        if pose == "run":
            knee_x = hip_x + side * h * 0.02
            foot_x = hip_x + side * h * 0.16
            foot_y = y - (0 if side > 0 else h * 0.05)
        elif pose == "walk":
            knee_x = hip_x + side * h * 0.05
            foot_x = hip_x + side * h * 0.10
            foot_y = y - (0 if side > 0 else h * 0.03)
        else:
            knee_x = hip_x + side * h * 0.03
            foot_x = hip_x + side * h * stance
            foot_y = y
        _limb(d, [(hip_x, hip), (knee_x, knee), (foot_x, foot_y)], skin, h * 0.064, outline, ow)
        sock_top = knee + (foot_y - knee) * 0.30
        _limb(d, [(knee_x + (foot_x - knee_x) * 0.45, sock_top), (foot_x, foot_y)],
              _mix(trim, WHITE, 0.45), h * 0.062, outline, ow)
        d.ellipse([foot_x - h * 0.035, foot_y - h * 0.022, foot_x + h * 0.045, foot_y + h * 0.012],
                  fill=CHARCOAL, outline=outline, width=ow)

    d.polygon(
        [(x - h * 0.075, hip - h * 0.03), (x + h * 0.075, hip - h * 0.03),
         (x + h * 0.068, hip + h * 0.055), (x - h * 0.068, hip + h * 0.055)],
        fill=trim, outline=outline, width=ow,
    )
    d.polygon(
        [(x - h * 0.088, shoulder), (x + h * 0.088, shoulder),
         (x + h * 0.072, hip - h * 0.01), (x - h * 0.072, hip - h * 0.01)],
        fill=shirt, outline=outline, width=ow,
    )
    long_sleeve = traits.get("sleeve") == "long"
    for side in (-1, 1):
        sx = x + side * h * 0.082
        sy = shoulder + h * 0.012
        if pose == "point" and side > 0:
            elbow = (sx + h * 0.075, sy + h * 0.055)
            wrist = (sx + h * 0.145, sy - h * 0.01)
        elif pose == "run":
            elbow = (sx + side * h * 0.05, sy + h * 0.075)
            wrist = (sx + side * h * 0.02, sy + h * 0.02 if side > 0 else sy + h * 0.16)
        else:
            elbow = (sx + side * h * 0.012, sy + h * 0.105)
            wrist = (sx + side * h * 0.018, sy + h * 0.205)
        _limb(d, [(sx, sy), elbow], shirt, h * 0.046, outline, ow)
        _limb(d, [elbow, wrist], skin if not long_sleeve else shirt, h * 0.040, outline, ow)
        d.ellipse([wrist[0] - h * 0.022, wrist[1] - h * 0.022, wrist[0] + h * 0.022, wrist[1] + h * 0.022],
                  fill=skin, outline=outline, width=ow)

    d.polygon(
        [(x - head_r * 0.45, chin - h * 0.004), (x + head_r * 0.45, chin - h * 0.004),
         (x + head_r * 0.40, shoulder + h * 0.006), (x - head_r * 0.40, shoulder + h * 0.006)],
        fill=_mix(skin, CHARCOAL, 0.12),
    )
    d.ellipse([x - head_r, crown, x + head_r, crown + head_r * 2], fill=skin, outline=outline, width=ow)
    d.ellipse([x - head_r * 0.98, crown - head_r * 0.10, x + head_r * 0.98, crown + head_r * 0.95],
              fill=hair)
    d.ellipse([x + facing * head_r * 0.30, crown + head_r * 0.95, x + facing * head_r * 0.95,
               crown + head_r * 1.45], fill=skin)


def _manager(c: _Canvas, x: float, y: float, h: float, traits: dict) -> None:
    """A touchline figure in a long coat, three-quarter back view."""
    d = c.d
    ow = max(1, int(2.2 * SS))
    coat = NAVY_DEEP
    coat_edge = _mix(coat, WHITE, 0.26)
    head_r = h * 0.058
    crown = y - h
    chin = crown + head_r * 2
    neck = chin + h * 0.018
    shoulder = neck + h * 0.030
    hip = y - h * 0.44
    hem = hip + h * 0.20

    for side in (-1, 1):
        hip_x = x + side * h * 0.040
        foot_x = hip_x + side * h * 0.055
        _limb(d, [(hip_x, hem - h * 0.02), (hip_x + side * h * 0.012, y - h * 0.03),
                  (foot_x, y)], _mix(CHARCOAL, NAVY, 0.2), h * 0.044, NAVY_DEEP, ow)
        d.ellipse([foot_x - h * 0.042, y - h * 0.020, foot_x + h * 0.048, y + h * 0.008],
                  fill=CHARCOAL)

    # coat: sloped shoulders, tapered body, flared hem
    d.polygon(
        [(x - h * 0.052, shoulder), (x - h * 0.088, shoulder + h * 0.030),
         (x - h * 0.100, hem - h * 0.02), (x - h * 0.118, hem),
         (x + h * 0.118, hem), (x + h * 0.100, hem - h * 0.02),
         (x + h * 0.088, shoulder + h * 0.030), (x + h * 0.052, shoulder)],
        fill=coat, outline=coat_edge, width=ow,
    )
    d.line([(x, shoulder + h * 0.01), (x, hem - h * 0.01)], fill=_mix(coat, WHITE, 0.16), width=ow)

    # arms hang along the coat, hands in pockets
    for side in (-1, 1):
        sx = x + side * h * 0.078
        _limb(d, [(sx, shoulder + h * 0.035), (sx + side * h * 0.012, hip + h * 0.02),
                  (sx + side * h * 0.006, hip + h * 0.10)], coat, h * 0.040, coat_edge, ow)
        d.ellipse([sx + side * h * 0.006 - h * 0.026, hip + h * 0.10 - h * 0.026,
                   sx + side * h * 0.006 + h * 0.026, hip + h * 0.10 + h * 0.026],
                  fill=traits["skin"], outline=NAVY_DEEP, width=ow)

    # collar, scarf tail
    d.polygon([(x - h * 0.055, shoulder - h * 0.004), (x, shoulder + h * 0.030),
               (x + h * 0.055, shoulder - h * 0.004), (x + h * 0.030, shoulder + h * 0.045),
               (x - h * 0.030, shoulder + h * 0.045)], fill=_mix(coat, WHITE, 0.34))
    d.polygon([(x - h * 0.026, shoulder + h * 0.028), (x + h * 0.026, shoulder + h * 0.028),
               (x + h * 0.020, hip + h * 0.02), (x - h * 0.020, hip + h * 0.02)], fill=AMBER_DEEP)

    # neck and head
    d.polygon([(x - head_r * 0.42, chin - h * 0.006), (x + head_r * 0.42, chin - h * 0.006),
               (x + head_r * 0.40, neck + h * 0.010), (x - head_r * 0.40, neck + h * 0.010)],
              fill=_mix(traits["skin"], CHARCOAL, 0.14))
    d.ellipse([x - head_r, crown, x + head_r, crown + head_r * 2], fill=traits["skin"],
              outline=NAVY_DEEP, width=ow)
    d.ellipse([x - head_r * 0.99, crown - head_r * 0.12, x + head_r * 0.99, crown + head_r * 0.80],
              fill=traits["hair"])


# --- stadium and pitch --------------------------------------------------------


def _crowd_rows(c: _Canvas, box, rng, rows: int, *, size: float, tint, flags: bool = True) -> None:
    """A stand of people reads as texture, not polka dots: small heads, tight
    spacing, low contrast, and a shadow band under each row."""
    d = c.d
    x0, y0, x1, y1 = box
    row_h = (y1 - y0) / rows
    for row in range(rows):
        depth = row / max(1, rows - 1)
        cy = y0 + row_h * (row + 0.58)
        r = row_h * size * (0.72 + depth * 0.5)
        d.rectangle([x0, cy + r * 1.1, x1, cy + row_h * 0.92],
                    fill=_mix(tint, NAVY_DEEP, 0.45))
        x = x0 - rng.uniform(0, r * 2)
        while x < x1:
            x += r * rng.uniform(1.15, 1.45)
            shade = rng.uniform(0, 1)
            body = _mix(tint, CREAM, 0.02 + shade * 0.07)
            d.ellipse([x - r * 0.62, cy - r * 0.62, x + r * 0.62, cy + r * 0.62], fill=body)
            d.rectangle([x - r * 0.66, cy + r * 0.5, x + r * 0.66, cy + r * 1.25],
                        fill=_mix(body, NAVY_DEEP, 0.35))
            if rng.random() < 0.02:
                d.rectangle([x - r * 0.34, cy - r * 2.4, x + r * 0.34, cy - r * 0.4],
                            fill=_mix(AMBER, CREAM, shade * 0.3))


def _stadium(c: _Canvas, rng, *, horizon=0.58, roof=True) -> None:
    d = c.d
    sky_to = H * horizon * 0.30
    _vgradient(d, (0, 0, W, sky_to), _mix(NAVY, TEAL, 0.55), _mix(NAVY, CREAM, 0.20))
    d.polygon([(0, sky_to * 0.92), (W, sky_to * 0.92), (W, H * horizon), (0, H * horizon)],
              fill=NAVY_DEEP)
    _crowd_rows(c, (0, sky_to * 0.92, W, H * horizon * 0.80), rng, rows=7, size=0.24,
                tint=_mix(NAVY_DEEP, TEAL, 0.18))
    _crowd_rows(c, (0, H * horizon * 0.80, W, H * horizon * 0.96), rng, rows=3, size=0.26,
                tint=_mix(NAVY_DEEP, TEAL, 0.10))
    if roof:
        d.polygon([(0, sky_to * 0.92), (W, sky_to * 0.92), (W, sky_to * 0.74), (0, sky_to * 0.74)],
                  fill=_mix(NAVY, WHITE, 0.10))
        for px in (W * 0.10, W * 0.34, W * 0.66, W * 0.90):
            d.polygon([(px - 18 * SS, sky_to * 0.92), (px + 18 * SS, sky_to * 0.92),
                       (px + 10 * SS, sky_to * 0.20), (px - 10 * SS, sky_to * 0.20)],
                      fill=_mix(NAVY_DEEP, WHITE, 0.10))
            d.rounded_rectangle([px - 44 * SS, sky_to * 0.15, px + 44 * SS, sky_to * 0.21],
                                radius=int(7 * SS), fill=_mix(CREAM, AMBER, 0.25))
            c.soft(px, sky_to * 0.21, 150 * SS, 100 * SS, (255, 236, 190, 40), blur=60)
    band = H * horizon
    d.rectangle([0, band, W, H], fill=_mix(GRASS, NAVY_DEEP, 0.30))
    d.rectangle([0, band - H * 0.035, W, band], fill=_mix(CREAM, NAVY, 0.10))
    x = 0
    while x < W:
        w = rng.uniform(120, 260) * SS
        if rng.random() < 0.45:
            d.rectangle([x + 10 * SS, band - H * 0.030, x + w - 10 * SS, band - H * 0.006],
                        fill=_mix(AMBER_DEEP, CREAM, rng.uniform(0.0, 0.35)))
        x += w


def _pitch_perspective(c: _Canvas, top_y: float, *, bottom_y: float | None = None,
                       half_top=0.44, half_bottom=0.80, markings=True, arrows=True,
                       players: list[str] | None = None, seed=0, goal=True,
                       boxes=False) -> None:
    """A pitch receding to the horizon, with players standing on it."""
    d = c.d
    rng = _rng("pitch", seed)
    bottom_y = bottom_y or H * 1.06
    cx = W / 2

    def proj(u: float, v: float) -> tuple[float, float]:
        depth = v**0.82
        y = top_y + (bottom_y - top_y) * depth
        half = W * (half_top + (half_bottom - half_top) * depth)
        return cx + (u - 0.5) * 2 * half, y

    d.polygon([proj(0, 0), proj(1, 0), proj(1, 1), proj(0, 1)], fill=GRASS)
    stripes = 10
    for i in range(stripes):
        if i % 2:
            continue
        d.polygon([proj(0, i / stripes), proj(1, i / stripes),
                   proj(1, (i + 1) / stripes), proj(0, (i + 1) / stripes)],
                  fill=GRASS_LIGHT)
    if markings:
        line = _mix(CREAM, GRASS, 0.15)
        lw = max(2, int(3 * SS))
        d.polygon([proj(0, 0), proj(1, 0), proj(1, 1), proj(0, 1)], outline=line, width=lw)
        d.line([proj(0.5, 0), proj(0.5, 1)], fill=line, width=lw)
        ring = [proj(0.5 + 0.14 * math.cos(a), 0.5 + 0.14 * math.sin(a) * 0.62)
                for a in (i * math.pi / 24 for i in range(49))]
        d.line(ring, fill=line, width=lw)
        if boxes:
            for side in (0, 1):
                v0, v1 = (0.0, 0.14) if side == 0 else (0.86, 1.0)
                d.polygon([proj(0.20, v0), proj(0.80, v0), proj(0.80, v1), proj(0.20, v1)],
                          outline=line, width=lw)
        if goal:
            # A goal at the far end reads as football instantly, where a lone
            # penalty box at this angle just reads as a road.
            left, right = proj(0.40, 0.0), proj(0.60, 0.0)
            _, back = proj(0.5, 0.05)
            post = max(3, int(4 * SS))
            d.line([(left[0], left[1]), (left[0], left[1] - (back - left[1]) * 1.5)],
                   fill=CREAM, width=post)
            d.line([(right[0], right[1]), (right[0], right[1] - (back - right[1]) * 1.5)],
                   fill=CREAM, width=post)
            d.line([(left[0], left[1] - (back - left[1]) * 1.5),
                    (right[0], right[1] - (back - right[1]) * 1.5)], fill=CREAM, width=post)
            net = _mix(CREAM, GRASS, 0.45)
            for i in range(1, 7):
                t = i / 7
                x = left[0] + (right[0] - left[0]) * t
                d.line([(x, left[1] - (back - left[1]) * 1.5), (x, left[1])], fill=net, width=2)
            for i in range(1, 4):
                y = left[1] - (back - left[1]) * 1.5 * (i / 4)
                d.line([(left[0], y), (right[0], y)], fill=net, width=2)
    if arrows:
        _arrow(d, _curve(proj(0.34, 0.62), proj(0.60, 0.42), bow=0.18), width=int(7 * SS))
        _arrow(d, _curve(proj(0.66, 0.70), proj(0.44, 0.86), bow=-0.2), width=int(7 * SS))
    for i, name in enumerate(players or []):
        u = 0.26 + (i % 4) * 0.16
        v = 0.55 + (i // 4) * 0.22
        px, py = proj(u, v)
        h = H * (0.16 + v * 0.14)
        c.soft(px, py + h * 0.02, h * 0.16, h * 0.035, (0, 0, 0, 60), blur=12)
        _figure(c, px, py, h, traits=character_traits(name), pose=rng.choice(["stand", "run", "point"]))


# --- scene kinds --------------------------------------------------------------

_KINDS = [
    ("diagram", ("tactical_diagram",)),
    ("board", ("board", "tactic board", "whiteboard", "chalkboard")),
    ("trophy", ("trophy", "cup", "medal", "silverware")),
    ("crowd", ("crowd", "terrace", "fans", "supporters", "atmosphere")),
    ("press", ("press", "interview", "microphone", "conference")),
    ("touchline", ("touchline", "dugout", "bench", "manager", "coach", "sideline")),
    ("portrait", ("portrait", "close-up", "close up", "headshot")),
    ("stadium", ("stadium", "arena", "floodlight")),
    ("pitch", ("pitch", "field", "formation", "players", "midfield")),
]


def _kind(scene: dict[str, Any]) -> str:
    text = " ".join(str(scene.get(k) or "") for k in ("background", "visual_description", "title")).lower()
    # A model that is asked for diagrams puts one on almost every scene, which makes
    # three identical frames in a row. One diagram in three is the ceiling.
    index = scene.get("index")
    if scene.get("tactical_diagram") and (index is None or int(index) % 3 == 0):
        return "diagram"
    for kind, keys in _KINDS:
        if kind == "diagram":
            continue
        for key in keys:
            if re.search(rf"\b{re.escape(key)}", text):
                return kind
    # No usable cue: alternate between a wide pitch and a touchline figure so
    # consecutive scenes never repeat the same frame.
    if index is not None and int(index) % 2 == 1 and scene.get("characters"):
        return "touchline"
    return "pitch"


def _scene_pitch(c: _Canvas, rng, scene) -> None:
    _stadium(c, rng, horizon=0.50)
    _pitch_perspective(c, H * 0.50, players=scene.get("characters") or ["a striker", "a defender"],
                       seed=scene.get("scene_id"))


def _scene_stadium(c: _Canvas, rng, scene) -> None:
    _stadium(c, rng, horizon=0.62)
    _pitch_perspective(c, H * 0.62, half_top=0.30, half_bottom=0.86, arrows=False,
                       players=(scene.get("characters") or [])[:3], seed=scene.get("scene_id"),
                       boxes=True)
    c.soft(W * 0.5, H * 0.10, W * 0.45, H * 0.16, (255, 232, 180, 40), blur=90)


def _scene_touchline(c: _Canvas, rng, scene) -> None:
    """Foreground manager, pitch receding behind him, stand above."""
    _stadium(c, rng, horizon=0.46)
    _pitch_perspective(c, H * 0.46, half_top=0.40, half_bottom=0.95, markings=True,
                       arrows=False, players=[], seed=scene.get("scene_id"), boxes=False)
    who = (scene.get("characters") or ["the manager"])[0]
    x, y, h = W * 0.74, H * 1.04, H * 0.62
    c.soft(x, y - h * 0.01, h * 0.24, h * 0.035, (0, 0, 0, 90), blur=30)
    _manager(c, x, y, h, character_traits(who))


def _scene_crowd(c: _Canvas, rng, scene) -> None:
    d = c.d
    _vgradient(d, (0, 0, W, H), _mix(NAVY, TEAL, 0.42), NAVY_DEEP)
    c.soft(W * 0.5, H * 0.12, W * 0.5, H * 0.22, (255, 226, 170, 52), blur=120)
    _crowd_rows(c, (0, H * 0.10, W, H * 0.42), rng, rows=4, size=0.22,
                tint=_mix(NAVY_DEEP, TEAL, 0.22))
    _crowd_rows(c, (0, H * 0.42, W, H * 0.70), rng, rows=3, size=0.26,
                tint=_mix(NAVY_DEEP, TEAL, 0.12))
    for i in range(9):
        bx = W * (i + 0.5) / 9 + rng.uniform(-40, 40) * SS
        r = H * rng.uniform(0.10, 0.15)
        by = H * 1.02 + r * rng.uniform(-0.2, 0.35)
        d.ellipse([bx - r, by - r * 1.5, bx + r, by + r * 0.6], fill=NAVY_DEEP)
        if rng.random() < 0.6:
            d.rounded_rectangle([bx - r * 0.7, by - r * 0.9, bx + r * 0.7, by - r * 0.2],
                                radius=int(r * 0.3), fill=_mix(AMBER_DEEP, NAVY, rng.uniform(0.2, 0.6)))
    for _ in range(4):
        x, y = rng.uniform(0.15, 0.85) * W, rng.uniform(0.05, 0.35) * H
        _arrow(d, _curve((x, y), (x + rng.uniform(-140, 140) * SS, y + 170 * SS), bow=0.3),
               colour=_mix(AMBER, WHITE, 0.3), width=int(5 * SS))


def _scene_board(c: _Canvas, rng, scene) -> None:
    d = c.d
    _vgradient(d, (0, 0, W, H), _mix(NAVY, CREAM, 0.14), _mix(NAVY, TEAL, 0.34))
    d.rounded_rectangle([W * 0.07, H * 0.10, W * 0.93, H * 0.90], radius=int(20 * SS), fill=CREAM)
    d.rounded_rectangle([W * 0.07, H * 0.10, W * 0.93, H * 0.90], radius=int(20 * SS),
                        outline=_mix(CREAM, NAVY, 0.30), width=int(7 * SS))
    inner = (W * 0.12, H * 0.18, W * 0.88, H * 0.84)
    line = _mix(CREAM, TEAL, 0.45)
    lw = int(4 * SS)
    d.rectangle(inner, outline=line, width=lw)
    cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
    d.line([(cx, inner[1]), (cx, inner[3])], fill=line, width=lw)
    r = (inner[3] - inner[1]) * 0.15
    d.ellipse([cx - r, cy - r * 0.8, cx + r, cy + r * 0.8], outline=line, width=lw)
    formation = [(0.22, 0.30), (0.36, 0.50), (0.28, 0.70), (0.50, 0.60), (0.62, 0.36), (0.72, 0.64)]
    for i, (fx, fy) in enumerate(formation):
        px = inner[0] + (inner[2] - inner[0]) * fx
        py = inner[1] + (inner[3] - inner[1]) * fy
        d.ellipse([px - 30 * SS, py + 14 * SS, px + 30 * SS, py + 22 * SS], fill=(0, 0, 0, 26))
        d.ellipse([px - 24 * SS, py - 24 * SS, px + 24 * SS, py + 24 * SS],
                  fill=NAVY if i % 2 == 0 else AMBER, outline=NAVY_DEEP, width=int(3 * SS))
    _arrow(d, _curve((inner[0] + 230 * SS, inner[1] + 520 * SS),
                     (inner[0] + 640 * SS, inner[1] + 240 * SS), bow=-0.24), width=int(9 * SS))
    _arrow(d, _curve((inner[0] + 700 * SS, inner[1] + 560 * SS),
                     (inner[2] - 200 * SS, inner[1] + 400 * SS), bow=0.2), width=int(9 * SS))
    hand_x, hand_y = W * 0.76, H * 0.86
    d.line([(hand_x + 150 * SS, H * 1.05), (hand_x, hand_y)], fill=SKIN_TONES[0], width=int(52 * SS))
    d.rounded_rectangle([hand_x - 46 * SS, hand_y - 40 * SS, hand_x + 34 * SS, hand_y + 46 * SS],
                        radius=int(22 * SS), fill=SKIN_TONES[0])
    for i in range(3):
        fy = hand_y - 18 * SS + i * 24 * SS
        d.rounded_rectangle([hand_x - 62 * SS, fy - 9 * SS, hand_x - 6 * SS, fy + 9 * SS],
                            radius=int(9 * SS), fill=_mix(SKIN_TONES[0], CHARCOAL, 0.08))
    d.line([(hand_x - 6 * SS, hand_y - 12 * SS), (hand_x - 120 * SS, hand_y - 96 * SS)],
           fill=AMBER_DEEP, width=int(16 * SS))
    d.polygon([(hand_x - 120 * SS, hand_y - 96 * SS), (hand_x - 150 * SS, hand_y - 128 * SS),
               (hand_x - 104 * SS, hand_y - 118 * SS)], fill=AMBER_DEEP)


def _scene_trophy(c: _Canvas, rng, scene) -> None:
    d = c.d
    _vgradient(d, (0, 0, W, H), _mix(NAVY, TEAL, 0.30), NAVY_DEEP)
    c.soft(W * 0.5, H * 0.26, W * 0.26, H * 0.20, (255, 224, 160, 80), blur=120)
    d.rectangle([0, H * 0.78, W, H], fill=_mix(NAVY_DEEP, CREAM, 0.10))
    d.rectangle([0, H * 0.78, W, H * 0.80], fill=_mix(CREAM, NAVY, 0.25))
    cx = W * 0.5
    d.polygon([(cx - 210 * SS, H * 0.78), (cx + 210 * SS, H * 0.78),
               (cx + 170 * SS, H * 0.88), (cx - 170 * SS, H * 0.88)], fill=CHARCOAL)
    d.rectangle([cx - 170 * SS, H * 0.88, cx + 170 * SS, H * 0.92], fill=_mix(CHARCOAL, NAVY, 0.3))
    d.polygon([(cx - 46 * SS, H * 0.62), (cx + 46 * SS, H * 0.62),
               (cx + 70 * SS, H * 0.78), (cx - 70 * SS, H * 0.78)], fill=AMBER_DEEP)
    d.polygon([(cx - 128 * SS, H * 0.36), (cx + 128 * SS, H * 0.36),
               (cx + 74 * SS, H * 0.62), (cx - 74 * SS, H * 0.62)], fill=AMBER)
    d.polygon([(cx - 128 * SS, H * 0.36), (cx + 128 * SS, H * 0.36),
               (cx + 118 * SS, H * 0.40), (cx - 118 * SS, H * 0.40)], fill=_mix(AMBER, WHITE, 0.35))
    for side in (-1, 1):
        hx = cx + side * 150 * SS
        d.arc([hx - 90 * SS, H * 0.30, hx + 90 * SS, H * 0.52], 0, 360, fill=AMBER, width=int(16 * SS))
    for _ in range(90):
        x, y = rng.uniform(0, W), rng.uniform(H * 0.02, H * 0.72)
        s = rng.uniform(7, 16) * SS
        d.rectangle([x, y, x + s, y + s * 0.45], fill=rng.choice([AMBER, CREAM, TEAL]))
    for i, fx in enumerate((0.12, 0.26, 0.74, 0.88)):
        _figure(c, W * fx, H * 0.97, H * 0.34, traits=character_traits(f"player {i}"),
                pose="point" if i % 2 else "stand")


def _scene_press(c: _Canvas, rng, scene) -> None:
    d = c.d
    _vgradient(d, (0, 0, W, H), _mix(NAVY, TEAL, 0.40), NAVY_DEEP)
    d.rectangle([W * 0.06, H * 0.08, W * 0.94, H * 0.50], fill=_mix(NAVY_DEEP, TEAL, 0.22))
    _crowd_rows(c, (W * 0.08, H * 0.12, W * 0.92, H * 0.48), rng, rows=3, size=0.26,
                tint=NAVY_DEEP, flags=False)
    d.rounded_rectangle([W * 0.18, H * 0.50, W * 0.82, H * 0.58], radius=int(12 * SS), fill=CREAM)
    who = (scene.get("characters") or ["the manager"])[0]
    c.soft(W * 0.5, H * 0.99, H * 0.24, H * 0.03, (0, 0, 0, 80), blur=26)
    _manager(c, W * 0.5, H * 1.00, H * 0.70, character_traits(who))
    for x in (W * 0.13, W * 0.87):
        d.ellipse([x - 46 * SS, H * 0.38, x + 46 * SS, H * 0.47], fill=CHARCOAL)
        d.line([(x, H * 0.47), (x, H * 0.68)], fill=CHARCOAL, width=int(18 * SS))
        d.line([(x, H * 0.68), (x + (60 if x < W / 2 else -60) * SS, H * 0.99)],
               fill=CHARCOAL, width=int(18 * SS))


def _scene_portrait(c: _Canvas, rng, scene) -> None:
    d = c.d
    _vgradient(d, (0, 0, W, H), _mix(NAVY, CREAM, 0.08), _mix(NAVY, TEAL, 0.30))
    d.ellipse([W * 0.26, -H * 0.34, W * 0.74, H * 0.66], fill=_mix(NAVY, AMBER, 0.20))
    who = (scene.get("characters") or ["the player"])[0]
    c.soft(W * 0.5, H * 0.99, H * 0.26, H * 0.03, (0, 0, 0, 70), blur=26)
    _figure(c, W * 0.5, H * 1.06, H * 0.94, traits=character_traits(who), pose="stand")


def _scene_diagram(c: _Canvas, rng, scene) -> None:
    d = c.d
    _vgradient(d, (0, 0, W, H), _mix(NAVY, TEAL, 0.16), _mix(NAVY_DEEP, TEAL, 0.20))
    pad = 64 * SS
    d.rounded_rectangle([pad, pad, W - pad, H - pad], radius=int(22 * SS), fill=_mix(GRASS, TEAL, 0.35))
    line = _mix(CREAM, TEAL, 0.12)
    lw = int(4 * SS)
    d.rectangle([pad + 46 * SS, pad + 46 * SS, W - pad - 46 * SS, H - pad - 46 * SS],
                outline=line, width=lw)
    cx, cy = W / 2, H / 2
    r = H * 0.15
    d.ellipse([cx - r, cy - r * 0.85, cx + r, cy + r * 0.85], outline=line, width=lw)
    d.line([(cx, pad + 46 * SS), (cx, H - pad - 46 * SS)], fill=line, width=lw)
    for side in (-1, 1):
        bx = pad + 46 * SS if side < 0 else W - pad - 46 * SS
        for reach, half in ((200, 0.20), (80, 0.09)):
            x0, x1 = sorted((bx, bx + side * reach * SS))
            d.rectangle([x0, cy - H * half, x1, cy + H * half], outline=line, width=lw)
    home = [(0.30, 0.24), (0.24, 0.44), (0.32, 0.64), (0.22, 0.80), (0.46, 0.50), (0.44, 0.76)]
    away = [(0.68, 0.28), (0.74, 0.50), (0.66, 0.70), (0.78, 0.82), (0.56, 0.36)]
    for fx, fy in away:
        px, py = pad + (W - 2 * pad) * fx, pad + (H - 2 * pad) * fy
        d.ellipse([px - 26 * SS, py - 26 * SS, px + 26 * SS, py + 26 * SS], fill=CREAM,
                  outline=NAVY_DEEP, width=int(3 * SS))
    for fx, fy in home:
        px, py = pad + (W - 2 * pad) * fx, pad + (H - 2 * pad) * fy
        d.ellipse([px - 26 * SS, py - 26 * SS, px + 26 * SS, py + 26 * SS], fill=NAVY,
                  outline=CREAM, width=int(3 * SS))
    _arrow(d, _curve((pad + (W - 2 * pad) * 0.46, pad + (H - 2 * pad) * 0.50),
                     (pad + (W - 2 * pad) * 0.62, pad + (H - 2 * pad) * 0.32), bow=0.22),
           width=int(9 * SS))
    _arrow(d, _curve((pad + (W - 2 * pad) * 0.32, pad + (H - 2 * pad) * 0.64),
                     (pad + (W - 2 * pad) * 0.54, pad + (H - 2 * pad) * 0.80), bow=-0.2),
           width=int(9 * SS))


BUILDERS = {
    "pitch": _scene_pitch,
    "stadium": _scene_stadium,
    "touchline": _scene_touchline,
    "crowd": _scene_crowd,
    "board": _scene_board,
    "trophy": _scene_trophy,
    "press": _scene_press,
    "portrait": _scene_portrait,
    "diagram": _scene_diagram,
}


# --- finish -------------------------------------------------------------------


def _grain(img: Image.Image, rng: random.Random, strength: int = 8) -> Image.Image:
    small = Image.new("L", (WIDTH // 2, HEIGHT // 2))
    px = small.load()
    for y in range(small.height):
        for x in range(small.width):
            px[x, y] = 128 + rng.randint(-strength, strength)
    noise = small.resize((WIDTH, HEIGHT), Image.BILINEAR).filter(ImageFilter.GaussianBlur(0.4))
    return Image.blend(img, Image.merge("RGB", (noise, noise, noise)), 0.05)


def _vignette(img: Image.Image) -> Image.Image:
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).ellipse([-WIDTH * 0.16, -HEIGHT * 0.28, WIDTH * 1.16, HEIGHT * 1.28], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(WIDTH * 0.05))
    dark = Image.new("RGB", img.size, NAVY_DEEP)
    return Image.composite(img, Image.blend(img, dark, 0.26), mask)


def render_scene(scene: dict[str, Any], *, seed: int | str = 0) -> bytes:
    """Draw one illustration for a storyboard scene and return PNG bytes."""
    rng = _rng("scene", scene.get("scene_id") or "scene", seed)
    canvas = _Canvas()
    BUILDERS[_kind(scene)](canvas, rng, scene)
    img = canvas.img.convert("RGB").resize((WIDTH, HEIGHT), Image.LANCZOS)
    img = _vignette(img)
    img = _grain(img, rng)
    buffer = io.BytesIO()
    img.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def scene_kind(scene: dict[str, Any]) -> str:
    return _kind(scene)
