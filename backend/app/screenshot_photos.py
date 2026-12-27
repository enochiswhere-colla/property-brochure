"""Extract the actual listing photos from a listing screenshot.

A screenshot import used to keep only OCR text; the photos visible in
the screenshot were thrown away. This module finds large photo regions
in a screenshot and returns them as crops the coordinator can save
through the normal ``add_image_bytes`` path (rights stay ``unknown`` --
extracting a crop grants no reuse rights, and the rights-gated clean
check applies exactly as for any other imported photo).

Method (Pillow only; numpy used when present, OpenCV never required):
1. Downscale for analysis; classify grid cells as photo-like vs page.
   Page/text cells are mostly near-white; UI bars/buttons are flat
   solid colour. Photo cells are neither: low white fraction AND real
   texture (colour spread / edge energy).
2. Close small holes (plain sky/wall inside a photo), take connected
   components, split merged galleries at full white gutters.
3. Filter: minimum size, aspect, fill ratio -- text blocks, header
   bars and button strips are rejected by construction + size.
4. Refine each box to the photo's real edges, crop from the original
   resolution image, dedupe by sha256 + perceptual hash.

Honest limits: a photo that is itself mostly white/flat (e.g. an
empty white room filling the frame) may be missed or scored low;
confidence is reported per crop so the UI can ask the user to check.
Nothing is invented: every crop is pixels from the screenshot given.
"""
from __future__ import annotations

import hashlib
import io
from pathlib import Path

from PIL import Image, ImageOps

from .images import phash, phash_distance

_ANALYSIS_MAX_W = 1000
_CELL = 16            # analysis pixels per grid cell
_MIN_W = 200          # original pixels: smaller is an icon/thumbnail
_MIN_H = 140
_MIN_AREA_FRAC = 0.02
_MAX_ASPECT = 3.4     # wider/taller than this is a strip, not a photo
_MIN_FILL = 0.5       # photo-like cells inside the box


def _load_image(source) -> Image.Image:
    if isinstance(source, Image.Image):
        img = source
    elif isinstance(source, (bytes, bytearray)):
        img = Image.open(io.BytesIO(bytes(source)))
        img.load()
    elif isinstance(source, (str, Path)):
        img = Image.open(source)
        img.load()
    else:
        raise ValueError("Screenshot must be image bytes, a path, or a PIL image.")
    return ImageOps.exif_transpose(img).convert("RGB")


