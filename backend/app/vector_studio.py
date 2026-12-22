"""The studio's own illustrator.

Every scene is drawn with Pillow from the storyboard, so illustrations cost nothing,
need no key and cannot be taken down by a quota. The art direction is enforced by the
code: one palette, one body kit, one light direction, silhouettes instead of faces.

The canvas is rendered at twice the delivery size and downsampled, which is what
gives the flat shapes their clean editorial edges.
"""

from __future__ import annotations

import hashlib
import math
import random
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont

WIDTH, HEIGHT = 3072, 1728
S = 2
W, H = WIDTH * S, HEIGHT * S

NAVY = (31, 52, 70)
NAVY_DEEP = (18, 30, 41)
AMBER = (225, 169, 75)
CREAM = (246, 243, 233)
TEAL = (111, 169, 184)
CHARCOAL = (43, 43, 43)
WHITE = (255, 255, 255)

# Ink print: three tones on paper with a single saturated accent, the way an
# engraved editorial plate is printed. Colours are separate from the flat palette
# because the print runs as a different art direction, not a tint of this one.
PAPER = (236, 232, 221)
PAPER_SHADE = (203, 198, 186)
INK = (24, 24, 26)
ACCENT = (172, 36, 32)

GRASS = (58, 104, 78)
GRASS_LIGHT = (72, 124, 92)
SEAT = (36, 56, 74)


# --------------------------------------------------------------------------- utils


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _lighter(c, t):
    return _mix(c, WHITE, t)


def _darker(c, t):
    return _mix(c, NAVY_DEEP, t)


def _rgba(c, a: int = 255):
    return (c[0], c[1], c[2], a)


def _font(size: int, bold: bool = True):
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    try:
        return ImageFont.truetype(name, size)
    except OSError:
        return ImageFont.load_default()


def _rng(*parts: Any) -> random.Random:
    seed = ":".join(str(p) for p in parts)
    return random.Random(int(hashlib.sha256(seed.encode()).hexdigest()[:12], 16))


def _layer():
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    return img, ImageDraw.Draw(img)


def _blur(img: Image.Image, radius: float) -> Image.Image:
    return img.filter(ImageFilter.GaussianBlur(radius)) if radius > 0 else img


def _over(base: Image.Image, layer: Image.Image, blur: float = 0.0, alpha: float = 1.0):
    if alpha < 1.0:
        layer = layer.copy()
        a = layer.getchannel("A").point(lambda v: int(v * alpha))
        layer.putalpha(a)
    base.alpha_composite(_blur(layer, blur))
    return base


# ------------------------------------------------------------------- backgrounds


def _vertical_gradient(size, top, bottom, box=None) -> Image.Image:
    w, h = size
    grad = Image.new("RGB", (1, h))
    d = ImageDraw.Draw(grad)
    for y in range(h):
        d.point((0, y), _mix(top, bottom, y / max(1, h - 1)))
    img = grad.resize((w, h), Image.BILINEAR).convert("RGBA")
    if box:
        canvas = Image.new("RGBA", size, (0, 0, 0, 0))
        canvas.paste(img, (0, 0))
        return canvas
    return img


def _radial(size, center, radius, colour, strength: float = 1.0) -> Image.Image:
    """A soft light: used for floodlight bloom and spotlights."""
    w, h = size
    small = 128
    mask = Image.new("L", (small, small), 0)
    d = ImageDraw.Draw(mask)
    for i in range(24, 0, -1):
        r = small / 2 * i / 24
        d.ellipse(
            [small / 2 - r, small / 2 - r, small / 2 + r, small / 2 + r],
            fill=int(255 * strength * (1 - i / 26) ** 1.6),
        )
    mask = mask.filter(ImageFilter.GaussianBlur(small / 22))
    mask = mask.resize((w, h), Image.BILINEAR)
    layer = Image.new("RGBA", (w, h), _rgba(colour, 255))
    layer.putalpha(mask)
    return layer


def _vignette(img: Image.Image, strength: float = 0.55) -> Image.Image:
    w, h = img.size
    mask = Image.new("L", (64, 36), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse([-10, -12, 74, 48], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(6)).resize((w, h), Image.BILINEAR)
    dark = Image.new("RGBA", (w, h), _rgba(NAVY_DEEP, int(255 * strength)))
    dark.putalpha(Image.eval(mask, lambda v: int((255 - v) * strength)))
    return Image.alpha_composite(img, dark)


def _grain(img: Image.Image, rng: random.Random, strength: int = 7) -> Image.Image:
    w, h = img.size
    noise = Image.effect_noise((w, h), strength).convert("L")
    noise = noise.point(lambda v: int(128 + (v - 128) * 0.6))
    grey = Image.merge("RGBA", (noise, noise, noise, Image.new("L", (w, h), 18)))
    return Image.alpha_composite(img, grey)


def _ink_print(img: Image.Image, rng: random.Random) -> Image.Image:
    """Reduce the drawing to an ink plate: paper, one wash, black line, one red accent.

    The accent is taken from the artwork itself, so whatever the scene used as its
    emphasis colour becomes the red the print is known for. Nothing is invented: the
    shapes and their arrangement are exactly what the vector pass drew.
    """
    from PIL import ImageChops, ImageOps

    accent_mask = Image.new("L", img.size, 0)
    hue, sat, _ = img.convert("HSV").split()
    warm = hue.point(lambda v: 255 if 16 <= v <= 36 else 0)
    strong = sat.point(lambda v: 255 if v > 96 else 0)
    accent_mask = ImageChops.multiply(warm, strong)

    grey = ImageOps.autocontrast(ImageOps.grayscale(img), cutoff=1)
    # Three tones rather than a gradient: a printed plate has no smooth ramp.
    plate = grey.point(lambda v: 0 if v < 92 else (128 if v < 168 else 255))
    plate = ImageOps.colorize(plate, black=INK, mid=PAPER_SHADE, white=PAPER)
    plate.paste(Image.new("RGB", img.size, ACCENT), mask=accent_mask)
    plate = _vignette(_grain(plate.convert("RGBA"), rng, 9), 0.30)
    return plate.convert("RGB")


def _haze(img: Image.Image, y_from: float, y_to: float, colour=TEAL, strength: float = 0.22):
    """Atmospheric depth: the further away, the more the air shows."""
    w, h = img.size
    band = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(band)
    y0, y1 = int(y_from * h), int(y_to * h)
    steps = 60
    for i in range(steps):
        y = y0 + (y1 - y0) * i / steps
        a = int(255 * strength * (1 - i / steps))
        d.rectangle([0, y, w, y + (y1 - y0) / steps + 2], fill=_rgba(colour, a))
    return Image.alpha_composite(img, band)


# ---------------------------------------------------------------------- primitives


def _taper(d: ImageDraw.ImageDraw, p0, p1, r0: float, r1: float, colour, outline=None, ow: int = 0):
    """A limb: a quad between two circles, with round caps."""
    (x0, y0), (x1, y1) = p0, p1
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy) or 1.0
    nx, ny = -dy / length, dx / length
    pts = [
        (x0 + nx * r0, y0 + ny * r0),
        (x1 + nx * r1, y1 + ny * r1),
        (x1 - nx * r1, y1 - ny * r1),
        (x0 - nx * r0, y0 - ny * r0),
    ]
    d.polygon(pts, fill=_rgba(colour), outline=_rgba(outline) if outline else None, width=ow)
    d.ellipse([x0 - r0, y0 - r0, x0 + r0, y0 + r0], fill=_rgba(colour),
              outline=_rgba(outline) if outline else None, width=ow)
    d.ellipse([x1 - r1, y1 - r1, x1 + r1, y1 + r1], fill=_rgba(colour),
              outline=_rgba(outline) if outline else None, width=ow)


def _shadow(base: Image.Image, cx: float, cy: float, rx: float, ry: float, strength: int = 90):
    layer, d = _layer()
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=_rgba(NAVY_DEEP, strength))
    base.alpha_composite(_blur(layer, ry * 0.55))
    return base


