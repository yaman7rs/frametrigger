"""Draws the FrameTrigger icon: the stun ring (gold, 5 segments, partly emptied)
with a blue marker at the moment it runs out. Writes icon.png and a multi-size icon.ico."""

import math
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

S = 1024
BG_TOP, BG_BOTTOM = (36, 40, 48), (19, 21, 25)
GOLD, GOLD_DARK, EMPTY = (245, 190, 80), (214, 150, 52), (58, 52, 50)
BLUE, WHITE = (77, 141, 255), (242, 243, 245)


def ring_sector(d, cx, cy, r0, r1, a0, a1, fill):
    """Ring piece between radii r0..r1, angles a0..a1 (deg clockwise from 12 o'clock), straight ends."""
    pts = []
    steps = max(2, int(abs(a1 - a0) / 1.5))
    for i in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        pts.append((cx + r1 * math.sin(a), cy - r1 * math.cos(a)))
    for i in range(steps, -1, -1):
        a = math.radians(a0 + (a1 - a0) * i / steps)
        pts.append((cx + r0 * math.sin(a), cy - r0 * math.cos(a)))
    d.polygon(pts, fill=fill)


def draw(size=S, gaps=True):
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    # rounded-square background with a soft vertical gradient
    grad = Image.new("RGBA", (S, S))
    gd = ImageDraw.Draw(grad)
    for y in range(S):
        t = y / (S - 1)
        gd.line([(0, y), (S, y)], fill=tuple(int(BG_TOP[i] * (1 - t) + BG_BOTTOM[i] * t) for i in range(3)) + (255,))
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle([24, 24, S - 24, S - 24], radius=220, fill=255)
    img.paste(grad, (0, 0), mask)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([24, 24, S - 24, S - 24], radius=220, outline=(60, 66, 78), width=10)
    cx = cy = S / 2
    r0, r1 = 250, 360
    # the emptied part (12 -> 3 o'clock) and the gold part, 5 segments like the game
    ring_sector(d, cx, cy, r0, r1, 0, 360, EMPTY)
    edge = 95
    ring_sector(d, cx, cy, r0, r1, edge, 360, GOLD)
    ring_sector(d, cx, cy, r0 + 0.62 * (r1 - r0), r1, edge, 360, GOLD_DARK)  # a touch of depth
    if gaps:
        for k in range(5):
            a = k * 72
            ring_sector(d, cx, cy, r0 - 4, r1 + 4, a - 2.2, a + 2.2, BG_BOTTOM + (255,))
    # the moment: blue needle from the centre to 12 o'clock, with a glowing tip
    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.ellipse([cx - 70, 90, cx + 70, 230], fill=BLUE + (150,))
    img = Image.alpha_composite(img, glow.filter(ImageFilter.GaussianBlur(28)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([cx - 26, 150, cx + 26, cy], radius=26, fill=BLUE)
    d.ellipse([cx - 58, 108, cx + 58, 224], fill=BLUE, outline=WHITE, width=14)
    d.ellipse([cx - 70, cy - 70, cx + 70, cy + 70], fill=WHITE)
    d.ellipse([cx - 30, cy - 30, cx + 30, cy + 30], fill=BLUE)
    return img.resize((size, size), Image.LANCZOS)


def main(out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    big = draw(256)
    big.save(out / "icon.png")
    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [draw(s, gaps=s >= 32) for s in sizes]
    frames[-1].save(out / "icon.ico", sizes=[(s, s) for s in sizes], append_images=frames[:-1])
    print("wrote", out / "icon.png", out / "icon.ico")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "frametrigger/resources")
