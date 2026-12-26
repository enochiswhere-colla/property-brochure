from __future__ import annotations

import hashlib
import os
import time as _time
from pathlib import Path
from typing import Iterable, Optional, Tuple, Union

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

ImageLike = Union[str, Path, np.ndarray, Image.Image]
Rect = Tuple[int, int, int, int]  # x, y, width, height

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}

# Bump whenever cleaning behaviour changes so cached cleans from older
# engines are never reused with new confidence semantics.
CLEAN_ENGINE_VERSION = "verify2-migan"

# Remnant score (0..1) above this after a clean counts as "watermark still
# visible" and triggers another expand + re-clean iteration.
REMNANT_THRESHOLD = 0.25
MAX_VERIFY_ITERATIONS = 3
# Hard cap applied when remnants persist after the last iteration: keeps the
# result below the brochure 0.65 auto-accept gate so before/after is shown.
REMNANT_CONFIDENCE_CAP = 0.60


def _to_bgr_and_alpha(image: ImageLike) -> tuple[np.ndarray, Optional[np.ndarray]]:
    """Return an OpenCV BGR image and optional alpha channel."""
    if isinstance(image, (str, Path)):
        data = cv2.imread(str(image), cv2.IMREAD_UNCHANGED)
        if data is None:
            raise ValueError(f"Could not read image: {image}")
    elif isinstance(image, Image.Image):
        arr = np.array(image.convert("RGBA"))
        return cv2.cvtColor(arr[:, :, :3], cv2.COLOR_RGB2BGR), arr[:, :, 3]
    elif isinstance(image, np.ndarray):
        data = image
    else:
        raise TypeError("image must be a path, PIL Image, or numpy array")

    if data.ndim == 2:
        return cv2.cvtColor(data, cv2.COLOR_GRAY2BGR), None
    if data.ndim == 3 and data.shape[2] == 3:
        return data.copy(), None
    if data.ndim == 3 and data.shape[2] == 4:
        return data[:, :, :3].copy(), data[:, :, 3].copy()
    raise ValueError("Unsupported image shape")


def _from_bgr_and_alpha(bgr: np.ndarray, alpha: Optional[np.ndarray]) -> np.ndarray:
    if alpha is None:
        return bgr
    return np.dstack([bgr, alpha])


def load_image(path: str | Path) -> np.ndarray:
    """Load an image as an OpenCV array (BGR or BGRA)."""
    data = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if data is None:
        raise ValueError(f"Could not read image: {path}")
    return data


def save_image(image: np.ndarray, path: str | Path, quality: int = 95) -> Path:
    """Save an OpenCV BGR/BGRA image to disk."""
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    ext = out.suffix.lower()
    if ext in {".jpg", ".jpeg"}:
        ok = cv2.imwrite(str(out), image, [cv2.IMWRITE_JPEG_QUALITY, int(quality)])
    elif ext == ".webp":
        ok = cv2.imwrite(str(out), image, [cv2.IMWRITE_WEBP_QUALITY, int(quality)])
    else:
        ok = cv2.imwrite(str(out), image)
    if not ok:
        raise ValueError(f"Could not write image: {path}")
    return out


def make_rect_mask(shape: tuple[int, int] | tuple[int, int, int], rect: Rect) -> np.ndarray:
    """Create a mask where the rectangle is marked for removal."""
    h, w = int(shape[0]), int(shape[1])
    x, y, rw, rh = [int(v) for v in rect]
    x0 = max(0, min(w, x))
    y0 = max(0, min(h, y))
    x1 = max(0, min(w, x + rw))
    y1 = max(0, min(h, y + rh))
    mask = np.zeros((h, w), dtype=np.uint8)
    if x1 > x0 and y1 > y0:
        mask[y0:y1, x0:x1] = 255
    return mask


def normalize_mask(mask: ImageLike, shape: tuple[int, int], dilate: int = 2) -> np.ndarray:
    """Load/resize/threshold a mask so nonzero pixels mean 'remove here'."""
    h, w = int(shape[0]), int(shape[1])
    if isinstance(mask, (str, Path)):
        m = cv2.imread(str(mask), cv2.IMREAD_UNCHANGED)
        if m is None:
            raise ValueError(f"Could not read mask: {mask}")
    elif isinstance(mask, Image.Image):
        m = np.array(mask.convert("RGBA"))
        # Prefer alpha if the mask was drawn on transparency; otherwise use brightness.
        if np.any(m[:, :, 3] < 255) and np.any(m[:, :, 3] > 0):
            m = m[:, :, 3]
        else:
            m = cv2.cvtColor(m[:, :, :3], cv2.COLOR_RGB2GRAY)
    elif isinstance(mask, np.ndarray):
        m = mask
    else:
        raise TypeError("mask must be a path, PIL Image, or numpy array")

    if m.ndim == 3:
        if m.shape[2] == 4 and np.any(m[:, :, 3] > 0) and np.any(m[:, :, 3] < 255):
            m = m[:, :, 3]
        else:
            m = cv2.cvtColor(m[:, :, :3], cv2.COLOR_BGR2GRAY)
    if m.shape[:2] != (h, w):
        m = cv2.resize(m, (w, h), interpolation=cv2.INTER_NEAREST)
    _, m = cv2.threshold(m, 10, 255, cv2.THRESH_BINARY)
    if dilate and int(dilate) > 0:
        size = int(dilate) * 2 + 1
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
        m = cv2.dilate(m, kernel, iterations=1)
    return m.astype(np.uint8)


