"""Conservative photo enhancement for brochure copies (Track E).

Applied only to the brochure copy of a photo (never to the stored
original), and only when the org/brochure enhancement toggle is on.
Every step is deliberately mild and capped so a good photo stays a
good photo:

- EXIF orientation fix (when the caller supplies the orientation tag;
  the stored working copies are already transposed at upload, so this
  is normally a no-op -- it exists for candidate/original files that
  bypass upload processing).
- Auto exposure/contrast: a percentile stretch on luminance with the
  gain capped at 1.30x and the black-point shift capped at 18 levels;
  applied only when the photo actually looks flat or badly exposed.
- Light denoise: fastNlMeansDenoisingColored at low strength (h=3).
- Mild unsharp mask (amount 0.35).

Geometry is untouched: output dimensions equal input dimensions
(except the EXIF transpose itself, which only fires for rotated
sources and swaps width/height exactly as the orientation tag
requires). No warping, no cropping, no resizing.
"""
from __future__ import annotations

import cv2
import numpy as np

DEFAULT_OPTIONS = {"exif": True, "exposure": True, "denoise": True,
                   "sharpen": True}

# EXIF orientation -> cv2 operation. 1 = normal.
_EXIF_OPS = {
    2: ("flip_h",),
    3: ("rot180",),
    4: ("flip_v",),
    5: ("transpose",),
    6: ("rot90cw",),
    7: ("transverse",),
    8: ("rot90ccw",),
}


def _apply_exif(bgr: np.ndarray, orientation: int) -> np.ndarray:
    ops = _EXIF_OPS.get(int(orientation or 1))
    if not ops:
        return bgr
    op = ops[0]
    if op == "flip_h":
        return cv2.flip(bgr, 1)
    if op == "flip_v":
        return cv2.flip(bgr, 0)
    if op == "rot180":
        return cv2.rotate(bgr, cv2.ROTATE_180)
    if op == "rot90cw":
        return cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)
    if op == "rot90ccw":
        return cv2.rotate(bgr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    if op == "transpose":
        return cv2.transpose(bgr)
    if op == "transverse":
        return cv2.flip(cv2.transpose(bgr), 0)
    return bgr


def _exposure(bgr: np.ndarray) -> tuple[np.ndarray, bool]:
    """Capped percentile stretch on luminance. Returns (out, applied)."""
    ycrcb = cv2.cvtColor(bgr, cv2.COLOR_BGR2YCrCb)
    y = ycrcb[:, :, 0]
    p1, p99 = np.percentile(y, (1, 99))
    span = float(p99 - p1)
    if span <= 1.0:
        return bgr, False
    # Gain that would spread p1..p99 across ~230 levels, capped.
    gain = float(np.clip(230.0 / span, 1.0, 1.30))
    # Black-point shift toward 8, capped at +-18 levels.
    shift = float(np.clip(8.0 - p1 * gain, -18.0, 18.0))
    mean_y = float(np.mean(y))
    # Only touch photos that look flat or badly exposed; a well-exposed
    # photo (wide span, mid mean) is left exactly as-is.
    if gain <= 1.03 and abs(shift) <= 4.0:
        return bgr, False
    if span >= 200.0 and 90.0 <= mean_y <= 175.0 and gain <= 1.08:
        return bgr, False
    y2 = np.clip(y.astype(np.float32) * gain + shift, 0, 255).astype(np.uint8)
    ycrcb[:, :, 0] = y2
    return cv2.cvtColor(ycrcb, cv2.COLOR_YCrCb2BGR), True


def _denoise(bgr: np.ndarray) -> np.ndarray:
    return cv2.fastNlMeansDenoisingColored(bgr, None, 3, 3, 7, 21)


def _sharpen(bgr: np.ndarray) -> np.ndarray:
    blur = cv2.GaussianBlur(bgr, (0, 0), sigmaX=1.0)
    return cv2.addWeighted(bgr, 1.35, blur, -0.35, 0)


def enhance_image(bgr: np.ndarray, options: dict | None = None,
                  exif_orientation: int = 1) -> tuple[np.ndarray, list[str]]:
    """Enhance a BGR photo conservatively.

    Returns ``(out, applied)`` where ``applied`` lists the steps that
    actually changed pixels (subset of ["exif", "exposure", "denoise",
    "sharpen"]). The input array is never modified. Output shape
    equals input shape unless an EXIF transpose (orientations 5-8)
    swaps width/height.
    """
    opts = {**DEFAULT_OPTIONS, **(options or {})}
    if bgr is None or bgr.ndim != 3 or bgr.shape[2] < 3:
        raise ValueError("enhance_image needs a colour (BGR) image")
    out = bgr[:, :, :3].copy()
    applied: list[str] = []
    if opts.get("exif") and int(exif_orientation or 1) != 1:
        out = _apply_exif(out, exif_orientation)
        applied.append("exif")
    if opts.get("exposure"):
        out, did = _exposure(out)
        if did:
            applied.append("exposure")
    if opts.get("denoise"):
        out = _denoise(out)
        applied.append("denoise")
    if opts.get("sharpen"):
        out = _sharpen(out)
        applied.append("sharpen")
    return out, applied


def read_exif_orientation(path) -> int:
    """EXIF orientation tag of a file (1 when absent/unreadable)."""
    try:
        from PIL import Image
        with Image.open(path) as img:
            exif = img.getexif()
            return int(exif.get(274, 1) or 1) if exif else 1
    except Exception:
        return 1