def _arrow(d: ImageDraw.ImageDraw, points, colour=AMBER, width: float = 9, head: float = 26):
    d.line(points, fill=_rgba(colour), width=int(width), joint="curve")
    (x0, y0), (x1, y1) = points[-2], points[-1]
    ang = math.atan2(y1 - y0, x1 - x0)
    for side in (+1, -1):
        a = ang + math.pi + side * 0.42
        d.line(
            [(x1, y1), (x1 + math.cos(a) * head, y1 + math.sin(a) * head)],
            fill=_rgba(colour),
            width=int(width),
        )


def _curve_points(start, end, bow: float = 0.2, steps: int = 28):
    (x0, y0), (x1, y1) = start, end
    mx, my = (x0 + x1) / 2, (y0 + y1) / 2
    dx, dy = x1 - x0, y1 - y0
    cx, cy = mx - dy * bow, my + dx * bow
    pts = []
    for i in range(steps + 1):
        t = i / steps
        x = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t * t * x1
        y = (1 - t) ** 2 * y0 + 2 * (1 - t) * t * cy + t * t * y1
        pts.append((x, y))
    return pts


def _chip(d: ImageDraw.ImageDraw, xy, text: str, *, size: int, fg=CREAM, bg=NAVY, pad: float = 0.5):
    x, y = xy
    font = _font(size)
    box = d.textbbox((0, 0), text, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    px, py = size * pad, size * pad * 0.45
    rect = [x, y, x + tw + px * 2, y + th + py * 2 + size * 0.12]
    d.rounded_rectangle(rect, radius=size * 0.22, fill=_rgba(bg))
    d.text((x + px - box[0], y + py - box[1] + size * 0.06), text, font=font, fill=_rgba(fg))
    return rect


# ------------------------------------------------------------------------ people

SKIN_TONES = [(226, 186, 150), (198, 148, 108), (160, 112, 78), (120, 82, 58), (86, 58, 42)]
HAIR_TONES = [(46, 36, 30), (28, 24, 22), (86, 62, 44), (140, 110, 80), (200, 190, 180)]


def _person(height: float, *, kit: dict, pose: str = "stand", coat: bool = False,
            scarf: tuple | None = None, flip: bool = False) -> Image.Image:
    """One flat figure, drawn at 2x and downsampled.

    No faces: the channel's people are seen from behind or at a distance, which is
    both the editorial idiom and the honest way to draw a real person in vector art.
    """
    h = height
    ss = 2
    w = int(h * 0.66 * ss)
    hh = int(h * 1.04 * ss)
    img = Image.new("RGBA", (w, hh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx = w / 2

    def X(v):
        return cx + (v * h * ss) * (-1 if flip else 1)

    def Y(v):
        return v * h * ss

    skin = kit.get("skin", SKIN_TONES[1])
    hair = kit.get("hair", HAIR_TONES[0])
    shirt = kit.get("shirt", NAVY)
    shorts = kit.get("shorts", WHITE)
    socks = kit.get("socks", shirt)
    boots = kit.get("boots", CHARCOAL)
    line = _darker(shirt, 0.55)
    ow = max(2, int(h * 0.005 * ss))

    hip_y, knee_y, ankle_y = 0.480, 0.720, 0.940
    stance = 0.038 if pose in {"stand", "walk"} else 0.030

    for side in (-1, 1):
        hx = side * 0.052
        kx = side * (stance + 0.008)
        ax = side * stance
        if pose == "walk" and side > 0:
            kx = side * (stance + 0.030)
            ax = side * (stance + 0.048)
        _taper(d, (X(hx), Y(hip_y)), (X(kx), Y(knee_y)), h * 0.054 * ss, h * 0.036 * ss,
               skin, line, ow)
        _taper(d, (X(kx), Y(knee_y)), (X(ax), Y(ankle_y)), h * 0.036 * ss, h * 0.020 * ss,
               socks, line, ow)
        d.polygon(
            [(X(ax - 0.020), Y(ankle_y)), (X(ax + 0.020), Y(ankle_y)),
             (X(ax + 0.032), Y(0.994)), (X(ax - 0.038), Y(0.994))],
            fill=_rgba(boots), outline=_rgba(line), width=ow,
        )

    d.polygon(
        [(X(-0.092), Y(0.395)), (X(0.092), Y(0.395)),
         (X(0.104), Y(0.520)), (X(0.026), Y(0.535)),
         (X(0.0), Y(0.480)), (X(-0.026), Y(0.535)), (X(-0.104), Y(0.520))],
        fill=_rgba(shorts), outline=_rgba(line), width=ow,
    )

    if not coat:
        d.polygon(
            [(X(-0.118), Y(0.205)), (X(-0.086), Y(0.168)), (X(0.086), Y(0.168)),
             (X(0.118), Y(0.205)), (X(0.100), Y(0.300)), (X(0.082), Y(0.400)),
             (X(-0.082), Y(0.400)), (X(-0.100), Y(0.300))],
            fill=_rgba(shirt), outline=_rgba(line), width=ow,
        )
        d.polygon(
            [(X(0.048), Y(0.168)), (X(0.118), Y(0.168)),
             (X(0.100), Y(0.300)), (X(0.082), Y(0.400)), (X(0.028), Y(0.400))],
            fill=_rgba(_darker(shirt, 0.16)),
        )

    arm = {"stand": 0.10, "walk": 0.075, "crossed": 0.02, "point": 0.16}.get(pose, 0.10)
    for side in ((-1, 1) if not coat else ()):
        
        sx, sy = side * 0.110, 0.200
        if pose == "point" and side > 0:
            ex, ey = side * 0.205, 0.140
            wx, wy = side * 0.290, 0.060
        elif pose == "crossed":
            ex, ey = side * 0.105, 0.330
            wx, wy = side * 0.020, 0.360
        else:
            ex, ey = side * (0.120 + arm * 0.22), 0.340
            wx, wy = side * (0.116 + arm), 0.462
        sleeve_end = (sx + (ex - sx) * 0.42, sy + (ey - sy) * 0.42)
        _taper(d, (X(sx), Y(sy)), (X(sleeve_end[0]), Y(sleeve_end[1])),
               h * 0.036 * ss, h * 0.033 * ss, shirt, line, ow)
        _taper(d, (X(sleeve_end[0]), Y(sleeve_end[1])), (X(ex), Y(ey)),
               h * 0.030 * ss, h * 0.025 * ss, skin, line, ow)
        _taper(d, (X(ex), Y(ey)), (X(wx), Y(wy)), h * 0.025 * ss, h * 0.021 * ss,
               skin, line, ow)
        d.ellipse(
            [X(wx) - h * 0.023 * ss, Y(wy) - h * 0.023 * ss,
             X(wx) + h * 0.023 * ss, Y(wy) + h * 0.023 * ss],
            fill=_rgba(skin), outline=_rgba(line), width=ow,
        )

    # neck: short, and drawn before the coat so the collar sits over its base
    _taper(d, (X(0.0), Y(0.118)), (X(0.0), Y(0.176)), h * 0.026 * ss, h * 0.030 * ss,
           _darker(skin, 0.12))

    if coat:
        # Shoulders slope; they do not step. A straight shoulder line ending in a
        # sharp corner reads as a spike at 1080p, which is what inspection called
        # "jagged overlapping lines around the shoulders".
        d.polygon(
            [(X(-0.070), Y(0.168)), (X(-0.104), Y(0.182)), (X(-0.128), Y(0.210)),
             (X(-0.144), Y(0.330)), (X(-0.156), Y(0.640)),
             (X(-0.050), Y(0.672)), (X(0.0), Y(0.616)), (X(0.050), Y(0.672)),
             (X(0.156), Y(0.640)), (X(0.144), Y(0.330)),
             (X(0.128), Y(0.210)), (X(0.104), Y(0.182)), (X(0.070), Y(0.168))],
            fill=_rgba(shirt), outline=_rgba(line), width=ow,
        )
        d.line([(X(0.0), Y(0.214)), (X(0.0), Y(0.630))], fill=_rgba(_darker(shirt, 0.30)),
               width=max(2, int(h * 0.004 * ss)))
        # collar: a V inside the shoulder line, never proud of it
        d.polygon(
            [(X(-0.062), Y(0.170)), (X(0.0), Y(0.216)), (X(0.062), Y(0.170))],
            fill=_rgba(_darker(shirt, 0.22)),
        )
        for side in (-1, 1):
            d.line([(X(side * 0.116), Y(0.250)), (X(side * 0.128), Y(0.560))],
                   fill=_rgba(_darker(shirt, 0.20)), width=max(3, int(h * 0.010 * ss)))
        # hands are in the pockets: the coat silhouette alone reads as a person.
        # A band across the chest read as a belt, and pocket slits at the coat's edge
        # read as handles sticking out of it.
        d.line([(X(-0.126), Y(0.196)), (X(-0.144), Y(0.330))],
               fill=_rgba(_lighter(shirt, 0.10)), width=max(2, int(h * 0.003 * ss)))


    # back of the head: the skull is hair, the nape is skin
    rx, ry = h * 0.057 * ss, h * 0.064 * ss
    hy = Y(0.062)
    d.ellipse([X(0.0) - rx, hy - ry, X(0.0) + rx, hy + ry * 0.98], fill=_rgba(hair))
    d.ellipse([X(0.0) - rx * 0.55, hy + ry * 0.55, X(0.0) + rx * 0.55, hy + ry * 1.02],
              fill=_rgba(_darker(skin, 0.10)))
    for side in (-1, 1):
        d.ellipse([X(side * rx * 0.94) - rx * 0.17, hy - ry * 0.02,
                   X(side * rx * 0.94) + rx * 0.17, hy + ry * 0.44],
                  fill=_rgba(_darker(skin, 0.06)))

    if scarf:
        d.rounded_rectangle(
            [X(-0.088), Y(0.146), X(0.088), Y(0.190)], radius=h * 0.02 * ss,
            fill=_rgba(scarf), outline=_rgba(_darker(scarf, 0.4)), width=ow,
        )

    return img.resize((w // ss, hh // ss), Image.LANCZOS)


def _bust(height: float, *, kit: dict, scarf: tuple | None = None) -> Image.Image:
    """Deprecated: a cropped head-and-shoulders never read as a person.

    Kept as a thin wrapper over ``_person`` so any caller still gets a figure.
    """
    return _person(height, kit=kit, scarf=scarf)


def _place(base: Image.Image, sprite: Image.Image, cx: float, feet_y: float,
           *, shadow: float = 1.0, alpha: float = 1.0):
    x = int(cx - sprite.width / 2)
    y = int(feet_y - sprite.height)
    if alpha < 1.0:
        sprite = sprite.copy()
        sprite.putalpha(sprite.getchannel("A").point(lambda v: int(v * alpha)))
    base.alpha_composite(sprite, (x, y))


def _manager(base: Image.Image, cx: float, feet_y: float, height: float, *, rng, pose="stand"):
    """A manager in a long coat, seen from behind: the channel's recurring figure."""
    traits = _manager_traits(rng)
    sprite = _person(height, kit=traits, pose=pose, coat=True)
    base.alpha_composite(sprite, (int(cx - sprite.width / 2), int(feet_y - sprite.height)))


def _manager_traits(rng: random.Random) -> dict:
    return {
        "skin": rng.choice(SKIN_TONES[1:3]),
        "hair": rng.choice(HAIR_TONES[:2]),
        "shirt": _darker(NAVY, 0.15),
        "shorts": NAVY,
        "socks": NAVY,
        "boots": CHARCOAL,
    }


# ------------------------------------------------------------------------ crowd


def _crowd(base: Image.Image, *, y_top: float, y_bottom: float, rng: random.Random,
           rows: int = 16, density: float = 1.0, far_blur: float = 5.0,
           tone: tuple = SEAT, scarves: bool = True, alpha: int = 255,
           arms: float = 0.0):
    """A stand full of people, row by row in perspective, blurred by distance.

    Seen from behind, a person in a seat is a head over a pair of shoulders. Heads
    are small relative to the row and the shoulders are wider than they are, which
    is what keeps the rows from reading as a pattern of bottles.
    """
    layer, d = _layer()
    for r in range(rows):
        t = r / max(1, rows - 1)
        y = y_top + (y_bottom - y_top) * (t ** 1.45)
        row_h = (H * 0.016) * (0.55 + 1.55 * t ** 1.3)
        step = row_h * (1.05 / max(0.35, density))
        d.rectangle([0, y + row_h * 0.45, W, y + row_h * 1.30],
                    fill=_rgba(_darker(tone, 0.34), 190))
        x = -step * rng.random()
        while x < W + step:
            skin = rng.choice(SKIN_TONES)
            hair = rng.choice(HAIR_TONES)
            body = _mix(_mix(tone, NAVY, 0.40), rng.choice([AMBER, TEAL, CREAM, NAVY]),
                        0.14 + rng.random() * 0.26)
            hx = x + rng.uniform(-step * 0.12, step * 0.12)
            scale = rng.uniform(0.90, 1.12)
            hr = row_h * 0.235 * scale
            hy = y - hr * 0.30
            d.rounded_rectangle(
                [hx - row_h * 0.62, hy + hr * 0.80, hx + row_h * 0.62, y + row_h * 1.45],
                radius=row_h * 0.30, fill=_rgba(body),
            )
            d.ellipse([hx - hr * 0.80, hy + hr * 0.55, hx + hr * 0.80, hy + hr * 1.10],
                      fill=_rgba(_darker(skin, 0.10)))
            d.ellipse([hx - hr, hy - hr * 1.0, hx + hr, hy + hr * 0.85], fill=_rgba(hair))
            if scarves and rng.random() < 0.20:
                col = rng.choice([AMBER, CREAM, TEAL])
                d.rectangle([hx - row_h * 0.34, hy + hr * 0.85, hx + row_h * 0.34,
                             hy + hr * 1.30], fill=_rgba(col))
            x += step
    if alpha < 255:
        layer.putalpha(layer.getchannel("A").point(lambda v: int(v * alpha / 255)))
    base.alpha_composite(_blur(layer, far_blur))


# ------------------------------------------------------------------------- pitch


def _pitch(base: Image.Image, rng: random.Random, *, horizon: float, far: float,
           near: float, vp_x: float, half_near: float, hoarding: bool = True,
           goal: bool = True, stripes: int = 9):
    """A pitch in perspective: mown stripes, touchlines, box and goal."""
    layer, d = _layer()
    hy, fy, ny = horizon * H, far * H, near * H
    k = max(0.02, (fy - hy) / (ny - hy))
    half_far = half_near * W * k

    # grass
    d.polygon(
        [(vp_x - half_near * W, ny), (vp_x + half_near * W, ny),
         (vp_x + half_far, fy), (vp_x - half_far, fy)],
        fill=_rgba(GRASS),
    )
    for i in range(stripes):
        t0, t1 = i / stripes, (i + 1) / stripes
        if i % 2:
            continue
        x0n = vp_x - half_near * W + 2 * half_near * W * t0
        x1n = vp_x - half_near * W + 2 * half_near * W * t1
        d.polygon(
            [(x0n, ny), (x1n, ny),
             (vp_x + (x1n - vp_x) * k, fy), (vp_x + (x0n - vp_x) * k, fy)],
            fill=_rgba(GRASS_LIGHT),
        )

    # touchlines and far byline
    line_w = max(2, int(H * 0.0035))
    white = _rgba(_lighter(CREAM, 0.15), 220)
    d.line([(vp_x - half_near * W, ny), (vp_x - half_far, fy)], fill=white, width=line_w)
    d.line([(vp_x + half_near * W, ny), (vp_x + half_far, fy)], fill=white, width=line_w)
    d.line([(vp_x - half_far, fy), (vp_x + half_far, fy)], fill=white, width=line_w)

    # penalty box, projected
    box_depth = 0.30
    box_y = fy + (ny - fy) * box_depth * k
    box_half_far = half_far * 0.62
    box_half_near = box_half_far / max(0.05, (box_y - hy) / (fy - hy))
    d.line([(vp_x - box_half_far, fy), (vp_x - box_half_near, box_y)], fill=white, width=line_w)
    d.line([(vp_x + box_half_far, fy), (vp_x + box_half_near, box_y)], fill=white, width=line_w)
    d.line([(vp_x - box_half_near, box_y), (vp_x + box_half_near, box_y)], fill=white, width=line_w)

    # centre circle
    cc_y = fy + (ny - fy) * 0.52
    cc_k = (cc_y - hy) / (ny - hy)
    cc_rx = half_near * W * cc_k * 0.20
    d.ellipse([vp_x - cc_rx, cc_y - cc_rx * 0.34, vp_x + cc_rx, cc_y + cc_rx * 0.34],
              outline=white, width=line_w)

    if goal:
        gw = half_far * 0.30
        gh = (ny - fy) * 0.10
        d.rectangle([vp_x - gw, fy - gh, vp_x + gw, fy], outline=_rgba(CREAM), width=line_w)
        for i in range(1, 7):
            x = vp_x - gw + 2 * gw * i / 7
            d.line([(x, fy - gh), (x, fy)], fill=_rgba(CREAM, 90), width=max(1, line_w // 2))
        for i in range(1, 4):
            y = fy - gh + gh * i / 4
            d.line([(vp_x - gw, y), (vp_x + gw, y)], fill=_rgba(CREAM, 90),
                   width=max(1, line_w // 2))

    if hoarding:
        band = H * 0.030
        top = fy - band
        left = vp_x - half_far * 1.16
        right = vp_x + half_far * 1.16
        d.rectangle([left, top, right, fy], fill=_rgba(_darker(NAVY, 0.55)))
        blocks = 9
        for i in range(blocks):
            x0 = left + (right - left) * i / blocks
            x1 = left + (right - left) * (i + 1) / blocks
            col = _mix(_darker(NAVY, 0.30), [AMBER, TEAL, CREAM][i % 3], 0.22)
            d.rectangle([x0 + band * 0.12, top + band * 0.18, x1 - band * 0.12, fy - band * 0.2],
                        fill=_rgba(col))
        d.line([(left, top), (right, top)], fill=_rgba(CREAM, 160), width=max(2, line_w // 2))
    base.alpha_composite(layer)


def _floodlight(base: Image.Image, x: float, base_y: float, height: float, *, glow: float = 1.0):
    layer, d = _layer()
    top_y = base_y - height
    d.polygon([(x - height * 0.020, base_y), (x + height * 0.020, base_y),
               (x + height * 0.010, top_y), (x - height * 0.010, top_y)],
              fill=_rgba(_darker(NAVY, 0.30)))
    lw, lh = height * 0.16, height * 0.055
    d.rectangle([x - lw / 2, top_y - lh, x + lw / 2, top_y], fill=_rgba(_darker(NAVY, 0.45)))
    for r in range(2):
        for c in range(5):
            lx = x - lw / 2 + lw * (c + 0.5) / 5
            ly = top_y - lh + lh * (r + 0.5) / 2
            d.ellipse([lx - lh * 0.16, ly - lh * 0.16, lx + lh * 0.16, ly + lh * 0.16],
                      fill=_rgba(CREAM))
    base.alpha_composite(layer)
    base.alpha_composite(_radial((W, H), (x, top_y - lh / 2), height * 0.55,
                                 _lighter(CREAM, 0.2), 0.55 * glow))




# ------------------------------------------------------------------------ scenes


def _base(colour=NAVY) -> Image.Image:
    return Image.new("RGBA", (W, H), _rgba(colour))


def _scene_touchline(scene: dict[str, Any], rng: random.Random) -> Image.Image:
    img = _base(NAVY_DEEP)
    img.alpha_composite(_vertical_gradient((W, H), _darker(NAVY, 0.40), _mix(NAVY, TEAL, 0.30)))

    for x in (0.16, 0.50, 0.84):
        _floodlight(img, W * x, H * 0.20, H * 0.26, glow=0.8)

    layer, d = _layer()
    d.rectangle([0, 0, W, H * 0.075], fill=_rgba(_darker(NAVY, 0.62)))
    d.polygon([(0, H * 0.075), (W, H * 0.075), (W, H * 0.098), (0, H * 0.112)],
              fill=_rgba(_darker(NAVY, 0.50)))
    img.alpha_composite(layer)

    _crowd(img, y_top=H * 0.098, y_bottom=H * 0.400, rng=rng, rows=18, density=1.05,
           far_blur=7.5, alpha=232)
    # a walkway breaks the repetition of the rows
    wl, wd = _layer()
    wd.rectangle([0, H * 0.238, W, H * 0.256], fill=_rgba(_darker(NAVY, 0.60)))
    img.alpha_composite(_blur(wl, 2.0))
    img = _haze(img, 0.30, 0.42, TEAL, 0.30)

    _pitch(img, rng, horizon=0.400, far=0.425, near=1.30, vp_x=W * 0.47,
           half_near=1.30, hoarding=True, goal=True)
    img = _haze(img, 0.42, 0.52, TEAL, 0.12)

    for fx, fy, hh in ((0.26, 0.64, 0.115), (0.42, 0.565, 0.095)):
        sprite = _person(H * hh, kit={"skin": rng.choice(SKIN_TONES[1:4]),
                                      "hair": rng.choice(HAIR_TONES[:3]),
                                      "shirt": _darker(NAVY, 0.1), "shorts": CREAM,
                                      "socks": _darker(NAVY, 0.1)})
        _shadow(img, W * fx, H * fy, H * hh * 0.16, H * hh * 0.035, 90)
        img.alpha_composite(sprite, (int(W * fx - sprite.width / 2),
                                     int(H * fy - sprite.height)))

    feet = H * 1.02
    height = H * 0.74
    _shadow(img, W * 0.790, feet - H * 0.006, height * 0.20, height * 0.024, 130)
    _manager(img, W * 0.790, feet, height, rng=rng, pose="stand")

    fg, fgd = _layer()
    for _ in range(54):
        bx = rng.uniform(-0.06, 0.62) * W
        bh = rng.uniform(0.04, 0.14) * H
        lean = rng.uniform(-0.4, 0.4)
        fgd.polygon([(bx, H), (bx + W * 0.011, H), (bx + W * 0.011 + lean * bh, H - bh)],
                    fill=_rgba(_mix(GRASS, NAVY_DEEP, 0.40)))
    img.alpha_composite(_blur(fg, 18))
    return img


def _scene_crowd(scene: dict[str, Any], rng: random.Random) -> Image.Image:
    """The stand, close: tiers, a draped banner and flags, no giant figures."""
    img = _base(_darker(NAVY, 0.2))
    img.alpha_composite(_vertical_gradient((W, H), _darker(NAVY, 0.66), _mix(NAVY, TEAL, 0.14)))

    layer, d = _layer()
    d.rectangle([0, 0, W, H * 0.06], fill=_rgba(_darker(NAVY, 0.66)))
    d.polygon([(0, H * 0.06), (W, H * 0.06), (W, H * 0.085), (0, H * 0.10)],
              fill=_rgba(_darker(NAVY, 0.52)))
    img.alpha_composite(layer)

    for top, bottom, rows, blur, alpha in ((0.09, 0.30, 7, 7.0, 205),
                                           (0.27, 0.52, 7, 3.4, 220),
                                           (0.48, 0.74, 7, 1.2, 238)):
        _crowd(img, y_top=H * top, y_bottom=H * bottom, rng=rng, rows=rows, density=1.05,
               far_blur=blur, alpha=alpha)
        rail, rd = _layer()
        rd.rectangle([0, H * (bottom - 0.012), W, H * bottom], fill=_rgba(_darker(NAVY, 0.62)))
        img.alpha_composite(_blur(rail, 1.6))
    img = _haze(img, 0.10, 0.50, TEAL, 0.14)

    # two flags on poles, cropped by the top of the frame. A straight-edged quad read
    # as a sheet of coloured paper floating over the stand, so the cloth now has a
    # wavy trailing edge and the pole is drawn under it.
    for fx, fw, fh, col, angle in ((0.11, 0.115, 0.20, AMBER, -4), (0.89, 0.10, 0.17, TEAL, 5)):
        bw, bh = int(W * fw), int(H * fh)
        flag = Image.new("RGBA", (bw, bh + int(bh * 0.12)), (0, 0, 0, 0))
        fd = ImageDraw.Draw(flag)
        edge = [
            (bw, bh * (0.10 + 0.05 * math.sin(i * 1.7))) for i in range(0, 9)
        ]
        wave = [(bw * (1 - i / 8), bh * 1.02 + bh * 0.10 * math.sin(i * 1.9)) for i in range(9)]
        fd.polygon([(0, 0), *edge, *wave, (0, bh * 1.02)], fill=_rgba(col))
        fd.polygon([(0, 0), (bw * 0.26, bh * 0.03), *[
            (bw * 0.24, bh * 1.0 + bh * 0.08 * math.sin(i * 1.9)) for i in range(9)
        ], (0, bh * 1.02)], fill=_rgba(_lighter(col, 0.18)))
        flag = flag.rotate(angle, resample=Image.BICUBIC, expand=True)
        px, py = int(W * fx - flag.width / 2), int(H * 0.015)
        pole, pd = _layer()
        pd.line([(px + int(bw * 0.06), py), (px + int(bw * 0.06), H * 0.58)],
                fill=_rgba(_darker(NAVY, 0.58)), width=max(5, int(H * 0.007)))
        img.alpha_composite(pole)
        img.alpha_composite(_blur(flag, 0.8), (px, py))

    # the banner draped over the front rail, running out of frame on both sides
    banner, bd = _layer()
    bd.polygon([(-40, H * 0.735), (W + 40, H * 0.705), (W + 40, H * 1.02), (-40, H * 1.02)],
               fill=_rgba(CREAM))
    bd.polygon([(-40, H * 0.735), (W + 40, H * 0.705), (W + 40, H * 0.745), (-40, H * 0.775)],
               fill=_rgba(_darker(CREAM, 0.10)))
    # Advertising hoardings, not a row of colour chips: each board carries two bars of
    # suggestion-of-letters, which is how a hoarding reads at this distance.
    boards = ((0.02, 0.20, NAVY), (0.235, 0.24, AMBER), (0.49, 0.18, TEAL),
              (0.685, 0.30, NAVY))
    for bx, bw, col in boards:
        x0, x1 = W * bx, W * (bx + bw)
        bd.rectangle([x0, H * 0.800, x1, H * 0.890], fill=_rgba(col))
        bar = CREAM if col != AMBER else NAVY
        for row, (frac, width) in enumerate(((0.30, 0.46), (0.60, 0.30))):
            bd.rectangle(
                [x0 + (x1 - x0) * 0.10, H * (0.800 + 0.028 + row * 0.032),
                 x0 + (x1 - x0) * (0.10 + width), H * (0.800 + 0.046 + row * 0.032)],
                fill=_rgba(bar, 225),
            )
        bd.line([(x1, H * 0.800), (x1, H * 0.890)], fill=_rgba(_darker(CREAM, 0.28)),
                width=max(2, int(H * 0.004)))
    bd.polygon([(-40, H * 0.885), (W + 40, H * 0.845), (W + 40, H * 0.90), (-40, H * 0.945)],
               fill=_rgba(_darker(CREAM, 0.14)))
    img.alpha_composite(banner)
    img.alpha_composite(_radial((W, H), (W * 0.70, H * 0.02), H * 0.8,
                                _lighter(CREAM, 0.15), 0.32))
    return img


def _scene_stadium(scene: dict[str, Any], rng: random.Random) -> Image.Image:
    img = _base(_darker(NAVY, 0.35))
    img.alpha_composite(_vertical_gradient((W, H), _darker(NAVY, 0.55), _mix(NAVY, TEAL, 0.28)))

    for x in (0.09, 0.90):
        _floodlight(img, W * x, H * 0.30, H * 0.32, glow=1.0)

    # the canopy, seen from a corner of the ground
    layer, d = _layer()
    d.polygon([(0, 0), (W, 0), (W, H * 0.175), (W * 0.55, H * 0.115), (0, H * 0.215)],
              fill=_rgba(_darker(NAVY, 0.64)))
    d.polygon([(0, H * 0.215), (W * 0.55, H * 0.115), (W, H * 0.175),
               (W, H * 0.192), (W * 0.55, H * 0.133), (0, H * 0.238)],
              fill=_rgba(_mix(NAVY, TEAL, 0.25)))
    img.alpha_composite(layer)

    _crowd(img, y_top=H * 0.245, y_bottom=H * 0.395, rng=rng, rows=9, density=1.0,
           far_blur=5.0, alpha=225)
    img = _haze(img, 0.28, 0.40, TEAL, 0.26)

    _pitch(img, rng, horizon=0.395, far=0.418, near=1.26, vp_x=W * 0.34,
           half_near=2.05, hoarding=True, goal=True)

    # a corner flag, to place the camera
    layer, d = _layer()
    fx, fy = W * 0.055, H * 0.60
    d.line([(fx, fy), (fx, fy - H * 0.115)], fill=_rgba(CREAM), width=int(H * 0.006))
    d.polygon([(fx, fy - H * 0.115), (fx + W * 0.030, fy - H * 0.100),
               (fx, fy - H * 0.082)], fill=_rgba(AMBER))
    img.alpha_composite(layer)

    for fx, fy, hh in ((0.62, 0.78, 0.10), (0.74, 0.66, 0.085), (0.35, 0.86, 0.11)):
        sprite = _person(H * hh, kit={"skin": rng.choice(SKIN_TONES[1:4]),
                                      "hair": rng.choice(HAIR_TONES[:3]),
                                      "shirt": _darker(NAVY, 0.1), "shorts": CREAM,
                                      "socks": _darker(NAVY, 0.1)})
        _shadow(img, W * fx, H * fy, H * hh * 0.16, H * hh * 0.035, 90)
        img.alpha_composite(sprite, (int(W * fx - sprite.width / 2),
                                     int(H * fy - sprite.height)))

    img = _haze(img, 0.40, 0.55, TEAL, 0.14)
    return img


def _scene_labels(scene: dict[str, Any], defaults: tuple[str, str]) -> list[str]:
    """Labels for the diagram chips.

    A storyboard's on-screen text is sometimes a placeholder ("TEAMS"), which is
    worse than no label at all, so placeholders fall back to the scene title and
    then to the diagram's own vocabulary.
    """
    generic = {"teams", "team", "scene", "football", "tactics", "diagram", "pitch",
               "board", "touchline", "stadium", "crowd", "press", "trophy", "shot"}
    raw = [p.strip() for p in (scene.get("on_screen_text") or "").split(",") if p.strip()]
    labels = [t for t in raw if t.lower() not in generic]
    # The scene title is not a chip. Remotion already shows it as a lower third, and
    # stamping it into the artwork printed every title twice, one of them truncated.
    for fallback in defaults:
        if len(labels) >= 2:
            break
        if fallback not in labels:
            labels.append(fallback)
    return [_fit(label) for label in labels[:2]]


def _fit(text: str, limit: int = 22) -> str:
    """Upper-case a chip label without cutting the last word in half.

    "WHERE THE IDEA CAME FROM" truncated at 22 characters read as
    "WHERE THE IDEA CAME FR", which inspection called a spelling error.
    """
    words = text.upper().split()
    kept: list[str] = []
    for word in words:
        candidate = " ".join([*kept, word])
        if len(candidate) > limit:
            break
        kept.append(word)
    return " ".join(kept) if kept else text.upper()[:limit]


def _scene_board(scene: dict[str, Any], rng: random.Random) -> Image.Image:
    img = _base(NAVY)
    img.alpha_composite(_vertical_gradient((W, H), _darker(NAVY, 0.32), _mix(NAVY, TEAL, 0.16)))
    img.alpha_composite(_radial((W, H), (W * 0.16, H * 0.06), H * 0.95, _lighter(CREAM, 0.1), 0.26))

    pad = H * 0.070
    board = [W * 0.050, H * 0.085, W * 0.950, H * 0.915]
    sh, sd = _layer()
    sd.rounded_rectangle([board[0] + pad * 0.4, board[1] + pad * 0.6,
                          board[2] + pad * 0.4, board[3] + pad * 0.6],
                         radius=H * 0.012, fill=_rgba(NAVY_DEEP, 160))
    img.alpha_composite(_blur(sh, 20))
    bd, bdraw = _layer()
    bdraw.rounded_rectangle(board, radius=H * 0.008, fill=_rgba(CREAM))
    bdraw.rounded_rectangle(board, radius=H * 0.008, outline=_rgba(_darker(CREAM, 0.10)),
                            width=max(2, int(H * 0.002)))
    img.alpha_composite(bd)

    # the pitch, drawn flat and true to its 105 x 68 proportions
    layer, d = _layer()
    pw = min((board[2] - board[0]) - pad * 2.6, ((board[3] - board[1]) - pad * 2.8) * 105 / 68)
    ph = pw * 68 / 105
    px0 = (W - pw) / 2
    py0 = (H - ph) / 2
    px1, py1 = px0 + pw, py0 + ph
    ink = _rgba(_mix(NAVY, TEAL, 0.40), 165)
    lw = max(3, int(H * 0.0032))
    d.rectangle([px0, py0, px1, py1], outline=ink, width=lw)
    d.line([(px0 + pw / 2, py0), (px0 + pw / 2, py1)], fill=ink, width=lw)
    d.ellipse([px0 + pw / 2 - ph * 0.115, py0 + ph / 2 - ph * 0.115,
               px0 + pw / 2 + ph * 0.115, py0 + ph / 2 + ph * 0.115],
              outline=ink, width=lw)
    d.ellipse([px0 + pw / 2 - H * 0.004, py0 + ph / 2 - H * 0.004,
               px0 + pw / 2 + H * 0.004, py0 + ph / 2 + H * 0.004], fill=ink)
    for side in (-1, 1):
        gx = px0 if side < 0 else px1
        box_w = pw * 0.157
        box_h = ph * 0.57
        d.rectangle([min(gx, gx - side * box_w), py0 + (ph - box_h) / 2,
                     max(gx, gx - side * box_w), py0 + (ph + box_h) / 2],
                    outline=ink, width=lw)
        small_w, small_h = pw * 0.055, ph * 0.26
        d.rectangle([min(gx, gx - side * small_w), py0 + (ph - small_h) / 2,
                     max(gx, gx - side * small_w), py0 + (ph + small_h) / 2],
                    outline=ink, width=lw)

    # the pocket, marked in chalk
    zone, zd = _layer()
    zc_x, zc_y = px0 + pw * 0.46, py0 + ph * 0.42
    for a in range(0, 360, 12):
        r = ph * 0.17
        x0 = zc_x + math.cos(math.radians(a)) * r
        y0 = zc_y + math.sin(math.radians(a)) * r * 0.75
        zd.ellipse([x0 - 6, y0 - 6, x0 + 6, y0 + 6], fill=_rgba(AMBER, 190))
    img.alpha_composite(_blur(zone, 1.0))

    # two teams of magnets
    magnets = [(0.12, 0.50, NAVY, "1"), (0.26, 0.22, NAVY, "2"), (0.26, 0.78, NAVY, "3"),
               (0.40, 0.34, NAVY, "6"), (0.40, 0.66, NAVY, "8"),
               (0.88, 0.50, AMBER, "1"), (0.74, 0.26, AMBER, "4"), (0.74, 0.74, AMBER, "5"),
               (0.60, 0.38, AMBER, "9"), (0.60, 0.62, AMBER, "10")]
    number_font = _font(int(H * 0.018))
    for fx, fy, col, num in magnets:
        mx, my = px0 + pw * fx, py0 + ph * fy
        r = H * 0.019
        d.ellipse([mx - r * 1.15, my - r * 0.5 + r * 0.45, mx + r * 1.15, my + r * 1.05],
                  fill=_rgba(NAVY_DEEP, 65))
        d.ellipse([mx - r, my - r, mx + r, my + r], fill=_rgba(col),
                  outline=_rgba(_darker(col, 0.55)), width=lw)
        d.ellipse([mx - r * 0.40, my - r * 0.52, mx + r * 0.08, my - r * 0.08],
                  fill=_rgba(_lighter(col, 0.38), 200))
        box = d.textbbox((0, 0), num, font=number_font)
        d.text((mx - (box[2] - box[0]) / 2 - box[0], my - (box[3] - box[1]) / 2 - box[1]),
               num, font=number_font, fill=_rgba(CREAM if col is NAVY else NAVY))

    _arrow(d, _curve_points((px0 + pw * 0.50, py0 + ph * 0.55),
                            (px0 + pw * 0.44, py0 + ph * 0.34), bow=0.30),
           AMBER, width=H * 0.0055, head=H * 0.021)
    _arrow(d, _curve_points((px0 + pw * 0.60, py0 + ph * 0.62),
                            (px0 + pw * 0.72, py0 + ph * 0.40), bow=-0.24),
           AMBER, width=H * 0.0055, head=H * 0.021)
    img.alpha_composite(layer)

    chips, cd = _layer()
    labels = _scene_labels(scene, ("FALSE NINE", "HALF SPACE"))
    rect = _chip(cd, (px0 + pw * 0.06, py0 + ph * 0.04), labels[0],
                 size=int(H * 0.032), fg=CREAM, bg=NAVY)
    second = labels[1]
    _chip(cd, (px0 + pw * 0.66, py0 + ph * 0.86), second, size=int(H * 0.032),
          fg=NAVY, bg=AMBER)
    # a chalk underline: the illustrator's hand, without drawing a hand
    ux, uy = rect[0], rect[3] + H * 0.012
    for i in range(9):
        t0, t1 = i / 9, (i + 1) / 9
        cd.line([(ux + (rect[2] - rect[0]) * t0, uy + (H * 0.004 if i % 2 else 0)),
                 (ux + (rect[2] - rect[0]) * t1, uy + (0 if i % 2 else H * 0.004))],
                fill=_rgba(AMBER), width=int(H * 0.006))
    img.alpha_composite(chips)
    return img


def _scene_pitch(scene: dict[str, Any], rng: random.Random) -> Image.Image:
    img = _base(GRASS)
    img.alpha_composite(_vertical_gradient((W, H), _mix(GRASS, NAVY, 0.35), GRASS_LIGHT))

    layer, d = _layer()
    stripes = 14
    for i in range(stripes):
        if i % 2:
            continue
        d.rectangle([0, H * i / stripes, W, H * (i + 1) / stripes],
                    fill=_rgba(_lighter(GRASS_LIGHT, 0.07), 200))
    img.alpha_composite(layer)

    # the pitch itself, with room around it for the labels
    px0, py0 = W * 0.075, H * 0.115
    pw, ph = W * 0.850, H * 0.770
    px1, py1 = px0 + pw, py0 + ph
    white = _rgba(CREAM, 225)
    lw = max(4, int(H * 0.0045))

    hs, hd = _layer()
    for f in (0.28, 0.72):
        hd.rectangle([px0 + pw * (f - 0.10), py0, px0 + pw * (f + 0.10), py1],
                     fill=_rgba(TEAL, 46))
    img.alpha_composite(hs)

    marks, d = _layer()
    d.rectangle([px0, py0, px1, py1], outline=white, width=lw)
    d.line([(px0 + pw / 2, py0), (px0 + pw / 2, py1)], fill=white, width=lw)
    cy = py0 + ph / 2
    d.ellipse([px0 + pw / 2 - ph * 0.115, cy - ph * 0.115,
               px0 + pw / 2 + ph * 0.115, cy + ph * 0.115], outline=white, width=lw)
    for side in (-1, 1):
        gx = px0 if side < 0 else px1
        d.rectangle([min(gx, gx - side * pw * 0.155), cy - ph * 0.29,
                     max(gx, gx - side * pw * 0.155), cy + ph * 0.29],
                    outline=white, width=lw)
        d.rectangle([min(gx, gx - side * pw * 0.052), cy - ph * 0.13,
                     max(gx, gx - side * pw * 0.052), cy + ph * 0.13],
                    outline=white, width=lw)
    img.alpha_composite(marks)

    home = [(0.06, 0.50), (0.21, 0.16), (0.21, 0.38), (0.21, 0.62), (0.21, 0.84),
            (0.35, 0.30), (0.35, 0.50), (0.35, 0.70),
            (0.45, 0.24), (0.45, 0.50), (0.45, 0.76)]
    away = [(0.94, 0.50), (0.80, 0.16), (0.80, 0.38), (0.80, 0.62), (0.80, 0.84),
            (0.66, 0.14), (0.66, 0.38), (0.66, 0.62), (0.66, 0.86),
            (0.57, 0.38), (0.57, 0.62)]
    dots, dd = _layer()
    font = _font(int(H * 0.020))
    for group, col, fg in ((home, NAVY, CREAM), (away, CREAM, NAVY)):
        for i, (fx, fy) in enumerate(group, start=1):
            cx_, cy_ = px0 + pw * fx, py0 + ph * fy
            r = H * 0.021
            dd.ellipse([cx_ - r * 1.12, cy_ - r * 0.45 + r * 0.5, cx_ + r * 1.12, cy_ + r * 1.05],
                       fill=_rgba(NAVY_DEEP, 80))
            dd.ellipse([cx_ - r, cy_ - r, cx_ + r, cy_ + r], fill=_rgba(col),
                       outline=_rgba(_darker(col, 0.6)), width=max(2, int(H * 0.0025)))
            label = str(i)
            box = dd.textbbox((0, 0), label, font=font)
            dd.text((cx_ - (box[2] - box[0]) / 2 - box[0], cy_ - (box[3] - box[1]) / 2 - box[1]),
                    label, font=font, fill=_rgba(fg))
    img.alpha_composite(dots)

    arrows, ad = _layer()
    _arrow(ad, _curve_points((px0 + pw * 0.46, py0 + ph * 0.50),
                             (px0 + pw * 0.36, py0 + ph * 0.34), bow=0.28),
           AMBER, width=H * 0.0065, head=H * 0.026)
    _arrow(ad, _curve_points((px0 + pw * 0.58, py0 + ph * 0.24),
                             (px0 + pw * 0.70, py0 + ph * 0.40), bow=-0.22),
           AMBER, width=H * 0.0065, head=H * 0.026)
    labels = _scene_labels(scene, ("4-3-3", "HALF SPACES"))
    _chip(ad, (W * 0.045, H * 0.045), labels[0], size=int(H * 0.030))
    _chip(ad, (W * 0.045, H * 0.125), labels[1], size=int(H * 0.030), fg=NAVY, bg=AMBER)
    img.alpha_composite(arrows)
    return img


def _scene_press(scene: dict[str, Any], rng: random.Random) -> Image.Image:
    img = _base(NAVY)
    img.alpha_composite(_vertical_gradient((W, H), _darker(NAVY, 0.42), _mix(NAVY, TEAL, 0.18)))

    # The backdrop used to be six identical panels tinted 13%, which reads as one
    # flat wall and leaves the frame without the warm accent the art direction asks
    # for. Panels now vary in width and depth, and one wide amber panel sits behind
    # the manager so the eye lands on him.
    revision = int(scene.get("_attempt") or 1)
    accent = 0.52 if revision > 1 else 0.40
    wall, d = _layer()
    widths = [0.13, 0.10, 0.19, 0.09, 0.16, 0.12, 0.21]
    x = -0.02
    for index, width in enumerate(widths):
        x0, x1 = W * x, W * (x + width)
        tint = 0.20 + 0.08 * ((index % 3) == 1)
        col = _mix(_darker(NAVY, 0.20), [TEAL, CREAM, TEAL][index % 3], tint)
        d.rectangle([x0 + 6, H * 0.04, x1 - 6, H * 0.62], fill=_rgba(col))
        x += width
    # the warm panel behind the subject, plus a darker reveal for depth
    d.rectangle([W * 0.27, H * 0.03, W * 0.545, H * 0.63], fill=_rgba(_mix(AMBER, NAVY, 1 - accent)))
    d.rectangle([W * 0.27, H * 0.03, W * 0.275, H * 0.63], fill=_rgba(_lighter(AMBER, 0.25)))
    img.alpha_composite(_blur(wall, 9))
    img.alpha_composite(_radial((W, H), (W * 0.40, H * 0.30), H * 0.95,
                                _lighter(AMBER, 0.22), 0.30 + 0.08 * (revision > 1)))
    img.alpha_composite(_radial((W, H), (W * 0.20, H * 0.02), H * 0.9, _lighter(CREAM, 0.12), 0.30))

    # he stands behind the table, so the table crops him at the waist
    _manager(img, W * 0.40, H * 1.28, H * 1.06, rng=rng, pose="crossed")

    layer, d = _layer()
    # the desk: a lit cream top seen from just above, a teal front, an amber band
    d.polygon([(-40, H * 0.752), (W + 40, H * 0.732), (W + 40, H * 0.812), (-40, H * 0.832)],
              fill=_rgba(_mix(CREAM, TEAL, 0.18)))
    d.polygon([(-40, H * 0.812), (W + 40, H * 0.792), (W + 40, H * 0.905), (-40, H * 0.925)],
              fill=_rgba(_mix(NAVY, TEAL, 0.30)))
    d.rectangle([-40, H * 0.905, W + 40, H * 0.945], fill=_rgba(_mix(AMBER, NAVY, 0.25)))
    d.polygon([(-40, H * 0.945), (W + 40, H * 0.925), (W + 40, H), (-40, H)],
              fill=_rgba(_darker(NAVY, 0.55)))
    d.line([(-40, H * 0.812), (W + 40, H * 0.792)], fill=_rgba(_lighter(CREAM, 0.35)),
           width=int(H * 0.004))

    # two microphones on the table, angled up towards him
    for mx, scale, lean, base_y in ((0.245, 1.5, 0.026, 0.798), (0.575, 1.3, -0.022, 0.788)):
        bx, by = W * mx, H * base_y
        tip_x, tip_y = bx + W * lean, H * 0.575
        d.ellipse([bx - H * 0.030 * scale, by - H * 0.010 * scale,
                   bx + H * 0.030 * scale, by + H * 0.016 * scale],
                  fill=_rgba(_darker(NAVY, 0.72)))
        d.line([(bx, by), (tip_x, tip_y)], fill=_rgba(_darker(NAVY, 0.78)),
               width=int(H * 0.014 * scale))
        d.rounded_rectangle([tip_x - H * 0.034 * scale, tip_y - H * 0.100 * scale,
                             tip_x + H * 0.034 * scale, tip_y + H * 0.008 * scale],
                            radius=H * 0.028 * scale, fill=_rgba(CHARCOAL))
        d.rounded_rectangle([tip_x - H * 0.038 * scale, tip_y - H * 0.070 * scale,
                             tip_x + H * 0.038 * scale, tip_y - H * 0.042 * scale],
                            radius=H * 0.010, fill=_rgba(_lighter(CHARCOAL, 0.34)))
        for i in range(4):
            yy = tip_y - H * 0.095 * scale + H * 0.017 * i * scale
            d.line([(tip_x - H * 0.028 * scale, yy), (tip_x + H * 0.028 * scale, yy)],
                   fill=_rgba(_darker(CHARCOAL, 0.45)), width=max(1, int(H * 0.0022)))
    img.alpha_composite(layer)
    return img


def _scene_trophy(scene: dict[str, Any], rng: random.Random) -> Image.Image:
    img = _base(_darker(NAVY, 0.45))
    img.alpha_composite(_vertical_gradient((W, H), _darker(NAVY, 0.60), _mix(NAVY, TEAL, 0.22)))
    img.alpha_composite(_radial((W, H), (W * 0.5, H * 0.22), H * 1.0, _lighter(CREAM, 0.20), 0.50))

    for blur, count, size in ((9, 50, 0.004), (3, 80, 0.007), (0, 70, 0.011)):
        layer, d = _layer()
        for _ in range(count):
            x, y = rng.uniform(0, W), rng.uniform(0, H * 0.88)
            w_, h_ = H * size, H * size * rng.uniform(0.6, 1.5)
            col = rng.choice([AMBER, CREAM, TEAL, WHITE])
            d.rectangle([x, y, x + w_, y + h_], fill=_rgba(col, 240))
        img.alpha_composite(_blur(layer, blur))

    # plinth
    px, py = W * 0.5, H * 0.845
    base_layer, d = _layer()
    d.polygon([(px - W * 0.115, py), (px + W * 0.115, py),
               (px + W * 0.090, H), (px - W * 0.090, H)], fill=_rgba(_darker(NAVY, 0.64)))
    d.rectangle([px - W * 0.115, py - H * 0.030, px + W * 0.115, py],
                fill=_rgba(_darker(NAVY, 0.50)))
    d.line([(px - W * 0.115, py - H * 0.030), (px + W * 0.115, py - H * 0.030)],
           fill=_rgba(_mix(NAVY, TEAL, 0.55)), width=int(H * 0.004))
    img.alpha_composite(base_layer)

    layer, d = _layer()
    gold, gold_dark, gold_light = AMBER, _darker(AMBER, 0.40), _lighter(AMBER, 0.30)
    bowl_w = W * 0.082
    lip = py - H * 0.030 - H * 0.330
    bowl_h = H * 0.215
    foot_y = py - H * 0.030

    # the bowl: one silhouette that narrows from the lip to a rounded base
    def bowl_edge(t: float) -> float:
        return bowl_w * (1 - 0.66 * (t ** 1.45))

    left = [(px - bowl_edge(i / 12), lip + bowl_h * i / 12) for i in range(13)]
    right = [(px + bowl_edge(i / 12), lip + bowl_h * i / 12) for i in range(12, -1, -1)]
    d.polygon(left + right, fill=_rgba(gold))
    shade = [(px + bowl_edge(i / 12) * 0.30, lip + bowl_h * i / 12) for i in range(13)]
    shade += [(px + bowl_edge(i / 12), lip + bowl_h * i / 12) for i in range(12, -1, -1)]
    d.polygon(shade, fill=_rgba(gold_dark))
    highlight = [(px - bowl_edge(i / 12), lip + bowl_h * i / 12) for i in range(13)]
    highlight += [(px - bowl_edge(i / 12) * 0.74, lip + bowl_h * i / 12) for i in range(12, -1, -1)]
    d.polygon(highlight, fill=_rgba(gold_light))
    d.ellipse([px - bowl_w, lip - H * 0.015, px + bowl_w, lip + H * 0.015],
              fill=_rgba(gold_dark))
    d.ellipse([px - bowl_w * 0.86, lip - H * 0.010, px + bowl_w * 0.86, lip + H * 0.008],
              fill=_rgba(_darker(gold_dark, 0.18)))

    # handles, joined to the rim
    for side in (-1, 1):
        hx = px + side * (bowl_w * 1.02)
        d.arc([hx - bowl_w * 0.46, lip + H * 0.004, hx + bowl_w * 0.46, lip + bowl_h * 0.66],
              start=290 if side > 0 else 70, end=70 if side > 0 else 290,
              fill=_rgba(gold), width=int(H * 0.020))

    # stem, knop and foot
    stem_top = lip + bowl_h * 0.97
    d.polygon([(px - bowl_w * 0.20, stem_top), (px + bowl_w * 0.20, stem_top),
               (px + bowl_w * 0.34, foot_y - H * 0.026),
               (px - bowl_w * 0.34, foot_y - H * 0.026)], fill=_rgba(gold))
    d.polygon([(px + bowl_w * 0.04, stem_top), (px + bowl_w * 0.20, stem_top),
               (px + bowl_w * 0.34, foot_y - H * 0.026),
               (px + bowl_w * 0.12, foot_y - H * 0.026)], fill=_rgba(gold_dark))
    d.ellipse([px - bowl_w * 0.26, stem_top - H * 0.014, px + bowl_w * 0.26,
               stem_top + H * 0.014], fill=_rgba(gold_light))
    d.rounded_rectangle([px - bowl_w * 0.72, foot_y - H * 0.030, px + bowl_w * 0.72, foot_y],
                        radius=H * 0.009, fill=_rgba(gold_dark))
    img.alpha_composite(layer)

    # No onlooker. Two figures flanking the cup split the focal point, and one figure
    # at this scale reads as a body with two sticks for arms. The cup alone is the shot.

    return img


# ------------------------------------------------------------------------ render

# Narrative compositions. A scene that describes people doing something is never a
# diagram, however many tactical words it borrows.
_NARRATIVE_KINDS = {
    "crowd": ("crowd", "support", "stand", "fan", "atmosphere", "banner", "scarf"),
    "stadium": ("stadium", "bowl", "floodlit", "arena", "ground", "empty seat"),
    "press": ("press", "microphone", "interview", "conference", "desk", "journalist"),
    "trophy": ("trophy", "celebrat", "confetti", "lift", "winner", "medal"),
    "touchline": ("touchline", "manager", "coach", "dugout", "sideline", "bench"),
}

# A diagram is drawn only when the storyboard asks for one, either with a diagram
# spec or with the word itself. Otherwise a scene about a goalkeeper under pressure
# would come back as a formation chart.
_DIAGRAM_WORDS = ("diagram", "whiteboard", "chalkboard", "tactics board", "chalk")
_BOARD_WORDS = ("whiteboard", "board", "chalk", "diagram", "zone", "pocket")
_PITCH_WORDS = ("pitch", "formation", "lane", "positional", "lineup", "half-space",
                "half space", "players spread")

_SCENES = {
    "touchline": _scene_touchline,
    "crowd": _scene_crowd,
    "stadium": _scene_stadium,
    "board": _scene_board,
    "pitch": _scene_pitch,
    "press": _scene_press,
    "trophy": _scene_trophy,
}


def _kind(scene: dict[str, Any]) -> str:
    """Pick the composition from what the storyboard says the scene is about."""
    # A storyboard written against the shot library names the shot outright, which
    # beats any keyword guess.
    named = str(scene.get("background") or "").strip().lower()
    if named in _SCENES:
        return named
    text = " ".join(
        str(scene.get(key) or "")
        for key in ("background", "visual_description", "title", "illustration_prompt",
                    "on_screen_text", "animation")
    ).lower()
    wants_diagram = bool(scene.get("tactical_diagram")) or any(w in text for w in _DIAGRAM_WORDS)
    if wants_diagram:
        board = sum(text.count(w) for w in _BOARD_WORDS)
        pitch = sum(text.count(w) for w in _PITCH_WORDS)
        return "board" if board >= pitch else "pitch"

    scores = {k: sum(text.count(w) for w in words) for k, words in _NARRATIVE_KINDS.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] > 0 else "touchline"


def scene_kind(scene: dict[str, Any]) -> str:
    return _kind(scene)


def render_scene(
    scene: dict[str, Any],
    *,
    seed: int | str = 0,
    attempt: int = 1,
    style: str = "editorial",
) -> bytes:
    """Draw one storyboard scene and return it as PNG bytes.

    ``attempt`` is the regeneration round. A scene builders may use it to answer the
    inspector's critique, so attempt two is a revision rather than a redraw.
    """
    import io

    scene = {**scene, "_attempt": attempt}
    kind = _kind(scene)
    rng = _rng(kind, seed, scene.get("scene_id") or "", scene.get("title") or "")
    img = _SCENES[kind](scene, rng)
    img = _vignette(img, 0.50)
    img = _grain(img, rng, 6)
    img = img.convert("RGB").resize((WIDTH, HEIGHT), Image.LANCZOS)
    if style == "ink":
        img = _ink_print(img, rng)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()