def _solid_fill(bgr: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Fill masked area with the median colour around its border. Good for plain backgrounds."""
    result = bgr.copy()
    # Border = dilated mask minus mask.
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    border = cv2.dilate(mask, kernel, iterations=1)
    border = cv2.bitwise_and(border, cv2.bitwise_not(mask))
    pixels = bgr[border > 0]
    if len(pixels) == 0:
        pixels = bgr[mask == 0]
    if len(pixels) == 0:
        return result
    colour = np.median(pixels, axis=0).astype(np.uint8)
    result[mask > 0] = colour
    # Soften the seam a little.
    blurred = cv2.GaussianBlur(result, (0, 0), sigmaX=1.2)
    seam = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)), iterations=1)
    result[seam > 0] = blurred[seam > 0]
    return result


def remove_watermark(
    image: ImageLike,
    mask: ImageLike,
    method: str = "telea",
    radius: int = 3,
    dilate: int = 2,
) -> np.ndarray:
    """
    Remove the masked area and rebuild the background under it.

    method:
      - "telea": fast OpenCV inpainting, good default
      - "ns": Navier-Stokes inpainting, sometimes smoother on edges
      - "solid": fill with nearby median colour, best for white/plain product photos
      - "ai" / "lama": LaMa AI inpainting for hard watermarks (needs AI setup once)
      - "migan": MI-GAN AI inpainting (second engine, ~27 MB model)
      - "ai-best": auto-select across LaMa / MI-GAN / unblend+engine,
        verified per candidate (no remnant + no tone patch)
    """
    bgr, alpha = _to_bgr_and_alpha(image)
    method = (method or "telea").lower()
    # AI benefits from a slightly wider mark so faint watermark edges are included.
    effective_dilate = max(int(dilate), 5) if method in {"ai", "lama", "migan", "ai-best"} else int(dilate)
    m = normalize_mask(mask, bgr.shape[:2], dilate=effective_dilate)
    if not np.any(m):
        return _from_bgr_and_alpha(bgr, alpha)

    radius = max(1, min(30, int(radius)))
    if method in {"ai", "lama"}:
        from .ai import remove_watermark_ai

        cleaned = remove_watermark_ai(bgr, m)
    elif method == "migan":
        from .ai import remove_watermark_migan

        cleaned = remove_watermark_migan(bgr, m)
    elif method == "ai-best":
        from .ai import clean_best

        cleaned, _cb = clean_best(bgr, m)
    elif method == "solid":
        cleaned = _solid_fill(bgr, m)
    elif method == "ns":
        cleaned = cv2.inpaint(bgr, m, radius, cv2.INPAINT_NS)
    else:
        cleaned = cv2.inpaint(bgr, m, radius, cv2.INPAINT_TELEA)
    return _from_bgr_and_alpha(cleaned, alpha)


def remove_with_rect(
    image: ImageLike,
    rect: Rect,
    method: str = "telea",
    radius: int = 3,
    dilate: int = 2,
) -> np.ndarray:
    """Remove a rectangular watermark area, e.g. rect=(x, y, width, height)."""
    bgr, _ = _to_bgr_and_alpha(image)
    mask = make_rect_mask(bgr.shape, rect)
    return remove_watermark(image, mask, method=method, radius=radius, dilate=dilate)


def _dilate(mask: np.ndarray, px: int) -> np.ndarray:
    if px <= 0:
        return mask
    size = int(px) * 2 + 1
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size))
    return cv2.dilate(mask, kernel, iterations=1)


def mask_detail(bgr: np.ndarray, mask: np.ndarray) -> dict:
    """How hard is the scene under/around the mask?

    gradient_density: mean Sobel magnitude inside the mask (detail the
    inpaint must rebuild). border_std: colour spread of the ring around the
    mask (busy backgrounds rebuild badly with Fast inpaint). fill_ratio:
    mask pixels over the mask bounding-box area — a diagonal text line is
    sparse inside a big box, which is how diagonal masks are recognised.
    """
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    inside = mask > 0
    n_in = int(np.count_nonzero(inside))
    ring = cv2.bitwise_and(_dilate(mask, 8), cv2.bitwise_not(mask)) > 0
    # Scene detail is measured in the ring AROUND the mask, not inside it:
    # inside gradients are mostly the mark's own lettering, which would
    # make every badge look "detailed". The ring is the scene the fill
    # must rebuild and match.
    gradient_density = float(np.mean(mag[ring])) if np.count_nonzero(ring) >= 20 else 0.0
    border_std = float(np.mean(np.std(bgr[ring].astype(np.float32), axis=0))) if np.count_nonzero(ring) >= 20 else 999.0
    ys, xs = np.where(inside)
    if len(xs):
        bbox_area = float((xs.max() - xs.min() + 1) * (ys.max() - ys.min() + 1))
        fill_ratio = n_in / max(1.0, bbox_area)
        bbox_frac = bbox_area / float(mask.size)
    else:
        fill_ratio, bbox_frac = 1.0, 0.0
    return {
        "gradient_density": round(gradient_density, 2),
        "border_std": round(border_std, 2),
        "fill_ratio": round(float(fill_ratio), 3),
        "bbox_frac": round(float(bbox_frac), 4),
        "coverage": round(n_in / float(mask.size), 4),
        "mask_pixels": n_in,
    }


def choose_clean_method(bgr: np.ndarray, mask: np.ndarray, regions, prefer: str = "auto",
                        ai_ready: bool | None = None) -> tuple[str, dict]:
    """Pick LaMa AI for hard masks, Fast OpenCV only for easy ones.

    Hard = any of: text/diagonal mask (a text region, or a sparse mask in a
    large bounding box), large mask, mask crossing detailed scene
    (gradient density / busy border). Returns (method, detail) where detail
    carries hard/ai_recommended/reasons for honest reporting. When a hard
    mask meets a missing AI model, Fast is used but ai_recommended=True so
    callers can surface "AI clean recommended — download in Settings".
    """
    prefer = (prefer or "auto").lower()
    detail = mask_detail(bgr, mask)
    h, w = bgr.shape[:2]
    reasons: list[str] = []
    # Stroke-like text (letter shapes, mask sparse inside its box) is hard:
    # Fast inpaint smears lettering. A compact filled badge that merely
    # contains text is not stroke-like — its mask fills the box.
    for r in regions or []:
        if getattr(r, "kind", "") != "text":
            continue
        box = mask[r.y : r.y + r.h, r.x : r.x + r.w]
        fill = float(np.count_nonzero(box)) / max(1.0, float(box.size))
        if fill < 0.6:
            reasons.append("text strokes")
            break
    if detail["fill_ratio"] < 0.35 and detail["bbox_frac"] > 0.02:
        reasons.append("diagonal/sparse mask")
    if detail["gradient_density"] > 18.0:
        reasons.append("mask crosses detailed scene")
    if detail["border_std"] > 18.0 and detail["coverage"] > 0.004:
        reasons.append("busy background around mask")
    # Large masks are hard when there is any structure to rebuild; a large
    # mask over a truly flat area is exactly what Fast solid-fill does best.
    if detail["coverage"] > 0.008 and (detail["border_std"] > 12.0 or detail["gradient_density"] > 10.0):
        reasons.append("large mask over structure")
    if detail["coverage"] > 0.05:
        reasons.append("very large mask")
    # Compact corner badge on a calm surround is Fast territory
    # even though it contains lettering: solid/telea rebuilds flat
    # sky/wall exactly, AI only adds seconds (verify-loop case).
    if (detail["coverage"] <= 0.04 and detail["border_std"] <= 16.0
            and detail["gradient_density"] <= 14.0):
        _ys, _xs = np.where(mask > 0)
        if len(_xs) and (_xs.max() < 0.35 * w or _xs.min() > 0.65 * w) \
                and (_ys.max() < 0.35 * h or _ys.min() > 0.65 * h):
            reasons = [r for r in reasons
                       if r not in ("text strokes", "large mask over structure",
                                    "busy background around mask")]
    hard = bool(reasons)
    engines: dict = {}
    if ai_ready is None:
        try:
            from .ai import engines_status

            engines = engines_status()
            ai_ready = bool(engines.get("ready"))
        except Exception:
            ai_ready = False
    detail.update({"hard": hard, "reasons": reasons, "ai_ready": bool(ai_ready),
                   "ai_recommended": bool(hard and not ai_ready),
                   "lama_ready": bool((engines.get("lama") or {}).get("ready")),
                   "migan_ready": bool((engines.get("migan") or {}).get("ready"))})
    if prefer == "migan":
        return ("migan" if detail["migan_ready"] else "telea"), detail
    if prefer in {"ai", "lama", "ai-best"}:
        return ("ai" if ai_ready else "telea"), detail
    if prefer in {"fast", "telea"}:
        return ("solid" if detail["border_std"] < 12 else "telea"), detail
    if hard and ai_ready:
        return "ai", detail
    return ("solid" if detail["border_std"] < 12 else "telea"), detail


def edge_aware_dilate(bgr: np.ndarray, mask: np.ndarray, base_px: int = 2,
                      is_text: bool = False, is_jpeg: bool = False) -> np.ndarray:
    """Grow the mask enough to swallow anti-aliased edges and halos.

    2px base, +2px for text strokes, +1px for JPEG inputs (compression
    ringing spreads the mark). Then, within a 3px ring, also absorb pixels
    with strong gradients — those are the faint halo fringe a plain
    dilation of the same size would leave behind.
    """
    px = int(base_px) + (2 if is_text else 0) + (1 if is_jpeg else 0)
    px = max(2, min(6, px))
    grown = _dilate(mask, px)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    ring = cv2.bitwise_and(_dilate(grown, 3), cv2.bitwise_not(grown))
    halo = np.where((ring > 0) & (mag > 60.0), 255, 0).astype(np.uint8)
    return cv2.bitwise_or(grown, halo)


def _fill_enclosed(crop: np.ndarray, max_frac: float = 1.0) -> np.ndarray:
    """Fill enclosed holes in a binary crop (flood from the border).

    max_frac caps hole size relative to the crop: letter counters are
    tiny, but a scene outline (house walls) encloses a huge interior
    that must never be swallowed as suspect.
    """
    inv = np.where(crop > 0, 0, 255).astype(np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(inv, connectivity=4)
    out = crop.copy()
    h, w = crop.shape
    limit = max(30, int(crop.size * max_frac))
    for i in range(1, count):
        x, y, bw, bh, area = [int(v) for v in stats[i]]
        if area > limit:
            continue
        if not (x == 0 or y == 0 or x + bw >= w or y + bh >= h):
            out[labels == i] = 255
    return out


def suspect_mask(bgr: np.ndarray, regions, reference_mask: np.ndarray | None = None) -> np.ndarray:
    """Pixels inside confirmed region boxes that look like overlay mark.

    Detector-independent safety net for under-masked marks (e.g. a faint
    white logo whose silhouette the stroke mask only partly covers):
    within each confident region box, pixels that stand out from a blurred
    background estimate (soft diff > 12) or sit on a whiteness plateau
    above the box's border ring, closed and hole-filled so a silhouette
    interior is included, not just its edges. Boxes whose suspect area
    would exceed 60% of the box are skipped as too noisy.
    """
    h, w = bgr.shape[:2]
    blur = cv2.GaussianBlur(bgr, (0, 0), sigmaX=max(4.0, min(h, w) / 60.0))
    soft = np.where(np.max(cv2.absdiff(bgr, blur), axis=2) > 12, 255, 0).astype(np.uint8)
    suspect = np.zeros((h, w), dtype=np.uint8)
    for r in regions or []:
        if float(getattr(r, "confidence", 0.0)) < 0.55:
            continue
        pad_x, pad_y = max(4, int(0.06 * r.w)), max(4, int(0.06 * r.h))
        x0, y0 = max(0, r.x - pad_x), max(0, r.y - pad_y)
        x1, y1 = min(w, r.x + r.w + pad_x), min(h, r.y + r.h + pad_y)
        if x1 - x0 < 8 or y1 - y0 < 8:
            continue
        cand = cv2.morphologyEx(soft[y0:y1, x0:x1], cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        cand = _fill_enclosed(cand, max_frac=0.02)
        if reference_mask is not None:
            # Complete under-masked strokes only: scene edges far from any
            # detected stroke (roof lines, window frames inside a big
            # diagonal-text box) are not suspect.
            near = _dilate(reference_mask[y0:y1, x0:x1], 6)
            cand = cv2.bitwise_and(cand, near)
        if np.count_nonzero(cand) > 0.45 * cand.size:
            continue
        suspect[y0:y1, x0:x1] = cv2.bitwise_or(suspect[y0:y1, x0:x1], cand)
    # Region-independent overlay pass: a semi-transparent white mark is a
    # local whiteness bump over its surroundings (visible even where the
    # scene itself is white, because the bump is relative to a wide blur).
    # This catches silhouettes no region box covered -- but suspect
    # pixels may only EXTEND a confirmed detection, never invent one:
    # a bump component with no detection support nearby must pass a
    # strict bump bar on its own, and total suspect growth is capped.
    bump_raw = bump_suspect(bgr)
    bmap = bump_map(bgr)
    bump = np.zeros((h, w), dtype=np.uint8)
    ref_dil = _dilate(reference_mask, 14) if reference_mask is not None else None
    n_b, lab_b, stats_b, _ = cv2.connectedComponentsWithStats(bump_raw, connectivity=8)
    for i in range(1, n_b):
        _bx, _by, _bbw, _bbh = [int(v) for v in stats_b[i][:4]]
        comp = np.zeros((h, w), np.uint8)
        comp[_by:_by + _bbh, _bx:_bx + _bbw] = np.where(
            lab_b[_by:_by + _bbh, _bx:_bx + _bbw] == i, 255, 0).astype(np.uint8)
        area = int(stats_b[i][4])
        supported = ref_dil is not None and np.any(cv2.bitwise_and(comp, ref_dil))
        if not supported and reference_mask is not None:
            # Suspect pixels may only EXTEND a confirmed detection.
            # A strict-bump component far from every detected pixel
            # (white cloud opposite a corner badge) is scene, however
            # strong its whiteness bump: repainting it is damage.
            _near_ref = _dilate(reference_mask, max(24, int(0.12 * min(h, w))))
            if not np.any(cv2.bitwise_and(comp, _near_ref)):
                continue
        if not supported:
            inner = cv2.erode(comp[_by:_by + _bbh, _bx:_bx + _bbw],
                              np.ones((7, 7), np.uint8))
            inner_mean = float(np.mean(bmap[_by:_by + _bbh, _bx:_bx + _bbw][inner > 0])) if np.count_nonzero(inner) >= 50 else 0.0
            strict = (
                float(np.mean(bmap[comp > 0])) >= 14.0
                and inner_mean >= 10.0
                and area <= 0.05 * h * w
            )
            if not strict:
                continue
        bump = cv2.bitwise_or(bump, comp)
    suspect = cv2.bitwise_or(suspect, bump)
    # Body expansion: bump lettering sits inside a badge body that does
    # not itself trip the bump test (blue badge, white letters). Grow
    # each bump component into connected pixels matching the dominant
    # colour of its immediate surround, capped at 4x the component area.
    count, labels, stats, _ = cv2.connectedComponentsWithStats(bump, connectivity=8)
    for i in range(1, count):
        _cx, _cy, _cbw, _cbh, area = [int(v) for v in stats[i]]
        if area < 100:
            continue
        # ROI around the component (Track L: full-frame dist +
        # components per bump comp was 7.6s on c1). Expansion is
        # capped at 3x area, so a margin of comp size suffices.
        _mgn = int(max(_cbw, _cbh) * 0.75) + 16
        _rx0, _ry0 = max(0, _cx - _mgn), max(0, _cy - _mgn)
        _rx1, _ry1 = min(w, _cx + _cbw + _mgn), min(h, _cy + _cbh + _mgn)
        comp_roi = np.where(
            labels[_ry0:_ry1, _rx0:_rx1] == i, 255, 0).astype(np.uint8)
        ring = cv2.bitwise_and(_dilate(comp_roi, 8), cv2.bitwise_not(comp_roi))
        ring_px = bgr[_ry0:_ry1, _rx0:_rx1][ring > 0]
        if len(ring_px) < 30:
            continue
        dominant = np.median(ring_px, axis=0).astype(np.float32)
        # Only coloured badge bodies expand; a near-white/gray surround is
        # scene wall, and expanding into it would inpaint the room.
        dom_hsv = cv2.cvtColor(dominant.reshape(1, 1, 3).astype(np.uint8), cv2.COLOR_BGR2HSV)[0, 0]
        if int(dom_hsv[1]) < 60:
            continue
        _roi_bgr = bgr[_ry0:_ry1, _rx0:_rx1]
        dist = np.max(np.abs(_roi_bgr.astype(np.float32) - dominant), axis=2)
        cand = np.where(dist < 40, 255, 0).astype(np.uint8)
        n2, lab2, stats2, _ = cv2.connectedComponentsWithStats(cand, connectivity=8)
        near = _dilate(comp_roi, 3)
        added = 0
        for j in range(1, n2):
            piece_area = int(stats2[j][4])
            if added + piece_area > 3 * area:
                continue
            _px, _py, _pbw, _pbh = [int(v) for v in stats2[j][:4]]
            piece = np.zeros(cand.shape, np.uint8)
            piece[_py:_py + _pbh, _px:_px + _pbw] = np.where(
                lab2[_py:_py + _pbh, _px:_px + _pbw] == j, 255, 0).astype(np.uint8)
            if not np.any(cv2.bitwise_and(piece, near)):
                continue
            suspect[_ry0:_ry1, _rx0:_rx1] = cv2.bitwise_or(
                suspect[_ry0:_ry1, _rx0:_rx1], piece)
            added += piece_area
    # Growth cap: suspect refines the confirmed silhouette; it must
    # not outgrow the detection it extends. Drop the components
    # with the weakest detection support until under the cap.
    if reference_mask is not None:
        ref_px = int(np.count_nonzero(reference_mask))
        cap = int(max(1.8 * ref_px, ref_px + 0.015 * h * w))
        if int(np.count_nonzero(suspect)) > cap:
            ref_near = _dilate(reference_mask, 6)
            n_s, lab_s, stats_s, _ = cv2.connectedComponentsWithStats(suspect, connectivity=8)
            ranked = []
            for i in range(1, n_s):
                comp = np.where(lab_s == i, 255, 0).astype(np.uint8)
                support_px = int(np.count_nonzero(cv2.bitwise_and(comp, ref_near)))
                ranked.append((support_px, float(np.mean(bmap[comp > 0])) if np.any(comp) else 0.0, i))
            ranked.sort(reverse=True)
            kept_s = np.zeros((h, w), dtype=np.uint8)
            total = 0
            for _sup, _bm, i in ranked:
                area_i = int(stats_s[i][4])
                if total + area_i > cap:
                    if total == 0:
                        # One giant component (c1: suspect = 32% of
                        # frame) must not bypass the cap: keep only
                        # its detection-supported part.
                        _comp_i = np.where(lab_s == i, 255, 0).astype(np.uint8)
                        _sup_i = cv2.bitwise_and(_comp_i, _dilate(reference_mask, 10))
                        if np.count_nonzero(_sup_i) > cap:
                            _sup_i = cv2.bitwise_and(_sup_i, reference_mask)
                        kept_s = cv2.bitwise_or(kept_s, _sup_i)
                        total += int(np.count_nonzero(_sup_i))
                    continue
                kept_s[lab_s == i] = 255
                total += area_i
            suspect = kept_s
    return suspect


def bump_map(bgr: np.ndarray) -> np.ndarray:
    """Local whiteness bump: whiteness minus its wide-blur surroundings.

    Computed at half scale (Track L): the wide blur (sigma ~min/8)
    is low-frequency, so the bump field is unchanged within ~1
    level after upsampling, at 1/4 the blur cost."""
    h, w = bgr.shape[:2]
    if min(h, w) >= 480:
        small = cv2.resize(bgr, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        white = np.clip(hsv[:, :, 2].astype(np.float32) - hsv[:, :, 1].astype(np.float32), 0, 255)
        bump_h = white - cv2.GaussianBlur(white, (0, 0), sigmaX=max(4.0, min(h, w) / 16.0))
        return cv2.resize(bump_h, (w, h), interpolation=cv2.INTER_LINEAR)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    white = np.clip(hsv[:, :, 2].astype(np.float32) - hsv[:, :, 1].astype(np.float32), 0, 255)
    return white - cv2.GaussianBlur(white, (0, 0), sigmaX=max(8.0, min(h, w) / 8.0))


def bump_suspect(bgr: np.ndarray) -> np.ndarray:
    """Whiteness-bump overlay silhouettes anywhere in the image."""
    h, w = bgr.shape[:2]
    bump = bump_map(bgr)
    cand = np.where(bump > 12, 255, 0).astype(np.uint8)
    cand = cv2.morphologyEx(cand, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))
    out = np.zeros((h, w), dtype=np.uint8)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(cand, connectivity=8)
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    for i in range(1, count):
        x, y, bw, bh, area = [int(v) for v in stats[i]]
        frac = area / float(h * w)
        if not (0.001 <= frac <= 0.08):
            continue
        if float(np.mean(bump[labels == i])) <= 8.0:
            continue
        comp = np.where(labels[y:y + bh, x:x + bw] == i, 255, 0).astype(np.uint8)
        # An overlay raises whiteness across its whole interior; a scene
        # shape's bump lives only at its edges (interior matches the wide
        # blur). Reject components whose interior bump has faded.
        inner = cv2.erode(comp, np.ones((7, 7), np.uint8))
        if np.count_nonzero(inner) >= 50 and float(np.mean(bump[y:y + bh, x:x + bw][inner > 0])) < 6.0:
            continue
        # Grow a little so lettering blocks become solid: the badge body
        # between letters is part of the mark even though only the white
        # letters trip the bump test.
        comp = _dilate(_fill_enclosed(comp), 4)
        out[y:y + bh, x:x + bw] = cv2.bitwise_or(out[y:y + bh, x:x + bw], comp)
    # Hysteresis: faint parts of the same silhouette (white logo over a
    # pale wall bumps only weakly) join when they touch a strong part.
    strong = out.copy()
    if np.any(strong):
        weak = np.where(bump > 4, 255, 0).astype(np.uint8)
        weak = cv2.morphologyEx(weak, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8))
        n2, lab2, stats2, _ = cv2.connectedComponentsWithStats(weak, connectivity=8)
        strong_px = int(np.count_nonzero(strong))
        for j in range(1, n2):
            _x, _y, _bw, _bh, _area = [int(v) for v in stats2[j]]
            if _area > 3 * strong_px:
                continue
            piece = np.zeros_like(out)
            piece[_y:_y + _bh, _x:_x + _bw] = np.where(
                lab2[_y:_y + _bh, _x:_x + _bw] == j, 255, 0).astype(np.uint8)
            if not np.any(cv2.bitwise_and(piece, strong)):
                continue
            out = cv2.bitwise_or(out, _fill_enclosed(piece, max_frac=0.02))
    return out


def remnant_score(cleaned_bgr: np.ndarray, original_mask: np.ndarray, skip_large: bool = False) -> tuple[float, np.ndarray, dict]:
    """Re-detect on the cleaned image and score what of the mark survives.

    Two remnant sources count:
    1. re-detected pixels inside the (dilated) original mask zone — the
       cleaned area still reads as a mark;
    2. a strong re-detection ANYWHERE else (confidence >= 0.55) — a mark
       the original detection missed or under-masked. The verify loop is
       the safety net for wrong-region detection: such pixels join the
       remnant mask so the next iteration expands onto them instead of
       accepting a clean that left the real logo untouched.

    score = 0.6 * min(1, 3 * remnant_frac) + 0.4 * redetect_confidence,
    remnant_frac = remnant pixels / original mask pixels; the confidence
    term counts only with >= 30 remnant pixels. A strong outside mark
    floors the score at 0.5 so it can never slip under the threshold.
    """
    from .autodetect import detect_watermark_mask

    # Re-detection runs at reduced scale: full detection is the loop's
    # main cost on slow PCs, and remnant evidence survives downscaling.
    h, w = cleaned_bgr.shape[:2]
    scale = min(1.0, 640.0 / max(h, w))
    if scale < 1.0:
        small = cv2.resize(cleaned_bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
        redet_small = detect_watermark_mask(small, force_reduced=True, skip_large=skip_large, fast=True)
        mask_full = cv2.resize(redet_small.mask, (w, h), interpolation=cv2.INTER_NEAREST)
        from .autodetect import DetectionResult

        redet = DetectionResult(mask=mask_full, regions=redet_small.regions,
                                confidence=redet_small.confidence,
                                detected=redet_small.detected,
                                coverage=float(np.count_nonzero(mask_full)) / float(mask_full.size))
    else:
        redet = detect_watermark_mask(cleaned_bgr, force_reduced=True, skip_large=skip_large, fast=True)
    zone = _dilate(original_mask, 12)
    in_zone = cv2.bitwise_and(redet.mask, zone)
    outside = cv2.bitwise_and(redet.mask, cv2.bitwise_not(zone))
    strong_outside = bool(redet.detected and redet.confidence >= 0.70
                          and np.count_nonzero(outside) >= 30)
    remnant = cv2.bitwise_or(in_zone, outside) if strong_outside else in_zone
    rem_px = int(np.count_nonzero(remnant))
    orig_px = max(1, int(np.count_nonzero(original_mask)))
    frac = rem_px / orig_px
    conf_term = float(redet.confidence) if rem_px >= 30 else 0.0
    score = 0.6 * min(1.0, 3.0 * frac) + 0.4 * conf_term
    if strong_outside:
        score = max(score, 0.5)
    info = {"remnant_pixels": rem_px, "remnant_frac": round(float(frac), 4),
            "outside_pixels": int(np.count_nonzero(outside)),
            "strong_outside_mark": strong_outside,
            "redetect_confidence": round(float(redet.confidence), 3),
            "redetected": bool(redet.detected)}
    return float(max(0.0, min(1.0, score))), remnant, info


def verified_confidence(detection_confidence: float, final_remnant: float,
                        hard: bool = False, ai_ready: bool = True) -> float:
    """Final confidence = detection confidence, verified against the result.

    Clean verify (remnant <= REMNANT_THRESHOLD):
        conf = detection_conf * (0.85 + 0.15 * (1 - remnant))
    Remnants persist:
        conf = min(detection_conf * (1 - remnant), REMNANT_CONFIDENCE_CAP)
        — always below the 0.65 auto-accept gate, so the brochure shows
        before/after instead of silently using a ghosted clean.
    A hard mask cleaned without the AI model takes a further factor:
    0.95 when verification passed (Fast demonstrably succeeded, but AI
    would still be the safer tool — see ai_recommended), 0.9 when
    remnants persist. Fast was a fallback, and the number should say so
    without overriding a verified-clean result.
    """
    det = float(max(0.0, min(1.0, detection_confidence)))
    rem = float(max(0.0, min(1.0, final_remnant)))
    if rem <= REMNANT_THRESHOLD:
        conf = det * (0.85 + 0.15 * (1.0 - rem))
        if hard and not ai_ready:
            conf *= 0.95
    else:
        conf = min(det * (1.0 - rem), REMNANT_CONFIDENCE_CAP)
        if hard and not ai_ready:
            conf *= 0.9
    return round(float(max(0.0, min(1.0, conf))), 3)


def mask_hash(mask: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(mask).tobytes()).hexdigest()[:16]


def clean_cache_key(image_bytes_hash: str, method: str, iterations: int, mask: np.ndarray) -> str:
    """Cache identity for a clean result: image + method + verify
    iterations + mask + engine version. Any change re-cleans instead of
    reusing a stale result or stale confidence."""
    return hashlib.sha256(
        f"{image_bytes_hash}|{method}|{int(iterations)}|{mask_hash(mask)}|{CLEAN_ENGINE_VERSION}".encode()
    ).hexdigest()


def _hybrid_flat_fill(bgr: np.ndarray, ai_cleaned: np.ndarray, mask: np.ndarray, radius: int) -> np.ndarray:
    """Per-component fill choice: LaMa invents texture, which is wrong
    over flat scene areas (plain walls, sky, flat graphics) where Fast
    inpaint reproduces the exact flat colour and straight edges. For
    each mask component whose border ring has low gradient density
    (flat surround), take the Fast fill; textured surrounds keep LaMa.
    """
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    mag = cv2.magnitude(gx, gy)
    grouped = _dilate(mask, 5)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(grouped, connectivity=8)
    flat_mask = np.zeros_like(mask)
    solid_mask = np.zeros_like(mask)
    # Flat-graphic images (sparse edges overall: plain walls, sky, simple
    # scenes) reconstruct exactly with Fast diffusion; LaMa only adds
    # texture noise there. Real photos have dense edges and keep LaMa.
    edges = cv2.Canny(cv2.GaussianBlur(gray, (3, 3), 0), 50, 150)
    outside = mask == 0
    flat_graphic = (float(np.count_nonzero(edges[outside])) / max(1, int(np.count_nonzero(outside)))) < 0.035
    for i in range(1, count):
        comp = np.where(labels == i, 255, 0).astype(np.uint8)
        ring = cv2.bitwise_and(_dilate(comp, 8), cv2.bitwise_not(comp))
        if np.count_nonzero(ring) < 20:
            continue
        ring_grad = float(np.mean(mag[ring > 0]))
        ring_std = float(np.mean(np.std(bgr[ring > 0].astype(np.float32), axis=0)))
        piece = cv2.bitwise_and(comp, mask)
        if ring_std < 12.0:
            solid_mask = cv2.bitwise_or(solid_mask, piece)
        elif ring_grad < 14.0:
            flat_mask = cv2.bitwise_or(flat_mask, piece)
    out = ai_cleaned.copy()
    if np.any(flat_mask):
        fast = remove_watermark(bgr, flat_mask, method="telea", radius=radius, dilate=0)
        out[flat_mask > 0] = fast[flat_mask > 0]
    if np.any(solid_mask):
        solid = remove_watermark(bgr, solid_mask, method="solid", radius=radius, dilate=0)
        out[solid_mask > 0] = solid[solid_mask > 0]
    return out


def _alpha_peak_fit(sm: np.ndarray, bg0: np.ndarray, mask: np.ndarray):
    """Fit (a, W) from the alpha histogram peak over mask pixels.

    A band slope-fit fails when the mask is a broad blob (band
    pixels are mostly scene). Logo pixels still share one alpha
    toward white/black, visible as a histogram peak among
    measurable mask pixels. Returns (a, W) or None."""
    try:
        from .autodetect import _alpha_estimate, _fit_alpha_model
    except Exception:
        return None
    dev = np.max(np.abs(sm.astype(np.float32) - bg0.astype(np.float32)), axis=2)
    # Fixed-W inlier fit on strongly-deviating mask pixels: logo
    # pixels share one alpha toward white/black; scene texture
    # in the same subset scatters. Median-alpha inliers identify
    # the model even when inpaint error spreads the histogram.
    best = None
    for wv in (255.0, 0.0):
        W = np.full(3, wv, dtype=np.float32)
        alpha_map, denom = _alpha_estimate(sm, bg0, W)
        pred = bg0.astype(np.float32) + np.clip(alpha_map, 0, 1)[..., None] * (W[None, None, :] - bg0.astype(np.float32))
        resid = np.max(np.abs(sm.astype(np.float32) - pred), axis=2)
        meas = (mask > 0) & (denom > 400.0) & (dev > 12.0) & (alpha_map >= 0.08) & (alpha_map <= 0.92)
        n_meas = int(np.count_nonzero(meas))
        if n_meas < 300:
            continue
        a0 = float(np.median(alpha_map[meas]))
        inl = meas & (np.abs(alpha_map - a0) <= 0.15) & (resid < 16.0)
        n_inl = int(np.count_nonzero(inl))
        if n_inl < 300 or n_inl < 0.25 * n_meas:
            continue
        a_pk = float(np.median(alpha_map[inl]))
        if best is None or n_inl > best[2]:
            best = (a_pk, W, n_inl)
    if best is None:
        return None
    return best[0], best[1]


def _alpha_evidence_core(bgr: np.ndarray, mask: np.ndarray, seed_mask: np.ndarray | None = None):
    """Shrink a broad mask to its alpha-evidence silhouette.

    Pixels the fitted alpha model explains (plus the holes they
    enclose, e.g. a logo cut-out) form the true mark silhouette;
    scene pixels swept into a detector blob do not. Returns the
    core mask, or None when no alpha model fits. When a tighter
    seed (suspect) mask is available, the background is inpainted
    over the seed neighbourhood only: inpainting a broad blob
    smears the scene and scatters the logo's alpha peak."""
    if not np.any(mask):
        return None
    try:
        from .autodetect import _alpha_estimate, _fill_holes, _fit_alpha_model
    except Exception:
        return None
    sm = cv2.bilateralFilter(bgr, 9, 30, 6)
    fit_zone = mask
    if seed_mask is not None and np.any(seed_mask):
        fit_zone = cv2.bitwise_and(mask, _dilate(seed_mask, 31))
        if int(np.count_nonzero(fit_zone)) < 300:
            fit_zone = mask
    bg0 = cv2.inpaint(sm, _dilate(fit_zone, 2), 6, cv2.INPAINT_TELEA)
    peak = _alpha_peak_fit(sm, bg0, fit_zone)
    if peak is not None:
        a_fit, W_fit = peak
    else:
        eroded = cv2.erode(mask, np.ones((9, 9), np.uint8))
        band = cv2.bitwise_and(mask, cv2.bitwise_not(eroded))
        if int(np.count_nonzero(band)) < 200:
            band = mask
        fit = _fit_alpha_model(sm, bg0, band)
        if fit is None or not (0.07 <= float(fit["a"]) <= 0.86):
            return None
        a_fit, W_fit = float(fit["a"]), fit["W"].astype(np.float32)
    alpha_map, denom = _alpha_estimate(sm, bg0, W_fit)
    pred = bg0.astype(np.float32) + np.clip(alpha_map, 0, 1)[..., None] * (W_fit[None, None, :] - bg0.astype(np.float32))
    resid = np.max(np.abs(sm.astype(np.float32) - pred), axis=2)
    dev = np.max(np.abs(sm.astype(np.float32) - bg0.astype(np.float32)), axis=2)
    evidence = (mask > 0) & (denom > 400.0) & (dev > 5.0) & (np.abs(alpha_map - a_fit) <= 0.18) & (resid < 16.0)
    if int(np.count_nonzero(evidence)) < 200:
        return None
    bx, by, bw, bh = cv2.boundingRect(mask)
    core = _fill_holes(
        cv2.morphologyEx(np.where(evidence, 255, 0).astype(np.uint8), cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8)),
        max_area=int(0.5 * bw * bh),
    )
    core = cv2.bitwise_and(core, _dilate(mask, 3))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(core, connectivity=8)
    if count <= 1:
        return None
    largest = max(int(stats[i][4]) for i in range(1, count))
    kept = np.zeros_like(core)
    for i in range(1, count):
        comp = np.where(labels == i, 255, 0).astype(np.uint8)
        ev_frac = float(np.count_nonzero(cv2.bitwise_and(comp, np.where(evidence, 255, 0).astype(np.uint8)))) / max(1, int(stats[i][4]))
        if ev_frac >= 0.30 or int(stats[i][4]) >= 0.08 * largest:
            kept = cv2.bitwise_or(kept, comp)
    if int(np.count_nonzero(kept)) < 0.10 * int(np.count_nonzero(mask)):
        return None
    return kept


