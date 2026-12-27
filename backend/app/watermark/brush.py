"""Brush-mask inpainting for a photo the user owns / has permission for.

The user paints over a mark on their OWN photo (e.g. their old company
logo); this fills the painted area from surrounding pixels. It is not
a detector and makes no claim about whose mark it is -- the rights
gate lives in ``watermark_service`` and must pass before this runs.

OpenCV Telea inpainting when cv2 is installed (it is a declared
dependency); otherwise a Pillow multi-scale blur fill, so the feature
still works -- at lower quality, reported honestly via ``method`` --
instead of failing as "not installed".
"""
from __future__ import annotations

import io
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

MAX_MASK_COVERAGE = 0.40  # painting over >40% destroys the photo


def mask_from_strokes(size, strokes) -> Image.Image:
    """Brush strokes -> L mask (255 = fill this). Two stroke shapes:
    pixel form {"points": [[x, y], ...], "radius": px}, and the
    frontend form {"points": [{"x": 0..1, "y": 0..1}, ...],
    "radius": fraction-of-width} (normalised, rasterised at full
    size here). Radius clamped 2..200px after conversion."""
    if not strokes:
        raise ValueError("Paint over the mark first — no brush strokes given.")
    mask = Image.new("L", size, 0)
    draw = ImageDraw.Draw(mask)
    painted = False
    for stroke in strokes:
        if not isinstance(stroke, dict):
            raise ValueError("Each brush stroke must be an object with points.")
        points = stroke.get("points") or []
        pts = []
        for p in points:
            try:
                if isinstance(p, dict):
                    x, y = float(p["x"]), float(p["y"])
                else:
                    x, y = float(p[0]), float(p[1])
            except (TypeError, ValueError, IndexError, KeyError):
                raise ValueError("Brush points must be [x, y] numbers.")
            pts.append((x, y))
        if not pts:
            continue
        try:
            radius = float(stroke.get("radius") or 24)
        except (TypeError, ValueError):
            raise ValueError("Brush radius must be a number.")
        # Frontend normalised form: points in 0..1 and radius a
        # fraction of the width. Pixel form has radius >= 2.
        if radius <= 1.0 and all(0.0 <= x <= 1.0 and 0.0 <= y <= 1.0
                                 for x, y in pts):
            pts = [(x * size[0], y * size[1]) for x, y in pts]
            radius = radius * size[0]
        radius = max(2.0, min(200.0, radius))
        if len(pts) == 1:
            x, y = pts[0]
            draw.ellipse([x - radius, y - radius, x + radius, y + radius],
                         fill=255)
        else:
            draw.line(pts, fill=255, width=int(radius * 2), joint="curve")
            for x, y in (pts[0], pts[-1]):
                draw.ellipse([x - radius, y - radius,
                              x + radius, y + radius], fill=255)
        painted = True
    if not painted:
        raise ValueError("Paint over the mark first — no brush strokes given.")
    return mask


def coerce_mask(mask, size, strokes=None) -> Image.Image:
    """Mask from strokes, PNG/JPEG bytes, a path, or a PIL image.
    Size must match the photo exactly (a scaled mask would fill the
    wrong place); empty and oversized masks are rejected."""
    if strokes is not None:
        img = mask_from_strokes(size, strokes)
    elif isinstance(mask, Image.Image):
        img = mask
    elif isinstance(mask, (bytes, bytearray)):
        try:
            img = Image.open(io.BytesIO(bytes(mask)))
            img.load()
        except Exception:
            raise ValueError("That brush mask is not a readable image.")
    elif isinstance(mask, (str, Path)):
        img = Image.open(mask)
        img.load()
    else:
        raise ValueError("Paint over the mark first — no brush mask given.")
    img = img.convert("L")
    if img.size != tuple(size):
        raise ValueError(
            f"Brush mask is {img.width}x{img.height} but the photo is "
            f"{size[0]}x{size[1]}; paint on the photo at its real size.")
    # Slight dilation so anti-aliased mark edges are covered too.
    img = img.point(lambda v: 255 if v > 40 else 0)
    img = img.filter(ImageFilter.MaxFilter(5))
    covered = sum(1 for v in img.tobytes() if v) / max(1, img.width * img.height)
    if covered <= 0:
        raise ValueError("Paint over the mark first — the brush area is empty.")
    if covered > MAX_MASK_COVERAGE:
        raise ValueError(
            "That paints over more than 40% of the photo, which would "
            "destroy it. Paint only over the mark itself.")
    img.info["coverage"] = covered
    return img


def inpaint_brush(image: Image.Image, mask: Image.Image):
    """(filled RGB image, method). cv2 Telea preferred; Pillow
    multi-scale blur fill as the no-cv2 fallback."""
    img = image.convert("RGB")
    try:
        import cv2
        import numpy as np
        bgr = cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)
        m = np.asarray(mask)
        cleaned = cv2.inpaint(bgr, m, 4, cv2.INPAINT_TELEA)
        return Image.fromarray(cv2.cvtColor(cleaned, cv2.COLOR_BGR2RGB)), \
            "opencv_inpaint"
    except Exception:
        pass
    # Pillow fallback: fill from progressively blurred copies. Each
    # pass only writes still-masked pixels, so detail near the edge
    # comes from a light blur and the centre from a heavy one.
    result = img.copy()
    remaining = mask.copy()
    for radius in (2, 6, 16, 40, 90):
        blurred = result.filter(ImageFilter.GaussianBlur(radius))
        # Shrink the remaining mask: border pixels take this pass.
        shrunk = remaining.filter(ImageFilter.MinFilter(9))
        from PIL import ImageChops
        band = ImageChops.subtract(remaining, shrunk)  # this pass's ring
        result.paste(blurred, (0, 0), band)
        remaining = shrunk
        if not any(remaining.tobytes()):
            break
    if any(remaining.tobytes()):
        result.paste(img.filter(ImageFilter.GaussianBlur(120)),
                     (0, 0), remaining)
    return result, "pillow_blur_fill"
