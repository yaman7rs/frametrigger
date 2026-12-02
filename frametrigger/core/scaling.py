"""Move a setup made on one screen size to another of the same shape.

Games scale their HUD with the resolution, so a 1920x1080 setup works on
2560x1440 after scaling every position, size and picture by 4/3.
"""

from __future__ import annotations

import copy
import io

from PIL import Image

from frametrigger.profiles.model import SetupBundle


def same_shape(a, b) -> bool:
    return abs(a[0] / a[1] - b[0] / b[1]) < 0.01


def _resize_png(data: bytes, size: tuple[int, int]) -> bytes:
    img = Image.open(io.BytesIO(data)).convert("RGB").resize(size, Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def fit_bundle_to_screen(bundle: SetupBundle, screen: tuple[int, int]) -> tuple[SetupBundle, str]:
    """Returns (bundle for this screen, note). Raises ValueError if the shapes differ."""
    src = tuple(bundle.setup.screen)
    dst = tuple(screen)
    if src == dst:
        return bundle, ""
    if not same_shape(src, dst):
        raise ValueError(f"This setup was made on a {src[0]}x{src[1]} screen and yours is "
                         f"{dst[0]}x{dst[1]} (a different shape). Please set it up again on this PC.")
    sx, sy = dst[0] / src[0], dst[1] / src[1]
    b = copy.deepcopy(bundle)
    s = b.setup
    x, y, w, h = s.region
    s.region = [round(x * sx), round(y * sy), max(4, round(w * sx)), max(4, round(h * sy))]
    nw, nh = s.region[2], s.region[3]
    if s.ring:
        s.ring.cx, s.ring.cy = s.ring.cx * sx, s.ring.cy * sy
        s.ring.radius, s.ring.thickness = s.ring.radius * sx, max(1.0, s.ring.thickness * sx)
    if s.bar:
        s.bar.target_x = round(s.bar.target_x * sx)
    for name in ("ring.png", "track.png", "cue.png"):
        if name in b.images:
            b.images[name] = _resize_png(b.images[name], (nw, nh))
    if "marker.png" in b.images:
        m = Image.open(io.BytesIO(b.images["marker.png"]))
        size = (min(nw, max(2, round(m.width * sx))), min(nh, max(2, round(m.height * sy))))
        b.images["marker.png"] = _resize_png(b.images["marker.png"], size)
    s.screen = [dst[0], dst[1]]
    return b, f"Scaled from {src[0]}x{src[1]} to {dst[0]}x{dst[1]}."