def _cell_grid(img: Image.Image):
    """(grid, scale, small): grid[y][x] 2 = textured photo cell,
    1 = flat coloured cell (plain sky/wall -- or a UI bar), 0 = page.
    Only 2-cells seed a photo; 1-cells join only when touching a seed,
    so a solid header/button strip alone is never a "photo".
    numpy fast path, Pillow fallback."""
    scale = min(1.0, _ANALYSIS_MAX_W / max(img.width, 1))
    aw = max(1, int(round(img.width * scale)))
    ah = max(1, int(round(img.height * scale)))
    small = img.resize((aw, ah), Image.LANCZOS) if scale < 1 else img
    cols = max(1, aw // _CELL)
    rows = max(1, ah // _CELL)
    grid = [[0] * cols for _ in range(rows)]
    try:
        import numpy as np
        a = np.asarray(small, dtype=np.float32)
        white = (a.min(axis=2) > 240)
        # Edge energy: mean absolute neighbour difference (grey).
        grey = a.mean(axis=2)
        edge = np.zeros_like(grey)
        edge[:, :-1] += np.abs(np.diff(grey, axis=1))
        edge[:-1, :] += np.abs(np.diff(grey, axis=0))
        for gy in range(rows):
            for gx in range(cols):
                ys, xs = slice(gy * _CELL, (gy + 1) * _CELL), \
                    slice(gx * _CELL, (gx + 1) * _CELL)
                cell = a[ys, xs]
                if cell.size == 0:
                    continue
                white_frac = float(white[ys, xs].mean())
                spread = float(cell.reshape(-1, 3).std(axis=0).mean())
                energy = float(edge[ys, xs].mean())
                if white_frac < 0.45 and (spread > 14 or energy > 7):
                    grid[gy][gx] = 2
                elif white_frac < 0.2:
                    sat = float((cell.max(axis=2) - cell.min(axis=2)).mean())
                    if sat > 35 or float(cell.mean()) < 200:
                        grid[gy][gx] = 1
    except Exception:
        px = small.load()
        for gy in range(rows):
            for gx in range(cols):
                samples = []
                sats = []
                white_n = 0
                for y in range(gy * _CELL, (gy + 1) * _CELL, 4):
                    for x in range(gx * _CELL, (gx + 1) * _CELL, 4):
                        r, g, b = px[x, y][:3]
                        samples.append((r + g + b) / 3)
                        sats.append(max(r, g, b) - min(r, g, b))
                        if min(r, g, b) > 240:
                            white_n += 1
                if not samples:
                    continue
                mean = sum(samples) / len(samples)
                spread = (sum((s - mean) ** 2 for s in samples)
                          / len(samples)) ** 0.5
                if white_n / len(samples) < 0.45 and spread > 14:
                    grid[gy][gx] = 2
                elif white_n / len(samples) < 0.2 and \
                        (sum(sats) / len(sats) > 35 or mean < 200):
                    grid[gy][gx] = 1
    return grid, scale, small


def _close_holes(grid):
    """Fill a non-photo cell surrounded by photo cells (plain sky/wall
    inside one photo). One pass; UI strips have page on one side and
    are not surrounded, so they stay excluded."""
    rows, cols = len(grid), len(grid[0]) if grid else 0
    out = [row[:] for row in grid]
    for y in range(rows):
        for x in range(cols):
            if grid[y][x] == 2:
                continue
            n = sum(1 for dy in (-1, 0, 1) for dx in (-1, 0, 1)
                    if (dy or dx) and 0 <= y + dy < rows
                    and 0 <= x + dx < cols and grid[y + dy][x + dx] == 2)
            if n >= 6:
                out[y][x] = 2
    return out


def _components(grid):
    """Connected textured (2) cells, grown into touching flat (1)
    cells -- plain sky/wall at a photo's edge belongs to the photo,
    while an isolated flat UI bar has no textured seed and is ignored.
    ``cells`` counts textured cells (for the fill ratio)."""
    rows, cols = len(grid), len(grid[0]) if grid else 0
    seen = [[False] * cols for _ in range(rows)]
    boxes = []
    for y in range(rows):
        for x in range(cols):
            if grid[y][x] != 2 or seen[y][x]:
                continue
            stack, cells, grown = [(y, x)], [], []
            seen[y][x] = True
            while stack:
                cy, cx = stack.pop()
                (cells if grid[cy][cx] == 2 else grown).append((cy, cx))
                for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    ny, nx = cy + dy, cx + dx
                    if 0 <= ny < rows and 0 <= nx < cols \
                            and grid[ny][nx] >= 1 and not seen[ny][nx]:
                        seen[ny][nx] = True
                        stack.append((ny, nx))
            cells = cells + grown
            ys = [c[0] for c in cells]
            xs = [c[1] for c in cells]
            boxes.append({"gx0": min(xs), "gy0": min(ys),
                          "gx1": max(xs) + 1, "gy1": max(ys) + 1,
                          "cells": len(cells)})
    return boxes


def _white_gutter_splits(small: Image.Image, box):
    """Split an analysis-pixel box at full near-white gutters (gallery
    grids merged into one component). Returns list of boxes."""
    x0, y0, x1, y1 = box
    if x1 - x0 < 40 or y1 - y0 < 40:
        return [box]
    try:
        import numpy as np
        a = np.asarray(small.crop((x0, y0, x1, y1)))
        white = a.min(axis=2) > 242
        col_white = white.mean(axis=0)
        row_white = white.mean(axis=1)
    except Exception:
        return [box]

    def runs(frac, min_run=5):
        out, start = [], None
        for i, v in enumerate(frac):
            if v > 0.98 and start is None:
                start = i
            elif v <= 0.98 and start is not None:
                if i - start >= min_run and start > 8 and i < len(frac) - 8:
                    out.append((start, i))
                start = None
        return out

    for a0, a1 in runs(col_white):
        left = _white_gutter_splits(small, (x0, y0, x0 + a0, y1))
        right = _white_gutter_splits(small, (x0 + a1, y0, x1, y1))
        return left + right
    for a0, a1 in runs(row_white):
        top = _white_gutter_splits(small, (x0, y0, x1, y0 + a0))
        bottom = _white_gutter_splits(small, (x0, y0 + a1, x1, y1))
        return top + bottom
    return [box]


def _refine(small: Image.Image, box):
    """Trim box edges (analysis px) that are mostly near-white page,
    so the crop is the photo, not photo + caption strip."""
    x0, y0, x1, y1 = box
    try:
        import numpy as np
        a = np.asarray(small)
        nonwhite = a.min(axis=2) <= 240
    except Exception:
        return box
    while y1 - y0 > 30 and nonwhite[y0, x0:x1].mean() < 0.5:
        y0 += 1
    while y1 - y0 > 30 and nonwhite[y1 - 1, x0:x1].mean() < 0.5:
        y1 -= 1
    while x1 - x0 > 30 and nonwhite[y0:y1, x0].mean() < 0.5:
        x0 += 1
    while x1 - x0 > 30 and nonwhite[y0:y1, x1 - 1].mean() < 0.5:
        x1 -= 1
    return (x0, y0, x1, y1)


def _iou(a, b) -> float:
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1, y1 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union else 0.0


def detect_photo_regions(source, max_photos: int = 12) -> list[dict]:
    """Photo regions in one screenshot: [{box:(x,y,x1,y1), bbox:{...},
    width, height, confidence, fill}] in original pixels, largest
    first. No image bytes (see extract_screenshot_photos)."""
    img = _load_image(source)
    grid, scale, small = _cell_grid(img)
    if not grid or not grid[0]:
        return []
    grid = _close_holes(grid)
    candidates = []
    for comp in _components(grid):
        bw = (comp["gx1"] - comp["gx0"]) * _CELL
        bh = (comp["gy1"] - comp["gy0"]) * _CELL
        fill = comp["cells"] / max(1, (comp["gx1"] - comp["gx0"])
                                   * (comp["gy1"] - comp["gy0"]))
        if fill < _MIN_FILL:
            continue
        abox = (comp["gx0"] * _CELL, comp["gy0"] * _CELL,
                min(small.width, comp["gx1"] * _CELL),
                min(small.height, comp["gy1"] * _CELL))
        for piece in _white_gutter_splits(small, abox):
            piece = _refine(small, piece)
            # Back to original pixels.
            x0 = int(round(piece[0] / scale)); y0 = int(round(piece[1] / scale))
            x1 = int(round(piece[2] / scale)); y1 = int(round(piece[3] / scale))
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(img.width, x1), min(img.height, y1)
            w, h = x1 - x0, y1 - y0
            if w < _MIN_W or h < _MIN_H:
                continue  # icon, thumbnail, button or text strip
            if max(w / h, h / w) > _MAX_ASPECT:
                continue  # banner/strip, not a listing photo
            if w * h < _MIN_AREA_FRAC * img.width * img.height \
                    and not (w >= 400 and h >= 300):
                continue
            area_frac = (w * h) / max(1, img.width * img.height)
            conf = 0.45 + 0.3 * min(1.0, fill) \
                + 0.25 * min(1.0, area_frac / 0.35)
            candidates.append({
                "box": (x0, y0, x1, y1),
                "bbox": {"x": x0, "y": y0, "width": w, "height": h},
                "width": w, "height": h,
                "confidence": round(min(0.98, conf), 2),
                "fill": round(fill, 2),
            })
    # Largest first; drop near-identical overlapping boxes.
    candidates.sort(key=lambda c: c["width"] * c["height"], reverse=True)
    kept = []
    for cand in candidates:
        if any(_iou(cand["box"], k["box"]) > 0.7 for k in kept):
            continue
        kept.append(cand)
        if len(kept) >= max(1, int(max_photos)):
            break
    return kept


def dedupe_photo_crops(crops, existing_phashes=(), existing_hashes=(),
                       phash_threshold: int = 5) -> list[dict]:
    """Drop exact (sha256) and near (phash) duplicates, keeping the
    first/largest copy; also against already-saved photo hashes."""
    seen_sha = set(existing_hashes or ())
    seen_ph = [p for p in (existing_phashes or ()) if p]
    out = []
    for crop in crops or []:
        sha = crop.get("sha256") or ""
        if sha and sha in seen_sha:
            continue
        ph = crop.get("phash") or ""
        if ph and any(phash_distance(ph, p) <= phash_threshold
                      for p in seen_ph):
            continue
        if sha:
            seen_sha.add(sha)
        if ph:
            seen_ph.append(ph)
        out.append(crop)
    return out


def extract_screenshot_photos(source, max_photos: int = 12,
                              existing_phashes=()) -> list[dict]:
    """API-ready crops from one screenshot.

    Each: {image_bytes (JPEG), format, box, bbox, width, height,
    confidence, phash, sha256, source:"screenshot"}. Rights are NOT
    asserted by extraction -- save with rights_status="unknown".
    Unreadable input raises ValueError; a screenshot with no photo
    region honestly returns []."""
    img = _load_image(source)
    crops = []
    for region in detect_photo_regions(img, max_photos=max_photos):
        crop_img = img.crop(region["box"])
        buf = io.BytesIO()
        crop_img.save(buf, "JPEG", quality=90)
        data = buf.getvalue()
        crops.append({
            **region,
            "image_bytes": data,
            "format": "JPEG",
            "phash": phash(crop_img),
            "sha256": hashlib.sha256(data).hexdigest(),
            "source": "screenshot",
            "screenshot_width": img.width,
            "screenshot_height": img.height,
            # Normalised region (frontend PhotoRegion shape).
            "region": {"x": region["bbox"]["x"] / img.width,
                       "y": region["bbox"]["y"] / img.height,
                       "w": region["width"] / img.width,
                       "h": region["height"] / img.height,
                       "score": region["confidence"]},
        })
    return dedupe_photo_crops(crops, existing_phashes=existing_phashes)


def extract_photos_from_screenshots(sources, max_photos: int = 24,
                                   existing_phashes=()) -> dict:
    """Several screenshots of one listing -> deduped crops + stats.
    A bad screenshot is counted, never fatal to the rest."""
    sources = list(sources or [])
    all_crops, unreadable = [], 0
    for idx, source in enumerate(sources):
        try:
            crops = extract_screenshot_photos(source)
        except Exception:
            unreadable += 1
            continue
        for crop in crops:
            crop["source_index"] = idx
        all_crops.extend(crops)
    # Largest copy of each photo wins across screenshots.
    all_crops.sort(key=lambda c: c["width"] * c["height"], reverse=True)
    kept = dedupe_photo_crops(all_crops,
                              existing_phashes=existing_phashes)
    return {
        "photos": kept[:max(1, int(max_photos))],
        "stats": {
            "screenshots": len(sources),
            "unreadable": unreadable,
            "found": len(all_crops),
            "kept": min(len(kept), max(1, int(max_photos))),
            "duplicates": len(all_crops) - len(kept),
        },
    }