def _harmonic_fill(patch: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Laplace (harmonic) background fill inside ``mask``.

    Telea inpainting over a large white-on-white logo propagates the
    bright surround inward and over-brightens the background estimate,
    which collapses alpha evidence (the logo looks like background).
    A harmonic fill interpolates smoothly between the ring of known
    pixels around the mask, preserving the shadow/door brightness
    ramp the alpha model needs. Solved coarse-to-fine (Jacobi
    iterations per scale) so large patches stay fast."""
    p = patch.astype(np.float32)
    m = mask > 0
    if not np.any(m):
        return patch.copy()
    # The fill only needs low frequencies: solve on a copy capped at
    # 320px, then refine briefly at full resolution. (A full-res
    # Jacobi solve per alpha evaluation made template search crawl.)
    h0, w0 = p.shape[:2]
    k = min(1.0, 128.0 / float(max(h0, w0)))
    if k < 1.0:
        hs, ws = max(8, int(round(h0 * k))), max(8, int(round(w0 * k)))
        p_s = cv2.resize(p, (ws, hs), interpolation=cv2.INTER_AREA)
        m_s = cv2.resize(mask, (ws, hs), interpolation=cv2.INTER_NEAREST)
        bg_s = _harmonic_fill(p_s.astype(np.uint8), m_s)
        cur = cv2.resize(bg_s.astype(np.float32), (w0, h0),
                         interpolation=cv2.INTER_LINEAR)
        cur[~m] = p[~m]
        for _ in range(4):
            blur = cv2.blur(cur, (3, 3))
            cur[m] = blur[m]
            cur[~m] = p[~m]
        return np.clip(cur, 0, 255).astype(np.uint8)
    out = p.copy()
    ring = (cv2.dilate(mask, np.ones((15, 15), np.uint8)) > 0) & ~m
    for c in range(3):
        out[:, :, c][m] = float(p[:, :, c][ring].mean()) if np.any(ring) else 128.0
    cur = out
    for s, iters in ((8, 48), (4, 24), (2, 12), (1, 8)):
        h, w = p.shape[:2]
        hs, ws = max(8, h // s), max(8, w // s)
        small = cv2.resize(cur, (ws, hs), interpolation=cv2.INTER_AREA)
        msmall = cv2.resize(mask, (ws, hs), interpolation=cv2.INTER_NEAREST) > 0
        known = cv2.resize(p, (ws, hs), interpolation=cv2.INTER_AREA)
        for _ in range(iters):
            blur = cv2.blur(small, (3, 3))
            small[msmall] = blur[msmall]
            small[~msmall] = known[~msmall]
        cur = cv2.resize(small, (w, h), interpolation=cv2.INTER_LINEAR)
        cur[~m] = p[~m]
    return np.clip(cur, 0, 255).astype(np.uint8)


def _harmonic_bg(bgr: np.ndarray, mask: np.ndarray, margin: int = 24) -> np.ndarray:
    """Full-size harmonic background estimate for ``mask`` (computed
    on the mask's bounding crop so cost stays bounded)."""
    bg = bgr.copy()
    if not np.any(mask):
        return bg
    H, W = bgr.shape[:2]
    x, y, w, h = cv2.boundingRect(mask)
    x0, y0 = max(0, x - margin), max(0, y - margin)
    x1, y1 = min(W, x + w + margin), min(H, y + h + margin)
    bg[y0:y1, x0:x1] = _harmonic_fill(bgr[y0:y1, x0:x1], mask[y0:y1, x0:x1])
    return bg


def _refine_mask_evidence(bgr: np.ndarray, mask: np.ndarray,
                          seed_mask: np.ndarray | None = None):
    """Refine any initial mark mask to its alpha-evidence silhouette.

    Works from generic detection evidence (not template placement):
    fit the overlay model I = B + a*(W-B) against a harmonic
    background, keep pixels the model explains, grow along evidence,
    and complete silhouette parts where the background is too close
    to the mark colour to measure alpha (white-on-white interiors).
    Two passes: the second background is estimated over the first
    evidence mask only, so edges sharpen to the real mark boundary.

    Returns (refined_mask, info) or (None, info) when no alpha model
    fits. info carries a/W/capture for adoption decisions and the
    harmonic background for dark-detail protection."""
    info: dict = {"refine_applied": False}
    if not np.any(mask) or int(np.count_nonzero(mask)) < 200:
        return None, info
    try:
        from .autodetect import _alpha_estimate, _fill_holes, _fit_alpha_model
    except Exception:
        return None, info
    sm = cv2.bilateralFilter(bgr, 9, 30, 6)
    zone = _dilate(mask, 21)
    fit_zone = mask
    if seed_mask is not None and np.any(seed_mask):
        cand = cv2.bitwise_and(mask, _dilate(seed_mask, 31))
        if int(np.count_nonzero(cand)) >= 300:
            fit_zone = cand
    bg1 = _harmonic_bg(sm, zone)
    peak = _alpha_peak_fit(sm, bg1, fit_zone)
    if peak is not None:
        a_fit, W_fit = peak
    else:
        eroded = cv2.erode(fit_zone, np.ones((9, 9), np.uint8))
        band = cv2.bitwise_and(fit_zone, cv2.bitwise_not(eroded))
        if int(np.count_nonzero(band)) < 200:
            band = fit_zone
        fit = _fit_alpha_model(sm, bg1, band)
        if fit is None or not (0.07 <= float(fit["a"]) <= 0.86):
            return None, info
        a_fit, W_fit = float(fit["a"]), fit["W"].astype(np.float32)

    def _evidence(bg, a):
        alpha_map, denom = _alpha_estimate(sm, bg, W_fit)
        pred = bg.astype(np.float32) + np.clip(alpha_map, 0, 1)[..., None] * (
            W_fit[None, None, :] - bg.astype(np.float32))
        resid = np.max(np.abs(sm.astype(np.float32) - pred), axis=2)
        thr = max(0.12, 0.38 * a)
        ev = (alpha_map > thr) & (denom > 400.0) & (resid < 18.0) & (zone > 0)
        return ev, alpha_map, denom, thr

    def _keep_components(ev_mask, core_er):
        n, lab, stats, _ = cv2.connectedComponentsWithStats(ev_mask, 8)
        if n <= 1:
            return ev_mask
        largest = max(int(stats[i][4]) for i in range(1, n))
        keep = np.zeros_like(ev_mask)
        for i in range(1, n):
            comp = lab == i
            if int(stats[i][4]) < 40:
                continue
            if np.any(core_er[comp]) or int(stats[i][4]) >= 0.05 * largest:
                keep[comp] = 255
        return keep

    core_er = cv2.erode(mask, np.ones((7, 7), np.uint8)) > 0
    ev1, _am1, _den1, _thr1 = _evidence(bg1, a_fit)
    m1 = _keep_components(np.where(ev1, 255, 0).astype(np.uint8), core_er)
    if int(np.count_nonzero(m1)) < 100:
        return None, info
    bg2 = _harmonic_bg(sm, _dilate(m1, 5))
    ev2, am2, den2, _thr2 = _evidence(bg2, a_fit)
    sel = (m1 > 0) & (den2 > 400.0) & (am2 > 0.05) & (am2 < 0.95)
    a2 = float(np.median(am2[sel])) if int(np.count_nonzero(sel)) >= 50 else a_fit
    a2 = float(np.clip(a2, 0.05, 0.92))
    ev2, am2, den2, thr2 = _evidence(bg2, a2)
    m2 = np.where(ev2, 255, 0).astype(np.uint8)
    # Region-grow along weaker evidence (anti-aliased fringes, parts
    # over texture where alpha reads low).
    for _ in range(4):
        grown = cv2.bitwise_and(_dilate(m2, 3), np.where(
            (am2 > 0.10) & (den2 > 400.0) & (zone > 0), 255, 0).astype(np.uint8))
        new_m2 = cv2.bitwise_or(m2, grown)
        if int(np.count_nonzero(new_m2)) == int(np.count_nonzero(m2)):
            break
        m2 = new_m2
    # Silhouette completion where alpha is unmeasurable (background
    # within ~30 levels of the mark colour): the detector/template
    # silhouette stands unless evidence contradicts it, but only
    # near confirmed evidence so a broad blob cannot re-enter.
    near = _dilate(m2, 9) > 0
    unmeas = near & (mask > 0) & (den2 <= 900.0) & (am2 > -0.05)
    m2 = cv2.bitwise_or(m2, np.where(unmeas, 255, 0).astype(np.uint8))
    m2 = _keep_components(m2, core_er)
    m2 = cv2.morphologyEx(m2, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    bx, by, bw, bh = cv2.boundingRect(m2)
    m2 = _fill_holes(m2, max_area=int(0.04 * bw * bh))
    m2 = cv2.bitwise_and(m2, zone)
    if int(np.count_nonzero(m2)) < 100:
        return None, info
    ev_mass_zone = float(np.sum(np.clip(am2, 0, 1)[(zone > 0) & (am2 > thr2)]))
    ev_mass_m2 = float(np.sum(np.clip(am2, 0, 1)[(m2 > 0) & (am2 > thr2)]))
    capture = ev_mass_m2 / ev_mass_zone if ev_mass_zone > 0 else 0.0
    info.update({
        "refine_applied": True,
        "refine_a": round(a2, 3),
        "refine_W": [round(float(v), 1) for v in W_fit],
        "refine_capture": round(float(capture), 3),
        "refine_px": int(np.count_nonzero(m2)),
        "base_px": int(np.count_nonzero(mask)),
        "_bg": bg2,
    })
    return m2, info


def _alpha_remnant(cleaned: np.ndarray, zone_mask: np.ndarray,
                   W_fit, bg: np.ndarray):
    """Direct ghost measure: overlay evidence surviving in the clean.

    Recomputes alpha evidence of the cleaned image against a
    harmonic background estimated from the cleaned image itself:
    a correctly repainted shadow differs from the original's
    background estimate and must not count as remnant, while a
    ghost still deviates toward the mark colour against the
    cleaned image's own surround. Only component-sized remnants
    (>= 80 px) count. Returns (remnant_frac, remnant_mask)."""
    try:
        from .autodetect import _alpha_estimate
    except Exception:
        return 0.0, np.zeros(zone_mask.shape, np.uint8), 0.0, np.zeros(zone_mask.shape, np.uint8)
    W_arr = np.asarray(W_fit, dtype=np.float32).reshape(3)
    # Telea background from the cleaned image: it follows isophotes,
    # so a correctly repainted sharp shadow edge stays sharp in the
    # background and does not register as overlay evidence (a
    # harmonic ramp across that edge does).
    bg_clean = cv2.inpaint(cleaned, _dilate(zone_mask, 5), 6,
                           cv2.INPAINT_TELEA)
    alpha_map, denom = _alpha_estimate(cleaned, bg_clean, W_arr)
    zone = _dilate(zone_mask, 6) > 0
    meas = zone & (denom > 900.0)
    # 0.30, not 0.22: a white-on-white repaint (bright door/wall
    # vs Telea background) measures alpha 0.22-0.30 across the
    # zone with no ghost present (Track N real photo: clean
    # alpha>0.22 frac 0.14-0.16, alpha>0.30 frac 0.02; original
    # ghost 0.43 / 0.35). Faint remnants still trip the bump
    # margin and tone-growth paths.
    rem = meas & (alpha_map > 0.30)
    n_r, lab_r, stats_r, _ = cv2.connectedComponentsWithStats(
        np.where(rem, 255, 0).astype(np.uint8), 8)
    rem_f = np.zeros_like(rem)
    for i in range(1, n_r):
        if int(stats_r[i][4]) >= 120:
            rem_f[lab_r == i] = True
    n_meas = int(np.count_nonzero(meas))
    frac = float(np.count_nonzero(rem_f)) / n_meas if n_meas else 0.0
    # Tone/bump residual: weaker evidence (ev > 0.12) still present
    # across the zone means the fill kept the mark's bright tone at
    # the fringe -- the owner-visible ghost a tight mask leaves.
    # The verify loop answers it with mask growth, not acceptance.
    # (ev > 0.08 proved too sensitive: repaint texture alone trips
    # it and the growth chased the whole door flat.)
    bump_frac = float(np.count_nonzero(meas & (alpha_map > 0.12))) / n_meas \
        if n_meas else 0.0
    bump_mask = np.where(meas & (alpha_map > 0.12), 255, 0).astype(np.uint8)
    return frac, np.where(rem_f, 255, 0).astype(np.uint8), bump_frac, bump_mask


def _dark_detail_components(bgr: np.ndarray, thresh: int = 140):
    """Compact dark scene details: handle, plates, sockets, fixtures.

    Components of the dark mask with area 15-4000px, bbox fill
    >= 0.25 and sides <= 90px. Long shadow/window structures and
    scene-scale dark areas are excluded by construction. Returns
    (mask, components) where components are (x, y, w, h, area)."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    dark = np.where(gray < thresh, 255, 0).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(dark, 8)
    mask = np.zeros_like(dark)
    comps = []
    for i in range(1, n):
        x, y, w, h, area = (int(stats[i][0]), int(stats[i][1]),
                            int(stats[i][2]), int(stats[i][3]),
                            int(stats[i][4]))
        if 15 <= area <= 4000 and w <= 90 and h <= 90 \
                and area / max(1, w * h) >= 0.25:
            mask[lab == i] = 255
            comps.append((x, y, w, h, area))
    return mask, comps


def _restore_dark_details(original: np.ndarray, cleaned: np.ndarray,
                          zone_mask: np.ndarray) -> tuple[np.ndarray, int]:
    """Recomposite original compact dark details after inpainting.

    A semi-transparent overlay barely changes compact dark details
    under it (a door handle, wall plates, sockets), while inpainting
    erases or stubs them. Restoring the original pixels of compact
    dark components inside the logo area (feathered) returns the
    real detail exactly; this is the v7 fix that restored the
    handle the wide-mask LaMa pass stubbed. Returns (image, px)."""
    if not np.any(zone_mask):
        return cleaned, 0
    detail_mask, comps = _dark_detail_components(original)
    if not comps:
        return cleaned, 0
    zone = _dilate(zone_mask, 10)
    restore = cv2.bitwise_and(detail_mask, zone)
    # Only components whose centre sits in the logo area: details
    # merely touching the zone edge were never repainted.
    n, lab, stats, cent = cv2.connectedComponentsWithStats(restore, 8)
    keep = np.zeros_like(restore)
    for i in range(1, n):
        cx, cy = int(cent[i][0]), int(cent[i][1])
        if 0 <= cy < zone.shape[0] and 0 <= cx < zone.shape[1] \
                and zone[cy, cx] > 0:
            keep[lab == i] = 255
    if not np.any(keep):
        return cleaned, 0
    m = cv2.dilate(keep, np.ones((3, 3), np.uint8)).astype(np.float32)
    m = cv2.GaussianBlur(m, (0, 0), 0.8)
    # Never blend bright surround: original pixels beside a detail
    # still carry the overlay's brightening, and blending them
    # paints a white halo around the restored detail. Only pixels
    # where the original is not brighter than the repaint blend.
    orig_gray = cv2.cvtColor(original, cv2.COLOR_BGR2GRAY).astype(np.float32)
    clean_gray = cv2.cvtColor(cleaned, cv2.COLOR_BGR2GRAY).astype(np.float32)
    m = np.where(orig_gray <= clean_gray + 4.0, m, 0.0)
    m3 = np.repeat(np.clip(m, 0, 1)[:, :, None], 3, axis=2)
    out = (original.astype(np.float32) * m3
           + cleaned.astype(np.float32) * (1 - m3)).astype(np.uint8)
    return out, int(np.count_nonzero(keep))


_DAMAGE_CACHE: dict = {}


def _damage_metrics(original: np.ndarray, cleaned: np.ndarray,
                    zone_mask: np.ndarray, W_fit=None,
                    bg: np.ndarray | None = None,
                    deblend_models=None, plate_mask=None) -> dict:
    """Damage gate metrics: invented dark, lost detail, ghost.

    A clean must not pass on remnant metrics alone: inpainting can
    invent details (a pipe that was never there) or erase real
    ones (handle, fixtures) while every remnant score says clean.
    - invented_dark_px: cleaned dark pixels in the logo area with
      no support in the original's dark pixels. Deblend-aware: dark
      scene legitimately restored from under a light overlay
      (deblended original pixel is dark) counts as supported, not
      invented.
    - lost_detail: compact original dark components inside the
      mask (excluding components the alpha model identifies as the
      mark itself) missing from the result.
    - ghost: overlay-evidence residual shape in the cleaned image
      (contrast-stretch equivalent: alpha evidence vs the cleaned
      image's own Telea background)."""
    out = {"invented_dark_px": 0, "lost_detail_px": 0,
           "lost_detail_frac": 0.0, "detail_px": 0,
           "ghost_frac": 0.0, "damage_gate_pass": True}
    if not np.any(zone_mask):
        return out
    roi = _dilate(zone_mask, 15) > 0
    gray_c = cv2.cvtColor(cleaned, cv2.COLOR_BGR2GRAY)
    dark_c = gray_c < 140
    # Original-side quantities (support, detail set, scene
    # gradient, original bump) depend only on (original, zone, W,
    # bg) and are recomputed for every engine candidate otherwise;
    # cache them (behaviour-identical, just faster).
    import hashlib
    cache_key = (
        hashlib.blake2b(original.tobytes(), digest_size=12).digest(),
        hashlib.blake2b(zone_mask.tobytes(), digest_size=12).digest(),
        None if W_fit is None else tuple(
            round(float(v), 1) for v in np.asarray(W_fit).reshape(3)),
        None if bg is None else hashlib.blake2b(
            bg.tobytes(), digest_size=12).digest(),
    )
    cached = _DAMAGE_CACHE.get(cache_key)
    if cached is None:
        gray_o = cv2.cvtColor(original, cv2.COLOR_BGR2GRAY)
        dark_o = gray_o < 140
        support = cv2.dilate(np.where(dark_o, 255, 0).astype(np.uint8),
                             np.ones((5, 5), np.uint8)) > 0
        alpha_map = denom = None
        if W_fit is not None and bg is not None:
            try:
                from .autodetect import _alpha_estimate
                W_arr = np.asarray(W_fit, dtype=np.float32).reshape(3)
                alpha_map, denom = _alpha_estimate(original, bg, W_arr)
                a_use = np.clip(alpha_map, 0.0, 0.85)
                deblended = np.clip(
                    (original.astype(np.float32)
                     - a_use[:, :, None] * W_arr[None, None, :])
                    / np.maximum(1.0 - a_use[:, :, None], 0.15), 0, 255)
                deblend_dark = (cv2.cvtColor(deblended.astype(np.uint8),
                                             cv2.COLOR_BGR2GRAY) < 140) \
                    & (denom > 900.0) & (alpha_map > 0.05)
                support = support | cv2.dilate(
                    np.where(deblend_dark, 255, 0).astype(np.uint8),
                    np.ones((5, 5), np.uint8)) > 0
            except Exception:
                alpha_map = denom = None
        detail_mask, _comps = _dark_detail_components(original)
        mark_comp = np.zeros(zone_mask.shape, bool)
        if alpha_map is not None:
            try:
                mark_ev = (alpha_map > 0.30) & (denom > 900.0)
                n_m, lab_m, _s, _c = cv2.connectedComponentsWithStats(
                    detail_mask, 8)
                for i in range(1, n_m):
                    comp = lab_m == i
                    if np.count_nonzero(comp) and \
                            float(np.mean(mark_ev[comp])) > 0.5:
                        mark_comp |= comp
            except Exception:
                pass
        zone_in = _dilate(zone_mask, 5) > 0
        detail_in = (detail_mask > 0) & zone_in & ~mark_comp
        scene_grad = None
        try:
            bg_orig = _harmonic_bg(original, _dilate(zone_mask, 5))
            bg_gray = cv2.cvtColor(bg_orig, cv2.COLOR_BGR2GRAY).astype(np.float32)
            gx = cv2.Sobel(bg_gray, cv2.CV_32F, 1, 0, ksize=3)
            gy = cv2.Sobel(bg_gray, cv2.CV_32F, 0, 1, ksize=3)
            scene_grad = cv2.dilate(cv2.magnitude(gx, gy),
                                    np.ones((5, 5), np.uint8))
        except Exception:
            scene_grad = None
        cached = (support, detail_in, scene_grad, bump_map(original))
        if len(_DAMAGE_CACHE) > 8:
            _DAMAGE_CACHE.clear()
        _DAMAGE_CACHE[cache_key] = cached
    support, detail_in, scene_grad, b0 = cached
    if deblend_models:
        # A boundary-model deblend legitimately restores dark
        # scene attenuated under the overlay; dark pixels the
        # deblend of the ORIGINAL predicts are supported, not
        # invented. (Inpainting gets no such allowance.)
        for _a_m, _W_m in deblend_models:
            _deb = np.clip((original.astype(np.float32)
                            - float(_a_m) * np.asarray(_W_m, np.float32)[None, None, :])
                           / max(0.35, 1.0 - float(_a_m)), 0, 255)
            _deb_dark = cv2.cvtColor(_deb.astype(np.uint8),
                                     cv2.COLOR_BGR2GRAY) < 140
            support = support | cv2.dilate(
                np.where(_deb_dark, 255, 0).astype(np.uint8),
                np.ones((5, 5), np.uint8)) > 0
    if plate_mask is not None and np.any(plate_mask):
        # Inside an opaque plate/strip the original pixels are the
        # mark itself, not scene: filling the plate area with the
        # surrounding scene colour (dark grass over white badge
        # lettering) is reconstruction, not invented detail. The
        # gate still judges everything outside the plate.
        support = support | (plate_mask > 0)
    invented = int(np.count_nonzero(dark_c & roi & ~support))
    out["invented_dark_px"] = invented
    dark_c_d = cv2.dilate(np.where(dark_c, 255, 0).astype(np.uint8),
                          np.ones((5, 5), np.uint8)) > 0
    lost = int(np.count_nonzero(detail_in & ~dark_c_d))
    detail_px = int(np.count_nonzero(detail_in))
    out["lost_detail_px"] = lost
    out["detail_px"] = detail_px
    out["lost_detail_frac"] = round(lost / detail_px, 4) if detail_px else 0.0
    # Ghost residual shape: contrast-stretch bump retention AND
    # alpha evidence must agree. Bump retention alone counts real
    # scene structure inside the zone (a repainted shadow edge
    # keeps its bump legitimately); alpha evidence alone counts
    # repaint tone. A surviving silhouette fires both.
    ghost_ok = True
    try:
        b1 = bump_map(cleaned)
        inner = cv2.erode(zone_mask, np.ones((9, 9), np.uint8))
        if int(np.count_nonzero(inner)) < 100:
            inner = zone_mask
        sel = inner > 0
        retained = sel & (b0 > 6) & (b1 >= 0.4 * b0) & (b1 > 6)
        if W_fit is not None:
            from .autodetect import _alpha_estimate
            W_arr = np.asarray(W_fit, dtype=np.float32).reshape(3)
            bg_clean = cv2.inpaint(cleaned, _dilate(zone_mask, 5), 6,
                                   cv2.INPAINT_TELEA)
            alpha_map, denom = _alpha_estimate(cleaned, bg_clean, W_arr)
            # 0.18: repaint tone on white scene measures alpha
            # 0.12-0.18 with no ghost (Track N real ghost 0.050
            # at 0.12 on an owner-standard clean).
            retained = retained & (alpha_map > 0.18) & (denom > 900.0)
            # Scene-structure exclusion: where the ORIGINAL's
            # harmonic background has a strong edge (shadow border,
            # door line), bump+alpha fire on legitimate repainted
            # structure, not on a ghost. A ghost silhouette sits on
            # flat background. (Gradient cached with the other
            # original-side quantities above.)
            if scene_grad is not None:
                retained = retained & (scene_grad <= 60.0)
        if deblend_models:
            # Deblending amplifies scene texture by 1/(1-a), so
            # bump retention fires on restored scene. Pixels that
            # match the deblend prediction are restored scene,
            # not ghost; an underestimated alpha is caught by
            # the boundary-step ratio below instead.
            _match = np.zeros(zone_mask.shape, bool)
            for _a_m, _W_m in deblend_models:
                _deb = np.clip((original.astype(np.float32)
                                - float(_a_m) * np.asarray(_W_m, np.float32)[None, None, :])
                               / max(0.35, 1.0 - float(_a_m)), 0, 255)
                _match |= (np.max(np.abs(cleaned.astype(np.float32) - _deb),
                                  axis=2) <= 14.0)
                # Per-pixel alpha deblend: cleaned lies on the
                # original->W line at some alpha in (0.08, 0.92]
                # and actually changed. Restored scene structure
                # (window frames) matches; an untouched ghost
                # outline (cleaned == original) does not.
                _oc = original.astype(np.float32) - cleaned.astype(np.float32)
                _wc = np.asarray(_W_m, np.float32)[None, None, :] \
                    - cleaned.astype(np.float32)
                _den = np.sum(_wc * _wc, axis=2)
                _a_est = np.sum(_oc * _wc, axis=2) / np.maximum(_den, 1.0)
                _resid = np.max(np.abs(_oc - _a_est[:, :, None] * _wc),
                                axis=2)
                _match |= ((_den > 900.0) & (_a_est >= 0.08)
                           & (_a_est <= 0.92) & (_resid <= 14.0)
                           & (np.max(np.abs(_oc), axis=2) > 8.0))
            retained = retained & ~_match
        # A ghost is a coherent silhouette shape, not scattered
        # repaint tone: keep only sizable retained components.
        n_comp, lab, stats, _c = cv2.connectedComponentsWithStats(
            retained.astype(np.uint8), 8)
        min_comp = max(150, int(0.004 * int(np.count_nonzero(sel))))
        ghost_px = 0
        for i in range(1, n_comp):
            if stats[i, cv2.CC_STAT_AREA] >= min_comp:
                ghost_px += int(stats[i, cv2.CC_STAT_AREA])
        ghost_frac = float(ghost_px) / max(
            1, int(np.count_nonzero(sel)))
        out["ghost_frac"] = round(ghost_frac, 4)
        ghost_ok = ghost_frac <= 0.05
    except Exception:
        if W_fit is not None:
            ghost_frac, _gm, _bf, _bm = _alpha_remnant(
                cleaned, zone_mask, W_fit, bg)
            out["ghost_frac"] = round(float(ghost_frac), 4)
            ghost_ok = ghost_frac <= 0.06
    if deblend_models:
        # Boundary-step ratio: the overlay step across the mask
        # boundary must mostly disappear in the cleaned image.
        # This is the honest ghost check for a deblend (a wrong
        # alpha leaves a visible step even though the interior
        # matches its own prediction).
        try:
            # Paired samples across the mask boundary along the
            # local normal: median step magnitude before/after.
            _cnts, _ = cv2.findContours(zone_mask, cv2.RETR_EXTERNAL,
                                        cv2.CHAIN_APPROX_NONE)
            _gx = cv2.Sobel(zone_mask.astype(np.float32), cv2.CV_32F, 1, 0, ksize=5)
            _gy = cv2.Sobel(zone_mask.astype(np.float32), cv2.CV_32F, 0, 1, ksize=5)
            _pts = []
            for _c in _cnts:
                _pts.extend(_c[::4, 0].tolist())
            _H, _W = zone_mask.shape
            _pin, _pout = [], []
            for _x, _y in _pts:
                _vx, _vy = float(_gx[_y, _x]), float(_gy[_y, _x])
                _n = (_vx * _vx + _vy * _vy) ** 0.5
                if _n < 1.0:
                    continue
                _vx, _vy = _vx / _n, _vy / _n  # points outward (mask grows inward)
                _xi, _yi = int(round(_x - 6 * _vx)), int(round(_y - 6 * _vy))
                _xo, _yo = int(round(_x + 6 * _vx)), int(round(_y + 6 * _vy))
                if 0 <= _xi < _W and 0 <= _yi < _H and 0 <= _xo < _W and 0 <= _yo < _H:
                    _pin.append((_yi, _xi)); _pout.append((_yo, _xo))
            def _steps(img):
                _a = img[[p[0] for p in _pin], [p[1] for p in _pin]].astype(np.float32)
                _b = img[[p[0] for p in _pout], [p[1] for p in _pout]].astype(np.float32)
                return _a - _b, _b
            if len(_pin) >= 20:
                _s0v, _out_px = _steps(original)
                _s1v, _ = _steps(cleaned)
                # Only boundary points whose original step aligns
                # with a deblend model carry overlay evidence;
                # scene-structure steps are excluded. Ratio is
                # the surviving projection along the model step.
                _ratios = []
                for _a_m, _W_m in deblend_models:
                    _d = np.asarray(_W_m, np.float32)[None, :] - _out_px
                    _den = np.sum(_d * _d, axis=1)
                    _v0 = np.sum(_s0v * _d, axis=1) / np.maximum(_den, 1.0)
                    _resid = np.sqrt(np.maximum(
                        np.sum(_s0v * _s0v, axis=1) - _v0 * _v0 * _den, 0.0))
                    _aligned = ((_den > 2500.0) & (_v0 > 0.05)
                                & (_resid < np.maximum(10.0, 0.45 * np.abs(_v0) * np.sqrt(_den))))
                    if np.count_nonzero(_aligned) >= 15:
                        _v1 = np.sum(_s1v * _d, axis=1) / np.maximum(_den, 1.0)
                        _ratios.extend((_v1[_aligned] / _v0[_aligned]).tolist())
                if len(_ratios) >= 15:
                    out["boundary_step_ratio"] = round(
                        float(np.median(_ratios)), 4)
                    # Info only: with a dilated detection mask
                    # the paired samples straddle scene structure
                    # the deblend legitimately amplifies, so the
                    # ratio cannot gate (measured >1 on correct
                    # deblends). Ghost/invented gates + the verify
                    # loop judge the candidate.
        except Exception:
            pass
    roi_px = int(np.count_nonzero(roi))
    invented_limit = max(300, int(0.004 * roi_px))
    out["damage_gate_pass"] = bool(
        invented <= invented_limit
        and out["lost_detail_frac"] <= 0.25
        and ghost_ok)
    return out


def _protect_dark_detail(bgr: np.ndarray, removal_mask: np.ndarray,
                         bg: np.ndarray | None, light_mark: bool) -> tuple[np.ndarray, int]:
    """Protect small dark scene details inside the removal mask.

    A light overlay can only brighten: pixels much darker than the
    estimated background (a door handle, a small fixture) are scene
    detail showing through, not mark. Protect compact dark
    components (small area) so LaMa does not erase them; large dark
    areas (shadow) are not protected, so no ghost survives there."""
    if not light_mark or not np.any(removal_mask):
        return removal_mask, 0
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.int16)
    if bg is not None:
        bg_gray = cv2.cvtColor(bg, cv2.COLOR_BGR2GRAY).astype(np.int16)
        # 18 levels: a handle under a white overlay is brightened
        # toward the door colour, so its margin over the background
        # estimate shrinks; scene-scale dark areas are excluded by
        # the component size/compactness rules below, not by this
        # threshold.
        dark = ((bg_gray - gray > 18) | (gray < 110)) & (removal_mask > 0)
    else:
        dark = (gray < 110) & (removal_mask > 0)
    if not np.any(dark):
        return removal_mask, 0
    # Erode first so thin dark chains (a handle touching a shadow
    # line) do not merge a small detail into a scene-sized shadow
    # component; protected cores are dilated back afterwards.
    dark_u8 = cv2.erode(np.where(dark, 255, 0).astype(np.uint8),
                        np.ones((3, 3), np.uint8))
    max_area = max(400, int(0.003 * removal_mask.size))
    H, W = removal_mask.shape[:2]
    n, lab, stats, _ = cv2.connectedComponentsWithStats(dark_u8, 8)
    protect = np.zeros_like(removal_mask)
    for i in range(1, n):
        area = int(stats[i][4])
        bw, bh = int(stats[i][2]), int(stats[i][3])
        compact_detail = area <= int(0.01 * removal_mask.size) \
            and bw <= max(24, int(0.08 * W)) and bh <= max(32, int(0.15 * H))
        if area <= max_area or compact_detail:
            protect[lab == i] = 255
    protect = _dilate(protect, 5)
    protect = cv2.bitwise_and(protect, removal_mask)
    if not np.any(protect):
        return removal_mask, 0
    protect = _dilate(protect, 1)
    out = cv2.bitwise_and(removal_mask, cv2.bitwise_not(protect))
    return out, int(np.count_nonzero(protect))


def _deblend_fill(bgr: np.ndarray, mask: np.ndarray, fallback: np.ndarray,
                  seed_a: float | None = None,
                  seed_W=None) -> tuple[np.ndarray, dict]:
    """Alpha-deblend translucent marks instead of inventing pixels.

    A semi-transparent overlay obeys I = B + a*(W-B), so the true
    background is B = (I - a*W)/(1-a): door lines, shadow edges and
    floor texture under the mark are still IN the image, attenuated.
    Deblending restores them exactly where the alpha model fits;
    inpainting can only guess them. Pixels inside the mask whose
    alpha is ~0 carry no overlay (e.g. a logo's cut-out) and keep
    their original pixels; pixels the model cannot explain keep
    the inpainted fallback. Returns (image, info)."""
    info = {"deblend_applied": False, "deblend_frac": 0.0, "deblend_a": None}
    if not np.any(mask):
        return fallback, info
    try:
        from .autodetect import _alpha_estimate, _fit_alpha_model
    except Exception:
        return fallback, info
    sm = cv2.bilateralFilter(bgr, 9, 30, 6)
    bg0 = cv2.inpaint(sm, _dilate(mask, 2), 6, cv2.INPAINT_TELEA)
    eroded = cv2.erode(mask, np.ones((9, 9), np.uint8))
    band = cv2.bitwise_and(mask, cv2.bitwise_not(eroded))
    if int(np.count_nonzero(band)) < 200:
        band = mask
    # Seed from the mask-refinement fit when available: it was
    # measured against a harmonic background over the refined
    # silhouette (sample photo a=0.318, W=255). The band fit here
    # mis-seeds on white-on-white (a=0.446, W=226), which leaves
    # the excluded-pixel outline the owner judged still visible.
    if seed_a is not None and seed_W is not None \
            and 0.07 <= float(seed_a) <= 0.86:
        a = float(seed_a)
        W = np.asarray(seed_W, dtype=np.float32).reshape(3)
        fit = None
    else:
        fit = _fit_alpha_model(sm, bg0, band)
        a = W = None
    if fit is not None:
        band_sel = band > 0
        dev_rms = float(np.sqrt(np.mean((sm[band_sel].astype(np.float32) - bg0[band_sel].astype(np.float32)) ** 2)))
        if 0.07 <= float(fit["a"]) <= 0.86 and not (np.any(fit["W"] < -25) or np.any(fit["W"] > 280)) and float(fit["resid"]) <= max(10.0, 0.40 * dev_rms):
            a = float(fit["a"])
            W = fit["W"].astype(np.float32)
    if a is None:
        # Broad-blob masks contaminate the band fit; the alpha
        # histogram peak still identifies the mark's model.
        peak = _alpha_peak_fit(sm, bg0, mask)
        if peak is None:
            return fallback, info
        a, W = peak
        if not (0.07 <= a <= 0.86):
            return fallback, info
    img_f = bgr.astype(np.float32)
    out = fallback.copy()
    bg_cur = bg0.astype(np.float32)
    deblend_zone = np.zeros(mask.shape, dtype=bool)
    for _pass in range(2):
        alpha_map, denom = _alpha_estimate(sm, bg_cur.astype(np.uint8), W)
        pred = bg_cur + np.clip(alpha_map, 0, 1)[..., None] * (W[None, None, :] - bg_cur)
        resid = np.max(np.abs(sm.astype(np.float32) - pred), axis=2)
        measurable = (mask > 0) & (denom > 500.0) & (resid < 15.0)
        deblend_zone = measurable & (np.abs(alpha_map - a) <= 0.18)
        keep_zone = measurable & (alpha_map <= 0.05)
        if int(np.count_nonzero(deblend_zone)) < 100:
            return fallback, info
        alpha_use = np.clip(alpha_map, 0.03, 0.90)
        deblended = np.clip((img_f - alpha_use[..., None] * W[None, None, :]) / np.maximum(1.0 - alpha_use[..., None], 0.10), 0, 255)
        out = fallback.copy()
        out[deblend_zone] = deblended[deblend_zone].astype(np.uint8)
        out[keep_zone] = bgr[keep_zone]
        # Second pass: the deblended image is a far better B
        # estimate than the Telea guess, so alpha gates sharpen.
        bg_cur = bg0.astype(np.float32)
        bg_cur[deblend_zone] = deblended[deblend_zone]
        bg_cur[keep_zone] = img_f[keep_zone]
    mask_px = int(np.count_nonzero(mask))
    info.update({
        "deblend_applied": True,
        "deblend_frac": round(float(np.count_nonzero(deblend_zone)) / max(1, mask_px), 3),
        "deblend_a": round(a, 3),
        "_deblend_zone": np.where(deblend_zone, 255, 0).astype(np.uint8),
        "deblend_models": [(float(a), [float(v) for v in W])],
    })
    return out, info


def _boundary_deblend_fill(bgr: np.ndarray, mask: np.ndarray):
    """Multi-colour alpha deblend from boundary-step models.

    Inpainting a large centred logo invents the scene behind it
    (PSNR ~12 on the white-house fixtures); the translucent
    overlay still contains the true scene attenuated, and
    B=(I-aW)/(1-a) restores it where the (a, W) model is right.
    Models come from the mask boundary steps (joint refit), each
    mask pixel takes the model whose deblended colour best
    matches the Telea background estimate, the mask edge is
    feathered, and pixels no model explains are Telea-filled
    (or kept when they show no overlay deviation at all).
    Returns (image, info) or (None, info) when no trustworthy
    model exists; the caller still runs the damage gate and
    the verify loop on the result, so a bad deblend cannot
    become a false clean."""
    info = {"deblend_applied": False, "deblend_frac": 0.0,
            "deblend_a": None}
    if int(np.count_nonzero(mask)) < 800:
        return None, info
    try:
        from .autodetect import _boundary_model_candidates
    except Exception:
        return None, info
    sm = cv2.bilateralFilter(bgr, 9, 30, 6)
    models = []
    for support, a, W in _boundary_model_candidates(sm, mask):
        if support < 60 or not (0.08 <= a <= 0.65):
            continue
        if any(float(np.linalg.norm(W - W2)) < 25.0
               for _a2, W2 in models):
            continue
        models.append((float(a), W.astype(np.float32)))
        if len(models) >= 3:
            break
    if not models:
        return None, info
    bg0 = cv2.inpaint(sm, _dilate(mask, 2), 6,
                      cv2.INPAINT_TELEA).astype(np.float32)
    img = bgr.astype(np.float32)
    best_err = None
    best_deb = None
    for a, W in models:
        deb = (img - a * W[None, None, :]) / max(0.35, 1.0 - a)
        err = np.max(np.abs(deb - bg0), axis=2)
        if best_err is None:
            best_err, best_deb = err, deb
        else:
            upd = err < best_err
            best_err = np.where(upd, err, best_err)
            best_deb = np.where(upd[..., None], deb, best_deb)
    dist_in = cv2.distanceTransform(mask, cv2.DIST_L2, 5)
    dist_out = cv2.distanceTransform(cv2.bitwise_not(mask),
                                     cv2.DIST_L2, 5)
    soft = np.clip((dist_in - dist_out + 6.0) / 12.0, 0.0, 1.0)
    out = np.clip(img * (1.0 - soft[..., None])
                  + best_deb * soft[..., None], 0, 255)
    dev = np.max(np.abs(img - bg0), axis=2)
    unexplained = (mask > 0) & (best_err > 55.0)
    keep = unexplained & (dev <= 25.0)
    out[keep] = img[keep]
    # Unexplained pixels still take the deblend: Telea-filling
    # them invents dark texture the damage gate rightly flags,
    # while the deblend at worst shifts tone.
    out_u8 = out.astype(np.uint8)
    zone = (mask > 0) & ~keep
    info.update({
        "deblend_applied": True,
        "deblend_frac": round(float(np.count_nonzero(zone))
                              / max(1, int(np.count_nonzero(mask))), 3),
        "deblend_a": round(models[0][0], 3),
        "deblend_err_median": round(float(np.median(best_err[mask > 0])), 1),
        "deblend_unexplained_frac": round(
            float(np.count_nonzero(unexplained))
            / max(1, int(np.count_nonzero(mask))), 3),
        "deblend_models": [(round(a, 3),
                            [round(float(v), 1) for v in W])
                           for a, W in models],
        "_deblend_zone": np.where(zone, 255, 0).astype(np.uint8),
    })
    return out_u8, info

def _recomposite_outside(bgr: np.ndarray, cleaned: np.ndarray, mask: np.ndarray) -> tuple[np.ndarray, dict]:
    """Collateral guard: pixels outside the mask neighbourhood must
    be the original photo, byte for byte. Measures change outside
    the dilated mask; restores originals there (a 3px ring keeps
    the fill's seam blend)."""
    near = _dilate(mask, 3)
    outside = near == 0
    changed = np.max(cv2.absdiff(cleaned, bgr), axis=2) > 12
    frac_changed = float(np.count_nonzero(changed & outside)) / max(1, int(np.count_nonzero(outside)))
    mad_out = float(np.mean(cv2.absdiff(cleaned, bgr)[outside].astype(np.float32))) if np.any(outside) else 0.0
    out = cleaned.copy()
    out[outside] = bgr[outside]
    return out, {"collateral_frac_changed": round(frac_changed, 5), "collateral_mad": round(mad_out, 3)}


def _clean_best_fill(bgr: np.ndarray, mask: np.ndarray, W_fit=None,
                     order=None):
    """Per-image engine auto-selection via ai.clean_best (Track G).

    Contract: clean_best(bgr, mask) -> (cleaned, info) with
    info["engine"] naming the chosen engine (LaMa / MI-GAN /
    unblend combos), or a bare cleaned array. Returns
    (cleaned, engine_name, attempts) or None when unavailable,
    so the verify loop falls back to the plain LaMa path. The mask
    handed over is the v6 baseline (size-scaled fringe dilation +
    dark-detail protection) whichever engine fills it."""
    try:
        from .ai import clean_best
    except Exception:
        return None
    def _verify(cand: np.ndarray):
        # Engine-selection verify: tone patch + ghost check + damage
        # gate (invented/lost dark details) -- all fast image ops.
        # Re-detection remnant runs once per verify-loop iteration
        # in clean_with_verify, not per engine candidate (it costs
        # ~90s a call and would multiply across five engines).
        # Metrics alone never pass a photo: the loop's full gate
        # (re-detection + alpha remnant + damage) still decides.
        from .ai import tone_patch_metrics

        tone = tone_patch_metrics(cand, mask)
        # Core damage gate (deblend-aware invented-dark, lost
        # detail, scene-aware ghost) -- same gate the loop applies,
        # so engine selection and final verdict agree.
        dmg = _damage_metrics(bgr, cand, mask, W_fit=W_fit)
        passed = bool(tone["tone_ok"] and dmg["damage_gate_pass"])
        # Invented dark detail is hard damage (a grey tone patch
        # reads as invented structure); it outweighs a marginal
        # ghost/tone miss when ranking engines.
        score = (0.0 if tone["tone_ok"] else 0.25) \
            + (0.0 if dmg["damage_gate_pass"] else 0.5) \
            + min(0.25, dmg["invented_dark_px"] / 1500.0) \
            + 0.5 * float(dmg.get("ghost_frac", 0.0))
        return passed, score, {**tone, **dmg}

    try:
        result = clean_best(bgr, mask, verify_fn=_verify, order=order)
    except TypeError:
        try:
            result = clean_best(bgr, mask)
        except Exception:
            return None
    except Exception:
        return None
    if isinstance(result, tuple):
        cleaned = result[0]
        info = result[1] if len(result) > 1 and isinstance(result[1], dict) else {}
        return cleaned, str(info.get("engine", "clean_best")), list(info.get("attempts", []))
    return result, "clean_best", []


def clean_with_verify(bgr: np.ndarray, detection, prefer: str = "auto", radius: int = 3,
                      dilate: int = 2, is_jpeg: bool = False,
                      max_iterations: int = MAX_VERIFY_ITERATIONS) -> tuple[np.ndarray, dict]:
    """Clean, verify by re-detection, expand + re-clean while remnants show.

    Each retry re-cleans from the ORIGINAL image with the expanded mask
    (never from the previous cleaned copy, which would compound blur).
    Returns (cleaned, info) with verified confidence in info["confidence"].
    """
    regions = detection.regions or []
    is_text = any(getattr(r, "kind", "") == "text" for r in regions)
    method, detail = choose_clean_method(bgr, detection.mask, regions, prefer=prefer)
    # Safety net: overlay-suspect pixels inside confirmed region boxes join
    # the mask from the start, so an under-masked silhouette is cleaned
    # even when the detector's stroke mask only traced part of it.
    suspect = suspect_mask(bgr, regions, reference_mask=detection.mask)
    # Suspect components far outside every confident region box
    # are bright scene (sky/palm bump), not mark extension: left
    # in, they seed alpha shrink/refine onto the scene and the
    # true logo component is arbitrated away (five-case 1 final
    # mask on the sky, GT recall 0.0). Keep only suspect that
    # overlaps a region box (padded).
    if np.any(suspect) and regions:
        _region_zone = np.zeros_like(suspect)
        for _r in regions:
            if float(getattr(_r, "confidence", 0.0)) >= 0.55:
                _pad = max(10, int(0.08 * max(_r.w, _r.h)))
                _region_zone[max(0, _r.y - _pad):_r.y + _r.h + _pad,
                             max(0, _r.x - _pad):_r.x + _r.w + _pad] = 255
        if np.any(_region_zone):
            _n_su, _lab_su, _stats_su, _ = \
                cv2.connectedComponentsWithStats(suspect, connectivity=8)
            _kept_su = np.zeros_like(suspect)
            for _i in range(1, _n_su):
                _comp_su = np.where(_lab_su == _i, 255, 0).astype(np.uint8)
                if np.any(cv2.bitwise_and(_comp_su, _region_zone)):
                    _kept_su = cv2.bitwise_or(_kept_su, _comp_su)
            suspect = _kept_su
    suspect_px = int(np.count_nonzero(suspect))
    bump_before_map = bump_map(bgr)
    # Base mask = detector mask plus overlay-suspect pixels, with
    # detector-mask components that have no overlay evidence nearby
    # pruned (filled false-positive boxes over windows/floors would
    # otherwise be inpainted for nothing). Coloured badge bodies are
    # exempt: their suspect candidate is only the lettering, but the
    # saturated surround proves the body is mark, not scene.
    if suspect_px:
        supported = cv2.bitwise_and(detection.mask, _dilate(suspect, 6))
        count, labels, stats, _ = cv2.connectedComponentsWithStats(detection.mask, connectivity=8)
        kept = supported.copy()
        # An implausibly large detection mask (>18% of the photo) is
        # mostly false-positive fill: keep only suspect-supported pixels
        # and saturated badge bodies, not whole touching components.
        oversized = float(np.count_nonzero(detection.mask)) / float(detection.mask.size) > 0.18
        for i in range(1, count):
            comp = np.where(labels == i, 255, 0).astype(np.uint8)
            if not oversized and np.any(cv2.bitwise_and(comp, supported)):
                kept = cv2.bitwise_or(kept, comp)
                continue
            # Suspect must not veto a confident detection: the
            # bump-suspect pass can land on bright scene (sky /
            # sunlit wall) far from the real mark, and pruning to
            # suspect support then discards the true logo
            # component entirely (five-case 1: suspect at
            # (955,215), logo component 52k px dropped, clean
            # changed 0.0 inside the true mark). A substantial
            # component inside a confident region box is kept;
            # alpha refinement below still trims it to evidence.
            _area_i = int(stats[i][4])
            if not oversized and _area_i >= max(1000, int(0.002 * comp.size)):
                _cx = int(stats[i][0] + stats[i][2] / 2)
                _cy = int(stats[i][1] + stats[i][3] / 2)
                if any(float(getattr(r, "confidence", 0.0)) >= 0.80
                       and r.x <= _cx <= r.x + r.w
                       and r.y <= _cy <= r.y + r.h for r in regions):
                    kept = cv2.bitwise_or(kept, comp)
                    continue
            ring = cv2.bitwise_and(_dilate(comp, 8), cv2.bitwise_not(comp))
            ring_px = bgr[ring > 0]
            if len(ring_px) < 30:
                continue
            dominant = np.median(ring_px, axis=0).astype(np.uint8)
            dom_sat = int(cv2.cvtColor(dominant.reshape(1, 1, 3), cv2.COLOR_BGR2HSV)[0, 0][1])
            if dom_sat >= 60:
                kept = cv2.bitwise_or(kept, comp)
        base_mask = cv2.bitwise_or(kept, suspect)
    else:
        base_mask = detection.mask
    # Mask discipline audit: the inpaint mask must be the precise
    # mark silhouette, not detector-box unions. Drop base-mask
    # components with little overlay evidence (neither suspect nor
    # detection support), and if the mask still covers an
    # implausible share of the photo, shrink it to the
    # evidence-supported core before any pixel is repainted.
    guard_info = {"mask_guard_shrunk": False, "mask_guard_dropped_px": 0}
    evidence = cv2.bitwise_or(_dilate(suspect, 4), detection.mask) if suspect_px else detection.mask
    n_c, lab_c, stats_c, _ = cv2.connectedComponentsWithStats(base_mask, connectivity=8)
    audited = np.zeros_like(base_mask)
    for i in range(1, n_c):
        comp = np.where(lab_c == i, 255, 0).astype(np.uint8)
        area_c = int(stats_c[i][4])
        ev_frac = float(np.count_nonzero(cv2.bitwise_and(comp, evidence))) / max(1, area_c)
        if area_c > 150 and ev_frac < 0.30:
            guard_info["mask_guard_dropped_px"] += area_c
            continue
        audited = cv2.bitwise_or(audited, comp)
    if np.any(audited):
        base_mask = audited
    if float(np.count_nonzero(base_mask)) / float(base_mask.size) > 0.32:
        core_mask = cv2.bitwise_and(base_mask, _dilate(evidence, 6))
        if np.any(core_mask) and float(np.count_nonzero(core_mask)) < float(np.count_nonzero(base_mask)):
            guard_info["mask_guard_shrunk"] = True
            guard_info["mask_guard_dropped_px"] += int(np.count_nonzero(base_mask)) - int(np.count_nonzero(core_mask))
            base_mask = core_mask
    # Opaque plate/strip components (filled rectangle: corner badge,
    # edge banner) must survive the alpha-evidence shrink/refine
    # below: the alpha model explains the lettering on the plate,
    # not the plate body, so shrinking to alpha evidence leaves the
    # red banner / navy badge body behind with only letter holes
    # cleaned. Snapshot them now; union back after refinement.
    _plate_preserve = np.zeros_like(base_mask)
    for _r_pp in regions:
        if getattr(_r_pp, "fill_box", False) \
                and float(getattr(_r_pp, "confidence", 0.0)) >= 0.80 \
                and _r_pp.w * _r_pp.h >= 0.008 * base_mask.size:
            _plate_preserve[_r_pp.y:_r_pp.y + _r_pp.h,
                            _r_pp.x:_r_pp.x + _r_pp.w] = 255
    # Alpha-evidence shrink: a detector blob (convex hull of a
    # logo plus swept-in scene) must not be repainted wholesale.
    # The alpha model identifies the true silhouette; shrink to
    # it whenever it explains a substantial part of the mask.
    # Scattered tiled-text mask: alpha-evidence shrink/refine is
    # silhouette-shaped and destroys stroke coverage (a2 refined
    # GT recall 0.62 vs detection 0.97, ghost letters survive).
    # Keep the detection mask as-is for scattered marks.
    _nc_s, _l_s, _st_s, _c_s = cv2.connectedComponentsWithStats(
        (base_mask > 0).astype(np.uint8), 8)
    _bx_s, _by_s, _bw_s, _bh_s = cv2.boundingRect(base_mask)
    # Few-component sparse mask = one diagonal text band whose mask
    # swept in scene edges (window frames merged into letters):
    # alpha-evidence shrink/refine trims those edges and is exactly
    # what it needs. Many-component scattered = tiled text, where
    # shrink destroys stroke recall (a2) and stays skipped.
    # Frame-spanning distribution is required: a compact centre
    # logo plus false scene components (sample photo: 16 comps in
    # 65% of width) is not tiled text and needs alpha shrink/refine
    # to trim the scene components, not a scattered skip.
    _scattered0 = (np.count_nonzero(base_mask) / base_mask.size > 0.05
                   and (_nc_s - 1) >= 8
                   and _bw_s > 0.70 * base_mask.shape[1]
                   and _bh_s > 0.50 * base_mask.shape[0])
    # A filled silhouette mask (house logo: bbox fill ~0.9) is
    # already the mark shape; shrinking it to the sparse alpha
    # core leaves the cut-out interior unmasked and the fill
    # keeps the shadow-edge ghost (Track N real photo: refined
    # work cov 0.184 ghost 0.125 vs filled work 0.209 ghost 0).
    # The v6/v7 owner-approved clean used the wide filled mask.
    _det_fill = float(np.count_nonzero(base_mask)) / max(1, _bw_s * _bh_s)
    _filled_silhouette = (_det_fill >= 0.75
                          and float(np.count_nonzero(base_mask)) / float(base_mask.size) <= 0.35
                          and (_nc_s - 1) <= 3)
    if not _scattered0 and not _filled_silhouette and float(np.count_nonzero(base_mask)) / float(base_mask.size) > 0.06:
        alpha_core = _alpha_evidence_core(bgr, base_mask, seed_mask=suspect if suspect_px else None)
        if alpha_core is not None and int(np.count_nonzero(alpha_core)) < int(np.count_nonzero(base_mask)):
            guard_info["mask_guard_shrunk"] = True
            guard_info["mask_guard_dropped_px"] += int(np.count_nonzero(base_mask)) - int(np.count_nonzero(alpha_core))
            base_mask = alpha_core
    # Dominant-component arbitration: one compact mark (centre
    # logo) plus far minor alpha-evidence components (door/floor
    # edges on the sample photo) -- the minors are scene, and
    # keeping them poisons the clean zone and ghost metrics. A
    # genuine second mark dropped here is caught by the remnant/
    # outside gate and flagged, never false-clean.
    _n_dc, _lab_dc, _stats_dc, _cent_dc = cv2.connectedComponentsWithStats(
        (base_mask > 0).astype(np.uint8), 8)
    if _n_dc > 2:
        _areas_dc = _stats_dc[1:, 4]
        _big_dc = int(np.argmax(_areas_dc)) + 1
        _big_area = int(_areas_dc[_big_dc - 1])
        if _big_area >= 0.50 * int(np.count_nonzero(base_mask)):
            _bx_dc, _by_dc, _bw_dc, _bh_dc = [int(v) for v in _stats_dc[_big_dc][:4]]
            _far_dc = max(60.0, 0.25 * min(base_mask.shape[:2]))
            _kept_dc = np.zeros_like(base_mask)
            _dropped_dc = 0
            for _i_dc in range(1, _n_dc):
                _a_dc = int(_stats_dc[_i_dc, 4])
                _cx_dc, _cy_dc = _cent_dc[_i_dc]
                _dx_dc = max(_bx_dc - _cx_dc, 0, _cx_dc - (_bx_dc + _bw_dc))
                _dy_dc = max(_by_dc - _cy_dc, 0, _cy_dc - (_by_dc + _bh_dc))
                if (_i_dc != _big_dc and _a_dc <= 0.20 * _big_area
                        and (_dx_dc ** 2 + _dy_dc ** 2) ** 0.5 > _far_dc):
                    _dropped_dc += _a_dc
                    continue
                _kept_dc[_lab_dc == _i_dc] = 255
            if _dropped_dc and np.any(_kept_dc):
                guard_info["mask_guard_dropped_px"] += _dropped_dc
                base_mask = _kept_dc
    # Mask refinement to alpha evidence (generic route): the final
    # inpaint mask must be the precise mark silhouette, grown/shrunk
    # to measured overlay evidence against a harmonic background --
    # not a detector blob and not a bare stroke trace. Adopt the
    # refinement when it captures the evidence mass without
    # implausible size change.
    refine_info: dict = {}
    if _scattered0:
        refined_mask, refine_info = None, {"refine_applied": False,
                                           "refine_scattered_skip": True}
    else:
        refined_mask, refine_info = _refine_mask_evidence(
            bgr, base_mask, seed_mask=suspect if suspect_px else None)
    if refined_mask is not None and _filled_silhouette:
        # Keep the filled silhouette as the mask; the refinement
        # model (a/W/bg) still judges the result.
        refine_info = dict(refine_info, refine_mask_adopted=False)
    elif refined_mask is not None:
        base_px = int(np.count_nonzero(base_mask))
        ref_px = int(np.count_nonzero(refined_mask))
        if refine_info.get("refine_capture", 0.0) >= 0.80 \
                and 0.12 * base_px <= ref_px <= 2.5 * base_px \
                and ref_px / float(base_mask.size) <= 0.50:
            if ref_px < base_px:
                guard_info["mask_guard_shrunk"] = True
                guard_info["mask_guard_dropped_px"] += base_px - ref_px
            base_mask = refined_mask
        else:
            refine_info = {"refine_applied": False,
                           "refine_reject_capture": refine_info.get("refine_capture")}
    if np.any(_plate_preserve):
        base_mask = cv2.bitwise_or(base_mask, _plate_preserve)
    # Removal mask: precise silhouette dilated to cover the mark's
    # soft alpha fringe. Dilation scales with mark size and
    # softness: a large semi-transparent logo's fringe (JPEG/blur
    # falloff plus LaMa's bright tone at a tight cut edge) needs
    # ~15-25px -- the owner-visible v4 ghost came from a 7px mask
    # on a 144px logo; 21px (v6) removed it totally. Small marks
    # and text strokes keep a tight margin.
    _bx, _by, _bw, _bh = cv2.boundingRect(base_mask)
    dilate_px = int(np.clip(round(0.18 * min(_bw, _bh)), 5, 25))
    if _filled_silhouette:
        # Filled mask already covers the silhouette interior;
        # 25px on top repaints a quarter of the frame and the
        # engine verify rejects LaMa (Track N: work 0.253 score
        # 1.04 vs work 0.209 ghost 0 invented 108).
        dilate_px = min(dilate_px, 12)
    if refine_info.get("refine_a") is not None and refine_info["refine_a"] < 0.30:
        dilate_px = min(25, int(round(dilate_px * 1.15)))
    if is_text:
        dilate_px = min(dilate_px, 8)
    # Scattered tiled-text mask: stroke fringe beyond the tight
    # mask survives an 8px dilation as a visible ghost outline
    # (a2 visual); 15px covers it. Compact logos keep v6 sizing.
    _nc0, _l0, _s0, _c0 = cv2.connectedComponentsWithStats(
        (base_mask > 0).astype(np.uint8), 8)
    # Frame-spanning is required: a refined compact silhouette
    # (house outline + Z) is sparse in its bbox but is ONE logo
    # needing the wide v6 fringe dilation, not tiled text
    # (Track N real photo: dilate 8 left ghost 0.17).
    # Width-spanning: tiled/diagonal text crosses the frame; a
    # tall compact logo (real silhouette 180x237 on 720x326)
    # must not count as scattered.
    _spans_frame = _bw > 0.55 * base_mask.shape[1]
    if (_spans_frame
            and np.count_nonzero(base_mask) / base_mask.size > 0.05
            and ((_nc0 - 1) >= 8
                 or np.count_nonzero(base_mask) / max(1, _bw * _bh) < 0.35)):
        dilate_px = 8
    work_mask = _dilate(base_mask, dilate_px)
    light_mark = True
    if refine_info.get("refine_W") is not None:
        light_mark = float(np.mean(refine_info["refine_W"])) >= 150.0
    # Dark-detail protection punches holes in a scattered text
    # mask (letters over dark scene survive as ghost); it is a
    # compact-logo safeguard, skipped for scattered marks.
    if _scattered0:
        dark_protected_px = 0
    else:
        work_mask, dark_protected_px = _protect_dark_detail(
            bgr, work_mask, refine_info.get("_bg"), light_mark)
        if np.any(_plate_preserve):
            # Letter counters inside an opaque plate are plate, not
            # scene detail: never punch them out of the removal mask.
            work_mask = cv2.bitwise_or(work_mask, _plate_preserve)
    if os.environ.get("WM_SDBG"):
        print(f"MASK base_cov={np.count_nonzero(base_mask)/base_mask.size:.3f} "
              f"work_cov={np.count_nonzero(work_mask)/work_mask.size:.3f} "
              f"dilate={dilate_px} refine={ {k: refine_info.get(k) for k in ('refine_applied','refine_a','refine_capture','refine_W')} } "
              f"suspect_px={suspect_px}", flush=True)
    cleaned = bgr.copy()
    # Scattered mask (tiled text): many components / low bbox fill.
    # The damage gate's invented-dark count scales with covered
    # scene texture there and floors every attempt alike; retries
    # with a grown mask cannot fix it, they only repaint more
    # scene (a2: attempts 2-3 cost 38s, PSNR fell). Stall-break
    # below keeps the honest unverified verdict without the waste.
    _ncomp, _lab, _stats, _c = cv2.connectedComponentsWithStats(
        (base_mask > 0).astype(np.uint8), 8)
    _bbox_area = max(1, _bw * _bh)
    _scattered_mask = (_bw > 0.70 * base_mask.shape[1]
                       and _bh > 0.50 * base_mask.shape[0]
                       and np.count_nonzero(base_mask) / base_mask.size > 0.05
                       and (_ncomp - 1) >= 8)
    scores: list[float] = []
    _best_attempt = None  # (quality, cleaned, score, damage, engine)
    _orig_alpha_cache: dict = {}
    iterations = 0
    ai_failed = False
    engine_attempts: list = []
    engine_used: str | None = None
    deb_info: dict = {}
    coll_info: dict = {}
    engine_used = method
    initial_work_px = int(np.count_nonzero(work_mask))
    base_work = work_mask.copy()
    tone_growth_done = False
    damage_info: dict = {}
    detail_restored_px = 0
    for attempt in range(1, max(1, int(max_iterations)) + 1):
        iterations = attempt
        _t_att = _time.time()
        if os.environ.get("WM_SDBG"):
            print(f"ATTEMPT {attempt} work_cov={np.count_nonzero(work_mask)/work_mask.size:.3f} method={method}", flush=True)
        _deb_candidate = None
        # Boundary deblend is free and exact for translucent marks;
        # try it also when AI is recommended but no model is
        # installed, instead of smearing with Telea. The damage +
        # ghost gate below decides; a bad deblend falls through.
        if attempt == 1 and (method == "ai"
                             or detail.get("ai_recommended")):
            _deb_mask = detection.mask if float(
                np.count_nonzero(detection.mask)) / detection.mask.size <= 0.35 else base_mask
            _cand, _cand_info = _boundary_deblend_fill(bgr, _deb_mask)
            if _cand is not None:
                _cand_info["_deblend_mask"] = _deb_mask
                # Judge in work_mask (includes the fringe): the
                # deblend mask itself excludes the outline pixels
                # a failed deblend leaves behind.
                _cand_damage = _damage_metrics(
                    bgr, _cand, work_mask,
                    W_fit=refine_info.get("refine_W"),
                    bg=refine_info.get("_bg"),
                    deblend_models=_cand_info.get("deblend_models"))
                if (_cand_damage.get("damage_gate_pass")
                        and float(_cand_damage.get("ghost_frac", 1.0)) <= 0.05
                        and float(_cand_info.get("deblend_err_median", 999.0)) <= 60.0):
                    _deb_candidate = (_cand, _cand_info)
                elif os.environ.get("WM_SDBG"):
                    print("DEBLEND-BOUNDARY rejected", _cand_damage, flush=True)
            if _deb_candidate is None:
                # Single-model alpha deblend, original pixels as
                # fallback (scene the model cannot explain stays
                # untouched instead of Telea-warped). Try both the
                # detection mask (diagonal text) and the refined
                # base mask (compact logo whose detection mask is
                # mostly false scene); damage metrics pick. With AI
                # ready only a gate-passing deblend pre-empts LaMa;
                # without AI the best deblend is the candidate and
                # the verify loop + damage gate judge it.
                _deb_options = []
                for _dm in (_dilate(_deb_mask, 4), base_mask):
                    # Excluded pixels must be FILLED (Telea), never
                    # the original watermark pixels: copying the
                    # original back left ~21% of the mark as the
                    # visible outline (v3.2 sample-after).
                    _telea = remove_watermark(
                        bgr, _dm, method="telea", radius=radius, dilate=0)
                    _cand2, _cand2_info = _deblend_fill(
                        bgr, _dm, _telea,
                        seed_a=refine_info.get("refine_a"),
                        seed_W=refine_info.get("refine_W"))
                    if not (_cand2_info.get("deblend_applied")
                            and float(_cand2_info.get(
                                "deblend_frac", 0.0)) >= 0.15):
                        continue
                    _cand2_info["_deblend_mask"] = _dm
                    _dmg2 = _damage_metrics(
                        bgr, _cand2, work_mask,
                        W_fit=refine_info.get("refine_W"), bg=None,
                        deblend_models=_cand2_info.get("deblend_models"))
                    _deb_options.append((
                        (0 if _dmg2.get("damage_gate_pass") else 1,
                         float(_dmg2.get("ghost_frac", 1.0)),
                         int(_dmg2.get("invented_dark_px", 0))),
                        _cand2, _cand2_info, _dmg2))
                if _deb_options:
                    _deb_options.sort(key=lambda t: t[0])
                    _best_deb = _deb_options[0]
                    # Never pre-empt with a gate-failing deblend:
                    # the verify loop then breaks on its floored
                    # score and the outline is what the user is
                    # shown. And never pre-empt ready AI at all:
                    # the deblend ghost gate is blind to its own
                    # outline (sample: ghost 0.016, verified_clean
                    # True, house outline still visible), while
                    # wide-mask LaMa removes it totally. Deblend
                    # is the no-AI candidate; the gate + flagging
                    # judge it there.
                    if (method != "ai"
                            and _best_deb[3].get("damage_gate_pass")):
                        _deb_candidate = (_best_deb[1], _best_deb[2])
        try:
            # Retry re-cleans with the chosen engine only (Track L):
            # re-running the whole engine suite per attempt doubled
            # clean time for a slightly grown mask (real 27.7s x2).
            # Retry escalates to the owner-approved wide-mask LaMa
            # instead of re-running the engine that just failed
            # the gate (lama-fast ghost -> lama-wide/lama).
            _escalate = {"lama-fast": ["lama-wide", "lama"],
                         "migan": ["lama", "lama-wide"],
                         "unblend+migan": ["lama", "lama-wide"],
                         "lama": ["lama-wide"],
                         "unblend+lama": ["lama-wide"]}
            _retry_order = _escalate.get(engine_used) if attempt > 1 else None
            best = None
            if _deb_candidate is not None:
                cleaned, deb_info = _deb_candidate
                engine_used = "deblend-boundary"
                engine_attempts = [{"engine": engine_used,
                                    "deblend_models":
                                        deb_info.get("deblend_models")}]
                best = (cleaned, engine_used, engine_attempts)
            elif method == "ai":
                best = _clean_best_fill(bgr, work_mask,
                                        W_fit=refine_info.get("refine_W"),
                                        order=_retry_order)
            if best is not None:
                # Engine auto-selection (LaMa vs MI-GAN vs unblend
                # combos) inside the verify loop; the loop's remnant
                # checks judge whichever engine filled the mask.
                cleaned, engine_used, engine_attempts = best
            else:
                cleaned = remove_watermark(bgr, work_mask, method=method, radius=radius, dilate=0)
                engine_used = method
                if method in {"ai", "migan"}:
                    cleaned = _hybrid_flat_fill(bgr, cleaned, work_mask, radius)
        except Exception:
            if method not in {"ai", "migan"}:
                raise
            ai_failed = True
            method = "telea"
            detail["ai_recommended"] = True
            cleaned = remove_watermark(bgr, work_mask, method=method, radius=radius, dilate=0)
        # With a precise evidence-refined mask, LaMa reconstructs
        # the scene under the mark directly (proven on the real
        # sample); deblending on top of it re-introduces ghosts
        # whenever alpha is underestimated, so deblend only serves
        # the non-AI path where inpainting alone cannot recover
        # attenuated detail.
        if method not in {"ai", "migan"} and engine_used != "deblend-boundary":
            cleaned, deb_info = _deblend_fill(
                bgr, work_mask, cleaned,
                seed_a=refine_info.get("refine_a"),
                seed_W=refine_info.get("refine_W"))
        # Dark-detail recomposite: restore original compact dark
        # details (handle, plates, sockets) the fill erased or
        # stubbed. A semi-transparent overlay barely changes them,
        # so the original pixels are the truth there.
        if _scattered_mask or engine_used == "deblend-boundary":
            # Deblend preserves attenuated detail by construction;
            # restoring original dark components on top reintroduces
            # mark counters as ghost bump.
            detail_restored_px = 0
        else:
            _restore_zone = work_mask
            if np.any(_plate_preserve):
                _restore_zone = cv2.bitwise_and(
                    work_mask,
                    cv2.bitwise_not(_dilate(_plate_preserve, 10)))
            cleaned, detail_restored_px = _restore_dark_details(
                bgr, cleaned, _restore_zone)
        # Collateral guard: outside the mask neighbourhood the
        # photo must remain the original, untouched.
        _coll_mask = work_mask
        if engine_used == "deblend-boundary" and deb_info.get("_deblend_mask") is not None:
            _coll_mask = cv2.bitwise_or(work_mask, deb_info["_deblend_mask"])
        cleaned, coll_info = _recomposite_outside(bgr, cleaned, _coll_mask)
        # Re-detection (the loop's most expensive step) runs on the
        # first attempt only: its job is catching a strong mark
        # OUTSIDE the cleaned zone that the original detection
        # missed. Once found, the mask expands over it and pixel
        # evidence (unchanged suspect / alpha remnant) judges the
        # retries; re-running the full detector per attempt adds
        # minutes without new information.
        if os.environ.get("WM_SDBG"):
            print(f"ATTEMPT {attempt} fill done {_time.time()-_t_att:.1f}s engine={engine_used}", flush=True)
        if attempt == 1:
            _det_score, det_remnant, rinfo = remnant_score(cleaned, base_mask, skip_large=True)
            if os.environ.get("WM_SDBG"):
                print(f"ATTEMPT {attempt} remnant_score done {_time.time()-_t_att:.1f}s", flush=True)
        else:
            det_remnant = np.zeros(base_mask.shape, np.uint8)
            rinfo = {"strong_outside_mark": False}
        # Remnant evidence, strongest first:
        # 1. unchanged suspect pixels — inpainting only changes masked
        #    pixels, so untouched suspect pixels are remnants by
        #    construction (catches marks every detector missed);
        # 2. whiteness-bump silhouette still present in the cleaned image
        #    near the original suspect area — a ghost overlay, as opposed
        #    to rebuilt scene lines, which carry no whiteness bump;
        # 3. a strong re-detection outside the cleaned zone (conf >= 0.7)
        #    — a mark the original detection missed entirely.
        # Plain re-detection inside the zone is NOT scored: detectors
        # re-flag rebuilt door/window lines, and expanding onto those
        # would blank real structure.
        unchanged_all = np.where(
            np.max(cv2.absdiff(cleaned, bgr), axis=2) < 10, 255, 0).astype(np.uint8)
        # Deblended pixels legitimately change little when alpha is
        # small; they were rebuilt by the alpha model, not skipped.
        if deb_info.get("_deblend_zone") is not None:
            unchanged_all = cv2.bitwise_and(unchanged_all, cv2.bitwise_not(deb_info["_deblend_zone"]))
        unchanged = cv2.bitwise_and(suspect, unchanged_all) if suspect_px else suspect
        un_px = int(np.count_nonzero(unchanged))
        score = min(1.0, (un_px / suspect_px) * 1.2) if (suspect_px >= 40 and un_px >= 40) else 0.0
        remnant = unchanged
        bump_after = bump_suspect(cleaned)
        bump_remnant = cv2.bitwise_and(bump_after, _dilate(suspect, 10)) if suspect_px else bump_after
        # A faint repaint smear still trips the bump test, but at a
        # fraction of the original overlay's bump strength. Only bump
        # pixels retaining >= 40% of their original bump count as ghost.
        after_map = bump_map(cleaned)
        keep = np.where((after_map > 12) & (bump_before_map > 12)
                        & (after_map >= 0.4 * bump_before_map), 255, 0).astype(np.uint8)
        bump_remnant = cv2.bitwise_and(bump_remnant, keep)
        bump_px = int(np.count_nonzero(bump_remnant))
        if bump_px >= 40 and suspect_px >= 40:
            score = max(score, min(1.0, (bump_px / suspect_px) * 1.5))
            remnant = cv2.bitwise_or(remnant, bump_remnant)
        pixel_score = score
        if engine_used == "deblend-boundary":
            # Bump/unchanged evidence cannot judge a deblend:
            # restored scene keeps its bump and faint-alpha pixels
            # legitimately change little. The damage gate
            # (ghost/invented, deblend-aware) plus strong-outside
            # re-detection below judge it instead.
            score = 0.0
            pixel_score = 0.0
        # Alpha-evidence remnant (primary when a refinement model
        # exists): suspect/bump scores cannot tell a ghost from
        # rebuilt scene (a restored shadow edge keeps its bump; a
        # false suspect pixel stays "unchanged" forever), so they
        # chase the mask across real structure. Overlay evidence
        # against the harmonic background measures the ghost
        # directly: trust it for the score and for expansion, and
        # let bump evidence only add a bounded margin.
        alpha_frac = None
        tone_growth = False
        if (engine_used != "deblend-boundary"
                and refine_info.get("refine_applied")
                and refine_info.get("_bg") is not None):
            # Alpha-remnant uses the refinement model; a boundary
            # deblend is judged by its own models (damage gate
            # ghost/invented + bump/unchanged evidence below).
            # Evidence zone, not the filled silhouette: alpha
            # evidence over the whole filled interior counts
            # repainted shadow/door as ghost (Track N real:
            # alpha_frac ~0.24 filled vs 0.078 evidence zone).
            _ev_zone = refined_mask if refined_mask is not None else base_mask
            zone_mask = cv2.bitwise_or(_ev_zone, suspect) if suspect_px else _ev_zone
            alpha_frac, alpha_remnant, bump_frac, bump_mask = _alpha_remnant(
                cleaned, zone_mask, refine_info["refine_W"], refine_info["_bg"])
            # Relative alpha score: white-on-white repaint keeps
            # absolute alpha evidence ~0.13 with no ghost, while
            # the original mark measures 0.38 in the same zone
            # (Track N real). A surviving ghost retains most of
            # the original evidence (ratio -> 1); a clean repaint
            # retains ~1/3 (bright scene vs Telea background).
            # Absolute score still caps faint-mark cases.
            _orig_frac = _orig_alpha_cache.get("frac")
            if _orig_frac is None:
                _orig_frac = _alpha_remnant(
                    bgr, zone_mask, refine_info["refine_W"],
                    refine_info["_bg"])[0]
                _orig_alpha_cache["frac"] = _orig_frac
            _ratio = alpha_frac / max(0.05, _orig_frac)
            _rel_score = min(1.0, max(0.0, (_ratio - 0.35) / 0.45))
            score_alpha = min(min(1.0, alpha_frac / 0.24), _rel_score)
            if os.environ.get("WM_SDBG"):
                print(f"ALPHA orig_frac={_orig_frac:.4f} clean_frac={alpha_frac:.4f} ratio={_ratio:.3f} bump_frac={bump_frac:.4f}", flush=True)
            # Bump margin only where bump pixels carry alpha
            # evidence: a repainted shadow edge keeps its bump but
            # has no overlay evidence, and must not hold the score
            # above threshold after the ghost is gone.
            supported_bump = cv2.bitwise_and(
                bump_remnant, _dilate(bump_mask, 6))
            supported_px = int(np.count_nonzero(supported_bump))
            margin_score = min(1.0, (supported_px / suspect_px) * 1.5) \
                if (supported_px >= 40 and suspect_px >= 40) else 0.0
            score = max(score_alpha, min(margin_score, score_alpha + 0.10))
            # Tone residual: broad weak evidence means the fill kept
            # the mark's bright fringe tone. Score it and grow the
            # mask outward on the retry (fringe chase), instead of
            # accepting a clean the owner can still see. Growth is
            # one bounded step and requires real ghost evidence
            # alongside the tone, so repaint texture cannot chase
            # the mask across the scene.
            if bump_frac > 0.35 and alpha_frac > 0.03 \
                    and not tone_growth_done:
                score = max(score, 0.35)
                tone_growth = True
                remnant = cv2.bitwise_or(remnant, bump_mask)
            pixel_score = score
            remnant = cv2.bitwise_or(alpha_remnant,
                                     cv2.bitwise_and(remnant, _dilate(alpha_remnant, 6)))
        if rinfo.get("strong_outside_mark"):
            # Detector re-flagging alone is not proof (it re-flags rebuilt
            # scene on flat synthetic-like photos). The outside mark must
            # carry pixel evidence: bump pixels that persist from the
            # original overlay.
            evidence = cv2.bitwise_or(keep, bump_suspect(bgr))
            outside_ev = cv2.bitwise_and(det_remnant, _dilate(evidence, 6))
            if os.environ.get("WM_SDBG"):
                print(f"OUTSIDE ev_px={int(np.count_nonzero(outside_ev))} "
                      f"rinfo={rinfo}", flush=True)
            _out_px = int(np.count_nonzero(outside_ev))
            # Cap: re-detection of rebuilt scene (door/wall
            # silhouette, real sample outside_ev = 10% of frame)
            # is not a missed mark; a missed logo is compact.
            if max(300, 0.004 * bgr.shape[0] * bgr.shape[1]) <= _out_px <= 0.06 * bgr.shape[0] * bgr.shape[1]:
                # With an alpha model available, the outside mark must
                # also carry overlay evidence in the cleaned image;
                # scene bump pixels (shadow edges) alone do not floor
                # the score.
                outside_ok = True
                if refine_info.get("refine_applied"):
                    _of, _om, _ob, _obm = _alpha_remnant(
                        cleaned, outside_ev, refine_info["refine_W"],
                        refine_info["_bg"])
                    outside_ok = _of >= 0.05 or _ob >= 0.30
                if outside_ok:
                    score = max(score, 0.5)
                    remnant = cv2.bitwise_or(remnant, outside_ev)
        # Damage gate: remnant metrics alone must never pass a
        # photo. Invented dark detail, lost compact detail, or a
        # ghost residual shape fails the attempt and forces a retry
        # (or an honest below-gate confidence when retries end).
        _pre_damage_score = score
        # Judge in the SAME zone the fill engine was selected in
        # (work_mask, the dilated removal mask). Judging the
        # smaller refined base_mask concentrated retained pixels
        # and false-flagged visually total AI cleans (sample:
        # ghost 0.16 base zone vs 0.065 work zone); the gate
        # threshold itself is unchanged.
        damage_info = _damage_metrics(
            bgr, cleaned, work_mask,
            W_fit=refine_info.get("refine_W"),
            # Refine bg is harmonic over the refined mask, not the
            # deblend zone; judging a deblend against it inflates
            # ghost. W alone enables alpha/scene-gradient checks.
            bg=(None if engine_used == "deblend-boundary"
                else refine_info.get("_bg")),
            deblend_models=(deb_info.get("deblend_models")
                            if engine_used == "deblend-boundary"
                            else None),
            plate_mask=_plate_preserve if np.any(_plate_preserve) else None)
        if os.environ.get("WM_SDBG"):
            print(f"ATTEMPT {attempt} score={score:.3f} pixel={pixel_score:.3f} "
                  f"dmg_pass={damage_info['damage_gate_pass']} "
                  f"invented={damage_info['invented_dark_px']} "
                  f"ghost={damage_info['ghost_frac']} alpha_frac={alpha_frac}", flush=True)
        if not damage_info["damage_gate_pass"]:
            # Invented/lost detail is hard damage: floor 0.5.
            # Ghost-only failure scales with ghost severity so a
            # faint-outline candidate (pixel score clean, nothing
            # invented or lost) keeps an honest mid confidence for
            # human review instead of the same score as a wreck.
            _inv_lim = max(300, int(0.004 * int(np.count_nonzero(
                _dilate(base_mask, 15)))))
            if (int(damage_info.get("invented_dark_px", 0)) <= _inv_lim
                    and float(damage_info.get("lost_detail_frac", 0.0)) <= 0.25):
                _floor = min(0.5, 2.0 * float(
                    damage_info.get("ghost_frac", 0.25)))
            else:
                _floor = 0.5
            score = max(score, _floor)
            pixel_score = max(pixel_score, _floor)
        elif ((alpha_frac is None or alpha_frac <= 0.12)
                and float(damage_info.get("ghost_frac", 1.0)) <= 0.02
                and REMNANT_THRESHOLD < score <= 0.35):
            # Score calibration (Track L): alpha-remnant measures
            # restored scene (shadow/door edges) as overlay evidence
            # against the harmonic background. When the damage gate
            # and scene-aware ghost check both pass and alpha
            # evidence is weak (real sample: bump score 0.279,
            # ghost 0, invented 45-86 at v7 quality), the bump/alpha
            # component alone must not veto verified-clean. Strong
            # evidence (score >0.35 or alpha_frac >0.12) still
            # scores normally, as does any damage-gate failure.
            score = min(score, REMNANT_THRESHOLD - 0.01)
            pixel_score = min(pixel_score, REMNANT_THRESHOLD - 0.01)
        # Stall guard: when expansion stops adding mask area and pixel
        # evidence (unchanged suspect + bump ghost) is already clean, a
        # detector-only floor must not keep the loop eroding scene or
        # cap confidence — pixel evidence is the honest signal.
        # Retries restart from the single wide-mask base plus the
        # current remnant evidence (never cumulative dilation):
        # repeated fringe-chase passes accumulate damage.
        new_work = edge_aware_dilate(bgr, cv2.bitwise_or(base_work, remnant),
                                     base_px=2, is_text=is_text, is_jpeg=is_jpeg)
        if tone_growth:
            # Fringe chase: the fill kept bright tone at the cut
            # edge, so the next pass repaints a wider margin (one
            # bounded step; repeated growth repaints scene flat).
            new_work = _dilate(new_work, 5)
            tone_growth_done = True
        # Expansion must not re-swallow protected dark detail.
        if not _scattered_mask:
            new_work, _dp = _protect_dark_detail(
                bgr, new_work, refine_info.get("_bg"), light_mark)
            if np.any(_plate_preserve):
                new_work = cv2.bitwise_or(new_work, _plate_preserve)
        # Growth cap: expansion may refine the mark area, never swallow
        # the scene. Beyond the cap the mask stops growing and the stall
        # guard below lets pixel evidence decide. The cap accounts for
        # the size-scaled fringe dilation already in work_mask.
        cap_px = max(int(np.count_nonzero(base_mask)) * 2.2,
                     initial_work_px * 1.35) + 0.03 * base_mask.size
        if int(np.count_nonzero(new_work)) > cap_px:
            new_work = work_mask
        grew = int(np.count_nonzero(new_work)) > int(np.count_nonzero(work_mask)) * 1.02
        if not grew and pixel_score <= REMNANT_THRESHOLD and score > pixel_score:
            score = pixel_score
        scores.append(round(score, 3))
        _quality = (0 if damage_info.get("damage_gate_pass") else 1,
                    round(score, 3),
                    float(damage_info.get("ghost_frac", 1.0)),
                    int(damage_info.get("invented_dark_px", 0)))
        if _best_attempt is None or _quality < _best_attempt[0]:
            _best_attempt = (_quality, cleaned.copy(), round(score, 3),
                             dict(damage_info), engine_used,
                             detail_restored_px)
        if (engine_used == "deblend-boundary"
                and damage_info.get("damage_gate_pass")
                and pixel_score == 0.0):
            # A passing deblend must not be repainted because a
            # re-detection flagged scene outside the zone; the
            # honest score stands, the candidate is kept.
            break
        if score <= REMNANT_THRESHOLD or attempt == max_iterations:
            break
        if not grew:
            # Retry would rerun identical mask/engines (a4 spent
            # two extra attempts reproducing score 0.664 exactly).
            break
        if (_scattered_mask and not damage_info["damage_gate_pass"]
                and _pre_damage_score <= REMNANT_THRESHOLD):
            # Sole blocker is the damage gate on a scattered mask;
            # mask growth cannot reduce invented-dark texture
            # counts. Keep honest unverified verdict, stop here.
            break
        # Expand: current mask + remnant pixels (including any strong mark
        # re-detection found outside the original zone), grown edge-aware
        # so halos of the newly included mark are covered too.
        work_mask = new_work
        # A retry is a hard case by definition: prefer AI when available.
        if detail["ai_ready"] and method not in {"ai", "migan"} and (prefer or "auto").lower() == "auto":
            method = "ai"
    if _best_attempt is not None and scores \
            and _best_attempt[2] <= scores[-1]:
        # A retry that made things worse must not replace the best
        # candidate the user will be shown.
        (_q, cleaned, _best_score, damage_info, engine_used,
         detail_restored_px) = _best_attempt
        scores[-1] = _best_score
    final_remnant = scores[-1] if scores else 1.0
    # --- False-clean gates (five-case hunt, case 3) ---
    # Detector silence after cleaning never verifies by itself:
    # the same detector that missed a diagonal tiled mark also
    # misses it afterwards, and a hallucinated silhouette region
    # "cleaned" with ~0 change inside the true mark auto-accepted
    # at conf 0.864. Verification requires (a) actual change
    # inside the claimed mark area, (b) alpha-overlay evidence
    # mostly gone vs the original in the same zone, and (c) for a
    # single uncorroborated silhouette-logo region, strong
    # change+alpha evidence (a building can hallucinate a house
    # logo; corroboration = another region kind / fill plate).
    _changed_frac = 0.0
    _base_px = int(np.count_nonzero(base_mask))
    if _base_px:
        _diff = np.max(cv2.absdiff(cleaned, bgr), axis=2)
        _changed_frac = float(np.count_nonzero(
            (_diff > 12) & (base_mask > 0))) / _base_px
    _alpha_ratio = None
    if refine_info.get("refine_W") is not None \
            and refine_info.get("_bg") is not None:
        try:
            _zone_fc = cv2.bitwise_or(base_mask, suspect) \
                if suspect_px else base_mask
            _af_clean = _alpha_remnant(
                cleaned, _zone_fc, refine_info["refine_W"],
                refine_info["_bg"])[0]
            _af_orig = _alpha_remnant(
                bgr, _zone_fc, refine_info["refine_W"],
                refine_info["_bg"])[0]
            if _af_orig > 0.02:
                _alpha_ratio = float(_af_clean / _af_orig)
        except Exception:
            _alpha_ratio = None
    _kinds = {getattr(r, "kind", "") for r in regions}
    _uncorroborated = (
        len(regions) == 1 and _kinds == {"logo"}
        and not getattr(regions[0], "fill_box", False)
        and float(np.count_nonzero(detection.mask)) / detection.mask.size >= 0.02)
    _false_clean_block = False
    if _changed_frac < 0.35 and not (
            _alpha_ratio is not None and _alpha_ratio <= 0.35):
        _false_clean_block = True
    if _alpha_ratio is not None and _alpha_ratio > 0.65 \
            and _changed_frac < 0.60:
        _false_clean_block = True
    # A deblend's own ghost gate is blind to its outline (sample
    # no-AI: ghost 0.016, verified True, outline visible). A
    # deblend only verifies when alpha-overlay evidence is
    # almost entirely gone; otherwise it is a flagged candidate
    # and the AI download card is the honest next step.
    if engine_used == "deblend-boundary" and not (
            _alpha_ratio is not None and _alpha_ratio <= 0.20
            and _changed_frac >= 0.60):
        _false_clean_block = True
    if _uncorroborated and not (
            _changed_frac >= 0.60
            and (_alpha_ratio is None or _alpha_ratio <= 0.25)
            and float(damage_info.get("ghost_frac", 1.0)) <= 0.02):
        _false_clean_block = True
    if _false_clean_block and final_remnant <= REMNANT_THRESHOLD:
        final_remnant = 0.5
        if scores:
            scores[-1] = final_remnant
    confidence = verified_confidence(detection.confidence, final_remnant,
                                     hard=detail["hard"], ai_ready=detail["ai_ready"] and not ai_failed)
    info = {
        "method": method,
        "engine": engine_used or method,
        "engine_attempts": engine_attempts,
        "iterations": iterations,
        "remnant_scores": scores,
        "remnant_score": final_remnant,
        # No verified_clean while damage metrics are high: the
        # damage gate (invented/lost detail, ghost) must pass too.
        "verified_clean": bool(final_remnant <= REMNANT_THRESHOLD
                               and damage_info.get("damage_gate_pass", True)),
        "damage_gate_pass": bool(damage_info.get("damage_gate_pass", True)),
        "invented_dark_px": int(damage_info.get("invented_dark_px", 0)),
        "lost_detail_px": int(damage_info.get("lost_detail_px", 0)),
        "lost_detail_frac": float(damage_info.get("lost_detail_frac", 0.0)),
        "ghost_frac": float(damage_info.get("ghost_frac", 0.0)),
        "detail_restored_px": int(detail_restored_px),
        "detection_confidence": round(float(detection.confidence), 3),
        "confidence": confidence,
        "hard_mask": detail["hard"],
        "hard_reasons": detail["reasons"],
        "ai_ready": detail["ai_ready"],
        "ai_recommended": bool(detail["ai_recommended"] or ai_failed),
        "mask_hash": mask_hash(work_mask),
        "final_mask": work_mask,
        "engine_version": CLEAN_ENGINE_VERSION,
        "mask_detail": {k: detail[k] for k in ("gradient_density", "border_std", "fill_ratio", "bbox_frac", "coverage", "mask_pixels")},
        "deblend_applied": bool(deb_info.get("deblend_applied")),
        "deblend_frac": deb_info.get("deblend_frac", 0.0),
        "deblend_a": deb_info.get("deblend_a"),
        "collateral_frac_changed": coll_info.get("collateral_frac_changed", 0.0),
        "collateral_mad": coll_info.get("collateral_mad", 0.0),
        "mask_guard_shrunk": guard_info["mask_guard_shrunk"],
        "mask_guard_dropped_px": guard_info["mask_guard_dropped_px"],
        "mask_refined": bool(refine_info.get("refine_applied")),
        "refine_a": refine_info.get("refine_a"),
        "refine_capture": refine_info.get("refine_capture"),
        "alpha_remnant_frac": (round(float(alpha_frac), 4)
                               if alpha_frac is not None else None),
        "remnant_info": rinfo if isinstance(rinfo, dict) else {},
        "changed_frac_in_mask": round(_changed_frac, 4),
        "alpha_remnant_ratio": (round(_alpha_ratio, 4)
                                if _alpha_ratio is not None else None),
        "false_clean_blocked": bool(_false_clean_block),
        "dark_protected_px": int(dark_protected_px),
        "engine_used": engine_used,
        "mask_dilate_px": int(dilate_px),
    }
    # Classification for the service layer: generic evidence plus the
    # post-clean verification. "clean" is never claimed while a
    # remnant survives (verified_clean False keeps the mark's
    # category, so the image routes to review, not to "clean").
    try:
        from .autodetect import build_classification
        info["classification"] = build_classification(
            detection, verified_clean=info["verified_clean"])
    except Exception:
        pass
    return cleaned, info


def auto_remove_watermark(
    image: ImageLike,
    prefer: str = "auto",
    radius: int = 3,
    dilate: int = 2,
    is_jpeg: bool | None = None,
) -> tuple[np.ndarray, dict]:
    """
    Fully automatic mode: the system finds the watermark/logo itself and removes it.

    prefer: "auto" (system chooses AI or fast), "ai", or "fast".
    Returns (cleaned_image, info) where info includes detected/confidence/regions/method/mask.
    confidence is the VERIFIED post-clean score (see verified_confidence):
    detection confidence discounted by whatever re-detection still finds in
    the cleaned result. info also carries iterations, remnant_scores,
    ai_recommended ("AI clean recommended — download in Settings") and the
    cache identity fields (mask_hash, engine_version).
    """
    bgr, alpha = _to_bgr_and_alpha(image)
    if is_jpeg is None:
        is_jpeg = isinstance(image, (str, Path)) and Path(image).suffix.lower() in {".jpg", ".jpeg"}
    from .autodetect import detect_watermark_mask

    detection = detect_watermark_mask(bgr)
    info = detection.as_dict()
    info["mask"] = detection.mask
    if not detection.detected:
        info.update({"method": "none", "iterations": 0, "remnant_scores": [],
                     "remnant_score": 0.0, "verified_clean": True,
                     "detection_confidence": round(float(detection.confidence), 3),
                     "ai_recommended": False, "engine_version": CLEAN_ENGINE_VERSION})
        # Honesty rule: absence of detection is not proof of clean.
        # The classification only says "clean" when an independent
        # overlay-suspect scan also finds nothing; otherwise it
        # stays "clean_candidate" for the service layer to review.
        try:
            from .autodetect import build_classification
            suspect_px = int(np.count_nonzero(
                suspect_mask(bgr, detection.regions, reference_mask=detection.mask)))
            info["classification"] = build_classification(
                detection, verified_clean=(suspect_px == 0))
            info["classification"]["suspect_px"] = suspect_px
        except Exception:
            pass
        return _from_bgr_and_alpha(bgr.copy(), alpha), info
    cleaned, vinfo = clean_with_verify(bgr, detection, prefer=prefer, radius=radius,
                                       dilate=dilate, is_jpeg=bool(is_jpeg))
    info.update(vinfo)
    return _from_bgr_and_alpha(cleaned, alpha), info


def _load_font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "DejaVuSans-Bold.ttf",
        "DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "C:\\Windows\\Fonts\\arialbd.ttf",
        "C:\\Windows\\Fonts\\arial.ttf",
    ]
    for candidate in candidates:
        try:
            return ImageFont.truetype(candidate, size=size)
        except Exception:
            continue
    return ImageFont.load_default()


def _corner_xy(size: tuple[int, int], box: tuple[int, int], position: str, margin: int) -> tuple[int, int]:
    w, h = size
    bw, bh = box
    position = (position or "bottom-right").lower()
    if position == "top-left":
        return margin, margin
    if position == "top-right":
        return max(margin, w - bw - margin), margin
    if position == "bottom-left":
        return margin, max(margin, h - bh - margin)
    if position == "center":
        return max(0, (w - bw) // 2), max(0, (h - bh) // 2)
    return max(margin, w - bw - margin), max(margin, h - bh - margin)  # bottom-right


def paste_logo(
    image: ImageLike,
    logo: ImageLike,
    position: str = "bottom-right",
    width_percent: float = 18.0,
    margin: int = 24,
    opacity: float = 1.0,
    rect: Optional[Rect] = None,
) -> np.ndarray:
    """Paste a replacement logo after cleaning. Use rect to place it exactly."""
    bgr, alpha = _to_bgr_and_alpha(image)
    base = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
    if alpha is not None:
        base.putalpha(Image.fromarray(alpha))

    if isinstance(logo, (str, Path)):
        logo_img = Image.open(logo).convert("RGBA")
    elif isinstance(logo, Image.Image):
        logo_img = logo.convert("RGBA")
    elif isinstance(logo, np.ndarray):
        lbgr, lalpha = _to_bgr_and_alpha(logo)
        logo_img = Image.fromarray(cv2.cvtColor(lbgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
        if lalpha is not None:
            logo_img.putalpha(Image.fromarray(lalpha))
    else:
        raise TypeError("logo must be a path, PIL Image, or numpy array")

    if rect is not None:
        x, y, rw, rh = [int(v) for v in rect]
        logo_img = logo_img.resize((max(1, rw), max(1, rh)), Image.LANCZOS)
        xy = (x, y)
    else:
        target_w = max(1, int(base.width * float(width_percent) / 100.0))
        ratio = target_w / max(1, logo_img.width)
        target_h = max(1, int(logo_img.height * ratio))
        logo_img = logo_img.resize((target_w, target_h), Image.LANCZOS)
        xy = _corner_xy(base.size, logo_img.size, position, int(margin))

    if opacity < 1.0:
        a = logo_img.getchannel("A").point(lambda v: int(v * max(0.0, min(1.0, opacity))))
        logo_img.putalpha(a)
    base.alpha_composite(logo_img, dest=xy)
    out = np.array(base)
    result_bgr = cv2.cvtColor(out[:, :, :3], cv2.COLOR_RGB2BGR)
    return _from_bgr_and_alpha(result_bgr, out[:, :, 3] if alpha is not None else None)


def add_text(
    image: ImageLike,
    text: str,
    position: str = "bottom-right",
    font_size: int = 42,
    colour: tuple[int, int, int] = (255, 255, 255),
    opacity: float = 0.85,
    margin: int = 24,
) -> np.ndarray:
    """Add replacement text, for example your new company name."""
    bgr, alpha = _to_bgr_and_alpha(image)
    base = Image.fromarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)).convert("RGBA")
    if alpha is not None:
        base.putalpha(Image.fromarray(alpha))
    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = _load_font(int(font_size))
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x, y = _corner_xy(base.size, (tw, th), position, int(margin))
    a = int(255 * max(0.0, min(1.0, opacity)))
    draw.text((x - bbox[0], y - bbox[1]), text, font=font, fill=(colour[0], colour[1], colour[2], a))
    base.alpha_composite(overlay)
    out = np.array(base)
    result_bgr = cv2.cvtColor(out[:, :, :3], cv2.COLOR_RGB2BGR)
    return _from_bgr_and_alpha(result_bgr, out[:, :, 3] if alpha is not None else None)


def iter_image_files(folder: str | Path, recursive: bool = False) -> Iterable[Path]:
    root = Path(folder)
    pattern = "**/*" if recursive else "*"
    for path in sorted(root.glob(pattern)):
        if path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS:
            yield path


def batch_remove(
    input_dir: str | Path,
    output_dir: str | Path,
    mask: Optional[ImageLike] = None,
    rect: Optional[Rect] = None,
    method: str = "telea",
    radius: int = 3,
    dilate: int = 2,
    recursive: bool = False,
    suffix: str = "_clean",
    auto: bool = False,
    prefer: str = "auto",
) -> list[Path]:
    """
    Clean many images with the same mask template or rectangle.

    Best for company/product photos where the watermark sits in the same place.
    If image sizes differ, the mask template is resized to each image.
    With auto=True, each image is detected separately — no mask template needed.
    """
    if not auto and mask is None and rect is None:
        raise ValueError("Give either a mask template or a rect, or use auto=True")
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    mask_resolved = Path(mask).resolve() if isinstance(mask, (str, Path)) else None
    outputs: list[Path] = []
    for path in iter_image_files(input_dir, recursive=recursive):
        if mask_resolved is not None and path.resolve() == mask_resolved:
            continue
        image = load_image(path)
        if auto:
            cleaned, _info = auto_remove_watermark(image, prefer=prefer, radius=radius, dilate=dilate)
        elif rect is not None:
            cleaned = remove_with_rect(image, rect, method=method, radius=radius, dilate=dilate)
        else:
            cleaned = remove_watermark(image, mask, method=method, radius=radius, dilate=dilate)
        rel_parent = path.parent.relative_to(Path(input_dir)) if recursive else Path(".")
        out_path = out_root / rel_parent / f"{path.stem}{suffix}{path.suffix}"
        outputs.append(save_image(cleaned, out_path))
    return outputs
